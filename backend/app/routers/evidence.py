"""Replay of past orders, verified savings and what-if comparisons."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Decision
from ..services import disrupt, replay, roi
from ..services.analytics import ApiError
from .common import AdminDep, current

router = APIRouter(prefix="/api")


class ReplayIn(BaseModel):
    dataset_id: int | None = None
    all_orders: bool = False
    objective: Literal["landed", "fastest", "quality"] = "landed"


@router.post("/replays", status_code=201, tags=["replay"])
def start_replay(b: ReplayIn, db: Session = Depends(get_db), actor: str = AdminDep):
    return replay.run(db, b.dataset_id, actor, b.all_orders, b.objective)


@router.get("/replays", tags=["replay"])
def replays(dataset_id: int | None = None, db: Session = Depends(get_db)):
    return replay.runs(db, dataset_id)


@router.get("/replays/{rid}", tags=["replay"])
def one_replay(rid: int, db: Session = Depends(get_db)):
    return replay.one(db, rid)


@router.post("/replay-example", status_code=201, tags=["replay"])
def example(dataset_id: int | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    return replay.example_orders(db, dataset_id, actor)


@router.get("/roi", tags=["savings"])
def roi_report(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    return roi.report(db, dataset_id, "workforce" in current(request).data)


class VerifyIn(BaseModel):
    baseline_cost: float = Field(ge=0, le=1e13)
    actual_cost: float = Field(ge=0, le=1e13)
    adjustments: float = Field(0, ge=-1e13, le=1e13)
    implementation_cost: float = Field(0, ge=0, le=1e13)
    period_from: date
    period_to: date
    evidence: str = Field(max_length=2000)


@router.post("/decisions/{did}/verify", tags=["savings"])
def verify(did: int, b: VerifyIn, request: Request, db: Session = Depends(get_db), actor: str = AdminDep):
    d = db.get(Decision, did)
    if d is None or (d.category == "manpower" and "workforce" not in current(request).data):
        raise ApiError(404, "not_found", "Decision does not exist.")
    return roi.verify(db, d, actor, **b.model_dump())


# ---------------- what if several things go wrong ----------------
class Case(BaseModel):
    type: Literal["plant", "line", "speed", "material_late", "material_lost", "people", "freight", "route", "transit", "cost", "rejects", "demand", "extra_shift", "rush_order"]
    plant_id: int | None = None
    line_id: int | None = None
    material_id: int | None = None
    destination_id: int | None = None
    product_id: int | None = None
    quantity: int | None = Field(None, ge=1, le=1_000_000_000)
    due_date: date | None = None
    date_from: date | None = None
    date_to: date | None = None
    percent: float | None = Field(None, ge=0, le=1000)
    days: int | None = Field(None, ge=0, le=365)


class ScenarioIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    cases: list[Case] = Field(min_length=1, max_length=8)
    allow_overtime: bool = False
    extra_days: int = Field(0, ge=0, le=60)


class CompareIn(BaseModel):
    dataset_id: int | None = None
    scenarios: list[ScenarioIn] = Field(min_length=1, max_length=4)


@router.get("/what-if/options", tags=["what-if"])
def what_if_options(dataset_id: int | None = None, db: Session = Depends(get_db)):
    return disrupt.options(db, dataset_id)


@router.post("/what-if", status_code=201, tags=["what-if"])
def what_if(b: CompareIn, db: Session = Depends(get_db), actor: str = AdminDep):
    return disrupt.compare(db, b.dataset_id, [s.model_dump() for s in b.scenarios], actor)


@router.get("/what-if", tags=["what-if"])
def earlier(dataset_id: int | None = None, db: Session = Depends(get_db)):
    return disrupt.saved(db, dataset_id)


@router.get("/what-if/{rid}", tags=["what-if"])
def one(rid: int, db: Session = Depends(get_db)):
    return disrupt.one(db, rid)


class ProposeIn(BaseModel):
    scenario: int = Field(ge=0, le=3)


@router.post("/what-if/{rid}/propose", status_code=201, tags=["what-if"])
def propose(rid: int, b: ProposeIn, db: Session = Depends(get_db), actor: str = AdminDep):
    """Puts the plan on the approvals page. No order is changed, not even when it is approved there."""
    return disrupt.propose(db, rid, b.scenario, actor)
