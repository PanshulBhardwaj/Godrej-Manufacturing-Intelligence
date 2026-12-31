"""Order allocation by TOTAL LANDED COST (mixed-integer programme, OR-Tools SCIP).

Reuses recommend.recommend() for the eligibility + quality gates and the plant history, so there is one definition of
"eligible plant" in the product. What is added here: destination, freight, transit time, order book and contribution.

  x_i  good units delivered from plant i (integer)      n_i  trucks from plant i (integer)      y_i  plant used (0/1)
  min  sum( cost_per_good_unit_i * x_i  +  truck_cost_i * n_i  +  setup * y_i )
  s.t. sum(x_i) = quantity ; x_i <= free good-unit capacity before (deadline - transit_i - safety days) * y_i ;
       x_i <= units_per_truck * n_i ; optional minimum batch.

Good units: a plant rejecting r% must make x/(1-r) units, so both cost and capacity are stated per GOOD unit.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, timedelta
from decimal import Decimal

from ortools.linear_solver import pywraplp
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from ..models import AuditLog, OrderInbox, CapacityLock, CustomerOrder, Decision, Destination, MaterialReservation, OrderAllocation, OrderApproval, Plant, PlantProduct, Product, ProductionRecord, ScheduleSlot, Setting, StockRecord
from . import analytics as an
from . import logistics as lg
from . import access, bizcal, feasible, planner
from . import public_rates as pr
from . import recommend as rc
from .analytics import ApiError
from .logistics import D, money
from .solver import SOLVED, NoAnswer, Plan, outcome

SAFETY_DAYS = {"normal": 0, "high": 2, "critical": 4}
OBJECTIVES = {"landed": "Lowest total landed cost", "fastest": "Earliest delivery", "quality": "Fewest expected rejects"}
HORIZON = 90
ACTIVE = ("approved",)


# ---------------- order book ----------------
def book_complete(db: Session, dataset_id: int) -> bool:
    row = db.get(Setting, "order_book_complete")
    return bool(row and row.value.get(str(dataset_id)))


def set_book_complete(db: Session, dataset_id: int, complete: bool) -> None:
    row = db.get(Setting, "order_book_complete")
    val = {**(row.value if row else {}), str(dataset_id): bool(complete)}
    if row:
        row.value = val
    else:
        db.add(Setting(key="order_book_complete", value=val))
    db.flush()


def committed_units(db: Session, dataset_id: int, start: date, exclude_order: int | None = None, now=None) -> dict[int, list]:
    """plant_id -> [(production_end, good units, product_id)] of approved orders, of every product, whose production has not ended before `start`.

    now: for orders with times on lines, only the part that is still to be made counts."""
    left = _still_to_make(db, dataset_id, now) if now else {}
    q = (select(OrderAllocation.plant_id, OrderAllocation.production_end, OrderAllocation.units, CustomerOrder.product_id, CustomerOrder.id)
         .join(CustomerOrder, CustomerOrder.id == OrderAllocation.order_id)
         .where(CustomerOrder.dataset_id == dataset_id, CustomerOrder.status.in_(ACTIVE), OrderAllocation.production_end >= start))
    if exclude_order:
        q = q.where(CustomerOrder.id != exclude_order)
    out: dict[int, list] = {}
    for pid, end, units, prod, oid in db.execute(q):
        out.setdefault(pid, []).append((end, units * left.get((oid, pid), 1.0), prod))
    return out


def _still_to_make(db: Session, dataset_id: int, now) -> dict[tuple, float]:
    """(order, plant) -> share of an approved order whose time on the lines has not passed."""
    S, all_, todo = ScheduleSlot, {}, {}
    from ..models import ProductionLine
    for oid, pid, a, b, n in db.execute(select(S.order_id, ProductionLine.plant_id, S.starts_at, S.ends_at, S.units).join(ProductionLine, ProductionLine.id == S.line_id).join(CustomerOrder, CustomerOrder.id == S.order_id)
                                        .where(CustomerOrder.dataset_id == dataset_id, CustomerOrder.status.in_(ACTIVE), S.kind == "make")):
        k, open_ = (oid, pid), 1.0 if a >= now else max(0.0, (b - now) / (b - a)) if b > a else 0.0
        all_[k] = all_.get(k, 0.0) + n; todo[k] = todo.get(k, 0.0) + n * open_
    return {k: todo[k] / v for k, v in all_.items() if v > 0}


def _plant_rates(db: Session, dataset_id: int, frm, to, complete: bool) -> tuple[dict, dict, dict]:
    """What the plant-wide daily limit has to be shared by.

    limit[plant] = units a day the whole plant can still start: the registered limit, less its regular load when the order book is not complete.
    good[(plant, product)] = good units that come out of one unit of that limit (time lost to downtime and rejects)."""
    R, reg = ProductionRecord, {p.id: p.registered_capacity_units_per_day for p in db.scalars(select(Plant))}
    span = (R.dataset_id == dataset_id, R.date >= frm, R.date <= to)
    good = {}
    for pid, prod, made, rej, sched, down in db.execute(select(R.plant_id, R.product_id, func.sum(R.produced_qty), func.sum(R.rejected_qty), func.sum(R.scheduled_hours), func.sum(R.downtime_hours)).where(*span).group_by(R.plant_id, R.product_id)):
        g = (1 - float(rej or 0) / float(made) if made else 1.0) * (1 - float(down or 0) / float(sched) if sched else 1.0)
        good[(pid, prod)] = g if g > 0 else 1.0
    load, usual = {}, {}
    if not complete:
        one = select(R.plant_id, R.product_id, R.date, func.sum(func.coalesce(R.planned_qty, R.produced_qty)).label("n")).where(*span).group_by(R.plant_id, R.product_id, R.date).subquery()
        usual = {(a, b): float(n or 0) for a, b, n in db.execute(select(one.c.plant_id, one.c.product_id, func.avg(one.c.n)).group_by(one.c.plant_id, one.c.product_id))}
        day = select(R.plant_id, R.date, func.sum(func.coalesce(R.planned_qty, R.produced_qty)).label("n")).where(*span).group_by(R.plant_id, R.date).subquery()
        load = {pid: float(n or 0) for pid, n in db.execute(select(day.c.plant_id, func.avg(day.c.n)).group_by(day.c.plant_id))}
    limit = {pid: None if v is None else max(0.0, v - load.get(pid, 0.0)) for pid, v in reg.items()}
    lines: dict[int, dict] = {}                        # share of that limit each product's own line can use
    for pid, prod, cap in db.execute(select(PlantProduct.plant_id, PlantProduct.product_id, PlantProduct.daily_capacity_units)):
        if cap is not None and limit.get(pid):
            lines.setdefault(pid, {})[prod] = max(0.0, float(cap) - usual.get((pid, prod), 0.0)) / limit[pid]
    return limit, good, lines


def _free_capacity(eff: float, start: date, ready_by: date, book: list, whole: bool = True, wd=None) -> tuple:
    """(units that can be ready by `ready_by`, units already booked up to then).

    Work is done in due-date order, so for EVERY date T from ready_by onwards:  booked(due <= T) + new <= output(start..T).
    Taking the minimum over those dates guarantees that accepting the new order cannot make any existing booking late."""
    due = lambda t: sum(u for end, u in book if end <= t)      # work is counted whole, also when it can only start later: its days are needed
    dates = [ready_by] + [end for end, _ in book if end > ready_by]
    free = min(eff * (wd or rc._wd)(start, t) - due(t) for t in dates)
    return max(0, math.floor(free + 1e-9)) if whole else max(0.0, free), due(ready_by)


def _shared_fit(p: dict, start: date, ready_by: date) -> int:
    """Good units of this product that the plant can have ready by a day while every booking of every product still ends in time.

    Each product has its own line limit, and all lines share the plant's daily limit. Checking the two limits one after the other is not
    enough: a fast product could use the early days that a slow line needs. So the days between the due dates are shared out exactly,
    as a small linear programme. Everything is counted in days of the whole plant.
    p: plant_eff = good units of this product a day if the plant made nothing else; line = share of the plant's day its line can use;
    pool = [(end, plant days of work, product)]; lines = line share of the other products."""
    jobs: dict[tuple, float] = {}
    for end, work, prod in p["pool"]:
        jobs[(end, prod)] = jobs.get((end, prod), 0.0) + work
    wd = p.get("wd") or rc._wd
    if wd(start, ready_by) <= 0:
        return 0
    share = {**p["lines"], p["line_id"]: min(1.0, p["line"])}
    if sum(min(1.0, share.get(prod, 1.0)) for prod in {p["line_id"], *(prod for _, prod in jobs)}) <= 1:
        return math.floor(1e15)                                  # all lines together cannot fill the plant, so they never get in each other's way
    ends = sorted({ready_by, *(e for e, _ in jobs)})
    days, before = [], 0
    for e in ends:
        n = wd(start, e); days.append(n - before); before = n
    s = pywraplp.Solver.CreateSolver("GLOP")
    per_line: dict[tuple, list] = {}
    per_day: list[list] = [[] for _ in ends]

    def job(prod, end):
        out = []
        for i, e in enumerate(ends):
            if e > end:
                break
            v = s.NumVar(0, s.infinity(), ""); out.append(v)
            per_line.setdefault((prod, i), []).append(v); per_day[i].append(v)
        return out
    for (end, prod), work in jobs.items():
        s.Add(s.Sum(job(prod, end)) >= work)
    new = s.Sum(job(p["line_id"], ready_by))
    for (prod, i), vs in per_line.items():
        s.Add(s.Sum(vs) <= min(1.0, share.get(prod, 1.0)) * days[i] * (1 + 1e-9))
    for i, vs in enumerate(per_day):
        s.Add(s.Sum(vs) <= days[i] * (1 + 1e-9))
    s.Maximize(new)
    ok = outcome(s)
    return 0 if ok is None else max(0, math.floor(new.solution_value() * p["plant_eff"] + 1e-2))      # None: the bookings alone already do not fit


def free_units(pid: int, prod: int, eff: float, g: float, rates: tuple, jobs: list, start: date, ready_by: date, wd=None, output: float = 1.0) -> dict:
    """Good units of a product that a plant can still have ready by a day, after the approved orders of every product. Orders and the plant comparison both use this.
    eff: good units a day on the product's own line; g: good units from one unit of the plant's daily limit; rates: from _plant_rates; jobs: the plant's bookings."""
    limit_of, good_of, line_of = rates
    limit, mine = limit_of.get(pid), [(e, u) for e, u, k in jobs if k == prod]
    cap, booked = _free_capacity(eff, start, ready_by, mine, wd=wd)
    plant_eff, pool, plant_busy = None, [], 0.0
    if limit is not None:                              # the plant-wide limit, shared by all products, stated in good units of this product
        plant_eff = max(limit * g * output, eff)       # recommend() already keeps this product within the limit
        pool = [(e, u / good_of.get((pid, k), 1.0) / limit if limit else 0.0, k) for e, u, k in jobs]      # days of the whole plant
        shares = {**line_of.get(pid, {}), prod: eff / plant_eff if plant_eff else 1.0}
        if sum(min(1.0, shares.get(k, 1.0)) for k in {prod, *(k for *_, k in pool)}) <= 1:
            pool = [x for x in pool if x[2] == prod]   # the lines together cannot fill the plant, so other products take nothing away
        free, plant_busy = _free_capacity(1.0, start, ready_by, [(e, w) for e, w, _ in pool], whole=False, wd=wd)
        cap = min(cap, math.floor(free * plant_eff + 1e-9))
    p = {"eff": eff, "cap": cap, "booked": booked, "book": mine, "busy_days": booked / eff, "plant_eff": plant_eff, "pool": pool, "plant_busy": plant_busy, "other_products": sum(1 for *_, k in pool if k != prod),
         "start": start, "line": eff / plant_eff if plant_eff else 1.0, "line_id": prod, "lines": line_of.get(pid, {}), "window_days": (wd or rc._wd)(start, ready_by), "wd": wd}
    if cap and p["other_products"] and plant_eff:
        p["cap"] = min(cap, _shared_fit(p, start, ready_by))
    return p


