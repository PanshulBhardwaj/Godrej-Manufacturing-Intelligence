"""One way to state a saving: what period it covers, what it is a year, and how far it has come.

Identified  the app sees a cheaper way. Opportunities overlap, so they are never added; the largest one is shown.
Estimated   a proposal that a person still has to decide. Proposals can overlap too, so the largest one is shown.
Approved    a person decided to do it. These are added, because each was chosen; two that overlap on one product count once.
Realised    what was really saved: the figure of finance once it exists, until then the one that was reported. Never filled from an estimate."""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Decision, SavingCheck
from . import analytics as an
from .freshness import long_day

YEARLY = ("procurement", "manpower")          # these are stored for a year already
ONCE = ("order_allocation",)
WAITING, RUNNING = ("proposed", "deferred", "needs_analysis"), ("approved", "in_progress")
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


def checks(db: Session) -> dict[int, float]:
    return {c.decision_id: float(c.benefit) for c in db.scalars(select(SavingCheck))}


def realised(d: Decision, ver: dict[int, float]) -> float | None:
    """What finance found, once it has looked. Until then, what was reported."""
    return ver.get(d.id, None if d.actual_saving is None else float(d.actual_saving))


def of_dataset(db: Session, ds_id: int, people: bool = True) -> tuple[list, list]:
    """(open and running decisions, finished ones), with only the columns the sums here need: there can be one decision for every order ever approved."""
    D = Decision
    mine = [D.dataset_id == ds_id] + ([] if people else [D.category != "manpower"])
    q = lambda *c: select(*c).where(*mine).order_by(D.id)
    live = db.execute(q(D.id, D.title, D.category, D.dataset_id, D.status, D.expected_saving, D.evidence, D.due_date).where(D.status.in_((*WAITING, *RUNNING)))).all()
    return live, db.execute(q(D.id, D.actual_saving).where(D.status == "completed")).all()


def together(items: list[Decision]) -> float | None:
    """The expected saving of several decisions a year. Moving a product away and making it cheaper where it was cannot both be earned, so of these two the larger one counts."""
    out, move, cut = [], {}, {}
    for d in items:
        if (y := view(d)["per_year"]) is None:
            continue
        a, b = re.match(r"Move (.+) volume to lower-cost plants$", d.title), re.match(r"Cut (?:rejects|energy cost|labour cost) on (.+) at .+$", d.title)
        if a or b:
            to, key = (move, a[1]) if a else (cut, b[1])
            to[d.dataset_id, key] = to.get((d.dataset_id, key), 0) + y
        else:
            out.append(y)
    out += [max(move.get(k, 0), cut.get(k, 0)) if k in move and k in cut else move.get(k, 0) + cut.get(k, 0) for k in {*move, *cut}]
    return sum(out) if out else None


def stages(db: Session, f: an.Filters, people: bool = True) -> dict:
    from . import profit
    from .allocation import inr
    o = profit.opportunities(db, f)
    ds = an.resolve_dataset(db, f.dataset_id)
    live, ended = of_dataset(db, ds.id, people)
    mine = [Decision.dataset_id == ds.id] + ([] if people else [Decision.category != "manpower"])
    wait = [y for d in live if d.status in WAITING and (y := view(d)["per_year"])]
    seen = set(db.scalars(select(Decision.title).where(*mine, Decision.title.in_([x["title"] for x in o["items"]]))))
    top = max([x.get("saving_year") or 0 for x in o["items"]] + wait, default=0) or None
    going, ver = [d for d in live if d.status in RUNNING and view(d)["per_year"]], checks(db)
    done = [v for d in ended if (v := realised(d, ver)) is not None]
    sure = [ver[i] for i in db.scalars(select(Decision.id).join(SavingCheck, SavingCheck.decision_id == Decision.id).where(*mine).order_by(Decision.id))]
    said = f"{inr(sum(sure))} verified by finance" + (f", {inr(sum(done) - sum(sure))} reported but not verified" if len(done) > len(sure) else "") if sure else "Reported after the work was finished, not verified by finance"
    s = lambda key, label, value, n, text: {"key": key, "label": label, "value": value, "count": n, "text": text}
    return an._clean({"stages": [
        s("identified", "Identified", top, len([x for x in o["items"] if x["title"] not in seen]) + len(wait), "The largest single opportunity, a year. Opportunities overlap, so they are not added."),
        s("estimated", "Waiting for a decision", max(wait, default=None), len(wait), "The largest proposal, a year. Nobody has approved it yet."),
        s("approved", "Approved", together(going), len(going), "Expected a year from work that was approved. Not saved yet. Where two of them overlap on one product, only the larger one counts."),
        s("realised", "Realised", sum(done) if done else None, len(done), f"{said}. Before the cost of the change.")],
        "baseline": "Compared with how the plants worked in the records: the same volume, cost and rejects.", "period": period_text(o.get("period")), "data_type": ds.data_type})
