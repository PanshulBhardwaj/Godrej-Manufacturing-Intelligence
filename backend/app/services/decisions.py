"""Closed loop: recommendation -> human decision -> recorded outcome. Nothing here executes a decision."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Decision, DecisionOutcome, Dataset
from . import analytics as an
from . import bizcal, savings
from . import scoring as sc
from .allocation import inr
from .analytics import ApiError
from .logistics import D

MOVES = {"proposed": {"approved", "rejected", "deferred", "needs_analysis", "closed", "superseded"}, "deferred": {"approved", "rejected", "needs_analysis", "closed", "superseded"}, "needs_analysis": {"rejected"},      # the analysis itself moves it back to proposed
         "approved": {"in_progress", "completed", "cancelled"},
         "in_progress": {"completed", "cancelled"}, "rejected": set(), "completed": set(), "cancelled": set(), "closed": set(), "superseded": set()}
OPEN = ("proposed", "deferred", "needs_analysis")


STAGE = {"proposed": "Not started", "deferred": "Not started", "needs_analysis": "Not started", "rejected": "Not started", "approved": "Approved, not started", "in_progress": "Being implemented", "completed": "Implemented", "cancelled": "Stopped", "closed": "Not started", "superseded": "Not started"}
LIFE = {"proposed": "Pending review", "deferred": "Pending review, postponed", "needs_analysis": "Pending review, being analysed", "approved": "Approved", "in_progress": "Approved, being carried out", "rejected": "Rejected", "completed": "Implemented", "cancelled": "Stopped", "closed": "Closed", "superseded": "Superseded"}


def outcome(o: DecisionOutcome | None) -> dict:
    keys = ("expected_co2_kg", "actual_co2_kg", "started_on", "completed_on", "measured_from", "measured_to", "basis", "difference_reason", "evaluation")
    return {k: (v.isoformat() if isinstance(v := getattr(o, k, None), date) else v) for k in keys}


def condition(d: Decision) -> dict | None:
    """Is the problem behind the proposal still in the data? Separate from the decision, which only a person makes."""
    return (d.evidence or {}).get("condition")


def life(d: Decision) -> str:
    """Where a proposal is, in words."""
    if d.status in OPEN and (condition(d) or {}).get("status") == "cleared":
        return "Condition cleared — awaiting review"
    return LIFE[d.status]


def moves(d: Decision) -> list[str]:
    return sorted(m for m in MOVES[d.status] if not (m in ("closed", "superseded") and d.category == "order_allocation"))


def source(d: Decision) -> str:
    h = (d.history or [{}])[0]
    return f"Investigation {(d.evidence or {}).get('investigation')}" if d.category == "corrective_action" else h.get("by") if (d.evidence or {}).get("automation_run") else "Orders" if d.category == "order_allocation" else "Profit and cost leakage"


def view(d: Decision, o: DecisionOutcome | None = None) -> dict:
    e, a = (None if v is None else float(v) for v in (d.expected_saving, d.actual_saving))
    return {"id": d.id, "title": d.title, "category": d.category, "data_class": d.data_class, "status": d.status, "owner": d.owner,
            "due_date": d.due_date.isoformat() if d.due_date else None, "expected_saving": e, "actual_saving": a, "variance": a - e if a is not None and e is not None else None,
            "evidence": d.evidence, "history": d.history or [], "order_id": d.order_id, "created_at": d.created_at.isoformat(), "reference": f"R-{d.id:04d}", "source": source(d), "automation_run": (d.evidence or {}).get("automation_run"), "confidence": (d.evidence or {}).get("confidence"), "implementation": STAGE[d.status], "life": life(d), "condition": condition(d), "updates": (d.evidence or {}).get("updates") or [], "outcome": outcome(o),
            "saving": savings.view(d), "period_text": savings.period_text((d.evidence or {}).get("period")), "overdue": bool(d.due_date and d.due_date < bizcal.today() and d.status in ("approved", "in_progress")), "next": moves(d)}


def move(db: Session, d: Decision, status: str, actor: str, reason: str | None, owner=None, due_date=None, actual_saving=None) -> dict:
    if status not in moves(d):
        raise ApiError(409, "bad_transition", f"A decision that is {d.status.replace('_', ' ')} cannot become {status.replace('_', ' ')}.")
    if status in ("rejected", "deferred", "cancelled", "needs_analysis", "closed", "superseded") and not (reason or "").strip():
        raise ApiError(422, "reason_required", "Say what you want to know." if status == "needs_analysis" else "Give a reason so the record is useful later.")
    if status == "completed":
        if actual_saving is None:
            raise ApiError(422, "outcome_required", "Enter the actual saving (it can be zero or negative) to close this decision.")
        d.actual_saving = D(actual_saving)
    d.status, d.owner, d.due_date = status, owner or d.owner, due_date or d.due_date
    o = db.get(DecisionOutcome, d.id) or DecisionOutcome(decision_id=d.id)
    if status == "in_progress":
        o.started_on = o.started_on or bizcal.today()
    if status == "completed":
        o.completed_on = bizcal.today()
    if status in ("in_progress", "completed"):
        db.add(o)
    d.history = [*(d.history or []), {"at": datetime.now(timezone.utc).isoformat(timespec="minutes"), "status": status, "by": actor, "reason": reason}]
    if d.category == "corrective_action":            # the investigation moves with the decision, in the same transaction
        from . import investigate
        investigate.follow(db, d, actor, reason)
    db.commit()
    return view(d, db.get(DecisionOutcome, d.id))


def overview(db: Session, hide: tuple = ()) -> dict:
    outs = {o.decision_id: o for o in db.scalars(select(DecisionOutcome))}
    ds = [view(d, outs.get(d.id)) for d in db.scalars(select(Decision).where(Decision.category.not_in(hide) if hide else Decision.id > 0).order_by(Decision.id.desc()).limit(500))]
    done = [d for d in ds if d["status"] == "completed"]
    cmp = [d for d in done if d["expected_saving"] is not None]
    live = [d for d in ds if d["status"] in ("approved", "in_progress") and d["saving"]["per_year"] is not None]
    return {"items": ds, "stats": {"awaiting": sum(d["status"] in ("proposed", "deferred", "needs_analysis") for d in ds), "expected_open": sum(d["saving"]["per_year"] for d in live),
            "realised": sum(d["actual_saving"] for d in done) if done else None, "completed": len(done), "implementing": sum(d["status"] == "in_progress" for d in ds), "overdue": sum(d["overdue"] for d in ds), "co2_realised_kg": sum(v) if (v := [d["outcome"]["actual_co2_kg"] for d in done if d["outcome"]["actual_co2_kg"] is not None]) else None,
            "expected_of_completed": sum(d["expected_saving"] for d in cmp) if cmp else None,
            "success_rate": sum(d["actual_saving"] >= 0.8 * d["expected_saving"] for d in cmp) / len(cmp) if cmp else None},
            "note": "Success = the actual saving reached at least 80% of what was expected."}


# ---------------- what really happened ----------------
def record(db: Session, d: Decision, actor: str, *, started_on=None, expected_co2_kg=None, actual_co2_kg=None, measured_from=None, measured_to=None, basis=None, difference_reason=None, actual_saving=None) -> dict:
    """Facts about the implementation. An actual saving can be corrected after closing, but the change stays in the history."""
    if d.status not in ("approved", "in_progress", "completed"):
        raise ApiError(409, "not_approved", "Only an approved decision can have results.")
    if started_on and started_on > bizcal.today():
        raise ApiError(422, "future", "The start date cannot be in the future.")
    if measured_from and measured_to and measured_from > measured_to:
        raise ApiError(422, "bad_dates", "The measuring period ends before it starts.")
    if basis and basis not in ("finance", "calculated", "estimate"):
        raise ApiError(422, "bad_basis", "Say how it was measured: finance, calculated or estimate.")
    if actual_saving is not None and d.status != "completed":
        raise ApiError(409, "not_completed", "Mark it as completed first. A saving counts only when the work is done.")
    o = db.get(DecisionOutcome, d.id) or DecisionOutcome(decision_id=d.id)
    new = {k: v for k, v in dict(started_on=started_on, expected_co2_kg=expected_co2_kg, actual_co2_kg=actual_co2_kg, measured_from=measured_from, measured_to=measured_to, basis=basis, difference_reason=(difference_reason or "").strip() or None).items() if v is not None}
    for k, v in new.items():
        setattr(o, k, v)
    if actual_saving is not None:
        new["actual_saving"] = actual_saving; d.actual_saving = D(actual_saving)
    if not new:
        raise ApiError(422, "nothing", "Nothing to record.")
    db.add(o)
    d.history = [*(d.history or []), {"at": datetime.now(timezone.utc).isoformat(timespec="minutes"), "status": "result recorded", "by": actor, "reason": ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in new.items())[:500]}]
    db.commit()
    return view(d, o)


MIN_AFTER = 28


def evaluate(db: Session, d: Decision, start: date) -> dict:
    """Compare the records after the change with those before it. The same product at other plants shows what would have happened anyway."""
    if d.category == "corrective_action":
        from . import investigate
        return investigate.for_decision(db, d)
    ds = db.get(Dataset, d.dataset_id) if d.dataset_id else None
    if not ds:
        return {"state": "not_measurable", "text": "The dataset behind this decision no longer exists."}
    df, _ = an.load_frame(db, an.Filters(dataset_id=ds.id))
    last = df.date.max().date() if len(df) else None
    days = (last - start).days + 1 if last else 0
    if days < MIN_AFTER:
        return {"state": "too_early", "text": f"Needs {MIN_AFTER} days of records after the start on {an_day(start)}. " + (f"The records end on {an_day(last)}." if days <= 0 else f"There are {days}.")}
    a, b = df[(df.date >= pd.Timestamp(start - timedelta(days=91))) & (df.date < pd.Timestamp(start))], df[df.date >= pd.Timestamp(start)]
    if a.date.nunique() < 20:
        return {"state": "not_measurable", "text": "There are too few records before the start to compare with."}
    out = {"from": str(start), "to": str(last), "days": days}
    m = re.match(r"Cut (rejects|energy cost|labour cost) on (.+) at (.+)$", d.title)
    ot = re.match(r"Bring overtime at (.+) back to its best months$", d.title)
    if ot:
        return _overtime_result(db, d, ds, start, ot[1])
    mv = re.match(r"Move (.+) volume to lower-cost plants$", d.title)
    if m:
        kind, prod, plant = m.groups()
        def per(x):
            x = x[x["product"] == prod]
            if kind == "rejects":
                x = x[x.rejected_qty.notna() & x.total_cost.notna()]
                return float(x.total_cost.sum() * x.rejected_qty.sum() / x.produced_qty.sum() ** 2) if x.produced_qty.sum() else None
            c = "energy_cost" if kind == "energy cost" else "labor_cost"
            x = x[x[c].notna()]
            return float(x[c].sum() / x.produced_qty.sum()) if x.produced_qty.sum() else None
        v0, v1 = per(a[a.plant == plant]), per(b[b.plant == plant])
        o0, o1 = per(a[a.plant != plant]), per(b[b.plant != plant])
        made = float(b[(b.plant == plant) & (b["product"] == prod)].produced_qty.sum())
        if not v0 or v1 is None or not made:
            return {**out, "state": "not_measurable", "text": "The figures needed are not in the records for both periods."}
        drift = o1 / o0 if o0 and o1 else 1.0
        save = (v0 * drift - v1) * made
        out.update(state="measured", saving=save, per_month=save / days * 30, before=v0, after=v1, elsewhere=drift - 1, text=f"{kind.capitalize()} per unit went from ₹{v0:.2f} to ₹{v1:.2f}" + (f", while it moved {(drift - 1) * 100:+.1f}% at the other plants" if o0 and o1 else "") + f". Allowing for that, the records show {inr(abs(save))} {'saved' if save >= 0 else 'more spent'} in {days} days.")
    elif mv:
        prod = mv[1]
        def cost(x):
            x = x[(x["product"] == prod) & x.total_cost.notna()]
            g = x.groupby("plant")[["total_cost", "produced_qty", "rejected_qty"]].sum()
            return g.produced_qty - g.rejected_qty, g.total_cost / (g.produced_qty - g.rejected_qty)
        (q0, c0), (q1, c1) = cost(a), cost(b)
        if q0.sum() <= 0 or q1.sum() <= 0:
            return {**out, "state": "not_measurable", "text": "The product was not made in both periods."}
        s0, s1 = q0 / q0.sum(), q1 / q1.sum()
        c = c1.combine_first(c0)
        save = float(((s0.reindex(c.index).fillna(0) - s1.reindex(c.index).fillna(0)) * c).sum() * q1.sum())
        out.update(state="measured", saving=save, per_month=save / days * 30, text=f"Making the volume with the old split, at today's cost per plant, would have cost {inr(abs(save))} {'more' if save >= 0 else 'less'} in {days} days. Freight is not included.")
    elif d.category == "plant_action" and (d.evidence or {}).get("finding_keys"):
        ref, words = sc.reference_costs(df), []
        for key in d.evidence["finding_keys"]:
            metric, pid, *_ = key.split(":")
            v0, v1 = (sc.compute_kpis(x[x.plant_id == int(pid)], ref).get(metric) for x in (a, b))
            if v0 is not None and v1 is not None:
                words.append(f"{metric.replace('_', ' ')} {v0:.3g} before, {v1:.3g} after")
        out.update(state="measured" if words else "not_measurable", text="; ".join(words).capitalize() + "." if words else "The figures needed are not in the records.")
    else:
        return {**out, "state": "not_measurable", "text": "This kind of decision cannot be measured from production records. Enter the result yourself."}
    if out.get("saving") is not None and d.expected_saving is not None:
        per = (d.evidence or {}).get("per_month")
        out["expected_per_month"] = per
        if per:
            out["share_of_expected"] = out["per_month"] / per
    return an._clean({**out, "caution": "This shows what changed, not proof of why. Other things may have changed at the same time."})


def _overtime_result(db: Session, d: Decision, ds: Dataset, start: date, plant: str) -> dict:
    """Whole months only: overtime share of hours in the three months before the change against the months after it."""
    from . import manpower
    g = manpower.load(db, ds.id)
    g = g[(g.plant == plant) & (g.category != "Contract") & g.hours.notna() & g.overtime_hours.notna() & g.overtime_cost.notna()]
    first = pd.Period(start, "M") + (0 if start.day == 1 else 1)
    h = g.groupby("m")[["hours", "overtime_hours", "overtime_cost", "wages", "allowances"]].sum().sort_index()
    a, b = h[h.index < pd.Period(start, "M")].tail(3).sum(), h[h.index >= first]
    if b.empty:
        return {"state": "too_early", "text": f"There is no whole month of manpower data after the start on {an_day(start)}."}
    n, b = len(b), b.sum()
    if not a.hours or not b.hours:
        return {"state": "not_measurable", "text": "There is no manpower data before the start to compare with."}
    s0, s1 = a.overtime_hours / a.hours, b.overtime_hours / b.hours
    x, y = (a if a.overtime_hours else b), b
    premium = x.overtime_cost / x.overtime_hours - (y.wages + y.allowances) / (y.hours - y.overtime_hours) if x.overtime_hours else 0
    save = float((s0 - s1) * b.hours * max(0.0, premium))
    per = (d.evidence or {}).get("per_month")
    return an._clean({"state": "measured", "from": str(first.start_time.date()), "to": str(h.index.max().end_time.date()), "saving": save, "per_month": save / n, "before": float(s0), "after": float(s1), "expected_per_month": per, "share_of_expected": save / n / per if per else None,
                      "text": f"Overtime went from {s0 * 100:.1f}% to {s1 * 100:.1f}% of hours. Counting only the extra pay of overtime, that is {inr(abs(save))} {'saved' if save >= 0 else 'more spent'} in {n} {'month' if n == 1 else 'months'}.", "caution": "This shows what changed, not proof of why. Other things may have changed at the same time."})


def an_day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"
