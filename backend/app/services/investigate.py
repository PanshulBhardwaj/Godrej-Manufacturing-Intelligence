"""One problem from finding to proven result. Six facts are kept apart: problem noticed, cause confirmed, action proposed, action approved, action done, improvement verified.

A person makes every step. A figure that improves never closes or resolves anything by itself. Corrective actions go through the same Approvals as every other proposal.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AuditLog, Decision, Investigation, InvestigationLog, Plant
from . import analytics as an
from . import automation as au
from . import causes, impact
from . import rootcause as rc
from .allocation import inr
from .analytics import ApiError

STATUS = {"new": "New", "awaiting_review": "Awaiting review", "under_investigation": "Under investigation", "evidence_collected": "Evidence collected", "action_proposed": "Action proposed", "approved": "Approved", "in_progress": "In progress", "monitoring": "Monitoring", "resolved": "Resolved", "closed": "Closed"}
MOVES = {"new": ("awaiting_review", "under_investigation", "closed"), "awaiting_review": ("under_investigation", "closed"), "under_investigation": ("evidence_collected", "closed"), "evidence_collected": ("under_investigation", "closed"), "action_proposed": ("evidence_collected",), "approved": ("in_progress",),
         "in_progress": ("monitoring",), "monitoring": ("resolved", "under_investigation"), "resolved": ("monitoring", "closed", "under_investigation"), "closed": ("under_investigation",)}
OPEN = tuple(s for s in STATUS if s not in ("resolved", "closed"))
BEFORE, AFTER = 91, 28               # days used as the baseline; least days after the change
WHAT = {"downtime": "share of planned hours lost", "delivery": "share of orders late", "quality": "share of units rejected"}
pc = causes.pc


def dot(s: str) -> str:
    """End a sentence that a person typed without a full stop."""
    s = s.strip()
    return s if s[-1:] in ".!?" else s + "."


def allowed(f: rc.F) -> list[str]:
    return [d for d in rc.DOMAINS if f.may(d)]


def _log(db: Session, i: Investigation, actor: str, kind: str, text: str | None = None, status: str | None = None):
    db.add(InvestigationLog(investigation_id=i.id, actor=actor, kind=kind, text=text, status=status))


def get(db: Session, iid: int, f: rc.F) -> Investigation:
    i = db.get(Investigation, iid)
    if not i or i.domain not in allowed(f) or f.scope is not None and i.plant_id not in f.scope:
        raise ApiError(404, "not_found", "That investigation does not exist.")
    return i


# ---------------- opening ----------------
def _facts(x: dict) -> dict:
    return {k: x.get(k) for k in ("key", "title", "status", "status_label", "why", "text", "calculations", "baseline", "limits", "next", "from", "to", "records", "query", "amount", "unit", "share", "money", "priority_score", "parts", "subject", "kind")}


def find_open(db: Session, dataset_id: int, key: str) -> Investigation | None:
    return db.scalar(select(Investigation).where(Investigation.dataset_id == dataset_id, Investigation.finding_key == key, Investigation.status != "closed").order_by(Investigation.id.desc()).limit(1))


def create(db: Session, dataset_id: int, x: dict, actor: str, *, run_id: int | None = None, description: str | None = None, owner: str | None = None, department: str | None = None) -> Investigation:
    """From a finding the server worked out itself. One open investigation for one problem."""
    old = find_open(db, dataset_id, x["key"])
    if old:
        raise ApiError(409, "already_open", f"This problem is already being followed: investigation {old.id}, {STATUS[old.status].lower()}.", {"id": old.id})
    i = Investigation(dataset_id=dataset_id, plant_id=x["plant_id"], domain=x["domain"], finding_key=x["key"], title=x["title"][:300], description=description, status="new", priority=x.get("priority") or "medium", owner=owner, department=department, evidence=an._clean(_facts(x)), classification=x["status"], measure=x.get("measure"), run_id=run_id, created_by=actor)
    db.add(i); db.flush()
    _log(db, i, actor, "status", "Opened from a finding." if not run_id else f"Opened by an automation, run {run_id}. A person has to review it.", "new")
    db.add(AuditLog(action="investigation_opened", actor=actor, detail={"id": i.id, "finding": x["key"], "run_id": run_id}))
    return i


def refresh(db: Session, dataset_id: int, found: dict[str, dict], kinds: set[str], run_id: int, actor: str) -> dict:
    """An automation looked again. It notes what it saw; the status stays with the person."""
    again, gone = 0, 0
    for i in db.scalars(select(Investigation).where(Investigation.dataset_id == dataset_id, Investigation.status != "closed")):
        if f"{i.domain}:{(i.evidence or {}).get('kind')}" not in kinds:
            continue
        x, was = found.get(i.finding_key), i.latest or {}
        new = {**_facts(x), "at": str(au.today()), "run_id": run_id, "present": True} if x else {"at": str(au.today()), "run_id": run_id, "present": False}
        if x and i.status == "resolved" and was.get("present") is not True:
            _log(db, i, actor, "evidence", "The problem shows in the data again after it was resolved. Consider reopening it.")
        elif not x and was.get("present", True):
            _log(db, i, actor, "evidence", "The problem no longer shows in the newest data. That alone does not mean it is solved. A person decides.")
        i.latest = an._clean(new)
        again, gone = again + bool(x), gone + (not x)
    return {"seen_again": again, "not_seen": gone}


# ---------------- steps ----------------
def move(db: Session, i: Investigation, status: str, actor: str, *, note: str | None = None, on: date | None = None) -> None:
    if status not in MOVES[i.status]:
        raise ApiError(409, "bad_transition", f"An investigation that is {STATUS[i.status].lower()} cannot become {STATUS.get(status, status).lower()}." + (" The action has to be approved first, under Approvals." if i.status == "action_proposed" else ""))
    note = (note or "").strip() or None
    back = status == "under_investigation" and i.status in ("monitoring", "resolved", "closed")
    if (status == "closed" and i.status != "resolved" or back or status == "resolved" or i.status == "action_proposed") and not note:
        raise ApiError(422, "note_required", "Write how the problem was solved and how you know." if status == "resolved" else "Say why, so others understand it later.")
    if status == "in_progress" and i.decision_id:
        from . import decisions as dc
        d = db.get(Decision, i.decision_id)
        if d and d.status == "approved":
            dc.move(db, d, "in_progress", actor, "Work started in the investigation.")
            db.refresh(i)
            if i.status == status:            # the decision has already moved the investigation and written it down
                return
    if status == "monitoring" and i.status == "in_progress":
        on = on or au.today()
        if on > au.today():
            raise ApiError(422, "future", "The action cannot be finished in the future.")
        i.implemented_on = on
        if i.baseline and str(on) <= i.baseline["to"]:          # done earlier than the action was proposed: the weeks before it count, never weeks after it
            b = value(db, i, on - timedelta(days=BEFORE), on - timedelta(days=1))
            cut = i.target / i.baseline["rate"] if i.target is not None and i.baseline["rate"] else None       # the promised cut stays the same
            i.baseline = an._clean({**b, "frozen_on": str(au.today())}) if b else None
            i.target = b["rate"] * cut if b and cut is not None else None
            _log(db, i, actor, "change", "The action was carried out before the newest records, so the baseline now ends the day before it.")
    if status == "resolved":
        i.resolution, i.resolved_on = note, au.today()
    if status == "evidence_collected" and i.status == "action_proposed" and i.decision_id:
        d = db.get(Decision, i.decision_id)
        if d and d.status in ("proposed", "deferred", "needs_analysis"):
            d.status = "superseded"; d.history = [*(d.history or []), {"at": str(au.today()), "status": "superseded", "by": actor, "reason": f"Withdrawn in investigation {i.id}: {note}"}]
        i.decision_id = None
    if back:
        i.resolved_on = i.verified = i.implemented_on = i.decision_id = None
    old, i.status = i.status, status
    _log(db, i, actor, "status", note if status != "monitoring" or not i.implemented_on else f"Action carried out on {causes.day(i.implemented_on)}." + (f" {note}" if note else ""), status)
    db.add(AuditLog(action="investigation_status", actor=actor, detail={"id": i.id, "status": status, "before": {"status": old}, "after": {"status": status}}))


def cause(db: Session, i: Investigation, text: str, level: str, proof: str | None, actor: str) -> None:
    """Only a person confirms a cause, and has to say how it was checked. The evidence level of the finding stays as it was."""
    if i.status in ("new", "awaiting_review", "closed"):
        raise ApiError(409, "not_started", "Start the investigation first.")
    if level == "confirmed" and len((proof or "").strip()) < 10:
        raise ApiError(422, "proof_required", "Say how the cause was checked, for example a measurement, an inspection or a trial.")
    old = {"level": i.cause_level, "text": i.root_cause}
    i.root_cause, i.cause_level, i.cause_by = text.strip(), level, actor
    _log(db, i, actor, "change", f"Cause {'confirmed' if level == 'confirmed' else 'suspected'}: {dot(text)}" + (f" How it was checked: {dot(proof)}" if proof else ""))
    db.add(AuditLog(action="investigation_cause", actor=actor, detail={"id": i.id, "level": level, "before": old, "after": {"level": level, "text": i.root_cause}}))


def propose(db: Session, i: Investigation, f: rc.F, actor: str, *, action: str, preventive: str | None, cut: float | None, target_date: date | None, cost: float | None, risk: str | None, owner: str | None) -> Decision:
    """Sends the action to Approvals and freezes the baseline, so nobody can choose a flattering one afterwards."""
    if i.status not in ("under_investigation", "evidence_collected"):
        raise ApiError(409, "bad_transition", "Investigate the problem first. Then propose an action.")
    if target_date and target_date <= au.today():
        raise ApiError(422, "past", "Choose a target date in the future.")
    ds = an.resolve_dataset(db, i.dataset_id)
    p, _ = rc.production(db, rc.F(dataset_id=ds.id))
    end = p.date.max().date() if len(p) else au.today()
    base = value(db, i, end - timedelta(days=BEFORE - 1), end)
    i.corrective_action, i.preventive_action, i.owner = action.strip(), (preventive or "").strip() or None, owner or i.owner
    i.baseline = an._clean({**base, "frozen_on": str(au.today())}) if base else None
    i.target = base["rate"] * (1 - cut) if base and cut else None
    i.target_date = target_date
    e, m = i.evidence or {}, (i.evidence or {}).get("money")
    d = Decision(title=f"Corrective action: {i.title}"[:300], category="corrective_action", dataset_id=ds.id, data_class=ds.data_type, status="proposed", owner=i.owner, due_date=target_date,
                 evidence={"problem": i.title + ".", "evidence": [*(e.get("text") or []), f"Evidence: {e.get('status_label')}. {e.get('why')}", *([f"Cause, {i.cause_level} by {i.cause_by}: {i.root_cause}"] if i.root_cause else ["No cause has been confirmed."]), *([f"This problem costs between {inr(m['low'])} and {inr(m['high'])} in the period looked at (estimate, not a saving)."] if m else []), *([f"Expected cost of the action: {inr(cost)}."] if cost else [])],
                           "action": dot(i.corrective_action) + (f" To prevent it from coming back: {dot(i.preventive_action)}" if i.preventive_action else ""), "risk": risk or "The cause may be a different one. Check the result after four weeks.", "confidence": {"confirmed": "high", "strong": "medium"}.get(i.classification, "low") if i.cause_level != "confirmed" else "medium", "investigation": i.id, "finding": i.finding_key, "plant_id": i.plant_id, "plant": db.get(Plant, i.plant_id).name},
                 history=[{"at": str(au.today()), "status": "proposed", "by": actor, "reason": f"Investigation {i.id}"}])
    db.add(d); db.flush()
    i.decision_id, i.status = d.id, "action_proposed"
    _log(db, i, actor, "status", f"Action proposed: {i.corrective_action}", "action_proposed")
    db.add(AuditLog(action="investigation_action_proposed", actor=actor, detail={"id": i.id, "decision_id": d.id}))
    return d


def follow(db: Session, d: Decision, actor: str, reason: str | None) -> None:
    """A decision about the action was made in Approvals or Decisions: the investigation follows. Called before the decision is saved, so both change together."""
    i = db.scalar(select(Investigation).where(Investigation.decision_id == d.id))
    if not i:
        return
    old = i.status
    if d.status == "approved" and i.status == "action_proposed":
        i.status, i.owner = "approved", i.owner or d.owner; _log(db, i, actor, "status", "The action was approved." + (f" {reason}" if reason else ""), "approved")
    elif d.status in ("rejected", "closed", "superseded", "cancelled") and i.status in ("action_proposed", "approved", "in_progress"):
        i.status, i.decision_id = "evidence_collected", None
        _log(db, i, actor, "status", f"The action was {'stopped' if d.status == 'cancelled' else d.status}: {reason}", "evidence_collected")
    elif d.status == "in_progress" and i.status == "approved":
        i.status = "in_progress"; _log(db, i, actor, "status", "Work on the action started.", "in_progress")
    elif d.status == "completed":
        _log(db, i, actor, "change", f"A real saving of {inr(float(d.actual_saving))} was recorded under Decisions." if d.actual_saving is not None else "The decision was completed.")
    if i.status != old:
        db.add(AuditLog(action="investigation_status", actor=actor, detail={"id": i.id, "status": i.status, "decision_id": d.id, "before": {"status": old}, "after": {"status": i.status}}))


# ---------------- before and after ----------------
def value(db: Session, i: Investigation, a: date, b: date) -> dict | None:
    """The measured figure for a period: events, out of how many, and the share."""
    m = i.measure or {"domain": i.domain, "plant_id": i.plant_id, "what": "plant"}
    dom, what = m["domain"], m["what"]
    f = rc.F(dataset_id=i.dataset_id, plant_ids=(m["plant_id"],), product_id=m.get("product_id"), date_from=a, date_to=b)
    p, _ = rc.production(db, f)
    if p.empty:
        return None
    out = {"from": str(a), "to": str(b), "days": int(p.date.nunique()), "label": WHAT[dom]}
    if what in ("plant", "product"):
        ev, n, r = rc.rate(p, dom)
        return None if r is None else {**out, "events": ev, "of": n, "rate": r, "label": WHAT[dom] + (f", {m['product']}" if what == "product" else "")}
    # Only days for which this plant has detailed records count. Otherwise "no records yet" would look like "no problems yet".
    al = rc.load(db, dom, rc.F(dataset_id=i.dataset_id, plant_ids=(m["plant_id"],)))
    if not len(al):
        return None
    a, b = max(a, al.day.min().date(), p.date.min().date()), min(b, al.day.max().date(), p.date.max().date())
    if (b - a).days + 1 < AFTER:
        return None
    e, p = rc.load(db, dom, rc.F(dataset_id=i.dataset_id, plant_ids=(m["plant_id"],), product_id=m.get("product_id"), date_from=a, date_to=b)), an.slice_dates(p, a, b)
    whole = rc.rate(p, dom)[0]
    out |= {"from": str(a), "to": str(b), "days": int(p.date.nunique()), "complete": min(1.0, float(e.amount.sum()) / whole) if whole else None}
    if what == "unexplained":
        x = rc.explained(p, e, dom, False)
        return None if x["unexplained_share"] is None else {**out, "events": x["unexplained"], "of": x["total"], "rate": x["unexplained_share"], "label": "share without a recorded reason"}
    z = e
    for k in ("machine_id", "line", "reason_id"):
        if m.get(k):
            z = z[(z[k] == m[k]) & (z.known if k == "reason_id" else True)]
    n = rc.rate(p, dom)[1] if dom == "downtime" else float((~e.open).sum()) if dom == "delivery" else float((e[e.machine_id == m["machine_id"]] if m.get("machine_id") else e[e.line == m["line"]] if m.get("line") else e).base.sum())
    if not n:
        return None
    who = " ".join(x for x in (m.get("reason"), f"at {m['machine']}" if m.get("machine") else f"on {m['line']}" if m.get("line") else None) if x)
    return {**out, "events": float(z.amount.sum()), "of": n, "rate": float(z.amount.sum()) / n, "label": f"{WHAT[dom]} ({who})"}


def _mix(p: pd.DataFrame, a: pd.DataFrame) -> float:
    s = lambda d: d.groupby("product_id").produced_qty.sum() / d.produced_qty.sum() if d.produced_qty.sum() else pd.Series(dtype=float)
    x, y = s(p), s(a)
    return float((x.reindex(x.index.union(y.index)).fillna(0) - y.reindex(x.index.union(y.index)).fillna(0)).abs().sum() / 2)


def evaluate(db: Session, i: Investigation, f: rc.F | None = None) -> dict:
    """What happened after the action. It compares; it never claims that the action was the cause."""
    if not i.implemented_on:
        return {"state": "not_started", "text": "The action has not been carried out yet."}
    m = i.measure or {"domain": i.domain, "plant_id": i.plant_id, "what": "plant"}
    dom, start = m["domain"], i.implemented_on
    every, _ = rc.production(db, rc.F(dataset_id=i.dataset_id))
    last = every.date.max().date() if len(every) else None
    days = (last - start).days + 1 if last else 0
    if days < AFTER:
        return {"state": "too_early", "text": f"Needs {AFTER} days of records after the action on {causes.day(start)}. " + (f"The records end on {causes.day(last)}." if days <= 0 and last else f"There are {max(0, days)} so far.")}
    base, after = i.baseline, value(db, i, start, last)
    if not base or base.get("rate") is None or after is None:
        return {"state": "not_measurable", "text": "The records do not hold the figures needed for both periods. " + ("Detailed records must cover both." if m["what"] not in ("plant", "product") else "")}
    plant = every[every.plant_id == m["plant_id"]]
    a, b = plant[(plant.date >= base["from"]) & (plant.date <= base["to"])], plant[plant.date >= pd.Timestamp(start)]
    if m.get("product_id"):
        a, b = a[a.product_id == m["product_id"]], b[b.product_id == m["product_id"]]
    r0, r1 = base["rate"], after["rate"]
    other, now = [], r1
    if m["what"] == "plant" and dom in rc.AGG:                       # the same product mix as before, so that a different mix does not look like an improvement
        num, den = rc.AGG[dom]
        g0, g1 = (x[x[num].notna() & x[den].notna()].groupby("product_id")[[num, den]].sum() for x in (a, b))
        both = [k for k in g0.index if k in g1.index and g1[den][k] > 0]
        if both and g0[den][both].sum() >= .8 * g0[den].sum():
            now = float(sum(g0[den][k] * g1[num][k] / g1[den][k] for k in both) / g0[den][both].sum())
    rest = every[every.plant_id != m["plant_id"]]
    o0, o1 = (rc.rate(rest[(rest.date >= x) & (rest.date <= y)], dom)[2] for x, y in ((base["from"], base["to"]), (str(start), str(last))))
    drift = o1 / o0 - 1 if o0 and o1 is not None else None
    ch = now / r0 - 1 if r0 else None
    v0, v1 = (float(x.produced_qty.sum()) / max(1, x.date.nunique()) for x in (a, b))
    vol, mix = v1 / v0 - 1 if v0 else None, _mix(a, b)
    if vol is not None and abs(vol) >= .1:
        other.append(f"Output a day {'rose' if vol > 0 else 'fell'} {abs(vol) * 100:.0f}%.")
    if mix >= .1:
        other.append(f"The product mix changed: {mix * 100:.0f}% of the output moved between products." + (" The comparison is corrected for this." if now != r1 else ""))
    if drift is not None and ch is not None and abs(drift) >= .05:
        other.append(f"The same figure {'rose' if drift > 0 else 'fell'} {abs(drift) * 100:.0f}% at the other plants, which had no such action.")
    if base.get("complete") is not None and after.get("complete") is not None and abs(base["complete"] - after["complete"]) >= .1:
        other.append(f"The detailed records became {'more' if after['complete'] > base['complete'] else 'less'} complete: {base['complete'] * 100:.0f}% of the plant's total before, {after['complete'] * 100:.0f}% after. That alone changes this figure.")
    too = db.scalars(select(Investigation).where(Investigation.dataset_id == i.dataset_id, Investigation.plant_id == i.plant_id, Investigation.id != i.id, Investigation.implemented_on.is_not(None))).all()
    if any(abs((x.implemented_on - start).days) <= BEFORE for x in too):
        other.append("Another action was carried out at this plant around the same time.")
    num, den = rc.AGG[dom]
    wk = plant.assign(w=(plant.date - pd.Timestamp(start)).dt.days // 7)
    w = [x for _, g in wk[wk.date >= base["from"]].groupby("w") if (x := rc.rate(g, dom)[2]) is not None]
    noise = 1.4826 * float((pd.Series(w) - pd.Series(w).median()).abs().median()) / max(1, (days // 7)) ** .5 if len(w) >= 6 and m["what"] in ("plant", "product") else .05 * r0
    clear = ch is not None and abs(now - r0) > max(2 * noise, .05 * r0)
    word = {"downtime": "downtime", "delivery": "late orders", "quality": "rejects"}[dom] if m["what"] != "unexplained" else "the share without a reason"
    if ch is None:
        text = "There was nothing to compare with before the action."
    elif not clear:
        text = f"The action was followed by no clear change in {word} over {days} days ({pc(r0, 2)} before, {pc(now, 2)} after)."
    else:
        text = f"The action was followed by {abs(ch) * 100:.0f}% {'less' if ch < 0 else 'more'} {word} over {days} days ({pc(r0, 2)} before, {pc(now, 2)} after)." + (" Other conditions changed as well, so what caused it remains uncertain." if other else " No other large change shows in the records. That still does not prove the action caused it.")
    conf = "low" if other or not clear or days < 56 else "medium"
    out = {"state": "measured", "text": text, "before": r0, "after": now, "after_as_recorded": r1, "change": ch, "clear": bool(clear), "improved": bool(clear and ch < 0), "target": i.target, "reached": None if i.target is None else bool(now <= i.target), "days": days, "from": str(start), "to": str(last), "baseline": base, "label": base.get("label"), "elsewhere": drift, "volume": vol, "mix": mix, "other_changes": other, "confidence": conf,
           "confidence_why": "Few weeks, other changes or a small difference." if conf == "low" else "At least eight weeks, a clear difference and no other large change. Still a comparison, not proof.", "money": None}
    if (f is None or {"cost", "profit"} <= f.data) and m["what"] not in ("unexplained",) and clear:
        saved = (r0 - now) * after["of"]
        x, q = every[(every.plant_id == m["plant_id"]) & (every.date >= pd.Timestamp(start))], pd.DataFrame()
        if dom == "quality":
            q = rc.load(db, dom, rc.F(dataset_id=i.dataset_id, plant_ids=(m["plant_id"],), date_from=start))
        l = {"downtime": lambda: impact.downtime(db, x, m["plant_id"], abs(saved)), "quality": lambda: impact.rejects(db, x, q, m["plant_id"], abs(saved)), "delivery": lambda: impact.late(db, x, m["plant_id"], abs(saved))}[dom]()
        if l["high"] is not None:
            s = 1 if saved > 0 else -1
            out["money"] = {"low": min(s * l["low"], s * l["high"]) + 0.0, "high": max(s * l["low"], s * l["high"]) + 0.0, "events": saved, "unit": rc.DOMAINS[dom][1], "formula": l["formula"], "assumptions": l["assumptions"], "label": "Estimate of the difference. It is not a saving until Finance confirms it under Decisions."}
    return an._clean(out)


def verify(db: Session, i: Investigation, actor: str, note: str | None) -> None:
    """A person accepts the measured result. Not possible before there is one."""
    if i.status not in ("monitoring", "resolved"):
        raise ApiError(409, "not_done", "The action has to be carried out first.")
    r = evaluate(db, i)
    if r["state"] != "measured":
        raise ApiError(409, "not_measured", r["text"])
    if not r["improved"]:
        raise ApiError(409, "not_improved", "The records show no clear improvement, so there is nothing to confirm. " + r["text"])
    i.verified = {"by": actor, "at": str(au.today()), "note": (note or "").strip() or None, "result": {k: r[k] for k in ("before", "after", "change", "days", "from", "to", "confidence", "other_changes", "text")}}
    _log(db, i, actor, "change", f"Improvement confirmed: {r['text']}")
    db.add(AuditLog(action="investigation_verified", actor=actor, detail={"id": i.id}))


def for_decision(db: Session, d: Decision) -> dict:
    """The same comparison, in the form the Decisions page uses."""
    i = db.scalar(select(Investigation).where(Investigation.decision_id == d.id))
    if not i:
        return {"state": "not_measurable", "text": "The investigation behind this action was reopened or removed."}
    r = evaluate(db, i)
    return {"state": r["state"] if r["state"] != "not_started" else "too_early", "text": r["text"], "caution": "This shows what changed, not proof of why." if r["state"] == "measured" else None}


# ---------------- views ----------------
def milestones(i: Investigation, d: Decision | None) -> list[dict]:
    at = {l.status: l for l in i.log if l.status}
    ok = lambda s: at.get(s)
    who = lambda l: {"done": True, "by": l.actor, "at": au.iso(l.at)} if l else {"done": False, "by": None, "at": None}
    known = next((l for l in reversed(i.log) if l.kind == "change" and (l.text or "").startswith("Cause confirmed")), None) if i.cause_level == "confirmed" else None
    ran = i.status in ("monitoring", "resolved", "closed") and i.implemented_on is not None
    return [{"key": "found", "label": "Problem identified", **who(i.log[0] if i.log else None)}, {"key": "cause", "label": "Root cause confirmed", **who(known)}, {"key": "proposed", "label": "Action proposed", **(who(ok("action_proposed")) if i.decision_id else who(None))}, {"key": "approved", "label": "Action approved", **(who(ok("approved")) if d and d.status in ("approved", "in_progress", "completed") else who(None))},
            {"key": "done", "label": "Action carried out", **(who(ok("monitoring")) if ran else who(None))}, {"key": "verified", "label": "Improvement verified", "done": bool(i.verified), "by": (i.verified or {}).get("by"), "at": (i.verified or {}).get("at")}]


def view(db: Session, i: Investigation, f: rc.F, full: bool = False) -> dict:
    money = {"cost", "profit"} <= f.data
    hide = lambda e: e if e is None or money else {**e, "money": None}
    d = db.get(Decision, i.decision_id) if i.decision_id else None
    out = {"id": i.id, "plant_id": i.plant_id, "plant": db.get(Plant, i.plant_id).name, "domain": i.domain, "domain_label": rc.DOMAINS[i.domain][0], "title": i.title, "status": i.status, "status_label": STATUS[i.status], "priority": i.priority, "owner": i.owner, "department": i.department, "classification": i.classification, "classification_label": causes.STATUS[i.classification], "next_step": (i.evidence or {}).get("next"),
           "money": (i.evidence or {}).get("money") if money else None, "summary": ((i.evidence or {}).get("text") or [None])[0], "target_date": str(i.target_date) if i.target_date else None, "overdue": bool(i.target_date and i.target_date < au.today() and i.status in ("approved", "in_progress")), "present": (i.latest or {}).get("present"), "cause_level": i.cause_level, "verified": bool(i.verified), "created_at": au.iso(i.created_at), "created_by": i.created_by, "run_id": i.run_id, "finding_key": i.finding_key, "decision_id": i.decision_id}
    if full:
        out |= {"description": i.description, "evidence": hide(i.evidence), "latest": hide(i.latest), "root_cause": i.root_cause, "cause_by": i.cause_by, "corrective_action": i.corrective_action, "preventive_action": i.preventive_action, "baseline": i.baseline, "target": i.target, "implemented_on": str(i.implemented_on) if i.implemented_on else None, "resolved_on": str(i.resolved_on) if i.resolved_on else None, "resolution": i.resolution, "verified": i.verified, "result": evaluate(db, i, f),
                "decision": {"id": d.id, "status": d.status, "title": d.title} if d else None, "milestones": milestones(i, d), "moves": [{"status": s, "label": STATUS[s]} for s in MOVES[i.status]], "log": [{"at": au.iso(l.at), "by": l.actor, "kind": l.kind, "status": STATUS.get(l.status) if l.status else None, "text": l.text} for l in reversed(i.log)]}
    return an._clean(out)


def listing(db: Session, f: rc.F) -> dict:
    ds = an.resolve_dataset(db, f.dataset_id)
    q = select(Investigation).where(Investigation.dataset_id == ds.id, Investigation.domain.in_(allowed(f)))
    if f.scope is not None:
        q = q.where(Investigation.plant_id.in_(f.scope))
    if f.plant_ids:
        q = q.where(Investigation.plant_id.in_(f.plant_ids))
    rows = [view(db, i, f) for i in db.scalars(q.order_by(Investigation.id.desc()).limit(300))]
    rank = {"high": 0, "medium": 1, "low": 2}
    rows.sort(key=lambda r: (r["status"] in ("resolved", "closed"), rank.get(r["priority"], 3), -r["id"]))
    return {"items": rows, "open": sum(r["status"] in OPEN for r in rows), "to_review": sum(r["status"] in ("new", "awaiting_review") for r in rows), "overdue": sum(r["overdue"] for r in rows), "statuses": STATUS}


def waiting(db: Session, dataset_id: int, f: rc.F) -> int:
    return db.scalar(select(func.count(Investigation.id)).where(Investigation.dataset_id == dataset_id, Investigation.status.in_(("new", "awaiting_review")), Investigation.domain.in_(allowed(f)), *([Investigation.plant_id.in_(f.scope)] if f.scope is not None else []))) or 0
