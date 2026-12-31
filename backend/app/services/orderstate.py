"""Where does the delivery of an order stand? One answer for every page.

Close to its date and in danger are two different things. An order is at risk only when something on record stands in the way, and that something is named.
The app records plans and bookings, not the progress on the shop floor, so "on track" always means: by the plan."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CustomerOrder
from . import bizcal, timetable
from .freshness import days, long_day

SOON_DAYS = 7
LABEL = {"overdue": "Overdue", "delayed": "Delayed", "risk": "At risk", "soon": "Due soon", "track": "On track", "unknown": "Not known"}
TROUBLE = ("overdue", "delayed", "risk")
OPEN = ("proposed", "needs_analysis", "approved")


def judge(today: date, due: date | None, eta: date | None, status: str, start: date | None, clash: str | None = None) -> dict:
    """`clash`: a problem found today with approved work (a line that stops, too few people, missing material)."""
    lost = (today - start).days if status != "approved" and start and start < today else 0       # a plan that waits for a decision moves on with every day
    exp = eta + timedelta(days=lost) if eta else None

    def out(key, reason):
        return {"key": key, "label": LABEL[key], "reason": reason, "trouble": key in TROUBLE, "expected": exp.isoformat() if exp else None}
    if due and due < today:
        return out("overdue", f"Its delivery date was {long_day(due)}, {days((today - due).days)} ago.")
    if not due or not eta:
        return out("unknown", "It has no delivery date." if not due else "There is no plan yet, so the delivery cannot be judged.")
    if eta > due:
        return out("delayed", f"Expected {long_day(eta)}, after its date of {long_day(due)}.")
    if clash:
        return out("risk", clash if clash.endswith(".") else clash + ".")
    if exp > due:
        return out("risk", f"The plan counted on a start on {long_day(start)}, but it is still waiting for approval. Starting today, it would arrive about {long_day(exp)}, after its date of {long_day(due)}.")
    by = f"Expected {'about ' if lost else ''}{long_day(exp)} by the plan, in time for {long_day(due)}."
    return out("soon" if due <= today + timedelta(days=SOON_DAYS) else "track", by)


def clashes(db: Session, ds_id: int, scope: tuple | None = None, R=None) -> list[dict]:
    """Approved work that no longer fits what is on file today. Without a set-up of lines there is nothing to compare with."""
    return [x for x in timetable.conflicts(db, ds_id, scope, R)["conflicts"] if x["kind"] != "late"]


def view(o: CustomerOrder, today: date, clash: dict[int, str]) -> dict:
    eta = ((o.result or {}).get("plan") or {}).get("delivery_date")
    return judge(today, o.due_date, date.fromisoformat(eta) if eta else None, o.status, o.start_date, clash.get(o.id))


def reasons(xs: list[dict]) -> dict[int, str]:
    out: dict[int, str] = {}
    for x in xs:
        out.setdefault(x["order_id"], x["text"])
    return out


def of(db: Session, orders: list[CustomerOrder], ds_id: int, scope: tuple | None = None) -> dict[int, dict]:
    """Only open orders have a delivery that can still go wrong."""
    live = [o for o in orders if o.status in OPEN]
    if not live:
        return {}
    today, why = bizcal.today(), reasons(clashes(db, ds_id, scope)) if any(o.status == "approved" for o in live) else {}
    return {o.id: view(o, today, why) for o in live}


def open_orders(db: Session, ds_id: int):
    return select(CustomerOrder).where(CustomerOrder.dataset_id == ds_id, CustomerOrder.is_demo.is_(False), CustomerOrder.status.in_(OPEN))
