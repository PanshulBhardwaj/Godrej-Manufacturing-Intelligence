from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Dataset
from ..services import analytics as an
from ..services import scoring as sc
from .common import AdminDep, get_filters

router = APIRouter(prefix="/api", tags=["analytics"])


@router.get("/datasets")
def list_datasets(db: Session = Depends(get_db)):
    rows = db.scalars(select(Dataset).order_by(Dataset.created_at.desc(), Dataset.id.desc())).all()
    return [an.dataset_summary(db, d) for d in rows]


@router.get("/datasets/{dataset_id}")
def dataset(dataset_id: int, db: Session = Depends(get_db)):
    return an.dataset_summary(db, an.resolve_dataset(db, dataset_id))


@router.get("/overview")
def overview(f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return an.overview(db, f)


@router.get("/rankings")
def rankings(f: an.Filters = Depends(get_filters), compare_previous: bool = True, db: Session = Depends(get_db)):
    return an.rankings(db, f, compare_previous)


@router.get("/trends")
def trends(granularity: str = "month", f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return an.trends(db, f, granularity)


@router.get("/plants/{plant_id}/analytics")
def plant_analytics(plant_id: int, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return an.plant_detail(db, plant_id, f)


@router.get("/compare")
def compare(plant_ids: str = Query(..., description="comma separated, at least two"), f: an.Filters = Depends(get_filters),
            db: Session = Depends(get_db)):
    try:
        ids = [int(x) for x in plant_ids.split(",") if x.strip()]
    except ValueError:
        raise an.ApiError(422, "bad_plant_ids", "plant_ids must be integers.")
    return an.compare(db, ids, f)


@router.get("/products/analysis")
def products(f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return an.product_analysis(db, f)


class WeightsIn(BaseModel):
    weights: dict[str, float]


@router.get("/settings/weights")
def get_weights(db: Session = Depends(get_db)):
    return {"weights": an.get_weights(db), "defaults": sc.DEFAULT_WEIGHTS, "labels": sc.CATEGORY_LABELS}


@router.put("/settings/weights")
def put_weights(body: WeightsIn, db: Session = Depends(get_db), _=AdminDep):
    return {"weights": an.set_weights(db, body.weights)}


@router.get("/settings/methodology")
def methodology(db: Session = Depends(get_db)):
    cats = {}
    for c, mets in sc.METRICS.items():
        cats[c] = {"label": sc.CATEGORY_LABELS[c], "metrics": [
            {"key": k, "label": m[0], "unit": m[1], "weight_in_category": m[2], "band_x": m[3], "band_score": m[4],
             "requires": m[5], "definition": sc.KPI_DEFINITIONS.get(k, "")} for k, m in mets.items()]}
    return {"weights": an.get_weights(db), "categories": cats, "kpi_definitions": sc.KPI_DEFINITIONS,
            "rules": ["Scores use absolute bands, not min-max across plants.",
                      "Missing metrics are excluded and the remaining weights are re-normalised; coverage shows the share of weight with data.",
                      "Capacity utilization scores best at 70-90% and falls above it (over-load is an operational risk).",
                      "A plant needs at least 40% score coverage to be ranked."]}
