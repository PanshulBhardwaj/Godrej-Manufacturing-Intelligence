"""What the problems cost, with formula, inputs, source and range. Four kinds of money are never mixed: recorded, estimated, avoidable, hypothetical.

A figure needs either recorded money or an assumption that a named person entered. Without them the answer is "cannot be calculated", with what is missing.
"""
from __future__ import annotations

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AuditLog, CostAssumption, Plant, ProductEconomics
from . import analytics as an
from . import rootcause as rc
from .allocation import inr
from .analytics import ApiError

KEYS = {
    "downtime_cost_hour": ("Cost of one hour of downtime", "₹ an hour", "Replaces the app's own calculation from lost output. Take it from Finance.", 0, 1e9),
    "lost_share": ("Share of lost output that is never made up", "% (0 to 100)", "100 means every unit lost in downtime is lost for good. 0 means all of it is made later. Without it, the app shows the whole range.", 0, 100),
    "rework_cost_unit": ("Cost of repairing one rejected unit", "₹ a unit", "Without it, repaired units are shown as a range from nothing to the full unit cost.", 0, 1e6),
    "scrap_value_unit": ("Money recovered from one scrapped unit", "₹ a unit", "Taken off the cost of scrap. Empty means nothing is recovered.", 0, 1e6),
    "late_order_cost": ("Cost of one late order", "₹ an order", "Penalties, extra freight and administration. The app has no figure of its own for this.", 0, 1e9),
}
KINDS = {"recorded": "Recorded by your company", "estimated": "Calculated estimate", "avoidable": "Could be avoided, estimate", "hypothetical": "What-if, not achieved"}


def assumptions(db: Session, plant_id: int | None = None, rows: list | None = None) -> dict[str, CostAssumption]:
    """The newest value of each assumption. One for a plant counts before the general one."""
    out: dict = {}
    for a in rows if rows is not None else db.scalars(select(CostAssumption).order_by(CostAssumption.id)):
        if a.plant_id is None or a.plant_id == plant_id:
            out[(a.key, a.plant_id)] = a
    pick = {}
    for k in KEYS:
        a = out.get((k, plant_id)) if plant_id else None
        a = a if a is not None and a.value is not None else out.get((k, None))
        if a is not None and a.value is not None:
            pick[k] = a
    return pick


def view(db: Session, scope: tuple | None = None) -> dict:
    names = {p.id: p.name for p in db.scalars(select(Plant))}
    rows = [a for a in db.scalars(select(CostAssumption).order_by(CostAssumption.id.desc())) if a.plant_id is None or scope is None or a.plant_id in scope]
    seen, now, old = set(), [], []
    for a in rows:
        x = {"id": a.id, "key": a.key, "label": KEYS[a.key][0] if a.key in KEYS else a.key, "unit": KEYS[a.key][1] if a.key in KEYS else "", "plant_id": a.plant_id, "plant": names.get(a.plant_id) if a.plant_id else "Every plant", "value": a.value, "basis": a.basis, "by": a.actor, "at": a.created_at.isoformat()}
        (old if (a.key, a.plant_id) in seen else now).append(x); seen.add((a.key, a.plant_id))
    return {"keys": [{"key": k, "label": v[0], "unit": v[1], "help": v[2], "max": v[4]} for k, v in KEYS.items()], "current": [x for x in now if x["value"] is not None], "history": rows and [x for x in now + old] or []}


def save(db: Session, key: str, value: float | None, basis: str, plant_id: int | None, actor: str) -> dict:
    if key not in KEYS:
        raise ApiError(404, "not_found", "Unknown assumption.")
    lo, hi = KEYS[key][3:]
    if value is not None and not lo <= value <= hi:
        raise ApiError(422, "out_of_range", f"{KEYS[key][0]} must be between {lo:g} and {hi:,.0f}.")
    if len(basis.strip()) < 5:
        raise ApiError(422, "basis_required", "Say where this figure comes from, so others can judge it.")
    if plant_id and not db.get(Plant, plant_id):
        raise ApiError(404, "not_found", "That plant does not exist.")
    was = db.scalar(select(CostAssumption).where(CostAssumption.key == key, CostAssumption.plant_id == plant_id if plant_id else CostAssumption.plant_id.is_(None)).order_by(CostAssumption.id.desc()).limit(1))
    a = CostAssumption(key=key, plant_id=plant_id, value=value, basis=basis.strip()[:300], actor=actor)
    db.add(a); db.flush()
    db.add(AuditLog(action="cost_assumption", actor=actor, detail={"id": a.id, "key": key, "plant_id": plant_id, "value": value, "basis": a.basis, "before": was and {"value": was.value, "basis": was.basis}, "after": {"value": value, "basis": a.basis}})); db.commit()
    return view(db)


