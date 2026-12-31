"""Automations, their runs, the order inbox, approvals and the morning briefing."""
import json
import uuid
from datetime import date, datetime, timedelta

import pandas as pd
from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import AuditLog, Automation, AutomationRun, CustomerOrder, DatasetVersion, Decision, OrderInbox, Plant, Product
from ..services import allocation as al
from ..services import analytics as an
from ..services import decisions as dc
from ..services import automation as au
from ..services import checkall
from ..services import freshness as fr
from ..services import investigate as iv
from ..services import rootcause as rc
from ..services import ingestion as ing
from ..services import reports as rp
from ..services import savings
from ..services.allocation import inr
from ..services.analytics import ApiError
from ..services.workflows import ORDER_COLUMNS
from .common import AdminDep, current
from .data import safe_zip

router = APIRouter(prefix="/api", tags=["automation"])


def _auto(db: Session, key: str) -> tuple[au.Workflow, Automation]:
    wf = au.workflows().get(key)
    if not wf:
        raise ApiError(404, "not_found", "That automation does not exist.")
    au.sync(db)
    return wf, db.get(Automation, key)


def _latest(db: Session, keys) -> tuple[dict, dict]:
    """The newest run and the number of runs by status, for many automations at once."""
    R = AutomationRun
    last = {r.automation: r for r in db.scalars(select(R).where(R.id.in_(select(func.max(R.id)).where(R.automation.in_(keys)).group_by(R.automation))))}
    n: dict = {}
    for k, s, c in db.execute(select(R.automation, R.status, func.count()).where(R.automation.in_(keys)).group_by(R.automation, R.status)):
        n.setdefault(k, {})[s] = c
    return last, n


def _view(db: Session, wf: au.Workflow, a: Automation, names: dict, full: bool = False, latest: tuple | None = None) -> dict:
    runs, counts = latest or _latest(db, [wf.key])
    last, n = runs.get(wf.key), counts.get(wf.key, {})
    out = {"key": wf.key, "name": wf.name, "purpose": wf.purpose, "enabled": a.enabled, "schedule": a.schedule if wf.scheduled else None, "can_schedule": wf.scheduled, "manual": wf.manual, "events": list(wf.events.values()), "on_events": a.on_events,
           "next_run_at": au.iso(a.next_run_at) if a.enabled else None, "last_run": au.run_view(last, names) if last else None, "counts": {"succeeded": n.get("succeeded", 0) + n.get("partial", 0), "failed": n.get("failed", 0), "active": n.get("queued", 0) + n.get("running", 0)}}
    if full:
        out |= {"description": wf.description, "reads": wf.reads, "produces": wf.produces, "approval": wf.approval, "on_failure": wf.on_failure, "config": {**wf.defaults(), **(a.config or {})}, "timezone": get_settings().automation_timezone,
                "options": [{"key": o.key, "label": o.label, "help": o.help, "kind": o.kind, "lo": o.lo, "hi": o.hi, "choices": [{"value": v, "label": t} for v, t in o.choices]} for o in wf.options],
                "steps": [{"key": s.key, "label": s.label, "actor": s.actor, "kind": s.kind, "depends_on": [*s.deps, *s.after], "optional": s.optional} for s in wf.steps]}
    return out


def _may(request: Request) -> list[str]:
    """Automations whose reports this person may open."""
    data = current(request).data
    return [k for k, w in au.workflows().items() if all(n in data for n in w.needs)]


def _open(request: Request, db: Session, rid: int) -> AutomationRun:
    r = db.get(AutomationRun, rid)
    if not r:
        raise ApiError(404, "not_found", "That run does not exist.")
    if r.automation not in _may(request):
        raise ApiError(403, "not_allowed", "Your role does not include the figures in this report.")
    return r


