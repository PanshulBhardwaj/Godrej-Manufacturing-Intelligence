"""The promise check: do approved orders, waiting proposals and materials still fit what is on file today? It changes nothing."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from ..models import Automation, AutomationRun, CustomerOrder
from . import allocation as al
from . import analytics as an
from . import automation as au
from . import bizcal, readiness, timetable
from .automation import Ctx, Option, Step, Workflow
from .feasible import day, say_qty
from .solver import SOLVED
from .workflows import DAILY
from .workflows_ops import FAIL, _finding, _known, _report

WORD = {"time": "Working time changed", "people": "Too few people", "material": "Material runs short", "late": "Overdue"}


def pc_fits(c: Ctx) -> dict:
    r = timetable.conflicts(c.db, c.dataset_id)
    n = len({x["order_id"] for x in r["conflicts"]})
    return {**r, "summary": f"{n} approved order{'s' if n != 1 else ''} no longer fit{'s' if n == 1 else ''} or {'is' if n == 1 else 'are'} overdue." if n else "Every approved order still fits."}


def pc_waiting(c: Ctx) -> dict:
    """Waiting orders are calculated again on today's figures. The stored proposal stays as it is; approval shows the change again."""
    out, today = [], bizcal.today()
    q = select(CustomerOrder).where(CustomerOrder.dataset_id == c.dataset_id, CustomerOrder.status == "proposed", CustomerOrder.is_demo.is_(False)).order_by(CustomerOrder.due_date.is_(None), CustomerOrder.due_date, CustomerOrder.id)
    todo = c.db.scalars(q.limit(int(c.config["max_orders"]))).all()
    for o in todo:
        if o.due_date and o.due_date < today:
            out.append({"id": o.id, "state": "passed", "text": f"Its delivery date, {day(o.due_date)}, has passed."}); continue
        if not o.result or not o.result.get("plan"):
            continue
        try:
            f = al.allocate(c.db, {**(o.request or {}), "dataset_id": o.dataset_id, "due_date": o.due_date, "start_date": max(o.start_date, today)}, exclude_order=o.id)
        except an.ApiError as e:
            out.append({"id": o.id, "state": "error", "text": e.message}); continue
        if f["status"] not in SOLVED:
            out.append({"id": o.id, "state": "impossible", "text": f["message"]}); continue
        ch, material = al.compare(o.result, f)
        if material:
            out.append({"id": o.id, "state": "changed", "text": "; ".join(f"{x['what']}: {x['before']} → {x['after']}" for x in ch if x["material"])[:400]})
    n = c.db.scalar(select(func.count(CustomerOrder.id)).where(CustomerOrder.dataset_id == c.dataset_id, CustomerOrder.status == "proposed", CustomerOrder.is_demo.is_(False)))
    return {"rows": out, "checked": len(todo), "waiting": n, "summary": f"{len(todo)} waiting orders calculated again. {len(out)} changed." if todo else "No order is waiting."}


def pc_materials(c: Ctx) -> dict:
    r = timetable.materials(c.db, c.dataset_id, money=False)
    low = [x for x in r["rows"] if x["short"] or x["below_reorder"] or x["expired"] > 0]
    return {"rows": low, "all": len(r["rows"]), "summary": f"{len(low)} of {len(r['rows'])} materials need attention." if r["rows"] else "No material stock is set up."}


def pc_health(c: Ctx) -> dict:
    """Do the automations themselves work?"""
    now, out = au.now_utc(), []
    names = {k: w.name for k, w in au.workflows().items()}
    for a in c.db.scalars(select(Automation).where(Automation.enabled.is_(True))):
        if a.key not in names or a.key == "promise_check":
            continue
        last = c.db.scalars(select(AutomationRun).where(AutomationRun.automation == a.key, AutomationRun.dataset_id == c.dataset_id, AutomationRun.status.in_(("succeeded", "partial", "failed"))).order_by(AutomationRun.id.desc()).limit(3)).all()
        if last and last[0].status == "failed":
            out.append({"key": a.key, "text": f"{names[a.key]} failed the last {'time' if len([x for x in last if x.status == 'failed']) == 1 else 'times'} it ran: {(last[0].error or 'no reason recorded')[:200]}"})
        nx = a.next_run_at
        if nx is not None:
            nx = nx if nx.tzinfo else nx.replace(tzinfo=now.tzinfo)
            if now - nx > timedelta(hours=2):
                out.append({"key": a.key, "text": f"{names[a.key]} should have run {round((now - nx).total_seconds() / 3600)} hours ago."})
    return {"rows": out, "summary": f"{len(out)} automation problem{'s' if len(out) != 1 else ''}." if out else "All automations run as planned."}