def unit_table(db: Session, p: pd.DataFrame) -> pd.DataFrame:
    """Per plant and product: units made in a running hour, cost of a unit, contribution of a unit made (a rejected one earns nothing)."""
    price = {e.product_id: float(e.net_selling_price) for e in db.scalars(select(ProductEconomics)) if e.net_selling_price is not None}
    rows = []
    for (pl, pr), g in p[p.product_id.notna()].groupby(["plant_id", "product_id"]):
        c = g[g.total_cost.notna() & (g.produced_qty > 0)]
        h = g[g.scheduled_hours.notna() & g.downtime_hours.notna() & g.produced_qty.notna()]
        run = float((h.scheduled_hours - h.downtime_hours).sum())
        q = g[g.rejected_qty.notna()]
        cost = float(c.total_cost.sum() / c.produced_qty.sum()) if len(c) else None
        rows.append({"plant_id": int(pl), "product_id": int(pr), "product": g["product"].iloc[0], "rate": float(h.produced_qty.sum()) / run if run > 0 else None, "cost": cost, "margin": price[int(pr)] * (1 - (float(q.rejected_qty.sum() / q.produced_qty.sum()) if q.produced_qty.sum() > 0 else 0)) - cost if int(pr) in price and cost is not None else None, "down": float(h.downtime_hours.sum()), "rejected": float(q.rejected_qty.sum())})
    return pd.DataFrame(rows, columns=["plant_id", "product_id", "product", "rate", "cost", "margin", "down", "rejected"])


def prepare(db: Session, p: pd.DataFrame) -> tuple[pd.DataFrame, list]:
    """What downtime, rejects and late need, read once for all plants."""
    return unit_table(db, p), db.scalars(select(CostAssumption).order_by(CostAssumption.id)).all()


def _line(key, label, kind, low, high, formula, inputs, source, assume, confidence, note=None, missing=None):
    return {"key": key, "label": label, "kind": kind, "kind_label": KINDS[kind], "low": low, "high": high, "formula": formula, "inputs": inputs, "source": source, "assumptions": assume, "confidence": confidence, "note": note, "missing": missing}


def downtime(db: Session, p: pd.DataFrame, plant_id: int | None, hours: float | None = None, ready: tuple | None = None) -> dict:
    """Contribution of the units that were not made. `hours`: another number of hours at the same plant, for example of one machine."""
    table, known = ready or prepare(db, p)
    d = p[p.plant_id == plant_id] if plant_id else p
    tot_low = tot_high = down = 0.0
    used, ass, miss = [], [], []
    for pid, g in d.groupby("plant_id"):
        a = assumptions(db, int(pid), known)
        h = rc.rate(g, "downtime")[0]
        if not h:
            continue
        x = hours if hours is not None and plant_id else h
        down += x
        if "downtime_cost_hour" in a:
            v = x * a["downtime_cost_hour"].value
            tot_low += v; tot_high += v
            ass.append(f"{g.plant.iloc[0]}: {inr(a['downtime_cost_hour'].value)} an hour. Source: {a['downtime_cost_hour'].basis} (entered by {a['downtime_cost_hour'].actor}).")
            continue
        t = table[table.plant_id == pid]
        ok = t[t.rate.notna() & t.margin.notna()]
        if ok.empty or ok.down.sum() < 0.9 * t.down.sum():
            miss.append(f"{g.plant.iloc[0]}: needs selling price, cost and running hours of its products."); continue
        per_hour = float((ok.down * ok.rate * ok.margin.clip(lower=0)).sum() / ok.down.sum())
        used.append(f"{g.plant.iloc[0]}: {x:,.0f} h × {inr(per_hour)} an hour")
        s = a["lost_share"].value / 100 if "lost_share" in a else None
        tot_low += x * per_hour * (s if s is not None else 0); tot_high += x * per_hour * (s if s is not None else 1)
        ass.append(f"{a['lost_share'].value:g}% of lost output is never made up. Source: {a['lost_share'].basis} (entered by {a['lost_share'].actor})." if s is not None else "It is not known how much lost output was made up later. So the range goes from none to all of it.")
    if not used and not any("an hour" in x for x in ass):
        return _line("downtime", "Downtime", "estimated", None, None, "hours lost × units made in an hour × contribution of a unit", used, "Production records", ass, "none", missing=miss or ["No downtime with prices and costs in this selection."])
    return _line("downtime", "Output not made because machines stood still", "estimated", tot_low, tot_high, "hours lost × units made in a running hour × contribution of a unit", used, "Production records, selling prices", sorted(set(ass)) + ["It counts only if the goods could have been sold."], "low" if tot_low != tot_high else "medium", missing=miss or None)


