"""Profit intelligence: contribution, cost structure and costed improvement opportunities. Deterministic, no LLM.

Terms (never interchangeable): revenue = net price x good units; contribution = revenue - manufacturing cost (before freight,
overheads, tax); a SAVING is a modelled cost reduction and is only 'realised' once an actual outcome is recorded.
"""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import CustomerOrder, Plant, PlantProduct, Product, ProductEconomics
from . import analytics as an
from . import frames, quick
from . import logistics as lg
from . import savings
from .allocation import inr
from .analytics import ApiError

CAPTURE = 0.5      # share of a gap to the best peer assumed achievable
MIN_GAP = 0.02


def line_table(df: pd.DataFrame) -> pd.DataFrame:
    """One row per product x plant, using only rows where production and cost are both present."""
    d = df[df.product_id.notna() & (df.produced_qty > 0) & df.total_cost.notna()]
    if d.empty:
        return pd.DataFrame()
    v = {c: d[c].to_numpy(dtype=float) for c in ("produced_qty", "rejected_qty", "total_cost", "labor_cost", "energy_cost", "energy_kwh", "capacity_available", "scheduled_hours", "downtime_hours")}
    day, name, plant, out = d.date.to_numpy(), d["product"].to_numpy(), d["plant"].to_numpy(), []
    for (pid, plid), i in sorted(d.groupby(["product_id", "plant_id"]).indices.items()):
        g = {c: x[i] for c, x in v.items()}
        qty, ok = g["produced_qty"], {c: ~np.isnan(x) for c, x in g.items()}
        made, cost = float(qty.sum()), float(g["total_cost"].sum())

        def per(col, least=0.8):
            k = ok[col]
            return float(g[col][k].sum() / qty[k].sum()) if k.any() and k.sum() >= least * len(i) and qty[k].sum() > 0 else None
        rej, ms = per("rejected_qty", 0), ok["scheduled_hours"] & ok["downtime_hours"]
        avail = float(1 - g["downtime_hours"][ms].sum() / g["scheduled_hours"][ms].sum()) if ms.any() and g["scheduled_hours"][ms].sum() > 0 else 1.0
        out.append(dict(product_id=int(pid), product=name[i[0]], plant_id=int(plid), plant=plant[i[0]], made=made, rej=rej,
                        good=made * (1 - (rej or 0)), cost=cost, unit=cost / made, labour=per("labor_cost"), energy=per("energy_cost"), kwh=per("energy_kwh"),
                        max_made=float(g["capacity_available"].sum()) * avail if ok["capacity_available"].all() else None, days=len(np.unique(day[i]))))
    t = pd.DataFrame(out)
    t["good_cost"] = t.cost / t.good
    return t


def _load(db, f):
    full, ds = an.load_frame(db, f)
    df = an.slice_dates(full, f.date_from, f.date_to)
    return frames.keep(db, ds.id, f, "lines", lambda: line_table(df)).copy(), ds, df


def summary(db: Session, f: an.Filters) -> dict:
    t, ds, df = _load(db, f)
    base = {"dataset": an.dataset_summary(db, ds)}
    if t.empty:
        return {**base, "empty": True, "message": "Contribution needs records with a product, a produced quantity and a cost."}
    price = {e.product_id: float(e.net_selling_price) for e in db.scalars(select(ProductEconomics)) if e.net_selling_price is not None}
    t["revenue"] = t.product_id.map(price) * t.good
    t["contribution"] = t.revenue - t.cost
    t["rejects_cost"] = (t.rej.astype(float).fillna(0) * t.cost)

    def agg(g, **k):
        priced = g.revenue.notna().all()
        lab, en = ((g[c] * g.made).sum() if g[c].notna().all() else None for c in ("labour", "energy"))
        c = float(g.cost.sum())
        return {**k, "units_made": float(g.made.sum()), "good_units": float(g.good.sum()), "cost": c, "labour": lab, "energy": en,
                "other": c - lab - en if lab is not None and en is not None else None, "rejects_cost": float(g.rejects_cost.sum()) if g.rej.notna().any() else None,
                "revenue": float(g.revenue.sum()) if priced else None, "contribution": float(g.contribution.sum()) if priced else None,
                "contribution_pct": float(g.contribution.sum() / g.revenue.sum()) if priced and g.revenue.sum() else None, "cost_per_good_unit": c / float(g.good.sum())}
    prods = sorted((agg(g, product_id=int(i), product=g["product"].iloc[0], price=price.get(i)) for i, g in t.groupby("product_id")), key=lambda r: -(r["contribution"] if r["contribution"] is not None else -1e18))
    plants = sorted((agg(g, plant_id=int(i), plant=g["plant"].iloc[0]) for i, g in t.groupby("plant_id")), key=lambda r: -(r["contribution"] if r["contribution"] is not None else -1e18))
    m = t.copy()
    demo = {e.product_id for e in db.scalars(select(ProductEconomics).where(ProductEconomics.data_class == "simulated")) if e.net_selling_price is not None}
    return an._clean({**base, "empty": False, "period": {"date_from": df.date.min(), "date_to": df.date.max()}, "total": agg(t), "products": prods, "plants": plants,
                      "matrix": m[["product", "plant", "good", "good_cost", "contribution"]].to_dict("records"),
                      "demo_prices": sorted(t[t.product_id.isin(demo)]["product"].unique().tolist()),
                      "unpriced_products": sorted(t[t.revenue.isna()]["product"].unique().tolist()),
                      "notes": ["Contribution = net selling price x good units - manufacturing cost. Freight, overheads, tax and finance cost are not deducted.",
                                "'Materials and other' is total cost less labour and energy; the dataset has no separate material cost.",
                                "Selling prices are the values in Data > Pricing and freight."]})


