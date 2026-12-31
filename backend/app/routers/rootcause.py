"""Root cause intelligence: overview, drill-down, records, reasons, money and investigations."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AuditLog, Investigation, Machine
from ..services import analytics as an
from ..services import automation, causes, dashboard_causes as board, impact, investigate as iv, reasons
from ..services import rootcause as rc
from ..services.analytics import ApiError
from ..services.reports import safe_cells
from .common import AdminDep, current
from ..services.quick import remembered

router = APIRouter(prefix="/api", tags=["root cause"])
Dom = Literal["downtime", "delivery", "quality"]


def filters(request: Request, dataset_id: int | None = None, plant_ids: str | None = None, product_id: int | None = None, machine_id: int | None = None, line: str | None = Query(None, max_length=80), department: str | None = Query(None, max_length=80), reason_id: int | None = None, missing: bool = False,
            severity: Literal["Low", "Medium", "High", "Critical"] | None = None, date_from: date | None = None, date_to: date | None = None) -> rc.F:
    a = current(request)
    try:
        ids = tuple(int(x) for x in (plant_ids or "").split(",") if x.strip())
    except ValueError:
        raise ApiError(422, "bad_plant_ids", "plant_ids must be a comma separated list of integers.") from None
    if a.plants is not None and set(ids) - set(a.plants):
        raise ApiError(403, "not_allowed", "That plant is outside your access.")
    if date_from and date_to and date_from > date_to:
        raise ApiError(422, "bad_date_range", "date_from must not be after date_to.")
    return rc.F(dataset_id, ids, product_id, machine_id, line, department, reason_id, missing, severity, date_from, date_to, a.plants, a.data)


@router.get("/root-cause")
@remembered
def overview(f: rc.F = Depends(filters), db: Session = Depends(get_db)):
    return board.overview(db, f)


@router.get("/root-cause/options")
@remembered
def options(f: rc.F = Depends(filters), db: Session = Depends(get_db)):
    return board.options(db, f)


@router.get("/root-cause/subject/{dom}")
@remembered
def subject(dom: Dom, f: rc.F = Depends(filters), db: Session = Depends(get_db)):
    return board.subject(db, dom, f)


@router.get("/root-cause/plant/{pid}")
@remembered
def plant(pid: int, category: Literal["delivery", "operational", "quality"], f: rc.F = Depends(filters), db: Session = Depends(get_db)):
    """What Compare plants shows behind a category score."""
    if f.scope is not None and pid not in f.scope:
        raise ApiError(403, "not_allowed", "That plant is outside your access.")
    return board.behind_score(db, pid, category, f)


@router.get("/root-cause/records/{dom}")
def records(request: Request, dom: Dom, f: rc.F = Depends(filters), only: Literal["problem"] | None = None, ids: str | None = Query(None, max_length=6000), limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0), format: Literal["json", "csv"] = "json", db: Session = Depends(get_db)):
    try:
        x = [int(i) for i in ids.split(",")] if ids else None
    except ValueError:
        raise ApiError(422, "bad_ids", "ids must be numbers.") from None
    out = rc.records(db, dom, f, only=only, ids=x, limit=limit if format == "json" else 50000, offset=offset if format == "json" else 0)
    if format == "json":
        return out
    db.add(AuditLog(action="records_exported", actor=current(request).name, detail={"kind": dom, "rows": len(out["rows"])})); db.commit()
    t = an.pd.DataFrame([{**{c: r[c] for c in out["columns"]}, "why no reason": None if r["reason"] else r["reason_state"], "file": r["source"]["file"], "row in file": r["source"]["row"]} for r in out["rows"]])
    return Response(safe_cells(t).to_csv(index=False).encode("utf-8-sig"), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{dom}_records.csv"'})


@router.get("/root-cause/what-if/{dom}")
def what_if(dom: Dom, change: float = Query(-20, ge=-100, le=100), f: rc.F = Depends(filters), db: Session = Depends(get_db)):
    if not f.may(dom):
        raise ApiError(403, "not_allowed", f"Your role does not include {rc.DOMAINS[dom][0].lower()}.")
    p, _ = rc.production(db, f)
    return impact.what_if(db, f, p, {"quality": rc.load(db, "quality", f)} if dom == "quality" else {}, dom, change / 100)


# ---------- lists and money ----------
@router.get("/root-cause/reasons")
def get_reasons(db: Session = Depends(get_db)):
    return reasons.view(db)


class ReasonIn(BaseModel):
    domain: Literal["downtime", "delay", "defect"]
    id: int | None = None
    label: str | None = Field(None, max_length=120)
    words: list[str] | None = Field(None, max_length=60)
    flags: list[str] | None = None
    active: bool | None = None


@router.put("/root-cause/reasons")
def put_reason(b: ReasonIn, db: Session = Depends(get_db), actor: str = AdminDep):
    return reasons.save(db, b.domain, b.id, b.label, b.words, b.flags, b.active, actor)


class MachineIn(BaseModel):
    hours_per_day: float | None = Field(None, gt=0, le=24)


@router.put("/root-cause/machines/{mid}")
def put_machine(mid: int, b: MachineIn, db: Session = Depends(get_db), actor: str = AdminDep):
    m = db.get(Machine, mid)
    if not m:
        raise ApiError(404, "not_found", "That machine does not exist.")
    db.add(AuditLog(action="machine_changed", actor=actor, detail={"id": mid, "from": m.hours_per_day, "to": b.hours_per_day, "before": {"hours_per_day": m.hours_per_day}, "after": {"hours_per_day": b.hours_per_day}}))
    m.hours_per_day = b.hours_per_day; db.commit()
    return {"id": m.id, "machine": m.code, "hours_per_day": m.hours_per_day}


@router.get("/root-cause/assumptions")
def get_assumptions(request: Request, db: Session = Depends(get_db)):
    return impact.view(db, current(request).plants)


class AssumeIn(BaseModel):
    key: str = Field(max_length=40)
    value: float | None = None
    basis: str = Field(max_length=300)
    plant_id: int | None = None


@router.put("/root-cause/assumptions")
def put_assumption(b: AssumeIn, db: Session = Depends(get_db), actor: str = AdminDep):
    return impact.save(db, b.key, b.value, b.basis, b.plant_id, actor)


# ---------- investigations ----------
@router.get("/investigations")
def investigations(f: rc.F = Depends(filters), db: Session = Depends(get_db)):
    return iv.listing(db, f)


class OpenIn(BaseModel):
    finding: str = Field(max_length=200)
    description: str | None = Field(None, max_length=2000)
    owner: str | None = Field(None, max_length=120)
    department: str | None = Field(None, max_length=80)


@router.post("/investigations", status_code=201)
def open_investigation(b: OpenIn, f: rc.F = Depends(filters), db: Session = Depends(get_db), actor: str = AdminDep):
    """The finding is worked out again on the server. A browser cannot supply evidence."""
    x = causes.one(db, f, b.finding)
    if not x or x["domain"] not in iv.allowed(f):
        raise ApiError(409, "changed", "This finding no longer shows with these filters. Refresh the page and try again.")
    i = iv.create(db, an.resolve_dataset(db, f.dataset_id).id, x, actor, description=b.description, owner=b.owner, department=b.department)
    db.commit()
    return iv.view(db, i, f, True)


def _one(db, iid, f) -> Investigation:
    return iv.get(db, iid, f)


def _done(db, i, f):
    db.commit(); db.refresh(i)
    return iv.view(db, i, f, True)


@router.get("/investigations/{iid}")
def investigation(iid: int, f: rc.F = Depends(filters), db: Session = Depends(get_db)):
    return iv.view(db, _one(db, iid, f), f, True)


class StepIn(BaseModel):
    status: str = Field(max_length=30)
    note: str | None = Field(None, max_length=2000)
    on: date | None = None


@router.post("/investigations/{iid}/move")
def move(iid: int, b: StepIn, f: rc.F = Depends(filters), db: Session = Depends(get_db), actor: str = AdminDep):
    i = _one(db, iid, f)
    iv.move(db, i, b.status, actor, note=b.note, on=b.on)
    return _done(db, i, f)


class ChangeIn(BaseModel):
    owner: str | None = Field(None, max_length=120)
    department: str | None = Field(None, max_length=80)
    priority: Literal["high", "medium", "low"] | None = None
    note: str | None = Field(None, max_length=2000)


@router.patch("/investigations/{iid}")
def change(iid: int, b: ChangeIn, f: rc.F = Depends(filters), db: Session = Depends(get_db), actor: str = AdminDep):
    i = _one(db, iid, f)
    say = lambda: {k: getattr(i, k) for k in ("owner", "department", "priority")}
    old = say()
    for k in ("owner", "department", "priority"):
        v = getattr(b, k)
        if v is not None and v != getattr(i, k):
            iv._log(db, i, actor, "change", f"{k.capitalize()}: {getattr(i, k) or 'none'} → {v or 'none'}")
            setattr(i, k, v or None)
    if (b.note or "").strip():
        iv._log(db, i, actor, "note", b.note.strip())
    db.add(AuditLog(action="investigation_changed", actor=actor, detail={"id": i.id, "before": old, "after": say(), "note_added": bool((b.note or "").strip())}))
    return _done(db, i, f)


class CauseIn(BaseModel):
    text: str = Field(min_length=5, max_length=2000)
    level: Literal["suspected", "confirmed"]
    proof: str | None = Field(None, max_length=2000)


@router.post("/investigations/{iid}/cause")
def set_cause(iid: int, b: CauseIn, f: rc.F = Depends(filters), db: Session = Depends(get_db), actor: str = AdminDep):
    i = _one(db, iid, f)
    iv.cause(db, i, b.text, b.level, b.proof, actor)
    return _done(db, i, f)


class ActionIn(BaseModel):
    action: str = Field(min_length=10, max_length=2000)
    preventive: str | None = Field(None, max_length=2000)
    cut: float | None = Field(None, gt=0, le=1)
    target_date: date | None = None
    cost: float | None = Field(None, ge=0, le=1e12)
    risk: str | None = Field(None, max_length=1000)
    owner: str | None = Field(None, max_length=120)


@router.post("/investigations/{iid}/action")
def propose(iid: int, b: ActionIn, f: rc.F = Depends(filters), db: Session = Depends(get_db), actor: str = AdminDep):
    i = _one(db, iid, f)
    iv.propose(db, i, f, actor, **b.model_dump())
    out = _done(db, i, f)
    automation.ENGINE.wake.set()
    return out


class VerifyIn(BaseModel):
    note: str | None = Field(None, max_length=1000)


@router.post("/investigations/{iid}/verify")
def verify(iid: int, b: VerifyIn, f: rc.F = Depends(filters), db: Session = Depends(get_db), actor: str = AdminDep):
    i = _one(db, iid, f)
    iv.verify(db, i, actor, b.note)
    return _done(db, i, f)