# ---------------- solver ----------------
def _solve(P: list[dict], qty: int, upt: int, setup: float, min_batch: int, objective: str, use_freight: bool = True):
    P = [p for p in P if p["cap"] > 0 and (objective != "quality" or p["rej"] is not None)]      # no figures on rejects does not mean no rejects
    if sum(p["cap"] for p in P) < qty:
        return None

    def build():
        s = pywraplp.Solver.CreateSolver("SCIP")
        s.SetTimeLimit(15_000)
        x = [s.IntVar(0, p["cap"], "") for p in P]
        n = [s.IntVar(0, math.ceil(p["cap"] / upt), "") for p in P]
        y = [s.BoolVar("") for _ in P]
        s.Add(s.Sum(x) == qty)
        for i, p in enumerate(P):
            s.Add(x[i] <= min(p["cap"], qty) * y[i])
            s.Add(x[i] <= upt * n[i])
            if min_batch:
                s.Add(x[i] >= min_batch * y[i])
        cost = s.Sum([p["good_cost"] * x[i] + (setup + p.get("extra", 0.0)) * y[i] + (p["truck_cost"] * n[i] if use_freight else 0) for i, p in enumerate(P)])
        return s, x, y, cost
    s, x, y, cost = build()
    proven = True
    if objective == "landed":
        s.Minimize(cost)
    else:
        def primary(s, x, y):
            if objective == "quality":
                return s.Sum([p["rej"] / (1 - p["rej"]) * x[i] for i, p in enumerate(P)])      # x are good units, so this is the number of rejects
            t = s.NumVar(0, s.infinity(), "")
            for i, p in enumerate(P):          # production days + transit, only for plants that are used
                s.Add(x[i] / p["eff"] + (p["busy_days"] + p["transit"]) * y[i] <= t)
                if p.get("plant_eff"):
                    s.Add(x[i] / p["plant_eff"] + (p["plant_busy"] + p["transit"]) * y[i] <= t)
            return t
        e = primary(s, x, y)
        s.Minimize(e)
        proven = outcome(s)
        if proven is None:
            return None
        best, first = e.solution_value(), [v.solution_value() for v in x]
        s, x, y, cost = build()                # lexicographic: cheapest plan among the best on the objective
        s.Add(primary(s, x, y) <= best * (1 + 1e-6) + 1e-6)
        s.Minimize(cost)
    ok = outcome(s)
    if ok is None and objective == "landed":
        return None
    units = first if ok is None else [v.solution_value() for v in x]      # only the tie-break by cost failed; the plan itself stands
    return Plan({p["plant_id"]: int(round(v)) for p, v in zip(P, units) if v > 0.5}, proven=bool(ok) and proven, cost=None if ok is None else s.Objective().Value())


