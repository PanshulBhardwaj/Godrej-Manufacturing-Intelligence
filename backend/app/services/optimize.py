"""Phase 3: production allocation with mathematical optimisation (Google OR-Tools, SCIP MIP).

Decision variables: integer units x_p assigned to each eligible plant p.
Constraints : sum(x) = net order quantity; 0 <= x_p <= free capacity of p before the deadline
              (product capacity - commitments proxy, reduced by historical machine availability);
              optional minimum batch (x_p = 0 or x_p >= B); eligibility + quality gates are applied
              before solving (same gates as Phase 2).
Objectives  : cost | time | quality | balance | risk. Each is solved first; ties are then broken by the
              lowest total cost (lexicographic), so the answer is stable and never needlessly expensive.
Numbers are ESTIMATES built from historical unit cost / availability, not quotes or guarantees.
"""
from __future__ import annotations

import math
from datetime import timedelta

import numpy as np
from ortools.linear_solver import pywraplp
from sqlalchemy.orm import Session

from ..models import OptimizationResult, Product
from . import analytics as an
from . import allocation as al
from . import bizcal
from . import recommend as rc
from .analytics import ApiError
from .solver import NoAnswer, outcome

OBJECTIVES = {
    "cost": "Minimize total manufacturing cost",
    "time": "Minimize delivery time",
    "quality": "Maximize quality (fewest expected rejects)",
    "balance": "Balance load between plants",
    "risk": "Minimize operational risk",
}


def config() -> dict:
    return {"objectives": OBJECTIVES, "assumptions": rc.config()["assumptions"] + [
        "The optimiser is deterministic (SCIP mixed-integer programming); ties are broken by lowest total cost.",
        "Operational risk = 1 - the average of machine, delivery, quality and material-availability scores (0-100) from history.",
        "'Balance load' minimises the highest share of any plant's available capacity that the order consumes.",
        "If no deadline is given, capacity is counted over a planning horizon (default 90 days) so the model stays bounded.",
        "Finished-goods inventory on hand reduces the quantity that has to be produced; no other inventory data is used."]}


# ---------------- model ----------------
def _model(P, net, min_batch):
    s = pywraplp.Solver.CreateSolver("SCIP")
    s.SetTimeLimit(15_000)
    x = [s.IntVar(0, int(math.floor(p["cap"])), f"x{i}") for i, p in enumerate(P)]
    s.Add(s.Sum(x) == int(net))
    if min_batch and min_batch > 0:
        for i, p in enumerate(P):
            y = s.BoolVar(f"y{i}")
            s.Add(x[i] <= int(math.floor(p["cap"])) * y)
            s.Add(x[i] >= int(min_batch) * y)
    return s, x


def _primary(s, x, P, objective):
    if objective == "cost":
        return s.Sum([p["cost"] * x[i] for i, p in enumerate(P)])
    if objective == "quality":
        return s.Sum([p["rej"] * x[i] for i, p in enumerate(P)])
    if objective == "risk":
        return s.Sum([p["risk"] * x[i] for i, p in enumerate(P)])
    if objective == "balance":
        u = s.NumVar(0, 1, "u")
        for i, p in enumerate(P):
            s.Add(x[i] <= u * p["cap"])
        return u
    raise ApiError(422, "bad_objective", f"objective must be one of {list(OBJECTIVES)}")


class Quantities(list):
    def __init__(self, v, proven=True):
        super().__init__(v)
        self.proven = proven


def _solve(P, net, min_batch, objective):
    if not P:
        return None
    if objective == "time":                      # the smallest number of working days that is enough, then the cheapest plan that keeps it
        last = max(_days(p, p["cap"]) for p in P)
        n = al._first(1, last, lambda n: _solve(_within(P, n), net, min_batch, "cost") is not None)
        return _solve(_within(P, n), net, min_batch, "cost")
    s, x = _model(P, net, min_batch)
    expr = _primary(s, x, P, objective)
    s.Minimize(expr)
    proven = outcome(s)
    if proven is None:
        return None
    best = expr.solution_value()
    sol = [v.solution_value() for v in x]
    if objective != "cost":                      # lexicographic tie-break on cost
        s2, x2 = _model(P, net, min_batch)
        e2 = _primary(s2, x2, P, objective)
        s2.Add(e2 <= best * (1 + 1e-7) + 1e-7)
        s2.Minimize(s2.Sum([p["cost"] * x2[i] for i, p in enumerate(P)]))
        try:
            tie = outcome(s2)
        except NoAnswer:             # only the tie-break by cost failed; the plan itself stands
            tie = None
        if tie is not None:
            sol = [v.solution_value() for v in x2]
        proven = proven and bool(tie)
    q = [int(round(v)) for v in sol]
    diff = int(net) - sum(q)                      # integer rounding safety
    if diff:
        i = max(range(len(P)), key=lambda k: P[k]["cap"] - q[k]); q[i] += diff
    return Quantities(q, proven)


