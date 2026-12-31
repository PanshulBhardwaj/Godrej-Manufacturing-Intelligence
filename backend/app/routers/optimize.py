from datetime import date

import pandas as pd
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import OptimizationResult
from ..services import optimize as op
from ..services import recommend as rc
from ..services import reports as rp
from ..services.analytics import ApiError
from .common import AdminDep

router = APIRouter(prefix="/api", tags=["phase 3: production optimization"])


class OptimizeIn(BaseModel):
    dataset_id: int | None = None
    product_id: int
    quantity: float = Field(gt=0, le=1e10)
    inventory_on_hand: float = Field(0, ge=0, le=1e10)
    start_date: date | None = None
    deadline: date | None = None
    horizon_days: int = Field(90, ge=1, le=730)
    min_acceptance_pct: float | None = Field(None, gt=0, le=100)
    min_batch_units: float | None = Field(None, ge=0, le=1e9)
    objective: str = "cost"
    history_from: date | None = None
    history_to: date | None = None


class OutageItem(BaseModel):
    plant_id: int
    start_date: date
    end_date: date
    remaining_output_pct: float = Field(0, ge=0, le=100)


class OutageScenarioIn(OptimizeIn):
    outages: list[OutageItem] = Field(min_length=1, max_length=5)


@router.post("/scenarios/outage")
def outage(b: OutageScenarioIn, db: Session = Depends(get_db), actor: str = AdminDep):
    from ..services import scenarios as sc
    rc.not_past(db, b.start_date, b.deadline)
    data = b.model_dump()
    return sc.outage_scenario(db, data, actor)


@router.get("/scenarios")
def list_scenarios(db: Session = Depends(get_db)):
    rows = db.scalars(select(OptimizationResult).order_by(OptimizationResult.created_at.desc(), OptimizationResult.id.desc()).limit(100)).all()
    return [{"id": r.id, "created_at": r.created_at.isoformat(), "product": r.result["product"]["name"], "quantity": r.request.get("quantity"),
             "outages": [f"{o['plant']} {o['start_date']}→{o['end_date']}" for o in r.result.get("outages", [])], "verdict": r.result.get("verdict"),
             "tone": r.result.get("tone"), "data_type": r.result["dataset"]["data_type"]} for r in rows if (r.result or {}).get("kind") == "outage_scenario"]


@router.get("/scenarios/{sid}")
def get_scenario(sid: int, db: Session = Depends(get_db)):
    r = db.get(OptimizationResult, sid)
    if not r or (r.result or {}).get("kind") != "outage_scenario":
        raise ApiError(404, "scenario_not_found", "Scenario not found.")
    return {**r.result, "id": r.id, "created_at": r.created_at.isoformat()}


@router.get("/optimizations/config")
def opt_config():
    return op.config()


@router.post("/optimizations")
def run_optimization(b: OptimizeIn, db: Session = Depends(get_db), actor: str = AdminDep):
    rc.not_past(db, b.start_date, b.deadline)
    return op.optimize(db, b.model_dump(), actor)


@router.get("/optimizations")
def list_optimizations(db: Session = Depends(get_db)):
    rows = db.scalars(select(OptimizationResult).order_by(OptimizationResult.created_at.desc(), OptimizationResult.id.desc()).limit(50)).all()
    out = []
    for r in rows:
        res, rq = r.result or {}, r.request or {}
        if res.get("kind"):
            continue
        plan = res.get("plan") or {}
        out.append({"id": r.id, "created_at": r.created_at.isoformat(), "product": (res.get("product") or {}).get("name"), "quantity": rq.get("quantity"),
                    "objective": rq.get("objective_label"), "status": res.get("status"), "data_type": (res.get("dataset") or {}).get("data_type"),
                    "total_cost": plan.get("total_cost"), "plants": [f"{a['plant'].split()[0]} {a['quantity']:,.0f}" for a in res.get("allocation", []) if a["quantity"] > 0]})
    return out


@router.get("/optimizations/{oid}")
def get_optimization(oid: int, db: Session = Depends(get_db)):
    r = db.get(OptimizationResult, oid)
    if not r:
        raise ApiError(404, "optimization_not_found", "Optimization result not found.")
    return {**(r.result or {}), "id": r.id, "created_at": r.created_at.isoformat()}


@router.get("/export/optimization/{oid}")
def export_optimization(oid: int, format: str = Query("xlsx", pattern="^(csv|xlsx)$"), db: Session = Depends(get_db)):
    r = db.get(OptimizationResult, oid)
    if not r or (r.result or {}).get("kind"):
        raise ApiError(404, "optimization_not_found", "Optimization result not found.")
    res, rq = r.result, r.result["request"]
    alloc = pd.DataFrame([{"Plant": a["plant"], "Units allocated": a["quantity"], "Share %": round(a["share"] * 100, 1), "Est. unit cost (INR)": round(a["unit_cost"], 2),
                           "Est. cost (INR)": round(a["cost"], 0), "Working days": a["working_days"], "Completion": a["completion"],
                           "Capacity limit before deadline": round(a["capacity_limit"]), "Utilization before %": None if a["utilization_before"] is None else round(a["utilization_before"] * 100, 1),
                           "Utilization after %": None if a["utilization_after"] is None else round(a["utilization_after"] * 100, 1)} for a in res.get("allocation", [])])
    alts = pd.DataFrame([{"Plan": a["label"], "Feasible": a["feasible"], "Total cost (INR)": a["metrics"] and round(a["metrics"]["total_cost"]), "Working days": a["metrics"] and a["metrics"]["working_days"],
                          "Completion": a["metrics"] and a["metrics"]["completion"], "Expected acceptance %": a["metrics"] and a["metrics"]["expected_acceptance"] and round(a["metrics"]["expected_acceptance"] * 100, 2),
                          "Plants used": a["metrics"] and a["metrics"]["plants_used"], "Chosen": a["chosen"]} for a in res.get("alternatives", [])])
    payload = {"dataset": res["dataset"], "period": {"date_from": rq["history_from"], "date_to": rq["history_to"]},
               "filters": {"product": res["product"]["name"], "quantity": rq["quantity"], "net_quantity": rq["net_quantity"], "objective": rq["objective_label"],
                           "deadline": rq["deadline"], "status": res["status"]}}
    title = f"Production allocation - {res['product']['name']}"
    if format == "csv":
        return Response(rp.to_csv(title, payload, alloc), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="allocation_{oid}.csv"'})
    sheets = {"Allocation": alloc, "Alternatives": alts, "Constraints": pd.DataFrame({"Constraint / note": res.get("constraints", [])}),
              "Why": pd.DataFrame({"Explanation": res.get("explanation", []) + ([res["message"]] if res.get("message") else [])}),
              "Assumptions": pd.DataFrame({"Assumption": res["assumptions"] + [res["disclaimer"]]})}
    return Response(rp.to_xlsx(title, payload, sheets), media_type=rp.XLSX_MIME, headers={"Content-Disposition": f'attachment; filename="allocation_{oid}.xlsx"'})
