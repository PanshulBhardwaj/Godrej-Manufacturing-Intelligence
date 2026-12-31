"""Finding the table inside an untidy file. Shared by every importer.

Only the layout is touched here: title lines, unit rows, repeated headings, total rows, several sheets, dates across the top.
No value is changed. Everything that was skipped or rearranged is written into df.attrs["notes"], in words a person can check.
The index stays the row of the file, so row number = index + 2 everywhere.
"""
from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser
from pathlib import Path

import numpy as np
import pandas as pd

ALL = "All sheets together"
TOTAL = re.compile(r"^(grand|sub|overall|page|day|daily|month|monthly|week|weekly|shift|plant|product)?[\s_-]*totals?\s*[:.]?$|^(average|avg)\.?$|^total (for|of)\b.*", re.I)
UNIT_CELL = re.compile(r"^[(\[]?\s*(nos?\.?|pcs|pieces|units?|ea|kg|kgs|mt|tonnes?|tons?|inr|rs\.?|₹|(rs\.?|inr|₹)?\s*(in\s*)?(lakhs?|lacs?|crores?|cr|thousands?|'?000s?)|hrs?\.?|hours?|mins?\.?|minutes?|days?|%|pct|percent|kwh|mwh|litres?|m3|m³|date|name|text|dd[-/.]mm[-/.]yy(yy)?|mm[-/.]dd[-/.]yy(yy)?|yyyy-mm-dd|-)\s*[)\]]?$", re.I)
MATTERS = re.compile(r"lakh|lac|crore|\bcr\b|thousand|000|\bmin|mwh|tonne|\btons?\b|\bmt\b", re.I)          # units that change the size of a figure
BLANK = {"", "nan", "none", "nat"}


class NotReadable(Exception):
    """Text a person can act on."""


def _b(v) -> bool:
    return v is None or (isinstance(v, float) and np.isnan(v)) or str(v).strip().lower() in BLANK


def _word(v) -> bool:
    """A cell that could be a heading: words, not a number or a date."""
    return isinstance(v, str) and not _b(v) and not re.fullmatch(r"[\s₹$€£%.,:/+()\-\d]*", v)


# ---------------- text ----------------
def text_of(raw: bytes) -> str:
    if raw[:2] not in (b"\xff\xfe", b"\xfe\xff") and sum(b < 9 or 13 < b < 32 for b in raw[:4000]) > 0.02 * len(raw[:4000]) and raw[1:40:2].count(0) < 15:
        raise NotReadable("This is not a text file. It may be a picture or a program with the wrong ending.")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    if len(raw) > 20 and raw[1:40:2].count(0) >= 15:           # UTF-16 without its marker
        return raw.decode("utf-16-le", "replace")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _records(text: str, sep: str) -> list[list]:
    csv.field_size_limit(10_000_000)
    return [r for r in csv.reader(io.StringIO(text.replace("\x00", ""), newline=""), delimiter=sep)]


def text_grid(text: str) -> list[list]:
    """The separator is the one that gives the same number of cells on the most lines."""
    head = "\n".join(text.splitlines()[:200])
    best, top = ",", (0, 0)
    for sep in (",", ";", "\t", "|"):
        n = [len(r) for r in _records(head, sep) if r]
        if not n:
            continue
        wide = max(set(n), key=lambda k: (n.count(k) if k > 1 else 0, k))
        got = (n.count(wide) if wide > 1 else 0, wide)
        if got > top:
            best, top = sep, got
    return _records(text, best)


