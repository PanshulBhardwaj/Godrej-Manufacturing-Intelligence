"""Questions about an untidy production file.

The app corrects by itself only what cannot be read in two ways. Everything else becomes a question with two answers:
`yes` and `no` say in plain words what each answer does. Questions marked `must` block the import until a person has answered.
Until then the preview uses the answer in `suggest`. Nothing here changes how plants are scored.
"""
from __future__ import annotations

import difflib
import re

import pandas as pd

from . import ingestion as ing

UNIT = {**{f: "hours" for f in ("scheduled_hours", "downtime_hours", "maintenance_downtime_hours")}, "lead_time_days": "days", "energy_kwh": "kwh"}
MONEY = ("total_cost", "unit_cost", "target_unit_cost", "energy_cost", "labor_cost")
COUNT = ("produced_qty", "planned_qty", "rejected_qty", "capacity_available")
HEAD = {"money": [(r"\blakhs?\b|\blacs?\b", 1e5, "lakh", "rupees"), (r"\bcrores?\b|\bcr\b", 1e7, "crore", "rupees"), (r"['’]?\b000s?\b|\bthousands?\b", 1e3, "thousands", "rupees")],
        "count": [(r"['’]?\b000s?\b|\bthousands?\b", 1e3, "thousands", "units"), (r"\blakhs?\b|\blacs?\b", 1e5, "lakh", "units"), (r"\bdozens?\b", 12, "dozens", "units")],
        "hours": [(r"\bmins?\b|\bminutes?\b", 1 / 60, "minutes", "hours")], "kwh": [(r"\bmwh\b", 1e3, "MWh", "kWh"), (r"\blakh units\b", 1e5, "lakh units", "kWh")]}
SUMMED = ("produced_qty", "rejected_qty", "total_cost", "energy_cost", "labor_cost", "downtime_hours", "maintenance_downtime_hours", "orders_completed", "orders_on_time", "energy_kwh")
FAR = 5.0                        # five times the usual level: the same limit as in the other importers
def _f(x: float) -> str:
    return f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.4g}"


n_ = lambda k, one, many=None: f"{k:,} {one if k == 1 else many or one + 's'}"


class Asks:
    def __init__(self, answers: dict | None):
        self.answers, self.items = answers or {}, []

    def ask(self, id_: str, field: str, what: str, yes: str, no: str, *, suggest: str = "yes", must: bool = True, rows=None, count: int = 0) -> bool:
        got = self.answers.get(id_)
        got = got if got in ("yes", "no") else None
        self.items.append({"id": id_, "field": field, "what": what, "yes": yes, "no": no, "suggest": suggest, "must": must, "answer": got,
                           "rows": [int(r) for r in (rows if rows is not None else [])][:8], "count": int(count)})
        return (got or (suggest if must else "no")) == "yes"

    def open(self) -> list[str]:
        return [a["id"] for a in self.items if a["must"] and not a["answer"]]


def _kind(f: str) -> str | None:
    return "money" if f in MONEY else "count" if f in COUNT else UNIT.get(f)


def _num_blank(s: pd.Series) -> pd.Series:
    return s.map(lambda v: ing.is_blank(v, True)).astype(bool)


# ---------------- before the values are read ----------------
def fill_down(std: pd.DataFrame, q: Asks, info: list) -> pd.DataFrame:
    """A name written once per block, as merged cells leave it."""
    for f in ("plant", "product", "date"):
        if f not in std:
            continue
        empty = std[f].map(ing.is_blank).astype(bool)
        others = (~std.drop(columns=["_row", f]).map(ing.is_blank)).sum(axis=1) >= 2
        hole = empty & others
        if not len(std) or empty.iloc[0] or hole.mean() < 0.3 or hole.sum() < 3:
            continue
        lab = ing.FIELDS[f]["label"].lower()
        if q.ask(f"fill:{f}", f, f"The {lab} is written only in the first row of each block. {n_(int(hole.sum()), 'row')} below have an empty cell.",
                 f"Use the {lab} from above", "Leave them empty" + (". Those rows are then left out" if f != "product" else ""), rows=std._row[hole], count=hole.sum()):
            std[f] = std[f].where(~empty).ffill().where(others | ~empty)
            info.append(f"The {lab} was copied down into {n_(int(hole.sum()), 'empty cell')}.")
    return std