def _can(p, n):
    """Units plant p can make in n working days, after its approved orders and any outage. The one rule behind the capacity, the dates and the earliest day."""
    if n <= 0:
        return 0.0
    if p.get("room") is None:
        full = p["eff"] * n
    else:
        full = p["memo"][n] if n in p["memo"] else p["memo"].setdefault(n, p["room"](bizcal.after(p["start"], n)))
    lost, off = p.get("lost_equiv", 0), p.get("out_off", 0)
    return full if not lost or n <= off else max(_can(p, off), full - p["eff"] * lost, 0.0)


def _days(p, v):
    """Working days plant p needs for v units."""
    return al._first(1, 3000, lambda n: _can(p, n) >= v - 1e-6)


def _within(P, n):
    """The same plants, each with only the units it can finish in n working days."""
    return [{**p, "cap": min(p["cap"], math.floor(_can(p, n) + 1e-6))} for p in P]


def _plan_metrics(P, q, net, start, win_days):
    used = [(p, v) for p, v in zip(P, q) if v > 0]
    if not used:
        return None
    cost = sum(p["cost"] * v for p, v in used)
    days = max(_days(p, v) for p, v in used)
    rej_ok = all(p["rej"] is not None for p, _ in used)
    return {"total_cost": cost, "avg_unit_cost": cost / net, "working_days": days,
            "completion": str(bizcal.after(start, days)),
            "expected_acceptance": (1 - sum(p["rej"] * v for p, v in used) / net) if rej_ok else None,
            "plants_used": len(used), "max_load": max(v / p["cap"] for p, v in used if p["cap"] > 0),
            "risk_index": sum(p["risk"] * v for p, v in used) / net}


