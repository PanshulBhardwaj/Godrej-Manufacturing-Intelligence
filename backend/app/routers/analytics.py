from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AuditLog, Dataset
from ..services import analytics as an
from ..services import scoring as sc
from ..services import access, homepage, plain, severity, whyscore
from .common import AdminDep, current, get_filters
from ..services.quick import remembered

router = APIRouter(prefix="/api", tags=["analytics"])


@router.get("/datasets")
def list_datasets(db: Session = Depends(get_db)):
    rows = db.scalars(select(Dataset).order_by(Dataset.created_at.desc(), Dataset.id.desc())).all()
    return [an.dataset_summary(db, d) for d in rows]


@router.get("/datasets/{dataset_id}")
def dataset(dataset_id: int, db: Session = Depends(get_db)):
    return an.dataset_summary(db, an.resolve_dataset(db, dataset_id))


@router.get("/overview")
@remembered
def overview(f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return an.overview(db, f)


@router.get("/score-why")
@remembered
def score_why(plant_id: int, category: str = Query(pattern="^(delivery|operational|quality|production|cost|capacity)$"), f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    """What is behind one category score of one plant, with the filters of Compare plants."""
    if f.scope is not None and plant_id not in f.scope:
        raise an.ApiError(403, "not_allowed", "You may not see this plant.")
    return whyscore.explain(db, f, plant_id, [category])


Lang = Literal["en", "hi"]


@router.get("/simple")
@remembered
def simple_home(lang: Lang = "en", f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return plain.home(db, f, lang)


@router.get("/simple/why/{plant_id}")
@remembered
def simple_why(request: Request, plant_id: int, area: Literal["delivery", "quality", "machines", "cost", "output"], lang: Lang = "en", f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    if f.scope is not None and plant_id not in f.scope:
        raise an.ApiError(403, "not_allowed", "You may not see this plant.")
    return plain.why(db, f, current(request).data, plant_id, area, lang)


@router.get("/simple/page/{key}")
@remembered
def simple_page(request: Request, key: Literal["rankings", "products", "root-cause", "demand", "manpower", "profit"], lang: Lang = "en", f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return plain.page(db, f, key, current(request).data, lang, _may(request))


def _may(request: Request):
    def ok(path: str) -> bool:
        try:
            access.check_request(current(request), "GET", f"/api/{path}")
            return True
        except an.ApiError:
            return False
    return ok


@router.get("/simple/home")
@remembered
def simple_first_page(request: Request, lang: Lang = "en", f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    """At most five key figures and five things that need someone now, from the parts this person may open."""
    who = current(request)
    return homepage.build(db, f, who.role, lang, _may(request), "workforce" in who.data)


@router.get("/simple/tile/{key}")
@remembered
def simple_tile(request: Request, key: Literal["late", "rejects", "stops", "stock", "money", "people", "power"], lang: Lang = "en", f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    """One figure of one service for the first page. Whoever may not open the service gets no figure either."""
    access.check_request(current(request), "GET", f"/api/{plain.TILES[key]}")
    return plain.tile(db, f, key, lang, _may(request))


@router.get("/rankings")
@remembered
def rankings(f: an.Filters = Depends(get_filters), compare_previous: bool = True, db: Session = Depends(get_db)):
    return an.rankings(db, f, compare_previous)


@router.get("/trends")
@remembered
def trends(granularity: str = "month", f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return an.trends(db, f, granularity)


@router.get("/plants/{plant_id}/analytics")
@remembered
def plant_analytics(plant_id: int, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return an.plant_detail(db, plant_id, f)


@router.get("/compare")
@remembered
def compare(plant_ids: str = Query(..., description="comma separated, at least two"), f: an.Filters = Depends(get_filters),
            db: Session = Depends(get_db)):
    try:
        ids = [int(x) for x in plant_ids.split(",") if x.strip()]
    except ValueError:
        raise an.ApiError(422, "bad_plant_ids", "plant_ids must be integers.")
    return an.compare(db, ids, f)


@router.get("/products/analysis")
@remembered
def products(f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return an.product_analysis(db, f)


class WeightsIn(BaseModel):
    weights: dict[str, float]


@router.get("/settings/weights")
def get_weights(db: Session = Depends(get_db)):
    return {"weights": an.get_weights(db), "defaults": sc.DEFAULT_WEIGHTS, "labels": sc.CATEGORY_LABELS}


@router.put("/settings/weights")
def put_weights(body: WeightsIn, db: Session = Depends(get_db), actor: str = AdminDep):
    old = an.get_weights(db)
    new = an.set_weights(db, body.weights)
    db.add(AuditLog(action="weights_changed", detail={"before": old, "after": new}, actor=actor)); db.commit()
    return {"weights": new}


class RulesIn(BaseModel):
    min_coverage: float | None = Field(None, ge=0.5, le=1)
    aging_after: int | None = Field(None, ge=0, le=364)
    stale_after: int | None = Field(None, ge=1, le=365)


class SeverityIn(BaseModel):
    levels: dict[str, str] = Field(max_length=50)


@router.get("/settings/severity")
def get_severity(db: Session = Depends(get_db)):
    """How serious each kind of alert is."""
    return severity.report(db)


@router.put("/settings/severity")
def put_severity(body: SeverityIn, db: Session = Depends(get_db), actor: str = AdminDep):
    old = severity.levels(db)
    out = severity.save(db, body.levels)
    db.add(AuditLog(action="severity_changed", detail={"before": old, "after": severity.levels(db)}, actor=actor)); db.commit()
    return out


@router.get("/settings/rules")
def get_rules(db: Session = Depends(get_db)):
    return {"rules": an.get_rules(db), "defaults": {"min_coverage": sc.MIN_COVERAGE, **an.fr.DEFAULT}}


@router.put("/settings/rules")
def put_rules(body: RulesIn, db: Session = Depends(get_db), actor: str = AdminDep):
    old = an.get_rules(db)
    new = an.set_rules(db, body.min_coverage, body.aging_after, body.stale_after)
    db.add(AuditLog(action="data_rules_changed", detail={"before": old, "after": new}, actor=actor)); db.commit()
    return {"rules": new}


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
                      f"A plant needs data for at least {an.get_min_coverage(db) * 100:.0f}% of the scoring weight. Below that it gets no score and no rank, because a score from a few measures could make it look better or worse than it is.",
                      f"Data older than {an.fr.limits(db)['stale_after']} days counts as stale on every page."], "version": sc.VERSION}