def dates(std: pd.DataFrame, q: Asks, info: list) -> pd.Series:
    s = std["date"]
    order, d = ing.date_order(s), ing.parse_dates(s)
    is_text = s.map(lambda v: isinstance(v, str)).astype(bool)
    slash = is_text & s.map(lambda v: bool(ing._DMY.fullmatch(str(v).strip()))).astype(bool)
    real = s.map(lambda v: hasattr(v, "year")).astype(bool)
    if order == "month":
        info.append("The dates are written month first (07/14/2026 is 14 July). They were read that way.")
    elif order == "mixed":
        amb = slash & s.map(lambda v: (lambda m: bool(m) and int(m[1]) <= 12 and int(m[2]) <= 12 and m[1] != m[2])(ing._DMY.fullmatch(str(v).strip()))).astype(bool)
        if amb.any():
            ex = str(s[amb].iloc[0]).strip()
            as_day, as_month = pd.to_datetime(ex, dayfirst=True), pd.to_datetime(ex, dayfirst=False)
            if not q.ask("date_order", "date", f"Some dates are written day first and others month first. {n_(int(amb.sum()), 'date')} can be read both ways, for example {ex}.", f"Day first: {as_day:%d %B %Y}".replace(": 0", ": "), f"Month first: {as_month:%d %B %Y}".replace(": 0", ": "), rows=std._row[amb], count=amb.sum()):
                d[amb] = [pd.to_datetime(str(v).strip(), dayfirst=False, errors="coerce") for v in s[amb]]
    elif order == "open" and slash.mean() > 0.5:
        info.append(f"No date in this file proves whether the day or the month comes first. They were read day first: {str(s[slash].iloc[0]).strip()} is {d[slash].iloc[0]:%d %B %Y}.")
    # Excel with American settings: 05/07 became 7 May, and 14/07 stayed text
    if real.any() and slash.any() and order in ("day", "mixed") and s[real].map(lambda v: v.day <= 12).all() and s[slash].map(lambda v: int(ing._DMY.fullmatch(str(v).strip())[1]) > 12).all():
        turned = pd.Series([pd.Timestamp(year=v.year, month=v.day, day=v.month) for v in s[real]], index=s.index[real])
        spread = lambda x: (x.max() - x.min()).days
        fixed = d.copy(); fixed[real] = turned
        if spread(fixed.dropna()) < spread(d.dropna()):
            v0, t0 = s[real].iloc[0], turned.iloc[0]
            if q.ask("date_swapped", "date", f"Excel seems to have swapped day and month in {n_(int(real.sum()), 'date')}. The first one says {v0:%d %B %Y}.", f"Swap them back: {t0:%d %B %Y}", "Keep them as they are", rows=std._row[real], count=real.sum()):
                d = fixed
    return d


def lone_dates(std: pd.DataFrame, d: pd.Series, ok: pd.Series, q: Asks) -> pd.Series:
    """Dates far away from all others, usually a wrong year. Returns the rows to leave out."""
    none = pd.Series(False, index=d.index)
    x = d[ok & d.notna()].sort_values()
    if len(x) < 30:
        return none
    block = (x.diff().dt.days > 60).cumsum()
    size = block.map(block.value_counts()) / len(x)
    far = none.copy(); far[x.index[size < 0.05]] = True
    if not far.any() or far.mean() > 0.1:
        return none
    main = x[size >= 0.05]
    if not len(main):
        return none
    keep = q.ask("lone_dates", "date", f"{n_(int(far.sum()), 'row')} {'has a date' if far.sum() == 1 else 'have dates'} far away from the rest, for example {d[far].iloc[0]:%d %B %Y}. The other rows run from {main.min():%d %B %Y} to {main.max():%d %B %Y}. Often the year is mistyped.",
                 "The dates are right, keep them", "Leave these rows out", suggest="no", rows=std._row[far], count=far.sum())
    return none if keep else far


