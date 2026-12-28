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

import math
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
from ortools.linear_solver import pywraplp
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CustomerOrder, Dataset, Decision, Destination, OrderAllocation, Plant, Product, Setting
from . import analytics as an
from . import logistics as lg
from . import public_rates as pr
from . import recommend as rc
from .analytics import ApiError
from .logistics import D, money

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


def committed_units(db: Session, dataset_id: int, product_id: int, start: date, exclude_order: int | None = None) -> dict[int, list]:
    """plant_id -> [(production_end, units)] of approved orders whose production has not ended before `start`."""
    q = (select(OrderAllocation.plant_id, OrderAllocation.production_end, OrderAllocation.units)
         .join(CustomerOrder, CustomerOrder.id == OrderAllocation.order_id)
         .where(CustomerOrder.dataset_id == dataset_id, CustomerOrder.product_id == product_id,
                CustomerOrder.status.in_(ACTIVE), OrderAllocation.production_end >= start))
    if exclude_order:
        q = q.where(CustomerOrder.id != exclude_order)
    out: dict[int, list] = {}
    for pid, end, units in db.execute(q):
        out.setdefault(pid, []).append((end, units))
    return out


def _free_capacity(eff: float, start: date, ready_by: date, book: list) -> tuple[int, int]:
    """(units that can be ready by `ready_by`, units already booked up to then).

    Work is done in due-date order, so for EVERY date T from ready_by onwards:  booked(due <= T) + new <= output(start..T).
    Taking the minimum over those dates guarantees that accepting the new order cannot make any existing booking late."""
    due = lambda t: sum(u for end, u in book if end <= t)
    dates = [ready_by] + [end for end, _ in book if end > ready_by]
    free = min(eff * rc._wd(start, t) - due(t) for t in dates)
    return max(0, math.floor(free + 1e-9)), due(ready_by)


# ---------------- solver ----------------
def _solve(P: list[dict], qty: int, upt: int, setup: float, min_batch: int, objective: str, use_freight: bool = True):
    P = [p for p in P if p["cap"] > 0]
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
        cost = s.Sum([p["good_cost"] * x[i] + setup * y[i] + (p["truck_cost"] * n[i] if use_freight else 0) for i, p in enumerate(P)])
        return s, x, y, cost
    s, x, y, cost = build()
    if objective == "landed":
        s.Minimize(cost)
    else:
        def primary(s, x, y):
            if objective == "quality":
                return s.Sum([(p["rej"] or 0) * x[i] for i, p in enumerate(P)])
            t = s.NumVar(0, s.infinity(), "")
            for i, p in enumerate(P):          # production days + transit, only for plants that are used
                s.Add(x[i] / p["eff"] + (p["busy_days"] + p["transit"]) * y[i] <= t)
            return t
        e = primary(s, x, y)
        s.Minimize(e)
        if s.Solve() != pywraplp.Solver.OPTIMAL:
            return None
        best = e.solution_value()
        s, x, y, cost = build()                # lexicographic: cheapest plan among the best on the objective
        s.Add(primary(s, x, y) <= best * (1 + 1e-6) + 1e-6)
        s.Minimize(cost)
    if s.Solve() != pywraplp.Solver.OPTIMAL:
        return None
    return {p["plant_id"]: int(round(v.solution_value())) for p, v in zip(P, x) if v.solution_value() > 0.5}


def _soonest(P: list[dict], qty: int, upt: int, setup: float, min_batch: int, start: date, limit: date):
    """The earliest delivery on the calendar, and the cheapest plan that keeps it.

    The solver's own 'fastest' counts parts of working days. Plants stop on Sundays and trucks do not, so a plan that is faster on
    paper can arrive a day later. Here every day is tried in turn, with the same dates _price_plan shows."""
    for d in range((limit - start).days + 1):
        day = start + timedelta(days=d)
        can = [{**p, "cap": max(0, min(p["cap"], math.floor(p["eff"] * (rc._wd(start, day - timedelta(days=p["transit"])) - p["busy_days"]) + 1e-9)))} for p in P]
        if sum(p["cap"] for p in can) >= qty and (q := _solve(can, qty, upt, setup, min_batch, "landed")):
            return q
    return _solve(P, qty, upt, setup, min_batch, "fastest")


