from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Recommendation
from ..services import recommend as rc
from ..services import reports as rp
from ..services.analytics import ApiError
from .common import AdminDep

router = APIRouter(prefix="/api", tags=["phase 2: plant selection"])


class RecommendIn(BaseModel):
    dataset_id: int | None = None
    product_id: int
    quantity: float = Field(gt=0, le=1e10)
    start_date: date | None = None
    deadline: date | None = None
    min_acceptance_pct: float | None = Field(None, gt=0, le=100)
    objective: str = "balanced"
    weights: dict[str, float] | None = None
    history_from: date | None = None
    history_to: date | None = None


@router.get("/recommendations/config")
def rec_config():
    return rc.config()


@router.post("/recommendations")
def create_recommendation(b: RecommendIn, db: Session = Depends(get_db), actor: str = AdminDep):
    if b.weights:
        bad = [k for k in b.weights if k not in rc.CRITERIA]
        if bad or any(v < 0 for v in b.weights.values()):
            raise ApiError(422, "bad_weights", f"Weights must be non-negative and keyed by {list(rc.CRITERIA)}.")
    rc.not_past(db, b.start_date, b.deadline)
    return rc.recommend(db, b.model_dump(), actor)


@router.get("/recommendations")
def list_recommendations(db: Session = Depends(get_db)):
    rows = db.scalars(select(Recommendation).order_by(Recommendation.created_at.desc(), Recommendation.id.desc()).limit(50)).all()
    out = []
    for r in rows:
        res = r.result or {}
        top = res.get("recommended")
        out.append({"id": r.id, "created_at": r.created_at.isoformat(), "dataset": (res.get("dataset") or {}).get("name"),
                    "data_type": (res.get("dataset") or {}).get("data_type"), "product": (res.get("product") or {}).get("name"),
                    "quantity": (r.request or {}).get("quantity"), "objective": (r.request or {}).get("objective_label"),
                    "deadline": (r.request or {}).get("deadline"), "recommended": top["plant"] if top else None})
    return out


@router.get("/recommendations/{rid}")
def get_recommendation(rid: int, db: Session = Depends(get_db)):
    r = db.get(Recommendation, rid)
    if not r:
        raise ApiError(404, "recommendation_not_found", "Recommendation not found.")
    return {**(r.result or {}), "id": r.id, "created_at": r.created_at.isoformat()}


@router.get("/export/recommendation/{rid}")
def export_recommendation(rid: int, format: str = Query("xlsx", pattern="^(csv|xlsx)$"), db: Session = Depends(get_db)):
    r = db.get(Recommendation, rid)
    if not r:
        raise ApiError(404, "recommendation_not_found", "Recommendation not found.")
    res = r.result
    req = res["request"]
    rows = []
    for p in res["ranking"]:
        rows.append({"Rank": p["rank"], "Plant": p["plant"], "Suitability score (0-100)": _r(p["suitability"]["score"]), "Score coverage %": _r(p["suitability"]["coverage"] * 100, 0),
                     "Est. unit cost (INR)": _r(p["est_unit_cost"], 2), "Est. total cost (INR)": _r(p["est_total_cost"], 0),
                     "Free capacity / day (units)": _r(p["free_daily_capacity"], 0), "Max units by deadline": _r(p["max_units_by_deadline"], 0),
                     "Working days needed": p["working_days_needed"], "Expected completion": p["expected_completion"], "Meets deadline": p["meets_deadline"],
                     "Acceptance %": _r(p["acceptance_rate"] * 100, 2) if p["acceptance_rate"] is not None else None,
                     "On-time delivery %": _r(p["on_time_delivery"] * 100, 1) if p["on_time_delivery"] is not None else None,
                     "Overall plant rank (Phase 1)": p["overall_plant_rank"], "Advantages": " | ".join(p["advantages"]), "Limitations": " | ".join(p["limitations"]),
                     "Reasons": " | ".join(p["reasons"])})
    table = rp.pd.DataFrame(rows)
    exc = rp.pd.DataFrame([{"Plant": e["plant"], "Stage": e["stage"], "Reason": " | ".join(e["reasons"])} for e in res["excluded"]])
    payload = {"dataset": res["dataset"], "period": {"date_from": req["history_from"], "date_to": req["history_to"]},
               "filters": {"product": res["product"]["name"], "quantity": req["quantity"], "objective": req["objective_label"],
                           "deadline": req["deadline"], "min_acceptance_pct": req["min_acceptance_pct"]}}
    title = f"Product-specific plant ranking - {res['product']['name']}"
    if format == "csv":
        data = rp.to_csv(title, payload, table)
        mime = "text/csv"
    else:
        w = rp.pd.DataFrame([{"Criterion": rc.CRITERIA[k][0], "Weight": v} for k, v in req["weights"].items()])
        a = rp.pd.DataFrame({"Assumption": res["assumptions"] + [res["disclaimer"]]})
        data = rp.to_xlsx(title, payload, {"Ranking": table, "Not eligible or feasible": exc, "Objective weights": w, "Assumptions": a})
        mime = rp.XLSX_MIME
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="plant_selection_{rid}.{format}"'})


def _r(v, n=1):
    return None if v is None else round(float(v), n)
