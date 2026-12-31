"""Order allocation, logistics, profit, decisions, plant lifecycle and the assistant."""
import json
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (AgentRun, AuditLog, Conversation, CustomerOrder, Decision, DecisionOutcome, Destination, LogisticsLane, Plant, PlantProduct, PlantProfile, Product,
                      ProductEconomics)
from ..services import allocation as al
from ..services import analytics as an
from ..services import automation, bizcal, llm
from ..services import decisions as dc
from ..services import logistics as lg
from ..services import manpower
from ..services import profit as pf
from ..services import savings
from ..services import reports as rp
from ..services.analytics import ApiError
from ..services import access as ac
from ..services import gate, governance, orderstate
from .common import AdminDep, current, get_filters, require_admin
from ..services.quick import remembered

router = APIRouter(prefix="/api")


def _need(db, model, oid, name):
    o = db.get(model, oid)
    if not o:
        raise ApiError(404, "not_found", f"{name} not found.")
    return o


# ---------- order allocation ----------
class AllocateIn(BaseModel):
    dataset_id: int | None = None
    product_id: int
    destination_id: int
    quantity: int = Field(gt=0, le=2_000_000_000)
    start_date: date | None = None
    due_date: date | None = None
    priority: Literal["normal", "high", "critical"] = "normal"
    objective: Literal["landed", "fastest", "quality"] = "landed"
    min_acceptance_pct: float | None = Field(None, gt=0, le=100)
    min_batch_units: int | None = Field(None, ge=0, le=2_000_000_000)
    allow_overtime: bool = False


class SaveIn(AllocateIn):
    note: str | None = Field(None, max_length=500)
    separate: bool | None = None      # false: tell me if the same order is already waiting. true: it is really another order


@router.get("/allocation/options", tags=["order allocation"])
def allocation_options(dataset_id: int | None = None, db: Session = Depends(get_db)):
    ds = an.resolve_dataset(db, dataset_id)
    return {"destinations": [{"id": d.id, "name": d.name, "state": d.state} for d in db.scalars(select(Destination).order_by(Destination.name))],
            "objectives": al.OBJECTIVES, "priorities": al.SAFETY_DAYS, "order_book_complete": al.book_complete(db, ds.id)}


@router.post("/allocation/evaluate", tags=["order allocation"])
@remembered
def evaluate(b: AllocateIn, db: Session = Depends(get_db)):
    """Read-only evaluation: nothing is stored and no capacity is reserved."""
    r = al.allocate(db, b.model_dump())
    return {**r, "same_orders": al.same_orders(db, r["dataset"]["id"], b.product_id, b.destination_id, b.quantity, b.due_date)}


@router.post("/orders", status_code=201, tags=["order allocation"])
def save_order(b: SaveIn, db: Session = Depends(get_db), actor: str = AdminDep):
    req = b.model_dump(exclude={"note", "separate"})
    res = al.allocate(db, req)
    if res["status"] == "not_solved":
        raise ApiError(503, "not_solved", res["message"])
    if res["status"] not in al.SOLVED:
        raise ApiError(422, "infeasible", res["message"])
    return _order(al.save_order(db, req, res, b.note, b.separate, actor), True)


def _order(o: CustomerOrder, full=False):
    r = o.result or {}
    p = r.get("plan") or {}
    out = {"id": o.id, "product": r.get("product", {}).get("name"), "destination": r.get("destination", {}).get("name"), "quantity": o.quantity, "due_date": o.due_date.isoformat() if o.due_date else None,
           "priority": o.priority, "status": o.status, "note": o.note, "landed": p.get("landed"), "contribution": p.get("contribution"), "delivery_date": p.get("delivery_date"),
           "split": {x["plant"]: x["units"] for x in p.get("rows", [])}, "created_at": o.created_at.isoformat(), "data_type": r.get("dataset", {}).get("data_type")}
    return {**out, "result": r} if full else out


