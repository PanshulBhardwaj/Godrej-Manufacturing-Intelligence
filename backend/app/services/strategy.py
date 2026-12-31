"""Network strategies for the next N months. Deterministic, no LLM.

Single opportunities (profit.opportunities) overlap, so they cannot be added together. This engine re-calculates the WHOLE network
for each strategy, and for all of them at once, so every total is free of double counting.

Method: each product keeps the good units it delivered in the period. A strategy changes unit cost and/or reject rate at a plant, or
lets a linear programme choose where the units are made:
    min  sum x_ij (making cost + freight per good unit)
    s.t. sum_j x_ij = good units of product i;  x_ij <= capacity of plant j for product i;  sum_i made_ij <= plant-wide capacity
Results for the period are scaled to the horizon by calendar days, assuming the same volume, prices and cost levels.
"""
from __future__ import annotations

import pandas as pd
from ortools.linear_solver import pywraplp
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ProductEconomics
from . import logistics as lg
from . import analytics as an
from . import profit as pf
from .analytics import ApiError

START_MONTHS = 3        # planning allowance before savings begin, used only for the "first 12 months" figure
LEVERS = {"rejects": ("rej", "rejects"), "labour": ("labour", "labour cost"), "energy": ("energy", "energy cost")}
MENU = [  # id, name, levers, may production move?, what it means
    ("S1", "Move production to lower-cost plants", (), True, "Same plants, same products, same volume; only the split changes. No plant improvement is assumed."),
    ("S2", "Cut rejects at the weaker plants", ("rejects",), False, "Each plant closes part of the reject gap to the best plant making the same product."),
    ("S3", "Cut labour cost at the weaker plants", ("labour",), False, "Each plant closes part of the labour cost gap to the best plant making the same product."),
    ("S4", "Cut energy cost at the weaker plants", ("energy",), False, "Each plant closes part of the energy cost gap to the best plant making the same product."),
    ("S5", "Improve the plants, move nothing", ("rejects", "labour", "energy"), False, "Rejects, labour and energy together, with every product staying where it is."),
    ("S6", "Improve the plants and move production", ("rejects", "labour", "energy"), True, "Improves the plants, then re-splits production using the improved costs."),
]


def _prepare(db: Session, f: an.Filters):
    t, ds, df = pf._load(db, f)
    if t.empty:
        raise ApiError(422, "no_cost_data", "Strategies need production records with a product, a quantity and a cost.")
    price = {e.product_id: float(e.net_selling_price) for e in db.scalars(select(ProductEconomics)) if e.net_selling_price is not None}
    allowed, notes, t = pf._allowed(db), [], t.reset_index(drop=True)
    t["price"] = t.product_id.map(price)
    t["fr"], t["fr_known"], t["km"] = 0.0, False, 0.0
    lanes = lg.all_lanes(db)
    for pid, g in t.groupby("product_id"):
        mix = pf._freight_mix(db, ds.id, int(pid), lanes)
        if mix and all(p in mix for p in g.plant_id):
            t.loc[g.index, "fr"] = [mix[p] for p in g.plant_id]; t.loc[g.index, "fr_known"] = True
            km = pf._truck_km(db, ds.id, int(pid), lanes); t.loc[g.index, "km"] = [km[p] for p in g.plant_id]
        else:
            notes.append(f"{g['product'].iloc[0]}: freight is NOT included, because no approved orders show where it goes.")
    t["can_gain"] = [(int(a), int(b)) in allowed and not pf._fails_quality(db, int(b), r) and pd.notna(m) for a, b, r, m in zip(t.plant_id, t.product_id, t.rej, t.max_made)]
    t["locked"] = [(int(a), int(b)) not in allowed for a, b in zip(t.plant_id, t.product_id)]
    if t.max_made.isna().any():
        notes.append("Some capacity is missing. Those plants get no extra volume.")
    made = t.groupby("plant_id").made.sum()
    wide = {p: room + float(made.get(p, 0.0)) for p, room in pf.plant_room(db, f, df).items()}      # what these products make now, and the room the plant has left
    return t, ds, df, wide, notes