def _with_extras(P: dict[int, dict], start: date, solve):
    """The cheapest plan when changeovers and overtime depend on the quantity.

    The first answer uses the least these can cost at each plant, so it can never be beaten: it is a lower bound. If the real extra costs of a
    plan come to the same total, that plan is proven to be the cheapest. If not, the better of a few tries is kept and the plan is not called proven."""
    real = lambda pid, n: (run.change_cost + (run.overtime_cost or 0.0)) if (run := _finish(P[pid], n, start)[2]) else 0.0
    least, best, bound = {k: p.get("extra", 0.0) for k, p in P.items()}, None, None
    try:
        for _ in range(4):
            q = solve()
            if q is None or q.cost is None:
                break
            extra = {k: real(k, n) for k, n in q.items()}
            total = q.cost + sum(extra[k] - P[k].get("extra", 0.0) for k in q)
            bound = q.cost if bound is None else bound
            if best is None or total < best[0] - 1e-6:
                best = (total, q)
            if total <= bound + 1 or all(abs(extra[k] - P[k].get("extra", 0.0)) < .5 for k in q):
                break
            for k in q:
                P[k]["extra"] = extra[k]
    finally:
        for k, v in least.items():
            P[k]["extra"] = v
    if best is None:
        return q
    best[1].proven = best[1].proven and best[0] <= bound + 1
    return best[1]


def _by(p: dict, start: date, ready_by: date) -> int:
    """Units plant p can have ready by a day, after the work it already has: its own line for the product, and the plant as a whole."""
    wd = (p.get("wd") or rc._wd)(start, ready_by)
    n = min(p["cap"], math.floor(p["eff"] * (wd - p["busy_days"]) + 1e-9))
    if p.get("plant_eff"):
        n = min(n, math.floor(p["plant_eff"] * (wd - p["plant_busy"]) + 1e-9))
    if n > 0 and p.get("other_products"):
        n = min(n, _shared_fit(p, start, ready_by))
    if n > 0 and p.get("pp"):
        n = min(n, p["pp"].most(ready_by))
    return max(0, n)


def _finish(p: dict, units: int, start: date) -> tuple:
    """(working days, day it is ready, detailed schedule or None). With shifts, lines or materials on file: the first day that every limit allows."""
    if not p.get("exact"):
        days = _days_needed(p, units)
        return days, bizcal.after(start, days), None
    ready = start + timedelta(days=_first(0, max(0, (p["last_ready"] - start).days), lambda d: _by(p, start, start + timedelta(days=d)) >= units))
    days = sum(planner.day_share(p["R"], p["plant_id"], start + timedelta(days=i)) > 0 for i in range((ready - start).days + 1))
    return max(1, days), ready, p["pp"].finish(units, ready) if p.get("pp") else None


def _days_needed(p: dict, units: int) -> int:
    d = units / p["eff"] + p["busy_days"]
    if p.get("plant_eff"):
        d = max(d, units / p["plant_eff"] + p["plant_busy"])
    n = max(1, math.ceil(d - 1e-9))
    if p.get("other_products") and p.get("start"):          # behind the earlier bookings, and on days that are really free
        n = _first(n, p["window_days"], lambda k: _shared_fit(p, p["start"], bizcal.after(p["start"], k)) >= units)
    return n


def _first(lo: int, hi: int, good) -> int:
    """The smallest whole number from lo to hi for which good() holds, when it keeps holding after that. hi if none is found earlier."""
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if good(mid) else (mid + 1, hi)
    return lo


def _soonest(P: list[dict], qty: int, upt: int, setup: float, min_batch: int, start: date, limit: date):
    """The earliest delivery on the calendar, and the cheapest plan that keeps it.

    The solver's own 'fastest' counts parts of working days. Plants stop on Sundays and trucks do not, so a plan that is faster on
    paper can arrive a day later. Here every day is tried in turn, with the same dates _price_plan shows."""
    last, room = (limit - start).days, lambda d: sum(_by(p, start, start + timedelta(days=d - p["transit"])) for p in P)
    for d in range(_first(0, last, lambda d: room(d) >= qty), last + 1):          # before that day there is not enough room anywhere
        day = start + timedelta(days=d)
        can = [{**p, "cap": _by(p, start, day - timedelta(days=p["transit"]))} for p in P]
        if sum(p["cap"] for p in can) >= qty and (q := _solve(can, qty, upt, setup, min_batch, "landed")):
            return q
    return _solve(P, qty, upt, setup, min_batch, "fastest")


def _carbon(db, ds_id: int, pid: int, plist: list[dict], price: float) -> list[dict] | None:
    """The same plants with CO2 added as a cost, for choosing only. None if any plant's CO2 is unknown: comparing half-known figures would mislead."""
    u, km = green.per_unit(db, ds_id), green.factors(db)["truck_kg_per_km"]["value"]
    if any((p["plant_id"], pid) not in u for p in plist):
        return None
    return [{**p, "good_cost": p["good_cost"] + u[(p["plant_id"], pid)] * price / 1000, "truck_cost": p["truck_cost"] + float(p["lane"]["road_km"]) * km * price / 1000} for p in plist]


def _price_plan(P: dict[int, dict], q: dict[int, int], upt: int, setup: Decimal, start: date, price: Decimal | None) -> dict:
    """Value a plan with exact decimals. Total landed = manufacturing + quality loss + freight + handling + setup."""
    rows = []
    for pid, units in q.items():
        p = P[pid]
        trucks = math.ceil(units / upt)
        base = money(D(p["unit_cost"]) * units)
        loss = money(D(p["good_cost"]) * units) - base
        fr, ld = p["lane"]["freight_per_truck"] * trucks, p["lane"]["loading_per_truck"] * trucks
        days, ready, run = _finish(p, units, start)
        change, over = (D(round(run.change_cost, 2)), D(round(run.overtime_cost or 0, 2))) if run else (Decimal(0), Decimal(0))
        rows.append({"plant_id": pid, "plant": p["plant"], "units": units, "trucks": trucks, "truck_fill": units / (trucks * upt),
                     "manufacturing": base, "quality_loss": loss, "freight": fr, "handling": ld, "setup": setup, "changeover": change, "overtime": over,
                     "landed": base + loss + fr + ld + setup + change + over, "production_days": days, "ready_date": ready,
                     "delivery_date": ready + timedelta(days=p["transit"]), "transit_days": p["transit"],
                     "capacity_share": units / p["cap"] if p["cap"] else None, "expected_rejects": (p["rej"] or 0) * units / (1 - (p["rej"] or 0)), **(feasible.detail(p["R"], p, run) if run else {})})
    tot = {k: sum((r[k] for r in rows), Decimal(0)) for k in ("manufacturing", "quality_loss", "freight", "handling", "setup", "changeover", "overtime", "landed")}
    units = sum(q.values())
    rej_ok = all(P[r["plant_id"]]["rej"] is not None for r in rows)
    rev = money(price * units) if price is not None else None
    return {"rows": rows, **tot, "logistics": tot["freight"] + tot["handling"], "landed_per_unit": tot["landed"] / units, "units": units,
            "delivery_date": max(r["delivery_date"] for r in rows), "plants_used": len(rows),
            "expected_acceptance": units / sum(r["units"] / (1 - P[r["plant_id"]]["rej"]) for r in rows) if rej_ok else None,
            "revenue": rev, "contribution": rev - tot["landed"] if rev is not None else None,
            "contribution_pct": float((rev - tot["landed"]) / rev) if rev else None}


def clean(o):
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    return float(o) if isinstance(o, Decimal) else an._clean(o)


