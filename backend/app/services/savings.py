"""One way to state a saving: what period it covers, what it is a year, and how far it has come.

Identified  the app sees a cheaper way. Opportunities overlap, so they are never added; the largest one is shown.
Estimated   a proposal that a person still has to decide. Proposals can overlap too, so the largest one is shown.
Approved    a person decided to do it. These are added, because each was chosen.
Realised    what was really saved, entered after the work was finished. Never filled from an estimate."""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Decision
from . import analytics as an
from .freshness import long_day

YEARLY = ("procurement", "manpower")          # these are stored for a year already
ONCE = ("order_allocation",)
MONTHS = "January February March April May June July August September October November December".split()


def _range(period: str | None) -> tuple[date, date] | None:
    try:
        d = [date.fromisoformat(x.strip()) for x in (period or "").split(" to ")]
    except ValueError:
        return None
    return (d[0], d[-1]) if len(d) in (1, 2) else None


def _month(period: str | None) -> tuple[int, int] | None:
    m = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", (period or "").strip())
    return (int(m[1]), int(m[2])) if m else None


def period_text(period: str | None) -> str | None:
    if r := _range(period):
        return long_day(r[0]) if r[0] == r[1] else f"{long_day(r[0])} to {long_day(r[1])}"
    if m := _month(period):
        return f"{MONTHS[m[1] - 1]} {m[0]}"
    return period or None


def period_days(period: str | None) -> int | None:
    if r := _range(period):
        return (r[1] - r[0]).days + 1
    if m := _month(period):
        return (date(m[0] + m[1] // 12, m[1] % 12 + 1, 1) - date(m[0], m[1], 1)).days
    return 365 if (period or "").startswith("a year") else None


def per_year(value: float | None, days: int | None) -> float | None:
    return None if value is None or not days else value * 365 / days


def view(d: Decision) -> dict:
    """The expected saving of a proposal, on the common basis of one year."""
    v, p = None if d.expected_saving is None else float(d.expected_saving), (d.evidence or {}).get("period")
    if v is None:
        return {"per_year": None, "basis": None}
    if d.category in ONCE:
        return {"per_year": None, "basis": "Saved once, on this order"}
    if d.category in YEARLY:
        return {"per_year": v, "basis": "Estimated for a year"}
    n = period_days(p)
    if not n:
        return {"per_year": None, "basis": "The period of this estimate is not recorded"}
    return {"per_year": per_year(v, n), "basis": f"Estimated from {n} days of records ({period_text(p)}), at the same pace for a year"}


def stages(db: Session, f: an.Filters, people: bool = True) -> dict:
    from . import profit
    o = profit.opportunities(db, f)
    ds = an.resolve_dataset(db, f.dataset_id)
    all_ = [d for d in db.scalars(select(Decision).where(Decision.dataset_id == ds.id)) if people or d.category != "manpower"]
    wait = [y for d in all_ if d.status in ("proposed", "deferred", "needs_analysis") and (y := view(d)["per_year"])]
    seen = {d.title for d in all_}
    top = max([x.get("saving_year") or 0 for x in o["items"]] + wait, default=0) or None
    going = [y for d in all_ if d.status in ("approved", "in_progress") and (y := view(d)["per_year"])]
    done = [float(d.actual_saving) for d in all_ if d.status == "completed" and d.actual_saving is not None]
    s = lambda key, label, value, n, text: {"key": key, "label": label, "value": value, "count": n, "text": text}
    return an._clean({"stages": [
        s("identified", "Identified", top, len([x for x in o["items"] if x["title"] not in seen]) + len(wait), "The largest single opportunity, a year. Opportunities overlap, so they are not added."),
        s("estimated", "Waiting for a decision", max(wait, default=None), len(wait), "The largest proposal, a year. Nobody has approved it yet."),
        s("approved", "Approved", sum(going) if going else None, len(going), "Expected a year from work that was approved. Not saved yet."),
        s("realised", "Realised", sum(done) if done else None, len(done), "Really saved, as entered after the work was finished.")],
        "baseline": "Compared with how the plants worked in the records: the same volume, cost and rejects.", "period": period_text(o.get("period")), "data_type": ds.data_type})
