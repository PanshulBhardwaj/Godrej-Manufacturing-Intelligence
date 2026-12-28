"""How old is the data? One answer for every page, report and question, so no two places can disagree.

States: current, aging, stale, none. Too little history is a separate fact (`enough`), because data can be both stale and short.
The limits are a setting (`rules`). The default for stale, more than 7 days, is the one the app always used."""
from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from ..models import Setting

DEFAULT = {"aging_after": 3, "stale_after": 7}       # days
HISTORY = 56                                          # two windows of 28 days: the least needed to measure a change
LABEL = {"current": "Current", "aging": "Aging", "stale": "Stale", "none": "No data available"}


def limits(db: Session) -> dict:
    row = db.get(Setting, "rules")
    return {k: int((row.value if row else {}).get(k, v)) for k, v in DEFAULT.items()}


def long_day(d: date | str) -> str:
    d = date.fromisoformat(str(d)[:10])
    return f"{d.day} {d:%B %Y}"


def days(n: int) -> str:
    return f"{n} {'day' if n == 1 else 'days'}"


def describe(first: date | None, last: date | None, records: int, usable: int, today: date, lim: dict, need: int = HISTORY, what: str = "production") -> dict:
    """`first` and `last` are the dates of the oldest and newest usable record."""
    base = {"checked_on": today.isoformat(), "limits": lim, "records": records, "usable": usable, "needed_days": need}
    if not usable or not last or not first:
        text = f"This dataset has {records:,} {what} {'record' if records == 1 else 'records'}, but none has a produced quantity, so nothing can be judged." if records else f"This dataset has no {what} records yet, so nothing can be judged."
        return {**base, "state": "none", "label": LABEL["none"], "from": None, "to": None, "days_old": None, "span_days": 0, "enough": False, "warn": True, "title": "No usable data", "text": text, "action": "Import production records."}
    age, span = max(0, (today - last).days), (last - first).days + 1
    state = "stale" if age > lim["stale_after"] else "aging" if age > lim["aging_after"] else "current"
    enough = span >= need
    title = {"stale": f"Stale data: {days(age)} old", "aging": f"Aging data: {days(age)} old", "current": "Current data"}[state]
    text = f"The newest {what} record is from {long_day(last)}, {'today' if age == 0 else f'{days(age)} ago'}."
    if last > today:
        text = f"The newest {what} record is dated {long_day(last)}, which is in the future. Check the dates."
    if state == "stale":
        text += " Everything shown describes that time, not today."
    elif state == "aging":
        text += " Newer records may change the result."
    if not enough:
        text += f" There are only {days(span)} of history. {need} are needed to say whether a plant got better or worse."
        title = "Insufficient data" if state == "current" else f"{title}, and too little history"
    return {**base, "state": state, "label": LABEL[state] if enough or state != "current" else "Insufficient data", "from": first.isoformat(), "to": last.isoformat(), "days_old": age, "span_days": span, "enough": enough,
            "warn": state != "current" or not enough or last > today, "title": title, "text": text, "action": "Import newer production records before acting on this." if state == "stale" else None}


def headline(f: dict, findings: str | None, steady: str) -> str:
    """The first sentence of a report. Old data is never described in the present tense."""
    if f["state"] != "stale":
        return (findings or steady) + (f" Data is {days(f['days_old'])} old." if f["state"] == "aging" else "")
    when = f"the latest available data (ending {long_day(f['to'])})"
    body = f"In {when}: {findings[0].lower() + findings[1:] if findings[0].isalpha() and not findings[1].isupper() else findings}" if findings else f"No significant changes detected in {when}."
    return f"{body} Data is {days(f['days_old'])} old."