def inr(v) -> str:
    v = float(v)
    a = abs(v)
    t = f"₹{a / 1e7:.2f} crore" if a >= 1e7 else f"₹{a / 1e5:.2f} lakh" if a >= 1e5 else f"₹{a:,.0f}"
    return ("-" if v < 0 else "") + t


# ---------------- main entry ----------------
def allocate(db: Session, req: dict, exclude_order: int | None = None, sim=None) -> dict:
    """sim: a made-up situation (see scenarios.World). It replaces the bookings and resources for this one calculation and is never stored."""
    prod = db.get(Product, req["product_id"])
    dest = db.get(Destination, req["destination_id"])
    if not prod:
        raise ApiError(404, "product_not_found", "Product does not exist.")
    if not dest:
        raise ApiError(404, "destination_not_found", "Destination does not exist.")
    qty = int(req["quantity"])
    if qty <= 0:
        raise ApiError(422, "bad_quantity", "Quantity must be greater than zero.")
    priority, objective = req.get("priority") or "normal", req.get("objective") or "landed"
    if priority not in SAFETY_DAYS or objective not in OBJECTIVES:
        raise ApiError(422, "bad_option", f"priority must be one of {list(SAFETY_DAYS)}; objective one of {list(OBJECTIVES)}.")
    bizcal.use(db)
    today = sim.today if sim and sim.today else bizcal.today()
    start = req.get("start_date") or today
    due = req.get("due_date")
    if due and due < today:
        raise ApiError(422, "past_due", f"The delivery date, {say_day(due)}, has already passed. Choose a date from today on.")
    if start < today:
        raise ApiError(422, "past_start", f"Production cannot start on {say_day(start)}, because that day has passed. Choose today or later.")
    if due and due < start:
        raise ApiError(422, "bad_deadline", "The delivery date is before the start date.")
    limit = due or start + timedelta(days=HORIZON)
    safety = SAFETY_DAYS[priority] if due else 0
    econ = lg.economics(db, prod.id)
    if not econ["units_per_truck"]:
        raise ApiError(422, "missing_truck_load", f"Set how many units of {prod.name} fit in a truck (Data > Pricing and freight). Transport cannot be costed without it.")
    upt, assume = econ["units_per_truck"], lg.get_assumptions(db)
    setup, min_batch = money(assume["order_setup_cost"]), int(req.get("min_batch_units") or 0)

    ds = an.resolve_dataset(db, req.get("dataset_id"))
    complete = book_complete(db, ds.id) if not sim or sim.complete is None else sim.complete
    key = (prod.id, start, req.get("min_acceptance_pct"))
    base = sim.memo.get(key) if sim else None
    base = base or rc.recommend(db, {"dataset_id": ds.id, "product_id": prod.id, "quantity": qty, "start_date": start, "deadline": None,
                             "min_acceptance_pct": req.get("min_acceptance_pct"), "objective": "balanced", "_allow_partial": True,
                             "_ignore_commitments": complete, **({"history_from": sim.history[0], "history_to": sim.history[1]} if sim and sim.history else {})}, persist=False)
    if sim:
        sim.memo[key] = base
    lanes = lg.lanes_to(db, dest)
    R = sim.R if sim else planner.load(db, ds.id, exclude_order)
    book = {k: [x for x in v if x[0] >= start] for k, v in sim.book.items()} if sim else committed_units(db, ds.id, start, exclude_order, R.now if R.lines else None)
    rates = _plant_rates(db, ds.id, date.fromisoformat(str(base["request"]["history_from"])), date.fromisoformat(str(base["request"]["history_to"])), complete)
    excluded, P = [{k: e[k] for k in ("plant_id", "plant", "stage", "reasons")} for e in base["excluded"]], {}
    for r in base["ranking"]:
        pid, why = r["plant_id"], None
        if sim:
            r = sim.worse(pid, r)
        lane = lanes.get(pid)
        if sim and sim.closed(pid, dest.id):
            why = "The route is closed in this situation."
        elif not lane:
            why = "No location or freight lane on file, so transport cannot be costed. Add coordinates in Plants and products."
        elif r["est_unit_cost"] is None:
            why = "No manufacturing cost history for this product, so it cannot be priced."
        elif not r["effective_daily_output"]:
            why = "Capacity cannot be determined."
        elif objective == "quality" and r["rejection_rate"] is None:
            why = "No rejection data for this product, so its quality cannot be compared."
        if why:
            excluded.append({"plant_id": pid, "plant": r["plant"], "stage": "data", "reasons": [why]})
            continue
        rej = r["rejection_rate"]
        acc = 1 - (rej or 0)
        if acc <= 0:
            excluded.append({"plant_id": pid, "plant": r["plant"], "stage": "data", "reasons": ["Every recorded unit was rejected."]})
            continue
        made = r["effective_daily_output"] * (sim.output.get(pid, 1.0) if sim else 1.0)
        eff = made * acc
        if eff <= 0:
            excluded.append({"plant_id": pid, "plant": r["plant"], "stage": "capacity", "reasons": ["The plant makes nothing in this situation."]})
            continue
        if sim:
            lane = sim.lane(pid, lane)
        last_ready = limit - timedelta(days=lane["transit_days"] + safety)
        pp = planner.PlantPlan(R, pid, prod.id, start, acc, overtime=bool(req.get("allow_overtime")), daily=made) if R.any() else None
        if pp and pp.lines_only_elsewhere:
            excluded.append({"plant_id": pid, "plant": r["plant"], "stage": "lines", "reasons": [f"No production line here is set up for {prod.name}."]})
            continue
        own_days = planner.own_days(R, pid)
        work = (lambda a, b, pid=pid: planner.workdays(R, pid, a, b)) if own_days else rc._wd
        wd = work(start, last_ready)
        room = free_units(pid, prod.id, eff, (r["machine_availability"] if r["machine_availability"] is not None else 1.0) * acc, rates, book.get(pid, []), start, last_ready, work, sim.output.get(pid, 1.0) if sim else 1.0)
        P[pid] = {"plant_id": pid, "plant": r["plant"], "unit_cost": r["est_unit_cost"], "good_cost": r["est_unit_cost"] / acc, "rej": rej,
                  **room, "lane": lane, "transit": lane["transit_days"],
                  "truck_cost": float(lane["freight_per_truck"] + lane["loading_per_truck"]), "window_days": wd, "hist": r,
                  "wd": work, "R": R, "pp": pp if pp and (pp.active or pp.recipe_error) else None, "exact": own_days or bool(pp and pp.active), "last_ready": last_ready}
        if P[pid]["pp"] and not pp.active:
            P[pid]["pp"] = None if not pp.recipe_error else pp
        if P[pid]["cap"] and pp and pp.active:
            P[pid]["cap"] = min(P[pid]["cap"], pp.most(last_ready))
            if pp.detailed and P[pid]["cap"]:
                P[pid]["extra"] = pp.finish(1, last_ready).change_cost                 # the least a changeover can cost here; the exact cost is added below
                P[pid]["unscheduled"] = bool(book.get(pid)) and _without_times(db, ds.id, pid, start, exclude_order) if not sim else False
    plist = list(P.values())
    out = {"dataset": base["dataset"], "product": {"id": prod.id, "name": prod.name}, "destination": {"id": dest.id, "name": dest.name},
           "request": {"quantity": qty, "start_date": start, "due_date": due, "priority": priority, "safety_days": safety, "objective": objective,
                       "objective_label": OBJECTIVES[objective], "min_batch_units": min_batch or None, "min_acceptance_pct": base["request"]["min_acceptance_pct"],
                       "history_from": base["request"]["history_from"], "history_to": base["request"]["history_to"], "units_per_truck": upt},
           "capacity_basis": "order_book" if complete else "history_proxy", "excluded": excluded, "status": "optimal", "plan": None, "options": [],
           "comparisons": [], "transport_effect": None, "reasons": [], "risks": [], "assumptions": _assumptions(assume, complete, safety, econ, lanes, P)}
    out["freshness"] = an.freshness(db, ds.id)
    out["checks"] = _checks(db, ds.id, P, complete, out["freshness"], econ, R)
    done = lambda: clean({**out, "feasibility": feasible.verdict(out)})
    out["solver"] = {"status": "optimal", "text": "The cheapest plan is proven: no other split of the order costs less."}
    # every eligible plant as a stand-alone option, so the user can see why it won or lost
    for p in plist if not (sim and sim.brief) else ():
        o = {"plant_id": p["plant_id"], "plant": p["plant"], "available_units": p["cap"], "booked_units": p["booked"], "can_do_alone": p["cap"] >= qty,
             "distance_km": p["lane"]["distance_km"], "road_km": p["lane"]["road_km"], "lane_class": p["lane"]["data_class"], "lane_source": p["lane"]["source"], "transit_days": p["transit"], "acceptance": None if p["rej"] is None else 1 - p["rej"],
             "on_time": p["hist"]["on_time_delivery"], "unit_cost": p["unit_cost"], "history_days": p["hist"]["history_days"]}
        o["holding"] = feasible.holding(p, limit - timedelta(days=p["transit"] + safety), qty, {k: v["plant"] for k, v in P.items()})
        o["plan"] = _price_plan(P, {p["plant_id"]: qty}, upt, setup, start, econ["price"]) if p["cap"] >= qty and qty >= min_batch else None
        out["options"].append(o)
    out["options"].sort(key=lambda o: (o["plan"] is None, o["plan"]["landed"] if o["plan"] else 0, -o["available_units"]))
    if not P:
        out.update(status="infeasible", message="No plant can take this order. See the reasons for each plant.", solver={"status": "infeasible", "text": "No plant passed the checks, so there was nothing to calculate."})
        return done()
    eco = green.mode(db)
    carbon = _carbon(db, ds.id, prod.id, plist, eco["carbon_price"]) if eco["mode"] == "sustainable" and objective == "landed" else None
    solve = lambda how: _soonest(plist, qty, upt, float(setup), min_batch, start, limit) if how == "fastest" else _with_extras(P, start, lambda: _solve(plist, qty, upt, float(setup), min_batch, how)) if how == "landed" else _solve(plist, qty, upt, float(setup), min_batch, how)
    try:
        q = _solve(carbon, qty, upt, float(setup), min_batch, objective) if carbon else solve(objective)
    except NoAnswer as e:                # says nothing about the order itself
        out.update(status="not_solved", solver={"status": e.kind, "text": e.text}, message=f"{e.text} This does not mean that the order cannot be made. Try again, or give it to a planner.")
        return done()
    if q is None:
        total = sum(p["cap"] for p in plist)
        short = max(0, qty - total)
        out.update(status="infeasible", solver={"status": "infeasible", "text": "Proven: no split of the order meets all the limits."}, shortfall=short, max_deliverable=total, message=(
            f"At most {total:,} good units can reach {dest.name} by {limit}; the order is short by {short:,}." if short else
            "Capacity is enough in total, but the minimum batch size cannot be met. Lower it and try again." if min_batch else
            "Capacity is enough in total, but no split of the order meets all the limits together."))
        out["earliest_full_delivery"] = _earliest(plist, qty, start, safety) if short else None
        return done()
    plan = _price_plan(P, q, upt, setup, start, econ["price"])
    out["plan"] = plan
    used = [P[r["plant_id"]] for r in plan["rows"]]
    out["checks"] = _checks(db, ds.id, P, complete, out["freshness"], econ, R, used, plan["rows"])
    if not q.proven:
        out.update(status="feasible", solver={"status": "feasible", "text": "This plan can be carried out, but the calculation reached its time limit before proving that it is the best one. A cheaper split may exist."})
    # ---- alternatives on identical data ----
    comps = []

    def attempt(f):
        try:
            return f()
        except NoAnswer as e:
            return e

    def add(key, label, alloc, kind):
        if isinstance(alloc, NoAnswer):
            comps.append({"key": key, "label": label, "kind": kind, "feasible": False, "unsolved": True, "text": alloc.text})
            return
        if alloc is None:
            comps.append({"key": key, "label": label, "kind": kind, "feasible": False})
            return
        pl = _price_plan(P, alloc, upt, setup, start, econ["price"])
        comps.append({"key": key, "label": label, "kind": kind, "feasible": True, "same_as_plan": alloc == q, "landed": pl["landed"],
                      "difference": pl["landed"] - plan["landed"], "delivery_date": pl["delivery_date"], "expected_acceptance": pl["expected_acceptance"],
                      "split": {P[k]["plant"]: v for k, v in alloc.items()}})
    if sim and sim.brief:                # only the plan is wanted
        out["feasibility"] = feasible.verdict(out)
        return clean(out)
    for k, lab in OBJECTIVES.items():
        if k != objective:
            add(k, lab, attempt(lambda: solve(k)), "objective")
    if carbon:
        add("no_carbon", "Lowest cost, without counting CO₂", attempt(lambda: _solve(plist, qty, upt, float(setup), min_batch, "landed")), "baseline")
        out["assumptions"].append(f"Sustainability-aware mode: CO₂ counts as ₹{eco['carbon_price']:,.0f} a tonne when plants are chosen. The costs shown are real costs, without it.")
    elif eco["mode"] == "sustainable" and objective == "landed":
        out["assumptions"].append("Sustainability-aware mode is on, but the electricity for this product is not recorded at every plant, so CO₂ was not counted.")
    blind = attempt(lambda: _solve(plist, qty, upt, float(setup), min_batch, "landed", use_freight=False))
    add("no_freight", "Ignoring transport (cheapest to make)", blind, "baseline")
    near = min(plist, key=lambda p: p["lane"]["distance_km"])
    add("nearest", f"Nearest plant only ({near['plant']})", {near["plant_id"]: qty} if near["cap"] >= qty else None, "baseline")
    out["comparisons"] = comps
    b = next(c for c in comps if c["key"] == "no_freight")
    if objective == "landed":
        out["transport_effect"] = {"changes_plan": bool(b["feasible"] and not b["same_as_plan"]), "extra_cost_if_ignored": b.get("difference"),
                                   "share_of_landed": float(plan["logistics"] / plan["landed"]), "split_if_ignored": b.get("split")}
    out["reasons"], out["risks"] = _explain(out, P, plan, comps, dest, limit)
    plain = next((c for c in comps if c["key"] == "no_carbon"), None)
    if plain and plain["feasible"] and not plain["same_as_plan"]:
        out["reasons"].insert(0, f"Chosen for lower CO₂: it costs {inr(-plain['difference'])} more than the cheapest plan.")
    out["feasibility"] = feasible.verdict(out)
    if any(r.get("overtime_hours") and not r["overtime_priced"] for r in plan["rows"]):
        out["risks"].insert(0, "The plan needs overtime, but its extra cost is not on file, so the cost shown is too low.")
    out["confidence"] = _confidence(P, q, econ, complete, out["dataset"], out["freshness"], q.proven)
    out["plan_key"] = plan_key(out)
    out = clean(out)
    if not sim:
        out["emissions"] = green.order_view(db, out)
        out["workforce"] = manpower.order_view(db, out)
    return out


