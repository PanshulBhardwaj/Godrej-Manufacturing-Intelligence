"""Questions about the schedule, materials, approved orders and verified savings. Each answer is one calculation of the app, in a few sentences."""
from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy import select

from ..models import CustomerOrder, MaterialLot
from . import bizcal, planner, roi, timetable
from .allocation import allocate, inr
from .feasible import day, say_qty

ASKS = {
    "saved_really": r"\b(actually|really|verified|realis\w*|realiz\w*)\b.{0,40}\bsav|\bsav\w*\b.{0,40}\b(actually|really|verified|realised|realized|confirmed)\b|\b(recommendation|proposal|decision)s?\b.{0,40}\b(poor|badly|worst|failed|lost money|did not work)|\bperform\w* (poor|bad)ly",
    "order_block": r"\b(prevent\w*|block\w*|hold\w*|stop\w*|keep\w*)\b.{0,40}\border\b|\bwhy (can.?t|cannot|can not)\b.{0,30}\border\b|\border (no\.? ?|number |#)?\d+\b.{0,40}\b(possible|blocked|feasible|stuck)",
    "attention": r"\borders?\b.{0,30}\b(need|require|want)\w*\b.{0,20}\battention|\b(approved )?orders?\b.{0,30}\bno longer fit|\bpromise",
    "material_short": r"\bmaterials?\b.{0,40}\b(short|shortage|low|missing|enough|running|run out|reorder|left|reserved)|\b(short(age)?|enough|lack) (of )?.{0,20}\bmaterials?",
    "line_time": r"\b(capacity|hours?|time|room|space)\b.{0,40}\b(shifts?|lines?)\b|\b(shifts?|lines?)\b.{0,40}\b(capacity|free|left|remain\w*|spare|busy|booked)",
}
n0 = lambda v: f"{v:,.0f}"


def find(db, ds_id: int, low: str) -> str | None:
    k = next((k for k, rx in ASKS.items() if re.search(rx, low)), None)
    if k == "order_block" and not re.search(r"\d", low):
        return None
    if k == "material_short" and not db.scalar(select(MaterialLot.id).where(MaterialLot.dataset_id == ds_id, MaterialLot.active.is_(True)).limit(1)):
        return None                                        # the older stock counts may still answer it
    return k


def _plants(e):
    a = e.get("access")
    return a.plants if a else None


def _only(e, rows):
    ids = e.get("plant_ids") or []
    return [r for r in rows if r["plant_id"] in ids] if ids else rows


# ---------------- materials ----------------
def material(db, e, r):
    return timetable.materials(db, e["dataset_id"], _plants(e), money=False)


def material_say(e, d):
    rows = _only(e, d["rows"])
    bad = [x for x in rows if x["short"]]
    low = [x for x in rows if x["below_reorder"] and not x["short"]]
    head = f"{len(bad)} material{'s do' if len(bad) != 1 else ' does'} not cover the approved orders and the safety stock." if bad else "Every counted material covers the approved orders." + (f" {len(low)} {'are' if len(low) != 1 else 'is'} below the point to order again." if low else "")
    q = lambda x, k: say_qty(round(x[k], 2), x["unit"])
    return {"headline": head, "points": [f"{x['material']} at {x['plant']}: {q(x, 'on_hand')} counted, {q(x, 'reserved')} reserved, {q(x, 'safety_stock')} safety stock. {q(x, 'confirmed_incoming')} confirmed on the way." for x in (bad + low)[:5]],
            "table": {"columns": ["Material", "Plant", "Counted", "Reserved", "Free", "Last count"], "rows": [[x["material"], x["plant"], q(x, "on_hand"), q(x, "reserved"), q(x, "free"), x["counted_on"] or "–"] for x in (bad + low + [y for y in rows if y not in bad and y not in low])[:20]]},
            "assumptions": [d["note"]], "link": {"to": "/schedule?tab=materials", "label": "Open Materials"}}


