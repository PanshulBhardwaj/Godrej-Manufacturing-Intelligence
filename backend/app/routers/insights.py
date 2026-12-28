from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import OptimizationResult
from ..services import analytics as an
from ..services import backtest as bt
from ..services import quality as ql
from ..services import robustness as rb
from ..services.analytics import ApiError
from .common import AdminDep, get_filters
from .recommend import RecommendIn
from ..services.quick import remembered

router = APIRouter(prefix="/api", tags=["insights: backtest, robustness, data quality"])


class BacktestIn(BaseModel):
    dataset_id: int | None = None
    product_ids: list[int] | None = None
    window_days: int = Field(28, ge=7, le=120)
    lookback_days: int = Field(90, ge=30, le=365)
    min_history_days: int = Field(30, ge=14, le=180)
    objective: str = "cost"


@router.post("/backtests")
def run_backtest(b: BacktestIn, db: Session = Depends(get_db), actor: str = AdminDep):
    return bt.backtest(db, b.model_dump(), actor)


@router.get("/backtests")
def list_backtests(db: Session = Depends(get_db)):
    rows = db.scalars(select(OptimizationResult).order_by(OptimizationResult.created_at.desc(), OptimizationResult.id.desc()).limit(100)).all()
    return [{"id": r.id, "created_at": r.created_at.isoformat(), "dataset": r.result["dataset"]["name"], "data_type": r.result["dataset"]["data_type"],
             "windows": r.result["summary"]["windows"], "saving_pct": r.result["summary"]["saving_pct"]} for r in rows if (r.result or {}).get("kind") == "backtest"]


@router.get("/backtests/{bid}")
def get_backtest(bid: int, db: Session = Depends(get_db)):
    r = db.get(OptimizationResult, bid)
    if not r or (r.result or {}).get("kind") != "backtest":
        raise ApiError(404, "backtest_not_found", "Backtest not found.")
    return {**r.result, "id": r.id, "created_at": r.created_at.isoformat()}


@router.get("/robustness/rankings")
@remembered
def robustness_rankings(delta: float = Query(0.25, gt=0, le=0.9), trials: int = Query(1000, ge=100, le=5000), f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return rb.for_rankings(db, f, delta, trials)


class RobustSelectionIn(RecommendIn):
    delta: float = Field(0.25, gt=0, le=0.9)
    trials: int = Field(1000, ge=100, le=5000)


@router.post("/robustness/selection")
def robustness_selection(b: RobustSelectionIn, db: Session = Depends(get_db)):
    d = b.model_dump(exclude={"delta", "trials"})
    return rb.for_selection(db, d, b.delta, b.trials)


@router.get("/datasets/{dataset_id}/quality")
@remembered
def dataset_quality(dataset_id: int, db: Session = Depends(get_db)):
    return ql.dataset_quality(db, dataset_id)