def _freight_mix(db: Session, ds_id: int, product_id: int, lanes: dict | None = None) -> dict[int, float] | None:
    """Average full-truck freight per unit from each plant to where this product's open orders actually go."""
    upt = lg.economics(db, product_id)["units_per_truck"]
    mix = db.execute(select(CustomerOrder.destination_id, func.sum(CustomerOrder.quantity)).where(
        CustomerOrder.dataset_id == ds_id, CustomerOrder.product_id == product_id, CustomerOrder.status == "approved").group_by(CustomerOrder.destination_id)).all()
    if not upt or not mix:
        return None
    tot, out, lanes = float(sum(q for _, q in mix)), {}, lanes if lanes is not None else lg.all_lanes(db)
    for did, q in mix:
        for pid, ln in lanes[did].items():
            out[pid] = out.get(pid, 0) + float(q) / tot * lg.full_truck_cost_per_unit(ln, upt)
    return out


def plant_room(db: Session, f: an.Filters, df: pd.DataFrame) -> dict[int, float]:
    """Units each plant as a whole could still have made in the period: its registered daily limit after downtime, less everything it made.
    Only for plants with a limit on file. Always counted over all products, also when the page shows one."""
    if f.product_id or f.category_id:
        full, _ = an.load_frame(db, replace(f, product_id=None, category_id=None))
        df = an.slice_dates(full, f.date_from, f.date_to)
    out, limit = {}, {p.id: p.registered_capacity_units_per_day for p in db.scalars(select(Plant)) if p.registered_capacity_units_per_day}
    for pid, g in df.groupby("plant_id"):
        if pid in limit:
            h = g[g.scheduled_hours.notna() & g.downtime_hours.notna()]
            avail = 1 - float(h.downtime_hours.sum()) / float(h.scheduled_hours.sum()) if h.scheduled_hours.sum() > 0 else 1.0
            out[int(pid)] = max(0.0, limit[pid] * g.date.nunique() * avail - float(g.produced_qty.sum()))
    return out


def _truck_km(db: Session, ds_id: int, product_id: int, lanes: dict | None = None) -> dict[int, float] | None:
    """Truck kilometres per unit on the same routes and in the same mix as _freight_mix. Distance only: a price says nothing about it."""
    upt = lg.economics(db, product_id)["units_per_truck"]
    mix = db.execute(select(CustomerOrder.destination_id, func.sum(CustomerOrder.quantity)).where(
        CustomerOrder.dataset_id == ds_id, CustomerOrder.product_id == product_id, CustomerOrder.status == "approved").group_by(CustomerOrder.destination_id)).all()
    if not upt or not mix:
        return None
    tot, out, lanes = float(sum(q for _, q in mix)), {}, lanes if lanes is not None else lg.all_lanes(db)
    for did, q in mix:
        for pid, ln in lanes[did].items():
            out[pid] = out.get(pid, 0) + float(q) / tot * float(ln["road_km"]) / upt
    return out


def _allowed(db: Session) -> set:
    return {(c.plant_id, c.product_id) for c in db.scalars(select(PlantProduct).join(Plant, Plant.id == PlantProduct.plant_id).where(
        PlantProduct.is_compatible.is_(True), PlantProduct.approval_status == "Approved", Plant.status == "Operational"))}