# ---------------- time on lines ----------------
def time_left(db, e, r):
    q, today = e.get("asked", ""), bizcal.today()
    start = today + timedelta(days=1) if "tomorrow" in q else today
    n = 1 if re.search(r"today|tomorrow|this (evening|morning|night|shift)|\b(evening|morning|night)\b", q) and "week" not in q else 7
    b = timetable.board(db, e["dataset_id"], None, start, n, _plants(e))
    now, out = planner.datetime.fromisoformat(b["now"]), {}
    P = planner.datetime.fromisoformat
    for p in b["plants"]:
        for l in p["lines"]:
            for w in l["open"]:
                a, z = max(P(w["start"]), now), P(w["end"])
                if a < z:
                    used = sum(max(0.0, (min(z, P(x["end"])) - max(a, P(x["start"]))).total_seconds()) for x in l["work"])
                    k = (p["plant_id"], p["plant"], w["shift"])
                    o = out.setdefault(k, [0.0, 0.0]); o[0] += (z - a).total_seconds() / 3600; o[1] += used / 3600
    return {"set_up": b["set_up"], "from": start.isoformat(), "days": n, "rows": [{"plant_id": k[0], "plant": k[1], "shift": k[2], "open": v[0], "used": v[1], "free": max(0.0, v[0] - v[1])} for k, v in out.items()]}


def time_say(e, d):
    link = {"to": "/schedule", "label": "Open Production schedule"}
    if not d["set_up"]:
        return {"headline": "Lines and shifts are not set up, so free time per shift is not known.", "points": ["Add them under Set-up. Until then plans use the daily figures of each plant."], "link": {"to": "/setup", "label": "Open Set-up"}}
    q, rows = e.get("asked", ""), _only(e, d["rows"])
    named = [r for r in rows if r["shift"].lower() in q]
    rows = named or rows
    when = day(date.fromisoformat(d["from"])) if d["days"] == 1 else f"the 7 days from {day(date.fromisoformat(d['from']))}"
    if not rows:
        return {"headline": f"No line works in this time ({when}).", "points": [], "link": link}
    free = sum(r["free"] for r in rows)
    return {"headline": f"{n0(free)} line hours are free in {'the ' + named[0]['shift'] + ' shift' if named and len({r['shift'] for r in named}) == 1 else 'all shifts'} ({when}), of {n0(sum(r['open'] for r in rows))}.", "points": [],
            "table": {"columns": ["Plant", "Shift", "Free hours", "Booked hours"], "rows": [[r["plant"], r["shift"], f"{r['free']:.1f}", f"{r['used']:.1f}"] for r in sorted(rows, key=lambda r: -r["free"])]},
            "assumptions": ["Breaks, closed days, planned stops and the hours that have passed today are not counted.", "Free time on a line does not mean that people and material are there. A plan for an order checks that too."], "link": link}


# ---------------- approved orders ----------------
def attention(db, e, r):
    return timetable.conflicts(db, e["dataset_id"], _plants(e))


def attention_say(e, d):
    c = _only(e, d["conflicts"])
    n = len({x["order_id"] for x in c})
    return {"headline": f"{n} approved order{'s need' if n != 1 else ' needs'} attention." if n else "Every approved order still fits, and none is overdue.", "points": [x["text"] for x in c[:6]],
            "table": {"columns": ["Order", "Plant", "Problem", "From"], "rows": [[str(x["order_id"]), x["plant"], {"time": "Working time changed", "people": "Too few people", "material": "Material runs short", "late": "Overdue"}[x["kind"]], x["when"][:10]] for x in c[:20]]} if c else None,
            "assumptions": [d["note"]], "link": {"to": "/schedule", "label": "Open Production schedule"}}


def block(db, e, r):
    q = e.get("asked", "")
    m = re.search(r"\border\D{0,10}(\d+)", q) or re.search(r"(\d+)", q)
    o = db.get(CustomerOrder, int(m[1])) if m and len(m[1]) < 10 else None
    if o is None or o.dataset_id != e["dataset_id"]:
        return {"id": m and m[1], "found": False}
    if o.status not in ("proposed", "needs_analysis"):
        return {"id": o.id, "found": True, "status": o.status}
    f = allocate(db, {**(o.request or {}), "dataset_id": o.dataset_id, "due_date": o.due_date, "start_date": max(o.start_date, bizcal.today())}, exclude_order=o.id) if not (o.due_date and o.due_date < bizcal.today()) else None
    return {"id": o.id, "found": True, "status": o.status, "past": f is None, "quantity": o.quantity, "due": o.due_date and o.due_date.isoformat(), "plan": f and {"feasibility": f["feasibility"], "message": f.get("message"), "earliest": f.get("earliest_full_delivery"),
            "options": [{"plant": x["plant"], "units": x["available_units"], "holding": (x["holding"] or {}).get("text")} for x in f["options"]], "excluded": [{"plant": x["plant"], "why": x["reasons"][0]} for x in f["excluded"]]}}


