"""What if something goes wrong? Up to four situations side by side, on a copy of the open orders. Nothing real is changed.

How one situation is worked out:
  1. Open approved orders that the situation touches are taken out of the copy. All others stay where they are.
  2. They are planned again one after the other, urgent ones first, with the same calculation that real orders use, around everything that stayed.
  3. The same orders are planned again without the problem too. The difference in cost is therefore caused by the problem, and by nothing else.
An order that cannot be on time is planned as early as possible and shown as late. A plan can be sent to the approvals page. Approving it there records
the decision; it still changes no order."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CustomerOrder, Decision, Destination, OptimizationResult, OrderAllocation, Plant, Product, StaffGroup, WorkShift
from . import allocation as al
from . import analytics as an
from . import bizcal, planner, worlds
from .analytics import ApiError
from .feasible import day, names
from .solver import SOLVED

KIND, MOST = "disruption", 30
URGENT = {"critical": 0, "high": 1, "normal": 2}
TYPES = {"plant": "A plant stops", "speed": "A plant makes less", "line": "A line stops", "material_late": "Material arrives late", "material_lost": "Material is lost or blocked", "people": "People are missing", "freight": "Truck prices rise", "route": "A route is closed", "transit": "Trucks take longer", "cost": "Making costs rise", "rejects": "More units are rejected", "demand": "Customers want more", "extra_shift": "An extra shift is added", "rush_order": "An urgent order comes in"}


def _open(db: Session, ds: int, today: date) -> list[CustomerOrder]:
    q = select(CustomerOrder).where(CustomerOrder.dataset_id == ds, CustomerOrder.status == "approved", CustomerOrder.id.in_(select(OrderAllocation.order_id).where(OrderAllocation.production_end >= today)))
    return sorted(db.scalars(q), key=lambda o: (URGENT.get(o.priority, 2), o.due_date or date.max, o.id))


def options(db: Session, dataset_id: int | None) -> dict:
    ds = an.resolve_dataset(db, dataset_id)
    R = planner.load(db, ds.id)
    no = {}
    if not R.lines:
        no["line"] = "No production lines are set up."
    if not R.recipes or not (R.lots or R.waiting):
        no["material_late"] = no["material_lost"] = "No recipes and material stock are set up."
    if not R.staff:
        no["people"] = "No people per shift are set up."
    if not R.shifts:
        no["extra_shift"] = "No shifts are set up."
    P = {p.id: p.name for p in db.scalars(select(Plant).where(Plant.status == "Operational").order_by(Plant.name))}
    return {"types": [{"key": k, "label": v, "possible": k not in no, "why_not": no.get(k)} for k, v in TYPES.items()], "plants": [{"id": k, "name": v} for k, v in P.items()], "lines": [{"id": l.id, "plant_id": l.plant_id, "name": l.name} for l in R.lines.values()],
            "materials": [{"id": m.id, "name": m.name} for m in R.materials.values()], "products": [{"id": i, "name": n} for i, n in db.execute(select(Product.id, Product.name).order_by(Product.name))], "destinations": [{"id": i, "name": n} for i, n in db.execute(select(Destination.id, Destination.name).order_by(Destination.name))],
            "open_orders": len(_open(db, ds.id, bizcal.today())), "today": bizcal.today().isoformat()}


# ---------------- putting a problem into a world ----------------
def _need(c: dict, *keys):
    miss = [k for k in keys if c.get(k) is None]
    if miss:
        raise ApiError(422, "incomplete", f"“{TYPES[c['type']]}” also needs: {', '.join(k.removesuffix('_id').replace('_', ' ') for k in miss)}.")


def apply(W: worlds.World, c: dict, name: dict, orders: list) -> tuple[str, set]:
    """Change the copy. Returns the problem in words, and the orders it touches."""
    R, t, today = W.R, c["type"], W.R.now.date()
    a, b = c.get("date_from") or today, c.get("date_to") or c.get("date_from") or today + timedelta(days=365)
    if b < a:
        raise ApiError(422, "bad_dates", "The problem ends before it starts.")
    when = f"on {day(a)}" if a == b else f"from {day(a)} to {day(b)}" if c.get("date_to") else f"from {day(a)}"
    pid = c.get("plant_id")
    if pid is not None and pid not in name:
        raise ApiError(404, "not_found", "This plant does not exist.")
    at = {i for i, o, rows in orders for x in rows if x[0] == pid and x[1] >= a and o.start_date <= b}
    if t in ("plant", "speed"):
        _need(c, "plant_id", *(["percent"] if t == "speed" else []))
        left = 0.0 if t == "plant" else max(0.0, 1 - c["percent"] / 100)
        R.slow = [*R.slow, (pid, None, a, b, left)]
        return (f"{name[pid]} stops {when}" if t == "plant" else f"{name[pid]} makes {c['percent']:g}% less {when}"), at
    if t == "line":
        _need(c, "line_id")
        l = R.lines.get(c["line_id"])
        if l is None:
            raise ApiError(404, "not_found", "This line does not exist.")
        R.slow = [*R.slow, (l.plant_id, l.id, a, b, 0.0)]
        return f"{l.name} at {name[l.plant_id]} stops {when}", {s.order_id for s in R.slots.get(l.id, ()) if s.starts_at.date() <= b and s.ends_at.date() >= a and s.ends_at > R.now} & {i for i, *_ in orders}
    if t in ("material_late", "material_lost"):
        _need(c, "material_id", "days" if t == "material_late" else "percent")
        m = R.materials.get(c["material_id"])
        if m is None:
            raise ApiError(404, "not_found", "This material is not used by any approved recipe.")
        keys = [k for k in R.lots if k[1] == m.id and (pid is None or k[0] == pid)]
        for k in keys:
            R.lots[k] = [(e, u + timedelta(days=c["days"]), q, True) if t == "material_late" and inc else (e, u, q * max(0.0, 1 - c["percent"] / 100), False) if t == "material_lost" and not inc else (e, u, q, inc) for e, u, q, inc in R.lots[k]]
        where = f" at {name[pid]}" if pid else ""
        plants = {k[0] for k in keys}
        return (f"{m.name}{where}: deliveries come {c['days']} days late" if t == "material_late" else f"{c['percent']:g}% of the stock of {m.name}{where} cannot be used"), {i for i, o, rows in orders for x in rows if x[0] in plants and m.id in x[3]}
    if t == "people":
        _need(c, "plant_id", "percent")
        R.staff = {**R.staff, pid: [StaffGroup(plant_id=g.plant_id, shift_id=g.shift_id, skill=g.skill, people=max(0, int((g.people - g.absent) * (1 - min(100, c["percent"]) / 100))), absent=0, valid_from=g.valid_from, valid_to=g.valid_to, cost_hour=g.cost_hour) for g in R.staff.get(pid, ())]}
        if not R.staff[pid]:
            raise ApiError(422, "no_people", f"No people are set up for {name[pid]}.")
        return f"{c['percent']:g}% fewer people at {name[pid]}, for the whole period", at
    if t in ("cost", "rejects"):
        _need(c, "percent")
        if t == "cost":
            W.cost[pid] = W.cost.get(pid, 1.0) * (1 + c["percent"] / 100)
        else:
            W.rejects[pid] = W.rejects.get(pid, 0.0) + min(c["percent"], 95) / 100
        return (f"Making costs{f' at {name[pid]}' if pid else ''} rise by {c['percent']:g}%" if t == "cost" else f"{c['percent']:g} more of every 100 units are rejected{f' at {name[pid]}' if pid else ''}"), {i for i, o, rows in orders if pid is None or any(x[0] == pid for x in rows)}
    if t == "demand":
        _need(c, "percent")
        return f"Every open order grows by {c['percent']:g}%", {i for i, *_ in orders}
    if t == "extra_shift":
        _need(c, "plant_id")
        first = next((s for s in R.shifts.get(pid, ()) if not s.overtime), None)
        if first is None:
            raise ApiError(422, "no_shifts", f"No shifts are set up for {name[pid]}.")
        last = max(R.shifts[pid], key=lambda s: planner.span(today, s.start, s.end)[1])
        h = min(8, 24 - sum((planner.span(today, s.start, s.end)[1] - planner.span(today, s.start, s.end)[0]).total_seconds() / 3600 for s in R.shifts[pid] if s.line_id is None and not s.overtime))
        if h < 1:
            raise ApiError(422, "no_room", f"{name[pid]} works around the clock already.")
        end = (planner.span(today, last.start, last.end)[1] + timedelta(hours=h)).strftime("%H:%M")
        R.shifts = {**R.shifts, pid: [*R.shifts[pid], WorkShift(id=-1, plant_id=pid, name="Extra shift", start=last.end, end=end, weekdays=first.weekdays, rate_pct=100, overtime=False, valid_from=a, valid_to=c.get("date_to"))]}
        if R.staff.get(pid):                                # the extra shift needs people of its own. Those of the first shift are assumed, and said
            R.staff = {**R.staff, pid: [*R.staff[pid], *(StaffGroup(plant_id=pid, shift_id=-1, skill=g.skill, people=g.people, absent=g.absent) for g in R.staff[pid] if g.shift_id == first.id)]}
        return f"{name[pid]} works an extra shift {last.end} to {end} {when}, with as many people as in {first.name}", at
    if t == "freight":
        _need(c, "percent")
        W.freight[pid] = W.freight.get(pid, 1.0) * (1 + c["percent"] / 100)
        return f"Truck prices{f' from {name[pid]}' if pid else ''} rise by {c['percent']:g}%", {i for i, o, rows in orders if pid is None or any(x[0] == pid for x in rows)}
    if t == "transit":
        _need(c, "days")
        W.transit[pid] = W.transit.get(pid, 0) + c["days"]
        return f"Trucks{f' from {name[pid]}' if pid else ''} take {c['days']} days longer", {i for i, o, rows in orders if pid is None or any(x[0] == pid for x in rows)}
    if t == "route":
        _need(c, "plant_id")
        city = c.get("destination_id")
        W.no_route = W.no_route | {pid if city is None else (pid, city)}
        return f"Nothing can be sent from {name[pid]}" + (" to one city" if city else ""), {i for i, o, rows in orders if any(x[0] == pid for x in rows) and (city is None or o.destination_id == city)}
    _need(c, "product_id", "destination_id", "quantity", "due_date")
    return f"An urgent order of {c['quantity']:,} units, due {day(c['due_date'])}", set()


# ---------------- planning again ----------------
def _plan(db, W, ds, o, qty, sc, today) -> dict:
    """One order in the copy. On time if possible, otherwise as early as possible."""
    due = o["due"] + timedelta(days=sc["extra_days"]) if o["due"] else None
    req = {"dataset_id": ds, "product_id": o["product_id"], "destination_id": o["destination_id"], "quantity": qty, "start_date": max(today, o["start"]), "due_date": due, "priority": o["priority"], "allow_overtime": sc["allow_overtime"]}
    late, r = False, None
    if due is None or due >= req["start_date"]:
        r = al.allocate(db, req, sim=W)
    if r is None or r["status"] not in SOLVED:
        late, why = True, (r or {}).get("message") or "The date has passed."
        r = al.allocate(db, {**req, "due_date": None, "priority": "normal", "objective": "fastest"}, sim=W)
        if r["status"] not in SOLVED:
            return {"ok": False, "why": why}
    W.add(o["product_id"], r, o["id"])
    p = r["plan"]
    return {"ok": True, "late": bool(late and o["due"]), "split": {x["plant"]: x["units"] for x in p["rows"]}, "delivery": str(p["delivery_date"])[:10], "landed": p["landed"], "freight": p["logistics"], "value": p["revenue"], "overtime_hours": sum(x.get("overtime_hours") or 0 for x in p["rows"])}


def _round(db, W, ds, todo, sc, today) -> dict[int, dict]:
    return {o["id"]: _plan(db, W, ds, o, o["left"], sc, today) for o in todo}


def compare(db: Session, dataset_id: int | None, scenarios: list[dict], actor: str, keep: bool = True) -> dict:
    ds, today = an.resolve_dataset(db, dataset_id), bizcal.today()
    name, prod, city = planner.plants_known(db), dict(db.execute(select(Product.id, Product.name)).all()), dict(db.execute(select(Destination.id, Destination.name)).all())
    O = _open(db, ds.id, today)
    if len({s["name"].strip().lower() for s in scenarios}) < len(scenarios):
        raise ApiError(422, "same_name", "Give every situation its own name.")
    R0 = planner.load(db, ds.id)
    done = al._still_to_make(db, ds.id, R0.now) if R0.lines else {}
    from ..models import MaterialReservation
    uses: dict = {}
    for oid, p, m in db.execute(select(MaterialReservation.order_id, MaterialReservation.plant_id, MaterialReservation.material_id).where(MaterialReservation.needed_on >= today).distinct()):
        uses.setdefault((oid, p), set()).add(m)
    alloc: dict = {}
    for x in db.scalars(select(OrderAllocation).where(OrderAllocation.order_id.in_([o.id for o in O]))):
        alloc.setdefault(x.order_id, []).append((x.plant_id, x.production_end, x.units, uses.get((x.order_id, x.plant_id), set())))
    orders = [(o.id, o, alloc.get(o.id, [])) for o in O]
    info = {}
    for i, o, rows in orders:
        p = (o.result or {}).get("plan") or {}
        left = sum(max(0, round(n * done.get((i, pid), 1.0))) for pid, _, n, _ in rows)
        info[i] = {"id": i, "product_id": o.product_id, "destination_id": o.destination_id, "product": prod.get(o.product_id), "destination": city.get(o.destination_id), "quantity": o.quantity, "left": left, "due": o.due_date, "start": o.start_date, "priority": o.priority if o.priority in al.SAFETY_DAYS else "normal", "split": {name.get(pid): n for pid, _, n, _ in rows}, "delivery": str(p.get("delivery_date") or "")[:10] or None}
    out, memo = [], {}
    for sc in scenarios:
        T0, touched, words, rush = worlds.of_today(db, ds.id, None, memo), set(), [], []
        for c in sc["cases"]:
            w, hit = apply(T0, c, name, orders); words.append(w); touched |= hit
            if c["type"] == "rush_order":
                if c["product_id"] not in prod or c["destination_id"] not in city:
                    raise ApiError(404, "not_found", "The product or the city of the urgent order does not exist.")
                rush.append({"id": -1 - len(rush), "product_id": c["product_id"], "destination_id": c["destination_id"], "product": prod[c["product_id"]], "destination": city[c["destination_id"]], "quantity": c["quantity"], "left": c["quantity"], "due": c["due_date"], "start": today, "priority": "normal", "split": {}, "delivery": None, "new": True})
        grow = 1.0
        for c in sc["cases"]:
            grow *= 1 + c["percent"] / 100 if c["type"] == "demand" else 1
        changed = lambda base: (lambda W: ([apply(W, c, name, orders) for c in sc["cases"]], W)[1])(base)
        res, moved_for_rush = {}, False
        W = changed(worlds.of_today(db, ds.id, touched, memo))
        for r in rush:
            probe = _plan(db, W.copy(), ds.id, r, r["left"], sc, today)
            if (not probe["ok"] or probe["late"]) and len(info) > len(touched):
                moved_for_rush = True                          # it does not fit behind the others: work that has not been promised earlier has to give way
        if moved_for_rush:
            touched = set(info)
            W = changed(worlds.of_today(db, ds.id, touched, memo))
        todo = [info[i] for i in info if i in touched and info[i]["left"] > 0]
        cut = todo[MOST:]
        if cut:                                                # too many for one answer: the least urgent ones stay where they are
            stay = {o["id"] for o in cut}; todo = todo[:MOST]
            W = changed(worlds.of_today(db, ds.id, touched - stay, memo))
        more = [{**o, "left": round(o["left"] * grow)} for o in todo] if grow != 1 else todo
        res = _round(db, W, ds.id, rush + more, sc, today)
        plain = {"allow_overtime": False, "extra_days": 0}
        N = worlds.of_today(db, ds.id, {o["id"] for o in todo}, memo)
        normal = _round(db, N, ds.id, todo, plain, today)
        rows = []
        for o in rush + more:
            n, b = res[o["id"]], normal.get(o["id"])
            delta = n["landed"] - b["landed"] if n["ok"] and b and b["ok"] else None
            due = o["due"].isoformat() if o["due"] else None
            state = "impossible" if not n["ok"] else "late" if due and n["delivery"] > due else "later" if o["delivery"] and n["delivery"] > o["delivery"] else "moved" if o["split"] and set(n["split"]) != set(o["split"]) else "ok"
            rows.append({"order_id": None if o.get("new") else o["id"], "new": bool(o.get("new")), "product": o["product"], "destination": o["destination"], "quantity": o["left"], "due_date": due, "priority": o["priority"], "before": {"split": o["split"], "delivery": o["delivery"]}, "after": {k: n.get(k) for k in ("split", "delivery", "landed", "overtime_hours")} if n["ok"] else None,
                         "state": state, "why": n.get("why"), "cost_change": delta})
        hit = [res[o["id"]] for o in rush + more if res[o["id"]]["ok"] and res[o["id"]].get("late")]
        gone = [(o, normal.get(o["id"])) for o in more if not res[o["id"]]["ok"]]
        worth = [n["value"] for n in hit if n["value"]] + [b["value"] for _, b in gone if b and b["ok"] and b["value"]]
        fr = [res[o["id"]]["freight"] - normal[o["id"]]["freight"] for o in more if res[o["id"]]["ok"] and normal[o["id"]]["ok"]]
        cost = [r["cost_change"] for r in rows if r["cost_change"] is not None]
        sales = [res[o["id"]]["value"] - normal[o["id"]]["value"] for o in more if res[o["id"]]["ok"] and normal[o["id"]]["ok"] and res[o["id"]]["value"] is not None and normal[o["id"]]["value"] is not None]
        sales = sum(sales) if any(c["type"] == "demand" for c in sc["cases"]) and sales and len(sales) == len(cost) else None
        cnt = lambda k: sum(r["state"] == k for r in rows)
        out.append({"name": sc["name"].strip(), "problem": words, "allow_overtime": sc["allow_overtime"], "extra_days": sc["extra_days"], "orders": rows, "touched": len(todo), "not_touched": len(info) - len(todo), "not_planned": len(cut), "late": cnt("late"), "impossible": cnt("impossible"), "later": cnt("later"), "moved": cnt("moved"),
                    "cost_change": sum(cost) if cost else (0.0 if not rows else None), "cost_known": len(cost), "sales_change": sales, "units": sum(r["quantity"] for r in rows), "at_risk_value": sum(worth) if worth else (0.0 if not hit and not gone else None), "extra_freight": sum(fr) if fr else None,
                    "normal_again": max((r["after"]["delivery"] for r in rows if r["after"] and r["state"] in ("late", "later")), default=None), "new_order_cost": sum(res[r["id"]]["landed"] for r in rush if res[r["id"]]["ok"]) if rush else None, "text": _say(words, rows, cost, len(cut), moved_for_rush, sales, any(c["type"] == "demand" for c in sc["cases"]))})
    best = min(range(len(out)), key=lambda i: (out[i]["impossible"], out[i]["late"], out[i]["cost_change"] if out[i]["cost_change"] is not None else 1e18)) if len(out) > 1 else None
    res = an._clean({"kind": KIND, "dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "today": today.isoformat(), "open_orders": len(info), "scenarios": out, "best": best,
                     "best_text": f"“{out[best]['name']}” has the fewest late orders, and then the lowest extra cost." if best is not None else None,
                     "notes": ["This is a calculation on a copy. No order, reservation or schedule was changed.", "The extra cost compares the same orders planned again with and without the problem, at today's figures.", *(["Without lines, shifts and materials set up, the plants are planned by day."] if not R0.lines else [])]})
    if not keep:
        return res
    x = OptimizationResult(dataset_id=ds.id, request=an._clean({"kind": KIND, "actor": actor, "scenarios": scenarios}), result=res); db.add(x); db.commit()
    return {**res, "id": x.id, "created_at": x.created_at.isoformat()}


def _say(words, rows, cost, cut, gave_way, sales=None, demand=False) -> str:
    if not rows:
        return "No open order is touched. There is nothing to move."
    n, late, no = len(rows), sum(r["state"] == "late" for r in rows), sum(r["state"] == "impossible" for r in rows)
    t = f"{n} order{'s' if n > 1 else ''} had to be planned again. " + ("All can still be on time." if not late and not no else " ".join(x for x in (f"{late} would be late." if late else "", f"{no} cannot be made at all." if no else "") if x))
    if gave_way:
        t += " Other open orders were planned again to make room for the urgent one."
    if demand and cost and abs(sum(cost)) >= 1:
        t += f" Making and sending the changed quantity costs {al.inr(abs(sum(cost)))} {'more' if sum(cost) > 0 else 'less'}" + (f", and brings {al.inr(abs(sales))} {'more' if sales > 0 else 'less'} in sales" if sales else "") + "."
    elif cost and abs(sum(cost)) >= 1:
        t += f" The problem costs about {al.inr(abs(sum(cost)))} {'more' if sum(cost) > 0 else 'less'}."
    return t + (f" {cut} less urgent orders were left where they are." if cut else "")


# ---------------- saved comparisons, and the way to a decision ----------------
def saved(db: Session, dataset_id: int | None) -> list[dict]:
    ds = an.resolve_dataset(db, dataset_id)
    q = select(OptimizationResult).where(OptimizationResult.dataset_id == ds.id).order_by(OptimizationResult.id.desc()).limit(300)
    return [{"id": r.id, "created_at": r.created_at.isoformat(), "by": (r.request or {}).get("actor"), "scenarios": [{k: s[k] for k in ("name", "late", "impossible", "cost_change", "touched")} for s in r.result["scenarios"]]} for r in db.scalars(q) if (r.result or {}).get("kind") == KIND][:30]


def one(db: Session, rid: int) -> dict:
    r = db.get(OptimizationResult, rid)
    if r is None or (r.result or {}).get("kind") != KIND:
        raise ApiError(404, "not_found", "This comparison does not exist.")
    return {**r.result, "id": r.id, "created_at": r.created_at.isoformat()}


def asked(db: Session, rid: int, i: int) -> dict:
    """The situation as it was entered, to work it out again."""
    s = db.get(OptimizationResult, rid).request["scenarios"][i]
    return {**s, "cases": [{k: date.fromisoformat(v) if v and k in ("due_date", "date_from", "date_to") else v for k, v in c.items()} for c in s["cases"]]}


def propose(db: Session, rid: int, i: int, actor: str) -> dict:
    x = one(db, rid)
    if i >= len(x["scenarios"]):
        raise ApiError(404, "not_found", "This situation does not exist.")
    if date.fromisoformat(x["today"]) < bizcal.today() - timedelta(days=1):
        raise ApiError(409, "old", "This comparison is more than a day old. Work it out again first.")
    s = x["scenarios"][i]
    mark = f"what-if:{rid}:{i}"
    if any((d.evidence or {}).get("finding") == mark for d in db.scalars(select(Decision).where(Decision.category == "what_if"))):
        raise ApiError(409, "already_there", "This plan is on the approvals page already.")
    move = [r for r in s["orders"] if r["after"] and (r["new"] or r["after"]["split"] != r["before"]["split"] or r["after"]["delivery"] != r["before"]["delivery"])]
    if not move:
        raise ApiError(409, "nothing_to_do", "This situation needs no change, so there is nothing to approve.")
    say = lambda r: (f"Order {r['order_id']}" if r["order_id"] else "New order") + f" ({r['product']} to {r['destination']}): " + " + ".join(f"{k} {v:,}" for k, v in r["after"]["split"].items()) + f", delivered {day(date.fromisoformat(r['after']['delivery']))}"
    d = Decision(title=f"Plan for: {names(s['problem'])}"[:300], category="what_if", dataset_id=x["dataset"]["id"], data_class=x["dataset"]["data_type"], status="proposed",
                 evidence={"problem": ". ".join(s["problem"]) + ".", "evidence": [say(r) for r in move[:12]] + ([f"And {len(move) - 12} more."] if len(move) > 12 else []), "action": f"If this happens, plan {len(move)} order{'s' if len(move) > 1 else ''} again as listed. After approval, cancel and re-enter each order on its own page. The app changes nothing by itself.",
                           "calculation": s["text"], "risk": "It is based on today's orders and set-up. Work it out again if it is not carried out within a day.", "assumptions": x["notes"], "confidence": "low" if x["dataset"]["data_type"] == "simulated" else "medium", "finding": mark},
                 history=[{"at": bizcal.today().isoformat(), "status": "proposed", "by": actor, "reason": f"From what-if comparison {rid}"}])
    db.add(d); db.commit()
    return {"decision_id": d.id}
