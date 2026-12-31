"""The lists of reasons for stoppages, late orders and defects. An administrator can change them; the words in a file are matched to them, never guessed."""
from __future__ import annotations

import difflib
import re

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import AuditLog, DowntimeEvent, OrderDelivery, QualityInspection, ReasonCode
from .analytics import ApiError
from .ingestion import _norm

DOMAINS = {"downtime": "Reasons for downtime", "delay": "Reasons for late orders", "defect": "Kinds of defect"}
FLAGS = {"maintenance": "Counts as maintenance", "failure": "Counts as a machine failure", "planned": "Normally planned", "material": "About material supply", "supplier": "About a supplier", "machine": "About a machine", "quality": "About quality", "vague": "Does not say much"}
_F = {"downtime": DowntimeEvent, "delay": OrderDelivery, "defect": QualityInspection}
DEFAULT = {
    "downtime": [("mechanical", "Mechanical failure", ["mechanical", "mechanical fault", "mech failure"], ["failure"]), ("electrical", "Electrical failure", ["electrical", "electrical fault", "elec failure"], ["failure"]),
                 ("breakdown", "Equipment breakdown", ["breakdown", "machine breakdown", "break down"], ["failure"]), ("preventive", "Preventive maintenance", ["pm", "planned maintenance", "scheduled maintenance", "preventive"], ["maintenance", "planned"]),
                 ("corrective", "Corrective maintenance", ["corrective", "repair", "unplanned maintenance"], ["maintenance", "failure"]), ("material", "Material shortage", ["no material", "material not available", "raw material shortage", "rm shortage"], ["material"]),
                 ("power", "Power interruption", ["power failure", "power cut", "power outage"], []), ("operator", "Operator-related interruption", ["operator", "operator not available", "manpower shortage"], []),
                 ("changeover", "Changeover/setup", ["changeover", "setup", "set up", "product change"], ["planned"]), ("quality_stop", "Quality-related stoppage", ["quality hold", "quality issue", "quality stoppage"], ["quality"]),
                 ("planning", "Production planning issue", ["planning", "no plan", "schedule change", "planning issue"], []), ("external", "External disruption", ["external", "strike", "weather", "flood"], []), ("other", "Other", ["others", "misc", "miscellaneous"], ["vague"])],
    "delay": [("capacity", "Production capacity shortage", ["capacity", "capacity shortage", "no capacity"], []), ("machine", "Machine breakdown", ["breakdown", "machine failure", "equipment breakdown"], ["machine"]), ("material", "Raw material shortage", ["material shortage", "rm shortage", "no material"], ["material"]),
              ("supplier", "Supplier delay", ["supplier", "vendor delay", "late supplier"], ["material", "supplier"]), ("rework", "Quality rejection/rework", ["quality", "rework", "quality rejection", "rejection"], ["quality"]), ("labour", "Labour availability", ["labour", "labor", "manpower", "labour shortage", "labor shortage"], []),
              ("scheduling", "Production scheduling", ["scheduling", "planning", "schedule"], []), ("transport", "Transportation/logistics", ["transport", "transportation", "logistics", "truck not available", "vehicle not available"], []), ("inventory", "Inventory shortage", ["stock shortage", "inventory", "out of stock"], []),
              ("customer", "Customer-side delay", ["customer", "customer delay", "customer request"], []), ("documents", "Documentation issue", ["documentation", "documents", "paperwork"], []), ("external", "External disruption", ["external", "strike", "weather", "flood"], []), ("other", "Other", ["others", "misc", "miscellaneous"], ["vague"])],
    "defect": [("dimensional", "Dimensional defect", ["dimension", "dimensional", "size", "out of size"], []), ("surface", "Surface defect", ["surface", "scratch", "finish"], []), ("material", "Material defect", ["material"], ["material"]), ("assembly", "Assembly defect", ["assembly"], []),
               ("packaging", "Packaging defect", ["packaging", "packing", "seal", "packing defect"], []), ("contamination", "Contamination", ["contaminated", "foreign matter"], []), ("functional", "Functional failure", ["functional", "function test failed"], []), ("process", "Process variation", ["process", "variation", "weight variation"], []),
               ("equipment", "Equipment-related defect", ["equipment", "machine related", "machine defect"], ["machine"]), ("supplier", "Supplier material defect", ["supplier defect", "vendor material"], ["material", "supplier"]), ("handling", "Handling/storage damage", ["handling", "damage", "storage damage", "transit damage"], []), ("other", "Other", ["others", "misc", "miscellaneous"], ["vague"])],
}
UNKNOWN, NA, BLANK = {"unknown", "not known", "tbd", "to be checked", "?", "unknown not recorded"}, {"not applicable", "n/a", "na", "#n/a"}, {"", "nan", "none", "null", "-", "--", "nil", "not recorded", "not entered", "nat"}
STATES = {"recorded": "Recorded", "unknown": "Written down as unknown", "not_recorded": "Left empty", "not_applicable": "Marked as not applicable", "not_supplied": "The file had no such column", "invalid": "Not on the list of reasons"}


