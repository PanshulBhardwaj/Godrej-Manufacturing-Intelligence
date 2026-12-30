"""Manpower cost: what people cost the company, by state, plant, department and kind of employment.

Three rules hold everywhere:
* Employer cost, not take-home pay. Monthly group totals only. No person is stored, and very small groups are not shown on their own.
* Nothing is counted twice. A contractor's invoice covers its own wages and overtime; a reported total only checks the parts; and the labour that is
  already inside manufacturing cost is compared with these figures, never added to it.
* Plants are compared fairly. They make different products, so cost per unit comes with a like-for-like figure for the same product mix.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Plant, ProductEconomics, ProductionRecord, Setting, WorkforceRecord
from . import analytics as an
from .allocation import inr
from .analytics import ApiError

PARTS = {"wages": ("Base wages", "Pay"), "allowances": ("Allowances", "Pay"), "overtime_cost": ("Overtime", "Overtime"), "bonus": ("Bonus and incentives", "Pay"), "employer_contributions": ("Employer contributions", "Employer cost"),
         "benefits": ("Benefits", "Employer cost"), "contract_invoices": ("Contract labour invoices", "Contract"), "training": ("Training", "Other"), "other": ("Other", "Other")}
IN_INVOICE = ["wages", "allowances", "overtime_cost", "bonus", "employer_contributions", "benefits"]      # what a contractor's invoice normally covers
DEPARTMENTS = ["Production", "Maintenance", "Quality assurance", "Warehousing", "Logistics", "Administration", "Procurement"]
DEFAULT = {"custom": [], "not_counted": [], "invoice_covers_all": True, "min_group": 5, "in_cost": ["Production"]}
REST = "Small groups together"
NUM = ["headcount", "hours", "overtime_hours", *PARTS, "payroll_total"]


# ---------------- settings ----------------
def setup(db: Session) -> dict:
    row = db.get(Setting, "manpower")
    return {**DEFAULT, **(row.value if row else {})}


def set_setup(db: Session, new: dict) -> dict:
    import re
    s = {**setup(db), **{k: v for k, v in new.items() if k in DEFAULT and v is not None}}
    if not isinstance(s["min_group"], int) or not 3 <= s["min_group"] <= 50:
        raise ApiError(422, "bad_group", "The smallest group shown must be between 3 and 50 people.")
    out, seen = [], {v[0].lower() for v in PARTS.values()}
    old = {c["key"]: c["label"] for c in setup(db)["custom"]}
    for c in s["custom"]:
        lab = str(c.get("label", "")).strip()[:60]
        if len(lab) < 2 or lab.lower() in seen:
            raise ApiError(422, "bad_category", f"The cost category '{lab}' is empty or exists already.")
        seen.add(lab.lower())
        key = c.get("key") if c.get("key") in old else "x_" + (re.sub(r"[^a-z0-9]+", "_", lab.lower()).strip("_") or "category")
        out.append({"key": key, "label": lab})
    if len(out) > 20 or len({c["key"] for c in out}) < len(out):
        raise ApiError(422, "bad_category", "Use at most 20 extra categories, each with a different name.")
    s["custom"] = out
    known = {*PARTS, *(c["key"] for c in out)}
    s["not_counted"] = [k for k in dict.fromkeys(s["not_counted"]) if k in known]
    s["in_cost"] = [str(d).strip()[:80] for d in s["in_cost"] if str(d).strip()][:30]
    row = db.get(Setting, "manpower") or Setting(key="manpower", value={})
    row.value = s
    db.add(row); db.commit()
    return s


def departments(db: Session, ds_id: int | None = None) -> list[str]:
    q = select(WorkforceRecord.department).distinct()
    return list(dict.fromkeys([*DEPARTMENTS, *setup(db)["in_cost"], *sorted(db.scalars(q.where(WorkforceRecord.dataset_id == ds_id) if ds_id else q))]))


def categories(s: dict) -> list[dict]:
    """Every cost category, in order, and whether it counts."""
    return [{"key": k, "label": v[0], "group": v[1], "counted": k not in s["not_counted"]} for k, v in PARTS.items()] + [{"key": c["key"], "label": c["label"], "group": "Added by you", "counted": c["key"] not in s["not_counted"]} for c in s["custom"]] + [{"key": "unsplit", "label": "Not broken down", "group": "Other", "counted": True}]


# ---------------- reading ----------------
def load(db: Session, ds_id: int, *, scope=None, plants=None, states=None, departments=None, categories_=None, start=None, end=None) -> pd.DataFrame:
    """One row per plant, month, department and category, with a total that counts every rupee once."""
    W = WorkforceRecord
    q = select(W.date, W.plant_id, Plant.name.label("plant"), Plant.state, W.department, W.category, *[getattr(W, c) for c in NUM], W.extra).join(Plant, Plant.id == W.plant_id).where(W.dataset_id == ds_id)
    for col, v in ((W.plant_id, scope), (W.plant_id, plants), (Plant.state, states), (W.department, departments), (W.category, categories_)):
        if v is not None:
            q = q.where(col.in_(v))
    if start:
        q = q.where(W.date >= start.replace(day=1))
    if end:
        q = q.where(W.date <= end)
    d = pd.DataFrame(db.execute(q).all(), columns=["date", "plant_id", "plant", "state", "department", "category", *NUM, "extra"])
    s = setup(db)
    own = [c["key"] for c in s["custom"]]
    for c in NUM:
        d[c] = pd.to_numeric(d[c], errors="coerce").astype(float)
    for c in own:
        d[c] = [float((x or {}).get(c)) if (x or {}).get(c) is not None else np.nan for x in d.extra]
    d["state"] = d.state.where(d.state.notna(), "State not on file")
    d["m"] = pd.to_datetime(d.date).dt.to_period("M")
    parts = [*PARTS, *own]
    d["inside"] = 0.0
    if s["invoice_covers_all"] and len(d):
        inv = d.contract_invoices.fillna(0) > 0
        d.loc[inv, "inside"] = d.loc[inv, IN_INVOICE].fillna(0).sum(axis=1)
        d.loc[inv, IN_INVOICE] = np.nan                                  # already in the invoice
    has = d[parts].notna().any(axis=1) if len(d) else pd.Series(dtype=bool)
    d["unsplit"] = d.payroll_total.where(~has, np.nan) if len(d) else np.nan
    counted = [c for c in parts if c not in s["not_counted"]]
    d["total"] = d[[*counted, "unsplit"]].astype(float).sum(axis=1, min_count=1) if len(d) else np.nan
    return d.drop(columns=["extra"])


def production(db: Session, ds_id: int, scope=None) -> pd.DataFrame:
    """Output, running hours, cost and contribution per plant and month, from the production records."""
    R = ProductionRecord
    q = select(R.date, R.plant_id, R.product_id, R.produced_qty, R.rejected_qty, R.scheduled_hours, R.downtime_hours, R.total_cost, R.labor_cost).where(R.dataset_id == ds_id)
    if scope is not None:
        q = q.where(R.plant_id.in_(scope))
    p = pd.DataFrame(db.execute(q).all(), columns=["date", "plant_id", "pid", "made", "rej", "sched", "down", "cost", "labour"])
    for c in ("made", "rej", "sched", "down", "cost", "labour"):
        p[c] = pd.to_numeric(p[c], errors="coerce").astype(float)
    price = {e.product_id: float(e.net_selling_price) for e in db.scalars(select(ProductEconomics)) if e.net_selling_price is not None}
    p["m"] = pd.to_datetime(p.date).dt.to_period("M")
    p["run"] = p.sched - p.down.fillna(0)
    p["contrib"] = p.pid.map(price) * (p.made - p.rej.fillna(0)) - p.cost
    return p


def _pm(p: pd.DataFrame) -> pd.DataFrame:
    if p.empty:
        return pd.DataFrame(columns=["plant_id", "m", "made", "run", "cost", "labour", "contrib", "rej"])
    full = lambda s: s.sum() if s.notna().all() else np.nan
    return p.groupby(["plant_id", "m"]).agg(made=("made", lambda s: s.sum(min_count=1)), run=("run", full), cost=("cost", full), labour=("labour", full), contrib=("contrib", full), rej=("rej", lambda s: s.sum(min_count=1))).reset_index()


# ---------------- figures of one selection ----------------
def _div(a, b, k=1.0):
    return float(a) / float(b) * k if a is not None and b is not None and pd.notna(a) and pd.notna(b) and b > 0 else None


def people(g: pd.DataFrame) -> float | None:
    """Average number of people a month. Empty if any group has no count: a partial count would flatter the averages."""
    return None if g.empty or g.headcount.isna().any() else float(g.groupby("m").headcount.sum().mean())


def _key(g: pd.DataFrame) -> np.ndarray:
    """Plant and month as one number."""
    return g.plant_id.to_numpy(dtype="int64") * 100_000 + g.m.array.asi8 if len(g) else np.empty(0, dtype="int64")


def figures(g: pd.DataFrame, pm: pd.DataFrame, cats: list[str]) -> dict:
    """All measures for one selection. Per-unit figures use only plant-months that have both manpower and production data."""
    n, k = people(g), _key(g)
    v = {c: g[c].to_numpy(dtype=float) for c in ("total", "headcount", "hours", "overtime_hours", "overtime_cost")}
    add = lambda x: float(np.nansum(x))
    full = lambda x: float(x.sum()) if len(x) and not np.isnan(x).any() else None
    total, cat = add(v["total"]), g.category.to_numpy()
    if len(pm):
        made = pm.made.to_numpy(dtype=float)
        with np.errstate(invalid="ignore"):
            j = np.isin(_key(pm), k) & (made > 0)
        s = lambda c: full(pm[c].to_numpy(dtype=float)[j])
        both = np.isin(k, _key(pm)[j])
    else:
        s, both = lambda c: None, np.zeros(len(g), dtype=bool)
    t2 = add(v["total"][both]) if both.any() else None
    contract, perm = add(v["total"][cat == "Contract"]), add(v["total"][cat == "Permanent"])
    z, known_ot = ~(np.isnan(v["hours"]) | np.isnan(v["overtime_hours"])), ~np.isnan(v["overtime_cost"])
    ot, units = add(v["overtime_cost"]) if known_ot.any() else None, s("made")
    return {"total": total, "months": int(g.m.nunique()), "people": n, "per_person_month": _div(total, add(v["headcount"])) if n is not None else None, "permanent": perm, "contract": contract,
            "other_groups": total - contract - perm, "contract_share": _div(contract, total), "overtime": ot, "overtime_share": _div(ot, add(v["total"][known_ot])) if ot is not None else None,
            "overtime_hours_share": _div(add(v["overtime_hours"][z]), add(v["hours"][z])) if z.any() else None, "hours": full(v["hours"]), "units": units, "per_unit": _div(t2, units), "hours_per_unit": _div(full(v["hours"][both]), units), "units_per_person": _div(units, full(v["headcount"][both])),
            "per_running_hour": _div(t2, s("run")), "of_making_cost": _div(t2, s("cost")), "of_contribution": _div(t2, s("contrib")), "parts": {c: float(g[c].sum()) for c in cats if c in g and g[c].notna().any()}}


# ---------------- privacy ----------------
def _smallest(x: pd.DataFrame) -> float:
    """The fewest people the group had in any month. An unknown number counts as none."""
    return 0.0 if x.empty or x.headcount.isna().any() else float(x.groupby("m").headcount.sum().min())


def _merge(x: pd.DataFrame, col: str, least: int) -> set:
    """The groups that must be shown as one: every small one, and the next smallest until the whole is large enough. One group alone is never hidden, because it could be worked out from the total."""
    size = {k: _smallest(y) for k, y in x.groupby(col)}
    order = sorted(size, key=lambda k: (size[k], str(k)))
    hide = [k for k in order if size[k] < least]
    rest = [k for k in order if k not in hide]
    while hide and rest and (len(hide) < 2 or _smallest(x[x[col].isin(hide)]) < least):
        hide.append(rest.pop(0))
    return set(hide) if len(size) > 1 else set()


def protect(g: pd.DataFrame, least: int) -> pd.DataFrame:
    """Small groups are put together once, right after reading and before any sum or filter. Every table and every filter is then made of the same groups of at least `least` people,
    so nothing can be found by subtracting one view from another. A plant that is smaller than that as a whole is left out."""
    if g.empty:
        return g.assign(hidden=False)
    g = g.copy()
    g["hidden"] = False
    small = [k for k, x in g.groupby("plant_id") if _smallest(x) < least]
    g = g[~g.plant_id.isin(small)].copy()
    for _, x in g.groupby("plant_id"):
        h = _merge(x, "department", least)
        g.loc[x.index[x.department.isin(h)], ["department", "hidden"]] = [REST, True]
    for _, x in g.groupby(["plant_id", "department"]):
        h = _merge(x, "category", least)
        i = x.index[x.category.isin(h)]
        g.loc[i, ["category", "hidden"]] = [REST, True]
        if len(i):                                       # the kinds of cost would give the split away again
            cols = [c for c in [*PARTS, *[q for q in g.columns if q.startswith("x_")]] if c in g]
            g.loc[i, "unsplit"] = g.loc[i, "total"]; g.loc[i, cols] = np.nan; g.loc[i, "inside"] = 0.0
    return g


def _pick(g: pd.DataFrame, plants=None, states=None, departments=None, categories_=None, start=None, end=None) -> pd.DataFrame:
    for col, v in (("plant_id", plants), ("state", states), ("department", departments), ("category", categories_)):
        if v:
            g = g[g[col].isin(v)]
    if start:
        g = g[g.m >= pd.Period(start, "M")]
    return g[g.m <= pd.Period(end, "M")] if end else g


# ---------------- fair comparison ----------------
def like_for_like(p: pd.DataFrame) -> dict:
    """Labour cost against what the same products cost in labour on average at all plants that make them. 1.00 = average. Uses the labour inside manufacturing cost."""
    d = p[p.pid.notna() & p.labour.notna() & (p.made > 0)] if len(p) else p
    if d.empty:
        return {}
    t = d.groupby(["plant_id", "pid"])[["made", "labour"]].sum().reset_index()
    t["plants"] = t.groupby("pid").plant_id.transform("nunique")
    net = t.groupby("pid")[["labour", "made"]].sum()
    t["rate"] = t.pid.map(net.labour / net.made)
    out = {}
    for pid, g in t.groupby("plant_id"):
        c = g[g.plants > 1]
        out[int(pid)] = {"index": _div(c.labour.sum(), (c.made * c.rate).sum()), "covers": float(c.made.sum() / g.made.sum())} if len(c) else {"index": None, "covers": 0.0}
    return out


def reconcile(g: pd.DataFrame, pm: pd.DataFrame, s: dict) -> dict:
    """How the manpower figures relate to the labour that manufacturing cost already contains."""
    inside = [d.lower() for d in s["in_cost"]]
    w = g[g.department.str.lower().isin(inside)]
    base = {"departments": s["in_cost"], "outside": float(g[~g.department.str.lower().isin(inside)].total.sum())}
    if pm.empty or pm.labour.isna().all():
        return {**base, "known": False, "text": "Production records do not show labour separately. It is assumed to be inside manufacturing cost, so manpower cost is never added to it."}
    j = w.groupby(["plant_id", "m"]).total.sum().reset_index().merge(pm[pm.labour.notna()], on=["plant_id", "m"])
    a, b = float(j.total.sum()), float(j.labour.sum())
    gap = a / b - 1 if b else None
    rows = [{"plant_id": int(k), "manpower": float(x.total.sum()), "in_cost": float(x.labour.sum()), "gap": float(x.total.sum() / x.labour.sum() - 1) if x.labour.sum() else None} for k, x in j.groupby("plant_id")]
    return {**base, "known": True, "manpower": a, "in_cost": b, "gap": gap, "plants": rows, "text": f"Manufacturing cost already contains {inr(b)} of labour. The {', '.join(s['in_cost'])} manpower records for the same months show {inr(a)}" + (f", {abs(gap) * 100:.1f}% {'more' if gap > 0 else 'less'}" if gap is not None and abs(gap) >= 0.001 else "") + ". The two describe the same people, so they are compared and never added."}


# ---------------- change ----------------
def change(g: pd.DataFrame, pm: pd.DataFrame, n: int = 3) -> dict | None:
    """The latest months against the same number of months before."""
    ms = sorted(g.m.unique())
    n = min(n, len(ms) // 2)
    if n < 1:
        return None
    a, b = ms[-2 * n:-n], ms[-n:]
    f0, f1 = (figures(g[g.m.isin(x)], pm, []) for x in (a, b))
    ch = lambda k: f1[k] / f0[k] - 1 if f0[k] and f1[k] is not None else None
    return {"months": n, "before": [str(a[0]), str(a[-1])], "now": [str(b[0]), str(b[-1])], "total": ch("total"), "units": ch("units"), "per_unit": ch("per_unit"), "people": ch("people"), "per_person": ch("per_person_month"), "output_per_person": ch("units_per_person"),
            "overtime_share": f1["overtime_share"] - f0["overtime_share"] if f0["overtime_share"] is not None and f1["overtime_share"] is not None else None, "was": f0, "is": f1}


def why(g: pd.DataFrame, pm: pd.DataFrame, by=("department", "category"), n: int = 3) -> dict | None:
    """Split the change of the total into fewer or more people and cost per person, and name the groups and cost categories behind it."""
    c = change(g, pm, n)
    if not c:
        return None
    ms = sorted(g.m.unique())
    a, b = g[g.m.isin(ms[-2 * c["months"]:-c["months"]])], g[g.m.isin(ms[-c["months"]:])]
    k, t0, t1 = c["months"], c["was"]["total"], c["is"]["total"]
    p0, p1, r0, r1 = c["was"]["people"], c["is"]["people"], c["was"]["per_person_month"], c["is"]["per_person_month"]
    out = {**c, "monthly": (t1 - t0) / k}
    if None not in (p0, p1, r0, r1):
        out["from_people"], out["from_rate"] = (p1 - p0) * (r0 + r1) / 2, (r1 - r0) * (p0 + p1) / 2
    x = (b.groupby(list(by)).total.sum().subtract(a.groupby(list(by)).total.sum(), fill_value=0) / k).sort_values(key=abs, ascending=False)
    out["groups"] = [{**dict(zip(by, i if isinstance(i, tuple) else (i,))), "monthly": float(v)} for i, v in x.head(6).items() if abs(v) >= 1]
    parts = [p for p in [*PARTS, "unsplit", *[q for q in g.columns if q.startswith("x_")]] if p in g]
    y = ((b[parts].sum() - a[parts].sum()) / k).sort_values(key=abs, ascending=False)
    out["parts"] = [{"key": i, "monthly": float(v)} for i, v in y.items() if abs(v) >= 1]
    return out


# ---------------- the screen ----------------
def overview(db: Session, dataset_id: int | None, *, scope=None, detailed: bool = False, plants=None, states=None, departments_=None, categories_=None, start=None, end=None, profit: bool = True) -> dict:
    ds, s = an.resolve_dataset(db, dataset_id), setup(db)
    base = {"dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "setup": s, "categories": categories(s), "detailed": detailed}
    every = raw = load(db, ds.id, scope=scope)
    if not detailed:
        every = protect(raw, s["min_group"])
    if raw.empty:
        return {**base, "enough": False, "why": "No manpower data is loaded for this dataset. Import monthly totals per plant, department and employee category under Data."}
    if every.empty:
        return {**base, "enough": False, "protected": True, "why": f"Fewer than {s['min_group']} people are covered, or their number is not given, so no figures are shown. That protects single salaries."}
    opts = {"states": sorted(every.state.unique()), "plants": [{"id": int(i), "name": n, "state": st} for (i, n, st), _ in every.groupby(["plant_id", "plant", "state"])], "departments": sorted(every.department.unique()), "categories": sorted(every.category.unique()), "from": str(every.m.min()), "to": str(every.m.max())}
    g = _pick(every, plants, states, departments_, categories_, start, end)
    if g.empty:
        hid = not detailed and not _pick(raw, plants, states, departments_, categories_, start, end).empty
        return {**base, "enough": False, "options": opts, "protected": hid, "why": f"This selection covers fewer than {s['min_group']} people at every plant, or belongs to such a group, so no figures are shown. That protects single salaries." if hid else "Nothing matches these filters."}
    p = production(db, ds.id, scope)
    if not profit:
        p["contrib"] = np.nan
    pm, cats = _pm(p), [c["key"] for c in categories(s)]
    fig = lambda x: figures(x, pm, cats)
    ms = sorted(g.m.unique())
    narrowed = bool(departments_ or categories_)
    lfl = like_for_like(p[p.m.isin(ms)]) if scope is None else {}

    def cut(by, extra=None):
        return sorted(({**dict(zip(by, k if isinstance(k, tuple) else (k,))), **fig(x), **(extra(x) if extra else {})} for k, x in g.groupby(by)), key=lambda r: -r["total"])
    pl = []
    for (pid, n, st), x in g.groupby(["plant_id", "plant", "state"]):
        c = change(x, pm)
        pl.append({"plant_id": int(pid), "plant": n, "state": st, **fig(x), "like_for_like": (lfl.get(int(pid)) or {}).get("index") if not narrowed else None, "covers": (lfl.get(int(pid)) or {}).get("covers"), "departments": {k: float(y.total.sum()) for k, y in x.groupby("department")},
                   "change": {k: c[k] for k in ("months", "total", "units", "per_unit", "output_per_person", "overtime_share")} if c else None, "monthly": [{"month": str(m), **{k: v for k, v in fig(y).items() if k in ("total", "per_unit", "overtime_share", "units_per_person", "hours_per_unit")}} for m, y in x.groupby("m")]})
    st_rows = cut(["state"], lambda x: {"plants": int(x.plant_id.nunique()), "plant_names": sorted(x.plant.unique())})
    t, miss = fig(g), []
    if not detailed:
        gone = raw.plant_id.nunique() - every.plant_id.nunique()
        if gone:
            miss.append(f"{gone} {'plant is' if gone == 1 else 'plants are'} left out, because fewer than {s['min_group']} people work there or their number is not given.")
        if (g.department == REST).any():
            miss.append(f"Some small departments are counted under '{REST}', so the figures of those departments leave out some plants.")
    if t["people"] is None:
        miss.append("Some groups have no number of people, so averages per person are left out where they would mislead.")
    if t["hours"] is None:
        miss.append("Hours worked are not known for every group, so hours per unit is left out.")
    if t["units"] is None:
        miss.append("There are no production records for some of these months, so cost per unit uses only the months that have both.")
    if any(r["state"] == "State not on file" for r in st_rows):
        miss.append("At least one plant has no state in Plants and products. Add it there; it is never guessed from the plant's name.")
    if t["parts"].get("unsplit"):
        miss.append(f"{inr(t['parts']['unsplit'])} came only as a total, so it cannot be split into cost categories.")
    return an._clean({**base, "enough": True, "why": None, "options": opts, "from": str(ms[0]), "to": str(ms[-1]), "total": t, "states": st_rows, "plants": sorted(pl, key=lambda r: -r["total"]), "departments": cut(["department"]), "employment": cut(["category"]),
                      "state_departments": [{"state": a, "department": b, "total": float(x.total.sum())} for (a, b), x in g.groupby(["state", "department"])], "monthly": [{"month": str(m), **{k: v for k, v in fig(x).items() if k not in ("parts",)}, "parts": fig(x)["parts"]} for m, x in g.groupby("m")],
                      "change": change(g, pm), "why_change": why(g, pm), "reconcile": reconcile(g, pm, s) if not narrowed else None, "in_invoice": float(g.inside.sum()), "missing": miss, "has_like_for_like": bool(lfl) and not narrowed,
                      "notes": ["These are costs to the employer. They are not what employees take home.",
                                "A contractor's invoice is counted as it is. Wages or overtime reported for the same group are treated as part of that invoice and not added." if s["invoice_covers_all"] else "Contractor invoices and the wages reported beside them are both counted, as set in the settings. Make sure they do not overlap.",
                                "A reported payroll total only checks the parts. It is used as the cost only when no parts are given.",
                                "Like for like compares the labour inside manufacturing cost with the average labour for the same products at every plant that makes them. 1.00 is average, lower is cheaper. Products made at one plant only are left out.",
                                "Cost per unit without that correction mostly shows which products a plant makes. A hair colour takes more work than a soap bar.",
                                "Percent of contribution uses contribution before support staff, so it shows how much of it people cost take up."] + ([] if detailed else [f"Groups of fewer than {s['min_group']} people are put together with the next smallest group of the same plant, under '{REST}', so nobody's pay can be worked out."])})


# ---------------- irregularities ----------------
def anomalies(db: Session, ds_id: int, sensitivity: float = 3.0, g: pd.DataFrame | None = None) -> list[dict]:
    """Things a person should look at. Amounts of very small groups are left out of the text."""
    g, s, out = load(db, ds_id) if g is None else g, setup(db), []
    safe = protect(g, s["min_group"]) if len(g) else g
    shown = set(safe.index[~safe.hidden]) if len(g) else set()           # rows whose amounts may be named
    if g.empty:
        return []
    allm = pd.period_range(g.m.min(), g.m.max(), freq="M")
    nice = lambda m: f"{m.start_time:%B %Y}"
    parts = [c["key"] for c in categories(s) if c["key"] != "unsplit" and c["key"] in g]
    for (pid, plant, dep, cat), x in g.groupby(["plant_id", "plant", "department", "category"]):
        x = x.sort_values("m")
        who, tiny = f"{dep}, {cat.lower()} staff at {plant}", not set(x.index) <= shown
        rec = lambda kind, m, title, text, money=None: out.append({"key": f"{kind}:{pid}:{dep}:{cat}:{m}", "kind": kind, "plant": plant, "plant_id": int(pid), "month": str(m), "title": title, "text": "The group is too small to show amounts here. Look in the records." if tiny and money is not None else text, "money": None if tiny else money})
        have = set(x.m)
        gone = [m for m in allm if m not in have and min(have) < m]
        if gone and len(have) >= 0.6 * len(allm):
            for m in gone:
                rec("missing", m, f"No entry for {who} in {nice(m)}", f"Other months have one; the usual amount is {inr(x.total.median())}. The total for that month is probably too low.", float(x.total.median()))
        v = x.total.to_numpy(float)
        for i in range(1, len(x)):
            r, q = x.iloc[i], x.iloc[i - 1]
            same = [c for c in parts if pd.notna(r[c]) and pd.notna(q[c]) and r[c] == q[c] and r[c] != 0]
            diff = [c for c in parts if (pd.notna(r[c]) or pd.notna(q[c])) and not (pd.notna(r[c]) and pd.notna(q[c]) and r[c] == q[c])]
            if same and not diff and r.m == q.m + 1 and r.total % 1000 != 0:
                rec("repeat", r.m, f"{who}: {nice(r.m)} repeats {nice(q.m)} exactly", f"Every amount is identical ({inr(r.total)}). The month may have been copied.", float(r.total))
        if len(v) >= 5:
            for i in range(len(v)):
                rest = np.delete(v, i)
                mid = float(np.median(rest)); sd = max(1.4826 * float(np.median(np.abs(rest - mid))), 0.02 * mid)
                if mid > 0 and abs(v[i] - mid) >= sensitivity * sd and abs(v[i] / mid - 1) >= 0.25:
                    m = x.m.iloc[i]
                    hc = x.headcount.iloc[i]; med = float(np.nanmedian(np.delete(x.headcount.to_numpy(float), i))) if x.headcount.notna().sum() > 1 else np.nan
                    note = "" if pd.isna(hc) or not med else " The number of people hardly changed." if abs(hc / med - 1) < 0.1 else f" The number of people went from about {med:,.0f} to {hc:,.0f}."
                    rec("jump", m, f"{who}: cost {'jumped' if v[i] > mid else 'dropped'} {abs(v[i] / mid - 1) * 100:.0f}% in {nice(m)}", f"{inr(v[i])}, against a usual {inr(mid)}.{note}", float(v[i] - mid))
        for r in x.itertuples():
            split = [getattr(r, c) for c in parts if pd.notna(getattr(r, c))]
            if pd.notna(r.payroll_total) and split and abs(sum(split) - r.payroll_total) > max(1.0, 0.01 * r.payroll_total):
                rec("mismatch", r.m, f"{who}: the parts do not add up to the reported total in {nice(r.m)}", f"Parts {inr(sum(split))}, reported {inr(r.payroll_total)}.", float(sum(split) - r.payroll_total))
            if r.inside > 0:
                rec("double", r.m, f"{who}: an invoice and separate wages for the same month, {nice(r.m)}", f"{inr(r.inside)} of wages or overtime was reported beside a contractor's invoice. It is treated as part of the invoice and not added.", float(r.inside))
            if r.headcount == 0 and r.total > 0:
                rec("nobody", r.m, f"{who}: a cost but no people in {nice(r.m)}", f"{inr(r.total)} with a headcount of zero.", float(r.total))
    inv = g[(g.contract_invoices.fillna(0) > 0)]
    for (pid, plant, m, amt), x in inv.groupby(["plant_id", "plant", "m", "contract_invoices"]):
        if len(x) > 1 and amt % 1000 != 0:
            out.append({"key": f"invoice:{pid}:{m}:{amt:.0f}", "kind": "duplicate", "plant": plant, "plant_id": int(pid), "month": str(m), "title": f"The same contractor invoice appears {len(x)} times at {plant} in {nice(m)}", "text": f"{inr(amt) if set(x.index) <= shown else 'The same amount'} in {', '.join(sorted(x.department))}. It may have been entered twice.", "money": float(amt) if set(x.index) <= shown else None})
    rank = {"duplicate": 0, "jump": 1, "missing": 2, "repeat": 3, "mismatch": 4, "nobody": 5, "double": 6}
    return sorted(out, key=lambda a: (rank[a["kind"]], -abs(a["money"] or 0)))


# ---------------- possible savings ----------------
CARE = "Overtime may be covering absence, a breakdown or a rush order. Check safety, quality and delivery first. This never means fewer people or lower pay."


def _best(x: pd.DataFrame, num: str, den: str) -> tuple[float, float, list]:
    """(rate in the latest three months, average rate of the plant's own best three months, latest three months)"""
    r = (x[num] / x[den]).sort_index()
    late = list(r.index[-3:])
    return float(x.loc[late, num].sum() / x.loc[late, den].sum()), float(r.nsmallest(3).mean()), late


def opportunities(db: Session, ds_id: int, scope=None) -> dict:
    """Only two things are looked for, each against the plant's own best months: overtime, and hours per unit."""
    g, s, out, skipped = load(db, ds_id, scope=scope), setup(db), [], []
    if g.empty:
        return {"items": [], "skipped": ["No manpower data is loaded."]}
    p = production(db, ds_id, scope)
    pm = _pm(p)
    for (pid, plant), x in g.groupby(["plant_id", "plant"]):
        w = x[(x.category != "Contract") & x.hours.notna() & x.overtime_hours.notna() & x.overtime_cost.notna()]
        rej = pm[pm.plant_id == pid].set_index("m") if len(pm) else pm
        if w.m.nunique() < 6:
            skipped.append(f"{plant}: fewer than six months with overtime hours and cost."); continue
        h = w.groupby("m")[["hours", "overtime_hours", "overtime_cost", "wages", "allowances"]].sum()
        now, best, late = _best(h, "overtime_hours", "hours")
        l = h.loc[late].sum()
        normal, extra = _div(l.wages + l.allowances, l.hours - l.overtime_hours), _div(l.overtime_cost, l.overtime_hours)
        if now > best * 1.15 and now - best > 0.005:
            hours = (now - best) * l.hours / 3
            premium = extra - normal if normal and extra and extra > normal else None
            out.append({"key": f"overtime:{pid}", "kind": "overtime", "plant": plant, "plant_id": int(pid), "title": f"Bring overtime at {plant} back to its best months", "per_month": hours * premium if premium else None, "hours": hours, "now": now, "best": best,
                        "evidence": [f"Overtime was {now * 100:.1f}% of hours in the last three months, against {best * 100:.1f}% in the plant's best three months.", *([f"An overtime hour costs ₹{extra:,.0f}, a normal hour ₹{normal:,.0f}. The work still has to be done, so only the difference of ₹{premium:,.0f} counts as a saving."] if premium else ["The extra cost of an overtime hour is not known, so no rupee value is given."])],
                        "calculation": f"{hours:,.0f} hours a month x ₹{premium:,.0f}" if premium else None, "action": "Spread the work over normal shifts, plan maintenance outside peak days, and check which orders cause the extra hours.", "risk": CARE, "confidence": "medium"})
        d = x[x.department.str.lower().isin([k.lower() for k in s["in_cost"]])]
        q = d.groupby("m").hours.sum(min_count=len(d.category.unique())) if len(d) else pd.Series(dtype=float)
        if len(q) and len(rej):
            u = pd.DataFrame({"hours": q, "made": rej.made}).dropna()
            u = u[u.made > 0]
            if len(u) >= 6 and d.groupby("m").category.nunique().nunique() == 1:
                now, best, late = _best(u, "hours", "made")
                rate = _div(d[d.m.isin(late)].total.sum(), d[d.m.isin(late)].hours.sum())
                if now > best * 1.03:
                    hours = 0.5 * (now - best) * u.loc[late].made.sum() / 3
                    r = rej.loc[late].rej.sum() / rej.loc[late].made.sum() if rej.rej.notna().any() else None
                    out.append({"key": f"hours:{pid}", "kind": "hours", "plant": plant, "plant_id": int(pid), "title": f"Bring labour hours per unit at {plant} closer to its best months", "per_month": hours * rate if rate else None, "hours": hours, "now": now, "best": best,
                                "evidence": [f"{now * 1000:.2f} production hours for 1,000 units in the last three months, against {best * 1000:.2f} in the plant's best three months.", *([f"Rejects are {r * 100:.1f}% now. A change must not make that worse."] if r is not None else [])],
                                "calculation": f"half of the gap: {hours:,.0f} hours a month x ₹{rate:,.0f}" if rate else None, "action": "Compare shift plans with output, look at line balancing and waiting time, and move people to busier lines or shifts.", "risk": "A different product mix can explain part of this. The rupee value is reached only if the hours are used for other work or overtime. It never means fewer people or lower pay.", "confidence": "low"})
    out.sort(key=lambda o: -(o["per_month"] or 0))
    return an._clean({"items": out, "skipped": skipped, "note": "Estimates, not results. Overtime and hours per unit overlap, so do not add them together."})


def without_overtime(db: Session, ds_id: int, pct: float, scope=None, plants=None) -> dict:
    """What if overtime cost changed by pct? If the hours are still needed they must be worked at the normal rate, so both ends are given."""
    g = load(db, ds_id, scope=scope, plants=plants)
    k = 12 / max(1, g.m.nunique())
    w = g[g.overtime_cost.notna()]
    if w.empty or not w.overtime_cost.sum():
        return {"known": False}
    ot, full = float(w.overtime_cost.sum()) * k, None
    z = w[w.overtime_hours.notna() & w.hours.notna() & w.wages.notna()]
    if len(z) and z.overtime_hours.sum() > 0:
        normal, extra = _div(z.wages.sum() + z.allowances.fillna(0).sum(), z.hours.sum() - z.overtime_hours.sum()), _div(z.overtime_cost.sum(), z.overtime_hours.sum())
        full = {"normal": normal, "extra": extra, "hours": float(z.overtime_hours.sum()) * k * abs(pct)}
    net = ot * pct * (1 - full["normal"] / full["extra"]) if full and full["extra"] and full["normal"] else None
    return {"known": True, "overtime_year": ot, "change": ot * pct, "net": net, **(full or {}), "total_year": float(g.total.sum()) * k}


# ---------------- links to profit and decisions ----------------
def inside_cost(db: Session, ds_id: int, product_id: int, start=None, end=None) -> dict[int, float]:
    """Labour per unit made that is already inside manufacturing cost, by plant."""
    R = ProductionRecord
    q = select(R.plant_id, func.sum(R.labor_cost), func.sum(R.produced_qty)).where(R.dataset_id == ds_id, R.product_id == product_id, R.labor_cost.is_not(None), R.produced_qty > 0).group_by(R.plant_id)
    if start:
        q = q.where(R.date >= start)
    if end:
        q = q.where(R.date <= end)
    return {int(p): float(a) / float(b) for p, a, b in db.execute(q) if b}


def order_view(db: Session, r: dict) -> dict | None:
    """The labour share of an order's making cost, for the plan and every plant. It is part of the cost shown, never on top of it."""
    if not r.get("plan"):
        return None
    from datetime import date
    q = r["request"]
    day = lambda v: date.fromisoformat(str(v)[:10]) if v else None
    lab = inside_cost(db, r["dataset"]["id"], r["product"]["id"], day(q.get("history_from")), day(q.get("history_to")))
    acc = {o["plant_id"]: o["acceptance"] or 1 for o in r["options"]}
    if any(x["plant_id"] not in lab for x in r["plan"]["rows"]):
        return {"known": False, "text": "Labour is not recorded separately for every plant in this plan. It is still inside the making cost."}
    of = lambda pid, units: lab[pid] / acc.get(pid, 1) * units
    tot, make = sum(of(x["plant_id"], x["units"]) for x in r["plan"]["rows"]), r["plan"]["manufacturing"] + r["plan"]["quality_loss"]
    return an._clean({"known": True, "labour": tot, "share": tot / make if make else None, "plants": [{"plant_id": o["plant_id"], "plant": o["plant"], "per_unit": lab[o["plant_id"]] / acc[o["plant_id"]]} for o in r["options"] if o["plant_id"] in lab], "text": "This labour is already part of the making cost above. It is not added again."})


def for_profit(db: Session, f: an.Filters, res: dict, detailed: bool = False) -> dict | None:
    """Support staff are not in manufacturing cost. Show what they cost each plant, and what is left of its contribution."""
    if res.get("empty") or f.product_id or f.category_id:
        return None
    ds, s = an.resolve_dataset(db, f.dataset_id), setup(db)
    a, b = pd.Period(str(res["period"]["date_from"])[:7], "M"), pd.Period(str(res["period"]["date_to"])[:7], "M")
    g = load(db, ds.id, scope=f.scope, plants=f.plant_ids or None)
    if g.empty:
        return None
    full = lambda m, end: m.end_time.date() if end else m.start_time.date()
    whole = pd.Timestamp(str(res["period"]["date_from"])[:10]).day <= 3 and (full(b, True) - pd.Timestamp(str(res["period"]["date_to"])[:10]).date()).days <= 3
    away = g[~g.department.str.lower().isin([d.lower() for d in s["in_cost"]])]
    if not detailed and any(_smallest(x) < s["min_group"] for _, x in away.groupby("plant_id")):
        return {"known": False, "text": "A plant has too few support staff, or their number is not given, so the figures are not shown. That protects single salaries."}
    if not whole:
        return {"known": False, "text": "Manpower cost is monthly. Choose whole months to see support staff beside contribution."}
    g = g[(g.m >= a) & (g.m <= b)]
    lack = sorted({str(m) for m in pd.period_range(a, b, freq="M")} - {str(m) for m in g.m.unique()})
    if g.empty or lack:
        return {"known": False, "text": f"Manpower data is missing for {', '.join(lack[:4]) or 'this period'}."}
    inside = [d.lower() for d in s["in_cost"]]
    sup = g[~g.department.str.lower().isin(inside)].groupby("plant_id").total.sum()
    rows = [{"plant_id": p["plant_id"], "plant": p["plant"], "labour_inside": p["labour"], "support": float(sup.get(p["plant_id"], 0)), "contribution": p["contribution"], "after": p["contribution"] - float(sup.get(p["plant_id"], 0)) if p["contribution"] is not None else None} for p in res["plants"]]
    after = [r["after"] for r in rows]
    return an._clean({"known": True, "rows": rows, "support": float(sum(r["support"] for r in rows)), "after": float(sum(after)) if all(v is not None for v in after) else None, "text": f"{', '.join(s['in_cost'])} labour is already inside manufacturing cost. Only the other departments are taken off here, so nothing is counted twice."})