def optimize(db: Session, req: dict, actor: str | None = None, persist: bool = True) -> dict:
    prod = db.get(Product, req["product_id"])
    if not prod:
        raise ApiError(404, "product_not_found", "Product does not exist.")
    objective = req.get("objective", "cost")
    if objective not in OBJECTIVES:
        raise ApiError(422, "bad_objective", f"objective must be one of {list(OBJECTIVES)}")
    qty = float(req["quantity"])
    inv = float(req.get("inventory_on_hand") or 0)
    if qty <= 0 or inv < 0:
        raise ApiError(422, "bad_quantity", "Quantity must be positive and inventory cannot be negative.")
    net = float(max(0, math.ceil(qty - inv - 1e-9)))   # whole units, rounded up so the order is never short
    bizcal.use(db)
    start = req.get("start_date") or bizcal.today()
    deadline = req.get("deadline")
    if deadline and deadline < start:
        raise ApiError(422, "bad_deadline", "The deadline is before the start date.")
    horizon = int(req.get("horizon_days") or 90)
    window_end = deadline or (start + timedelta(days=horizon))
    min_batch = float(req.get("min_batch_units") or 0)

    base = rc.recommend(db, {"dataset_id": req.get("dataset_id"), "product_id": prod.id, "quantity": max(net, 1.0), "start_date": start,
                             "deadline": window_end, "min_acceptance_pct": req.get("min_acceptance_pct"), "objective": "balanced",
                             "history_from": req.get("history_from"), "history_to": req.get("history_to"), "_allow_partial": True, "_ignore_commitments": req.get("_ignore_commitments"), "_rooms": True},
                       persist=False)
    excluded = list(base["excluded"])
    P = []
    for r in base["ranking"]:
        reasons = []
        if r["est_unit_cost"] is None:
            reasons.append("No cost history for this product at this plant, so it cannot be priced (missing data is never treated as zero).")
        if objective == "quality" and r["rejection_rate"] is None:
            reasons.append("No rejection data, so quality cannot be optimised for this plant.")
        if not r["effective_daily_output"] or r["max_units_by_deadline"] is None:
            reasons.append("Capacity within the window cannot be determined.")
        if reasons:
            excluded.append({"plant_id": r["plant_id"], "plant": r["plant"], "stage": "data", "reasons": reasons}); continue
        crit = {c["key"]: c["score"] for c in r["suitability"]["criteria"]}
        rel = [crit[k] for k in ("machine", "delivery", "quality", "materials") if k in crit]
        P.append({"plant_id": r["plant_id"], "plant": r["plant"], "cost": r["est_unit_cost"], "rej": r["rejection_rate"],
                  "eff": r["effective_daily_output"], "cap": r["max_units_by_deadline"], "free_daily": r["free_daily_capacity"],
                  "room": base["_rooms"].get(r["plant_id"]), "start": start, "memo": {},
                  "committed": None if r["committed_daily"] is None else r["committed_daily"] + r["booked_units"] / max(1, rc._wd(start, window_end)), "daily_cap": r["daily_capacity"], "acc": r["acceptance_rate"],
                  "risk": (100 - float(np.mean(rel))) / 100 if rel else 0.5, "overall_rank": r["overall_plant_rank"], "row": r})

    wd_window = rc._wd(start, window_end)
    notes_out = []
    seen: dict[int, dict] = {}           # plant -> {day: worst share of output lost}; overlapping entries are not counted twice
    for o in (req.get("outages") or []):
        p = next((x for x in P if x["plant_id"] == o["plant_id"]), None)
        if p is None:
            notes_out.append(f"Outage ignored: plant {o['plant_id']} is not eligible for this product, so it was not in the plan anyway.")
            continue
        a, b = max(start, o["start_date"]), min(window_end, o["end_date"])
        rem = float(o.get("remaining_output_pct", 0)) / 100.0
        days_hit, le = seen.setdefault(p["plant_id"], {}), 0.0
        for n in range((b - a).days + 1 if b >= a else 0):
            d = a + timedelta(days=n)
            if (1 - rem) > days_hit.get(d, 0):
                le += ((1 - rem) - days_hit.get(d, 0)) * base["_share"](p["plant_id"], d)      # on the plant's own calendar
                days_hit[d] = 1 - rem
        if le <= 0:
            notes_out.append(f"{p['plant']}: the outage falls outside the planning window, so it has no effect.")
            continue
        lost_units = min(p["cap"], p["eff"] * le)
        p["lost_equiv"] = p.get("lost_equiv", 0) + le
        p["lost_units"] = p.get("lost_units", 0) + lost_units
        p["cap"] = max(0.0, p["cap"] - lost_units)
        p["out_off"] = max(0, rc._wd(start, a) - 1) if a > start else 0
        notes_out.append(f"{p['plant']} loses about {le:.0f} working days ({lost_units:,.0f} units of capacity) to the outage.")
    for p in P:
        p["cap"] = math.floor(p["cap"] + 1e-6)      # half units at two plants are not one unit
        if p["plant_id"] in base["_booked"]:
            notes_out.append(f"{p['plant']}: its approved orders come first and are already subtracted.")
    out = {"dataset": base["dataset"], "product": base["product"],
           "request": {"quantity": qty, "inventory_on_hand": inv, "net_quantity": net, "objective": objective, "objective_label": OBJECTIVES[objective],
                       "start_date": str(start), "deadline": str(deadline) if deadline else None, "planning_window_end": str(window_end),
                       "horizon_days": None if deadline else horizon, "min_batch_units": min_batch or None,
                       "min_acceptance_pct": base["request"]["min_acceptance_pct"], "history_from": base["request"]["history_from"],
                       "history_to": base["request"]["history_to"]},
           "excluded": excluded, "allocation": [], "alternatives": [], "constraints": [], "explanation": [], "status": "optimal",
           "disclaimer": "Estimates from historical performance; not a quote, a booking or a guarantee of savings.", "assumptions": config()["assumptions"]}

    out["outage_notes"], out["notices"] = notes_out, rc.not_checked(db, [p["plant_id"] for p in P])
    if net == 0:
        out.update(status="no_production_needed", message="Inventory on hand already covers the order; nothing needs to be produced.")
        return _save(db, out, prod, actor, persist)
    if not P:
        out.update(status="infeasible", message="No plant is eligible and feasible for this product. See the excluded list for the reasons.")
        return _save(db, out, prod, actor, persist)

    total_cap = sum(p["cap"] for p in P)
    if total_cap < net:
        eff_sum = sum(p["eff"] for p in P)
        need = al._first(1, 3000, lambda n: sum(math.floor(_can(p, n) + 1e-6) for p in P) >= net) if eff_sum else None
        need = None if need == 3000 else need
        earliest = str(bizcal.after(start, need)) if need else None
        out.update(status="infeasible", message=(f"Even using every eligible plant, only about {total_cap:,.0f} of the {net:,.0f} units can be produced by {window_end}. "
                   f"Shortfall: {net - total_cap:,.0f} units. " + (f"Producing the full quantity would take about {need} working days (earliest completion {earliest}) if capacity is unchanged." if earliest else "")),
                   shortfall=net - total_cap, earliest_completion=earliest)
        out["constraints"] = [f"{p['plant']}: at most {p['cap']:,.0f} units available before {window_end}" for p in P]
        return _save(db, out, prod, actor, persist)

    try:
        q = _solve(P, net, min_batch, objective)
    except NoAnswer as e:
        out.update(status="not_solved", message=f"{e.text} This does not mean that the order cannot be made. Try again, or give it to a planner.")
        return _save(db, out, prod, actor, persist)
    if q is None:
        out.update(status="infeasible", message="The constraints (capacity, deadline, minimum batch size) cannot all be satisfied. Try a smaller minimum batch or a later deadline.")
        return _save(db, out, prod, actor, persist)

    if not q.proven:
        out.update(status="feasible", message="This plan can be carried out, but the calculation did not prove that it is the best one.")
    # ---- chosen plan ----
    plan = _plan_metrics(P, q, net, start, wd_window)
    for p, v in zip(P, q):
        days = _days(p, v) if v else 0
        before = (p["committed"] / p["daily_cap"]) if p["daily_cap"] and p["committed"] is not None else None
        win = max(wd_window, 1)
        after = ((p["committed"] * win + v) / (p["daily_cap"] * win)) if p["daily_cap"] and p["committed"] is not None else None
        out["allocation"].append({"plant_id": p["plant_id"], "plant": p["plant"], "quantity": v, "share": v / net, "unit_cost": p["cost"], "cost": p["cost"] * v,
                                  "working_days": days, "completion": str(bizcal.after(start, days)) if v else None,
                                  "expected_rejects": (p["rej"] * v) if p["rej"] is not None else None, "capacity_limit": p["cap"],
                                  "capacity_used_pct": v / p["cap"] if p["cap"] else None, "utilization_before": before, "utilization_after": after,
                                  "overall_plant_rank": p["overall_rank"]})
    out["plan"] = plan

    # ---- what constrains the answer ----
    cons = []
    for a in out["allocation"]:
        if a["quantity"] > 0 and a["capacity_limit"] and a["quantity"] >= a["capacity_limit"] - 1:
            cons.append(f"{a['plant']} is at its capacity limit ({a['capacity_limit']:,.0f} units before {window_end}); more cannot be assigned there.")
        if a["quantity"] == 0:
            cons.append(f"{a['plant']} receives no units: " + _why_unused(a, out["allocation"], objective))
    slack = total_cap - net
    if slack / net < 0.10:
        cons.append(f"The {'deadline' if deadline else 'planning horizon'} is tight: eligible plants have only {slack:,.0f} units ({slack / net * 100:.1f}%) of spare capacity beyond the order.")
    if min_batch:
        cons.append(f"Minimum batch size of {min_batch:,.0f} units applies: a plant either makes none or at least that many.")
    if inv:
        cons.append(f"{inv:,.0f} units of inventory on hand reduce the production requirement from {qty:,.0f} to {net:,.0f}.")
    for e in excluded:
        cons.append(f"{e['plant']} is not considered: {e['reasons'][0]}")
    out["constraints"] = cons

    if req.get("_skip_alternatives"):
        out["constraints"] = cons + out["outage_notes"]
        return _save(db, out, prod, actor, persist)
    cons += out["outage_notes"]
    out["constraints"] = cons
    # ---- alternatives (every objective + two baselines), all solved on the same data ----
    alts = []
    for k, label in OBJECTIVES.items():
        can = not (k == "quality" and any(p["rej"] is None for p in P))
        try:
            qq = _solve(P, net, min_batch, k) if can else None
        except NoAnswer as e:
            alts.append({"key": k, "label": OBJECTIVES[k], "kind": "objective", "chosen": False, "feasible": False, "metrics": None, "note": e.text})
            continue
        PP = P
        m = _plan_metrics(PP, qq, net, start, wd_window) if qq else None
        alts.append({"key": k, "label": label, "kind": "optimised", "chosen": k == objective, "feasible": m is not None, "metrics": m,
                     "allocation": {p["plant"]: v for p, v in zip(PP, qq) if v} if qq else None})
    single = sorted([p for p in P if p["cap"] >= net], key=lambda p: p["cost"])
    if single:
        sp = single[0]; qq = [net if p is sp else 0 for p in P]
        m = _plan_metrics(P, qq, net, start, wd_window)
        alts.append({"key": "single", "label": f"Cheapest single plant ({sp['plant']})", "kind": "baseline", "chosen": False, "feasible": True, "metrics": m, "allocation": {sp["plant"]: int(net)}})
    else:
        alts.append({"key": "single", "label": "Any single plant", "kind": "baseline", "chosen": False, "feasible": False, "metrics": None,
                     "note": f"No single plant can make {net:,.0f} units by {window_end} (largest: {max(p['cap'] for p in P):,.0f})."})
    qq = [int(math.floor(net * p["cap"] / total_cap)) for p in P]; qq[0] += int(net) - sum(qq)
    if min_batch == 0 or all(v == 0 or v >= min_batch for v in qq):
        alts.append({"key": "pro_rata", "label": "Split in proportion to capacity (no optimisation)", "kind": "baseline", "chosen": False, "feasible": True,
                     "metrics": _plan_metrics(P, qq, net, start, wd_window), "allocation": {p["plant"]: v for p, v in zip(P, qq) if v}})
    out["alternatives"] = alts
    out["explanation"] = _explain(out, alts, objective)
    return _save(db, out, prod, actor, persist)