def _improve(t: pd.DataFrame, levers, capture: float) -> pd.DataFrame:
    """Close `capture` of the gap to the best plant making the same product. Same thresholds as profit.opportunities."""
    n = t.copy()
    for lv in levers:
        col = LEVERS[lv][0]
        for _, g in t[t[col].notna()].groupby("product_id"):
            best = float(g[col].min())
            for i, v in g[col].astype(float).items():
                if v - best > (0.001 if col == "rej" else pf.MIN_GAP * best):
                    cut = capture * (v - best)
                    n.at[i, col] = v - cut
                    if col != "rej":
                        n.at[i, "unit"] = n.at[i, "unit"] - cut
    n["good_cost"] = n.unit / (1 - n.rej.astype(float).fillna(0))
    return n


def _split(n: pd.DataFrame, wide: dict) -> list[float]:
    s = pywraplp.Solver.CreateSolver("GLOP")
    rej = n.rej.astype(float).fillna(0)
    x = []
    for i, r in n.iterrows():
        hi = r.good if r.locked or not r.can_gain else max(r.good, r.max_made * (1 - rej[i]))
        x.append(s.NumVar(r.good if r.locked else 0, hi, f"x{i}"))
    for _, g in n.groupby("product_id"):
        s.Add(sum(x[i] for i in g.index) == float(g.good.sum()))
    for p, g in n.groupby("plant_id"):
        if p in wide:
            s.Add(sum(x[i] * (1 / (1 - rej[i])) for i in g.index) <= max(wide[p], float((g.good / (1 - rej[g.index])).sum())))
    s.Minimize(sum(x[i] * float(n.good_cost[i] + n.fr[i]) for i in n.index))
    if s.Solve() != pywraplp.Solver.OPTIMAL:
        raise ApiError(500, "no_solution", "The production split could not be solved.")
    return [max(0.0, v.solution_value()) for v in x]


def _run(t, wide, levers, moves, capture):
    n = _improve(t, levers, capture)
    n["units"] = _split(n, wide) if moves else t.good
    return n, float((n.units * n.good_cost).sum()), float((n.units * n.fr).sum())