def _earliest(P, qty, start, safety):
    """First calendar day by which the eligible plants together can deliver the full quantity (searched, capped at 2 years)."""
    def fits(d: int) -> bool:
        n = 0
        for p in P:
            by = start + timedelta(days=d - p["transit"] - safety)
            own = _free_capacity(p["eff"], start, by, p["book"], wd=p.get("wd"))[0]
            if own and p["plant_eff"]:
                own = min(own, math.floor(_free_capacity(1.0, start, by, [(e, w) for e, w, _ in p["pool"]], whole=False, wd=p.get("wd"))[0] * p["plant_eff"] + 1e-9))
                own = min(own, _shared_fit(p, start, by)) if own and p["other_products"] else own
            if own and p.get("pp") and p["pp"].active:
                own = min(own, p["pp"].most(by))
            n += own
        return n >= qty
    far = next((n for n in (120, 365, 730) if fits(n)), None)
    return start + timedelta(days=_first(1, far, fits)) if far else None


def _without_times(db: Session, dataset_id: int, plant_id: int, start: date, exclude_order: int | None) -> bool:
    """Is there approved work at the plant that has no times on its lines?"""
    has = select(ScheduleSlot.id).where(ScheduleSlot.order_id == CustomerOrder.id).exists()
    q = (select(CustomerOrder.id).join(OrderAllocation, OrderAllocation.order_id == CustomerOrder.id)
         .where(CustomerOrder.dataset_id == dataset_id, CustomerOrder.status.in_(ACTIVE), OrderAllocation.plant_id == plant_id, OrderAllocation.production_end >= start, ~has))
    return db.scalar(q.where(CustomerOrder.id != exclude_order).limit(1) if exclude_order else q.limit(1)) is not None


