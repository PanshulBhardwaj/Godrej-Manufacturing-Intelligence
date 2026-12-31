"""Company profit optimiser: which plant should make how much of what, so that the whole company earns the most.

Linear programme over every approved product and plant with recorded costs:
    max  sum x_ij (price - making cost per good unit - freight per unit) - carbon value x CO2
    s.t. least_i <= sum_j x_ij <= most_i          what customers take
         x_ij <= line capacity after downtime;  sum_i made_ij <= plant capacity
         no extra volume where quality is below the product's minimum, or deliveries are often late
         x_ij <= share limit x total_i            optional: do not depend on one plant
Unlike 'cheapest plant', a unit is made only if it earns money after everything, and a scarce line goes to the product that earns most on it.
"""
from __future__ import annotations

import pandas as pd
from ortools.linear_solver import pywraplp
from sqlalchemy.orm import Session

from . import analytics as an
from . import demand as dm
from . import green
from . import strategy as st
from .allocation import inr
from .analytics import ApiError

SHORT = 1e4        # penalty that makes missing a promised unit worse than any cost


def _solve(t: pd.DataFrame, wide: dict, most: dict, least: dict, *, value: str = "profit", carbon: float = 0.0, cap: float | None = None, share: float | None = None, closed=()) -> list[float] | None:
    s = pywraplp.Solver.CreateSolver("GLOP")
    inf, x = s.infinity(), []
    for r in t.itertuples():
        hi = 0.0 if r.plant_id in closed else r.line if r.may_grow else min(r.good, r.line)
        x.append(s.NumVar(0, max(0.0, hi), ""))
    miss = []
    for pid, g in t.groupby("product_id"):
        tot, m = sum(x[i] for i in g.index), s.NumVar(0, inf, "")
        s.Add(tot <= most[pid]); s.Add(tot + m >= least[pid]); miss.append(m)
        if share and len(g) > 1:
            for i in g.index:
                s.Add(x[i] <= share * tot)
    for p, g in t.groupby("plant_id"):
        if p in wide:
            s.Add(sum(x[i] * t.per_good[i] for i in g.index) <= max(wide[p], float((g.good * g.per_good).sum())))
    if cap is not None:
        s.Add(sum(x[i] * t.co2_unit[i] for i in t.index) <= cap)
    worth = t.price - t.good_cost - t.fr if value == "profit" else -t.good_cost if value == "making" else -(t.good_cost + t.fr)
    s.Maximize(sum(x[i] * float(worth[i] - carbon * (t.co2_unit[i] or 0) / 1000) for i in t.index) - SHORT * sum(miss))
    return [max(0.0, v.solution_value()) for v in x] if s.Solve() == pywraplp.Solver.OPTIMAL else None


def _value(t: pd.DataFrame, x, k: float, least: dict, co2: bool) -> dict:
    v = pd.Series(x, index=t.index)
    rev, make, fr = (float((v * c).sum()) * k for c in (t.price, t.good_cost, t.fr))
    used = (v * t.per_good / t.max_made)
    got = v.groupby(t.product_id).sum()
    top = v.groupby([t.product_id, t.plant_id]).sum() / got.reindex(t.product_id.unique()).reindex(v.groupby([t.product_id, t.plant_id]).sum().index.get_level_values(0)).to_numpy()
    return {"revenue": rev, "making": make, "labour": float((v * t.per_good * t.labour).sum()) * k if t.labour.notna().all() else None, "freight": fr, "contribution": rev - make - fr, "margin": (rev - make - fr) / rev if rev else None, "units": float(v.sum()) * k, "co2_kg": float((v * t.co2_unit).sum()) * k if co2 else None,
            "unmet": float(sum(max(0.0, least[p] - got.get(p, 0)) for p in least)) * k, "fullest": float(used.max()) if used.notna().any() else None, "largest_share": float(top.max()) if len(top) else None, "acceptance": float(1 - (v * t.rej0).sum() / max(1e-9, v.sum())),
            "rows": [{"product": t["product"][i], "plant": t.plant[i], "units": float(v[i]) * k, "change": float(v[i] - t.good[i]) * k, "used": float(used[i]) if pd.notna(used[i]) else None, "earns": float(t.price[i] - t.good_cost[i] - t.fr[i])} for i in t.index if v[i] > 0.5 or t.good[i] > 0.5]}