def names(std: pd.DataFrame, f: str, key: pd.Series, known: dict, label: dict, create: bool, q: Asks) -> pd.Series:
    """Misspelt names. Numbers in a name must be equal, so 'Plant 1' never becomes 'Plant 2'."""
    digits = lambda t: re.findall(r"\d+", t)
    squeeze = lambda t: re.sub(r"\b(plant|plnt|factory|unit|works)\b", "", t).replace(" ", "")
    pool: dict[str, int] = {}
    for k, v in known.items():
        if len(k) > 3:
            pool.setdefault(k, v); pool.setdefault(squeeze(k), v)
    found: dict[str, int] = {}
    for w in sorted({w for w in key if w and w not in known}):
        near = [k for t in {w, squeeze(w)} for k in difflib.get_close_matches(t, [p for p in pool if digits(p) == digits(t)], 4, 0.84)]
        ids = {pool[k] for k in near}
        if len(w) > 3 and not ids:                                       # 'Expert Rich Creme' for 'Godrej Expert Rich Creme'
            ids = {v for k, v in known.items() if len(w.split()) >= 2 and set(w.split()) < set(k.split()) and digits(k) == digits(w)}
        if len(ids) == 1:
            found[w] = ids.pop()
    if not found:
        return key
    hit = key.isin(list(found))
    shown = {}
    for i in std.index[hit]:
        shown.setdefault((str(std[f][i]).strip(), label[found[key[i]]]), []).append(i)
    pairs = "; ".join(f"'{a}' is {b} ({len(r)})" for (a, b), r in sorted(shown.items(), key=lambda x: -len(x[1]))[:12]) + (f"; and {len(shown) - 12} more" if len(shown) > 12 else "")
    what = "plant" if f == "plant" else "product"
    if q.ask(f"names:{f}", f, f"{n_(int(hit.sum()), 'row')} {'has a' if hit.sum() == 1 else 'have'} {what} name{'' if hit.sum() == 1 else 's'} that look{'s' if hit.sum() == 1 else ''} misspelt. Read like this? {pairs}.", "Yes, these are the same", f"No, {'create them as new ' + what + 's' if create else 'leave these rows out'}", must=create or bool(hit.mean() >= 0.01), rows=std._row[hit], count=hit.sum()):
        first = {}
        for k, v in known.items():
            first.setdefault(v, k)
        key = key.map(lambda w: first[found[w]] if w in found else w)
    return key


# ---------------- reading numbers ----------------
def number(std: pd.DataFrame, f: str, col: str, q: Asks, info: list) -> tuple[pd.Series, pd.Series]:
    unit, lab, s = UNIT.get(f), ing.FIELDS[f]["label"], std[f]
    if ing.comma_decimals(s) == "comma":
        info.append(f"{lab}: the comma is the decimal sign in this column (1.234,56).")
    v, bad = ing.parse_numbers(s, unit)
    let = bad & s.map(lambda x: isinstance(x, str) and bool(ing.LETTERS.fullmatch(x.strip()))).astype(bool)
    if let.any():
        fix = s[let].map(lambda x: re.sub(r"[oO]", "0", re.sub(r"[lI]", "1", x)))
        w, b2 = ing.parse_numbers(pd.concat([s[~bad].astype(object), fix]).reindex(s.index[~bad].append(s.index[let])), unit)
        good = let & ~b2.reindex(s.index, fill_value=True)
        if good.any():
            i = s.index[good][0]
            if q.ask(f"letters:{f}", f, f"{lab}: {n_(int(good.sum()), 'value')} {'has' if good.sum() == 1 else 'have'} a letter where a digit belongs, for example '{s[i]}'.", f"Read it as {_f(w[i])}, and the others the same way", "Treat them as unreadable", rows=std._row[good], count=good.sum()):
                v[good], bad = w[good], bad & ~good
    for rx, k, a, b in HEAD.get(_kind(f) or "", []):
        if re.search(rx, str(col).lower()):
            i = v.first_valid_index()
            if i is not None and q.ask(f"unit:{f}", f, f"The heading '{col}' says {a}. The app calculates in {b}.", f"Convert to {b}: {_f(v[i])} becomes {_f(v[i] * k)}", f"Do not convert, the figures are already in {b}", count=v.notna().sum()):
                v = v * k
            break
    return v, bad