def _fails_quality(db: Session, product_id: int, rej) -> bool:
    """A plant below the product's minimum acceptance may keep its volume but must not be given more."""
    lim = db.get(Product, product_id).min_acceptance_pct
    return lim is not None and rej is not None and pd.notna(rej) and (1 - rej) * 100 < lim


@quick.shared
def opportunities(db: Session, f: an.Filters) -> dict:
    t, ds, df = _load(db, f)
    if t.empty:
        return {"items": [], "message": "No costed production in this selection.", "missing": []}
    ops, missing, allowed, lanes, room = [], [], _allowed(db), lg.all_lanes(db), plant_room(db, f, df)
    period = f"{df.date.min().date()} to {df.date.max().date()}"
    conf = "medium" if ds.data_type == "actual" else "low"
    # 1. shift volume between plants. One linear product at a time, so filling the cheapest plant first is the exact optimum.
    for pid, g in t.groupby("product_id"):
        g = g[[(p, int(pid)) in allowed for p in g.plant_id]]
        if len(g) < 2:
            continue
        if g.max_made.isna().any():
            missing.append(f"{g['product'].iloc[0]}: capacity is missing for some plants, so moving volume cannot be checked.")
            continue
        fr = _freight_mix(db, ds.id, int(pid), lanes)
        g = g.assign(fr=[(fr or {}).get(p, 0.0) for p in g.plant_id])
        if fr and any(p not in fr for p in g.plant_id):
            continue
        g = g.assign(all_in=g.good_cost + g.fr, cap=[gd if _fails_quality(db, int(pid), r) else max(min(m, mk + room.get(int(p), math.inf)) * (1 - (r or 0)), gd) for m, r, gd, mk, p in zip(g.max_made, g.rej, g.good, g.made, g.plant_id)]).sort_values("all_in")
        left, new = float(g.good.sum()), {}
        for r in g.itertuples():
            new[r.plant_id] = min(left, r.cap); left -= new[r.plant_id]
        cur = float((g.good * g.all_in).sum()); alt = float(sum(new[r.plant_id] * r.all_in for r in g.itertuples()))
        if cur - alt > 0.002 * cur:
            mv = [(r.plant, new[r.plant_id] - r.good) for r in g.itertuples()]
            to = ", ".join(f"{n} +{d:,.0f}" for n, d in mv if d > 1); frm = ", ".join(f"{n} -{-d:,.0f}" for n, d in mv if d < -1)
            ops.append(dict(kind="shift_volume", title=f"Move {g['product'].iloc[0]} volume to lower-cost plants", problem=f"Some {g['product'].iloc[0]} is made where it costs more" + (" after freight." if fr else "."),
                            evidence=[f"{r.plant}: ₹{r.all_in:.2f} per good unit" + (f" including ₹{r.fr:.2f} freight" if fr else "") for r in g.itertuples()], action=f"{to}; {frm} units over the period.",
                            current_cost=cur, alternative_cost=alt, saving=cur - alt, calculation="Units x (cost per good unit" + (" + average freight)" if fr else ")") + ", current split less best split",
                            feasibility="Within each plant's recorded capacity for this product after downtime, and within its total daily limit where one is on file. Plants below the minimum quality get no extra volume.", confidence=conf,
                            risk="Fills the cheapest plants close to capacity, which leaves less room for disruption.",
                            assumptions=["Unit cost stays the same as volume moves.", "Freight uses the destinations in the approved order book." if fr else "FREIGHT IS NOT INCLUDED: there are no approved orders to show where this product goes."]))
    # 2-4. close half the gap to the best plant making the same product
    for col, kind, name, how in (("rej", "rejects", "rejects", "Bring the reject rate closer to"), ("energy", "energy", "energy cost", "Bring energy use closer to"), ("labour", "labour", "labour cost", "Bring labour cost closer to")):
        if t[col].isna().all():
            missing.append(f"No {name} data, so that gap cannot be costed.")
            continue
        for pid, g in t[t[col].notna()].groupby("product_id"):
            if len(g) < 2:
                continue
            b = g.loc[g[col].idxmin()]
            for r in g.itertuples():
                v, bv = float(getattr(r, col)), float(b[col])
                if r.plant_id == b.plant_id or v - bv <= (0.001 if col == "rej" else MIN_GAP * bv):
                    continue
                if col == "rej":                       # same good output needs fewer units made
                    tgt = v - CAPTURE * (v - bv)
                    cur, alt = r.cost, r.good / (1 - tgt) * r.unit
                    ev = f"{r.plant} rejects {v * 100:.2f}%; {b['plant']} rejects {bv * 100:.2f}% of the same product."
                else:
                    cur, alt = v * r.made, (v - CAPTURE * (v - bv)) * r.made
                    ev = f"{r.plant} spends ₹{v:.2f} per unit; {b['plant']} spends ₹{bv:.2f} on the same product."
                ops.append(dict(kind=kind, title=f"Cut {name} on {r.product} at {r.plant}", problem=f"{r.plant} has higher {name} than {b['plant']}.", evidence=[ev], action=f"{how} {b['plant']}'s level.",
                                current_cost=cur, alternative_cost=alt, saving=cur - alt, calculation=f"Closes {CAPTURE:.0%} of the gap over the units made in the period",
                                feasibility="Needs a plant-level review; the gap may have causes this data does not show.", risk="The cost of the improvement work is not included.", confidence="low",
                                assumptions=[f"{CAPTURE:.0%} of the gap can be closed.", "The two plants make a like-for-like product."]))
    ops.sort(key=lambda o: -o["saving"])
    days = savings.period_days(period)
    for i, o in enumerate(ops):
        o["id"] = i + 1
        o["saving_year"] = savings.per_year(o["saving"], days)
    missing += ["Purchasing and stock savings are not part of this list. They are under Inventory."]
    return an._clean({"dataset": an.dataset_summary(db, ds), "period": period, "period_days": days, "items": ops[:40], "total_found": len(ops), "missing": missing,
                      "note": "Savings are modelled estimates for the period shown. They overlap, so do not add them together."})