def run(db: Session, f: an.Filters, *, growth: float = 0.0, service: float = 1.0, share: float | None = None, closed: list[int] | None = None, use_forecast: bool = False, min_on_time: float = 0.0, months: int = 12) -> dict:
    if not (0 <= growth <= 2 and 0 <= service <= 1 and (share is None or 0.2 <= share <= 1) and 0 <= min_on_time <= 1 and 1 <= months <= 60):
        raise ApiError(422, "bad_settings", "Extra demand 0 to 200%, orders to serve 0 to 100%, largest plant share 20 to 100%, 1 to 60 months.")
    t, ds, df, wide, notes = st._prepare(db, f)
    if t.price.isna().any():
        raise ApiError(422, "no_price", f"Profit needs a selling price for {', '.join(sorted(t[t.price.isna()]['product'].unique()))}. Add it in Pricing and freight.")
    closed = [p for p in (closed or []) if p in set(t.plant_id)]
    if len(closed) == t.plant_id.nunique():
        raise ApiError(422, "all_closed", "At least one plant must stay open.")
    span = (df.date.max() - df.date.min()).days + 1
    k = months * 365 / 12 / span
    t["rej0"] = t.rej.astype(float).fillna(0); t["per_good"] = 1 / (1 - t.rej0)
    t["line"] = (t.max_made / t.per_good).where(t.max_made.notna(), t.good); t["line"] = t[["line", "good"]].max(axis=1)
    od = df[df.orders_completed.notna() & df.orders_on_time.notna()].groupby("plant_id")[["orders_completed", "orders_on_time"]].sum()
    ot = (od.orders_on_time / od.orders_completed).to_dict()
    late = {p for p, v in ot.items() if v < min_on_time}
    t["may_grow"] = t.can_gain & ~t.locked & ~t.plant_id.isin(late)
    if late:
        notes.append(f"No extra volume for {', '.join(sorted(t[t.plant_id.isin(late)].plant.unique()))}: on-time deliveries are below {min_on_time:.0%}.")
    u = green.per_unit(db, ds.id)
    t["co2_unit"] = [u.get((int(a), int(b))) for a, b in zip(t.plant_id, t.product_id)]
    trucks = green.factors(db)["truck_kg_per_km"]["value"]
    known = t.co2_unit.notna().all()
    if known:        # making the unit, plus the real route distance it travels
        t["co2_unit"] = t.co2_unit.astype(float) + t.km * trucks
        notes.append(f"CO₂ = making (as recorded) + route kilometres × {trucks:g} kg per truck kilometre, for full trucks, one way. It does not depend on the freight price.")
    else:
        t["co2_unit"] = 0.0; notes.append("CO₂ is not shown: electricity use is not recorded for every product and plant.")
    now = t.groupby("product_id").good.sum().to_dict()
    basis = "today's sales volume"
    if use_forecast:
        fc = {p["product_id"]: p for p in dm.demand(db, ds.id)["products"] if p["enough"] and p["reliability"] != "weak"}
        lack = [t[t.product_id == p]["product"].iloc[0] for p in now if p not in fc]
        if lack:
            notes.append(f"No reliable forecast for {', '.join(lack)}, so today's volume is used.")
        now = {p: fc[p]["next_total"] / (dm.HORIZON * 7) * span if p in fc else v for p, v in now.items()}
        basis = "the sales forecast"
    most, least = {p: v * (1 + growth) for p, v in now.items()}, {p: v * service for p, v in now.items()}
    m = green.mode(db)
    cp = m["carbon_price"] if m["mode"] == "sustainable" and known else 0.0
    base = _value(t, t.good, k, {p: 0 for p in least}, known)
    plans = [{"key": "today", "name": "As it is today", "what": "The split in the records.", **base}]

    def add(key, name, what, **kw):
        x = _solve(t, wide, most, least, share=kw.pop("share", share), closed=closed, **kw)
        if x is not None:
            plans.append({"key": key, "name": name, "what": what, **_value(t, x, k, least, known), "_x": x})
        return x
    if add("best", "Most profit for the company", "Every unit goes where it earns the most after making cost, rejects and freight.", carbon=0.0) is None:
        raise ApiError(422, "no_solution", "No plan meets these settings. Lower the share of orders to serve, or raise the largest plant share.")
    sold = pd.Series(plans[1]["_x"], index=t.index).groupby(t.product_id).sum().to_dict()          # same volume, so the comparison is fair
    keep = (most, least)
    most, least = {p: v * (1 + 1e-9) for p, v in sold.items()}, sold
    add("cheapest", "Cheapest plant for each product", "The same volume, looking only at making cost. Shown to compare: this is the usual mistake.", value="making")
    most, least = keep
    if not share:
        add("spread", "No plant makes more than 60% of a product", "Earns a little less, but one breakdown hurts less.", share=0.6)
    if known:
        if cp:
            add("green", f"Best with CO₂ valued at {inr(cp)} a tonne", "Counts CO₂ as a cost, as set under Sustainability.", carbon=cp)
        ref = plans[1]["co2_kg"] / k
        add("cut", "10% less CO₂ than the most profitable plan", "The cheapest way to cut that much.", cap=ref * 0.9)
        if plans[-1]["key"] == "cut" and plans[-1]["unmet"] > plans[1]["unmet"] + 1:
            plans.pop(); notes.append("CO₂ cannot be cut by 10% by moving production alone while every order is served. Cleaner energy would be needed.")
    chosen = next((p for p in plans if p["key"] == "green"), plans[1])
    curve = []
    if known:
        for c in (1, 0.97, 0.94, 0.91, 0.88, 0.85, 0.8):
            x = _solve(t, wide, most, least, cap=plans[1]["co2_kg"] / k * c, share=share, closed=closed)
            if x is not None:
                z = _value(t, x, k, least, known)
                if z["unmet"] <= plans[1]["unmet"] + 1:
                    curve.append({"cut": 1 - c, "co2_kg": z["co2_kg"], "contribution": z["contribution"], "cost_per_tonne": (plans[1]["contribution"] - z["contribution"]) / ((plans[1]["co2_kg"] - z["co2_kg"]) / 1000) if plans[1]["co2_kg"] - z["co2_kg"] > 1 else None})
    split = chosen
    if any(abs(sold[p] - v) > 1 for p, v in t.groupby("product_id").good.sum().items()):             # what the same plan rule earns at today's volume
        same = t.groupby("product_id").good.sum().to_dict()
        x = _solve(t, wide, same, {p: v * service for p, v in same.items()}, share=share, closed=closed, carbon=cp if chosen["key"] == "green" else 0.0)
        split = None if x is None else _value(t, x, k, {p: 0 for p in same}, known)
    today, cheap = plans[0], next((p for p in plans if p["key"] == "cheapest"), None)
    gain = chosen["contribution"] - today["contribution"]
    gain_split = None if split is None else split["contribution"] - today["contribution"]
    why = []
    move = sorted((r for r in chosen["rows"] if abs(r["change"]) > 0.005 * chosen["units"]), key=lambda r: -abs(r["change"]))[:4]
    why += [f"{r['plant']} makes {abs(r['change']):,.0f} {'more' if r['change'] > 0 else 'fewer'} units of {r['product']}; it earns ₹{r['earns']:.2f} on each." for r in move] or ["The current split is already close to the best one."]
    if cheap and chosen["contribution"] - cheap["contribution"] > 1:
        why.append(f"Choosing plants on making cost alone would earn {inr(chosen['contribution'] - cheap['contribution'])} less, because it ignores freight and what each product earns.")
    if chosen["unmet"] > 1:
        why.append(f"{chosen['unmet']:,.0f} units cannot be made with the plants left open.")
    risks = ([f"The fullest line would run at {chosen['fullest'] * 100:.0f}% of its capacity, so a breakdown leaves no room."] if (chosen["fullest"] or 0) > 0.95 else []) + ([f"One plant would make {chosen['largest_share'] * 100:.0f}% of a product."] if (chosen["largest_share"] or 0) > 0.8 else [])
    for p in plans:
        p["chosen"] = p is chosen
        if p["key"] in ("cheapest", "spread") and abs(p["contribution"] - plans[1]["contribution"]) < 1:
            p["what"] = "Gives the same result as the most profitable plan with these settings."
    xs = {p["key"]: p.pop("_x", None) for p in plans}
    ck = _check(t, xs[chosen["key"]], wide, most, chosen, k)
    return an._clean({"kind": "maximise", "dataset": an.dataset_summary(db, ds), "months": months, "gain": gain, "gain_split": gain_split, "gain_volume": None if gain_split is None else gain - gain_split, "gain_pct": gain / today["contribution"] if today["contribution"] > 0 else None, "plans": plans, "curve": curve, "why": why, "risks": risks, "checks": ck, "mode": m, "notes": notes,
                      "settings": {"growth": growth, "service": service, "share": share, "closed": closed, "use_forecast": use_forecast, "min_on_time": min_on_time},
                      "assumptions": [f"Demand is {basis}" + (f", and customers would take up to {growth:.0%} more at today's price" if growth else "") + ".", "Cost per unit stays the same when a plant's volume changes. Wages and other fixed costs do not move that neatly.", "Contribution is after making cost, rejects and freight, before overheads and tax. Raw materials are inside making cost.",
                                      "Only product and plant pairs with recorded costs are considered.", "It covers a whole period. Delivery dates of single orders are checked in Orders.", *([green.OUTSIDE] if known else [])]})


def _check(t, x, wide, most, chosen, k) -> list[str]:
    v = pd.Series(x, index=t.index)
    if (v > t.line * (1 + 1e-6) + 1).any() or any(v[g.index].sum() > most[p] * (1 + 1e-6) + 1 for p, g in t.groupby("product_id")):
        raise ApiError(500, "validation_failed", "Validation failed: the plan breaks a limit.")
    if any((v[g.index] * g.per_good).sum() > max(wide[p], float((g.good * g.per_good).sum())) * (1 + 1e-6) + 1 for p, g in t.groupby("plant_id") if p in wide):
        raise ApiError(500, "validation_failed", "Validation failed: a plant is over capacity.")
    if abs(float((v * (t.price - t.good_cost - t.fr)).sum()) * k - chosen["contribution"]) > 1:
        raise ApiError(500, "validation_failed", "Validation failed: the profit does not add up.")
    return ["No line or plant is over its capacity", "No product exceeds demand", "Contribution recalculated from every line"]