def unreadable(std: pd.DataFrame, unread: dict, ok: pd.Series, q: Asks) -> bool:
    """One bad cell in an optional column: must it cost the whole day?"""
    hit = pd.concat([b for b, _ in unread.values()], axis=1).any(axis=1) & ok
    if not hit.any():
        return False
    f, (b, was) = next((f, x) for f, x in unread.items() if (x[0] & hit).any())
    where = ", ".join(ing.FIELDS[x]["label"].lower() for x in unread)
    return q.ask("unreadable", f, f"{n_(int(hit.sum()), 'row')} {'has a cell' if hit.sum() == 1 else 'have cells'} that cannot be read ({where}), for example '{was[(b & hit)].iloc[0]}'. The production figure in {'that row' if hit.sum() == 1 else 'those rows'} is fine.",
                 "Leave only those cells empty and use the rest of the row", "Leave the whole rows out", must=bool(hit.mean() >= 0.01), rows=std._row[hit], count=hit.sum())


def scales(std: pd.DataFrame, q: Asks, mapping: dict) -> None:
    """A whole column in another unit than its heading says. It is only asked when another column of the same file proves the size is wrong."""
    asked = {a["id"] for a in q.items}
    has = lambda *c: all(x in std for x in c)
    if has("downtime_hours", "scheduled_hours") and "unit:downtime_hours" not in asked:
        r = std[std.downtime_hours.notna() & (std.scheduled_hours > 0)]
        if len(r) >= 10 and (r.downtime_hours > r.scheduled_hours).mean() > 0.2 and (r.downtime_hours / 60 <= r.scheduled_hours).mean() > 0.95:
            if q.ask("scale:downtime_hours", "downtime_hours", f"Downtime is longer than the planned hours in {(r.downtime_hours > r.scheduled_hours).mean() * 100:.0f}% of the rows. The column is probably in minutes, not hours.", f"It is minutes: {r.downtime_hours.iloc[0]:,.4g} becomes {r.downtime_hours.iloc[0] / 60:,.3g} hours", "It is really hours, keep it", count=len(r)):
                std["downtime_hours"] /= 60
    near = lambda x, opts: next((k for k in opts if k / 2 <= x <= k * 2), None)
    base = next((c for c in ("capacity_available", "planned_qty") if has(c)), None)
    if base and "unit:produced_qty" not in asked and "unit:" + base not in asked:
        r = std[(std.produced_qty > 0) & (std[base] > 0)]
        k = near(float((r[base] / r.produced_qty).median()), (1e3, 1e5)) if len(r) >= 10 else None
        word = {1e3: "thousands", 1e5: "lakh"}.get(k)
        if k and q.ask("scale:produced_qty", "produced_qty", f"Production is about {k:,.0f} times smaller than {'the capacity' if base == 'capacity_available' else 'the plan'}. The column is probably in {word}.", f"It is {word}: multiply by {k:,.0f}", "It is single units, keep it", count=len(r)):
            std["produced_qty"] *= k
    # production was converted; were the rejects written in the same unit?
    k = next((v for a in q.items if a["field"] == "produced_qty" and a["id"] in ("unit:produced_qty", "scale:produced_qty") and (a["answer"] or a["suggest"]) == "yes" for v in (1e3, 1e5, 12) if f"{v:,.0f}" in a["what"] or {1e3: "thousands", 1e5: "lakh", 12: "dozens"}[v] in a["what"]), None)
    if k and has("rejected_qty") and "unit:rejected_qty" not in asked:
        r = std[(std.produced_qty > 0) & (std.rejected_qty > 0)]
        now = float((r.rejected_qty / r.produced_qty).median()) if len(r) >= 10 else 0
        if 0 < now < 0.5 / k and q.ask("scale:rejected_qty", "rejected_qty", f"Production was converted. The rejected units then are only {now * 100:.2g}% of production; in the same unit they would be {now * k * 100:.2g}%.", f"Rejects are in the same unit: multiply by {k:,.0f} too", "Rejects are single units, keep them", count=len(r)):
            std["rejected_qty"] *= k
    if has("target_unit_cost", "total_cost") and not {"unit:total_cost", "unit:target_unit_cost", "unit:produced_qty"} & asked:
        r = std[(std.produced_qty > 0) & (std.total_cost > 0) & (std.target_unit_cost > 0)]
        k = near(float((r.target_unit_cost * r.produced_qty / r.total_cost).median()), (1e3, 1e5, 1e7)) if len(r) >= 10 else None
        word = {1e3: "thousands of rupees", 1e5: "lakh", 1e7: "crore"}.get(k)
        if k and q.ask("scale:total_cost", "total_cost", f"The cost per unit is about {k:,.0f} times smaller than the target cost. The column is probably in {word}.", f"It is {word}: multiply by {k:,.0f}", "It is rupees, keep it", count=len(r)):
            std["total_cost"] *= k
    f = "material_availability_pct"
    if has(f):
        x = std[f].dropna(); low = (std[f] > 0) & (std[f] <= 1)
        if low.any() and len(x) and (x > 1).any() and x[x > 1].median() > 20:
            if q.ask("scale:" + f, f, f"Raw material availability: {n_(int(low.sum()), 'value')} {'lies' if low.sum() == 1 else 'lie'} between 0 and 1, while the others are around {x[x > 1].median():.0f}.", "They are fractions: 0.95 means 95%", "Keep them: 0.95 means less than one per cent", rows=std._row[low], count=low.sum()):
                std.loc[low, f] *= 100


