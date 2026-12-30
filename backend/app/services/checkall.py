"""One button for all automations: starts them together, then says which few results matter most.

It adds no engine and no calculation. Every check is a normal run of its automation, and every result shown here is a finding of such a run.
What comes first is decided by the fixed order in WEIGHT, never by a language model, and the order can be read on the screen.
"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Automation, AutomationRun as R
from . import analytics as an
from . import automation as au
from .analytics import ApiError

TOP, PER_PLANT = 5, 2
REPORTS = ("executive_daily", "executive_weekly", "executive_monthly")       # they only repeat what the others found
# (automation, start of the finding's key) -> weight, label. The first that fits counts.
WEIGHT = (("stock_watch", "short:", 100, "Act soon"), ("promise_check", "time:", 98, "Act soon"), ("promise_check", "material:", 97, "Act soon"), ("promise_check", "people:", 96, "Act soon"), ("promise_check", "late:", 80, "Overdue"), ("promise_check", "", 55, "Worth a look"), ("plant_performance", "", 90, "Got worse"), ("profit_leakage", "cost_up:", 85, "Got worse"), ("rc_cross", "", 75, "Hurts customers"), ("profit_leakage", "", 70, "Could save money"),
          ("rc_downtime", "", 60, "Keeps happening"), ("rc_quality", "", 58, "Keeps happening"), ("rc_orders", "", 56, "Keeps happening"), ("manpower_cost", "", 50, "Got worse"), ("sustainability", "", 45, "Got worse"),
          ("manpower_anomalies", "", 40, "Check the entry"), ("data_quality", "", 35, "Check the data"), ("stock_watch", "", 34, "Money tied up"), ("decision_tracking", "", 32, "Follow up"), ("manpower_efficiency", "", 30, "Worth a look"), ("rc_unknown", "", 28, "Reason missing"))
RULE = "Stock that runs out comes first, then things that got worse, then problems that hurt customers, then money that could be saved. At most one result per check and two per plant."


def _members(db: Session, may: list[str]) -> list[str]:
    on = {a.key for a in db.scalars(select(Automation).where(Automation.enabled.is_(True)))}
    return [k for k, w in au.workflows().items() if w.listed and w.manual and k in may and k in on and k not in REPORTS]


def _batch(db: Session, ds: int) -> list[R]:
    """The runs of the newest press of the button on this dataset."""
    last = db.scalar(select(R.dedupe_key).where(R.dataset_id == ds, R.dedupe_key.like("check:%")).order_by(R.id.desc()).limit(1))
    return list(db.scalars(select(R).where(R.dataset_id == ds, R.dedupe_key.like(last.rsplit(":", 1)[0] + ":%")).order_by(R.id))) if last else []


def start(db: Session, dataset_id: int | None, may: list[str], actor: str) -> bool:
    """Queue every check once. A second press while they are still working starts nothing. True if something was started."""
    from ..models import AuditLog
    au.sync(db)
    ds = an.resolve_dataset(db, dataset_id)
    if any(r.status in ("queued", "running") for r in _batch(db, ds.id)):
        return False
    keys = _members(db, may)
    if not keys:
        raise ApiError(409, "nothing_on", "Every check is switched off. Switch at least one on under Settings of each check.")
    b = uuid.uuid4().hex[:12]
    for k in keys:
        au.enqueue(db, k, "manual", "Started together with all checks", f"check:{b}:{k}", ds.id, {}, actor)
    db.add(AuditLog(action="automation_run_all", detail={"dataset_id": ds.id, "automations": keys}, actor=actor))
    db.commit(); au.ENGINE.wake.set()
    return True


def _weigh(key: str, f: dict) -> tuple[int, str]:
    return next(((w, label) for k, p, w, label in WEIGHT if k == key and str(f.get("key") or "").startswith(p)), (10, "Worth a look"))


def view(db: Session, dataset_id: int | None, may: list[str]) -> dict:
    au.sync(db)
    ds, wfs = an.resolve_dataset(db, dataset_id), au.workflows()
    shown = [k for k, w in wfs.items() if w.listed and k in may]
    batch = [r for r in _batch(db, ds.id) if r.automation in may]
    busy = [r for r in batch if r.status in ("queued", "running")]
    good = select(func.max(R.id)).where(R.automation.in_(shown), R.dataset_id == ds.id, R.status.in_(("succeeded", "partial"))).group_by(R.automation)
    last = {r.automation: r for r in db.scalars(select(R).where(R.id.in_(good)))}
    on = {a.key: a.enabled for a in db.scalars(select(Automation))}
    failed = [{"run_id": r.id, "name": wfs[r.automation].name, "error": r.error} for r in batch if r.status == "failed" and (r.automation not in last or last[r.automation].id < r.id)]

    best, per_plant, top = [], {}, []
    for k, r in last.items():
        bad = [f for f in (r.result or {}).get("findings") or [] if not f.get("good")] if k not in REPORTS else []
        for i, f in enumerate(bad):
            w, label = _weigh(k, f)
            best.append((-w, i, k, label, f, len(bad)))          # inside one check, the order of its own report counts
    for _, _, k, label, f, n in sorted(best, key=lambda x: x[:3]):
        p = f.get("plant_id")
        if len(top) == TOP:
            break
        if any(t["key"] == k for t in top) or p and per_plant.get(p, 0) >= PER_PLANT:
            continue
        per_plant[p] = per_plant.get(p, 0) + 1
        ev = f.get("evidence") or []
        top.append({"key": k, "check": wfs[k].name, "label": label, "title": f["title"], "text": None if str(f.get("key")).startswith("saving:") else ev[0] if ev else None, "action": (f"Change what each plant makes. {f['action']}" if f["title"].startswith("Move ") and f.get("action") else f.get("action")), "per_month": f.get("impact_per_month"),
                    "estimate": f.get("impact_per_month") is not None, "new": f.get("state") == "new", "run_id": last[k].id, "others": n - 1})
    first = {t["key"] for t in top}
    rest = []
    for k in shown:
        if k in first:
            continue
        r = last.get(k)
        n = sum(not f.get("good") for f in (r.result or {}).get("findings") or []) if r else 0
        rest.append({"key": k, "name": wfs[k].name, "purpose": wfs[k].purpose, "on": on.get(k, False), "run_id": r.id if r else None, "headline": au.shown(r) if r else None, "finished_at": au.iso(r.finished_at) if r else None, "found": n, "report": k in REPORTS, "needs_order": not wfs[k].manual})
    rest.sort(key=lambda x: (x["run_id"] is None, x["report"], not x["found"]))
    ends = [r.finished_at for r in batch if r.finished_at]
    fresh = an.freshness(db, ds.id)
    return {"state": "running" if busy else "done" if batch else "never", "total": len(batch) or len(_members(db, may)), "done": len(batch) - len(busy), "now": [wfs[r.automation].name for r in batch if r.status == "running"],
            "finished_at": au.iso(max(ends)) if ends and not busy else None, "failed": failed, "top": top, "rest": rest, "rule": RULE, "worker_running": au.ENGINE.alive(),
            "data": {"old": bool(fresh.get("warn")), "to": fresh.get("to"), "days_old": fresh.get("days_old")}, "paused": sum(not on.get(k, False) for k in shown)}