MATERIALS = "Raw material availability has not been verified."


def _checks(db, ds_id, P, complete, age, econ, R=None, used=None, rows=()) -> list[dict]:
    """What was really checked for this plan, and what was not. Shown with the plan, so that a missing check is never mistaken for a passed one."""
    det = lambda p: p.get("pp") and p["pp"].detailed           # the hours of its lines are the limit then
    ps, count = list(P.values()), db.scalar(select(func.max(StockRecord.date)).where(StockRecord.dataset_id == ds_id, StockRecord.product_id.is_(None)))
    no_limit, est = [p["plant"] for p in ps if p["plant_eff"] is None and not det(p)], [p["plant"] for p in ps if p["lane"]["data_class"] != "actual"]
    no_rej = [p["plant"] for p in ps if p["rej"] is None]
    c = lambda key, label, status, text: {"key": key, "label": label, "status": status, "text": text}
    more = feasible.checks(R, used if used is not None else ps, rows) if R is not None else []
    if more and R.recipes:
        mat = more.pop()
    else:
        mat = c("materials", "Raw materials", "not_verified", MATERIALS + (f" Materials were last counted on {say_day(count)}, but the data does not say how much of each a product needs." if count else " No material counts are loaded."))
        more = more[:-1]
    return [c("eligible", "Plants are allowed to make it", "verified", "Checked against the approved plant and product list."),
            c("capacity", "Free capacity for this product", "verified" if complete else "estimated", "Product capacity less every approved order." if complete else "The order book is not marked complete, so the regular load is estimated from recent plans."),
            c("plant_limit", "Total daily limit of each plant", "not_verified" if no_limit else "verified" if complete else "estimated", f"No total daily limit is on file for {', '.join(no_limit)}." if no_limit else "All products together stay within the plant's limit."),
            c("quality", "Rejects", "not_verified" if no_rej else "verified", f"No rejection data for {', '.join(no_rej)}." if no_rej else "Rejected units are included in cost and capacity."),
            c("freight", "Freight price", "estimated" if est else "verified", "Published or estimated truck prices, not contracted ones." if est else "Contracted truck prices."),
            *more, mat,
            c("age", "Age of the data", "verified" if age["state"] == "current" else "not_verified", age["text"])]


def _assumptions(a, complete, safety, econ, lanes, P):
    lst = ["Plants run Monday-Saturday" + (f", except on {len(bizcal._closed.get())} closed days set by the company" if bizcal._closed.get() else "; no public holidays are entered, so none are counted") + ". Transit is counted in calendar days.",
           "Unit cost, rejection rate and machine availability come from the last 90 days of the dataset, not from a quote.",
           "Costs are per good unit: rejected units are made and paid for but not delivered."]
    lst.append("Free capacity = product capacity less approved orders in the order book, and never more than the plant's total daily limit for all products together." if complete else
               "The order book is not marked complete, so existing load is estimated from recent planned volume, plus orders approved here.")
    if any(P[k]["lane"]["data_class"] == "public" for k in P):
        lst.append(f"Freight uses truck prices published on Indian freight platforms ({pr.READ_ON}, 32 ft container, without GST). They are not contracted rates; the plant's own rate can differ a lot. ₹{a['loading_per_truck']:,.0f} loading and unloading per truck is an assumption.")
    if any(P[k]["lane"]["data_class"] not in ("actual", "public") for k in P):
        lst.append(f"Freight is an ESTIMATE: straight-line distance x {a['road_factor']:g}, ₹{a['rate_per_truck_km']:g} per truck-km, ₹{a['loading_per_truck']:,.0f} loading and unloading per truck.")
    lst.append(f"Each plant used adds a fixed ₹{a['order_setup_cost']:,.0f} order set-up cost. Part-filled trucks are charged in full.")
    if safety:
        lst.append(f"The priority reserves {safety} safety days before the delivery date.")
    lst.append("Contribution = net selling price x quantity - total landed cost. It is before overheads, tax and finance cost."
               if econ["price"] is not None else "No selling price is on file, so contribution is not calculated.")
    lst.append(MATERIALS)
    return lst