def total_rows(std: pd.DataFrame, ok: pd.Series) -> pd.Series:
    """Rows that hold the sum of other rows but are not labelled as a total."""
    out = pd.Series(False, index=std.index)
    d = std[ok & std.produced_qty.notna() & std.date.notna() & std.plant_id.notna()]
    if len(d) < 10:
        return out
    typical = d.groupby("plant_id").produced_qty.transform("median")
    noname = d.product_id.isna() if d.product_id.notna().mean() >= 0.8 else pd.Series(False, index=d.index)
    cand = d.index[(noname | (d.produced_qty > FAR * typical)) & (d.produced_qty > 0)]
    if not len(cand) or len(cand) > 0.2 * len(d):
        return out
    rest = d.drop(index=cand)
    month = rest.date.dt.to_period("M")
    for i in cand:
        r = d.loc[i]
        mine = rest[rest.plant_id == r.plant_id]
        groups = [mine, mine[month[mine.index] == r.date.to_period("M")], mine[mine.date == r.date], rest, rest[rest.date == r.date], rest[month == r.date.to_period("M")]]
        groups += [mine[mine["product_id"] == r.product_id]] if pd.notna(r.product_id) else []
        if any(len(g) >= 2 and abs(g.produced_qty.sum() - r.produced_qty) <= 0.005 * r.produced_qty for g in groups):
            out[i] = True
    return out


# ---------------- values far from the usual ----------------
def far_values(std: pd.DataFrame, ok: pd.Series, q: Asks) -> tuple[pd.Series, dict]:
    """-> rows to leave out (production is wrong), and {field: cells to empty}."""
    drop, empty = pd.Series(False, index=std.index), {}
    g = [std.plant_id, std.product_id.fillna(-1)]

    def far(x):
        x = x.where(ok & (x > 0))
        med, cnt = x.groupby(g).transform("median"), x.groupby(g).transform("count")
        r = x / med
        return ((r > FAR) | (r < 1 / FAR)) & (cnt >= 12), med
    for f in ("produced_qty", "planned_qty", "capacity_available", "total_cost", "energy_cost", "labor_cost"):
        if f not in std:
            continue
        x = std[f]
        if f in ("total_cost", "energy_cost", "labor_cost"):           # cost follows output, so it is judged per unit
            x = (x / std.produced_qty.where(std.produced_qty > 0)).where(~drop)
        hit, med = far(x)
        if not hit.any():
            continue
        i, lab = std.index[hit][0], ing.FIELDS[f]["label"]
        usual = med[i] * (std.produced_qty[i] if f in ("total_cost", "energy_cost", "labor_cost") else 1)
        ratio = x[i] / med[i]
        size = f"{ratio:,.0f} times as much" if ratio > 1 else f"{1 / ratio:,.0f} times less"
        if f == "produced_qty":
            if not q.ask("far:" + f, f, f"{lab}: {n_(int(hit.sum()), 'value')} {'is' if hit.sum() == 1 else 'are'} far from the usual level of that plant and product. For example row {std._row[i]}: {_f(std[f][i])}, when {_f(usual)} is usual ({size}).", "These values are right, keep them", "Leave these rows out", suggest="no", rows=std._row[hit], count=hit.sum()):
                drop |= hit
        elif not q.ask("far:" + f, f, f"{lab}: {n_(int(hit.sum()), 'value')} {'is' if hit.sum() == 1 else 'are'} far from the usual level of that plant and product. For example row {std._row[i]}: {_f(std[f][i])}, when about {_f(usual)} is usual ({size}).", "These values are right, keep them", "Empty these cells, keep the rest of the row", suggest="no", rows=std._row[hit], count=hit.sum()):
            empty[f] = hit
    return drop, empty


