"""Demand, stock, suppliers, sustainability, company profit, investments, and imports of business data with versions."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AuditLog, DataCorrection, OptimizationResult
from ..services import analytics as an
from ..services import automation, bizdata, eventdata, demand, green, invest, manpower, maximise
from ..services.analytics import ApiError
from ..services.reports import safe_cells
from .common import AdminDep, current, get_filters
from .data import _get_upload, _load
from ..services.quick import remembered

router = APIRouter(prefix="/api")


# ---------- demand, stock, suppliers ----------
@router.get("/demand", tags=["demand and stock"])
@remembered
def get_demand(dataset_id: int | None = None, db: Session = Depends(get_db)):
    return demand.demand(db, dataset_id)


@router.get("/stock", tags=["demand and stock"])
@remembered
def get_stock(dataset_id: int | None = None, service: float = 0.95, review_days: int = 14, db: Session = Depends(get_db)):
    return demand.stock(db, dataset_id, service, review_days)


@router.get("/suppliers", tags=["demand and stock"])
@remembered
def get_suppliers(dataset_id: int | None = None, db: Session = Depends(get_db)):
    return demand.suppliers(db, dataset_id)


# ---------- manpower ----------
def _ids(v: str | None, whole=True):
    try:
        return None if not v else [int(x) if whole else x for x in v.split(",") if x.strip()]
    except ValueError:
        raise ApiError(422, "bad_filter", "Choose plants from the list.") from None


@router.get("/manpower", tags=["manpower"])
@remembered
def get_manpower(request: Request, dataset_id: int | None = None, plant_ids: str | None = None, states: str | None = None, departments: str | None = None, categories: str | None = None, date_from: date | None = None, date_to: date | None = None, db: Session = Depends(get_db)):
    """Group totals. Very small groups are shown on their own only to people who may see detailed payroll."""
    a = current(request)
    if a.plants is not None and set(_ids(plant_ids) or []) - set(a.plants):
        raise ApiError(403, "not_allowed", "That plant is outside your access.")
    return manpower.overview(db, dataset_id, scope=a.plants, detailed="payroll" in a.data, profit="profit" in a.data, plants=_ids(plant_ids), states=_ids(states, False), departments_=_ids(departments, False), categories_=_ids(categories, False), start=date_from, end=date_to)


@router.get("/manpower/findings", tags=["manpower"])
@remembered
def manpower_findings(dataset_id: int | None = None, db: Session = Depends(get_db)):
    ds = an.resolve_dataset(db, dataset_id)
    return {"opportunities": manpower.opportunities(db, ds.id), "irregular": manpower.anomalies(db, ds.id)}


@router.get("/manpower/what-if", tags=["manpower"])
def manpower_what_if(dataset_id: int | None = None, overtime_pct: float = Query(-10, ge=-100, le=100), db: Session = Depends(get_db)):
    """A simulation on a copy of the figures. Nothing is changed."""
    return manpower.without_overtime(db, an.resolve_dataset(db, dataset_id).id, overtime_pct / 100)


@router.get("/manpower/records", tags=["manpower"])
def manpower_records(request: Request, dataset_id: int | None = None, month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"), limit: int = Query(300, ge=1, le=2000), db: Session = Depends(get_db)):
    """The stored monthly rows. Every look is written to the audit log."""
    a, ds = current(request), an.resolve_dataset(db, dataset_id)
    d = manpower.load(db, ds.id, scope=a.plants)
    if month:
        d = d[d.m.astype(str) == month]
    db.add(AuditLog(action="payroll_viewed", detail={"dataset_id": ds.id, "month": month, "rows": min(limit, len(d))}, actor=a.name)); db.commit()
    d = d.sort_values(["m", "plant", "department", "category"], ascending=[False, True, True, True])
    cats = [c for c in manpower.categories(manpower.setup(db)) if c["key"] in d and d[c["key"]].notna().any()]
    return an._clean({"rows": len(d), "categories": cats, "items": [{"month": str(r["m"]), **{k: r[k] for k in ("plant", "state", "department", "category", "headcount", "hours", "overtime_hours", "total", "inside", *(c["key"] for c in cats))}} for r in d.head(limit).to_dict("records")]})


class ManpowerSetup(BaseModel):
    custom: list[dict] | None = None
    not_counted: list[str] | None = None
    invoice_covers_all: bool | None = None
    min_group: int | None = None
    in_cost: list[str] | None = None


@router.put("/manpower/setup", tags=["manpower"])
def put_manpower_setup(b: ManpowerSetup, db: Session = Depends(get_db), actor: str = AdminDep):
    old, new = manpower.setup(db), b.model_dump(exclude_none=True)
    out = manpower.set_setup(db, new)
    db.add(AuditLog(action="manpower_setup", detail={**new, "before": old, "after": out}, actor=actor)); db.commit()
    return out


# ---------- sustainability ----------
@router.get("/sustainability", tags=["sustainability"])
@remembered
def sustainability(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    return green.overview(db, dataset_id, current(request).plants)


@router.put("/sustainability/factors", tags=["sustainability"])
def put_factors(b: dict[str, dict], db: Session = Depends(get_db), actor: str = AdminDep):
    say = lambda: {k: {"value": x["value"], "source": x["source"]} for k, x in green.factors(db).items() if k in b}
    old, out = say(), green.set_factors(db, b)
    db.add(AuditLog(action="emission_factors", detail={**b, "before": old, "after": say()}, actor=actor)); db.commit()
    return out


class ModeIn(BaseModel):
    mode: Literal["profit", "sustainable"]
    carbon_price: float = Field(ge=0, le=1e6)


@router.put("/sustainability/mode", tags=["sustainability"])
def put_mode(b: ModeIn, db: Session = Depends(get_db), actor: str = AdminDep):
    old, out = green.mode(db), green.set_mode(db, b.mode, b.carbon_price)
    db.add(AuditLog(action="decision_mode", detail={**out, "before": old, "after": out}, actor=actor)); db.commit()
    return out


# ---------- company profit ----------
class MaximiseIn(BaseModel):
    growth: float = Field(0, ge=0, le=2)
    service: float = Field(1, ge=0, le=1)
    share: float | None = Field(None, ge=0.2, le=1)
    closed: list[int] = []
    use_forecast: bool = False
    min_on_time: float = Field(0, ge=0, le=1)
    months: int = Field(12, ge=1, le=60)


def _keep(db, res: dict, req: dict, actor: str) -> dict:
    r = OptimizationResult(dataset_id=(res.get("dataset") or {}).get("id"), request=req, result=res)
    db.add(r); db.flush(); db.add(AuditLog(action=res["kind"], detail={"id": r.id}, actor=actor)); db.commit()
    return {**res, "id": r.id, "created_at": r.created_at.isoformat()}


def _list(db, kind: str, head) -> list[dict]:
    return [{"id": r.id, "created_at": r.created_at.isoformat(), **head(r.result)} for r in db.scalars(select(OptimizationResult).order_by(OptimizationResult.id.desc()).limit(300)) if (r.result or {}).get("kind") == kind][:30]


def _one(db, kind: str, i: int) -> dict:
    r = db.get(OptimizationResult, i)
    if not r or (r.result or {}).get("kind") != kind:
        raise ApiError(404, "not_found", "That result does not exist.")
    return {**r.result, "id": r.id, "created_at": r.created_at.isoformat()}


@router.post("/maximise", tags=["company profit"])
def run_maximise(b: MaximiseIn, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db), actor: str = AdminDep):
    return _keep(db, maximise.run(db, f, **b.model_dump()), b.model_dump(), actor)


@router.get("/maximise", tags=["company profit"])
def list_maximise(db: Session = Depends(get_db)):
    return _list(db, "maximise", lambda r: {"gain": r["gain"], "settings": r["settings"], "dataset": r["dataset"]["name"]})


@router.get("/maximise/{rid}", tags=["company profit"])
def get_maximise(rid: int, db: Session = Depends(get_db)):
    return _one(db, "maximise", rid)


# ---------- investments ----------
Money = Field(0, ge=0, le=1e13)


class OptionIn(BaseModel):
    name: str = Field(min_length=2, max_length=120, pattern=r"\S")
    type: Literal["capacity", "new_plant", "automation", "outsource", "energy", "other"]
    capex: float = Field(gt=0, le=1e13)
    units: float = Field(0, ge=0, le=1e12)
    per_unit: float = Field(0, ge=-1e6, le=1e6)
    saving: float = Field(0, ge=-1e13, le=1e13)
    running: float = Money
    working_capital: float = Money
    resale: float = Money
    ramp: list[float] = Field([1.0], min_length=1, max_length=10)
    co2_kg_year: float | None = Field(None, ge=-1e12, le=1e12)


class InvestIn(BaseModel):
    title: str = Field("Comparison", max_length=120)
    options: list[OptionIn] = Field(min_length=1, max_length=10)
    years: int = Field(10, ge=1, le=40)
    rate: float = Field(0.12, ge=0, le=1)
    tax: float = Field(0.25, ge=0, le=0.6)
    growth: float = Field(0, ge=-0.5, le=0.5)
    inflation: float = Field(0.05, ge=0, le=0.5)
    budget: float | None = Field(None, gt=0, le=1e14)


@router.get("/investments-start", tags=["investments"])
@remembered
def invest_start(f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return invest.starting_points(db, f)


@router.post("/investments", tags=["investments"])
def run_invest(b: InvestIn, dataset_id: int | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    if any(not 0 <= r <= 1.5 for o in b.options for r in o.ramp):
        raise ApiError(422, "bad_ramp", "The share reached each year must be between 0 and 150%.")
    ds = an.resolve_dataset(db, dataset_id)
    d = b.model_dump()
    res = invest.evaluate(d["options"], {k: d[k] for k in ("years", "rate", "tax", "growth", "inflation", "budget")})
    return _keep(db, {**res, "title": b.title, "dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}}, d, actor)


@router.get("/investments", tags=["investments"])
def list_invest(db: Session = Depends(get_db)):
    return _list(db, "investment", lambda r: {"title": r["title"], "headline": r["headline"]})


@router.get("/investments/{rid}", tags=["investments"])
def get_invest(rid: int, db: Session = Depends(get_db)):
    return _one(db, "investment", rid)


# ---------- business data ----------
class MapIn(BaseModel):
    mapping: dict[str, str]
    dataset_id: int
    sheet: str | None = None
    approved: list[str] = []
    edits: list["EditIn"] = Field([], max_length=2000)


class EditIn(BaseModel):
    row: int = Field(ge=2)
    field: str = Field(max_length=60)
    value: str | None = Field(None, max_length=1000)


MapIn.model_rebuild()


@router.get("/business-data/kinds", tags=["data management"])
def kinds(dataset_id: int | None = None, db: Session = Depends(get_db)):
    ds = an.resolve_dataset(db, dataset_id)
    return {k: {**v, "fields": [{"key": f, "label": m["label"], "required": m["required"], "type": m["type"], "help": m.get("help"), "example": m.get("example")} for f, m in bizdata.fields_of(db, k).items()], "rules": eventdata.RULES.get(k), "group": "reasons" if k in eventdata.KINDS else "business"} for k, v in bizdata.available(db, ds.id).items()}


@router.get("/business-data/template/{kind}", tags=["data management"])
def biz_template(kind: str, format: Literal["xlsx", "csv"] = "xlsx", db: Session = Depends(get_db)):
    body, media, name = bizdata.template(db, kind, format)
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/business-data/detect/{uid}", tags=["data management"])
def biz_detect(uid: int, db: Session = Depends(get_db)):
    return bizdata.detect(db, _load(_get_upload(db, uid))[0])


@router.get("/business-data/history", tags=["data management"])
def biz_history(dataset_id: int | None = None, db: Session = Depends(get_db)):
    return bizdata.history(db, an.resolve_dataset(db, dataset_id).id)


@router.get("/business-data/{kind}/{uid}", tags=["data management"])
def biz_preview(request: Request, kind: str, uid: int, sheet: str | None = None, db: Session = Depends(get_db)):
    up = _get_upload(db, uid)
    df, sheets = _load(up, sheet)
    if kind == "workforce" and bizdata.personal_columns(df):        # names or bank details were uploaded: do not keep them
        from pathlib import Path
        Path(up.stored_path).unlink(missing_ok=True)
        up.status = "refused"; db.add(AuditLog(action="personal_data_refused", detail={"upload_id": uid, "column": bizdata.personal_columns(df)[0][:80]}, actor=current(request).name)); db.commit()
        raise ApiError(422, "personal_data", f"This file is about single people (column '{bizdata.personal_columns(df)[0]}'), so it was deleted from the server. Add the amounts up per plant, department and employee category first, and leave out names and employee numbers.")
    head = df.head(8).astype(object).where(df.head(8).notna(), None)
    return {"upload_id": uid, "file_name": up.file_name, "sheets": sheets, "sheet": df.attrs.get("sheet") or sheet or up.sheet_name, "rows": len(df), "columns": [str(c) for c in df.columns], "preview": [[None if v is None else str(v) for v in r] for r in head.values.tolist()], "notes": df.attrs.get("notes", []), "remembered": bizdata.remembered(db, kind, df.columns), "suggestions": bizdata.suggest(kind, df, bizdata.fields_of(db, kind))}


@router.post("/business-data/{kind}/{uid}/check", tags=["data management"])
def biz_check(kind: str, uid: int, b: MapIn, db: Session = Depends(get_db)):
    ds = an.resolve_dataset(db, b.dataset_id)
    return bizdata.public(bizdata.check(db, kind, _load(_get_upload(db, uid), b.sheet)[0], b.mapping, ds.id, [e.model_dump() for e in b.edits], b.approved))


@router.post("/business-data/{kind}/{uid}/report", tags=["data management"])
def biz_report(kind: str, uid: int, b: MapIn, db: Session = Depends(get_db)):
    """Every refused row and every warning as a file: row, field, problem, what to do."""
    ds = an.resolve_dataset(db, b.dataset_id)
    v = bizdata.check(db, kind, _load(_get_upload(db, uid), b.sheet)[0], b.mapping, ds.id, [e.model_dump() for e in b.edits], b.approved)
    t = bizdata.report(v, {k: m["label"] for k, m in bizdata.fields_of(db, kind).items()})
    return Response(safe_cells(t).to_csv(index=False).encode("utf-8-sig"), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="problems_{kind}_{uid}.csv"'})


@router.post("/business-data/{kind}/{uid}/import", tags=["data management"])
def biz_import(kind: str, uid: int, b: MapIn, db: Session = Depends(get_db), actor: str = AdminDep):
    up = _get_upload(db, uid)
    return bizdata.import_rows(db, up, kind, _load(up, b.sheet)[0], b.mapping, b.dataset_id, b.approved, actor, [e.model_dump() for e in b.edits])


@router.get("/datasets/{did}/versions", tags=["data management"])
def versions(did: int, db: Session = Depends(get_db)):
    an.resolve_dataset(db, did)
    return bizdata.versions(db, did)


class UndoIn(BaseModel):
    reason: str = Field(max_length=500)


@router.post("/versions/{vid}/undo", tags=["data management"])
def undo(vid: int, b: UndoIn, db: Session = Depends(get_db), actor: str = AdminDep):
    out = bizdata.undo(db, vid, b.reason, actor)
    automation.ENGINE.wake.set()
    return out


@router.get("/uploads/{uid}/corrections", tags=["data management"])
def corrections(uid: int, limit: int = Query(200, ge=1, le=2000), db: Session = Depends(get_db)):
    _get_upload(db, uid)
    return [{k: getattr(c, k) for k in ("row", "field", "original", "corrected", "rule", "approved_by")} for c in db.scalars(select(DataCorrection).where(DataCorrection.upload_id == uid).order_by(DataCorrection.id).limit(limit))]