def compare(db: Session, f: an.Filters, months: int = 12) -> dict:
    if not 1 <= months <= 60:
        raise ApiError(422, "bad_horizon", "Choose a horizon of 1 to 60 months.")
    t, ds, df, wide, notes = _prepare(db, f)
    span = (df.date.max() - df.date.min()).days + 1
    k = months * 365 / 12 / span
    priced = t.price.notna().all()
    make0, fr0 = float((t.good * t.good_cost).sum()), float((t.good * t.fr).sum())
    rev = float((t.good * t.price).sum()) if priced else None
    out = []
    for sid, name, levers, moves, what in MENU:
        if any(t[LEVERS[lv][0]].isna().all() for lv in levers):
            notes.append(f"{name}: not calculated, because the dataset has no data for it."); continue
        n, mk, fr = _run(t, wide, levers, moves, pf.CAPTURE)
        save = make0 + fr0 - mk - fr
        d = n.units - t.good
        used = (n.units / (1 - n.rej.astype(float).fillna(0)) / n.max_made).where(n.max_made.notna())
        top = used.idxmax() if used.notna().any() else None
        # where the money comes from, plant by plant (each plant's own unit-cost change on the units it keeps making)
        gain = (t.good_cost - n.good_cost) * n.units
        out.append({"id": sid, "name": name, "what": what, "moves_production": moves, "levers": list(levers),
                    "saving": save * k, "making_saving": (make0 - mk) * k, "freight_saving": (fr0 - fr) * k,
                    "first_period_saving": save * k * max(0, months - START_MONTHS) / months,
                    "contribution_after": (rev - mk - fr) * k if priced else None, "contribution_change_pct": save / (rev - make0 - fr0) if priced and rev > make0 + fr0 else None,
                    "units_moved": float(d[d > 0].sum()) * k,
                    "moves": sorted(({"product": t["product"][i], "plant": t.plant[i], "change": float(d[i]) * k} for i in t.index if abs(d[i]) > 1), key=lambda m: (m["product"], -m["change"])),
                    "busiest": {"plant": t.plant[top], "product": t["product"][top], "used": float(used[top])} if top is not None else None,
                    "by_plant": sorted(({"plant": p, "saving": float(g.sum()) * k} for p, g in gain.groupby(t.plant) if abs(g.sum()) > 1), key=lambda r: -r["saving"]) if levers else [],
                    "sensitivity": [{"capture": c, "saving": (make0 + fr0 - sum(_run(t, wide, levers, moves, c)[1:])) * k} for c in (0.25, 0.75)] if levers else [],
                    "split": [{"product_id": int(t.product_id[i]), "plant_id": int(t.plant_id[i]), "units": float(n.units[i]), "good_cost": float(n.good_cost[i]), "fr": float(n.fr[i]),
                               "made": float(n.units[i] / (1 - (n.rej[i] if pd.notna(n.rej[i]) else 0)))} for i in t.index]})
    out.sort(key=lambda s: -s["saving"])
    return an._clean({"dataset": an.dataset_summary(db, ds), "period": f"{df.date.min().date()} to {df.date.max().date()}", "period_days": span, "months": months, "scale": k,
                      "baseline": {"making_cost": make0 * k, "freight": fr0 * k, "revenue": rev * k if priced else None, "contribution": (rev - make0 - fr0) * k if priced else None, "good_units": float(t.good.sum()) * k},
                      "strategies": out, "notes": notes, "freight_complete": bool(t.fr_known.all()),
                      "assumptions": [f"The next {months} months repeat the volume, mix, prices and cost levels of {df.date.min():%b %Y} to {df.date.max():%b %Y}. This is not a demand forecast.",
                                      f"Plants close {pf.CAPTURE:.0%} of the gap to the best plant making the same product. The low and high cases use 25% and 75%.",
                                      "The cost of making the improvements is not known, so it is not deducted.",
                                      f"The first-{months}-month figure assumes savings start after {START_MONTHS} months.",
                                      "Unit cost stays the same as volume moves between plants.",
                                      "Contribution here is after freight, and before overheads, tax and finance cost."]})


def growth(db: Session, f: an.Filters, months: int = 12) -> dict:
    """What extra sales would be worth if customers wanted them. Spare capacity is measured; demand is not known."""
    t, ds, df, wide, notes = _prepare(db, f)
    k = months * 365 / 12 / ((df.date.max() - df.date.min()).days + 1)
    rows, made = [], t.groupby("plant_id").made.sum()
    for pid, g in t.groupby("product_id"):
        g = g[g.can_gain & ~g.locked].assign(max_made=lambda d: [min(x, y + max(0.0, wide[p] - made[p]) if p in wide else x) for x, y, p in zip(d.max_made, d.made, d.plant_id)]).assign(all_in=lambda d: d.good_cost + d.fr, spare=lambda d: (d.max_made * (1 - d.rej.astype(float).fillna(0)) - d.good).clip(lower=0))
        g = g[g.spare > 0].sort_values("all_in")
        total, name = float(t[t.product_id == pid].good.sum()), t[t.product_id == pid]["product"].iloc[0]
        if g.empty or pd.isna(g.price.iloc[0]):
            notes.append(f"{name}: no spare capacity or no selling price, so extra sales are not valued."); continue
        need, val = total * 0.01, 0.0
        for r in g.itertuples():
            u = min(need, r.spare); val += u * (r.price - r.all_in); need -= u
        rows.append({"product": name, "spare_units": float(g.spare.sum()) * k, "spare_pct": float(g.spare.sum()) / total, "per_unit": float(g.price.iloc[0] - g.all_in.iloc[0]), "plant": g.plant.iloc[0],
                     "value_of_1pct": val * k if need <= 1e-6 else None})
    rows.sort(key=lambda r: -r["per_unit"])
    ok = [r["value_of_1pct"] for r in rows if r["value_of_1pct"] is not None]
    return an._clean({"dataset": an.dataset_summary(db, ds), "months": months, "rows": rows, "value_of_1pct_all": sum(ok) if ok and len(ok) == t.product_id.nunique() else None, "notes": notes,
                      "assumptions": ["Spare capacity is measured per product, within what the whole plant has left. Products share plants, so the spare units cannot all be used at once.", "Customer demand is not in the data. These figures only apply if the extra units can be sold at today's price."]})