@router.get("/automations")
def automations(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    au.sync(db)
    names, may = au.dataset_names(db), _may(request)
    rows, latest = {a.key: a for a in db.scalars(select(Automation))}, _latest(db, may)
    items = [_view(db, wf, rows[wf.key], names, latest=latest) for wf in au.workflows().values() if wf.listed and wf.key in may]
    R = AutomationRun
    runs = db.scalars(select(R).where(R.automation.in_(may)).order_by(R.id.desc()).limit(20)).all()
    live = db.scalars(select(R).where(R.automation.in_(may), R.status.in_(("queued", "running"))).order_by(R.id)).all()
    broken = []
    for r in db.scalars(select(R).where(R.automation.in_(may), R.status == "failed").order_by(R.id.desc()).limit(60)):       # only failures nobody has recovered from yet
        same = [R.input["inbox_id"].as_integer() == (r.input or {}).get("inbox_id")] if (r.input or {}).get("inbox_id") else []
        if not db.scalar(select(R.id).where(R.automation == r.automation, R.dataset_id == r.dataset_id, R.id > r.id, R.status.in_(("succeeded", "partial")), *same).limit(1)):
            broken.append({**au.run_view(r, names), "again": au.workflows()[r.automation].manual, "help": _recovery(r)})
    n = dict(db.execute(select(R.status, func.count()).where(R.automation.in_(may)).group_by(R.status)).all())
    wait = _waiting(db, dataset_id, "workforce" in current(request).data)
    return {"items": items, "runs": [au.run_view(r, names) for r in runs], "active": [_live(r, names) for r in live], "failed": broken[:20], "worker_running": au.ENGINE.alive(),
            "waiting": [{k: i.get(k) for k in ("type", "id", "title", "from", "value", "value_label", "run_id")} for i in wait["items"] if i["status"] == "proposed"][:10],
            "stats": {"configured": len(items), "active": sum(i["enabled"] for i in items), "running": n.get("running", 0), "queued": n.get("queued", 0), "succeeded": n.get("succeeded", 0) + n.get("partial", 0), "failed": n.get("failed", 0), "approvals": wait["count"]}}


def _live(r: AutomationRun, names) -> dict:
    now = [s.label for s in r.steps if s.status == "running"]
    return {**au.run_view(r, names), "now": now, "done": sum(s.status in ("ok", "not_needed") for s in r.steps), "steps": len(r.steps)}


def _recovery(r: AutomationRun) -> str:
    e = (r.error or "").lower()
    if r.automation == "order_processing":
        return "Open the order, check it and send it again."
    if "busy" in e or "too long" in e or "stopped" in e:
        return "This is usually temporary. Run it again."
    if "record" in e or "data" in e or "cost" in e or "price" in e:
        return "Check the data it names, then run it again."
    return "Run it again. If it fails the same way, open it and send the reason to your administrator."


@router.get("/automation-check")
def check_view(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    """The results that matter most, then all the others."""
    return checkall.view(db, dataset_id, _may(request))


class CheckIn(BaseModel):
    dataset_id: int | None = None


@router.post("/automation-check", status_code=202)
def check_start(b: CheckIn, request: Request, db: Session = Depends(get_db), actor: str = AdminDep):
    """One press runs every check that is switched on. Nothing is approved by it."""
    started = checkall.start(db, b.dataset_id, _may(request), actor)
    return {**checkall.view(db, b.dataset_id, _may(request)), "started": started}


@router.get("/automation-runs")
def run_history(request: Request, automation: str | None = None, status: str | None = Query(None, pattern="^(queued|running|succeeded|partial|failed|cancelled)$"), trigger: str | None = Query(None, pattern="^(manual|schedule|event)$"), dataset_id: int | None = None, before: int | None = None, limit: int = Query(25, ge=1, le=100), db: Session = Depends(get_db)):
    """Every run, newest first. Pass the last id as `before` for the next page."""
    R, w = AutomationRun, [AutomationRun.automation.in_(_may(request))]
    for col, v in ((R.automation, automation), (R.status, status), (R.trigger, trigger), (R.dataset_id, dataset_id)):
        if v is not None:
            w.append(col == v)
    total = db.scalar(select(func.count(R.id)).where(*w))
    rows = db.scalars(select(R).where(*w, *([R.id < before] if before else [])).order_by(R.id.desc()).limit(limit + 1)).all()
    names = au.dataset_names(db)
    return {"total": total, "items": [au.run_view(r, names) for r in rows[:limit]], "more": len(rows) > limit}


@router.get("/automations/{key}")
def automation(key: str, request: Request, db: Session = Depends(get_db)):
    wf, a = _auto(db, key)
    if key not in _may(request):
        raise ApiError(403, "not_allowed", "Your role does not include the figures in this automation.")
    names = au.dataset_names(db)
    runs = db.scalars(select(AutomationRun).where(AutomationRun.automation == key).order_by(AutomationRun.id.desc()).limit(30)).all()
    return {**_view(db, wf, a, names, True), "runs": [au.run_view(r, names) for r in runs]}


class SettingsIn(BaseModel):
    enabled: bool | None = None
    on_events: bool | None = None
    schedule: dict | None = None
    config: dict | None = None


@router.put("/automations/{key}")
def configure(key: str, b: SettingsIn, request: Request, db: Session = Depends(get_db), actor: str = AdminDep):
    wf, a = _auto(db, key)
    if key not in _may(request):
        raise ApiError(403, "not_allowed", "Your role does not include the figures in this automation.")
    say = lambda: {k: getattr(a, k) for k in ("enabled", "on_events", "schedule", "config")}
    old = say()
    if b.config is not None:
        a.config = {**(a.config or {}), **au.check_config(wf, b.config)}
    if b.schedule is not None:
        if not wf.scheduled:
            raise ApiError(422, "no_schedule", f"{wf.name} runs when an order arrives, not on a schedule.")
        a.schedule = au.check_schedule(b.schedule)
    if b.on_events is not None:
        a.on_events = b.on_events
    if b.enabled is not None:
        a.enabled = b.enabled
    if b.schedule is not None or b.enabled:        # start counting from now: switching on never replays missed slots
        a.next_run_at = au.next_slot(a.schedule, au.now_utc()) if wf.scheduled else None
    a.updated_at, a.updated_by = au.now_utc(), actor
    db.add(AuditLog(action="automation_settings", detail={"automation": key, **b.model_dump(exclude_none=True), "before": old, "after": say()}, actor=actor))
    db.commit()
    return automation(key, request, db)


class RunIn(BaseModel):
    dataset_id: int | None = None


@router.post("/automations/{key}/run", status_code=202)
def run(key: str, b: RunIn, request: Request, db: Session = Depends(get_db), actor: str = AdminDep):
    _auto(db, key)
    if key not in _may(request):
        raise ApiError(403, "not_allowed", "Your role does not include the figures in this automation.")
    r, already = au.run_now(db, key, b.dataset_id, None, actor)
    return {**au.run_view(r, au.dataset_names(db)), "already_running": already}


HOME = {"plant_performance": ("Open plant rankings", "/rankings"), "profit_leakage": ("See where money is lost", "/profit"), "stock_watch": ("Open Inventory forecast", "/demand"), "sustainability": ("Open Sustainability", "/sustainability"), "data_quality": ("Open Import and validate data", "/data"),
        "decision_tracking": ("Open Decisions", "/decisions"), "promise_check": ("Open the schedule", "/schedule"), "connections": ("Open the connection settings", "/settings"), "manpower_cost": ("Open Manpower", "/manpower"), "manpower_efficiency": ("Compare plants in Manpower", "/manpower"), "manpower_anomalies": ("Open Manpower", "/manpower"), "manpower_savings": ("Open Manpower", "/manpower"), "rc_downtime": ("Open Root Cause", "/root-cause"), "rc_unknown": ("Open Root Cause", "/root-cause"), "rc_orders": ("Open Root Cause", "/root-cause"), "rc_quality": ("Open Root Cause", "/root-cause"), "rc_cross": ("Open Root Cause", "/root-cause")}


def _proposals(db: Session, r: AutomationRun) -> list[dict]:
    """What this run sent for a decision, with the state it is in now."""
    x, out = r.result or {}, []
    for p in x.get("proposals") or []:
        d = db.get(Decision, p.get("id")) if p.get("id") else None
        if d:
            e = d.evidence or {}
            out.append({"type": "decision", "id": d.id, "title": d.title, "status": d.status, "value": float(d.expected_saving) if d.expected_saving is not None else None, "action": e.get("action"), "calculation": e.get("calculation"), "life": dc.life(d), "condition": dc.condition(d)})
    if x.get("order_id") and (o := db.get(CustomerOrder, x["order_id"])):
        out.append({"type": "order", "id": o.id, "title": x.get("label") or f"Order {o.id}", "status": o.status, "value": ((o.result or {}).get("plan") or {}).get("landed"), "action": None, "calculation": None})
    return out


def _fresh(db: Session, r: AutomationRun) -> dict:
    """The age of the data, as this run saw it and as it is today. Runs made before this was stored: worked out from the period they studied."""
    now = an.freshness(db, r.dataset_id)
    x, day = r.result or {}, (au.utc(r.started_at or r.queued_at)).astimezone(au.zone()).date()
    then = x.get("freshness")
    if not then and x.get("period") and r.automation in ("plant_performance", "profit_leakage"):
        end = date.fromisoformat(x["period"][1])
        then = fr.describe(end - timedelta(days=fr.HISTORY), end, now["records"], now["usable"] or 1, day, fr.limits(db)) if x.get("compared_with") else None
    if not then:
        return {**now, "at_run": None}
    today = (au.today() - date.fromisoformat(then["to"])).days
    later = f" By now it is {fr.days(today)} old." if today != then["days_old"] else ""
    newer = f" Newer records, up to {fr.long_day(now['to'])}, are available. Run it again." if now["to"] and now["to"] > then["to"] else ""
    return {**then, "at_run": then["days_old"], "days_now": today, "warn": then["warn"] or bool(newer), "text": then["text"].replace(f"{fr.days(then['days_old'])} ago", f"{fr.days(then['days_old'])} before this run") + later + newer}


def _conditions(db: Session, r: AutomationRun) -> list[dict]:
    """Earlier proposals whose condition this run changed, with the state they are in now."""
    out = []
    for kind, xs in ((r.result or {}).get("conditions") or {}).items():
        for p in xs if isinstance(xs, list) else []:
            d = db.get(Decision, p["id"])
            if d:
                out.append({"kind": kind, "id": d.id, "title": d.title, "why": p["why"], "status": d.status, "life": dc.life(d), "open": d.status in dc.OPEN})
    return out


def _order(db: Session, r: AutomationRun) -> dict | None:
    """The order behind an order run, from the plan that was saved."""
    o = db.get(CustomerOrder, (r.result or {}).get("order_id") or 0)
    x = (o.result or {}) if o else {}
    p = x.get("plan")
    if not p:
        return None
    due = o.due_date.isoformat() if o.due_date else None
    return {"id": o.id, "status": o.status, "quantity": o.quantity, "product": x["product"]["name"], "destination": x["destination"]["name"], "due": due, "priority": o.priority, "note": o.note, "delivered": p["delivery_date"], "in_time": due is None or str(p["delivery_date"])[:10] <= due,
            "costs": [{"label": l, "value": p[k]} for k, l in (("manufacturing", "Making"), ("quality_loss", "Rejects"), ("freight", "Freight"), ("handling", "Loading and unloading"), ("setup", "Order set-up"))], "landed": p["landed"], "contribution": p["contribution"],
            "rows": [{k: a.get(k) for k in ("plant_id", "plant", "units", "capacity_share", "ready_date", "delivery_date", "landed")} for a in p["rows"]], "confidence": x.get("confidence")}


def _next(r: AutomationRun, props: list[dict]) -> list[dict]:
    """What a person can do now, worked out from what this run really produced."""
    x, out = r.result or {}, []
    if r.status == "failed":
        return [{"text": _recovery(r), "to": "/automations/order_processing" if r.automation == "order_processing" else None, "label": "Open the order inbox" if r.automation == "order_processing" else None, "kind": "retry"}]
    if r.status == "cancelled":
        return [{"text": "This run was stopped, so there is no result. Run it again when you are ready.", "to": None, "label": None, "kind": "retry"}]
    con = x.get("conditions") or {}
    if con.get("cleared"):
        one = con["cleared"][0]
        out.append({"text": f"{len(con['cleared'])} earlier {'problem no longer shows' if len(con['cleared']) == 1 else 'problems no longer show'} in the data. Check the evidence, then close {'the proposal' if len(con['cleared']) == 1 else 'the proposals'} or keep {'it' if len(con['cleared']) == 1 else 'them'} open.", "to": f"/approvals?focus=decision{one['id']}&ds={r.dataset_id}" if one["status"] in dc.OPEN else "/decisions", "label": "Review", "kind": "decide"})
    wait = [p for p in props if p["status"] == "proposed" and (p.get("condition") or {}).get("status") != "cleared"]
    if wait:
        one = wait[0]
        out.append({"text": f"{len(wait)} {'proposal is' if len(wait) == 1 else 'proposals are'} waiting for your decision. Nothing happens until you decide.", "to": f"/approvals?focus={one['type']}{one['id']}&ds={r.dataset_id}", "label": "Review and decide", "kind": "decide"})
    under = [p for p in props if p["status"] in ("approved", "in_progress")]
    if under:
        out.append({"text": f"{len(under)} from this run already approved. Record progress and the real result.", "to": "/decisions" if under[0]["type"] == "decision" else "/allocation", "label": "Follow up", "kind": "follow"})
    if x.get("order_status") == "needs_information":
        out.append({"text": "The order cannot be planned until the questions are answered.", "to": "/automations/order_processing", "label": "Answer the questions", "kind": "decide"})
    if x.get("order_status") == "cannot_fulfil":
        out.append({"text": "Agree a later date or a smaller quantity with the customer, then send the order again.", "to": "/automations/order_processing", "label": "Change the order", "kind": "decide"})
    if x.get("investigations"):
        n, one = len(x["investigations"]), x["investigations"][0]
        out.append({"text": f"{n} new {'investigation was' if n == 1 else 'investigations were'} opened. Someone has to review {'it' if n == 1 else 'them'}.", "to": f"/investigations/{one['id']}" if n == 1 else "/investigations", "label": "Review", "kind": "decide"})
    seen = set()
    for f in x.get("findings") or []:
        if not f.get("good") and f.get("plant_id") and f["plant_id"] not in seen and len(seen) < 2 and not str(f["key"]).startswith("saving:"):
            seen.add(f["plant_id"])
            out.append({"text": f.get("action") or f"{f['title']}.", "to": f"/plants/{f['plant_id']}", "label": f"Look at {f['plant']}", "kind": "look"})
    bad = [f for f in x.get("findings") or [] if not f.get("good")]
    if r.automation in HOME and (bad or out):
        out.append({"text": "See the figures behind this report.", "to": HOME[r.automation][1], "label": HOME[r.automation][0], "kind": "look"})
    f = x.get("freshness") or {}
    if f.get("state") == "stale":
        old = {"text": f"The data was {fr.days(f['days_old'])} old. Import newer production records before judging how the plants do today.", "to": "/data", "label": "Import data", "kind": "data"}
        return [*out, old] if out else [{"text": "Nothing in this data needs action.", "to": None, "label": None, "kind": "none"}, old]
    return out or [{"text": "No immediate action is needed.", "to": None, "label": None, "kind": "none"}]


@router.get("/automation-runs/{rid}")
def run_detail(rid: int, request: Request, db: Session = Depends(get_db)):
    r = _open(request, db, rid)
    wf = au.workflows().get(r.automation)
    out = au.run_view(r, au.dataset_names(db), True)
    out["result"] = _allowed(r.result, current(request).data)
    ver = db.scalar(select(func.max(DatasetVersion.number)).where(DatasetVersion.dataset_id == r.dataset_id, DatasetVersion.created_at <= (r.started_at or r.queued_at)))
    text = json.dumps(r.result or {}, ensure_ascii=False)
    checks = [{"text": t, "ok": True} for s in r.steps if s.kind == "check" and s.status == "ok" for t in ((s.output or {}).get("checks") or [s.summary or s.label]) if isinstance(t, str)]
    checks += [{"text": f"{s.label}: {s.error or 'not finished'}", "ok": s.status == "not_needed"} for s in r.steps if s.kind == "check" and s.status in ("failed", "skipped", "not_needed")]
    props = _proposals(db, r)
    gone = r.status in au.FINISHED
    return {**out, "purpose": wf.purpose if wf else None, "description": wf.description if wf else None, "reads": wf.reads if wf else [], "approval": wf.approval if wf else None, "manual": bool(wf and wf.manual), "dataset_version": ver, "can_cancel": not gone and r.automation != "proposal_analysis",
            "involved": {"plants": [n for n in db.scalars(select(Plant.name).order_by(Plant.name)) if n in text], "products": [n for n in db.scalars(select(Product.name).order_by(Product.name)) if n in text]}, "checks": checks, "proposed": props, "freshness": _fresh(db, r), "conditions": _conditions(db, r), "order": _order(db, r) if r.automation == "order_processing" else None, "next_steps": _next(r, props) if gone else []}


def _allowed(x: dict | None, data) -> dict | None:
    """Management summaries carry some lines only for people who may see them."""
    if not x or "guarded" not in x:
        return x
    x = {**x, "tables": [{**t, "rows": list(t["rows"])} for t in x.get("tables", [])]}
    for g in x.pop("guarded"):
        for t in x["tables"]:
            if g["needs"] in data and t["title"] == g["table"]:
                t["rows"].append(g["row"])
    return x


@router.post("/automation-runs/{rid}/cancel")
def cancel_run(rid: int, request: Request, db: Session = Depends(get_db), actor: str = AdminDep):
    _open(request, db, rid)
    return au.run_view(au.cancel(db, rid, actor), au.dataset_names(db))


@router.get("/automation-runs/{rid}/export")
def export_run(rid: int, request: Request, db: Session = Depends(get_db)):
    r = _open(request, db, rid)
    if not r.result:
        raise ApiError(404, "no_report", "This run has no report.")
    x, wf = _allowed(r.result, current(request).data), au.workflows()[r.automation]
    text = [("Summary", x["headline"])] + [("Limit", t) for t in x.get("limits", [])] + [("Risk", t) for t in x.get("risks", [])] + [("Reason", t) for t in x.get("reasons", [])] + [("AI comment", t) for t in x["ai"]["comments"]] + [("Assumption", t) for t in x.get("assumptions", [])]
    sheets = {"Summary": pd.DataFrame(text, columns=["Type", "Text"])}
    if x.get("findings"):
        sheets["Findings"] = pd.DataFrame([{"Finding": f["title"], "New or ongoing": f["state"], "Effect a month (INR, estimate)": f.get("impact_per_month"), "Evidence": " ".join(f["evidence"]), "Suggested action": f.get("action")} for f in x["findings"]])
    for i, t in enumerate(x.get("tables", []), 1):
        sheets[f"{i} {t['title']}"[:31].replace("/", "-")] = pd.DataFrame(t["rows"], columns=t["columns"])
    per = x.get("period") or [None, None]
    ds = an.dataset_summary(db, an.resolve_dataset(db, r.dataset_id))
    data = rp.to_xlsx(f"{wf.name}, run {rid}", {"dataset": ds, "period": {"date_from": per[0], "date_to": per[1]}, "filters": {"trigger": r.trigger_note, "status": r.status}}, sheets)
    return Response(data, media_type=rp.XLSX_MIME, headers={"Content-Disposition": f'attachment; filename="{r.automation}_run_{rid}.xlsx"'})


# ---------- order inbox ----------
class OrderIn(BaseModel):
    product: str = Field("", max_length=200)
    destination: str = Field("", max_length=200)
    quantity: str | int | float | None = None
    due_date: str | None = Field(None, max_length=40)
    priority: str = Field("normal", max_length=20)
    reference: str | None = Field(None, max_length=120)
    customer: str | None = Field(None, max_length=200)
    confirmed_not_duplicate: bool = False


class SubmitIn(OrderIn):
    dataset_id: int | None = None
    source: str = Field("form", pattern="^(form|api)$")


def _receive(db: Session, ds_id: int, raw: dict, source: str, actor: str) -> tuple[OrderInbox, bool]:
    """Store one order and announce it. The same reference from the same source is the same order, however often it is sent."""
    ref = (raw.get("reference") or "").strip() or None
    key = f"{source}:{ds_id}:{ref.lower()}" if ref else f"{source}:{uuid.uuid4().hex}"
    old = db.scalar(select(OrderInbox).where(OrderInbox.dedupe_key == key))
    if old:
        return old, True
    o = OrderInbox(source=source, reference=ref, dedupe_key=key, dataset_id=ds_id, raw=raw, created_by=actor)
    db.add(o); db.flush()
    au.emit(db, "order.received", f"order:{o.id}:1", ds_id, {"inbox_id": o.id}, actor)
    return o, False


def _inbox(db: Session, o: OrderInbox) -> dict:
    co = db.get(CustomerOrder, o.order_id) if o.order_id else None
    run = db.scalar(select(AutomationRun).where(AutomationRun.automation == "order_processing", AutomationRun.input["inbox_id"].as_integer() == o.id).order_by(AutomationRun.id.desc()).limit(1))
    st = o.status
    if st == "received" and run:
        st = "failed" if run.status == "failed" else "processing"
    elif co and co.status != "proposed":
        st = co.status
    return {"id": o.id, "source": o.source, "reference": o.reference, "raw": o.raw, "status": st, "issues": o.issues or ([run.error] if st == "failed" and run else []), "order_id": o.order_id, "run_id": run.id if run else None, "headline": run.headline if run else None, "created_at": au.iso(o.created_at)}


@router.get("/order-inbox")
def inbox(dataset_id: int | None = None, limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    ds = an.resolve_dataset(db, dataset_id)
    return [_inbox(db, o) for o in db.scalars(select(OrderInbox).where(OrderInbox.dataset_id == ds.id).order_by(OrderInbox.id.desc()).limit(limit))]


@router.post("/order-inbox", status_code=201)
def submit_order(b: SubmitIn, db: Session = Depends(get_db), actor: str = AdminDep):
    """Used by the form, and by any other system that can send an order. Send a `reference` so a repeated message is recognised."""
    ds = an.resolve_dataset(db, b.dataset_id)
    o, seen = _receive(db, ds.id, b.model_dump(exclude={"dataset_id", "source"}), b.source, actor)
    db.add(AuditLog(action="order_received", detail={"inbox_id": o.id, "source": o.source, "reference": o.reference, "already_received": seen}, actor=actor)); db.commit(); au.ENGINE.wake.set()
    return {**_inbox(db, o), "already_received": seen}


@router.put("/order-inbox/{oid}")
def correct_order(oid: int, b: OrderIn, db: Session = Depends(get_db), actor: str = AdminDep):
    """Answer the open questions and process the order again."""
    o = db.get(OrderInbox, oid)
    if not o:
        raise ApiError(404, "not_found", "That order is not in the inbox.")
    if o.order_id:
        raise ApiError(409, "already_planned", "This order already has a recommendation.")
    old, new = o.raw, b.model_dump(exclude={"reference"})
    o.raw, o.status, o.issues = {**old, **new}, "received", []
    n = db.scalar(select(func.count(AutomationRun.id)).where(AutomationRun.automation == "order_processing", AutomationRun.input["inbox_id"].as_integer() == oid)) + 2
    au.emit(db, "order.received", f"order:{oid}:{n}", o.dataset_id, {"inbox_id": oid}, actor)
    db.add(AuditLog(action="order_corrected", detail={"inbox_id": oid, "before": {k: old.get(k) for k in new if old.get(k) != new[k]}, "after": {k: v for k, v in new.items() if old.get(k) != v}}, actor=actor)); db.commit(); au.ENGINE.wake.set()
    return _inbox(db, o)


@router.post("/order-inbox/upload", status_code=201)
def upload_orders(file: UploadFile = File(...), dataset_id: int | None = None, db: Session = Depends(get_db), actor: str = AdminDep):
    """One row per order. Columns are recognised by name; the file itself is not kept."""
    import tempfile
    from pathlib import Path
    s, ext = get_settings(), Path(file.filename or "").suffix.lower()
    if ext not in ing.ALLOWED_EXT:
        raise ApiError(415, "unsupported_format", "Upload a CSV or Excel file.")
    data = file.file.read(s.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise ApiError(413, "file_too_large", f"The file is larger than {s.max_upload_mb} MB.")
    if ext == ".xlsx":
        safe_zip(data)
    ds = an.resolve_dataset(db, dataset_id)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / f"orders{ext}"
        p.write_bytes(data)
        df, _ = ing.read_table(p, None, 5000)
    norm = {ing._norm(c): c for c in df.columns}
    cols = {k: next((norm[ing._norm(n)] for n in names if ing._norm(n) in norm), None) for k, names in ORDER_COLUMNS.items()}
    miss = [k.replace("_", " ") for k in ("product", "destination", "quantity", "due_date") if not cols[k]]
    if miss:
        raise ApiError(422, "missing_columns", f"The file needs these columns: {', '.join(miss)}. Found: {', '.join(map(str, df.columns[:12]))}.")
    if len(df) > 200:
        raise ApiError(422, "too_many", "Upload at most 200 orders at a time.")
    digest, new, seen = ing.sha256(data)[:16], 0, 0
    for i, row in enumerate(df.to_dict("records"), 1):
        raw = {k: (None if c is None or pd.isna(row[c]) or not str(row[c]).strip() else str(row[c]).strip()[:200]) for k, c in cols.items()}
        if not any(raw[k] for k in ("product", "destination", "quantity")):
            continue
        raw["reference"] = (raw["reference"] or f"{digest}-row{i}")[:120]      # the same file twice is the same orders
        raw["priority"] = raw["priority"] or "normal"
        _, old = _receive(db, ds.id, raw, "file", actor)
        new, seen = new + (not old), seen + old
    db.add(AuditLog(action="orders_uploaded", detail={"file": (file.filename or "")[:200], "new": new, "already_received": seen}, actor=actor)); db.commit(); au.ENGINE.wake.set()
    return {"received": new, "already_received": seen}


# ---------- approvals and briefing ----------
def _waiting(db: Session, ds_id: int | None, people: bool = True) -> dict:
    """Everything a person still has to decide. Orders and savings keep their own records; this only brings them together."""
    states = ("proposed", "needs_analysis")
    oq = select(CustomerOrder).where(CustomerOrder.status.in_(states), CustomerOrder.is_demo.is_(False))
    dq = select(Decision).where(Decision.status.in_(states))
    if not people:
        dq = dq.where(Decision.category != "manpower")
    if ds_id:
        oq, dq = oq.where(CustomerOrder.dataset_id == ds_id), dq.where(Decision.dataset_id == ds_id)
    age = an.freshness(db, ds_id) if ds_id else None
    inboxed = {o.order_id: o for o in db.scalars(select(OrderInbox).where(OrderInbox.order_id.is_not(None)))}
    items = []
    for o in db.scalars(oq.order_by(CustomerOrder.id.desc()).limit(200)):
        r = o.result or {}
        p = r.get("plan") or {}
        items.append({"type": "order", "id": o.id, "status": o.status, "analysis": r.get("analysis"), "title": f"{o.quantity:,} {r.get('product', {}).get('name')} to {r.get('destination', {}).get('name')}", "action": " + ".join(f"{x['plant']} {x['units']:,}" for x in p.get("rows", [])), "value": p.get("landed"), "value_label": "delivered cost",
                      "contribution": p.get("contribution"), "due": o.due_date.isoformat() if o.due_date else None, "evidence": r.get("reasons", []), "risks": r.get("risks", []), "note": o.note, "confidence": (r.get("confidence") or {}).get("level"), "from": "Intelligent Order Processing" if o.id in inboxed else "Orders",
                      "data_type": (r.get("dataset") or {}).get("data_type"), "created_at": au.iso(o.created_at),
                      "plan_key": r.get("plan_key"), "freshness": age, "checks": r.get("checks") or [], "feasibility": r.get("feasibility"), "reserves": _reserves(p), "made_by": (o.request or {}).get("made_by"), "changes": r.get("changes") if o.status == "proposed" else None, "delivery": p.get("delivery_date"), "start": (r.get("request") or {}).get("start_date"), "expired": bool(o.due_date and o.due_date < au.today()), "solver": r.get("solver")})
    for d in db.scalars(dq.order_by(Decision.expected_saving.desc().nulls_last(), Decision.id).limit(200)):
        e = d.evidence or {}
        plant = d.category == "plant_action"
        items.append({"type": "decision", "id": d.id, "status": d.status, "analysis": e.get("analysis"), "kind": "Plant problem" if plant else "Corrective action" if d.category == "corrective_action" else "To check" if d.expected_saving is None else "Possible saving", "title": d.title, "action": e.get("action"), "value": e.get("cost_per_month") if plant else float(d.expected_saving) if d.expected_saving is not None else None,
                      "value_label": "cost of the problem a month, estimate" if plant else "estimated saving a year" if d.category in ("procurement", "manpower") else "estimated saving over the period", "period": e.get("period"), "period_text": savings.period_text(e.get("period")), "saving": savings.view(d), "freshness": age, "life": dc.life(d), "condition": dc.condition(d), "updates": e.get("updates") or [], "data_age_days": e.get("data_age_days"), "evidence": [*(e.get("evidence") or []), *([e["calculation"] + "."] if e.get("calculation") else [])],
                      "risks": [e["risk"]] if e.get("risk") else [], "confidence": e.get("confidence"), "from": dc.source(d), "run_id": e.get("automation_run"), "data_type": d.data_class, "created_at": au.iso(d.created_at)})
    return {"count": sum(i["status"] == "proposed" for i in items), "analysing": sum(i["status"] != "proposed" for i in items), "items": items}


def _why(db: Session, ds_id: int) -> list[dict]:
    """Why there are, or are not, proposals for this dataset: taken from what the last runs recorded."""
    out = []
    for key in ("plant_performance", "profit_leakage"):
        name = au.workflows()[key].name
        r = db.scalar(select(AutomationRun).where(AutomationRun.automation == key, AutomationRun.dataset_id == ds_id, AutomationRun.finished_at.is_not(None)).order_by(AutomationRun.id.desc()).limit(1))
        if not r:
            out.append({"name": name, "text": "Has not run on this dataset yet.", "run_id": None}); continue
        s = next((s for s in r.steps if s.key == "propose"), None)
        out.append({"name": name, "at": au.iso(r.finished_at), "run_id": r.id, "text": f"The last run failed. {r.error}" if r.status == "failed" else (s.summary or s.error) if s else "This run was made by an older version that could not propose anything. Run it again."})
    n = dict(db.execute(select(OrderInbox.status, func.count()).where(OrderInbox.dataset_id == ds_id).group_by(OrderInbox.status)).all())
    words = {"received": "being processed", "recommended": "planned and sent here", "needs_information": "waiting for more information", "cannot_fulfil": "not possible by the requested date"}
    out.append({"name": "Intelligent Order Processing", "run_id": None, "text": "Orders so far: " + ", ".join(f"{v} {words[k]}" for k, v in n.items()) + "." if n else "No customer order has been submitted for this dataset."})
    return out


def _reserves(p: dict) -> list[str]:
    """What an approval sets aside, in words: plant capacity, and line time, material and people where they are planned."""
    out = []
    for x in p.get("rows", []):
        out.append(f"{x['plant']}: capacity for {x['units']:,} units, ready on {al.say_day(x['ready_date'])}")
        if x.get("schedule"):
            h = sum((datetime.fromisoformat(s["end"]) - datetime.fromisoformat(s["start"])).total_seconds() for s in x["schedule"]) / 3600
            out.append(f"{x['plant']}: {h:,.1f} line hours on {', '.join(sorted({s['line'] for s in x['schedule']}))}")
        if x.get("materials"):
            out.append(f"{x['plant']}: material by recipe {x['recipe']['version']}, " + ", ".join(f"{m['needed']:,.0f} {m['unit']} {m['material']}" for m in x["materials"][:4]) + (f" and {len(x['materials']) - 4} more" if len(x["materials"]) > 4 else ""))
    return out


@router.get("/approvals")
def approvals(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    ds, names = an.resolve_dataset(db, dataset_id), au.dataset_names(db)
    other, people = {}, "workforce" in current(request).data
    for i, n in [*db.execute(select(CustomerOrder.dataset_id, func.count()).where(CustomerOrder.status == "proposed", CustomerOrder.is_demo.is_(False)).group_by(CustomerOrder.dataset_id)), *db.execute(select(Decision.dataset_id, func.count()).where(Decision.status == "proposed", *([] if people else [Decision.category != "manpower"])).group_by(Decision.dataset_id))]:
        if i and i != ds.id:
            other[i] = other.get(i, 0) + n
    return {**_waiting(db, ds.id, "workforce" in current(request).data), "dataset": ds.name, "data_type": ds.data_type, "why": _why(db, ds.id), "elsewhere": [{"dataset_id": i, "name": names[i][0], "count": n} for i, n in other.items()]}


@router.get("/approvals/count")
def approvals_count(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    ds, no = an.resolve_dataset(db, dataset_id), "workforce" not in current(request).data
    return {"running": db.scalar(select(func.count(AutomationRun.id)).where(AutomationRun.status.in_(("queued", "running")), AutomationRun.automation.in_(_may(request)))), "count": sum(db.scalar(select(func.count(m.id)).where(m.status == "proposed", m.dataset_id == ds.id, *([m.is_demo.is_(False)] if m is CustomerOrder else [m.category != "manpower"] if no else []))) for m in (CustomerOrder, Decision))}


@router.get("/briefing")
def briefing(request: Request, dataset_id: int | None = None, db: Session = Depends(get_db)):
    """What a manager should see first: what happened, what changed, what needs a decision, what to do next. Built only from finished runs."""
    ds, names, since = an.resolve_dataset(db, dataset_id), au.dataset_names(db), au.now_utc() - timedelta(hours=24)

    def last(key):
        return db.scalar(select(AutomationRun).where(AutomationRun.automation == key, AutomationRun.dataset_id == ds.id, AutomationRun.status.in_(("succeeded", "partial"))).order_by(AutomationRun.id.desc()).limit(1), execution_options={"populate_existing": True})      # a run can finish while this page is being put together
    perf, leak, wait = last("plant_performance"), last("profit_leakage"), _waiting(db, ds.id, "workforce" in current(request).data)
    recent = db.scalars(select(AutomationRun).where(AutomationRun.dataset_id == ds.id, AutomationRun.queued_at >= since, AutomationRun.automation.in_(_may(request)))).all()
    asks = db.scalars(select(OrderInbox).where(OrderInbox.dataset_id == ds.id, OrderInbox.status.in_(("needs_information", "cannot_fulfil"))).order_by(OrderInbox.id.desc()).limit(20)).all()
    todo = []
    gone = [i for i in wait["items"] if (i.get("condition") or {}).get("status") == "cleared"]
    ready = [i for i in wait["items"] if i["status"] == "proposed" and i not in gone]
    orders, saves, acts = [i for i in ready if i["type"] == "order"], [i for i in ready if i.get("kind") == "Possible saving"], [i for i in ready if i.get("kind") in ("Plant problem", "To check", "Corrective action")]
    if orders:
        o = min(orders, key=lambda x: x["due"] or "9999")
        todo.append({"text": f"Approve or reject {len(orders)} customer {'order' if len(orders) == 1 else 'orders'}. First due: {o['title']}.", "to": "/approvals"})
    if asks:
        todo.append({"text": f"{len(asks)} incoming {'order needs' if len(asks) == 1 else 'orders need'} your attention before planning can continue.", "to": "/automations/order_processing"})
    if gone:
        todo.append({"text": f"{len(gone)} {'proposal: its problem no longer shows' if len(gone) == 1 else 'proposals: their problems no longer show'} in the data. Review and close: {gone[0]['title'][0].lower() + gone[0]['title'][1:]}.", "to": f"/approvals?focus=decision{gone[0]['id']}&ds={ds.id}"})
    p_bad = [f for f in (perf.result["findings"] if perf else []) if not f["good"]]
    if acts:
        todo.append({"text": f"Decide on {len(acts)} {'problem' if len(acts) == 1 else 'problems'}. First: {acts[0]['title'][0].lower() + acts[0]['title'][1:]}.", "to": "/approvals"})
    elif p_bad and p_bad[0]["action"]:
        todo.append({"text": f"{p_bad[0]['plant']}: {p_bad[0]['action'][0].lower() + p_bad[0]['action'][1:]}", "to": f"/automations/runs/{perf.id}"})
    if saves:
        big = max(saves, key=lambda x: x["saving"]["per_year"] or 0)
        todo.append({"text": f"Decide on {len(saves)} proposed {'saving' if len(saves) == 1 else 'savings'}. Largest: {big['title']}, about {inr(big['saving']['per_year'] or big['value'])} a year.", "to": "/approvals"})
    n = iv.waiting(db, ds.id, rc.F(scope=current(request).plants, data=current(request).data))
    if n:
        todo.append({"text": f"Review {n} new {'investigation' if n == 1 else 'investigations'}: problems with evidence, waiting for an owner.", "to": "/investigations"})
    failed = [r for r in recent if r.status == "failed"]
    if failed:
        todo.append({"text": f"{len(failed)} automatic {'run' if len(failed) == 1 else 'runs'} failed in the last day. Check the reason and run again.", "to": f"/automations/runs/{failed[-1].id}"})
    brief = lambda r: None if not r else {"run_id": r.id, "headline": au.shown(r), "finished_at": au.iso(r.finished_at), "same_data": r.result.get("same_data"), "period": r.result.get("period"), "numbers": r.result.get("numbers"), "attention": r.result.get("attention", [])[:3],
                                          "new": [f["title"] for f in r.result.get("findings", []) if f["state"] == "new" and (r.automation != "profit_leakage" or f["key"].startswith("cost_up"))][:4], "limit": (r.result.get("limits") or [None])[0], "ai": r.result["ai"]["status"], "comments": r.result["ai"]["comments"][:2]}
    a = db.get(Automation, "plant_performance")
    watch = []
    for key, label, to in (("stock_watch", "Demand and stock", "/demand"), ("sustainability", "Sustainability", "/sustainability"), ("manpower_cost", "Manpower cost", "/manpower"), ("rc_downtime", "Machine downtime", "/root-cause"), ("rc_orders", "Late orders", "/root-cause"), ("rc_quality", "Quality defects", "/root-cause"), ("data_quality", "Data quality", "/data"), ("decision_tracking", "Work under way", "/decisions")):
        r = last(key) if key in _may(request) else None
        if r:
            bad = [f for f in r.result["findings"] if not f.get("good")]
            watch.append({"key": key, "label": label, "to": to, "run_id": r.id, "headline": r.headline, "finished_at": au.iso(r.finished_at), "problems": len(bad), "new": [f["title"] for f in bad if f.get("state") == "new"][:2]})
    ran: dict[str, int] = {}
    for r in recent:
        if r.status in ("succeeded", "partial") and r.automation in au.workflows():
            n = au.workflows()[r.automation].name; ran[n] = ran.get(n, 0) + 1
    live, ended = savings.of_dataset(db, ds.id, "workforce" in current(request).data)
    doing = [d for d in live if d.status in savings.RUNNING]
    today, ver = au.today(), savings.checks(db)
    done = [v for d in ended if (v := savings.realised(d, ver)) is not None]
    work = {"count": len(doing), "expected": savings.together(doing), "overdue": sum(bool(d.due_date and d.due_date < today) for d in doing), "waiting_value": max((savings.view(d)["per_year"] or 0 for d in live if d.status == "proposed"), default=0) or None,
            "achieved": sum(done) if done else None}
    if work["overdue"]:
        todo.append({"text": f"{work['overdue']} approved {'action is' if work['overdue'] == 1 else 'actions are'} past the finish date.", "to": "/decisions"})
    todo += [{"text": f"{w['new'][0]}.", "to": w["to"]} for w in watch if w["new"] and w["key"] in ("stock_watch", "sustainability", "manpower_cost", "data_quality")]
    return {"freshness": an.freshness(db, ds.id), "watch": watch, "ran": [{"name": k, "times": v} for k, v in sorted(ran.items())], "work": work, "dataset": names.get(ds.id, (None,))[0], "data_type": ds.data_type, "plants": brief(perf), "profit": brief(leak), "todo": todo[:6], "waiting": wait["count"],
            "last_day": {"runs": len(recent), "failed": len(failed), "orders": sum(r.automation == "order_processing" for r in recent)}, "next_run_at": au.iso(a.next_run_at) if a and a.enabled else None}
