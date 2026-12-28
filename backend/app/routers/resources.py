"""Set-up data and the production schedule."""
from datetime import date

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import analytics as an
from ..services import readiness, resources as rs, timetable
from ..services.analytics import ApiError
from .common import AdminDep, current

router = APIRouter(prefix="/api")


def _ds(db, k, dataset_id):
    return an.resolve_dataset(db, dataset_id).id if rs.kind(k).dataset else None


@router.get("/setup", tags=["set-up"])
def setup(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    return {**readiness.report(db, dataset_id, current(request).plants), "rules": rs.rules(db), "lists": rs.describe()}


@router.get("/setup-history", tags=["set-up"])
def history(request: Request, limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db)):
    return rs.history(db, limit, current(request).data)


class RulesIn(BaseModel):
    minimum: str | None = None
    changeover_minutes: float | None = Field(None, ge=0, le=10_000)
    clear_changeover: bool = False


@router.put("/setup-rules", tags=["set-up"])
def rules(b: RulesIn, db: Session = Depends(get_db), actor: str = AdminDep):
    return rs.set_rules(db, actor, b.minimum, b.changeover_minutes, b.clear_changeover)


@router.post("/setup-example", tags=["set-up"])
def add_example(dataset_id: int | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    return readiness.example(db, dataset_id, actor)


@router.delete("/setup-example", tags=["set-up"])
def remove_example(dataset_id: int | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    return readiness.remove_example(db, dataset_id, actor)


@router.get("/setup/{k}", tags=["set-up"])
def rows(k: str, request: Request, dataset_id: int | None = None, plant_id: int | None = None, db: Session = Depends(get_db)):
    a = current(request)
    return rs.rows(db, k, _ds(db, k, dataset_id), a.plants, plant_id, a.data)


@router.get("/setup/{k}/template", tags=["set-up"])
def template(k: str, format: str = Query("xlsx", pattern="^(csv|xlsx)$")):
    return Response(rs.template(k, format == "xlsx"), media_type="text/csv" if format == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{k}-template.{format}"'})


@router.post("/setup/{k}", status_code=201, tags=["set-up"])
def add(k: str, b: dict, dataset_id: int | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    return rs.view(rs.kind(k), rs.save(db, k, b, actor, _ds(db, k, dataset_id)), rs.Names(db))


@router.post("/setup/{k}/file", tags=["set-up"])
async def file(k: str, dataset_id: int | None = None, save: bool = Form(False), file: UploadFile = File(...), db: Session = Depends(get_db), actor: str = AdminDep):
    """save=false only checks. Both read the same file with the same rules."""
    data, ds = await file.read(rs.MAX_BYTES + 1), _ds(db, k, dataset_id)
    if save:
        return rs.import_file(db, k, file.filename or "", data, ds, actor)
    out = rs.check_file(db, k, file.filename or "", data, ds); out.pop("_rows")
    return out


@router.put("/setup/{k}/{rid}", tags=["set-up"])
def change(k: str, rid: int, b: dict, dataset_id: int | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    return rs.view(rs.kind(k), rs.save(db, k, b, actor, _ds(db, k, dataset_id), rid), rs.Names(db))


@router.delete("/setup/{k}/{rid}", status_code=204, tags=["set-up"])
def off(k: str, rid: int, dataset_id: int | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    rs.switch_off(db, k, rid, actor, _ds(db, k, dataset_id))


# ---------------- schedule ----------------
@router.get("/schedule", tags=["schedule"])
def schedule(request: Request, dataset_id: int | None = None, plant_id: int | None = None, start: date | None = None, days: int = Query(7, ge=1, le=31), db: Session = Depends(get_db)):
    a = current(request)
    if a.plants is not None and plant_id and plant_id not in a.plants:
        raise ApiError(403, "not_allowed", "That plant is outside your access.")
    return timetable.board(db, dataset_id, plant_id, start, days, a.plants)


@router.get("/schedule/conflicts", tags=["schedule"])
def conflicts(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    return timetable.conflicts(db, dataset_id, current(request).plants)


@router.get("/materials", tags=["schedule"])
def materials(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    a = current(request)
    return timetable.materials(db, dataset_id, a.plants, "cost" in a.data)
