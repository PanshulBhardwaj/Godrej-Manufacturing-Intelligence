"""File ingestion: read CSV/Excel, suggest column mappings, validate, import.

Nothing here assumes a fixed file layout. Required inputs are only date, plant and produced
quantity; every other field is optional and simply disables the KPIs that depend on it.
"""
from __future__ import annotations

import difflib
import hashlib
import re
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..models import AuditLog, Dataset, Plant, Product, ProductionRecord, UploadBatch
from .analytics import ApiError

ALLOWED_EXT = {".csv", ".xlsx", ".xls", ".tsv", ".txt"}

# field -> label, type, required, synonyms (normalised, see _norm)
FIELDS: dict[str, dict] = {
    "date": dict(label="Date", type="date", required=True, syn=["date", "production date", "day", "mfg date", "mfg dt", "prod date", "dt", "manufacturing date", "record date", "posting date", "period"]),
    "plant": dict(label="Plant", type="text", required=True, syn=["plant", "plant name", "factory", "manufacturing unit", "facility", "site", "unit", "plant code", "location", "works", "plant name code"]),
    "product": dict(label="Product", type="text", required=False, syn=["product", "product name", "sku", "item", "sku name", "material description", "article", "variant"]),
    "produced_qty": dict(label="Production quantity", type="num", required=True, syn=["production quantity", "produced quantity", "produced qty", "total output", "production volume", "output", "actual production", "actual output", "units produced", "quantity produced", "production", "volume", "actual qty", "actual prod", "prod qty", "qty produced", "act prod", "production qty", "total production"]),
    "planned_qty": dict(label="Planned quantity", type="num", required=False, syn=["planned quantity", "planned qty", "planned production", "target production", "production target", "plan", "scheduled quantity", "target quantity", "target output", "planned output"]),
    "rejected_qty": dict(label="Rejected quantity", type="num", required=False, syn=["rejected quantity", "rejected qty", "defective units", "rejected units", "rejects", "rej", "rej qty", "rejn", "rejection qty", "rejection", "defects", "defective quantity", "scrap units", "scrap quantity", "rejected", "defective"]),
    "total_cost": dict(label="Total manufacturing cost", type="num", required=False, syn=["total cost", "manufacturing cost", "total manufacturing cost", "production cost", "total production cost", "cost", "conversion cost", "total expenditure", "expenditure"]),
    "unit_cost": dict(label="Unit manufacturing cost", type="num", required=False, derived=True, syn=["unit manufacturing cost", "cost per unit", "unit cost", "cost unit", "manufacturing cost per unit", "cost per piece", "cpu", "per unit cost", "unit production cost"]),
    "target_unit_cost": dict(label="Target unit cost", type="num", required=False, syn=["target unit cost", "target cost per unit", "standard cost per unit", "budget cost per unit", "standard unit cost", "budgeted unit cost", "std cost"]),
    "energy_cost": dict(label="Energy cost", type="num", required=False, syn=["energy cost", "power cost", "electricity cost", "fuel cost", "utility cost"]),
    "labor_cost": dict(label="Labor cost", type="num", required=False, syn=["labor cost", "labour cost", "manpower cost", "wages", "employee cost", "labor expenditure"]),
    "capacity_available": dict(label="Available capacity", type="num", required=False, syn=["available capacity", "capacity available", "installed capacity", "capacity", "daily capacity", "cap day", "capacity day", "cap", "rated capacity", "max capacity", "production capacity", "capacity units"]),
    "scheduled_hours": dict(label="Scheduled machine hours", type="num", required=False, syn=["scheduled hours", "planned hours", "available hours", "scheduled machine hours", "planned machine hours", "shift hours", "run time available", "planned production time"]),
    "downtime_hours": dict(label="Downtime hours", type="num", required=False, syn=["downtime hours", "downtime", "machine idle hours", "idle hours", "breakdown hours", "b d", "bd", "b d time", "breakdown", "breakdown time", "machine downtime", "stoppage hours", "idle time", "downtime hrs", "unplanned downtime"]),
    "maintenance_downtime_hours": dict(label="Maintenance downtime hours", type="num", required=False, syn=["maintenance downtime", "maintenance hours", "planned maintenance hours", "maintenance downtime hours", "pm hours", "maintenance stoppage"]),
    "orders_completed": dict(label="Orders completed", type="num", required=False, syn=["orders completed", "completed orders", "orders", "total orders", "orders fulfilled", "orders shipped", "orders dispatched", "number of orders"]),
    "orders_on_time": dict(label="Orders on time", type="num", required=False, syn=["orders on time", "on time orders", "orders delivered on time", "on time deliveries", "ontime orders", "orders delivered ontime", "timely orders"]),
    "lead_time_days": dict(label="Lead time (days)", type="num", required=False, syn=["lead time days", "lead time", "production lead time", "avg lead time", "average lead time", "cycle time days", "turnaround days"]),
    "material_availability_pct": dict(label="Raw material availability (%)", type="num", required=False, pct=True, syn=["material availability", "raw material availability", "rm availability", "material availability pct", "raw material availability pct", "material fill rate", "rm availability pct"]),
    "material_wastage_pct": dict(label="Material wastage (%)", type="num", required=False, pct=True, syn=["material wastage", "wastage", "raw material wastage", "material waste pct", "wastage pct", "waste", "scrap pct", "material wastage pct"]),
    "energy_kwh": dict(label="Energy consumption (kWh)", type="num", required=False, syn=["energy kwh", "energy consumption", "electricity consumption", "power consumption", "kwh", "energy used", "energy consumption kwh"]),
}
NUM_FIELDS = [k for k, v in FIELDS.items() if v["type"] == "num"]
MISSING_TOKENS = {"", "na", "n/a", "nan", "none", "null", "-", "--", "nil", "#n/a"}

