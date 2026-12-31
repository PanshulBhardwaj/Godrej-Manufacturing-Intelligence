"""Long-term investments: cash flow, NPV, IRR, payback, sensitivity, and the best set within a budget.

The app knows today's cost, contribution and capacity. It does not know what a machine costs or what the market will take, so those are the
user's inputs, they are labelled as such, and every option is also tested when things go worse than planned.
"""
from __future__ import annotations

from itertools import combinations

import pandas as pd
from sqlalchemy.orm import Session

from . import analytics as an
from . import strategy as st
from .allocation import inr
from .analytics import ApiError

TYPES = {"capacity": "Add capacity at a plant", "new_plant": "Build a new plant", "automation": "Automate", "outsource": "Outsource", "energy": "Energy or renewable project", "other": "Other"}


def npv(rate: float, flows: list[float]) -> float:
    return sum(c / (1 + rate) ** i for i, c in enumerate(flows))


def irr(flows: list[float]) -> float | None:
    """None when there is no single meaningful rate."""
    signs = [c > 0 for c in flows if abs(c) > 1e-9]
    if sum(a != b for a, b in zip(signs, signs[1:])) != 1:
        return None
    lo, hi = -0.99, 10.0
    if npv(lo, flows) * npv(hi, flows) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if npv(lo, flows) * npv(mid, flows) > 0 else (lo, mid)
    return (lo + hi) / 2


def payback(flows: list[float]) -> float | None:
    run = 0.0
    for i, c in enumerate(flows):
        if run < 0 <= run + c:
            return i - 1 + -run / c if i else 0.0
        run += c
    return None


def flows(o: dict, c: dict, benefit=1.0, cost=1.0, delay=0) -> list[float]:
    """Year 0 is the spending. Then: ramp up, growth, running cost, tax with straight-line depreciation, resale at the end."""
    capex, out = o["capex"] * cost, [-o["capex"] * cost - o.get("working_capital", 0)]
    ramp = o.get("ramp") or [1.0]
    for y in range(1, c["years"] + 1):
        yr = y - delay
        on = 0.0 if yr < 1 else ramp[min(yr, len(ramp)) - 1]
        gain = ((o.get("units", 0) * o.get("per_unit", 0) + o.get("saving", 0)) * on * (1 + c["growth"]) ** (y - 1)) * benefit - o.get("running", 0) * (1 + c["inflation"]) ** (y - 1)
        tax = max(0.0, gain - capex / c["years"]) * c["tax"]
        out.append(gain - tax + ((o.get("resale", 0) + o.get("working_capital", 0)) if y == c["years"] else 0))
    return out


def judge(o: dict, c: dict) -> dict:
    base = flows(o, c)
    cases = {"low": flows(o, c, 0.75, 1.15, 1), "base": base, "high": flows(o, c, 1.15, 1.0, 0)}
    v = {k: npv(c["rate"], f) for k, f in cases.items()}
    exp = sum(v[k] * c["weights"][k] for k in v)
    sens = [{"what": w, "worse": npv(c["rate"], flows(o, c, *a)) - v["base"], "better": npv(c["rate"], flows(o, c, *b)) - v["base"]} for w, a, b in (("Yearly benefit 20% lower or higher", (0.8, 1, 0), (1.2, 1, 0)), ("Cost 20% higher or lower", (1, 1.2, 0), (1, 0.8, 0)), ("One year late", (1, 1, 1), (1, 1, 0)))]
    hi = {**c, "rate": c["rate"] + 0.03}; lo = {**c, "rate": max(0, c["rate"] - 0.03)}
    sens.append({"what": "Required return 3 points higher or lower", "worse": npv(hi["rate"], base) - v["base"], "better": npv(lo["rate"], base) - v["base"]})
    a, b = 0.0, 5.0                      # the share of the planned benefit at which the investment just breaks even
    even = None
    if npv(c["rate"], flows(o, c, b)) > 0 > npv(c["rate"], flows(o, c, a)):
        for _ in range(60):
            m = (a + b) / 2
            a, b = (a, m) if npv(c["rate"], flows(o, c, m)) > 0 else (m, b)
        even = b
    r = irr(base)
    verdict = "Creates value even if things go worse" if v["low"] > 0 else "Creates value only if the plan holds" if v["base"] > 0 else "Loses value on these inputs"
    return {**{k: o.get(k) for k in ("name", "type", "capex")}, "type_label": TYPES[o["type"]], "npv": v["base"], "irr": r, "payback": payback(base), "discounted_payback": payback([x / (1 + c["rate"]) ** i for i, x in enumerate(base)]), "index": v["base"] / o["capex"] if o["capex"] else None,
            "low": v["low"], "high": v["high"], "expected": exp, "expected_index": exp / o["capex"] if o["capex"] else None, "flows": base, "sensitivity": sorted(sens, key=lambda s: s["worse"]), "break_even": even, "verdict": verdict, "co2_kg_year": o.get("co2_kg_year"), "inputs": o}