def unit_gap(d: pd.DataFrame) -> list[dict]:
    """Plants whose cost per unit is several times that of the others for the same products. d: plant, product, produced_qty, total_cost."""
    if "total_cost" not in d or "product" not in d:
        return []
    x = d[(d.produced_qty > 0) & (d.total_cost > 0) & d["product"].notna()]
    u = (x.total_cost / x.produced_qty).groupby([x["product"], x.plant]).median().unstack()
    if u.shape[1] < 2:
        return []
    out = []
    for p in u.columns:
        r = (u[p] / u.drop(columns=p).median(axis=1)).dropna()
        if len(r) and ((r > FAR).all() or (r < 1 / FAR).all()):
            out.append({"plant": p, "ratio": float(r.median())})
    # with two plants each looks odd to the other; name the one, not both
    return out[:1] if len(out) == 2 and u.shape[1] == 2 else out


def other_units(std: pd.DataFrame, ok: pd.Series, label: dict, q: Asks) -> pd.Series:
    """One plant that counts in boxes while the others count pieces."""
    out = pd.Series(False, index=std.index)
    if "total_cost" not in std or std.product_id.isna().all():
        return out
    d = std[ok & std.plant_id.notna()]
    x = pd.DataFrame({"plant": d.plant_id.astype(int), "product": d.product_id, "produced_qty": d.produced_qty, "total_cost": d.total_cost})
    for g in unit_gap(x):
        mine, name = ok & (std.plant_id == g["plant"]), label.get(g["plant"], "This plant")
        r = f"{g['ratio']:,.0f} times as much" if g["ratio"] > 1 else f"{1 / g['ratio']:,.0f} times less"
        if not q.ask(f"plant_unit:{g['plant']}", "produced_qty", f"{name}: one unit costs {r} as at the other plants for the same products.".replace("less as at", "less than at") + " This plant probably counts something else, for example boxes instead of pieces, or gives its cost in another unit.",
                     "The figures are right, keep them", f"Leave {name} out until the unit is known", suggest="no", rows=std._row[mine], count=mine.sum()):
            out |= mine
    return out


def stuck(d: pd.DataFrame, least: int = 15) -> list[dict]:
    """The same figure for weeks: a dead meter or copied rows. d: date, plant, product (optional) and numbers."""
    out, groups = [], None
    for f, lab in (("downtime_hours", "Downtime"), ("rejected_qty", "Rejected quantity"), ("total_cost", "Total cost"), ("produced_qty", "Production"), ("energy_kwh", "Energy use"), ("lead_time_days", "Lead time")):
        if f not in d or d[f].notna().sum() < 30:
            continue
        if groups is None:
            groups = list(d.sort_values("date").groupby([d.plant, d["product"].astype(object).where(d["product"].notna(), "") if "product" in d else pd.Series("", index=d.index)]))
        runs = {}
        for (p, _), g in groups:
            v = g[f].dropna()
            if v.nunique() < 5:              # a column of round standard values is not a meter
                if v.nunique() > 1 or len(v) < least or v.iloc[0] == 0:
                    continue
            k = (v != v.shift()).cumsum()
            top = k[v > 0].value_counts()
            if len(top) and top.iloc[0] >= least:
                w = v[k == top.index[0]]
                if p not in runs or len(w) > runs[p][0]:
                    runs[p] = (len(w), float(w.iloc[0]))
        if len(runs) < max(2, d.plant.nunique()):      # the same everywhere is a standard value, not a fault
            out += [{"plant": p, "field": f, "label": lab, "days": n, "value": x} for p, (n, x) in runs.items()]
    return out