def rejects(db: Session, p: pd.DataFrame, e: pd.DataFrame, plant_id: int | None, units: float | None = None, ready: tuple | None = None) -> dict:
    """Every rejected unit is counted once: as scrap, as rework, or as not known which."""
    table, known = ready or prepare(db, p)
    d = p[p.plant_id == plant_id] if plant_id else p
    low = high = 0.0
    used, ass, miss = [], [], []
    for pid, g in d.groupby("plant_id"):
        t = table[table.plant_id == pid]
        n = float(t.rejected.sum())
        if not n:
            continue
        ok = t[t.cost.notna()]
        if ok.rejected.sum() < 0.9 * n:
            miss.append(f"{g.plant.iloc[0]}: needs the manufacturing cost of its products."); continue
        cost = float((ok.rejected * ok.cost).sum() / ok.rejected.sum())
        x = units if units is not None and plant_id else n
        a = assumptions(db, int(pid), known)
        y = e[(e.plant_id == pid) & ~e.again & (e.reworked.notna() | e.scrapped.notna())] if len(e) else e
        s, r = (float(y.scrapped.fillna(0).sum() / y.amount.sum()), float(y.reworked.fillna(0).sum() / y.amount.sum())) if len(y) and y.amount.sum() > 0 else (0.0, 0.0)
        back = a["scrap_value_unit"].value if "scrap_value_unit" in a else 0.0
        fix = min(a["rework_cost_unit"].value, cost) if "rework_cost_unit" in a else None
        scrap = max(0.0, cost - back)
        low += x * (s * scrap + r * (fix if fix is not None else 0)); high += x * (s * scrap + r * (fix if fix is not None else cost) + (1 - s - r) * cost)
        used.append(f"{g.plant.iloc[0]}: {x:,.0f} units, ₹{cost:.2f} each" + (f"; {s * 100:.0f}% scrapped, {r * 100:.0f}% reworked in the inspection records" if s + r else ""))
        if s + r < 1:
            ass.append("Units without a record of scrap or rework count from nothing to the full unit cost.")
        for k in ("rework_cost_unit", "scrap_value_unit"):
            if k in a:
                ass.append(f"{KEYS[k][0]}: ₹{a[k].value:g}. Source: {a[k].basis} (entered by {a[k].actor}).")
        if r and fix is None:
            ass.append("The cost of a repair is not entered, so repaired units count from nothing to the full unit cost.")
    if not used:
        return _line("rejects", "Rejected units", "estimated", None, None, "scrapped units × unit cost + repaired units × repair cost", [], "Production records", [], "none", missing=miss or ["No rejected units with a cost in this selection."])
    return _line("rejects", "Rejected units: scrap and rework together", "estimated", low, high, "scrapped units × (unit cost − recovered value) + repaired units × repair cost", used, "Production records, quality inspections", sorted(set(ass)), "medium" if high and low / high > .8 else "low", missing=miss or None)


def late(db: Session, p: pd.DataFrame, plant_id: int | None, orders: float | None = None, ready: tuple | None = None) -> dict:
    table, known = ready or prepare(db, p)
    d = p[p.plant_id == plant_id] if plant_id else p
    tot, used, ass, lack = 0.0, [], [], []
    for pid, g in d.groupby("plant_id"):
        n = rc.rate(g, "delivery")[0]
        a = assumptions(db, int(pid), known).get("late_order_cost")
        if a is None:
            lack.append(g.plant.iloc[0]); continue
        x = orders if orders is not None and plant_id else n
        tot += x * a.value; used.append(f"{g.plant.iloc[0]}: {x:,.0f} orders × {inr(a.value)}"); ass.append(f"Source: {a.basis} (entered by {a.actor}).")
    if not used:
        return _line("late", "Late orders", "estimated", None, None, "late orders × cost of a late order", [], "Production records", [], "none", missing=["The cost of one late order. Enter it under Money, if Finance has a figure."])
    return _line("late", "Late orders", "estimated", tot, tot, "late orders × cost of a late order", used, "Production records", sorted(set(ass)), "medium", missing=[f"Not entered for {', '.join(lack)}."] if lack else None)