class _Table(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.cell = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables and self.tables[-1]:
            self.cell, self.span = [], next((int(v) for k, v in attrs if k == "colspan" and v and v.isdigit()), 1)

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.tables[-1][-1] += ["".join(self.cell).strip()] + [""] * (min(self.span, 200) - 1)
            self.cell = None


def html_grid(text: str) -> list[list]:
    p = _Table(); p.feed(text)
    if not p.tables:
        raise NotReadable("This is a web page without a table.")
    return max(p.tables, key=len)


# ---------------- a grid of cells -> a table ----------------
def _some(rows: list[int]) -> str:
    return ", ".join(str(r) for r in rows[:6]) + (f" and {len(rows) - 6} more" if len(rows) > 6 else "")


def table(grid: list[list]) -> pd.DataFrame:
    notes: list[str] = []
    fill = [sum(not _b(v) for v in r) for r in grid]
    full = [i for i, n in enumerate(fill) if n]
    if not full:
        return pd.DataFrame()
    typical = float(np.median([fill[i] for i in full[:200]]))
    # the heading line: the first line that is about as wide as the table and made of words
    h = full[0]
    if fill[h] < 0.6 * typical:
        h = next((i for i in full[:40] if fill[i] >= 0.6 * typical and sum(_word(v) for v in grid[i]) >= 0.8 * fill[i]), h)
    if h > full[0]:
        notes.append(f"The headings were found in row {h + 1}. {len([i for i in full if i < h])} line(s) above them were skipped.")
    width = max((j + 1 for j, v in enumerate(grid[h]) if not _b(v)), default=0)
    body = list(range(h + 1, len(grid)))
    extra = [i for i in body if any(not _b(v) for v in grid[i][width:])]
    if extra and all(isinstance(v, str) or v is None for v in grid[h]) and len(extra) <= 0.5 * max(1, len(body)) and any(isinstance(grid[i], list) and len(grid[i]) > width for i in extra) and typical <= width:
        notes.append(f"{len(extra)} row(s) have more cells than there are headings, so their values may be in the wrong column. They were left out: row {_some([i + 1 for i in extra])}. A comma inside a number needs quotation marks.")
        body = [i for i in body if i not in set(extra)]
        lost = len(extra)
    else:
        width, lost = max([width, *(len(grid[i]) for i in body[:1000])]), 0
    seen, cols = {}, []
    for j in range(width):
        v = grid[h][j] if j < len(grid[h]) else None
        name = f"Unnamed: {j}" if _b(v) else re.sub(r"\s+", " ", str(v)).strip()
        k = seen.get(name, 0); seen[name] = k + 1
        cols.append(f"{name}.{k}" if k else name)
    cut = lambda i: (list(grid[i]) + [None] * width)[:width]
    df = pd.DataFrame([cut(i) for i in body], columns=cols, index=[i - 1 for i in body], dtype=object)
    df = df[~df.map(_b).all(axis=1)]
    df = df.loc[:, [c for c in df.columns if not c.startswith("Unnamed:") or not df[c].map(_b).all()]]
    if df.empty:
        return df
    # a second heading line with the units
    first = [v for v in df.iloc[0] if not _b(v)]
    if len(first) >= 2 and all(isinstance(v, str) and UNIT_CELL.match(v.strip()) for v in first):
        new = {c: f"{c} ({str(v).strip(' ()[]')})" for c, v in df.iloc[0].items() if not _b(v) and str(v).strip(" ()[]").lower() not in c.lower() and MATTERS.search(str(v))}
        notes.append(f"Row {df.index[0] + 2} holds the units, not data" + (f": {', '.join(new.values())}." if new else "."))
        df = df.iloc[1:].rename(columns=new)
    # headings that appear again further down
    names = [str(c).strip().lower() for c in df.columns]
    again = np.zeros(len(df), dtype=int)
    for c, nm in zip(df.columns, names):
        again += df[c].map(lambda v, nm=nm: isinstance(v, str) and v.strip().lower() == re.sub(r" \([^)]*\)$", "", nm)).to_numpy(dtype=int)
    rep = again >= max(2, 0.6 * len(names))
    if rep.any():
        notes.append(f"The headings appear again {int(rep.sum())} time(s) further down. Those lines were skipped.")
        df = df[~rep]
    # total lines and single-line notes
    if len(df.columns) >= 3 and len(df) > 3:
        n = (~df.map(_b)).sum(axis=1)
        is_total = df.map(lambda v: isinstance(v, str) and bool(TOTAL.match(v.strip()))).any(axis=1) & (n < n.median())
        if is_total.any():
            notes.append(f"{int(is_total.sum())} total line(s) were skipped, so nothing is counted twice: row {_some([i + 2 for i in df.index[is_total]])}.")
        text = (n == 1) & (len(df.columns) >= 5) & df.map(_word).any(axis=1) & ~is_total
        if text.any():
            notes.append(f"{int(text.sum())} line(s) with only a note were skipped: row {_some([i + 2 for i in df.index[text]])}.")
        df = df[~is_total & ~text]
    df.attrs["notes"], df.attrs["lost"] = notes, lost
    return _wide(df)


def _wide(df: pd.DataFrame) -> pd.DataFrame:
    """One column per day becomes one row per day."""
    from .ingestion import parse_dates
    if len(df.columns) < 7:
        return df
    d = parse_dates(pd.Series([str(c) for c in df.columns], dtype=object))
    if d.notna().sum() < max(5, 0.5 * len(df.columns)):
        return df
    at = {c: x.strftime("%Y-%m-%d") for c, x in zip(df.columns, d) if pd.notna(x)}
    keep = [c for c in df.columns if c not in at]
    notes = [*df.attrs.get("notes", []), f"The file has one column per day ({len(at)} days). It was turned into one row per day. The numbers are in the column 'Value': please choose what they are. Row numbers now count these new rows."]
    out = df.melt(id_vars=keep, value_vars=list(at), var_name="Date", value_name="Value")
    out["Date"] = out["Date"].map(at)
    out = out[~out["Value"].map(_b)].reset_index(drop=True).astype(object)
    out.attrs["notes"], out.attrs["lost"] = notes, df.attrs.get("lost", 0)
    return out


# ---------------- reading ----------------
def _book(path: Path, engine: str) -> dict[str, list[list]]:
    out = {}
    with pd.ExcelFile(path, engine=engine) as xl:                 # an open file cannot be deleted on Windows
        for s in xl.sheet_names:
            g = xl.parse(s, header=None, dtype=object)
            out[s] = [[None if _b(v) else v for v in r] for r in g.to_numpy(dtype=object).tolist()]
    return out


def read(path: Path, sheet: str | None) -> tuple[pd.DataFrame, list[str]]:
    raw = path.read_bytes()
    if raw[:2] == b"PK" and path.suffix.lower() in (".xlsx", ".xls"):
        books = _book(path, "openpyxl")
    elif raw[:4] == b"\xd0\xcf\x11\xe0":
        books = _book(path, "xlrd")
    elif path.suffix.lower() == ".xlsx":
        raise NotReadable("not an .xlsx file")
    else:
        text = text_of(raw)
        page = re.match(r"\s*(<\?xml[^>]*>\s*)?<(!doctype|html|table|head|meta|style|body)", text, re.I)
        if path.suffix.lower() == ".xls" and not page and not any(s in text[:4000] for s in "\t,;"):
            raise NotReadable("not an Excel file")
        df = table(html_grid(text) if page else text_grid(text))
        if path.suffix.lower() == ".xls":
            df.attrs["notes"] = [f"The ending says Excel, but the file is really a {'web table' if page else 'text table'}. It was read as that.", *df.attrs.get("notes", [])]
        return df, []
    sheets, made = list(books), {}

    def get(s):
        if s not in made:
            made[s] = table(books[s])
        return made[s]
    same = []
    if len(sheets) > 1:
        head = lambda s: tuple(str(c).strip().lower() for c in get(s).columns) if any(books[s]) else ()
        groups: dict[tuple, list[str]] = {}
        for s in sheets:
            if len(get(s).columns) >= 3 and len(get(s)):
                groups.setdefault(head(s), []).append(s)
        same = max(groups.values(), key=len, default=[])
        same = same if len(same) > 1 else []
    if sheet in sheets:
        df = get(sheet); df.attrs["sheet"] = sheet
    elif same and sheet in (None, ALL):
        df = _join(same, get)
        df.attrs["sheet"] = ALL
    else:
        use = next((s for s in sheets if len(get(s).columns) >= 2 and len(get(s))), sheets[0])
        df = get(use); df.attrs["sheet"] = use
        if use != sheets[0]:
            df.attrs["notes"] = [f"The sheet '{sheets[0]}' holds no table, so '{use}' was read.", *df.attrs.get("notes", [])]
    return df, ([ALL, *sheets] if same else sheets)


def _join(names: list[str], get) -> pd.DataFrame:
    parts, notes = [], [f"{len(names)} sheets have the same headings and were read together: {', '.join(names)}. Row numbers count through all of them. Choose a single sheet if that is wrong."]
    has_plant = any(re.search(r"\b(plant|factory|site|unit|works|location)\b", str(c), re.I) for c in get(names[0]).columns)
    for s in names:
        d = get(s)
        notes += [f"{s}: {n}" for n in d.attrs.get("notes", [])]
        d = d.copy(); d.attrs = {}
        d["Sheet" if has_plant else "Plant (from the sheet name)"] = s
        parts.append(d)
    out = pd.concat(parts, ignore_index=True).astype(object)
    out.attrs["notes"], out.attrs["lost"] = notes, sum(get(s).attrs.get("lost", 0) for s in names)
    return out