# ---------------- several rows for one day ----------------
def same_day(std: pd.DataFrame, raw: pd.DataFrame, mapping: dict, key: pd.Series, ok: pd.Series, q: Asks) -> tuple[pd.Series, pd.DataFrame | None, int]:
    """-> rows that are plain copies or replaced, the added-up rows (index = first row of each day), and how many rows went into them."""
    none = pd.Series(False, index=std.index)
    k = key[ok]
    multi = k.duplicated(keep=False)
    if not multi.any():
        return none, None, 0
    used = [c for c in mapping if c in std and c not in ("date", "plant", "product")]
    vals = std.loc[k.index, used].astype(object).where(std.loc[k.index, used].notna(), "").astype(str).agg("|".join, axis=1) if used else pd.Series("", index=k.index)
    m = k.index[multi]
    part = None                                       # an unused column that tells the rows of one day apart: Shift, Line, Batch
    for c in sorted([c for c in raw.columns if c not in mapping.values()], key=lambda c: not re.search(r"shift|line|machine|batch|lot|brk", str(c), re.I)):
        t = raw[c].reindex(m).map(lambda v: "" if ing.is_blank(v) else ing._norm(v))
        if t.ne("").mean() > 0.95 and (re.search(r"shift|line|machine|batch|lot", str(c), re.I) or t.nunique() <= 24) and t.nunique() > 1:
            if not pd.Series(list(zip(k[m], t)), index=m).duplicated().mean() > 0.2:
                part = c; break
    tag = raw[part].reindex(k.index).map(lambda v: "" if ing.is_blank(v) else ing._norm(v)) if part is not None else pd.Series("", index=k.index)
    copy = pd.Series(list(zip(k, tag, vals)), index=k.index).duplicated()
    drop = none.copy(); drop[copy.index[copy]] = True
    k2 = k[~copy]
    again = k2.duplicated(keep=False)
    if not again.any():
        return drop, None, 0
    rows, days = again.sum(), k2[again].nunique()
    if part is not None or days / k2.nunique() >= 0.3:
        why = f"one per {ing._norm(part)}" if part is not None and re.search(r"shift|line|machine|batch|lot", str(part), re.I) else f"told apart by the column '{part}'" if part is not None else "with different figures"
        if q.ask("same_day", "date", f"{n_(int(days), 'day')} {'has' if days == 1 else 'have'} several rows for the same plant and product, {why}: {rows:,} rows in all.", "Add them up to one figure per day", f"Use only the first row of each day. {n_(int(rows - days), 'row')} left out", rows=std._row[k2.index[again]], count=rows):
            return drop, _add_up(std.loc[k2.index[again]], k2[again]), int(rows)
        drop[k2.index[k2.duplicated()]] = True
        return drop, None, 0
    i = k2.index[again]
    if q.ask("sent_again", "date", f"{n_(int(days), 'day')} {'appears' if days == 1 else 'appear'} twice with different figures, as if a corrected row was added later.", "Use the later row", "Use the first row", rows=std._row[i], count=rows, suggest="yes"):
        drop[k2.index[k2.duplicated(keep="last")]] = True
    else:
        drop[k2.index[k2.duplicated()]] = True
    return drop, None, 0


def _add_up(d: pd.DataFrame, key: pd.Series) -> pd.DataFrame:
    g, out = d.groupby(key, sort=False), {}
    w = d.produced_qty.fillna(0)
    made = g.produced_qty.sum()
    for c in d.columns:
        if c in SUMMED:
            out[c] = g[c].sum(min_count=1)
        elif c == "scheduled_hours":                    # 8 + 8 + 8, or 24 written three times
            a, b = g[c].sum(min_count=1), g[c].max()
            out[c] = a.where(a <= 24.5, b)
        elif c in ("capacity_available", "planned_qty"):  # per shift, or the day's figure written on each shift
            a, b = g[c].sum(min_count=1), g[c].max()
            daily = (b / made.where(made > 0)).median() >= 0.8
            out[c] = b if daily else a
        elif c in ing.NUM_FIELDS and c != "unit_cost":   # shares, days, prices: weighted by production
            ok = d[c].notna()
            top, base = (d[c] * w).where(ok).groupby(key, sort=False).sum(min_count=1), w.where(ok).groupby(key, sort=False).sum(min_count=1)
            out[c] = (top / base.where(base > 0)).fillna(g[c].mean())
        else:
            out[c] = g[c].first()
    r = pd.DataFrame(out)
    r.index = [x[0] for x in g.groups.values()]
    return r[d.columns]