@router.get("/orders", tags=["order allocation"])
def orders(request: Request, dataset_id: int | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    ds = an.resolve_dataset(db, dataset_id)
    q = select(CustomerOrder).where(CustomerOrder.dataset_id == ds.id, CustomerOrder.is_demo.is_(False)).order_by(CustomerOrder.id.desc())
    rows = list(db.scalars(q.limit(limit).offset(offset)))
    state = orderstate.of(db, rows, ds.id, current(request).plants)
    return [{**_order(o), "delivery": state.get(o.id)} for o in rows]


@router.get("/orders/{oid}", tags=["order allocation"])
def order(oid: int, db: Session = Depends(get_db)):
    return _order(_need(db, CustomerOrder, oid, "Order"), True)


class ApproveIn(BaseModel):
    plan_key: str | None = Field(None, max_length=64)       # the plan that was on the screen


@router.post("/orders/{oid}/approve", tags=["order allocation"])
def approve(oid: int, request: Request, b: ApproveIn | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    """Reserves capacity. It does not start production, buy anything or tell the customer."""
    who = current(request)
    al.approve_order(db, _need(db, CustomerOrder, oid, "Order"), actor, b.plan_key if b else None, lambda cost: ac.check_limit(who, cost))
    return _order(db.get(CustomerOrder, oid), True)


class StatusIn(BaseModel):
    status: Literal["rejected", "completed", "cancelled", "needs_analysis"]
    reason: str | None = Field(None, max_length=1000)


@router.post("/orders/{oid}/status", tags=["order allocation"])
def order_status(oid: int, b: StatusIn, db: Session = Depends(get_db), actor: str = AdminDep):
    al.reserve(db, _need(db, CustomerOrder, oid, "Order").dataset_id)      # a rejection and an approval cannot cross
    o = db.get(CustomerOrder, oid, populate_existing=True)
    if b.status not in {"proposed": ("rejected", "needs_analysis"), "needs_analysis": ("rejected",), "approved": ("completed", "cancelled")}.get(o.status, ()):
        raise ApiError(409, "bad_transition", f"An order that is {o.status} cannot become {b.status}.")
    if b.status == "needs_analysis":
        if not (b.reason or "").strip():
            raise ApiError(422, "reason_required", "Say what you want to know.")
        automation.ask_analysis(db, "order", oid, o.dataset_id, b.reason.strip(), actor)
    old, o.status = o.status, b.status
    if b.status == "cancelled":
        dc.stop_with_order(db, oid, actor, b.reason)
    db.add(AuditLog(action="order_status", detail={"id": oid, "status": b.status, "reason": b.reason, "before": {"status": old}, "after": {"status": b.status}}, actor=actor))
    db.commit()
    automation.ENGINE.wake.set()
    return _order(o)


@router.get("/export/order/{oid}", tags=["order allocation"])
def export_order(oid: int, db: Session = Depends(get_db)):
    o = _need(db, CustomerOrder, oid, "Order")
    r = o.result
    if not r:
        raise ApiError(404, "no_result", "This order has no allocation report.")
    p, rq = r["plan"], r["request"]
    cols = {"plant": "Plant", "units": "Good units", "trucks": "Trucks", "manufacturing": "Manufacturing (INR)", "quality_loss": "Cost of rejects (INR)", "freight": "Freight (INR)",
            "handling": "Loading/unloading (INR)", "setup": "Set-up (INR)", "landed": "Landed cost (INR)", "ready_date": "Ready", "delivery_date": "Delivered"}
    main = rp.pd.DataFrame([{v: x[k] for k, v in cols.items()} for x in p["rows"]])
    opts = rp.pd.DataFrame([{"Plant": x["plant"], "Available units": x["available_units"], "Can do alone": x["can_do_alone"], "Distance km": round(x["distance_km"]), "Lane": x["lane_class"],
                             "Landed if alone (INR)": x["plan"]["landed"] if x["plan"] else None} for x in r["options"]])
    exc = rp.pd.DataFrame([{"Plant": x["plant"], "Reason": " ".join(x["reasons"])} for x in r["excluded"]], columns=["Plant", "Reason"])
    text = rp.pd.DataFrame([("Reason", x) for x in r["reasons"]] + [("Risk", x) for x in r["risks"]] + [("Assumption", x) for x in r["assumptions"]] + [("Confidence", r["confidence"]["level"])], columns=["Type", "Text"])
    pay = {"dataset": r["dataset"], "period": {"date_from": rq["history_from"], "date_to": rq["history_to"]},
           "filters": {"product": r["product"]["name"], "destination": r["destination"]["name"], "quantity": o.quantity, "due": rq["due_date"], "status": o.status}}
    data = rp.to_xlsx(f"Order {oid} allocation", pay, {"Allocation": main, "All eligible plants": opts, "Not eligible": exc, "Reasoning": text})
    return Response(data, media_type=rp.XLSX_MIME, headers={"Content-Disposition": f'attachment; filename="order_{oid}_allocation.xlsx"'})


# ---------- logistics and prices ----------
def _log(db: Session, action: str, actor: str, before, after, **what) -> None:
    """Who changed something that plans are built on, with the old and the new values."""
    db.add(AuditLog(action=action, detail=al.clean({**what, "before": before, "after": after}), actor=actor)); db.commit()


def _values(row, keys) -> dict:
    return {k: getattr(row, k) for k in keys}


@router.get("/logistics", tags=["logistics"])
@remembered
def logistics(db: Session = Depends(get_db)):
    ec = {e.product_id: e for e in db.scalars(select(ProductEconomics))}
    return {**lg.lane_matrix(db), "products": [{"product_id": p.id, "product": p.name, "net_selling_price": float(ec[p.id].net_selling_price) if p.id in ec and ec[p.id].net_selling_price is not None else None,
                                               "units_per_truck": ec[p.id].units_per_truck if p.id in ec else None, "data_class": ec[p.id].data_class if p.id in ec else None} for p in db.scalars(select(Product).order_by(Product.name))]}


@router.put("/logistics/assumptions", tags=["logistics"])
def put_assumptions(b: dict[str, float], db: Session = Depends(get_db), actor: str = AdminDep):
    old = lg.get_assumptions(db)
    out = lg.set_assumptions(db, b)
    _log(db, "freight_assumptions", actor, old, lg.get_assumptions(db))
    automation.changed(db, "freight", actor)
    return out


class PublicIn(BaseModel):
    on: bool


class CalendarIn(BaseModel):
    closed: list[date] = Field(max_length=400)


@router.get("/calendar", tags=["order allocation"])
def get_calendar(db: Session = Depends(get_db)):
    return {"closed": bizcal.closed(db), "week": "Monday to Saturday", "today": bizcal.today().isoformat(), "time_zone": str(bizcal.zone())}


@router.put("/calendar", tags=["order allocation"])
def put_calendar(b: CalendarIn, db: Session = Depends(get_db), actor: str = AdminDep):
    """Days on which no plant runs, on top of Sundays. Every plan and every approval uses them."""
    old, days = bizcal.closed(db), bizcal.set_closed(db, b.closed)
    _log(db, "calendar", actor, old, days, closed=len(days))
    bizcal.use(db)
    return {"closed": days}


@router.put("/logistics/public-rates", tags=["logistics"])
def put_public(b: PublicIn, db: Session = Depends(get_db), actor: str = AdminDep):
    """Published market prices for routes without a contracted rate, or the plain estimate from distance."""
    old = lg.public_on(db)
    lg.set_public(db, b.on)
    _log(db, "public_freight_prices", actor, old, b.on)
    automation.changed(db, "freight", actor)
    return {"on": b.on}


class LaneIn(BaseModel):
    plant_id: int
    destination_id: int
    distance_km: float = Field(gt=0, le=20000)
    freight_per_truck: float = Field(ge=0, le=1e9)
    loading_per_truck: float = Field(0, ge=0, le=1e9)
    transit_days: int = Field(ge=0, le=120)
    mode: str = Field("Road", max_length=30)
    source: str | None = Field(None, max_length=200)


LANE = ("distance_km", "freight_per_truck", "loading_per_truck", "transit_days", "mode", "source", "data_class")


@router.put("/logistics/lane", tags=["logistics"])
def put_lane(b: LaneIn, db: Session = Depends(get_db), actor: str = AdminDep):
    _need(db, Plant, b.plant_id, "Plant"); _need(db, Destination, b.destination_id, "Destination")
    ln = db.scalar(select(LogisticsLane).where(LogisticsLane.plant_id == b.plant_id, LogisticsLane.destination_id == b.destination_id)) or LogisticsLane()
    old = _values(ln, LANE) if ln.id else None
    for k, v in b.model_dump().items():
        setattr(ln, k, v)
    ln.data_class = "actual"
    db.add(ln); db.flush()
    _log(db, "lane_changed", actor, old, _values(ln, LANE), plant_id=b.plant_id, destination_id=b.destination_id)
    automation.changed(db, "freight", actor)
    return {"id": ln.id}


@router.delete("/logistics/lane", tags=["logistics"])
def delete_lane(plant_id: int, destination_id: int, db: Session = Depends(get_db), actor: str = AdminDep):
    ln = db.scalar(select(LogisticsLane).where(LogisticsLane.plant_id == plant_id, LogisticsLane.destination_id == destination_id))
    if ln:
        old = _values(ln, LANE)
        db.delete(ln)
        _log(db, "lane_changed", actor, old, None, plant_id=plant_id, destination_id=destination_id)
        automation.changed(db, "freight", actor)
    return {"reverted_to_estimate": True}


class DestinationIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    state: str | None = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


@router.post("/destinations", status_code=201, tags=["logistics"])
def add_destination(b: DestinationIn, db: Session = Depends(get_db), actor: str = AdminDep):
    if db.scalar(select(Destination).where(Destination.name == b.name)):
        raise ApiError(409, "duplicate", "This destination already exists.")
    d = Destination(**b.model_dump()); db.add(d); db.flush()
    _log(db, "destination_added", actor, None, b.model_dump(), id=d.id)
    return {"id": d.id, "name": d.name}


class EconIn(BaseModel):
    net_selling_price: float | None = Field(None, gt=0, le=1e7)
    units_per_truck: int | None = Field(None, gt=0, le=100_000_000)


@router.put("/products/{pid}/economics", tags=["logistics"])
def put_economics(pid: int, b: EconIn, db: Session = Depends(get_db), actor: str = AdminDep):
    _need(db, Product, pid, "Product")
    e = db.get(ProductEconomics, pid) or ProductEconomics(product_id=pid)
    keys = ("net_selling_price", "units_per_truck", "data_class")
    old = _values(e, keys)
    new = b.model_dump(exclude_unset=True)
    for k, v in new.items():
        setattr(e, k, v)
    was, price = old["net_selling_price"], new.get("net_selling_price")
    if price is not None and (was is None or float(was) != price):          # the label is about the price; the form sends an unchanged demo price along
        e.data_class, e.source = "actual", "Entered by user"
    db.add(e); db.flush()
    _log(db, "price_changed", actor, old, _values(e, keys), product_id=pid)
    automation.changed(db, "prices", actor)
    return {"product_id": pid}


@router.put("/datasets/{did}/order-book", tags=["logistics"])
def order_book(request: Request, did: int, complete: bool, db: Session = Depends(get_db), actor: str = AdminDep):
    an.resolve_dataset(db, did)
    old = al.book_complete(db, did)
    al.set_book_complete(db, did, complete)
    _log(db, "order_book", actor, old, complete, dataset_id=did)
    return {"order_book_complete": complete}


# ---------- profit and decisions ----------
@router.get("/profit/summary", tags=["profit"])
@remembered
def profit_summary(request: Request, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    out = pf.summary(db, f)
    return {**out, "people": manpower.for_profit(db, f, out) if "workforce" in current(request).data else None}


@router.get("/profit/opportunities", tags=["profit"])
@remembered
def profit_opportunities(f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return pf.opportunities(db, f)


@router.get("/savings", tags=["profit"])
@remembered
def savings_stages(request: Request, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    """Identified, estimated, approved and realised savings, a year, kept apart."""
    return savings.stages(db, f, "workforce" in current(request).data)


@router.get("/profit/shift", tags=["profit"])
def profit_shift(from_plant: int, to_plant: int, share: float = Query(gt=0, le=1), f: an.Filters = Depends(get_filters), db: Session = Depends(get_db)):
    return pf.shift_production(db, f, from_plant, to_plant, share, f.product_id)


class FromOpportunity(BaseModel):
    opportunity_id: int
    title: str


@router.post("/decisions", status_code=201, tags=["decisions"])
def create_decision(b: FromOpportunity, f: an.Filters = Depends(get_filters), db: Session = Depends(get_db), actor: str = AdminDep):
    """The saving is recomputed on the server; a client can never supply it."""
    res = pf.opportunities(db, f)
    o = next((x for x in res["items"] if x["id"] == b.opportunity_id and x["title"] == b.title), None)
    if not o:
        raise ApiError(409, "changed", "This opportunity has changed. Refresh and try again.")
    if db.scalar(select(Decision).where(Decision.title == o["title"], Decision.dataset_id == res["dataset"]["id"], Decision.status.not_in(("rejected", "completed", "cancelled")))):
        raise ApiError(409, "already_tracked", "This opportunity is already being tracked in Decisions.")
    d = Decision(title=o["title"], category=o["kind"], dataset_id=res["dataset"]["id"], data_class=res["dataset"]["data_type"], expected_saving=lg.money(o["saving"]),
                 evidence={**{k: o[k] for k in ("problem", "evidence", "action", "current_cost", "alternative_cost", "calculation", "risk", "assumptions", "confidence")}, "period": res["period"]},
                 history=[{"at": bizcal.today().isoformat(), "status": "proposed", "by": actor, "reason": None}])
    db.add(d); db.commit()
    return dc.view(d)


def _decision(request: Request, db: Session, did: int) -> Decision:
    d = _need(db, Decision, did, "Decision")
    if d.category == "manpower" and "workforce" not in current(request).data:
        raise ApiError(404, "not_found", "Decision does not exist.")
    return d


class OutcomeIn(BaseModel):
    started_on: date | None = None
    expected_co2_kg: float | None = Field(None, ge=-1e12, le=1e12)
    actual_co2_kg: float | None = Field(None, ge=-1e12, le=1e12)
    measured_from: date | None = None
    measured_to: date | None = None
    basis: Literal["finance", "calculated", "estimate"] | None = None
    difference_reason: str | None = Field(None, max_length=1000)
    actual_saving: float | None = Field(None, ge=-1e13, le=1e13)


@router.post("/decisions/{did}/outcome", tags=["decisions"])
def record_outcome(request: Request, did: int, b: OutcomeIn, db: Session = Depends(get_db), actor: str = AdminDep):
    return dc.record(db, _decision(request, db, did), actor, **b.model_dump())


@router.get("/decisions/{did}/measure", tags=["decisions"])
def measure_outcome(request: Request, did: int, db: Session = Depends(get_db)):
    """What the records show since the start. It never fills in the result by itself."""
    d = _decision(request, db, did)
    o = db.get(DecisionOutcome, did)
    if not o or not o.started_on:
        return {"state": "no_start", "text": "Enter the date the change started first."}
    return dc.evaluate(db, d, o.started_on)


@router.get("/decisions", tags=["decisions"])
def list_decisions(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    return dc.overview(db, hide=() if "workforce" in current(request).data else ("manpower",), dataset_id=dataset_id)


class MoveIn(BaseModel):
    status: Literal["approved", "rejected", "deferred", "needs_analysis", "in_progress", "completed", "cancelled", "closed", "superseded"]
    reason: str | None = Field(None, max_length=1000)
    owner: str | None = Field(None, max_length=120)
    due_date: date | None = None
    actual_saving: float | None = Field(None, ge=-1e13, le=1e13)


@router.post("/decisions/{did}/move", tags=["decisions"])
def move_decision(did: int, b: MoveIn, request: Request, db: Session = Depends(get_db), actor: str = AdminDep):
    d = _decision(request, db, did)
    if b.status == "approved":
        ac.check_limit(current(request), float(d.expected_saving) if d.expected_saving is not None else None)
    if b.status == "needs_analysis" and (b.reason or "").strip() and b.status in dc.MOVES[d.status]:
        automation.ask_analysis(db, "decision", did, d.dataset_id, b.reason.strip(), actor)      # saved together with the new status
    if b.status == "approved":
        ac.second_person(db, (d.history or [{}])[0].get("by"), actor)
    out = dc.move(db, d, b.status, actor, b.reason, b.owner, b.due_date, b.actual_saving)
    automation.ENGINE.wake.set()
    return out


# ---------- plant lifecycle ----------
class ProfileIn(BaseModel):
    address: str | None = Field(None, max_length=300)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    shifts_per_day: int | None = Field(None, ge=1, le=4)
    custom: dict[str, str] | None = None


PROFILE = ("address", "latitude", "longitude", "shifts_per_day", "custom", "data_class")


def _readiness(db, p: Plant) -> dict:
    pf_ = db.get(PlantProfile, p.id)
    comp = list(db.scalars(select(PlantProduct).where(PlantProduct.plant_id == p.id, PlantProduct.is_compatible.is_(True))))
    checks = [{"key": "products", "label": "At least one approved product", "ok": any(c.approval_status in ("Approved", "Trial") for c in comp), "required": True},
              {"key": "capacity", "label": "Daily capacity for every product", "ok": bool(comp) and all(c.daily_capacity_units for c in comp), "required": True},
              {"key": "location", "label": "Location coordinates, for transport cost", "ok": bool(pf_ and pf_.latitude is not None and pf_.longitude is not None), "required": False}]
    return {"checks": checks, "can_activate": all(c["ok"] for c in checks if c["required"])}


def need_ready(db, p: Plant) -> None:
    miss = [c["label"].lower() for c in _readiness(db, p)["checks"] if c["required"] and not c["ok"]]
    if miss:
        raise ApiError(422, "not_ready", "Before activating, add: " + " and ".join(miss) + ".")


@router.get("/master/plants/{pid}/profile", tags=["master data"])
def get_profile(pid: int, db: Session = Depends(get_db)):
    p = _need(db, Plant, pid, "Plant")
    x = db.get(PlantProfile, pid)
    return {"plant_id": pid, "status": p.status, **{k: getattr(x, k, None) for k in PROFILE}, **_readiness(db, p)}


@router.put("/master/plants/{pid}/profile", tags=["master data"])
def put_profile(pid: int, b: ProfileIn, db: Session = Depends(get_db), actor: str = AdminDep):
    _need(db, Plant, pid, "Plant")
    x = db.get(PlantProfile, pid) or PlantProfile(plant_id=pid)
    old = _values(x, PROFILE)
    for k, v in b.model_dump(exclude_unset=True).items():
        setattr(x, k, v)
    x.data_class = "actual"
    db.add(x)
    _log(db, "plant_profile", actor, old, _values(x, PROFILE), id=pid)
    return get_profile(pid, db)


class LifecycleIn(BaseModel):
    action: Literal["activate", "deactivate", "archive", "restore"]


@router.post("/master/plants/{pid}/lifecycle", tags=["master data"])
def lifecycle(pid: int, b: LifecycleIn, db: Session = Depends(get_db), actor: str = AdminDep):
    """Status changes only. Production history, orders and results are never deleted."""
    p = _need(db, Plant, pid, "Plant")
    allowed = {"activate": ("Draft", "Inactive", "Maintenance", "Shut down", "Planned"), "deactivate": ("Operational", "Maintenance"), "archive": ("Draft", "Inactive", "Shut down", "Planned"), "restore": ("Archived",)}
    if p.status not in allowed[b.action]:
        raise ApiError(409, "bad_transition", f"A plant that is {p.status.lower()} cannot be {b.action}d." if b.action.endswith("e") else f"You cannot {b.action} a plant that is {p.status.lower()}.")
    if b.action == "activate":
        need_ready(db, p)
    old = p.status
    p.status = {"activate": "Operational", "deactivate": "Inactive", "archive": "Archived", "restore": "Inactive"}[b.action]
    _log(db, "plant_" + b.action, actor, {"status": old}, {"status": p.status}, id=pid)
    return get_profile(pid, db)


# ---------- assistant ----------
class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    dataset_id: int | None = None
    context: dict | None = None               # older clients only; a conversation keeps its context on the server
    conversation_id: int | None = None
    ai: bool = True          # false = fixed rules only, even if an AI provider is set up
    as_role: str | None = None                # an administrator can check what a role would be answered; it can only narrow access
    as_plants: list[int] = []


def _may_use_ai(request: Request, token: str | None) -> str | None:
    """AI calls cost money, so on a protected installation they need the admin token. Returns the reason if not allowed."""
    try:
        require_admin(request, token)
    except ApiError:
        return "AI reasoning needs the admin token. Enter it in Settings."
    return None


@router.get("/assistant/status", tags=["assistant"])
def assistant_status(dataset_id: int | None = None, db: Session = Depends(get_db)):
    ds = an.resolve_dataset(db, dataset_id)
    return llm.status(ds.data_type)


@router.post("/assistant/ask", tags=["assistant"])
def ask(b: AskIn, request: Request, db: Session = Depends(get_db), x_admin_token: str | None = Header(None)):
    a = current(request)
    an.resolve_dataset(db, b.dataset_id)      # fail with a normal error before the stream starts
    if b.as_role:
        a = _preview(db, a, b.as_role, b.as_plants)
    if b.conversation_id:
        gate.own_conversation(db, a, b.conversation_id)
    text = governance.validate(b.question, a, ac.get_policy(db))
    no = _may_use_ai(request, x_admin_token) if b.ai and not a.controlled else None

    def stream():
        try:
            for ev in gate.ask(text, b.dataset_id, a, conversation_id=b.conversation_id, context=b.context, ai=b.ai and not no, why_not=no if llm.status()["available"] else None):
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception:  # noqa: BLE001
            import logging
            logging.getLogger("godrej_mi").exception("assistant failed")
            yield json.dumps({"type": "error", "message": "Something went wrong while answering. Please try again."}) + "\n"
    return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


def _preview(db, a: ac.Access, role: str, plants: list[int]) -> ac.Access:
    if not a.can("admin"):
        raise ApiError(403, "not_allowed", "Only an administrator can check another role.")
    pol = ac.get_policy(db)
    if role not in pol["roles"]:
        raise ApiError(422, "bad_role", "Unknown role.")
    if not pol["roles"][role]["all_plants"] and not plants:
        raise ApiError(422, "plants_required", f"Choose at least one plant for a {role}.")
    return ac.build(pol, role, f"{a.owner}:as:{role}"[:40], a.name, plants)


@router.get("/assistant/conversations", tags=["assistant"])
def conversations(request: Request, db: Session = Depends(get_db)):
    return [{"id": c.id, "title": c.title, "dataset_id": c.dataset_id, "updated_at": c.updated_at.isoformat()} for c in db.scalars(select(Conversation).where(Conversation.owner == current(request).owner).order_by(Conversation.updated_at.desc()).limit(30))]


@router.get("/assistant/conversations/{cid}", tags=["assistant"])
def conversation(cid: int, request: Request, db: Session = Depends(get_db)):
    c = gate.own_conversation(db, current(request), cid)
    return {"id": c.id, "title": c.title, "dataset_id": c.dataset_id, "turns": [{"id": t.id, "question": t.question, "answer": t.answer} for t in c.turns]}


@router.delete("/assistant/conversations/{cid}", tags=["assistant"])
def delete_conversation(cid: int, request: Request, db: Session = Depends(get_db)):
    a = current(request)
    db.delete(gate.own_conversation(db, a, cid)); db.add(AuditLog(action="conversation_deleted", detail={"id": cid}, actor=a.name)); db.commit()
    return {"deleted": cid}


@router.get("/assistant/examples", tags=["assistant"])
def examples(request: Request):
    """Starting points only. Any wording works; these are the ones this person is allowed to ask."""
    a = current(request)
    return [q for q, need in gate.EXAMPLES if set(need) <= a.data and (a.plants is None or "network" not in q and "Mumbai" not in q)][:8]


@router.get("/assistant/runs", tags=["assistant"])
def runs(db: Session = Depends(get_db), _=AdminDep):
    return [{"id": r.id, "question": r.question, "intent": r.intent, "status": r.status, "duration_ms": r.duration_ms, "tasks": r.tasks, "engine": (r.answer or {}).get("engine"), "created_at": r.created_at.isoformat()}
            for r in db.scalars(select(AgentRun).order_by(AgentRun.id.desc()).limit(50))]


@router.get("/assistant/runs/{run_id}", tags=["assistant"])
def run_detail(run_id: int, db: Session = Depends(get_db), _=AdminDep):
    r = db.get(AgentRun, run_id)
    if not r:
        raise ApiError(404, "run_not_found", "That run does not exist.")
    return {"id": r.id, "question": r.question, "intent": r.intent, "status": r.status, "duration_ms": r.duration_ms, "tasks": r.tasks, "answer": r.answer, "created_at": r.created_at.isoformat()}