def pc_report(c: Ctx) -> dict:
    fit, wait, mat, sick, seen, f = c.out["fits"], c.out.get("waiting") or {"rows": [], "waiting": 0, "checked": 0}, c.out.get("materials") or {"rows": [], "all": 0}, c.out.get("health") or {"rows": []}, _known(c), []
    put = lambda key, *a, **k: f.append(_finding(key, *a, new=key not in seen, **k))
    for x in fit["conflicts"]:
        put(f"{x['kind']}:{x['order_id']}:{x['plant_id']}", f"{WORD[x['kind']]}: order {x['order_id']}" if x["order_id"] else WORD[x["kind"]], [x["text"]], plant=x["plant"], plant_id=x["plant_id"],
            action={"time": "Open the schedule. Move the stop, or cancel the order and plan it again.", "people": "Add people to the shift, or plan the order again.", "material": "Ask for an earlier delivery, or plan the order again.", "late": "Mark it as completed, or find out what holds it up."}[x["kind"]])
    for x in wait["rows"]:
        put(f"waiting:{x['id']}:{x['state']}", {"passed": f"Order {x['id']} can no longer be approved", "impossible": f"Order {x['id']} is no longer possible", "changed": f"The plan of order {x['id']} has changed", "error": f"Order {x['id']} could not be calculated"}[x["state"]], [x["text"]], action="Open it under Approvals. Nothing is approved without you.")
    for x in mat["rows"]:
        put(f"mat:{x['plant_id']}:{x['material_id']}", f"{x['material']} at {x['plant']}: " + ("not enough for the approved orders and the safety stock" if x["short"] else "below the point to order again" if x["below_reorder"] else "some stock has expired"),
            [f"Counted {say_qty(x['on_hand'], x['unit'])}, reserved {say_qty(round(x['reserved'], 2), x['unit'])}, safety stock {say_qty(x['safety_stock'], x['unit'])}, confirmed on its way {say_qty(x['confirmed_incoming'], x['unit'])}."], plant=x["plant"], plant_id=x["plant_id"], action="Check with purchasing. This app does not place orders.")
    for x in sick["rows"]:
        put(f"auto:{x['key']}", "An automation needs a look", [x["text"]], action="Open Automations.")
    r = readiness.report(c.db, c.dataset_id)
    set_up = sum(p["level"] != "By day" for p in r["plants"])
    return _report(c, f"{len(f)} thing{'s' if len(f) != 1 else ''} to look at: approved orders, waiting orders and materials." if f else "Approved orders, waiting orders and materials all still fit.", [str(bizcal.today()), str(bizcal.today())],
                   numbers=[{"label": "Approved orders with times", "value": str(fit["orders"])}, {"label": "Do not fit any more", "value": str(len({x["order_id"] for x in fit["conflicts"]}))}, {"label": "Waiting for approval", "value": str(wait["waiting"])}, {"label": "Plants planned hour by hour", "value": f"{set_up} of {len(r['plants'])}"}],
                   findings=f, limits=["" if set_up else "No plant has its lines and shifts set up, so only dates and daily limits can be checked.", "" if mat["all"] else "No material stock is set up, so materials cannot be checked."],
                   assumptions=["Nothing was moved, approved, cancelled or ordered."])


PROMISE = Workflow("promise_check", "Promise Check", "Checks that approved orders still fit, before a customer notices.", "It compares every approved order with the shifts, stops, people and material on file now, calculates waiting orders again, looks for materials that run short, and checks that the other automations work.",
                   [Step("fits", "Check approved orders against today's set-up", "Production schedule", pc_fits, kind="check"), Step("waiting", "Calculate waiting orders again", "Order allocation", pc_waiting, kind="check", optional=True, timeout=600), Step("materials", "Check materials", "Material planning", pc_materials, kind="check", optional=True),
                    Step("health", "Check the other automations", "Automation service", pc_health, kind="check", optional=True), Step("report", "Write the report", "Report service", pc_report, ("fits",), ("waiting", "materials", "health"))],
                   {**DAILY, "time": "05:55"}, {"setup.changed": "Lines, shifts, materials or people were changed", "capacity.changed": "A capacity was changed"}, [Option("max_orders", "Waiting orders to calculate again", 40, "The ones due first.", lo=1, hi=200)],
                   ["Approved orders", "Lines, shifts and stops", "Material stock", "Waiting orders"], ["Orders that no longer fit", "Proposals that changed", "Materials to look at"], "Everything. It only reports.", FAIL)
