"""What-if scenarios built on the Phase 3 optimiser. Currently: plant outage (full stop or reduced output)."""
from __future__ import annotations


from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CustomerOrder, OptimizationResult, OrderAllocation, Plant
from . import analytics as an
from .solver import SOLVED
from . import optimize as op
from .analytics import ApiError


def _alloc(r):
    return {a["plant_id"]: (a["plant"], a["quantity"]) for a in r.get("allocation", [])}


def _summary(r):
    plan = r.get("plan")
    return {"status": r["status"], "total_cost": plan and plan["total_cost"], "avg_unit_cost": plan and plan["avg_unit_cost"],
            "completion": plan and plan["completion"], "working_days": plan and plan["working_days"],
            "expected_acceptance": plan and plan["expected_acceptance"], "plants_used": plan and plan["plants_used"],
            "peak_load": plan and plan["max_load"], "message": r.get("message"), "shortfall": r.get("shortfall"),
            "earliest_completion": r.get("earliest_completion")}


def outage_scenario(db: Session, req: dict, actor: str | None = None) -> dict:
    outages = req.get("outages") or []
    if not outages:
        raise ApiError(422, "no_outage", "Add at least one outage.")
    names = {p.id: p.name for p in db.query(Plant)}
    for o in outages:
        if o["plant_id"] not in names:
            raise ApiError(404, "plant_not_found", f"Plant {o['plant_id']} does not exist.")
        if o["end_date"] < o["start_date"]:
            raise ApiError(422, "bad_outage", "An outage cannot end before it starts.")
    base_req = {k: v for k, v in req.items() if k != "outages"}
    baseline = op.optimize(db, {**base_req, "_skip_alternatives": True}, persist=False)
    scen = op.optimize(db, {**base_req, "outages": outages, "_skip_alternatives": True}, persist=False)
    b, s = _summary(baseline), _summary(scen)

    shifts = []
    ba, sa = _alloc(baseline), _alloc(scen)
    for pid in sorted(set(ba) | set(sa), key=lambda i: names.get(i, "")):
        bq, sq = ba.get(pid, (names.get(pid), 0))[1], sa.get(pid, (names.get(pid), 0))[1]
        shifts.append({"plant_id": pid, "plant": names.get(pid), "baseline": bq, "scenario": sq, "change": sq - bq,
                       "outage": any(o["plant_id"] == pid for o in outages)})

    cmp = {"cost_delta": None, "cost_delta_pct": None, "days_delta": None, "acceptance_delta": None}
    if b["total_cost"] is not None and s["total_cost"] is not None:
        cmp["cost_delta"] = s["total_cost"] - b["total_cost"]
        cmp["cost_delta_pct"] = cmp["cost_delta"] / b["total_cost"] if b["total_cost"] else None
        cmp["days_delta"] = s["working_days"] - b["working_days"]
        if s["expected_acceptance"] is not None and b["expected_acceptance"] is not None:
            cmp["acceptance_delta"] = s["expected_acceptance"] - b["expected_acceptance"]

    hit = ", ".join(sorted({names[o["plant_id"]] for o in outages}))
    mitig, verdict, tone = [], "", "good"
    if "not_solved" in (b["status"], s["status"]):
        verdict, tone = "The calculation did not finish, so nothing can be said about this case. It does not mean that the order is impossible. Try again.", "warn"
    elif b["status"] not in SOLVED:
        verdict, tone = "The order cannot be planned even without the outage, so the scenario adds nothing. See the baseline message.", "warn"
    elif s["status"] == "infeasible":
        tone = "bad"
        verdict = f"With {hit} out, the order can no longer be met by the deadline. {s['message']}"
        if s["earliest_completion"]:
            mitig.append(f"Move the deadline to {s['earliest_completion']} (earliest the remaining plants can finish the full quantity).")
        if s.get("shortfall"):
            mitig.append(f"Or reduce the order by about {s['shortfall']:,.0f} units, or source that volume from a plant outside this model.")
    elif s["status"] in SOLVED:
        parts = []
        if cmp["cost_delta"] is not None and abs(cmp["cost_delta"]) >= 1:
            parts.append(f"costs about ₹{abs(cmp['cost_delta']):,.0f} ({abs(cmp['cost_delta_pct']) * 100:.1f}%) {'more' if cmp['cost_delta'] > 0 else 'less'}")
        if cmp["days_delta"]:
            parts.append(f"finishes {abs(cmp['days_delta'])} working day{'s' if abs(cmp['days_delta']) > 1 else ''} {'later' if cmp['days_delta'] > 0 else 'earlier'}")
        moved = [x for x in shifts if x["change"] > 0 and not x["outage"]]
        verdict = (f"The order can still be met with {hit} out; it " + (" and ".join(parts) if parts else "is essentially unchanged") + ".")
        tone = "warn" if parts else "good"
        for m in moved:
            mitig.append(f"{m['plant']} takes on {m['change']:,.0f} additional units.")
        if s["peak_load"] is not None and s["peak_load"] >= 0.95:
            mitig.append("This plan leaves almost no spare capacity: a second disruption or a small increase in the order would make it infeasible.")
            tone = "warn"
        if s["completion"] and b["completion"] and s["completion"] > b["completion"]:
            mitig.append(f"Tell the customer to expect completion around {s['completion']} instead of {b['completion']}.")

    # approved orders with work left at a stopped plant on or after the day it stops
    A, stopped = OrderAllocation, {}
    for o in outages:
        for oid, units in db.execute(select(A.order_id, A.units).join(CustomerOrder, CustomerOrder.id == A.order_id).where(CustomerOrder.dataset_id == baseline["dataset"]["id"], CustomerOrder.status == "approved", A.plant_id == o["plant_id"], A.production_end >= o["start_date"], CustomerOrder.start_date <= o["end_date"])):
            stopped[oid, o["plant_id"]] = float(units)
    displaced = {"orders": len({k for k, _ in stopped}), "units": sum(stopped.values())}
    if stopped:
        n = displaced["orders"]
        verdict += f" But {n} approved order{'s' if n > 1 else ''} with {displaced['units']:,.0f} units at {hit} {'are' if n > 1 else 'is'} also hit, and {'they are' if n > 1 else 'that is'} not planned again here."
        mitig.append("Use What-If Simulation to plan the approved orders again and to see what that costs.")
        tone = "warn" if tone == "good" else tone

    # criticality: the same outage window applied to each eligible plant on its own
    window = outages[0]
    crit = []
    for pid in {a["plant_id"] for a in baseline.get("allocation", [])}:
        r = op.optimize(db, {**base_req, "outages": [{"plant_id": pid, "start_date": window["start_date"], "end_date": window["end_date"],
                                                      "remaining_output_pct": window.get("remaining_output_pct", 0)}], "_skip_alternatives": True}, persist=False)
        sm = _summary(r)
        row = {"plant_id": pid, "plant": names[pid], "status": sm["status"], "units_in_baseline": ba.get(pid, (None, 0))[1]}
        if sm["status"] in SOLVED and b["total_cost"] is not None:
            row.update(cost_delta=sm["total_cost"] - b["total_cost"], days_delta=sm["working_days"] - b["working_days"])
        else:
            row.update(cost_delta=None, days_delta=None, shortfall=sm.get("shortfall"))
        crit.append(row)
    crit.sort(key=lambda r: (r["status"] in SOLVED, -(r["cost_delta"] or 0)))

    out = {"kind": "outage_scenario", "dataset": baseline["dataset"], "product": baseline["product"], "request": baseline["request"],
           "outages": [{**o, "plant": names[o["plant_id"]], "start_date": str(o["start_date"]), "end_date": str(o["end_date"])} for o in outages],
           "baseline": {**b, "allocation": baseline.get("allocation", [])}, "scenario": {**s, "allocation": scen.get("allocation", []), "notes": scen.get("outage_notes", []),
                                                                                      "constraints": scen.get("constraints", [])},
           "displaced": displaced, "comparison": cmp, "shifts": shifts, "verdict": verdict, "tone": tone, "mitigations": mitig, "criticality": crit,
           "criticality_note": "Each plant is taken offline on its own for the same dates and output level as the scenario; most critical first.",
           "disclaimer": "Estimates from historical performance and the capacity proxy; an outage is modelled as lost working days, not as a detailed schedule.",
           "assumptions": op.config()["assumptions"] + ["An outage removes working days from the plant's capacity inside the planning window and delays completion by the lost days if it starts before the plant would finish."]}
    out = an._clean(out)
    rec = OptimizationResult(dataset_id=out["dataset"]["id"], request=an._clean({**{k: v for k, v in out["request"].items()}, "kind": "outage_scenario", "outages": out["outages"], "actor": actor}), result=out)
    db.add(rec); db.commit()
    out["id"], out["created_at"] = rec.id, rec.created_at.isoformat()
    return out
