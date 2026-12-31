"""Phase 2: product-specific plant ranking (multi-criteria decision analysis).

Suitability is NOT the Phase 1 overall performance score. It is computed from the history of
THAT product at each plant, plus feasibility for the specific order (quantity, deadline, quality).
Eligibility gates (compatibility, approval, status, capacity, quality, deadline) are applied BEFORE
ranking; a plant that fails a gate is listed with the reason and never recommended.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from functools import partial

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Plant, PlantProduct, Product, ProductionLine, Recommendation
from . import analytics as an
from . import bizcal, planner
from . import scoring as sc
from .analytics import ApiError

WEEKMASK = bizcal.WEEKMASK   # assumption: plants run 6 days/week (as in the demo data)

CRITERIA = {
    "cost": ("Manufacturing cost", "index", [0.90, 1.15], [100, 0]),
    "quality": ("Product quality (acceptance)", "%", [0.95, 0.995], [0, 100]),
    "efficiency": ("Production efficiency (plan achievement)", "%", [0.80, 1.00], [0, 100]),
    "machine": ("Machine availability", "%", [0.80, 0.97], [0, 100]),
    "delivery": ("Delivery performance (on-time)", "%", [0.80, 0.98], [0, 100]),
    "materials": ("Raw material availability", "%", [80.0, 98.0], [0, 100]),
    "capacity_slack": ("Capacity headroom for this order", "x", [1.0, 2.0], [40, 100]),
    "time_slack": ("Schedule slack vs deadline", "ratio", [0.0, 0.5], [40, 100]),
}
OBJECTIVES = {
    "cost": ("Minimize manufacturing cost", {"cost": 50, "quality": 12, "efficiency": 8, "machine": 5, "delivery": 10, "materials": 3, "capacity_slack": 6, "time_slack": 6}),
    "quality": ("Maximize quality", {"cost": 10, "quality": 55, "efficiency": 8, "machine": 7, "delivery": 8, "materials": 4, "capacity_slack": 4, "time_slack": 4}),
    "efficiency": ("Maximize production efficiency", {"cost": 10, "quality": 10, "efficiency": 35, "machine": 25, "delivery": 5, "materials": 5, "capacity_slack": 5, "time_slack": 5}),
    "delivery": ("Meet delivery requirements", {"cost": 8, "quality": 8, "efficiency": 8, "machine": 8, "delivery": 35, "materials": 5, "capacity_slack": 10, "time_slack": 18}),
    "balanced": ("Balanced performance", {"cost": 22, "quality": 20, "efficiency": 12, "machine": 8, "delivery": 15, "materials": 5, "capacity_slack": 9, "time_slack": 9}),
}


def config() -> dict:
    return {"criteria": {k: {"label": v[0], "unit": v[1], "band_x": v[2], "band_score": v[3]} for k, v in CRITERIA.items()},
            "objectives": {k: {"label": v[0], "weights": v[1]} for k, v in OBJECTIVES.items()},
            "assumptions": ["Plants operate Monday-Saturday; deadlines are counted in operating days.",
                            "Free daily capacity = product capacity (master data) minus the recent average planned (or produced) quantity of that product, "
                            "used as a proxy for existing commitments. If the order book is marked complete, that average is not used. Orders approved in this app are always subtracted.",
                            "Output is reduced by the plant's historical machine availability for this product.",
                            "Lines, shifts, people, materials and the time for changeovers count where they are set up, as in Orders. What changeovers and freight cost counts only in Orders.",
                            "Costs are the plant's recent cost per unit for this product; they are history, not a quote or a guarantee."]}


def _wd(a: date, b: date) -> int:
    return bizcal.workdays(a, b)


def not_past(db: Session, start: date | None, deadline: date | None) -> None:
    """For requests from people. Backtests and replays look at the past on purpose and do not call this."""
    bizcal.use(db)
    today = bizcal.today()
    if deadline and deadline < today:
        raise ApiError(422, "past_due", f"The deadline, {deadline}, has already passed. Choose a date from today on.")
    if start and start < today:
        raise ApiError(422, "past_start", f"Production cannot start on {start}, because that day has passed. Choose today or later.")


def _suitability(vals: dict, weights: dict) -> dict:
    parts, missing = [], []
    for key, (label, unit, xp, fp) in CRITERIA.items():
        w = float(weights.get(key, 0))
        if w <= 0:
            continue
        v = vals.get(key)
        if v is None or (isinstance(v, float) and math.isnan(v)):
            missing.append({"key": key, "label": label, "weight": w})
        else:
            parts.append({"key": key, "label": label, "unit": unit, "value": float(v), "score": float(np.interp(v, xp, fp)), "weight": w})
    tw = sum(p["weight"] for p in parts)
    allw = tw + sum(m["weight"] for m in missing)
    for p in parts:
        p["effective_weight"] = p["weight"] / tw if tw else 0
    return {"score": (sum(p["score"] * p["weight"] for p in parts) / tw) if tw else None,
            "coverage": (tw / allw) if allw else 0.0, "criteria": parts, "missing": missing}


def recommend(db: Session, req: dict, actor: str | None = None, persist: bool = True) -> dict:
    prod = db.get(Product, req["product_id"])
    if not prod:
        raise ApiError(404, "product_not_found", "Product does not exist.")
    qty = float(req["quantity"])
    if qty <= 0:
        raise ApiError(422, "bad_quantity", "Quantity must be greater than zero.")
    objective = req.get("objective", "balanced")
    if objective not in OBJECTIVES:
        raise ApiError(422, "bad_objective", f"objective must be one of {list(OBJECTIVES)}")
    weights = {**OBJECTIVES[objective][1], **(req.get("weights") or {})}
    if req.get("weights") and sum(float(v) for v in req["weights"].values()) <= 0:
        raise ApiError(422, "bad_weights", "Custom weights must include a value greater than 0.")
    bizcal.use(db)
    start = req.get("start_date") or bizcal.today()
    deadline = req.get("deadline")
    if deadline and deadline < start:
        raise ApiError(422, "bad_deadline", "The deadline is before the start date.")
    min_acc = req.get("min_acceptance_pct")
    if min_acc is None:
        min_acc = prod.min_acceptance_pct
    if min_acc is not None and not (0 < float(min_acc) <= 100):
        raise ApiError(422, "bad_quality", "Minimum acceptance must be between 0 and 100 (%).")

    f = an.Filters(dataset_id=req.get("dataset_id"))
    full, ds = an.load_frame(db, f)
    if full.empty:
        raise ApiError(422, "no_history", "The selected dataset has no records, so no recommendation can be made.")
    dmax = full.date.max().date()
    d_to = req.get("history_to") or dmax
    d_from = req.get("history_from") or (d_to - timedelta(days=89))
    hist = an.slice_dates(full, d_from, d_to)
    ref = sc.reference_costs(full)
    pdf_all = hist[hist.product_id == prod.id]
    network_ranked = {r["plant_id"]: r for r in sc.rank_plants(an._plant_kpis(hist, ref), an.get_weights(db), an.get_min_coverage(db))}

    comps = {c.plant_id: c for c in db.scalars(select(PlantProduct).where(PlantProduct.product_id == prod.id))}
    plants = list(db.scalars(select(Plant).order_by(Plant.name)))
    eligible, excluded = [], []
    for pl in plants:
        c = comps.get(pl.id)
        why = None
        if not c:
            why = "No compatibility record for this product (never assumed)."
        elif not c.is_compatible:
            why = "Marked not compatible with this product in master data."
        elif c.approval_status not in ("Approved", "Trial"):      # allow-list: an unknown status never passes
            why = f"Production of this product is not approved at this plant (status: {c.approval_status})."
        elif pl.status != "Operational":
            why = f"Plant status is '{pl.status}'."
        if why:
            excluded.append({"plant_id": pl.id, "plant": pl.name, "stage": "eligibility", "reasons": [why]})
        else:
            eligible.append((pl, c))
    if not eligible:
        return _finish(db, req, ds, prod, qty, objective, weights, start, deadline, min_acc, (d_from, d_to), [], excluded,
                       "No plant is eligible for this product. Check Plants and products → Plant–product compatibility.", actor, persist)

    # The order book. A caller that says how commitments are to be treated also subtracts the bookings itself (Orders), or replays the past (backtest).
    from . import allocation as al                       # here, because allocation.py uses this file
    count = req.get("_ignore_commitments") is None
    no_proxy = al.book_complete(db, ds.id) if count else bool(req["_ignore_commitments"])
    book = al.committed_units(db, ds.id, start, now=bizcal.now().replace(tzinfo=None)) if count else {}
    R = planner.load(db, ds.id) if count else None
    setup = R is not None and R.any()
    share = lambda pid, d: planner.day_share(R, pid, d) if setup and planner.own_days(R, pid) else _wd(d, d)      # part of a working day
    rates, rooms = al._plant_rates(db, ds.id, d_from, d_to, no_proxy) if book or setup else None, {}
    results = []
    for pl, c in eligible:
        g = pdf_all[pdf_all.plant_id == pl.id]
        reasons, notes = [], []
        if g.empty:
            excluded.append({"plant_id": pl.id, "plant": pl.name, "stage": "data",
                             "reasons": [f"No history of {prod.name} at this plant in {d_from} to {d_to}, so cost, quality and speed cannot be estimated."]})
            continue
        k = sc.compute_kpis(g, ref)
        cap = float(c.daily_capacity_units) if c.daily_capacity_units is not None else (float(g.capacity_available.mean()) if g.capacity_available.notna().any() else None)
        days = k.get("days") or 0
        plan_days = g[g.planned_qty.notna() & g.produced_qty.notna()].date.nunique()
        commit = (k["planned_total"] / plan_days) if k.get("planned_total") and plan_days else ((k["total_production"] / days) if days and k["total_production"] is not None else None)
        if no_proxy:
            commit = 0.0   # the order book, or the replayed order, replaces the plant's regular load
        avail_daily = max(0.0, cap - commit) if cap is not None and commit is not None else None
        if avail_daily is not None and pl.registered_capacity_units_per_day is not None:   # plant-wide ceiling shared by all products
            allp = hist[hist.plant_id == pl.id]
            load = 0.0 if no_proxy else float(allp.planned_qty.fillna(allp.produced_qty).groupby(allp.date).sum().mean())
            avail_daily = min(avail_daily, max(0.0, pl.registered_capacity_units_per_day - load))
        avail_f = k.get("machine_availability")
        eff_daily = avail_daily * (avail_f if avail_f is not None else 1.0) if avail_daily is not None else None
        wd_to_deadline = _wd(start, deadline) if deadline else None
        max_by_deadline = eff_daily * wd_to_deadline if (eff_daily is not None and wd_to_deadline is not None) else None
        work_days = math.ceil(qty / eff_daily - 1e-9) if eff_daily and eff_daily > 0 else None
        jobs, room, ok_share = book.get(pl.id, []), None, 1 - (k.get("rejection_rate") or 0)
        if (jobs or setup) and eff_daily and ok_share > 0:     # approved orders come first; the same calculation as in Orders, which counts good units
            pp = planner.PlantPlan(R, pl.id, prod.id, start, ok_share, daily=eff_daily) if setup else None
            if pp and pp.lines_only_elsewhere:
                excluded.append({"plant_id": pl.id, "plant": pl.name, "stage": "lines", "reasons": [f"No production line here is set up for {prod.name}."]})
                continue
            wd = partial(planner.workdays, R, pl.id) if setup and planner.own_days(R, pl.id) else None
            free = partial(al.free_units, pl.id, prod.id, eff_daily * ok_share, (avail_f if avail_f is not None else 1.0) * ok_share, rates, jobs, start, wd=wd)
            last, limited = deadline or start + timedelta(days=al.HORIZON), pp if pp and pp.active else None
            room = free(last)

            def ready(day, free=free, pp=limited, ok=ok_share):                              # units made that can be ready by a day
                n = free(day)["cap"]
                return math.ceil((min(n, pp.most(day)) if pp and n else n) / ok - 1e-6)      # good units are whole, so dividing gives 3,199.6 for 3,200 made
            rooms[pl.id] = ready
            most = ready(last)
            max_by_deadline = most if deadline else None
            if limited or wd:
                far = max(al.HORIZON, _wd(start, last))
                work_days = al._first(1, far + 1, lambda n: ready(bizcal.after(start, n)) * ok_share >= math.floor(qty * ok_share + 1e-6) - 1e-6)      # whole good units
                work_days = None if work_days > far else work_days
                if work_days is None and not deadline:
                    reasons.append(f"The lines, shifts, people and materials set up here do not allow {qty:,.0f} units within {far} working days (about {most:,.0f}).")
                if limited:
                    eff_daily = min(eff_daily, limited.usual_day())
            else:
                work_days = al._days_needed(room, qty * ok_share)
        if jobs:
            notes.append(f"{sum(u for _, u, _ in jobs):,.0f} units of approved orders are booked at this plant and come first.")
        completion = None
        if work_days:
            completion = bizcal.after(start, work_days)
        cpu = k.get("cost_per_unit")
        acc = k.get("acceptance_rate")

        # ---- gates ----
        if cap is None or avail_daily is None:
            reasons.append("Capacity cannot be determined (no capacity in master data or history).")
        elif eff_daily <= 0:
            reasons.append("No free capacity: recent planned volume already uses the full product capacity." if avail_daily <= 0 else "The lines, shifts and people set up here cannot make this product.")
        if deadline and not req.get("_allow_partial") and max_by_deadline is not None and max_by_deadline < qty - 1e-6:
            reasons.append(f"Cannot finish {qty:,.0f} units by {deadline}: about {max_by_deadline:,.0f} units of free capacity before then (short by {qty - max_by_deadline:,.0f}).")
        if min_acc is not None and acc is not None and acc * 100 < float(min_acc):
            reasons.append(f"Historical acceptance {acc * 100:.2f}% is below the required {float(min_acc):.2f}%.")
        if min_acc is not None and acc is None:
            notes.append("Quality requirement could not be checked: no rejection data for this product at this plant.")
        if c.approval_status == "Trial":
            notes.append("Product is only on trial approval at this plant.")

        net = network_ranked.get(pl.id)
        row = {"plant_id": pl.id, "plant": pl.name, "location": pl.location, "approval_status": c.approval_status,
               "est_unit_cost": cpu, "est_good_unit_cost": cpu / (acc if acc is not None else 1) if cpu is not None and acc != 0 else None, "est_total_cost": cpu * qty if cpu is not None else None,
               "daily_capacity": cap, "committed_daily": commit, "free_daily_capacity": avail_daily, "effective_daily_output": eff_daily,
               "max_units_by_deadline": max_by_deadline, "booked_units": room["booked"] / ok_share if room else 0.0, "working_days_needed": work_days,
               "expected_completion": str(completion) if completion else None,
               "meets_deadline": (None if not deadline or completion is None else bool(completion <= deadline)),
               "acceptance_rate": acc, "rejection_rate": k.get("rejection_rate"), "machine_availability": avail_f,
               "on_time_delivery": k.get("on_time_delivery"), "lead_time_days": k.get("lead_time_days"),
               "target_achievement": k.get("target_achievement"), "cost_index": k.get("cost_index"),
               "labor_cost_per_unit": k.get("labor_cost_per_unit"), "energy_cost_per_unit": k.get("energy_cost_per_unit"),
               "history_records": k.get("records"), "history_days": days,
               "overall_plant_score": net["overall_score"] if net else None, "overall_plant_rank": net["rank"] if net else None,
               "notes": notes, "gate_failures": reasons}
        vals = {"cost": k.get("cost_index"), "quality": acc, "efficiency": k.get("target_achievement"), "machine": avail_f,
                "delivery": k.get("on_time_delivery"), "materials": (k.get("material_availability_pct")),
                "capacity_slack": (max_by_deadline / qty if max_by_deadline is not None else (max(0.0, eff_daily * 30 - (room["booked"] / ok_share if room else 0.0)) / qty if eff_daily else None)),
                "time_slack": ((wd_to_deadline - work_days) / wd_to_deadline if (wd_to_deadline and work_days) else None)}
        row["suitability"] = _suitability(vals, weights)
        if reasons:
            excluded.append({"plant_id": pl.id, "plant": pl.name, "stage": "feasibility", "reasons": reasons, "detail": row})
        else:
            results.append(row)

    results.sort(key=lambda r: (-(r["suitability"]["score"] if r["suitability"]["score"] is not None else -1), r["plant"]))
    for i, r in enumerate(results, 1):
        r["rank"] = i
    _explain(results, objective)
    msg = None
    if not results:
        msg = _no_plant_message(excluded, qty, deadline)
    out = _finish(db, req, ds, prod, qty, objective, weights, start, deadline, min_acc, (d_from, d_to), results, excluded, msg, actor, persist)
    return {**out, "_rooms": rooms, "_booked": set(book), "_share": share} if req.get("_rooms") else out


def _explain(results: list[dict], objective: str) -> None:
    def best(key, low=False):
        v = [r[key] for r in results if r.get(key) is not None]
        return (min(v) if low else max(v)) if len(v) > 1 else None
    b = {"est_good_unit_cost": best("est_good_unit_cost", True), "acceptance_rate": best("acceptance_rate"), "on_time_delivery": best("on_time_delivery"),
         "machine_availability": best("machine_availability"), "target_achievement": best("target_achievement"), "working_days_needed": best("working_days_needed", True)}
    for r in results:
        adv, lim = [], []
        if b["est_good_unit_cost"] is not None and r["est_good_unit_cost"] == b["est_good_unit_cost"]:
            adv.append(f"Lowest cost for each good unit (₹{r['est_good_unit_cost']:.2f})")
        elif r["est_good_unit_cost"] is not None and b["est_good_unit_cost"]:
            lim.append(f"Cost for each good unit {((r['est_good_unit_cost'] / b['est_good_unit_cost']) - 1) * 100:.1f}% above the cheapest eligible plant")
        if b["acceptance_rate"] is not None and r["acceptance_rate"] == b["acceptance_rate"]:
            adv.append(f"Best quality ({r['acceptance_rate'] * 100:.2f}% accepted)")
        elif r["acceptance_rate"] is not None and b["acceptance_rate"] is not None and (b["acceptance_rate"] - r["acceptance_rate"]) > 0.005:
            lim.append(f"Acceptance {r['acceptance_rate'] * 100:.2f}% vs best {b['acceptance_rate'] * 100:.2f}%")
        if b["on_time_delivery"] is not None and r["on_time_delivery"] == b["on_time_delivery"]:
            adv.append(f"Best on-time delivery ({r['on_time_delivery'] * 100:.0f}%)")
        elif r["on_time_delivery"] is not None and b["on_time_delivery"] is not None and (b["on_time_delivery"] - r["on_time_delivery"]) > 0.03:
            lim.append(f"On-time delivery {r['on_time_delivery'] * 100:.0f}% vs best {b['on_time_delivery'] * 100:.0f}%")
        if b["machine_availability"] is not None and r["machine_availability"] == b["machine_availability"]:
            adv.append("Most reliable machines")
        elif r["machine_availability"] is not None and r["machine_availability"] < 0.90:
            lim.append(f"Machine availability only {r['machine_availability'] * 100:.1f}%")
        if b["working_days_needed"] is not None and r["working_days_needed"] == b["working_days_needed"]:
            adv.append(f"Fastest: about {r['working_days_needed']} working days")
        for n in r["notes"]:
            lim.append(n)
        r["advantages"], r["limitations"] = adv, lim
        top = sorted(r["suitability"]["criteria"], key=lambda p: -(p["score"] * p["effective_weight"]))[:2]
        r["reasons"] = ([f"{p['label']} scores {p['score']:.0f}/100 and carries {p['effective_weight'] * 100:.0f}% of the weight for this objective" for p in top]
                        if r["suitability"]["score"] is not None else ["Not enough data to score."])
        if r["overall_plant_rank"] and r["rank"] != r["overall_plant_rank"]:
            r["reasons"].append(f"Ranks #{r['rank']} for this product but #{r['overall_plant_rank']} on overall plant performance")
    if len(results) > 1:
        a, b2 = results[0], results[1]
        gap = a["suitability"]["score"] - b2["suitability"]["score"]
        if gap < 3:
            results[0]["reasons"].append(f"Close call: only {gap:.1f} points ahead of {b2['plant']}; compare the trade-offs before deciding")


def _no_plant_message(excluded: list[dict], qty: float, deadline) -> str:
    cap_fail = [e for e in excluded if e["stage"] == "feasibility"]
    tot = sum((e["detail"]["max_units_by_deadline"] or 0) for e in cap_fail if e.get("detail"))
    msg = "No eligible plant can satisfy this order as specified. "
    if cap_fail and deadline and tot:
        msg += (f"Eligible plants together have roughly {tot:,.0f} units of free capacity before {deadline} against {qty:,.0f} requested, "
                + ("so the order could only be met by splitting it across plants (Phase 3), or by relaxing the deadline or quantity." if tot >= qty else "so the quantity or deadline needs to change."))
    return msg.strip()


def not_checked(db: Session, plants: list[int]) -> list[str]:
    """Shown next to the result: what is set up for these plants, but only counts in full in Orders."""
    names = sorted(db.scalars(select(Plant.name).where(Plant.id.in_(select(ProductionLine.plant_id).where(ProductionLine.plant_id.in_(plants))))))
    return [f"The lines, shifts, people and materials set up for {', '.join(names)} are counted. What changeovers and freight cost is not, and no time is reserved. Check this order under Orders before you promise it."] if names else []


def _notices(db: Session, results: list[dict]) -> list[str]:
    if not results:
        return []
    top, known = results[0], [r for r in results if r["est_good_unit_cost"] is not None]
    out = ["Cost is for the units made. It leaves out rejects and freight; Orders counts both."]
    if known and top["est_good_unit_cost"] is not None and (b := min(known, key=lambda r: r["est_good_unit_cost"]))["est_good_unit_cost"] < top["est_good_unit_cost"] - 0.005:
        out.append(f"Counting rejects, {b['plant']} is cheaper: ₹{b['est_good_unit_cost']:.2f} for each good unit, against ₹{top['est_good_unit_cost']:.2f} at {top['plant']}.")
    return out + not_checked(db, [r["plant_id"] for r in results])


def _finish(db, req, ds, prod, qty, objective, weights, start, deadline, min_acc, window, results, excluded, msg, actor, persist):
    out = {"dataset": an.dataset_summary(db, ds), "product": {"id": prod.id, "name": prod.name, "brand": prod.brand},
           "request": {"quantity": qty, "objective": objective, "objective_label": OBJECTIVES[objective][0], "start_date": str(start),
                       "deadline": str(deadline) if deadline else None, "min_acceptance_pct": min_acc, "history_from": str(window[0]),
                       "history_to": str(window[1]), "weights": weights},
           "recommended": results[0] if results else None, "ranking": results, "excluded": excluded, "message": msg, "notices": _notices(db, results),
           "disclaimer": "Based on historical performance in the selected dataset; it is not a guarantee of future performance, a quote, or a booking.",
           "assumptions": config()["assumptions"]}
    out = an._clean(out)
    if persist:
        rec = Recommendation(dataset_id=ds.id, product_id=prod.id, request=an._clean({**out["request"], "actor": actor}), result=out)
        db.add(rec); db.commit()
        out["id"] = rec.id
        out["created_at"] = rec.created_at.isoformat()
    return out