def shift_production(db: Session, f: an.Filters, from_id: int, to_id: int, share: float, product_id: int | None = None) -> dict:
    """What if `share` of plant A's volume moved to plant B? Read-only; capacity is checked per product."""
    if not 0 < share <= 1 or from_id == to_id:
        raise ApiError(422, "bad_shift", "Choose two different plants and a share between 0 and 100%.")
    t, ds, df = _load(db, f)
    allowed, rows, skipped, left = _allowed(db), [], [], plant_room(db, f, df).get(to_id)
    a = t[t.plant_id == from_id] if not t.empty else t
    if product_id and not a.empty:
        a = a[a.product_id == product_id]
    for r in a.itertuples():
        b = t[(t.plant_id == to_id) & (t.product_id == r.product_id)]
        if b.empty or (to_id, r.product_id) not in allowed:
            skipped.append(f"{r.product}: the receiving plant does not make it."); continue
        b, want = b.iloc[0], r.good * share
        if _fails_quality(db, int(r.product_id), b.rej):
            skipped.append(f"{r.product}: the receiving plant is below the minimum quality for it."); continue
        room = max(0.0, b.max_made * (1 - (b.rej or 0)) - b.good) if b.max_made is not None and pd.notna(b.max_made) else None
        if left is not None:                       # the free room of the whole plant, used up product by product
            room = min(math.inf if room is None else room, left * (1 - (b.rej or 0)))
        moved = want if room is None else min(want, room)
        left = None if left is None else left - moved / (1 - (b.rej or 0))
        fr = _freight_mix(db, ds.id, int(r.product_id))
        fa, fb = ((fr or {}).get(from_id), (fr or {}).get(to_id))
        ok = fa is not None and fb is not None
        rows.append({"product": r.product, "requested": want, "moved": moved, "limited_by_capacity": room is not None and moved < want - 1, "capacity_known": room is not None,
                     "making_change": moved * (b.good_cost - r.good_cost), "freight_change": moved * (fb - fa) if ok else None})
    names = {p.id: p.name for p in db.scalars(select(Plant).where(Plant.id.in_([from_id, to_id])))}
    mk = sum(r["making_change"] for r in rows)
    frk = all(r["freight_change"] is not None for r in rows)
    fc = sum(r["freight_change"] for r in rows) if frk and rows else None
    return an._clean({"dataset": an.dataset_summary(db, ds), "from": names.get(from_id), "to": names.get(to_id), "share": share, "rows": rows, "skipped": skipped, "making_change": mk if rows else None,
                      "freight_change": fc, "total_change": mk + (fc or 0) if rows else None, "freight_included": frk and bool(rows),
                      "period": f"{df.date.min().date()} to {df.date.max().date()}" if len(df) else None})


__all__ = ["summary", "opportunities", "shift_production", "inr"]
