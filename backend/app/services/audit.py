"""What all entries of the audit log have in common. The entry itself is written where the change is made, in the same transaction, so that both are stored or neither.

Importing this file is enough: every entry gets an outcome and the number of the request it belongs to (the X-Request-Id of the answer), and every step in
the life of a decision gets an entry, whichever page or automation made it."""
from __future__ import annotations

import logging

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models import AuditLog, Decision
from .allocation import clean
from .logs import REQUEST

log = logging.getLogger("godrej_mi.audit")
REFUSED = {"access_denied", "login_failed", "personal_data_refused", "security_event", "question_restricted"}
SAID = ("status", "owner", "due_date", "expected_saving", "actual_saving")


@event.listens_for(AuditLog, "before_insert")
def _complete(_mapper, _conn, e):
    e.detail = clean({"outcome": "refused" if e.action in REFUSED else "success", **(e.detail or {}), **({"request_id": REQUEST.get()} if REQUEST.get() else {})})
    e.actor = e.actor and e.actor[:80]


@event.listens_for(Session, "after_flush")
def _decisions(db, _ctx):
    """Every step of a decision is added to its own history, with the person or automation. The audit log follows that."""
    for d in [x for x in (*db.new, *db.dirty) if isinstance(x, Decision)]:
        a, new = inspect(d).attrs, d in db.new
        if not d.history or not (new or a.history.history.has_changes()):
            continue
        ch = {k: a[k].history for k in SAID if new or a[k].history.has_changes()}
        s = d.history[-1]
        db.add(AuditLog(action="decision_created" if new else "decision_status", actor=s.get("by"), detail={
            "id": d.id, "title": d.title, "step": s.get("status"), "reason": s.get("reason"), "before": None if new else {k: h.deleted[0] if h.deleted else None for k, h in ch.items()}, "after": {k: getattr(d, k) for k in ch}}))


def refused(request, e) -> None:
    """A signed-in person asked for something they may not do. Losing this entry must not turn the refusal into another answer."""
    a = getattr(request.state, "access", None)
    if a is None or not a.controlled:
        return
    try:
        with SessionLocal() as db:
            db.add(AuditLog(action="access_denied", detail={"method": request.method, "path": request.scope["path"][:200], "code": e.code, "reason": e.message}, actor=a.name)); db.commit()
    except Exception:  # noqa: BLE001
        log.exception("A refused request could not be written to the audit log")
