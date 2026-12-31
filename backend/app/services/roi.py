"""From an idea to money that finance confirmed. Every step is counted by itself, and only the last one is ever called verified."""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Decision, DecisionOutcome, ReplayRun, SavingCheck
from . import analytics as an
from . import bizcal, savings
from .analytics import ApiError
from .logistics import D, money

STEPS = (("identified", "Identified", "Seen by the app or a person. Nobody has looked at it yet."), ("reviewed", "Reviewed", "Someone looked at it: postponed, sent back with a question, or rejected."), ("approved", "Approved", "A person decided to do it."),
         ("implemented", "Implemented", "The work is done."), ("recorded", "Result recorded", "Someone entered what was saved."), ("verified", "Verified by finance", "Finance compared the real cost with the cost before, and wrote down the evidence."))


def step(d: Decision, o: DecisionOutcome | None, c: SavingCheck | None) -> str:
    if c:
        return "verified"
    if d.status == "completed":
        return "recorded" if d.actual_saving is not None else "implemented"
    if d.status in ("approved", "in_progress"):
        return "approved"
    return "identified" if d.status == "proposed" and len(d.history or []) <= 1 else "reviewed"


def verify(db: Session, d: Decision, actor: str, *, baseline_cost: float, actual_cost: float, adjustments: float = 0, implementation_cost: float = 0, period_from: date, period_to: date, evidence: str) -> dict:
    """Finance states what the work cost before and after, for the same volume. The app only does the subtraction."""
    if d.status != "completed":
        raise ApiError(409, "not_completed", "Only finished work can be verified.")
    if period_to < period_from or period_to > bizcal.today():
        raise ApiError(422, "bad_period", "Give a period that has ended.")
    if len(evidence.strip()) < 10:
        raise ApiError(422, "evidence_required", "Say where the figures come from, for example the report or ledger and its date.")
    from . import access
    done = next((h.get("by") for h in reversed(d.history or []) if h.get("status") == "completed"), None)
    access.second_person(db, done, actor)
    c = db.get(SavingCheck, d.id)
    old = None if c is None else f"Before: {float(c.benefit):,.2f}, by {c.verified_by}."
    c = c or SavingCheck(decision_id=d.id)
    c.baseline_cost, c.actual_cost, c.adjustments, c.implementation_cost = (money(D(x)) for x in (baseline_cost, actual_cost, adjustments, implementation_cost))
    c.benefit = c.baseline_cost - c.actual_cost + c.adjustments
    c.period_from, c.period_to, c.evidence, c.verified_by, c.verified_at = period_from, period_to, evidence.strip(), actor, datetime.now(timezone.utc)
    db.add(c)
    d.history = [*(d.history or []), {"at": datetime.now(timezone.utc).isoformat(timespec="minutes"), "status": "verified by finance", "by": actor, "reason": f"Benefit {float(c.benefit):,.2f}, cost of the change {float(c.implementation_cost):,.2f}. {evidence.strip()}"[:500] + (f" {old}" if old else "")}]
    db.commit()
    return view(c)


def view(c: SavingCheck | None) -> dict | None:
    if c is None:
        return None
    f = lambda v: float(v)
    return {"baseline_cost": f(c.baseline_cost), "actual_cost": f(c.actual_cost), "adjustments": f(c.adjustments), "implementation_cost": f(c.implementation_cost), "benefit": f(c.benefit), "net": f(c.benefit - c.implementation_cost), "period_from": c.period_from.isoformat(), "period_to": c.period_to.isoformat(),
            "evidence": c.evidence, "verified_by": c.verified_by, "verified_at": c.verified_at.isoformat()}


def report(db: Session, dataset_id: int | None = None, people: bool = True) -> dict:
    ds = an.resolve_dataset(db, dataset_id)
    outs, checks = {o.decision_id: o for o in db.scalars(select(DecisionOutcome))}, {c.decision_id: c for c in db.scalars(select(SavingCheck))}
    items = []
    D = Decision
    for d in db.execute(select(D.id, D.title, D.category, D.status, D.history, D.evidence, D.expected_saving, D.actual_saving, D.owner).where(Decision.dataset_id == ds.id).order_by(Decision.id.desc())):
        if d.category == "manpower" and not people:
            continue
        c = checks.get(d.id)
        items.append({"id": d.id, "title": d.title, "category": d.category, "status": d.status, "step": step(d, outs.get(d.id), c), "rejected": d.status in ("rejected", "cancelled", "closed", "superseded"), "expected": None if d.expected_saving is None else float(d.expected_saving), "expected_basis": savings.view(d)["basis"],
                      "reported": None if d.actual_saving is None else float(d.actual_saving), "check": view(c), "owner": d.owner})
    live = [x for x in items if not x["rejected"] or x["step"] == "verified"]
    order = [k for k, _, _ in STEPS]
    reach = {k: sum(order.index(x["step"]) >= i for x in live) for i, k in enumerate(order)}
    ver = [x["check"] for x in items if x["check"]]
    ben, cost = sum(c["benefit"] for c in ver), sum(c["implementation_cost"] for c in ver)
    rep = [x for x in items if x["step"] == "recorded"]
    last = db.scalar(select(ReplayRun).where(ReplayRun.dataset_id == ds.id).order_by(ReplayRun.id.desc()).limit(1))
    return {"dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "steps": [{"key": k, "label": l, "text": t, "count": reach[k], "here": sum(x["step"] == k for x in live)} for k, l, t in STEPS], "rejected": sum(x["rejected"] for x in items), "items": items,
            "verified": {"count": len(ver), "benefit": ben if ver else None, "implementation_cost": cost if ver else None, "net": ben - cost if ver else None, "roi": (ben - cost) / cost if ver and cost > 0 else None, "negative": sum(c["net"] < 0 for c in ver)},
            "reported": {"count": len(rep), "value": sum(x["reported"] for x in rep) if rep else None}, "replay": last and {"id": last.id, "at": last.created_at.isoformat(), "summary": (last.result or {}).get("summary")},
            "note": "Return on the change = (verified benefit less its cost) ÷ its cost. Estimates, reports and the replay are never counted as verified."}