def _explain(out, P, plan, comps, dest, limit):
    why, risks = [], []
    rows = plan["rows"]
    if len(rows) == 1:
        w = rows[0]
        others = [o for o in out["options"] if o["plan"] and o["plant_id"] != w["plant_id"]]
        if others:
            o = others[0]
            d_make = o["plan"]["manufacturing"] + o["plan"]["quality_loss"] - w["manufacturing"] - w["quality_loss"]
            d_log = o["plan"]["logistics"] - w["freight"] - w["handling"]
            why.append(f"{w['plant']} delivers for {inr(plan['landed'])}; the next option, {o['plant']}, costs {inr(o['plan']['landed'])}.")
            f = lambda v, n: f"{inr(abs(v))} {'more' if v > 0 else 'less'} {n}"
            why.append(f"Compared with {w['plant']}, {o['plant']} costs {f(d_make, 'to make')} and {f(d_log, 'to transport')}.")
        else:
            why.append(f"{w['plant']} is the only plant that can complete the whole order by itself in time.")
    else:
        why.append("The order is split: " + ", ".join(f"{r['plant']} {r['units']:,}" for r in rows) + ".")
        alone = [o for o in out["options"] if o["plan"]]
        why.append("No single plant has enough free capacity before the delivery date." if not alone else
                   f"Splitting saves {inr(alone[0]['plan']['landed'] - plan['landed'])} against the cheapest single plant, {alone[0]['plant']}."
                   if alone[0]["plan"]["landed"] > plan["landed"] else "The split serves the chosen objective better than any single plant.")
    te = out["transport_effect"]
    if te and te["changes_plan"]:
        why.append(f"Transport changes the answer. Choosing on manufacturing cost alone would cost {inr(te['extra_cost_if_ignored'])} more once freight is paid.")
    elif te:
        why.append(f"Transport is {te['share_of_landed'] * 100:.1f}% of the landed cost and does not change the choice of plant.")
    for r in rows:
        if r["capacity_share"] and r["capacity_share"] > 0.9:
            risks.append(f"{r['plant']} would use {r['capacity_share'] * 100:.0f}% of its free capacity before the date, so there is little room for disruption.")
        slack = (limit - r["delivery_date"]).days
        if out["request"]["due_date"] and slack <= 3:
            risks.append(f"{r['plant']} delivers only {slack} day(s) before the requested date.")
        ot = P[r["plant_id"]]["hist"]["on_time_delivery"]
        if ot is not None and ot < 0.9:
            risks.append(f"{r['plant']} completed {ot * 100:.0f}% of past orders on time.")
        if r["truck_fill"] < 0.7:
            risks.append(f"Trucks from {r['plant']} would be {r['truck_fill'] * 100:.0f}% full on average; a larger or combined shipment lowers freight per unit.")
    trial = [r["plant"] for r in rows if P[r["plant_id"]]["hist"]["approval_status"] == "Trial"]
    if trial:
        risks.insert(0, f"{' and '.join(trial)} may make this product only on trial. Confirm the trial approval before you commit the order.")
    if plan["contribution"] is not None and plan["contribution"] < 0:
        risks.insert(0, "This order loses money at the selling price on file.")
    return why, risks


def _confidence(P, q, econ, complete, ds, age, proven=True):
    issues = [] if age["state"] == "current" else [age["text"]]
    if not proven:
        issues.append("The calculation stopped at its time limit, so a cheaper plan may exist.")
    for k in q:
        if P[k]["plant_eff"] is None:
            issues.append(f"{P[k]['plant']} has no total daily limit on file, so the load of its other products is not checked.")
        if P[k]["hist"]["history_days"] < 45:
            issues.append(f"{P[k]['plant']} has only {P[k]['hist']['history_days']} days of history for this product.")
        if P[k]["lane"]["data_class"] != "actual":
            issues.append(f"Freight from {P[k]['plant']} is {'a public market price' if P[k]['lane']['data_class'] == 'public' else 'estimated'}, not a contracted rate.")
        if P[k]["rej"] is None:
            issues.append(f"{P[k]['plant']} has no rejection data; its quality loss is not included.")
        if P[k]["hist"]["approval_status"] == "Trial":
            issues.append(f"{P[k]['plant']} makes this product only on trial.")
    if econ["price"] is not None and econ["data_class"] == "simulated":
        issues.append("The selling price is a demo figure that nobody in the company has entered, so the contribution is not real.")
    if not complete:
        issues.append("Free capacity is estimated because the order book is not marked complete.")
    if ds["data_type"] == "simulated":
        issues.append("The underlying data is simulated.")
    return {"level": "high" if not issues else "medium" if len(issues) <= 3 else "low", "issues": issues}


# ---------------- persistence and approval ----------------
def say_day(d) -> str:
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d.day} {d:%B %Y}"


def plan_key(r: dict) -> str | None:
    """Short fingerprint of everything a person agrees to. The screen sends it back with the approval, so nobody approves a plan they did not see."""
    p = clean(r.get("plan"))
    if not p:
        return None
    say = [sorted([x["plant_id"], x["units"], str(x["ready_date"]), str(x["delivery_date"])] for x in p["rows"]), round(p["landed"]), str(clean(r["request"]["start_date"]))]
    return hashlib.sha256(json.dumps(say).encode()).hexdigest()[:16]


def compare(old: dict, new: dict) -> tuple[list[dict], bool]:
    """([{what, before, after, material}], anything material?) between the plan that was reviewed and today's plan."""
    a, b, out = old["plan"], new["plan"], []

    def put(what, x, y, material=True):
        if x != y:
            out.append({"what": what, "before": x, "after": y, "material": material})
    split = lambda p: " + ".join(f"{r['plant']} {r['units']:,}" for r in sorted(p["rows"], key=lambda r: r["plant"]))
    dates = lambda p, k: " + ".join(f"{r['plant']} {say_day(r[k])}" for r in sorted(p["rows"], key=lambda r: r["plant"]))
    put("Allocation", split(a), split(b))
    put("Production start", say_day(old["request"]["start_date"]), say_day(new["request"]["start_date"]))
    put("Production ready", dates(a, "ready_date"), dates(b, "ready_date"))
    put("Delivery date", say_day(a["delivery_date"]), say_day(b["delivery_date"]))
    for what, f in (("Total delivered cost", lambda p: p["landed"]), ("Making cost, with rejects", lambda p: p["manufacturing"] + p["quality_loss"]), ("Freight and handling", lambda p: p["logistics"])):
        if abs(f(a) - f(b)) > 1:
            put(what, inr(f(a)), inr(f(b)))
    x, y = a.get("expected_acceptance"), b.get("expected_acceptance")
    if (x is None) != (y is None) or (x is not None and abs(x - y) > 1e-4):
        put("Expected acceptance", *("not known" if v is None else f"{v * 100:.2f}%" for v in (x, y)))
    out_ = lambda r: ", ".join(sorted(e["plant"] for e in r.get("excluded", []))) or "none"
    put("Plants that cannot take it", out_(old), out_(new), False)
    put("Records used, up to", *(say_day(r["request"]["history_to"]) for r in (old, new)), False)
    return out, any(c["material"] for c in out)


def reserve(db: Session, dataset_id: int) -> None:
    """Wait for my turn. Everything after this, until the commit or rollback, runs alone for the dataset, in any process and on both databases.

    It works because the first statement of the transaction updates one shared row: PostgreSQL makes the next one wait for that row,
    SQLite makes it wait for the file. Reading before that would see old bookings, so the session starts a new transaction here."""
    db.rollback()
    try:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SET LOCAL lock_timeout = '20s'"))
        turn = update(CapacityLock).where(CapacityLock.dataset_id == dataset_id).values(turns=CapacityLock.turns + 1).execution_options(synchronize_session=False)
        if not db.execute(turn).rowcount:
            try:
                db.add(CapacityLock(dataset_id=dataset_id, turns=1)); db.flush()
            except IntegrityError:                 # someone else made the row in the same moment
                db.rollback()
                db.execute(turn)
    except OperationalError as e:
        db.rollback()
        raise ApiError(503, "busy", "Another approval or import is still being worked on. Nothing was changed. Try again in a moment.") from e


OPEN = ("proposed", "needs_analysis")


def same_orders(db: Session, dataset_id: int, product_id: int, destination_id: int, quantity: int, due_date: date | None) -> list[dict]:
    """Orders that look identical and are still open or approved, newest first."""
    C = CustomerOrder
    q = select(C).where(C.dataset_id == dataset_id, C.product_id == product_id, C.destination_id == destination_id, C.quantity == quantity, C.due_date == due_date if due_date else C.due_date.is_(None),
                        C.status.in_((*OPEN, *ACTIVE)), C.is_demo.is_(False)).order_by(C.id.desc())
    return [{"id": o.id, "status": o.status, "note": o.note, "created_at": o.created_at.isoformat()} for o in db.scalars(q.limit(5))]