def freight(db: Session, f: an.Filters, months: int = 12) -> dict:
    """Freight per unit from every plant that makes a product to where its approved orders go."""
    t, ds, df, _, notes = _prepare(db, f)
    k, t = months * 365 / 12 / ((df.date.max() - df.date.min()).days + 1), t[t.fr_known]
    if t.empty:
        raise ApiError(422, "no_orders", "Freight needs approved orders, to show where products are sent.")
    rows = [{"product": r.product, "plant": r.plant, "per_unit": r.fr, "cost": r.fr * r.good * k, "making": r.good_cost} for r in t.itertuples()]
    prods = [{"product": g["product"].iloc[0], "cheapest_plant": g.plant[g.fr.idxmin()], "cheapest": float(g.fr.min()), "dearest_plant": g.plant[g.fr.idxmax()], "dearest": float(g.fr.max()),
              "share_of_cost": float((g.fr * g.good).sum() / ((g.fr + g.good_cost) * g.good).sum())} for _, g in t.groupby("product_id")]
    return an._clean({"dataset": an.dataset_summary(db, ds), "months": months, "rows": rows, "products": prods, "total": sum(r["cost"] for r in rows), "notes": notes,
                      "by_plant": sorted(({"plant": p, "cost": float((g.fr * g.good).sum()) * k} for p, g in t.groupby("plant")), key=lambda r: -r["cost"]),
                      "assumptions": ["Freight per unit uses full trucks and the destinations in the approved order book.", "Lanes without a contract rate use the distance estimate in Pricing and freight."]})


def check(db: Session, f: an.Filters, r: dict) -> list[str]:
    """Independent re-check of compare(): volumes, capacity and money are recomputed from the returned split and the finance engine."""
    t, _, _, wide, _ = _prepare(db, f)
    want = t.groupby("product_id").good.sum()
    lim = {(int(a), int(b)): (m * (1 + 1e-6) if pd.notna(m) else None, float(g)) for a, b, m, g in zip(t.plant_id, t.product_id, t.max_made, t.good)}
    made0, k, bad = t.groupby("plant_id").made.sum(), r["scale"], []
    fin = pf.summary(db, f)["total"]["cost"]
    if abs(r["baseline"]["making_cost"] / k - fin) > max(1.0, fin * 1e-6):
        bad.append("the starting cost differs from the finance engine")
    for s in r["strategies"]:
        d = pd.DataFrame(s["split"])
        if ((d.groupby("product_id").units.sum() - want).abs() > want * 1e-5 + 1).any():
            bad.append(f"{s['name']}: units do not add up")
        for x in d.itertuples():
            cap, now = lim[(x.plant_id, x.product_id)]
            if x.units > now + 1 and (cap is None or x.made > cap + 1):
                bad.append(f"{s['name']}: a plant is over capacity")
        for p, u in d.groupby("plant_id").made.sum().items():
            if p in wide and u > max(wide[p], made0[p]) * (1 + 1e-5) + 1:
                bad.append(f"{s['name']}: a plant is over its site capacity")
        cost = float((d.units * (d.good_cost + d.fr)).sum()) * k
        if abs(r["baseline"]["making_cost"] + r["baseline"]["freight"] - cost - s["saving"]) > max(1.0, cost * 1e-6):
            bad.append(f"{s['name']}: the saving does not reconcile")
    by = {s["id"]: s["saving"] for s in r["strategies"]}
    if "S6" in by and any(v > by["S6"] * (1 + 1e-6) + 1 for v in by.values()):
        bad.append("the combined strategy is worse than one of its parts")
    if bad:
        raise ApiError(500, "validation_failed", "Validation failed: " + "; ".join(sorted(set(bad))))
    return ["Starting cost agrees with the finance engine", "Every strategy delivers the same units as today", "No plant is over its product or site capacity", "Savings recalculated from the unit costs"]