# KPI -> mapped fields needed (any-of groups as nested lists)
KPI_REQUIREMENTS = {
    "Production target achievement": [["planned_qty"], ["produced_qty"]],
    "Output consistency": [["produced_qty"]],
    "Cost per unit": [["total_cost", "unit_cost"], ["produced_qty"]],
    "Cost index / cost efficiency score": [["total_cost", "unit_cost"], ["product"]],
    "Cost deviation from target": [["total_cost", "unit_cost"], ["target_unit_cost"]],
    "Energy cost per unit": [["energy_cost"]], "Labor cost per unit": [["labor_cost"]],
    "Rejection / acceptance rate": [["rejected_qty"]],
    "Capacity utilization": [["capacity_available"]],
    "Machine availability": [["scheduled_hours"], ["downtime_hours"]],
    "Maintenance downtime": [["maintenance_downtime_hours"]],
    "On-time delivery": [["orders_completed"], ["orders_on_time"]],
    "Lead time": [["lead_time_days"]],
    "Material availability / wastage": [["material_availability_pct", "material_wastage_pct"]],
    "Energy per unit (kWh)": [["energy_kwh"]],
    "Product-level analysis": [["product"]],
}


def _norm(s) -> str:
    s = " ".join(w for w in re.findall(r"[a-z0-9]+|[^\x00-\x7f\s]+", str(s).lower().replace("\u00a0", " ").replace("–", " ").replace("—", " ")) if w.isascii() or any(c.isalpha() for c in w))
    toks = [t for t in s.split() if t not in {"hrs", "hours", "hr", "pct", "percent", "percentage", "inr", "rs", "the", "of", "in"}]
    return " ".join(toks)


# ---------- reading ----------
def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_table(path: str | Path, sheet: str | None = None, max_rows: int = 250_000) -> tuple[pd.DataFrame, list[str]]:
    """Return a raw (all-object) DataFrame and the list of sheet names (empty for CSV)."""
    from . import filefix
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in ALLOWED_EXT:
        raise ApiError(415, "unsupported_format", f"File type '{ext}' is not supported. Upload CSV or Excel (.xlsx/.xls).")
    try:
        df, sheets = filefix.read(path, sheet)
    except Exception as e:  # corrupt files, password protected workbooks etc.
        raise ApiError(422, "unreadable_file", "The file could not be read. Check that it is a valid, unprotected CSV or Excel file.", str(e)[:300])
    if df.empty or len(df.columns) < 2:
        raise ApiError(422, "empty_file", "The file contains no data rows or fewer than two columns.")
    if len(df) > max_rows:
        raise ApiError(413, "too_many_rows", f"The file has {len(df):,} rows; the limit is {max_rows:,}.")
    return df, sheets                       # the index is the row in the file, minus 2; df.attrs["notes"] says what was skipped


# ---------- parsing helpers ----------
NUM_BLANK = MISSING_TOKENS | {"n.a.", "n.a", "na.", "not available", "not applicable", "not recorded", "?", "??", "tbd", "tba", "pending", ".", "—", "–",
                              "#div/0!", "#ref!", "#value!", "#name?", "#null!", "#num!", "#n/a!", "#######"}
ONE = {"": 1, "k": 1e3, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7, "mn": 1e6, "million": 1e6,
       "pcs": 1, "pc": 1, "pieces": 1, "nos": 1, "no": 1, "unit": 1, "units": 1, "ea": 1}
_HOUR, _MIN = dict.fromkeys(("h", "hr", "hrs", "hour", "hours"), 1.0), dict.fromkeys(("m", "min", "mins", "minute", "minutes"), 1.0)
WORDS = {"hours": {**_HOUR, **{k: 1 / 60 for k in _MIN}}, "minutes": {**{k: 60 for k in _HOUR}, **_MIN}, "days": {"d": 1, "day": 1, "days": 1},
         "kwh": {"kwh": 1, "mwh": 1000}, "kg": {"kg": 1, "kgs": 1, "t": 1000, "mt": 1000, "tonne": 1000, "tonnes": 1000}, "m3": {"m3": 1, "m³": 1, "kl": 1}, "litre": {"l": 1, "ltr": 1, "litre": 1, "litres": 1, "kl": 1000}}
_CLOCK = re.compile(r"(\d{1,3}):([0-5]\d)(?::([0-5]\d))?")
_HM = re.compile(r"(\d+)\s*h(?:rs?|ours?)?\s*(\d{1,2})\s*m(?:ins?|inutes?)?", re.I)
_COMMA_DEC = re.compile(r"-?(\d{1,3}(\.\d{3})+,\d+|\d+,\d{1,2})")
_POINT_DEC = re.compile(r"-?(\d{1,3}(,\d{2,3})+\.\d+|\d+\.(\d{1,2}|\d{4,}))")
LETTERS = re.compile(r"(?=.*\d)(?=.*[OolI])[\dOolI,.\s]+")
LIMIT = 1e13


def is_blank(v, number: bool = False) -> bool:
    return v is None or v is pd.NaT or str(v).strip().lower() in (NUM_BLANK if number else MISSING_TOKENS)