def save_order(db: Session, req: dict, result: dict, note: str | None = None, separate: bool | None = None, actor: str | None = None) -> CustomerOrder:
    """separate=False: refuse when an identical order is already waiting for approval. True or None: the person says it is another order, or did not ask."""
    rq = result["request"]
    due = date.fromisoformat(rq["due_date"]) if rq["due_date"] else None
    if separate is False:
        reserve(db, result["dataset"]["id"])       # two quick clicks: the second one sees the first
        twins = [t for t in same_orders(db, result["dataset"]["id"], result["product"]["id"], result["destination"]["id"], rq["quantity"], due) if t["status"] in OPEN]
        if twins:
            db.rollback()
            raise ApiError(409, "duplicate_proposal", f"The same order is already waiting for approval (order {twins[0]['id']}): same product, city, quantity and date. Open it, or confirm that this is a separate order.", {"existing": twins})
    o = CustomerOrder(dataset_id=result["dataset"]["id"], product_id=result["product"]["id"], destination_id=result["destination"]["id"], quantity=rq["quantity"], start_date=date.fromisoformat(rq["start_date"]), due_date=due,
                      priority=rq["priority"], status="proposed", note=note, request={**clean(req), "made_by": actor}, result=result)
    db.add(o); db.flush()
    db.add(AuditLog(action="order_created", detail={"id": o.id, "dataset_id": o.dataset_id, "after": {"status": o.status, "product_id": o.product_id, "destination_id": o.destination_id, "quantity": o.quantity, "due_date": o.due_date}}, actor=actor))
    db.commit()
    return o


def approve_order(db: Session, order: CustomerOrder, actor: str, seen: str | None = None, allowed=None) -> dict:
    """Reserve capacity for one order, once. Everything is checked again inside one protected transaction:
    the status, the dates, the free capacity, and that the plan is still the one that was reviewed.
    seen: the plan key shown to the person. allowed: called with the cost, to check the person's approval limit."""
    oid, ds_id = order.id, order.dataset_id
    try:
        reserve(db, ds_id)
        order = db.get(CustomerOrder, oid, populate_existing=True)
        if order is None:
            raise ApiError(404, "not_found", "Order does not exist.")
        done = db.get(OrderApproval, oid)
        if done and order.status == "approved":
            raise ApiError(409, "already_approved", "This order is already approved. Its capacity is reserved once, and nothing was booked again.", {"by": done.actor, "at": done.approved_at.isoformat()})
        if done or order.status != "proposed":
            raise ApiError(409, "already_approved" if order.status == "approved" else "not_proposed", f"This order is already {order.status.replace('_', ' ')}. Nothing was changed.")
        access.second_person(db, (order.request or {}).get("made_by") or db.scalar(select(OrderInbox.created_by).where(OrderInbox.order_id == oid)), actor)
        today, old = bizcal.today(), order.result
        if order.due_date and order.due_date < today:
            raise ApiError(409, "due_date_passed", f"The delivery date, {say_day(order.due_date)}, has passed. This plan can no longer be approved. Reject it and make a new one with a new date.")
        r = {**(order.request or {}), "dataset_id": ds_id, "due_date": order.due_date, "start_date": max(order.start_date, today)}      # days that have passed are not capacity
        fresh = allocate(db, r, exclude_order=oid)
        if fresh["status"] == "not_solved":
            raise ApiError(503, "not_solved", fresh["message"] + " Nothing was approved.")
        if fresh["status"] not in SOLVED:
            raise ApiError(409, "no_longer_feasible", "Capacity has changed since this was proposed: " + fresh["message"])
        if why := feasible.allowed(db, fresh["feasibility"]):
            raise ApiError(409, "not_sure_enough", why)
        changes, material = compare(old, fresh)
        if material:
            order.result = {**fresh, "changes": changes, "before": {"plan": old["plan"], "start_date": old["request"]["start_date"], "delivery_date": old["plan"]["delivery_date"], "landed": old["plan"]["landed"]}}
            order.start_date = r["start_date"]
            db.add(AuditLog(action="order_replanned", detail={"id": oid, "before": {"plan_key": old.get("plan_key"), "landed": old["plan"]["landed"]}, "after": {"plan_key": fresh["plan_key"], "landed": fresh["plan"]["landed"]}}, actor=actor))
            db.commit()
            raise ApiError(409, "plan_changed", "The plan has changed since you last looked, so nothing was approved. Compare the two and decide again.", {"changes": changes, "plan_key": fresh["plan_key"]})
        if seen and seen != fresh["plan_key"]:
            raise ApiError(409, "plan_changed", "This plan was updated after you opened it, so nothing was approved. Look at the current plan and decide again.", {"changes": (old or {}).get("changes") or changes, "plan_key": fresh["plan_key"]})
        if allowed:
            allowed(fresh["plan"]["landed"])
        db.add(OrderApproval(order_id=oid, actor=actor, plan_key=fresh["plan_key"]))
        order.status, order.start_date = "approved", r["start_date"]
        db.add(AuditLog(action="order_approved", detail={"id": oid, "plan_key": fresh["plan_key"], "landed": fresh["plan"]["landed"], "split": {x["plant"]: x["units"] for x in fresh["plan"]["rows"]}, "before": {"status": "proposed"}, "after": {"status": "approved"}}, actor=actor))
        for x in fresh["plan"]["rows"]:
            db.add(OrderAllocation(order_id=oid, plant_id=x["plant_id"], units=x["units"], production_end=date.fromisoformat(x["ready_date"]), landed_cost=D(x["landed"])))
            for s in x.get("schedule") or ():                      # the times on the lines, and the material for each day
                db.add(ScheduleSlot(order_id=oid, line_id=s["line_id"], product_id=order.product_id, shift_id=s["shift_id"], starts_at=feasible.when(s["start"]), ends_at=feasible.when(s["end"]), kind=s["kind"], units=s["units"]))
            for m, day, n in x.get("material_use") or ():
                db.add(MaterialReservation(order_id=oid, plant_id=x["plant_id"], material_id=m, recipe_id=x["recipe"]["id"], needed_on=date.fromisoformat(day), quantity=n))
        _record_decision(db, order, fresh, actor)
        db.commit()
        return fresh
    except IntegrityError as e:                     # the database refused a second approval
        db.rollback()
        raise ApiError(409, "already_approved", "This order was approved in the same moment by someone else. Nothing was booked twice.") from e
    except Exception:
        db.rollback()                               # all or nothing, and the next person does not have to wait
        raise


def _record_decision(db: Session, order: CustomerOrder, fresh: dict, actor: str) -> None:
    alt = [c for c in fresh["comparisons"] if c["key"] == "no_freight" and c["feasible"]]
    db.add(Decision(title=f"Order {order.id}: {order.quantity:,} {fresh['product']['name']} to {fresh['destination']['name']}", category="order_allocation",
                    dataset_id=order.dataset_id, order_id=order.id, data_class=fresh["dataset"]["data_type"], status="approved",
                    expected_saving=D(round(alt[0]["difference"], 2)) if alt and fresh["request"]["objective"] == "landed" else None,
                    evidence={"action": " + ".join(f"{x['plant']} {x['units']:,}" for x in fresh["plan"]["rows"]), "reasons": fresh["reasons"],
                              "baseline": "Saving is measured against choosing on manufacturing cost alone.", "landed": fresh["plan"]["landed"], "data_age": fresh["freshness"]["text"]},
                    history=[{"at": bizcal.today().isoformat(), "status": "approved", "by": actor, "reason": "Plan approved. Capacity is reserved; production is not started."}]))


from . import green, manpower  # noqa: E402  - last, because green.py uses inr() from this file