def _carbon(db, ds_id: int, pid: int, plist: list[dict], price: float) -> list[dict] | None:
    """The same plants with CO2 added as a cost, for choosing only. None if any plant's CO2 is unknown: comparing half-known figures would mislead."""
    u, km = green.per_unit(db, ds_id), green.factors(db)["truck_kg_per_km"]["value"]
    if any((p["plant_id"], pid) not in u for p in plist):
        return None
    return [{**p, "good_cost": p["good_cost"] + u[(p["plant_id"], pid)] * price / 1000, "truck_cost": p["truck_cost"] + float(p["lane"]["distance_km"]) * km * price / 1000} for p in plist]


def _price_plan(P: dict[int, dict], q: dict[int, int], upt: int, setup: Decimal, start: date, price: Decimal | None) -> dict:
    """Value a plan with exact decimals. Total landed = manufacturing + quality loss + freight + handling + setup."""
    rows = []
    for pid, units in q.items():
        p = P[pid]
        trucks = math.ceil(units / upt)
        base = money(D(p["unit_cost"]) * units)
        loss = money(D(p["good_cost"]) * units) - base
        fr, ld = p["lane"]["freight_per_truck"] * trucks, p["lane"]["loading_per_truck"] * trucks
        days = max(1, math.ceil(units / p["eff"] + p["busy_days"] - 1e-9))
        ready = np.busday_offset(start, days - 1, roll="forward", weekmask=rc.WEEKMASK).astype(object)
        rows.append({"plant_id": pid, "plant": p["plant"], "units": units, "trucks": trucks, "truck_fill": units / (trucks * upt),
                     "manufacturing": base, "quality_loss": loss, "freight": fr, "handling": ld, "setup": setup,
                     "landed": base + loss + fr + ld + setup, "production_days": days, "ready_date": ready,
                     "delivery_date": ready + timedelta(days=p["transit"]), "transit_days": p["transit"],
                     "capacity_share": units / p["cap"] if p["cap"] else None, "expected_rejects": (p["rej"] or 0) * units / (1 - (p["rej"] or 0))})
    tot = {k: sum((r[k] for r in rows), Decimal(0)) for k in ("manufacturing", "quality_loss", "freight", "handling", "setup", "landed")}
    units = sum(q.values())
    rej_ok = all(P[r["plant_id"]]["rej"] is not None for r in rows)
    rev = money(price * units) if price is not None else None
    return {"rows": rows, **tot, "logistics": tot["freight"] + tot["handling"], "landed_per_unit": tot["landed"] / units, "units": units,
            "delivery_date": max(r["delivery_date"] for r in rows), "plants_used": len(rows),
            "expected_acceptance": (1 - sum((P[r["plant_id"]]["rej"]) * r["units"] for r in rows) / units) if rej_ok else None,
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
def allocate(db: Session, req: dict, exclude_order: int | None = None) -> dict:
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
    start = req.get("start_date") or date.today()
    due = req.get("due_date")
    if due and due < start:
        raise ApiError(422, "bad_deadline", "The delivery date is before the start date.")
    limit = due or start + timedelta(days=HORIZON)
    safety = SAFETY_DAYS[priority] if due else 0
    econ = lg.economics(db, prod.id)
    if not econ["units_per_truck"]:
        raise ApiError(422, "missing_truck_load", f"Set how many units of {prod.name} fit in a truck (Data > Logistics & Prices). Transport cannot be costed without it.")
    upt, assume = econ["units_per_truck"], lg.get_assumptions(db)
    setup, min_batch = money(assume["order_setup_cost"]), int(req.get("min_batch_units") or 0)

    ds = an.resolve_dataset(db, req.get("dataset_id"))
    complete = book_complete(db, ds.id)
    base = rc.recommend(db, {"dataset_id": ds.id, "product_id": prod.id, "quantity": qty, "start_date": start, "deadline": None,
                             "min_acceptance_pct": req.get("min_acceptance_pct"), "objective": "balanced", "_allow_partial": True,
                             "_ignore_commitments": complete}, persist=False)
    lanes = lg.lanes_to(db, dest)
    book = committed_units(db, ds.id, prod.id, start, exclude_order)
    excluded, P = [{k: e[k] for k in ("plant_id", "plant", "stage", "reasons")} for e in base["excluded"]], {}
    for r in base["ranking"]:
        pid, why = r["plant_id"], None
        lane = lanes.get(pid)
        if not lane:
            why = "No location or freight lane on file, so transport cannot be costed. Add coordinates in Master Data."
        elif r["est_unit_cost"] is None:
            why = "No manufacturing cost history for this product, so it cannot be priced."
        elif not r["effective_daily_output"]:
            why = "Capacity cannot be determined."
        if why:
            excluded.append({"plant_id": pid, "plant": r["plant"], "stage": "data", "reasons": [why]})
            continue
        rej = r["rejection_rate"]
        acc = 1 - (rej or 0)
        if acc <= 0:
            excluded.append({"plant_id": pid, "plant": r["plant"], "stage": "data", "reasons": ["Every recorded unit was rejected."]})
            continue
        eff = r["effective_daily_output"] * acc
        last_ready = limit - timedelta(days=lane["transit_days"] + safety)
        wd = rc._wd(start, last_ready)
        cap, booked = _free_capacity(eff, start, last_ready, book.get(pid, []))
        P[pid] = {"plant_id": pid, "plant": r["plant"], "unit_cost": r["est_unit_cost"], "good_cost": r["est_unit_cost"] / acc, "rej": rej,
                  "eff": eff, "cap": cap, "booked": booked, "book": book.get(pid, []), "busy_days": booked / eff, "lane": lane, "transit": lane["transit_days"],
                  "truck_cost": float(lane["freight_per_truck"] + lane["loading_per_truck"]), "window_days": wd, "hist": r}
    plist = list(P.values())
    out = {"dataset": base["dataset"], "product": {"id": prod.id, "name": prod.name}, "destination": {"id": dest.id, "name": dest.name},
           "request": {"quantity": qty, "start_date": start, "due_date": due, "priority": priority, "safety_days": safety, "objective": objective,
                       "objective_label": OBJECTIVES[objective], "min_batch_units": min_batch or None, "min_acceptance_pct": base["request"]["min_acceptance_pct"],
                       "history_from": base["request"]["history_from"], "history_to": base["request"]["history_to"], "units_per_truck": upt},
           "capacity_basis": "order_book" if complete else "history_proxy", "excluded": excluded, "status": "optimal", "plan": None, "options": [],
           "comparisons": [], "transport_effect": None, "reasons": [], "risks": [], "assumptions": _assumptions(assume, complete, safety, econ, lanes, P)}
    # every eligible plant as a stand-alone option, so the user can see why it won or lost
    for p in plist:
        o = {"plant_id": p["plant_id"], "plant": p["plant"], "available_units": p["cap"], "booked_units": p["booked"], "can_do_alone": p["cap"] >= qty,
             "distance_km": p["lane"]["distance_km"], "lane_class": p["lane"]["data_class"], "lane_source": p["lane"]["source"], "transit_days": p["transit"], "acceptance": None if p["rej"] is None else 1 - p["rej"],
             "on_time": p["hist"]["on_time_delivery"], "unit_cost": p["unit_cost"], "history_days": p["hist"]["history_days"]}
        o["plan"] = _price_plan(P, {p["plant_id"]: qty}, upt, setup, start, econ["price"]) if p["cap"] >= qty and qty >= min_batch else None
        out["options"].append(o)
    out["options"].sort(key=lambda o: (o["plan"] is None, o["plan"]["landed"] if o["plan"] else 0, -o["available_units"]))
    if not P:
        out.update(status="infeasible", message="No plant can take this order. See the reasons for each plant.")
        return clean(out)
    eco = green.mode(db)
    carbon = _carbon(db, ds.id, prod.id, plist, eco["carbon_price"]) if eco["mode"] == "sustainable" and objective == "landed" else None
    solve = lambda how: _soonest(plist, qty, upt, float(setup), min_batch, start, limit) if how == "fastest" else _solve(plist, qty, upt, float(setup), min_batch, how)
    q = _solve(carbon, qty, upt, float(setup), min_batch, objective) if carbon else solve(objective)
    if q is None:
        total = sum(p["cap"] for p in plist)
        short = max(0, qty - total)
        out.update(status="infeasible", shortfall=short, max_deliverable=total, message=(
            f"At most {total:,} good units can reach {dest.name} by {limit}; the order is short by {short:,}." if short else
            "Capacity is enough in total, but the minimum batch size cannot be met. Lower it and try again."))
        out["earliest_full_delivery"] = _earliest(plist, qty, start, safety) if short else None
        return clean(out)
    plan = _price_plan(P, q, upt, setup, start, econ["price"])
    out["plan"] = plan
    # ---- alternatives on identical data ----
    comps = []

    def add(key, label, alloc, kind):
        if alloc is None:
            comps.append({"key": key, "label": label, "kind": kind, "feasible": False})
            return
        pl = _price_plan(P, alloc, upt, setup, start, econ["price"])
        comps.append({"key": key, "label": label, "kind": kind, "feasible": True, "same_as_plan": alloc == q, "landed": pl["landed"],
                      "difference": pl["landed"] - plan["landed"], "delivery_date": pl["delivery_date"], "expected_acceptance": pl["expected_acceptance"],
                      "split": {P[k]["plant"]: v for k, v in alloc.items()}})
    for k, lab in OBJECTIVES.items():
        if k != objective:
            add(k, lab, solve(k), "objective")
    if carbon:
        add("no_carbon", "Lowest cost, without counting CO₂", _solve(plist, qty, upt, float(setup), min_batch, "landed"), "baseline")
        out["assumptions"].append(f"Sustainability-aware mode: CO₂ counts as ₹{eco['carbon_price']:,.0f} a tonne when plants are chosen. The costs shown are real costs, without it.")
    elif eco["mode"] == "sustainable" and objective == "landed":
        out["assumptions"].append("Sustainability-aware mode is on, but the electricity for this product is not recorded at every plant, so CO₂ was not counted.")
    blind = _solve(plist, qty, upt, float(setup), min_batch, "landed", use_freight=False)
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
    out["confidence"] = _confidence(P, q, econ, complete, out["dataset"])
    out = clean(out)
    out["emissions"] = green.order_view(db, out)
    out["workforce"] = manpower.order_view(db, out)
    return out


def _earliest(P, qty, start, safety):
    """First calendar day by which the eligible plants together can deliver the full quantity (searched, capped at 2 years)."""
    for d in range(1, 731):
        day = start + timedelta(days=d)
        if sum(_free_capacity(p["eff"], start, day - timedelta(days=p["transit"] + safety), p["book"])[0] for p in P) >= qty:
            return day
    return None


def _assumptions(a, complete, safety, econ, lanes, P):
    lst = ["Plants run Monday-Saturday; transit is counted in calendar days.",
           "Unit cost, rejection rate and machine availability come from the last 90 days of the dataset, not from a quote.",
           "Costs are per good unit: rejected units are made and paid for but not delivered."]
    lst.append("Free capacity = product capacity less approved orders in the order book." if complete else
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
    lst.append("Raw-material stock is not checked: no inventory data is loaded.")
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
    if plan["contribution"] is not None and plan["contribution"] < 0:
        risks.insert(0, "This order loses money at the selling price on file.")
    return why, risks


def _confidence(P, q, econ, complete, ds):
    issues = []
    for k in q:
        if P[k]["hist"]["history_days"] < 45:
            issues.append(f"{P[k]['plant']} has only {P[k]['hist']['history_days']} days of history for this product.")
        if P[k]["lane"]["data_class"] != "actual":
            issues.append(f"Freight from {P[k]['plant']} is {'a public market price' if P[k]['lane']['data_class'] == 'public' else 'estimated'}, not a contracted rate.")
        if P[k]["rej"] is None:
            issues.append(f"{P[k]['plant']} has no rejection data; its quality loss is not included.")
    if not complete:
        issues.append("Free capacity is estimated because the order book is not marked complete.")
    if ds["data_type"] == "simulated":
        issues.append("The underlying data is simulated.")
    return {"level": "high" if not issues else "medium" if len(issues) <= 3 else "low", "issues": issues}


# ---------------- persistence and approval ----------------
def save_order(db: Session, req: dict, result: dict, note: str | None = None) -> CustomerOrder:
    o = CustomerOrder(dataset_id=result["dataset"]["id"], product_id=result["product"]["id"], destination_id=result["destination"]["id"],
                      quantity=result["request"]["quantity"], start_date=date.fromisoformat(result["request"]["start_date"]),
                      due_date=date.fromisoformat(result["request"]["due_date"]) if result["request"]["due_date"] else None,
                      priority=result["request"]["priority"], status="proposed", note=note, request=clean(req), result=result)
    db.add(o)
    db.commit()
    return o


def approve_order(db: Session, order: CustomerOrder, actor: str) -> dict:
    """Re-solve with today's bookings before committing capacity, so two approvals can never use the same capacity."""
    if order.status != "proposed":
        raise ApiError(409, "not_proposed", f"This order is already {order.status}.")
    r = dict(order.request or {})
    for k in ("start_date", "due_date"):
        r[k] = date.fromisoformat(r[k]) if r.get(k) else None
    r["start_date"] = order.start_date
    fresh = allocate(db, {**r, "dataset_id": order.dataset_id}, exclude_order=order.id)
    if fresh["status"] != "optimal":
        raise ApiError(409, "no_longer_feasible", "Capacity has changed since this was proposed: " + fresh["message"])
    old = {x["plant_id"]: x["units"] for x in order.result["plan"]["rows"]}
    new = {x["plant_id"]: x["units"] for x in fresh["plan"]["rows"]}
    if old != new or abs(fresh["plan"]["landed"] - order.result["plan"]["landed"]) > 1:
        order.result = fresh
        db.commit()
        raise ApiError(409, "plan_changed", "The best plan has changed since you last looked. The new plan is now shown; review it and approve again.")
    order.status = "approved"
    for x in fresh["plan"]["rows"]:
        order.allocations.append(OrderAllocation(plant_id=x["plant_id"], units=x["units"], production_end=date.fromisoformat(x["ready_date"]), landed_cost=D(x["landed"])))
    alt = [c for c in fresh["comparisons"] if c["key"] == "no_freight" and c["feasible"]]
    db.add(Decision(title=f"Order {order.id}: {order.quantity:,} {fresh['product']['name']} to {fresh['destination']['name']}", category="order_allocation",
                    dataset_id=order.dataset_id, order_id=order.id, data_class=fresh["dataset"]["data_type"], status="approved",
                    expected_saving=D(round(alt[0]["difference"], 2)) if alt and fresh["request"]["objective"] == "landed" else None,
                    evidence={"action": " + ".join(f"{x['plant']} {x['units']:,}" for x in fresh["plan"]["rows"]), "reasons": fresh["reasons"],
                              "baseline": "Saving is measured against choosing on manufacturing cost alone.", "landed": fresh["plan"]["landed"]},
                    history=[{"at": date.today().isoformat(), "status": "approved", "by": actor, "reason": "Order allocation approved"}]))
    db.commit()
    return fresh


from . import green, manpower  # noqa: E402  - last, because green.py uses inr() from this file