def block_say(e, d):
    link = {"to": "/approvals", "label": "Open Approvals"}
    if not d["found"]:
        return {"headline": f"There is no order {d['id']} in this dataset.", "points": []}
    if d["status"] not in ("proposed", "needs_analysis"):
        return {"headline": f"Order {d['id']} is {d['status']}. Nothing is waiting.", "points": [], "link": {"to": "/allocation?tab=saved", "label": "Open Orders"}}
    if d["past"]:
        return {"headline": f"The delivery date of order {d['id']} has passed, so it cannot be approved.", "points": ["Make a new plan with a new date."], "link": link}
    p = d["plan"]
    f = p["feasibility"]
    head = f"Nothing blocks order {d['id']}. It waits for a decision." if f["status"] in ("verified", "conditional", "partial") else f"Order {d['id']} cannot be made as asked. {p['message']}"
    return {"headline": head, "points": [f["text"], *([f"The whole quantity can be delivered from {day(date.fromisoformat(str(p['earliest'])[:10]))}."] if p["earliest"] else [])],
            "table": {"columns": ["Plant", "Units in time", "What limits it"], "rows": [[x["plant"], n0(x["units"]), x["holding"] or ("Can do all of it" if x["units"] >= d["quantity"] else "Its daily limit and approved orders")] for x in p["options"]] + [[x["plant"], "0", x["why"]] for x in p["excluded"]]}, "link": link}


# ---------------- savings ----------------
def saved(db, e, r):
    a = e.get("access")
    return roi.report(db, e["dataset_id"], a is None or "workforce" in a.data)


def saved_say(e, d):
    v, rep, link = d["verified"], d["reported"], {"to": "/evidence?tab=savings", "label": "Open Proof of savings"}
    if re.search(r"poor|bad|worst|fail|lost|did not work", e.get("asked", "")):
        x = sorted((i for i in d["items"] if i["check"]), key=lambda i: i["check"]["net"]) or sorted((i for i in d["items"] if i["reported"] is not None and i["expected"] is not None), key=lambda i: i["reported"] - i["expected"])
        if not x:
            return {"headline": "No finished proposal has a result yet, so none can be judged.", "points": [], "link": link}
        i = x[0]
        say = f"{inr(i['check']['net'])} after costs, checked by finance" if i["check"] else f"{inr(i['reported'])} reported, against {inr(i['expected'])} expected"
        return {"headline": f"{i['title']} did worst: {say}.", "points": [], "table": {"columns": ["Proposal", "Expected", "Result"], "rows": [[i["title"], inr(i["expected"]) if i["expected"] is not None else "–", inr(i["check"]["net"]) if i["check"] else inr(i["reported"])] for i in x[:8]]}, "link": link}
    pts = [f"{rep['count']} finished proposal{'s' if rep['count'] != 1 else ''} report {inr(rep['value'])}. Finance has not checked that."] if rep["count"] else []
    if e.get("start") or re.search(r"last (month|week|year|quarter)|this (month|year)", e.get("asked", "")):
        pts.append("This is the total so far. Savings are checked per project, not per month.")
    if not v["count"]:
        return {"headline": "No saving has been verified by finance yet.", "points": pts or ["Estimates and approved proposals are not counted as savings."], "link": link}
    return {"headline": f"{inr(v['net'])} was really saved after costs, verified by finance on {v['count']} project{'s' if v['count'] != 1 else ''}.", "points": [f"Benefit {inr(v['benefit'])}, cost of the changes {inr(v['implementation_cost'])}.", *([f"{v['negative']} of them cost more than they brought."] if v["negative"] else []), *pts], "assumptions": [d["note"]], "link": link}


RUN = {
    "material_short": (material, material_say, "material_cover", "Material intelligence", "Comparing stock with approved orders", "Material counts and reservations", "What material is short, reserved or below the reorder point, per plant."),
    "line_time": (time_left, time_say, "line_time", "Production schedule", "Adding up free hours on the lines", "Lines, shifts and approved orders", "Free and booked hours per plant and shift."),
    "attention": (attention, attention_say, "promise_check", "Production schedule", "Checking approved orders against today's set-up", "Approved orders, shifts, stops, people and material", "Approved orders that no longer fit or are overdue."),
    "order_block": (block, block_say, "order_block", "Order allocation", "Calculating the order again", "The order, plant capacity and materials", "What keeps a waiting order from being made, plant by plant."),
    "saved_really": (saved, saved_say, "verified_savings", "Financial validation", "Reading the checks by finance", "Results checked by finance", "Savings that finance verified, and results that were only reported."),
}