def evaluate(options: list[dict], common: dict) -> dict:
    c = {"years": 10, "rate": 0.12, "tax": 0.25, "growth": 0.0, "inflation": 0.05, "budget": None, "weights": {"low": 0.3, "base": 0.5, "high": 0.2}, **{k: v for k, v in common.items() if v is not None}}
    if not options or len(options) > 10:
        raise ApiError(422, "bad_options", "Compare 1 to 10 investments.")
    if len({o["name"].strip().lower() for o in options}) < len(options):
        raise ApiError(422, "same_name", "Give every investment its own name.")
    res = sorted((judge(o, c) for o in options), key=lambda r: -r["expected"])
    pick = None
    if c["budget"]:
        best, need = (0.0, ()), lambda s: -sum(x["flows"][0] for x in s)          # all the cash of year 0: equipment and working capital
        for n in range(1, len(res) + 1):
            for s in combinations(res, n):
                if need(s) <= c["budget"] and (e := sum(x["expected"] for x in s)) > best[0]:
                    best = (e, s)
        pick = {"names": [x["name"] for x in best[1]], "spent": need(best[1]), "expected": best[0], "left": c["budget"] - need(best[1])}
    top = res[0]
    hope = next((x for x in res if x["npv"] > 0), None)
    head = ("None of these is expected to create value once the low and high cases are weighed in." + (f" {hope['name']} would, but only if everything goes to plan." if hope else "")) if top["expected"] <= 0 else f"{top['name']} has the best expected value: {inr(top['expected'])} over {c['years']} years" + (f", and it still creates value in the low case." if top["low"] > 0 else f", but it loses {inr(-top['low'])} in the low case.")
    return an._clean({"kind": "investment", "headline": head, "options": res, "common": c, "portfolio": pick,
                      "assumptions": ["All money inputs are yours. Nothing about future demand, prices or project cost is in the data.", "Low case: benefit 25% lower, cost 15% higher, one year late. High case: benefit 15% higher.", f"Expected value weighs low, planned and high {c['weights']['low']:.0%}, {c['weights']['base']:.0%} and {c['weights']['high']:.0%}. These weights are a judgement, not a measurement.",
                                      "Tax uses straight-line depreciation; losses are not carried forward. Ask your finance team for the real treatment.", "Investments are treated as independent of each other."],
                      "gaps": ["Quotes for equipment and building", "A sales forecast for the extra volume", "Prices and wages in later years"]})


def starting_points(db: Session, f: an.Filters) -> dict:
    """What the records do know, to start from: contribution per unit, capacity used and yearly cost at each plant."""
    t, ds, df, wide, notes = st._prepare(db, f)
    k = 365 / ((df.date.max() - df.date.min()).days + 1)
    out, made = [], t.groupby("plant_id").made.sum()
    t["line_max"] = t.max_made
    t["max_made"] = [min(x, y + max(0.0, wide[p] - made[p])) if p in wide and pd.notna(x) else x for x, y, p in zip(t.max_made, t.made, t.plant_id)]          # a product can grow only into what the whole plant has left
    for pid, g in t.groupby("plant_id"):
        most = float(g.line_max.sum()) if g.line_max.notna().all() else None
        if most is not None and pid in wide:
            most = min(most, max(wide[pid], float(g.made.sum())))
        good = float(g.good.sum() / g.made.sum())
        per = float(((g.price - g.good_cost - g.fr) * g.good).sum() / g.good.sum()) if g.price.notna().all() else None
        cap = most * good * k if most is not None else None          # good units, at today's mix
        out.append({"plant_id": int(pid), "plant": g.plant.iloc[0], "per_unit": per, "units": float(g.good.sum()) * k, "capacity": cap, "used": float(g.made.sum()) / most if most else None, "labour_year": float((g.labour * g.made).sum()) * k if g.labour.notna().all() else None,
                    "energy_year": float((g.energy * g.made).sum()) * k if g.energy.notna().all() else None, "unit_cost": float(g.cost.sum() / g.good.sum())})
    prods = [{"product_id": int(p), "product": g["product"].iloc[0], "units": float(g.good.sum()) * k, "making": float((g.good_cost * g.good).sum() / g.good.sum()), "freight": float((g.fr * g.good).sum() / g.good.sum()), "price": float(g.price.iloc[0]) if g.price.notna().all() else None, "used": float(g.made.sum() / g.max_made.sum()) if g.max_made.notna().all() else None} for p, g in t.groupby("product_id")]
    for p in prods:
        p["margin"] = 1 - (p["making"] + p["freight"]) / p["price"] if p["price"] else None
        p["role"] = None if p["margin"] is None else "Grow" if p["margin"] >= 0.2 and (p["used"] or 0) < 0.9 else "Add capacity" if p["margin"] >= 0.2 else "Fix cost or price" if p["margin"] < 0.1 else "Keep"
    return an._clean({"dataset": an.dataset_summary(db, ds), "plants": out, "products": sorted(prods, key=lambda p: -(p["margin"] or -1)), "notes": notes})