def estimate(db: Session, f: rc.F, p: pd.DataFrame, es: dict, plant_id: int | None = None) -> dict | None:
    """None if the person may not see cost and prices."""
    if not {"cost", "profit"} <= f.data:
        return None
    es = {k: (e[e.plant_id == plant_id] if plant_id else e) for k, e in es.items()}
    ready = prepare(db, p)
    lines = ([downtime(db, p, plant_id, None, ready)] if "downtime" in es else []) + ([rejects(db, p, es["quality"], plant_id, None, ready)] if "quality" in es else []) + ([late(db, p, plant_id, None, ready)] if "delivery" in es else [])
    known = [x for x in lines if x["high"] is not None]
    rec = [{"label": rc.DOMAINS[k][0], "amount": float(e.recorded_cost.sum()), "records": int(e.recorded_cost.notna().sum())} for k, e in es.items() if len(e) and e.recorded_cost.notna().any()]
    avoid = []
    for dom, x in (("downtime", next((x for x in lines if x["key"] == "downtime"), None)), ("quality", next((x for x in lines if x["key"] == "rejects"), None)), ("delivery", next((x for x in lines if x["key"] == "late"), None))):
        if not x or x["high"] is None:
            continue
        lo = hi = 0.0
        mix = rc.mix(p, dom)
        for pid in ([plant_id] if plant_id else sorted(p.plant_id.dropna().unique())):
            g = p[p.plant_id == pid]
            mine, other = rc.rate(g, dom)[2], rc.same_products(mix, int(pid))
            if mine and other is not None and mine > other:
                one = {"downtime": lambda: downtime(db, p, int(pid), None, ready), "quality": lambda: rejects(db, p, es["quality"], int(pid), None, ready), "delivery": lambda: late(db, p, int(pid), None, ready)}[dom]()
                if one["high"] is not None:
                    lo += one["low"] * (1 - other / mine); hi += one["high"] * (1 - other / mine)
        if hi > 0:
            avoid.append(_line(f"avoid_{x['key']}", x["label"], "avoidable", lo, hi, "the part above what the other plants have on the same products", [], x["source"], ["Assumes the plant could reach the average of the others. Whether it can is for the investigation to find out."], "low"))
    out = {"lines": lines, "avoidable": avoid, "recorded": rec, "recorded_total": sum(r["amount"] for r in rec) if rec else None, "low": sum(x["low"] for x in known) if known else None, "high": sum(x["high"] for x in known) if known else None, "avoid_low": sum(x["low"] for x in avoid) if avoid else None, "avoid_high": sum(x["high"] for x in avoid) if avoid else None,
           "complete": len(known) == len(lines) and not any(x["missing"] for x in lines),
           "not_calculated": ["Extra overtime because of disruptions: no record links overtime to a stoppage or a late order.", "Avoidable freight: no record says which transport was only needed because an order was late."],
           "rules": ["Scrap and rework share one line, so a rejected unit is never counted twice.", "Recorded costs are shown beside the estimate and never added to it, because they can be the same money.", "Avoidable is a part of the estimate, not extra money.", "None of this is a saving. A saving counts only when its result is recorded under Decisions."]}
    return an._clean(out)


def what_if(db: Session, f: rc.F, p: pd.DataFrame, es: dict, dom: str, change: float, plant_id: int | None = None) -> dict:
    """A calculation on a copy: downtime, late orders or rejects change by a share, everything else stays."""
    amount, base, share = rc.rate(p[p.plant_id == plant_id] if plant_id else p, dom)
    out = {"domain": dom, "change": change, "before": amount, "after": amount * (1 + change), "share_before": share, "share_after": share * (1 + change) if share is not None else None, "unit": rc.DOMAINS[dom][1], "units": None, "money": None}
    if share is None:
        return out
    if dom == "downtime":
        t = unit_table(db, p[p.plant_id == plant_id] if plant_id else p)
        ok = t[t.rate.notna()]
        out["units"] = float(-(ok.down * ok.rate).sum() * change)
    if {"cost", "profit"} <= f.data:
        x = {"downtime": lambda: downtime(db, p, plant_id), "quality": lambda: rejects(db, p, es.get("quality", pd.DataFrame()), plant_id), "delivery": lambda: late(db, p, plant_id)}[dom]()
        out["money"] = _line("whatif", x["label"], "hypothetical", None if x["low"] is None else -x["low"] * change, None if x["high"] is None else -x["high"] * change, x["formula"], x["inputs"], x["source"], x["assumptions"], "low", missing=x["missing"])
    return an._clean(out)