def _bare(v) -> str:
    t = re.sub(r"[₹$€£\s%\u00a0\u202f]|\brs\.?|\binr\b|/-$", "", str(v).strip(), flags=re.I)
    return "-" + t[1:-1] if t.startswith("(") and t.endswith(")") else t[:-1] if t.endswith(".") else t


def comma_decimals(s: pd.Series) -> str:
    """How this column writes decimals: 'comma' (1.234,56), 'point', or 'both', which nobody can read safely."""
    t = [_bare(v) for v in s if isinstance(v, str)]
    c, p = any(_COMMA_DEC.fullmatch(x) for x in t), any(_POINT_DEC.fullmatch(x) for x in t)
    return "both" if c and p else "comma" if c else "point"


def parse_numbers(s: pd.Series, unit: str | None = None, loose: bool = False) -> tuple[pd.Series, pd.Series]:
    """-> (numeric series, mask of values that were present but unparseable).

    A unit behind the number is read only when it is exact: "1.2 lakh", "300 pcs", and "45 min" where `unit` says hours or minutes.
    `loose` accepts any known unit. It is only for guessing which column holds numbers."""
    how = comma_decimals(s)
    words = {**ONE, **WORDS.get(unit or "", {})}
    if loose:
        for w in WORDS.values():
            words = {**w, **words}
    timed = unit in ("hours", "minutes") or loose

    def num(t):
        if _COMMA_DEC.fullmatch(t) and how == "both":
            raise ValueError
        x = float(t.replace(".", "").replace(",", ".") if how == "comma" else t.replace(",", ""))
        if not abs(x) < LIMIT or "_" in t:               # infinity, "nan" and figures no plant can have
            raise ValueError
        return x

    def conv(v):
        if v is None or v is pd.NaT or (isinstance(v, float) and np.isnan(v)):
            return np.nan, False
        if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
            return (float(v), False) if abs(v) < LIMIT else (np.nan, True)
        if str(v).strip().lower() in NUM_BLANK:
            return np.nan, False
        if timed:
            sec = v.hour * 3600 + v.minute * 60 + v.second if type(v).__name__ == "time" else v.total_seconds() if hasattr(v, "total_seconds") else None
            t = str(v).strip()
            if sec is None and (m := _CLOCK.fullmatch(t)):
                sec = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3] or 0)
            if sec is None and (m := _HM.fullmatch(t)):
                sec = int(m[1]) * 3600 + int(m[2]) * 60
            if sec is not None:
                return sec / (60 if unit == "minutes" else 3600), False
        try:
            return num(_bare(v)), False
        except ValueError:
            pass
        m = re.fullmatch(r"(.*?\d)([^\d.,]+)\.?", _bare(v))
        try:
            return (num(m[1]) * words[m[2].lower()], False) if m and m[2].lower() in words else (np.nan, True)
        except ValueError:
            return np.nan, True
    res = [conv(v) for v in s]
    return pd.Series([r[0] for r in res], index=s.index, dtype=float), pd.Series([r[1] for r in res], index=s.index, dtype=bool)


_DMY = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b.*")


def date_order(s: pd.Series) -> str:
    """'month' only when the column proves it: a second number above 12 and never a first one. 'mixed' when it holds proof of both."""
    m = [_DMY.fullmatch(v.strip()) for v in s if isinstance(v, str)]
    a, b = any(int(x[1]) > 12 for x in m if x), any(int(x[2]) > 12 for x in m if x)
    return "mixed" if a and b else "month" if b else "day" if a else "open" if any(m) else "none"


def _day_numbers(s: pd.Series) -> pd.Series | None:
    """20260705, or Excel's count of days since 1900. Only when the whole column looks like that."""
    t = [str(v).strip() for v in s if not is_blank(v, True)]
    if not t:
        return None
    x = pd.to_numeric(pd.Series(t), errors="coerce")
    whole = x.between(20000101, 21001231) & (x % 1 == 0) & (x // 100 % 100).between(1, 12) & (x % 100).between(1, 31)
    serial = x.between(36526, 73050)                    # the years 2000 to 2099
    if max(whole.mean(), serial.mean()) < 0.9:
        return None
    n = pd.to_numeric(s.map(lambda v: None if is_blank(v, True) else str(v).strip()), errors="coerce").astype(float)
    if whole.mean() >= 0.9:
        return pd.to_datetime(n.map(lambda v: f"{int(v)}" if pd.notna(v) else None), format="%Y%m%d", errors="coerce")
    return (pd.Timestamp("1899-12-30") + pd.to_timedelta(n.where(n.between(36526, 73050)), unit="D")).dt.round("s")


def parse_dates(s: pd.Series) -> pd.Series:
    lo, hi = pd.Timestamp("1990-01-01"), pd.Timestamp("2100-12-31")
    if (d := _day_numbers(s)) is not None:
        return pd.Series(d, index=s.index).astype("datetime64[ns]")
    day_first = date_order(s) != "month"

    def conv(v):
        try:
            if v is None or (isinstance(v, float) and np.isnan(v)):
                return pd.NaT
            if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
                return pd.NaT  # a single bare number is not treated as a date
            if isinstance(v, (pd.Timestamp, np.datetime64)) or hasattr(v, "year"):
                t = pd.Timestamp(v)
            else:
                txt = str(v).strip()
                if not txt or txt.lower() in NUM_BLANK or not re.search(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}|[A-Za-z]{3,}", txt):
                    return pd.NaT
                if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}.*", txt):
                    t = pd.to_datetime(txt, errors="coerce")
                else:
                    t = pd.to_datetime(txt, errors="coerce", dayfirst=day_first)
            return t if (t is not pd.NaT and lo <= t <= hi) else pd.NaT
        except (ValueError, OverflowError, TypeError, pd.errors.OutOfBoundsDatetime):
            return pd.NaT
    out = [conv(v) for v in s]
    return pd.Series(pd.to_datetime(out), index=s.index)