def sync(db: Session) -> None:
    """Put the starting lists in place once. Later changes by an administrator are never overwritten."""
    if db.scalar(select(func.count(ReasonCode.id))):
        return
    for d, rows in DEFAULT.items():
        for i, (k, label, words, flags) in enumerate(rows):
            db.add(ReasonCode(domain=d, key=k, label=label, words=words, flags=flags, sort=(i + 1) * 10))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()                      # another process was first


def codes(db: Session, domain: str | None = None) -> list[ReasonCode]:
    sync(db)
    return list(db.scalars(select(ReasonCode).where(*([ReasonCode.domain == domain] if domain else [])).order_by(ReasonCode.domain, ReasonCode.sort, ReasonCode.id)))


def matcher(db: Session, domain: str):
    """text -> (reason id or None, state, suggestion). Exact words only: a spelling that is merely similar is suggested, not used."""
    look, names = {}, []
    for c in codes(db, domain):
        if c.active:
            names.append(c.label)
            for w in (c.key, c.label, *(c.words or [])):
                look.setdefault(_norm(w), c.id)

    def one(v) -> tuple[int | None, str, str | None]:
        t = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()
        low = t.lower()
        if low in BLANK:
            return None, "not_recorded", None
        if low in UNKNOWN or _norm(low) in UNKNOWN:
            return None, "unknown", None
        if low in NA:
            return None, "not_applicable", None
        if _norm(t) in look:
            return look[_norm(t)], "recorded", None
        near = difflib.get_close_matches(low, [n.lower() for n in names], 1, 0.6)
        return None, "invalid", next((n for n in names if near and n.lower() == near[0]), None)
    return one


def view(db: Session) -> dict:
    used = {d: dict(db.execute(select(m.reason_id, func.count()).where(m.reason_id.is_not(None)).group_by(m.reason_id)).all()) for d, m in _F.items()}
    return {"domains": [{"key": d, "label": t, "reasons": [{"id": c.id, "key": c.key, "label": c.label, "words": c.words or [], "flags": c.flags or [], "active": c.active, "used": used[d].get(c.id, 0)} for c in codes(db, d)]} for d, t in DOMAINS.items()], "flags": FLAGS, "states": STATES}


def save(db: Session, domain: str, reason_id: int | None, label: str | None, words: list[str] | None, flags: list[str] | None, active: bool | None, actor: str) -> dict:
    if domain not in DOMAINS:
        raise ApiError(404, "not_found", "Unknown list of reasons.")
    rows = codes(db, domain)
    c = next((r for r in rows if r.id == reason_id), None)
    if reason_id and not c:
        raise ApiError(404, "not_found", "That reason does not exist.")
    label = re.sub(r"\s+", " ", label).strip() if label is not None else None
    if label is not None and not 2 <= len(label) <= 120 or c is None and not label:
        raise ApiError(422, "bad_label", "Give the reason a name of 2 to 120 characters.")
    if set(flags or []) - set(FLAGS):
        raise ApiError(422, "bad_flag", "Unknown property.")
    words = None if words is None else sorted({w.strip()[:80] for w in words if w.strip()})[:40]
    for r in rows:                        # one word must always lead to one reason
        if r is c or not r.active:
            continue
        taken = {_norm(x) for x in (r.key, r.label, *(r.words or []))}
        hit = next((w for w in [label, *(words or [])] if w and _norm(w) in taken), None)
        if hit:
            raise ApiError(409, "duplicate", f"'{hit}' already leads to {r.label}.")
    if label and (_norm(label) in {_norm(x) for x in UNKNOWN | NA | BLANK}):
        raise ApiError(422, "bad_label", "A missing reason is kept as unknown. It cannot be a reason of its own.")
    if c is None:
        base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:50] or "reason"
        key, n = base, 2
        while any(r.key == key for r in rows):
            key, n = f"{base}_{n}", n + 1
        c = ReasonCode(domain=domain, key=key, label=label, words=words or [], flags=flags or [], sort=max([r.sort for r in rows], default=0) + 10)
        db.add(c); old = None
    else:
        old = {k: getattr(c, k) for k in ("label", "words", "flags", "active")}
        c.label = label or c.label
        c.words = c.words if words is None else words
        c.flags = c.flags if flags is None else sorted(set(flags))
        c.active = c.active if active is None else active
    db.flush()
    db.add(AuditLog(action="reason_changed", actor=actor, detail={"domain": domain, "id": c.id, "label": c.label, "active": c.active, "before": old, "after": {k: getattr(c, k) for k in ("label", "words", "flags", "active")}})); db.commit()
    return view(db)