def _why_unused(a, allocation, objective):
    others = [x for x in allocation if x["quantity"] > 0]
    if objective == "cost" and others and a["unit_cost"] is not None:
        cheaper = min(x["unit_cost"] for x in others)
        return f"its estimated cost (₹{a['unit_cost']:.2f}/unit) is above the allocated plants (from ₹{cheaper:.2f}) and their free capacity is enough."
    return f"the {OBJECTIVES[objective].lower()} objective is met without it, or a minimum batch rules it out."


def _explain(out, alts, objective):
    plan = out["plan"]
    chosen = next(a for a in alts if a["chosen"])
    plan_txt = ", ".join(f"{a['plant']} {a['quantity']:,.0f}" for a in out["allocation"] if a["quantity"] > 0)
    lines = [f"Chosen allocation ({OBJECTIVES[objective].lower()}): {plan_txt}. Estimated cost ₹{plan['total_cost']:,.0f} "
             f"(₹{plan['avg_unit_cost']:.2f}/unit), completion about {plan['completion']} ({plan['working_days']} working days)."]
    for a in alts:
        if a["chosen"]:
            continue
        if not a["feasible"]:
            lines.append(f"{a['label']}: not feasible. {a.get('note', '')}".strip()); continue
        if a.get("allocation") == chosen.get("allocation"):
            lines.append(f"{a['label']}: gives the same split, so there is no difference."); continue
        m, parts = a["metrics"], []
        dc = m["total_cost"] - plan["total_cost"]
        if abs(dc) >= 1:
            parts.append(f"costs ₹{abs(dc):,.0f} {'more' if dc > 0 else 'less'}")
        dd = m["working_days"] - plan["working_days"]
        if dd:
            parts.append(f"finishes {abs(dd)} working day{'s' if abs(dd) > 1 else ''} {'later' if dd > 0 else 'earlier'}")
        if m["expected_acceptance"] is not None and plan["expected_acceptance"] is not None and abs(m["expected_acceptance"] - plan["expected_acceptance"]) >= 5e-5:
            parts.append(f"expected acceptance {m['expected_acceptance'] * 100:.2f}% vs {plan['expected_acceptance'] * 100:.2f}%")
        if abs(m["max_load"] - plan["max_load"]) >= 0.01:
            parts.append(f"peak plant load {m['max_load'] * 100:.0f}% vs {plan['max_load'] * 100:.0f}%")
        lines.append(f"{a['label']}: " + ("; ".join(parts) if parts else "practically identical") + " (estimates from history).")
    return lines


def _save(db, out, prod, actor, persist):
    out = an._clean(out)
    if persist:
        rec = OptimizationResult(dataset_id=out["dataset"]["id"], request=an._clean({**out["request"], "product_id": prod.id, "actor": actor}), result=out)
        db.add(rec); db.commit()
        out["id"], out["created_at"] = rec.id, rec.created_at.isoformat()
    return out