# ---------- mapping suggestions ----------
def _name_score(col: str, syns: list[str]) -> float:
    c = _norm(col)
    if not c:
        return 0.0
    best = 0.0
    ct = set(c.split())
    for s in syns:
        sn = _norm(s)
        if c == sn:
            return 1.0
        st = set(sn.split())
        if st and st <= ct:
            best = max(best, 0.5 + 0.4 * len(st) / len(ct))
        elif ct and ct <= st:
            best = max(best, 0.45 + 0.3 * len(ct) / len(st))
        best = max(best, difflib.SequenceMatcher(None, c, sn).ratio() * 0.75)
    return best


def suggest_mapping(df: pd.DataFrame, plants: list[Plant], products: list[Product] | None = None) -> dict:
    goods = {_norm(x) for p in products or [] for x in (p.name, p.code) if x}
    known = {_norm(x) for p in plants for x in (p.name, p.code, p.location or "") if x}
    stats: dict[str, dict] = {}
    for col in df.columns:
        s = df[col]
        nonblank = s[~s.map(lambda v: v is None or str(v).strip().lower() in MISSING_TOKENS)]
        nonblank = nonblank.iloc[::max(1, len(nonblank) // 1000)]            # a sample spread over the whole file is enough to recognise a column
        n = max(len(nonblank), 1)
        nums, bad = parse_numbers(nonblank, loose=True)
        dates = parse_dates(nonblank)
        stats[col] = {"num_rate": float((nums.notna() | nonblank.map(lambda v: is_blank(v, True))).sum() / n), "date_rate": float(dates.notna().sum() / n),
                      "known_plant_rate": float(nonblank.map(lambda v: _norm(v) in known).sum() / n),
                      "known_product_rate": float(nonblank.map(lambda v: _norm(v) in goods).sum() / n),
                      "max": float(nums.max()) if nums.notna().any() else None}
    cands = []
    for f, meta in FIELDS.items():
        for col in df.columns:
            st = stats[col]
            sc = _name_score(col, meta["syn"])
            if sc < 0.5:
                continue
            if meta["type"] == "date":
                sc *= 1.0 if st["date_rate"] >= 0.8 else 0.4
                if st["num_rate"] > 0.8 and st["date_rate"] < 0.8:
                    sc *= 0.5
            elif meta["type"] == "num":
                sc *= 1.0 if st["num_rate"] >= 0.8 else 0.35
            else:
                sc *= 1.0 if st["num_rate"] < 0.5 else 0.4
                if f == "plant" and st["known_plant_rate"] >= 0.8:
                    sc = min(1.0, sc + 0.15)
            if sc >= 0.45:
                cands.append((sc, f, col))
    cands.sort(key=lambda x: -x[0])
    used_f, used_c, out = set(), set(), {}
    for sc, f, col in cands:
        if f in used_f or col in used_c:
            continue
        used_f.add(f); used_c.add(col)
        out[f] = {"column": col, "confidence": round(float(sc), 2),
                  "level": "high" if sc >= 0.85 else "review" if sc >= 0.65 else "low"}
    # headings that say nothing (Column1, or another language): the values themselves can still show a date, a plant or a product
    for f, rate in (("plant", "known_plant_rate"), ("product", "known_product_rate"), ("date", "date_rate")):
        if f not in out:
            col = next((c for c in df.columns if c not in used_c and stats[c].get(rate, 0) >= 0.8 and df[c].nunique() > (1 if f == "date" else 0)), None)
            if col is not None:
                used_c.add(col); out[f] = {"column": col, "confidence": 0.7, "level": "review"}
    return {"suggestions": out, "column_stats": stats}


# ---------- validation ----------
def _issue(issues, row, field, severity, code, message, value=None):
    issues.append({"row": int(row) if row is not None else None, "field": field, "severity": severity,
                   "code": code, "message": message, "value": None if value is None else str(value)[:80]})


def kpi_availability(mapping: dict) -> dict:
    ok, missing = [], []
    for kpi, groups in KPI_REQUIREMENTS.items():
        lacking = [" or ".join(FIELDS[x]["label"] for x in g) for g in groups if not any(x in mapping for x in g)]
        (ok if not lacking else missing).append(kpi if not lacking else {"kpi": kpi, "needs": lacking})
    return {"available": ok, "unavailable": missing}


def _plant_lookup(db: Session) -> dict:
    d = {}
    for p in db.scalars(select(Plant)):
        for x in (p.name, p.code, p.location):
            if x:
                d.setdefault(_norm(x), p.id)
        d.setdefault(_norm(re.sub(r"\bplant\b", "", p.name, flags=re.I)), p.id)
    return d


def _product_lookup(db: Session) -> dict:
    d = {}
    for p in db.scalars(select(Product)):
        for x in (p.name, p.code):
            d.setdefault(_norm(x), p.id)
    return d


def validate(db: Session, raw: pd.DataFrame, mapping: dict, create_missing: bool = False,
             target_dataset_id: int | None = None, answers: dict | None = None) -> dict:
    """mapping: {standard_field: uploaded_column}. Returns summary, issues and the clean frame (key 'clean').

    answers: {question id: "yes" | "no"}. Anything that changes the meaning of a value is asked, never assumed (see cleaning.py)."""
    from . import cleaning as cl
    q, info = cl.Asks(answers), list(raw.attrs.get("notes", []))
    issues: list[dict] = []
    blocking = []
    for f, meta in FIELDS.items():
        if meta["required"] and f not in mapping:
            blocking.append(f"Required field '{meta['label']}' is not mapped.")
    for f, col in mapping.items():
        if f not in FIELDS:
            blocking.append(f"Unknown standard field '{f}'.")
        elif col not in raw.columns:
            blocking.append(f"Mapped column '{col}' does not exist in the file.")
    if len(set(mapping.values())) != len(mapping):
        blocking.append("The same uploaded column is mapped to more than one field.")
    avail = kpi_availability(mapping)
    if blocking:
        return {"can_import": False, "blocking": blocking, "issues": [], "counts": {}, "kpi_availability": avail,
                "clean": None, "total_rows": len(raw), "questions": [], "open_questions": [], "notes": info, "unused_columns": []}

    std = pd.DataFrame({f: raw[c] for f, c in mapping.items()})
    std["_row"] = raw.index + 2  # spreadsheet row number (header = row 1)
    std = cl.fill_down(std, q, info)
    n = len(std)
    bad_row = pd.Series(False, index=std.index)  # rows with errors -> excluded

    def err(mask, field, code, msg, vals=None):
        nonlocal bad_row
        for i in std.index[mask]:
            _issue(issues, std._row[i], field, "error", code, msg, None if vals is None else vals[i])
        bad_row |= mask

    def warn(mask, field, code, msg, vals=None):
        for i in std.index[mask]:
            _issue(issues, std._row[i], field, "warning", code, msg, None if vals is None else vals[i])

    # dates
    d = cl.dates(std, q, info)
    blank = std["date"].map(lambda v: is_blank(v, True)).astype(bool)
    err(blank, "date", "missing_date", "Date is missing.")
    err(d.isna() & ~blank, "date", "invalid_date", "Date could not be understood.", std["date"])
    std["date"] = d
    from .automation import today as _today
    err(d > pd.Timestamp(_today()), "date", "future_date", "The date is in the future.", d.dt.strftime("%Y-%m-%d"))

    # plants
    plant_map = _plant_lookup(db)
    pn = std["plant"].map(lambda v: _norm(v) if v is not None and str(v).strip().lower() not in MISSING_TOKENS else "")
    err(pn == "", "plant", "missing_plant", "Plant is missing.")
    pn = cl.names(std, "plant", pn, plant_map, {p.id: p.name for p in db.scalars(select(Plant))}, create_missing, q)
    new_plants = sorted({str(std["plant"][i]).strip() for i in std.index if pn[i] and pn[i] not in plant_map})
    std["plant_id"] = pn.map(plant_map)
    unknown = (pn != "") & std.plant_id.isna()
    if create_missing:
        warn(unknown, "plant", "new_plant", "Plant is not in master data and will be created.", std["plant"])
    else:
        for i in std.index[unknown]:
            close = difflib.get_close_matches(pn[i], list(plant_map), n=1, cutoff=0.7)
            hint = f" Did you mean '{close[0]}'?" if close else ""
            _issue(issues, std._row[i], "plant", "error", "unknown_plant", "Plant is not in master data." + hint, std["plant"][i])
        bad_row |= unknown

    # products
    new_products: list[str] = []
    if "product" in std:
        prod_map = _product_lookup(db)
        pr = std["product"].map(lambda v: _norm(v) if v is not None and str(v).strip().lower() not in MISSING_TOKENS else "")
        pr = cl.names(std, "product", pr, prod_map, {p.id: p.name for p in db.scalars(select(Product))}, create_missing, q)
        std["product_id"] = pr.map(prod_map)
        unk = (pr != "") & std.product_id.isna()
        new_products = sorted({str(std["product"][i]).strip() for i in std.index[unk]})
        if create_missing:
            warn(unk, "product", "new_product", "Product is not in master data and will be created.", std["product"])
        else:
            err(unk, "product", "unknown_product", "Product is not in master data.", std["product"])
        warn(pr == "", "product", "missing_product", "Product is blank; the row is imported without a product (excluded from product-level KPIs and cost index).")
    else:
        std["product_id"] = np.nan

    # numbers
    unread: dict = {}
    for f in NUM_FIELDS:
        if f not in std:
            continue
        vals, badv = cl.number(std, f, mapping[f], q, info)
        if FIELDS[f]["required"]:
            err(badv, f, "invalid_number", f"{FIELDS[f]['label']} is not a valid number.", std[f])
        elif badv.any():
            unread[f] = (badv, std[f])
        neg = vals < 0
        err(neg, f, "negative_value", f"{FIELDS[f]['label']} cannot be negative.", std[f])
        std[f] = vals
    if unread:
        keep_rows = cl.unreadable(std, unread, ~bad_row, q)
        for f, (badv, was) in unread.items():
            if keep_rows:                        # the cell stays empty and is never guessed
                warn(badv & ~bad_row, f, "unreadable_cell", f"{FIELDS[f]['label']} could not be read. The cell is left empty, the rest of the row is used.", was)
            else:
                err(badv, f, "invalid_number", f"{FIELDS[f]['label']} is not a valid number.", was)
    if "produced_qty" in std:
        err(std.produced_qty.isna() & ~bad_row, "produced_qty", "missing_required", "Production quantity is missing.")
    cl.scales(std, q, mapping)
    # percentage fields: detect fractions (0-1) vs percentages (0-100)
    for f, meta in FIELDS.items():
        if meta.get("pct") and f in std and std[f].notna().any():
            top = float(std[f].max())
            # hardly any plant has less than 1% of its material, but wasting less than 1% is usual: only a person can say which one it is
            if 0 < top <= 1.0 and (f != "material_wastage_pct" or q.ask("scale:" + f, f, f"Every wastage value lies between 0 and 1 (the highest is {top:.4g}). Are they fractions or already per cent?",
                                   f"They are fractions: {top:.4g} means {top * 100:.4g}%", f"They are per cent: {top:.4g} means {top:.4g}%", suggest="yes" if top <= 0.2 else "no", count=int(std[f].notna().sum()))):
                std[f] = std[f] * 100
                _issue(issues, None, f, "warning", "unit_converted", f"{meta['label']}: all values were between 0 and 1. They were read as fractions and multiplied by 100.")
            err(std[f] > 100, f, "pct_out_of_range", f"{meta['label']} cannot exceed 100%.", std[f])

    # cost: unit cost -> total cost
    if "unit_cost" in std:
        derived = std.unit_cost * std.produced_qty if "produced_qty" in std else pd.Series(np.nan, index=std.index)
        if "total_cost" in std:
            both = std.total_cost.notna() & derived.notna() & (derived > 0)
            diff = (std.total_cost - derived).abs() / derived
            warn(both & (diff > 0.05), "total_cost", "cost_inconsistent", "Total cost differs by more than 5% from unit cost x quantity (total cost kept).")
            std["total_cost"] = std.total_cost.fillna(derived)
        else:
            std["total_cost"] = derived
    total = cl.total_rows(std, ~bad_row)
    err(total, "produced_qty", "total_row", "This row holds the total of other rows. It is left out, so nothing is counted twice.", std.produced_qty)
    # logical checks
    if {"rejected_qty", "produced_qty"} <= set(std):
        err((std.rejected_qty > std.produced_qty) & (std.produced_qty >= 0), "rejected_qty", "rejected_exceeds_production", "Rejected quantity exceeds production quantity.", std.rejected_qty)
    if {"orders_on_time", "orders_completed"} <= set(std):
        err(std.orders_on_time > std.orders_completed, "orders_on_time", "ontime_exceeds_completed", "On-time orders exceed completed orders.", std.orders_on_time)
    if {"downtime_hours", "scheduled_hours"} <= set(std):
        warn(std.downtime_hours > std.scheduled_hours, "downtime_hours", "downtime_exceeds_schedule", "Downtime exceeds scheduled hours.", std.downtime_hours)
    if {"produced_qty", "capacity_available"} <= set(std):
        warn((std.produced_qty > std.capacity_available * 1.05) & std.capacity_available.notna(), "produced_qty", "over_capacity", "Production exceeds available capacity by more than 5% (kept as an over-capacity exception).", std.produced_qty)

    lone = cl.lone_dates(std, d, ~bad_row, q)
    err(lone, "date", "left_out_by_answer", "The date is far away from all others.", d.dt.strftime("%Y-%m-%d"))

    # several rows with the same date, plant and product: copies, corrections, or shifts that belong together
    prod_key = pr if "product" in std else pd.Series("", index=std.index)
    same = lambda ids, text: ids.astype(object).where(ids.notna(), text)          # a code and a name of one plant are one plant; new names are told apart by the text
    key = pd.Series(list(zip(std.date.dt.strftime("%Y-%m-%d").fillna(""), same(std.plant_id, pn), same(std.product_id, prod_key))), index=std.index)
    dup, summed, merged = cl.same_day(std, raw, mapping, key, ~bad_row, q)
    err(dup, "date", "duplicate_in_file", "Another row of the same date, plant and product is used instead.")
    if summed is not None:
        gone = key.isin(set(key[summed.index])) & ~bad_row & ~std.index.isin(summed.index)
        std.loc[summed.index, summed.columns] = summed.astype(std.dtypes.to_dict(), errors="ignore")
        std, raw, bad_row = std[~gone], raw[~gone], bad_row[~gone]
        info.append(f"{merged:,} rows were added up to {len(summed):,} figures per day.")
    alien = cl.other_units(std, ~bad_row, {p.id: p.name for p in db.scalars(select(Plant))}, q)
    err(alien, "plant", "left_out_by_answer", "This plant uses another unit than the others.", std["plant"])
    cut, holes = cl.far_values(std, ~bad_row, q)
    err(cut, "produced_qty", "left_out_by_answer", "Production is far from the usual level of this plant and product.", std.produced_qty)
    for f, hit in holes.items():
        warn(hit & ~bad_row, f, "emptied_by_answer", f"{FIELDS[f]['label']} is far from the usual level. The cell is left empty.", std[f])
        std.loc[hit, f] = np.nan
    existing_dups = pd.Series(False, index=std.index)
    if target_dataset_id and not std.plant_id.isna().all():
        ex = db.execute(select(ProductionRecord.date, ProductionRecord.plant_id, ProductionRecord.product_id)
                        .where(ProductionRecord.dataset_id == target_dataset_id)).all()
        exset = {(str(r[0]), r[1], r[2] if r[2] is not None else -1) for r in ex}
        pid = std.plant_id.fillna(-1).astype(int)
        prid = std.product_id.fillna(-1).astype(int) if "product" in std else pd.Series(-1, index=std.index)
        existing_dups = pd.Series([(str(std.date[i])[:10], int(pid[i]), int(prid[i])) in exset for i in std.index], index=std.index) & ~bad_row
        warn(existing_dups, "date", "duplicate_existing", "Record already exists in the target dataset; skipped to avoid duplicating history.")
    skip = bad_row | existing_dups
    clean = std[~skip].copy()
    tidy = {"duplicate_in_file", "total_row"}
    lost = {i["row"] for i in issues if i["severity"] == "error" and i["code"] not in tidy} - {i["row"] for i in issues if i["code"] in tidy}
    left = std[std._row.isin(lost) & ~cut]                 # a mistyped figure says nothing about how much production is missing
    made, gone_qty = float(clean.produced_qty.sum()), float(left.produced_qty[left.produced_qty.between(0, LIMIT)].sum()) if len(left) else 0.0
    intake = {"rows": len(clean), "left_out": len(lost) + int(raw.attrs.get("lost", 0)), "emptied": sum(1 for i in issues if i["code"] in ("unreadable_cell", "emptied_by_answer")),
              "cells": int(len(std) * max(1, len([f for f in NUM_FIELDS if f in mapping]))), "unsure_dates": next((a["count"] / max(1, len(std)) for a in q.items if a["id"] == "date_order"), 0.0),
              "production_left_out": gone_qty / (made + gone_qty) if made + gone_qty else 0.0}
    counts = {"total_rows": n, "rows_added_up": merged, "valid_rows": int((~skip).sum()), "rows_with_errors": int(bad_row.sum()),
              "rows_skipped_existing": int(existing_dups.sum()),
              "errors": sum(1 for i in issues if i["severity"] == "error"),
              "warnings": sum(1 for i in issues if i["severity"] == "warning")}
    by_code: dict[str, int] = {}
    for i in issues:
        by_code[i["code"]] = by_code.get(i["code"], 0) + 1
    missing_share = {FIELDS[f]["label"]: round(float(std[f].isna().mean()), 3) for f in NUM_FIELDS if f in std and std[f].isna().any()}
    return {"can_import": counts["valid_rows"] > 0, "blocking": [] if counts["valid_rows"] else ["No valid rows to import."],
            "counts": counts, "issues_by_code": by_code, "issues": issues, "new_plants": new_plants if create_missing else [],
            "new_products": new_products if create_missing else [], "missing_value_share": missing_share,
            "kpi_availability": avail, "clean": clean, "total_rows": n, "quality": _quality_of(clean, intake), "intake": intake, "questions": q.items, "open_questions": q.open(), "notes": info,
            "unused_columns": [str(c) for c in raw.columns if c not in mapping.values() and not str(c).startswith("Unnamed:")],
            "date_range": [str(clean.date.min().date()), str(clean.date.max().date())] if len(clean) else None}


def _quality_of(clean: pd.DataFrame, intake: dict | None = None):
    if clean is None or len(clean) == 0:
        return None
    from .quality import quality_report
    d = clean.copy()
    d["date"] = pd.to_datetime(d["date"])
    d["plant"] = d["plant"].astype(str).str.strip()
    if "product" in d:
        d["product"] = d["product"].where(d["product"].notna(), None)
    return quality_report(d, intake=intake)


def public_validation(v: dict, max_issues: int = 300) -> dict:
    out = {k: val for k, val in v.items() if k != "clean"}
    out["issues_total"] = len(v.get("issues", []))
    out["issues"] = v.get("issues", [])[:max_issues]
    return out


# ---------- import ----------
def safe_zip(data: bytes):
    """An .xlsx is a zip. Refuse one that would unpack to something enormous, or that carries macros."""
    import io
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            inside = z.infolist()
    except zipfile.BadZipFile:
        raise ApiError(422, "corrupt_file", "This does not look like a valid .xlsx file.") from None
    if sum(i.file_size for i in inside) > 400 * 1024 * 1024 or len(inside) > 5000:
        raise ApiError(413, "file_too_large", "This workbook unpacks to more than 400 MB. Save only the sheet you need.")
    if any(i.filename.lower().endswith("vbaproject.bin") for i in inside):
        raise ApiError(415, "macros", "This workbook contains macros. Save it as a normal .xlsx file and upload it again.")


def failed(db: Session, uid: int) -> None:
    db.rollback()
    up = db.get(UploadBatch, uid)
    if up and up.status != "imported":
        up.status = "failed"
        db.commit()


def import_upload(db: Session, up: UploadBatch, raw: pd.DataFrame, mapping: dict, *, dataset_name: str, source: str,
                  data_type: str, append_to: int | None, create_missing: bool, actor: str | None, answers: dict | None = None) -> dict:
    """The caller adds what belongs to the import and commits, so that it is stored completely or not at all."""
    if data_type not in ("simulated", "actual"):
        raise ApiError(422, "bad_data_type", "data_type must be 'simulated' or 'actual'.")
    uid, rows = up.id, lambda: tuple(db.execute(select(func.count(ProductionRecord.id), func.max(ProductionRecord.id)).where(ProductionRecord.dataset_id == append_to)).one())
    seen = rows()
    v = validate(db, raw, mapping, create_missing, append_to, answers)
    if append_to:                                # reading a large file takes long, so nobody waits for that. Then one import at a time, and a second look if the data changed meanwhile
        from . import allocation as al
        al.reserve(db, append_to)
        if rows() != seen:
            v = validate(db, raw, mapping, create_missing, append_to, answers)
    if v["open_questions"]:
        raise ApiError(409, "questions_open", "Answer the open questions first. They change what the figures mean.", [a["what"] for a in v["questions"] if a["id"] in v["open_questions"]])
    if not v["can_import"]:
        raise ApiError(422, "nothing_to_import", "There are no valid rows to import. Fix the mapping or the data and validate again.", v["blocking"])
    clean: pd.DataFrame = v["clean"]
    try:
        claimed = db.execute(update(UploadBatch).where(UploadBatch.id == up.id, UploadBatch.status != "imported").values(status="imported"))
        if claimed.rowcount != 1:        # atomic claim: two simultaneous imports of one file cannot both succeed
            raise ApiError(409, "already_imported", "This upload was already imported.")
        if create_missing:
            for nm in {_norm(x): x for x in v["new_plants"]}.values():
                code = re.sub(r"[^A-Z0-9]", "", nm.upper())[:8] or "PLANT"
                base, k = code, 1
                while db.scalar(select(Plant).where(Plant.code == code)):
                    k += 1; code = f"{base}{k}"
                db.add(Plant(code=code, name=nm, status="Operational", is_demo=False, capabilities=[],
                             notes="Created automatically during data import; complete the master record."))
                db.flush()
            for nm in {_norm(x): x for x in v["new_products"]}.values():
                code = re.sub(r"[^A-Z0-9]", "", nm.upper())[:10] or "PROD"
                base, k = code, 1
                while db.scalar(select(Product).where(Product.code == code)):
                    k += 1; code = f"{base}{k}"
                db.add(Product(code=code, name=nm, is_demo=False))
                db.flush()
            db.flush()
            pl, pr = _plant_lookup(db), _product_lookup(db)
            clean["plant_id"] = clean["plant_id"].where(clean["plant_id"].notna(), clean["plant"].map(lambda x: pl.get(_norm(x))))      # a name a person has matched stays matched
            if "product" in clean:
                clean["product_id"] = clean["product_id"].where(clean["product_id"].notna(), clean["product"].map(lambda x: pr.get(_norm(x)) if x is not None and _norm(x) else np.nan))
        if append_to:
            ds = db.get(Dataset, append_to)
            if not ds:
                raise ApiError(404, "dataset_not_found", f"Dataset {append_to} does not exist.")
            if ds.data_type != data_type:
                raise ApiError(422, "type_mismatch", f"Cannot append {data_type} data to a {ds.data_type} dataset.")
        else:
            ds = Dataset(name=dataset_name, source=source, data_type=data_type, is_demo=False,
                         description=f"Imported from {up.file_name}")
            db.add(ds); db.flush()
        cols = ["date", "plant_id", "product_id", "source_row"] + [c for c in ("planned_qty", "produced_qty", "rejected_qty", "total_cost", "target_unit_cost", "energy_cost", "labor_cost", "capacity_available", "scheduled_hours", "downtime_hours", "maintenance_downtime_hours", "orders_completed", "orders_on_time", "lead_time_days", "material_availability_pct", "material_wastage_pct", "energy_kwh")]
        clean = clean.rename(columns={"_row": "source_row"})
        rows = []
        for rec in clean.to_dict("records"):
            r = {}
            for c in cols:
                val = rec.get(c)
                if val is None or (isinstance(val, float) and np.isnan(val)) or val is pd.NaT:
                    r[c] = None
                elif c == "date":
                    r[c] = pd.Timestamp(val).date()
                elif c in ("plant_id", "product_id", "source_row"):
                    r[c] = int(val)
                else:
                    r[c] = float(val)
            r["dataset_id"], r["upload_id"] = ds.id, up.id
            rows.append(r)
        db.bulk_insert_mappings(ProductionRecord, rows)
        up.dataset_id, up.status = ds.id, "imported"
        up.imported_count, up.skipped_count = len(rows), v["counts"]["total_rows"] - len(rows)
        up.mapping, up.validation_summary = mapping, {"counts": v["counts"], "issues_by_code": v["issues_by_code"], "intake": v["intake"], "notes": v["notes"][:40],
                                                             "answers": [{"question": a["what"], "answer": a[a["answer"] or "no"]} for a in v["questions"]]}
        db.add(AuditLog(action="dataset_import", actor=actor, detail={"upload_id": up.id, "dataset_id": ds.id, "file": up.file_name,
                                                                        "imported": len(rows), "appended": bool(append_to),
                                                                        "new_plants": sorted(v["new_plants"])[:200] if create_missing else [], "new_products": sorted(v["new_products"])[:200] if create_missing else []}))
        db.flush()
    except Exception:
        failed(db, uid)
        raise
    return {"dataset_id": ds.id, "upload_id": up.id, "imported": len(rows), "skipped": up.skipped_count,
            "appended_to_existing": bool(append_to), "counts": v["counts"], "questions": v["questions"]}
