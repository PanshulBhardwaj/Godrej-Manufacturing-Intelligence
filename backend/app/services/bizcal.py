"""The company calendar: what day it is, and which days plants run.

Policy, used by every plan:
- "Today" is the date in the company time zone (AUTOMATION_TIMEZONE), not on the server.
- Plants run Monday to Saturday, except on the closed days entered under Settings. No holidays are assumed.
- Today counts as a working day. Days before today never count as capacity.
"""
from __future__ import annotations

import logging
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone, tzinfo

import numpy as np
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Setting

log = logging.getLogger("godrej_mi")
WEEKMASK = "Mon Tue Wed Thu Fri Sat"
KEY = "closed_days"
_closed: ContextVar[tuple] = ContextVar("closed_days", default=())


def zone() -> tzinfo:
    name = get_settings().automation_timezone
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - Windows without time zone data
        if name not in ("Asia/Kolkata", "Asia/Calcutta"):
            log.warning("Time zone %s is not available; using India time", name)
        return timezone(timedelta(hours=5, minutes=30))


def now() -> datetime:
    return datetime.now(zone())


def today() -> date:
    return now().date()


def closed(db: Session) -> list[str]:
    row = db.get(Setting, KEY)
    return list((row.value or {}).get("days") or []) if row else []


def set_closed(db: Session, days: list[date]) -> list[str]:
    val = {"days": sorted({d.isoformat() for d in days})}
    row = db.get(Setting, KEY)
    if row:
        row.value = val
    else:
        db.add(Setting(key=KEY, value=val))
    db.commit()
    use(db)
    return val["days"]


def use(db: Session) -> None:
    """Load the closed days for the calculation that is about to run."""
    _closed.set(tuple(closed(db)))


def _hol():
    return np.array(_closed.get(), dtype="datetime64[D]")


def workdays(a: date, b: date) -> int:
    """Working days from a to b, both included."""
    return int(np.busday_count(a, np.datetime64(b, "D") + 1, weekmask=WEEKMASK, holidays=_hol())) if b >= a else 0


def after(start: date, days: int) -> date:
    """The last of `days` working days, counting from `start` (or the next working day)."""
    return np.busday_offset(start, days - 1, roll="forward", weekmask=WEEKMASK, holidays=_hol()).astype(object)
