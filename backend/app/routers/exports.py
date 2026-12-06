from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..services import analytics as an
from ..services import reports as rp
from ..services import scoring as sc
from .common import get_filters

router = APIRouter(prefix="/api/export", tags=["exports"])
FMT = Query("xlsx", pattern="^(csv|xlsx)$")


def _resp(data: bytes, fmt: str, name: str):
    mime = rp.XLSX_MIME if fmt == "xlsx" else "text/csv"
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}.{fmt}"'})


def _build(title, payload, table, fmt, extra=None):
    w = payload.get("weights")
    if fmt == "csv":
        return rp.to_csv(title, payload, table, w)
    return rp.to_xlsx(title, payload, {"Data": table, **(extra or {})}, w)


@router.get("/rankings")
def export_rankings(format: str = FMT, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    r = an.rankings(db, f, True)
    if r.get("empty"):
        raise an.ApiError(404, "no_data", r["message"])
    t = rp.ranking_table(r["plants"])
    return _resp(_build("Plant performance ranking", r, t, format), format, "plant_rankings")


@router.get("/comparison")
def export_comparison(plant_ids: str, format: str = FMT, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    ids = [int(x) for x in plant_ids.split(",") if x.strip()]
    r = an.compare(db, ids, f)
    if r.get("empty") or not r["plants"]:
        raise an.ApiError(404, "no_data", "No data for the selected plants.")
    t = rp.ranking_table(r["plants"])
    return _resp(_build("Plant comparison", r, t, format), format, "plant_comparison")


@router.get("/plant/{plant_id}")
def export_plant(plant_id: int, format: str = FMT, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    d = an.plant_detail(db, plant_id, f)
    res = d.get("result")
    if not res:
        raise an.ApiError(404, "no_data", "No data for this plant in the selected period.")
    payload = {"dataset": d["dataset"], "filters": f.describe(), "weights": an.get_weights(db), "period": None}
    rows = []
    for c, v in res["categories"].items():
        for m in v["metrics"]:
            rows.append({"Category": v["label"], "Category weight %": v["weight"], "Metric": m["label"], "Value": m["value"], "Metric score": round(m["score"], 1)})
        for m in v["missing"]:
            rows.append({"Category": v["label"], "Category weight %": v["weight"], "Metric": m["label"], "Value": "not available", "Metric score": None})
    t = rp.pd.DataFrame(rows)
    hist = rp.pd.DataFrame(d["history"]).rename(columns={"period": "Month", "score": "Score", "rank": "Rank", "of": "Plants ranked"})
    title = f"Plant report - {d['plant']['name']} (overall {res['overall_score']:.1f}/100, rank {res['rank']})" if res["overall_score"] is not None else f"Plant report - {d['plant']['name']}"
    return _resp(_build(title, payload, t, format, {"Monthly history": hist}), format, f"plant_{d['plant']['code']}")
