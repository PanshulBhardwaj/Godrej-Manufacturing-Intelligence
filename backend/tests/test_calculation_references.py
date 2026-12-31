"""The figures of the app against second calculations written from docs/MANUFACTURING_CALCULATIONS.md and docs/SCORING.md.

The references below use none of the app's own calculation code: they are plain loops, exact decimals, or a try of every possible answer.
Every random case has a fixed seed. What was checked, how often and how exactly is in docs/CALCULATION_VALIDATION_REPORT.md."""
import io
import itertools
import math
import random
import statistics
import threading
from datetime import date, datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from openpyxl import Workbook
from sqlalchemy import func, select, update

from app import models as m
from app.database import SessionLocal
from app.services import allocation as al
from app.services import analytics as an
from app.services import causes, demand
from app.services import maximise as mx
from app.services import optimize as op
from app.services import profit as pf
from app.services import recommend as rc
from app.services import rootcause as root
from app.services import savings as sv
from app.services import scoring as sc
from app.services import strategy as stg
from app.services import workflows_ops as wo

from .small import MON, Small, freeze

D, SETUP = timedelta, 15_000                    # rupees for each plant an order uses, the app's starting assumption
pytestmark = pytest.mark.filterwarnings("ignore")


@pytest.fixture(scope="module")
def company(client):
    s = Small(); yield s; s.remove()


@pytest.fixture
def w(company, monkeypatch):
    freeze(monkeypatch); company.clear(); figures(company); yield company; company.clear(); figures(company)


def figures(w, plant=None, cost=None, rejected=0, stopped=0.0, daily=2000, whole=5000, truck=1000, loading=0, road=1, upt=1000):
    """The recorded figures of one plant, or the ordinary ones of both. cost: rupees for a day of 2,000 units; stopped: hours of 20."""
    with SessionLocal() as db:
        for p, usual in ((w.a, 20_000), (w.b, 24_000)):
            if plant in (None, p):
                db.execute(update(m.ProductionRecord).where(m.ProductionRecord.dataset_id == w.ds, m.ProductionRecord.plant_id == p).values(planned_qty=2000, produced_qty=2000, total_cost=usual if cost is None else cost, rejected_qty=rejected, scheduled_hours=20, downtime_hours=stopped, labor_cost=None, energy_cost=None, energy_kwh=None, capacity_available=None))
                db.execute(update(m.PlantProduct).where(m.PlantProduct.plant_id == p).values(daily_capacity_units=daily)); db.execute(update(m.Plant).where(m.Plant.id == p).values(registered_capacity_units_per_day=whole))
                db.execute(update(m.LogisticsLane).where(m.LogisticsLane.plant_id == p).values(freight_per_truck=truck, loading_per_truck=loading, transit_days=road))
        db.execute(update(m.ProductEconomics).where(m.ProductEconomics.product_id.in_((w.p1, w.p2))).values(units_per_truck=upt, net_selling_price=50)); db.commit()


def ask(w, qty, deadline=MON + D(4), **k):
    return {"dataset_id": w.ds, "product_id": w.p1, "quantity": qty, "start_date": MON, "deadline": deadline, "objective": "cost", **k}


def compare(w, *a, **k):
    with SessionLocal() as db:
        return rc.recommend(db, ask(w, *a, **k), persist=False)


def split(w, *a, **k):
    with SessionLocal() as db:
        return op.optimize(db, ask(w, *a, **k), persist=False)


def nth_working_day(n):
    d = MON
    while n > (d.weekday() != 6):
        n -= d.weekday() != 6; d += D(1)
    return d


# ---------------- orders: which plants, how much, what it costs, when ----------------
def cheapest_of_all(P, qty, upt, batch, price):
    """Every way to divide the units over the plants."""
    best = None
    for x in itertools.product(*[range(p["cap"] + 1) for p in P[:-1]]):
        x = (*x, qty - sum(x))
        if 0 <= x[-1] <= P[-1]["cap"] and not any(0 < v < batch for v in x) and (best is None or price(P, x, upt) < best):
            best = price(P, x, upt)
    return best


def test_no_other_split_of_a_small_order_is_better():
    rnd, seen = random.Random(11), {"plan": 0, "impossible": 0, "split": 0}
    money = lambda P, x, upt: sum(p["good_cost"] * v + math.ceil(v / upt) * p["truck_cost"] + 15 * (v > 0) for p, v in zip(P, x))
    spoiled = lambda P, x, upt: sum(p["rej"] / (1 - p["rej"]) * v for p, v in zip(P, x))
    for case in range(250):
        P = [dict(plant_id=i, cap=rnd.choice([0, rnd.randint(1, 25), rnd.randint(1, 25)]), rej=rnd.choice([0, .01, rnd.uniform(0, .3)]), good_cost=round(rnd.uniform(1, 90), 4), truck_cost=float(rnd.randint(0, 300)), eff=1.0, busy_days=0, transit=1, plant_eff=None, plant_busy=0.0) for i in range(rnd.randint(1, 3))]
        total = sum(p["cap"] for p in P)
        qty, batch = max(1, rnd.choice([total, total + 1, rnd.randint(1, max(1, total))])), rnd.choice([0, 0, 0, 5])
        upt = max(1, math.ceil(qty / rnd.uniform(.5, 5)))
        for goal, value in (("landed", money), ("quality", spoiled)):
            q, best = al._solve(P, qty, upt, 15, batch, goal), cheapest_of_all(P, qty, upt, batch, value)
            assert (q is None) == (best is None), (case, goal)
            if q is None:
                seen["impossible"] += 1; continue
            x = [q.get(p["plant_id"], 0) for p in P]
            assert sum(x) == qty and all(v <= p["cap"] and not 0 < v < batch for v, p in zip(x, P)), (case, goal, x)
            assert value(P, x, upt) <= best + 1e-4, (case, goal, x)
            seen["plan"] += 1; seen["split"] += len(q) > 1
    assert all(v > 25 for v in seen.values()), seen


def test_an_order_costs_what_the_records_and_lanes_say(client, w):
    """Cost, rejects, freight, capacity, dates and the choice between two plants, from the records to the rupee. Every number of units at the first plant is tried."""
    rnd, seen = random.Random(12), {"plan": 0, "split": 0, "impossible": 0}
    for case in range(40):
        P, upt = {}, rnd.choice([300, 777, 1000, 5000])
        for p in (w.a, w.b):
            x = dict(cost=rnd.randint(1_000_000, 9_000_000) / 100, rejected=rnd.choice([0, rnd.randint(1, 400)]), stopped=rnd.choice([0, 1.5, 3.7]), daily=rnd.choice([0, 700, 1500, 2000]), whole=rnd.choice([1000, 5000]), truck=rnd.randint(50_000, 4_000_000) / 100, loading=rnd.randint(0, 90_000) / 100, road=rnd.randint(1, 4))
            figures(w, p, **x, upt=upt); P[p] = x
        due, safety = MON + D(rnd.randint(1, 16)), rnd.choice([("normal", 0), ("high", 2), ("critical", 4)])
        cap, speed = {}, {}
        for p, x in P.items():
            good = 1 - x["rejected"] / 2000
            speed[p] = min(x["daily"], x["whole"]) * (1 - x["stopped"] / 20) * good
            last = due - D(x["road"] + safety[1])
            cap[p] = math.floor(speed[p] * sum((MON + D(i)).weekday() != 6 for i in range((last - MON).days + 1)) + 1e-6)
        total = sum(cap.values())
        qty = max(1, rnd.choice([total, total + 1, int(total * rnd.random()), rnd.randint(1, 9000)]))
        r = w.plan(qty, due=due, priority=safety[0])
        if qty > total:
            assert r["status"] == "infeasible" and r["plan"] is None and r.get("shortfall", qty - total) == qty - total, (case, qty, cap); seen["impossible"] += 1
            continue
        assert {o["plant_id"]: o["available_units"] for o in r["options"] if o["available_units"]} == {p: c for p, c in cap.items() if c}, case
        n = {w.a: np.arange(max(0, qty - cap[w.b]), min(qty, cap[w.a]) + 1)}; n[w.b] = qty - n[w.a]
        cost = sum(v * (P[p]["cost"] / 2000 / (1 - P[p]["rejected"] / 2000)) + np.ceil(v / upt) * (P[p]["truck"] + P[p]["loading"]) + SETUP * (v > 0) for p, v in n.items())
        assert r["status"] == "optimal" and r["plan"]["landed"] == pytest.approx(float(cost.min()), abs=.05), case
        for x in r["plan"]["rows"]:                                                    # each line by itself, in exact decimals
            f, u = P[x["plant_id"]], x["units"]
            each = Decimal(str(f["cost"])) / (2000 - f["rejected"])
            assert x["manufacturing"] + x["quality_loss"] == pytest.approx(float(each * u), abs=.02) and x["trucks"] == math.ceil(u / upt)
            assert Decimal(str(round(x["freight"] + x["handling"], 2))) == (Decimal(str(f["truck"])) + Decimal(str(f["loading"]))) * x["trucks"]
            ready = nth_working_day(math.ceil(u / speed[x["plant_id"]] - 1e-9))
            assert (x["ready_date"], x["delivery_date"]) == (str(ready), str(ready + D(f["road"]))), case
        assert max(x["delivery_date"] for x in r["plan"]["rows"]) <= str(due - D(safety[1]))
        seen["plan"] += 1; seen["split"] += len(r["plan"]["rows"]) > 1
    assert all(v >= 3 for v in seen.values()), seen


def test_changeovers_stops_and_approved_work_leave_exactly_the_minutes_that_are_left(client, w):
    """One line, 100 units an hour, 06:00 to 14:00. An approved order of the other product goes first; the reference walks through every minute."""
    rnd, late = random.Random(13), 0
    figures(w, w.b, daily=0)
    for case in range(14):
        w.clear(); line = w.lines(client, [w.a], second=True)[w.a]
        to1, to2, cost1, cost2 = rnd.randint(0, 300), rnd.randint(0, 300), rnd.randint(0, 9000), rnd.randint(0, 9000)
        w.add(client, "changeovers", from_product_id=w.p2, to_product_id=w.p1, minutes=to1, cost=cost1); w.add(client, "changeovers", from_product_id=w.p1, to_product_id=w.p2, minutes=to2, cost=cost2)
        a = datetime(2028, 1, 3, 6) + D(minutes=rnd.randint(0, 5000)); b = a + D(minutes=rnd.randint(30, 900))
        w.add(client, "stops", line_id=line, starts_at=a.strftime("%Y-%m-%d %H:%M"), ends_at=b.strftime("%Y-%m-%d %H:%M"))
        booked = rnd.randint(1, 12) * 100
        w.approve(client, booked, product=w.p2, due=MON + D(12))
        free = [t for d in range(6) for k in range(480) if not a <= (t := datetime(2028, 1, 3 + d, 6) + D(minutes=k)) < b]      # Monday to Saturday
        free = free[to2 + booked * 60 // 100:]                                           # what ran before is not known, so the first order needs a changeover too
        left = max(0, len(free) - to1) * 100 // 60
        assert w.plan(1, due=MON + D(6))["options"][0]["available_units"] == left, case
        qty = rnd.randint(1, left)
        x = w.plan(qty, due=MON + D(6))["plan"]["rows"][0]
        end = free[to1 + math.ceil(qty * 60 / 100 - 1e-6) - 1]
        assert (x["changeover"], x["changeover_minutes"], x["ready_date"]) == (cost1, to1, str(end.date())), case
        assert x["landed"] == pytest.approx(qty * 10 + math.ceil(qty / 1000) * 1000 + SETUP + cost1, abs=.02); late += end.date() > MON + D(2)
    assert late >= 3


def test_material_needed_follows_the_recipe_the_loss_and_the_rejects(client, w):
    rnd = random.Random(14)
    figures(w, w.b, daily=0)
    for case in range(12):
        w.clear(); rejected, loss, per, batch = rnd.choice([0, 100, 247]), rnd.choice([0, 3, 12.5]), rnd.randint(50, 900), rnd.choice([100, 1000])
        figures(w, w.a, rejected=rejected); good = 1 - rejected / 2000
        kind = rnd.choice(["made", "good"])
        mat = w.add(client, "materials", code=f"R{case}", name=f"Powder {case}", unit="kg", unit_cost=5)["id"]
        r = w.add(client, "recipes", product_id=w.p1, version="v", output_quantity=batch, output_is=kind)["id"]
        w.add(client, "recipe-items", recipe_id=r, material_id=mat, quantity=per * 1000, unit="g", loss_pct=loss); assert client.put(f"/api/setup/recipes/{r}", json={"status": "approved"}).status_code == 200
        have, safe, came = rnd.randint(500, 5000), rnd.choice([0, 200]), rnd.randint(0, 2000)
        w.add(client, "stock", plant_id=w.a, material_id=mat, quantity=have, counted_on=str(MON)); w.add(client, "stock-rules", plant_id=w.a, material_id=mat, safety_stock=safe)
        w.add(client, "deliveries", plant_id=w.a, material_id=mat, quantity=came, due_on=str(MON + D(2)), confirmed=True)
        w.add(client, "deliveries", plant_id=w.a, material_id=mat, quantity=9999, due_on=str(MON + D(1)), confirmed=False)
        one = per / batch / (1 - loss / 100) * (1 if kind == "made" else good)           # kilograms for a unit that is made. A recipe per good unit holds the rejects already
        made = 0.0
        for d in range(5):                                                               # Monday to Friday, 2,000 a day; a delivery of Wednesday is there on Thursday
            made += min(2000, max(0.0, (have - safe + (came if d > 2 else 0)) / one - made))
        cap = math.floor(made * good + 1e-6)
        got = w.plan(1, due=MON + D(5))["options"][0]["available_units"]
        assert got == cap, (case, got, cap)
        qty = max(1, cap // 2)
        assert w.plan(qty, due=MON + D(5))["plan"]["rows"][0]["materials"][0]["needed"] == pytest.approx(qty / good * one, rel=1e-4), case      # gross units are kept with two decimals


# ---------------- the split tool ----------------
def test_the_split_tool_finds_the_best_plan_for_every_goal():
    rnd, plans = random.Random(15), 0
    for case in range(120):
        P = [dict(plant_id=i, plant=str(i), eff=(e := rnd.uniform(1, 6)), cap=float(math.floor(e * rnd.randint(1, 5))), cost=round(rnd.uniform(1, 90), 4), rej=rnd.uniform(0, .3), risk=rnd.random(), room=None, start=MON, memo={}) for i in range(rnd.randint(1, 3))]
        P = [p for p in P if p["cap"]] or [{**P[0], "cap": 1.0}]
        total = int(sum(p["cap"] for p in P))
        net, batch = rnd.choice([total, total + 1, rnd.randint(1, total)]), rnd.choice([0, 0, 0, 4])
        goals = {"cost": lambda P, x, _: sum(p["cost"] * v for p, v in zip(P, x)), "quality": lambda P, x, _: sum(p["rej"] * v for p, v in zip(P, x)), "risk": lambda P, x, _: sum(p["risk"] * v for p, v in zip(P, x)),
                 "balance": lambda P, x, _: max(v / p["cap"] for p, v in zip(P, x)), "time": lambda P, x, _: max(math.ceil(v / p["eff"] - 1e-9) for p, v in zip(P, x))}
        for goal, value in goals.items():
            best, q = cheapest_of_all([{**p, "cap": int(p["cap"])} for p in P], net, 1, batch, value), op._solve(P, net, batch, goal)
            assert (q is None) == (best is None), (case, goal)
            if q is not None:
                assert sum(q) == net and all(0 <= v <= p["cap"] and not 0 < v < batch for v, p in zip(q, P)), (case, goal, q)
                assert value(P, q, 1) <= best + 1e-5 * max(1, best), (case, goal, q); plans += 1
    assert plans > 200


def test_an_outage_takes_the_working_days_it_hits_once(client, w):
    rnd, short = random.Random(16), 0
    for case in range(25):
        last, off, lost = MON + D(rnd.randint(3, 20)), [], {w.a: {}, w.b: {}}
        for _ in range(rnd.randint(1, 3)):
            p, a, left = rnd.choice((w.a, w.b)), MON + D(rnd.randint(0, 15)), rnd.choice([0, 25, 60])
            b = a + D(rnd.randint(0, 6)); off.append({"plant_id": p, "start_date": a, "end_date": b, "remaining_output_pct": left})
            for i in range((b - a).days + 1):
                lost[p][a + D(i)] = max(lost[p].get(a + D(i), 0), 1 - left / 100)        # two outages on one day: the worse one counts
        cap = {p: 2000 * sum(1 - lost[p].get(d, 0) for i in range((last - MON).days + 1) if (d := MON + D(i)).weekday() != 6) for p in lost}
        total = round(sum(cap.values()))
        assert split(w, total, last, outages=off)["status"] == "optimal", (case, total)
        x = split(w, total + 1, last, outages=off)
        assert x["status"] == "infeasible" and x["shortfall"] == pytest.approx(1), case; short += min(cap.values()) < 2000 * 3
    assert short


# ---------------- plant scores ----------------
def line(v, points):
    """A straight line between fixed points, flat outside them."""
    if v <= points[0][0]:
        return points[0][1]
    for (a, x), (b, y) in zip(points, points[1:]):
        if v <= b:
            return x + (y - x) * (v - a) / (b - a)
    return points[-1][1]


SCALES = {"production": (25, [("target_achievement", .6, [(.8, 0), (1, 100)]), ("consistency", .4, [(.65, 0), (.95, 100)])]), "cost": (20, [("cost_index", 1, [(.9, 100), (1.15, 0)])]), "quality": (20, [("acceptance_rate", 1, [(.95, 0), (.995, 100)])]),
          "capacity": (15, [("capacity_utilization", 1, [(.3, 0), (.7, 100), (.9, 100), (1, 50), (1.1, 0)])]), "operational": (10, [("machine_availability", 1, [(.8, 0), (.97, 100)])]), "delivery": (10, [("on_time_delivery", .7, [(.8, 0), (.98, 100)]), ("lead_time_days", .3, [(2, 100), (6, 0)])])}


def messy(rnd, n, gaps=.12, zeros=.05):
    """Records with gaps, zeros, repeated and unsorted days, and products without a name."""
    out = []
    for _ in range(n):
        made = rnd.randint(500, 3000)
        r = dict(date=date(2027, 3, 1) + D(rnd.randint(0, 80)), plant_id=rnd.randint(1, 3), product_id=float(rnd.randint(1, 3)), planned_qty=made * rnd.uniform(.9, 1.2), produced_qty=made, rejected_qty=made * rnd.uniform(0, .06), total_cost=made * rnd.uniform(18, 24), target_unit_cost=rnd.uniform(19, 22) if rnd.random() < .3 else None, energy_cost=made * 1.5,
                 labor_cost=made * 2.0, capacity_available=made * rnd.uniform(1, 2.5), scheduled_hours=20.0, downtime_hours=rnd.uniform(0, 5), maintenance_downtime_hours=rnd.uniform(0, 1), orders_completed=float(rnd.randint(1, 9)), orders_on_time=1.0, lead_time_days=rnd.uniform(1, 7), material_availability_pct=95.0, material_wastage_pct=2.0, energy_kwh=made * .2)
        r["orders_on_time"] = r["orders_completed"] * rnd.uniform(.75, 1)
        for k in r:
            if k not in ("date", "plant_id") and rnd.random() < gaps:
                r[k] = None
            elif k not in ("date", "plant_id", "product_id") and rnd.random() < zeros:
                r[k] = 0.0
        out.append(r)
    return out + [dict(r) for r in rnd.sample(out, n // 20)]


def table(rows):
    d = pd.DataFrame(rows, columns=["date", "plant_id", "product_id", *sc.NUM_COLS]); d["date"] = pd.to_datetime(d.date)
    for c in ("product_id", *sc.NUM_COLS):
        d[c] = d[c].astype(float)
    return d.assign(plant="Plant " + d.plant_id.astype(str), product=d.product_id.map({1: "One", 2: "Two", 3: "Three"}), category="All", late=(d.orders_completed - d.orders_on_time).clip(lower=0))


def usual_cost(rows):
    """Target cost weighted by units. Without a target: the median cost of the plants that make it, at least two."""
    out = {}
    for pid in {r["product_id"] for r in rows if r["product_id"]}:
        g = [r for r in rows if r["product_id"] == pid and r["produced_qty"]]
        if t := [r for r in g if r["target_unit_cost"] is not None]:
            out[pid] = sum(r["target_unit_cost"] * r["produced_qty"] for r in t) / sum(r["produced_qty"] for r in t); continue
        c = [r for r in g if r["total_cost"] is not None]
        each = [sum(r["total_cost"] for r in c if r["plant_id"] == p) / sum(r["produced_qty"] for r in c if r["plant_id"] == p) for p in {r["plant_id"] for r in c}]
        if len(each) > 1:
            out[pid] = statistics.median(each)
    return out


def measures(rows, usual):
    """{measure: (value, share of the records that hold what it needs)}"""
    has = lambda r, *k: all(r[x] is not None for x in k)
    def share(a, b, turn=False):
        g = [r for r in rows if has(r, a, b)]
        n = sum(r[b] for r in g)
        v = sum(r[a] for r in g) / n if n > 0 else None
        return (1 - v if turn and v is not None else v, len(g) / len(rows))
    day = {}
    for r in rows:
        if r["produced_qty"] is not None:
            day[r["date"]] = day.get(r["date"], 0) + r["produced_qty"]
    steady = max(0, 1 - statistics.pstdev(day.values()) / statistics.mean(day.values())) if len(day) >= 5 and sum(day.values()) else None
    c = [r for r in rows if has(r, "total_cost") and r["produced_qty"] and r["product_id"] in usual]
    ref = sum(r["produced_qty"] * usual[r["product_id"]] for r in c)
    done = [r for r in rows if has(r, "orders_on_time") and r["orders_completed"]]
    time = [r for r in rows if has(r, "lead_time_days") and r["orders_completed"]]
    known = [r["lead_time_days"] for r in rows if has(r, "lead_time_days")]
    return {"target_achievement": share("produced_qty", "planned_qty"), "consistency": (steady, sum(has(r, "produced_qty") for r in rows) / len(rows)), "cost_index": (sum(r["total_cost"] for r in c) / ref if ref else None, sum(has(r, "total_cost", "produced_qty") and r["product_id"] in usual for r in rows) / len(rows)),
            "acceptance_rate": share("rejected_qty", "produced_qty", True), "capacity_utilization": share("produced_qty", "capacity_available"), "machine_availability": share("downtime_hours", "scheduled_hours", True),
            "on_time_delivery": (sum(r["orders_on_time"] for r in done) / sum(r["orders_completed"] for r in done) if done else None, sum(has(r, "orders_completed", "orders_on_time") for r in rows) / len(rows)),
            "lead_time_days": (sum(r["lead_time_days"] * r["orders_completed"] for r in time) / sum(r["orders_completed"] for r in time) if time else sum(known) / len(known) if known else None, len(known) / len(rows))}


def test_scores_coverage_and_ranks_follow_the_written_scales():
    rnd, low = random.Random(17), 0
    for case in range(70):
        rows = messy(rnd, rnd.choice([1, 3, 12, 60, 200]), gaps=rnd.choice([0, .1, .45]))
        usual, d = usual_cost(rows), table(rows)
        ref = sc.reference_costs(d)
        assert ref == pytest.approx(usual, rel=1e-9), case
        got, want = {r["plant_id"]: r for r in sc.rank_plants(an._plant_kpis(d, ref), sc.DEFAULT_WEIGHTS)}, {}
        for p in {r["plant_id"] for r in rows}:
            v = measures([r for r in rows if r["plant_id"] == p], usual)
            points = weight = covered = 0.0
            if any(r["produced_qty"] is not None for r in rows if r["plant_id"] == p):       # without any output there is nothing to score
                for part, ms in SCALES.values():
                    ok = [(s, line(v[k][0], pts), v[k][1]) for k, s, pts in ms if v[k][0] is not None]
                    if ok:
                        points += part * sum(s * x for s, x, _ in ok) / sum(s for s, *_ in ok); weight += part
                    covered += part * sum(s * f for s, _, f in ok)
            g = got[p]
            assert g["coverage"] == pytest.approx(covered / 100, abs=1e-9), (case, p)
            assert (g["partial_score"] is None) == (weight == 0) and (weight == 0 or g["partial_score"] == pytest.approx(points / weight, abs=1e-7)), (case, p)
            want[p] = points / weight if weight and covered >= 70 - 1e-9 else None; low += want[p] is None
            assert (g["overall_score"] is None) == (want[p] is None), (case, p)
        order = sorted((p for p in want if want[p] is not None), key=lambda p: -want[p])
        assert [p for p in sorted(got, key=lambda p: got[p]["rank"] or 99) if got[p]["rank"]] == order, case
    assert low > 10


# ---------------- figures that were made faster: the plain way against the quick way ----------------
def test_comparisons_with_other_plants_months_and_weeks_are_the_plain_sums():
    rnd = random.Random(18)
    for case in range(45):
        rows = messy(rnd, rnd.choice([0, 1, 2, 25, 150, 400]), gaps=rnd.choice([0, .15, .5]), zeros=rnd.choice([0, .2]))
        d = table(rows)
        rows = [{**r, "late": None if r["orders_completed"] is None or r["orders_on_time"] is None else max(0, r["orders_completed"] - r["orders_on_time"])} for r in rows]
        week = causes._weekly(d)
        for dom, (a, b) in root.AGG.items():
            both = [r for r in rows if r[a] is not None and r[b] is not None]
            months = {}
            for r in both:
                x = months.setdefault(f"{r['date']:%Y-%m}", [0, 0]); x[0] += r[a]; x[1] += r[b]
            assert [(x["month"], x["rate"]) for x in root.monthly(d, dom)] == [(k, pytest.approx(x / n)) for k, (x, n) in sorted(months.items()) if n > 0], (case, dom)
            t = root.mix(d, dom)
            for p in (1, 2, 3):
                top = of = 0.0
                for pid in {r["product_id"] for r in both if r["product_id"]}:
                    mine, rest = sum(r[b] for r in both if r["product_id"] == pid and r["plant_id"] == p), [r for r in both if r["product_id"] == pid and r["plant_id"] != p]
                    if mine > 0 and (n := sum(r[b] for r in rest)) > 0:
                        top += mine * sum(r[a] for r in rest) / n; of += mine
                assert root.same_products(t, p) == (pytest.approx(top / of) if of else None), (case, dom, p)
            by = {}                                                                      # every plant and week with at least four days, less the plant's own average
            for r in rows:
                by.setdefault((r["plant_id"], r["date"] - D(r["date"].weekday())), []).append(r)
            rate = {k: (sum(r[a] for r in g) / n if (g := [r for r in x if r[a] is not None and r[b] is not None]) and (n := sum(r[b] for r in g)) > 0 else None) for k, x in sorted(by.items()) if len({r["date"] for r in x}) >= 4}
            assert len(week) == len(rate), case
            for (p, _), v, got in zip(rate, rate.values(), week[dom] if len(week) else ()):
                same = [x for (q, _), x in rate.items() if q == p and x is not None]
                assert math.isnan(got) if v is None else got == pytest.approx(v - sum(same) / len(same), abs=1e-9), (case, dom, p)


def test_material_use_is_the_opening_count_plus_receipts_less_the_closing_count(client, w):
    rnd = random.Random(19)
    try:
        for case in range(12):
            with SessionLocal() as db:
                for t in (m.StockRecord, m.PurchaseRecord):
                    db.query(t).filter(t.dataset_id == w.ds).delete()
                days = [MON - D(d) for d in rnd.sample(range(1, 60), rnd.randint(1, 8))]
                counts = {d: [rnd.randint(0, 900) for _ in range(rnd.randint(1, 2))] for d in days}                    # one or two stores
                buys = [(o := MON - D(rnd.randint(1, 70)), rnd.choice([None, o + D(rnd.randint(0, 12)), rnd.choice(days)]), rnd.randint(0, 500), rnd.choice([None, 0, 20])) for _ in range(rnd.randint(0, 9))]
                db.add_all([m.StockRecord(dataset_id=w.ds, date=d, item="Salt", units=u) for d, us in counts.items() for u in us]); db.add_all([m.PurchaseRecord(dataset_id=w.ds, order_date=o, received_date=r, supplier="S", material=rnd.choice(["Salt", "SALT"]), quantity=q, rejected_quantity=j) for o, r, q, j in buys]); db.commit()
                got = demand._materials(db, w.ds, MON)["Salt"]
            d, use = sorted(days), []
            for a, b in zip(d, d[1:]):
                use.append(max(0, sum(counts[a]) + sum(q - (j or 0) for _, r, q, j in buys if r and a < r <= b) - sum(counts[b])) / (b - a).days)
            lead = [(r - o).days for o, r, *_ in buys if r]
            assert got["per_day"] == (pytest.approx(statistics.mean(use)) if use else None) and got["lead"] == (pytest.approx(statistics.mean(lead)) if lead else None), case
            assert got["sd_day"] == (pytest.approx(statistics.stdev(use)) if len(use) > 2 else None), case
    finally:
        with SessionLocal() as db:
            for t in (m.StockRecord, m.PurchaseRecord):
                db.query(t).filter(t.dataset_id == w.ds).delete()
            db.commit()


# ---------------- money ----------------
def test_making_labour_energy_and_reject_cost_add_up_to_the_records(client, w):
    rnd, tot = random.Random(20), {}
    with SessionLocal() as db:
        for r in db.scalars(select(m.ProductionRecord).where(m.ProductionRecord.dataset_id == w.ds)):
            r.produced_qty = rnd.randint(1000, 2000); r.rejected_qty = rnd.randint(0, 90); r.labor_cost = rnd.randint(100_000, 300_000) / 100; r.energy_cost = rnd.randint(100_000, 200_000) / 100; r.total_cost = r.labor_cost + r.energy_cost + rnd.randint(1_000_000, 2_000_000) / 100
            t = tot.setdefault((r.plant_id, r.product_id), dict.fromkeys(("made", "rejected", "labour", "energy", "cost"), 0.0))
            for k, v in (("made", r.produced_qty), ("rejected", r.rejected_qty), ("labour", r.labor_cost), ("energy", r.energy_cost), ("cost", r.total_cost)):
                t[k] += v
        db.commit(); s = pf.summary(db, an.Filters(w.ds))
    for p in s["plants"]:
        g = [t for (pl, _), t in tot.items() if pl == p["plant_id"]]
        good, cost = sum(t["made"] - t["rejected"] for t in g), sum(t["cost"] for t in g)
        want = dict(units_made=sum(t["made"] for t in g), good_units=good, cost=cost, labour=sum(t["labour"] for t in g), energy=sum(t["energy"] for t in g), rejects_cost=sum(t["cost"] * t["rejected"] / t["made"] for t in g), revenue=50 * good, contribution=50 * good - cost, cost_per_good_unit=cost / good)
        assert {k: p[k] for k in want} == pytest.approx(want, rel=1e-9)
        assert p["other"] == pytest.approx(cost - want["labour"] - want["energy"])
    assert s["total"]["cost"] == pytest.approx(sum(t["cost"] for t in tot.values()))


def network(rnd, plants, products):
    rows = [dict(product_id=i, product=f"P{i}", plant_id=p, plant=f"F{p}", good=float(rnd.randint(0, 4)), line=float(rnd.randint(1, 5)), price=float(rnd.randint(5, 60)), good_cost=float(rnd.randint(5, 40)), fr=float(rnd.randint(0, 9)), rej=0.0) for i in range(products) for p in range(plants)]
    t = pd.DataFrame(rows); t["price"] = t.groupby("product_id").price.transform("first"); t["line"] = t[["line", "good"]].max(axis=1)
    wide = {p: float(max(rnd.randint(2, 9), t[t.plant_id == p].good.sum())) for p in range(plants)}
    return t.assign(per_good=1.0, co2_unit=0.0, may_grow=True, locked=False, can_gain=True, max_made=t.line, unit=t.good_cost), wide


def every_plan(t, wide):
    for x in itertools.product(*[range(int(v) + 1) for v in t.line]):
        if all(sum(v for v, p in zip(x, t.plant_id) if p == q) <= wide[q] for q in wide):
            yield np.array(x, dtype=float)


def test_the_network_plans_earn_the_most_and_cost_the_least():
    """Whole units, no rejects: then the best plan is one of the plans in whole units, and all of them are tried."""
    rnd = random.Random(21)
    for case in range(25):
        t, wide = network(rnd, 2, 2)
        sold = t.groupby("product_id").good.sum().to_dict()
        got, plans = np.array(mx._solve(t, wide, {k: v + 2 for k, v in sold.items()}, sold)), list(every_plan(t, wide))
        by = lambda x: {k: x[(t.product_id == k).to_numpy()].sum() for k in sold}
        earn = ((t.price - t.good_cost - t.fr).to_numpy())
        assert earn @ got == pytest.approx(max(earn @ x for x in plans if all(sold[k] <= n <= sold[k] + 2 for k, n in by(x).items())), abs=1e-6), case
        cost = (t.good_cost + t.fr).to_numpy()
        assert cost @ np.array(stg._split(t, wide)) == pytest.approx(min(cost @ x for x in plans if by(x) == sold), abs=1e-6), case


def yearly(kind, value, period):
    if value is None or kind == "order_allocation":
        return None                                                                      # saved once, on that order
    if kind in ("procurement", "manpower"):
        return value
    n = {"2026-01-01 to 2026-03-31": 90, "2026-02": 28, "a year": 365}.get(period)
    return value * 365 / n if n else None


def test_estimated_approved_reported_and_verified_savings_are_never_mixed(client, w):
    """120 proposals in every state. The reference adds each kind by itself."""
    rnd, rows = random.Random(22), []
    with SessionLocal() as db:
        for i in range(120):
            kind, title = rnd.choice([("shift_volume", f"Move Soap {i % 7} volume to lower-cost plants"), ("rejects", f"Cut rejects on Soap {i % 7} at Works {i % 3}"), ("order_allocation", f"Order {i}"), ("procurement", f"Buy {i}"), ("energy", f"Other {i}")])
            state, period = rnd.choice(["proposed", "deferred", "approved", "in_progress", "completed", "completed", "completed", "rejected", "cancelled"]), rnd.choice(["2026-01-01 to 2026-03-31", "2026-02", "a year", None])
            hope, said, found = rnd.choice([None, rnd.randint(1, 900_000) / 100]), rnd.randint(-9000, 90_000) / 100 if state == "completed" else None, rnd.randint(-9000, 90_000) / 100 if state == "completed" and rnd.random() < .5 else None
            x = m.Decision(dataset_id=w.ds, title=title, category=kind, status=state, expected_saving=hope, actual_saving=said, evidence={"period": period}, history=[]); db.add(x); db.flush()
            if found is not None:
                db.add(m.SavingCheck(decision_id=x.id, baseline_cost=1000, actual_cost=1000 - found, adjustments=0, implementation_cost=5, benefit=found, period_from=MON, period_to=MON, evidence="ledger of finance", verified_by="F"))
            rows.append((kind, title, state, yearly(kind, hope, period), said, found))
        db.commit()
        got, page, said = {s["key"]: s for s in sv.stages(db, an.Filters(w.ds))["stages"]}, client.get(f"/api/decisions?dataset_id={w.ds}").json()["stats"], client.get(f"/api/roi?dataset_id={w.ds}").json()
    going = [(t, y) for _, t, s, y, *_ in rows if s in ("approved", "in_progress") and y]
    approved = sum(y for t, y in going if not t.startswith(("Move", "Cut")))
    for soap in range(7):                                                                # moving a product away and making it cheaper there overlap: the larger one counts
        a, b = sum(y for t, y in going if t == f"Move Soap {soap} volume to lower-cost plants"), sum(y for t, y in going if t.startswith(f"Cut rejects on Soap {soap} "))
        approved += max(a, b)
    real = [found if found is not None else said for *_, s, _, said, found in rows if s == "completed"]
    sure = [found for *_, found in rows if found is not None]
    assert got["approved"]["value"] == pytest.approx(approved) == page["expected_open"]
    assert got["estimated"]["value"] == pytest.approx(max(y for _, _, s, y, *_ in rows if s in ("proposed", "deferred") and y))
    assert got["realised"]["value"] == pytest.approx(sum(real)) == page["realised"] and got["realised"]["count"] == len(real) == page["completed"]
    assert said["verified"] == {"count": len(sure), "benefit": pytest.approx(sum(sure)), "implementation_cost": 5 * len(sure), "net": pytest.approx(sum(sure) - 5 * len(sure)), "roi": pytest.approx((sum(sure) - 5 * len(sure)) / 5 / len(sure)), "negative": sum(x < 5 for x in sure)}
    assert said["reported"]["value"] == pytest.approx(sum(said_ for *_, s, _, said_, found in rows if s == "completed" and found is None))


def test_a_problem_costs_the_difference_between_two_plans(client, w):
    """By hand: 2,400 units at A are 24,000 to make and three trucks. A price rise of x percent costs x percent of that part."""
    w.approve(client, 2400); rnd = random.Random(23)
    figures(w, w.b, daily=0)                                                             # only A can make it
    q = lambda *c: client.post("/api/what-if", json={"dataset_id": w.ds, "scenarios": [{"name": "x", "cases": list(c)}]}).json()["scenarios"][0]["cost_change"]
    for _ in range(6):
        f, c, r = rnd.randint(1, 80), rnd.randint(1, 60), rnd.randint(1, 40)
        assert q({"type": "freight", "percent": f}) == pytest.approx(3000 * f / 100, abs=.05)
        assert q({"type": "cost", "percent": c}) == pytest.approx(24_000 * c / 100, abs=.05)
        assert q({"type": "rejects", "percent": r}) == pytest.approx(24_000 / (1 - r / 100) - 24_000, abs=.05)
        assert q({"type": "freight", "percent": f}, {"type": "cost", "percent": c}, {"type": "rejects", "percent": r}) == pytest.approx(3000 * f / 100 + 24_000 * (1 + c / 100) / (1 - r / 100) - 24_000, abs=.05)


# ---------------- edges ----------------
def test_nothing_is_promised_without_capacity_material_or_time(client, w):
    figures(w, daily=0)
    assert w.plan(1)["status"] == "infeasible" and compare(w, 1)["recommended"] is None and split(w, 1)["status"] == "infeasible"
    figures(w)
    assert w.plan(1, due=MON)["status"] == "infeasible"                                  # one day on the road
    assert w.plan(5000, min_batch_units=4000, due=MON + D(2))["status"] == "infeasible"  # 4,000 at each plant in time, but two batches of 4,000 are more than the order
    assert split(w, 5000, MON + D(1), min_batch_units=3000)["status"] == "infeasible"
    w.lines(client, material=0)
    assert w.plan(1)["status"] == "infeasible" and compare(w, 1)["recommended"] is None and split(w, 1)["status"] == "infeasible"


def test_a_missing_price_is_left_open_and_wrong_quantities_and_files_are_refused(client, w):
    with SessionLocal() as db:
        db.execute(update(m.ProductEconomics).where(m.ProductEconomics.product_id == w.p1).values(net_selling_price=None)); db.commit()
    p = w.plan(1000)["plan"]
    assert p["revenue"] is None and p["contribution"] is None and p["landed"] == 10_000 + 1000 + SETUP
    for q in (0, -5, 1.5):
        w.propose(client, q, code=422)
    for url, body in (("recommendations", ask(w, -1)), ("optimizations", ask(w, 0))):
        assert client.post(f"/api/{url}", json={**body, "start_date": str(MON), "deadline": str(MON + D(4))}).status_code == 422
    first = w.propose(client, 700, separate=False)
    assert first["id"] and w.propose(client, 700, code=409, separate=False)["error"]["code"] == "duplicate_proposal"
    for name, data in (("a.xlsx", b"not a workbook"), ("b.xlsx", b"PK\x03\x04 broken"), ("c.xlsx", b"")):
        assert client.post("/api/uploads", files={"file": (name, data)}).status_code in (400, 413, 415, 422), name
    book = Workbook(); book.active.append(["nothing", "useful"]); s = io.BytesIO(); book.save(s)
    up = client.post("/api/uploads", files={"file": ("d.xlsx", s.getvalue())})
    assert up.status_code in (400, 422) or up.json().get("status") != "imported"
    with SessionLocal() as db:
        assert db.scalar(select(func.count(m.ProductionRecord.id)).where(m.ProductionRecord.dataset_id == w.ds)) == 200


def test_orders_approved_in_the_same_moment_never_use_capacity_twice(client, w):
    ids = [w.propose(client, 1500 + i, due=MON + D(2))["id"] for i in range(5)]           # two days at each plant: 4,000 each, 8,000 together
    gate = threading.Barrier(5)
    ts = [threading.Thread(target=lambda i=i: (gate.wait(), [client.post(f"/api/orders/{i}/approve") for _ in range(3)])) for i in ids]
    [t.start() for t in ts]; [t.join() for t in ts]
    with SessionLocal() as db:
        A, O = m.OrderAllocation, m.CustomerOrder
        used = dict(db.execute(select(A.plant_id, func.sum(A.units)).join(O, O.id == A.order_id).where(O.dataset_id == w.ds, O.status == "approved").group_by(A.plant_id)).all())
    assert sum(used.values()) >= 1500 and all(v <= 4000 for v in used.values()), used


# ---------------- defects found by these checks ----------------
def test_a_plant_that_can_just_make_the_order_is_not_refused(client, w):
    """Rejects and hours of stoppage give broken numbers. 'Short by 0 units' was a reason to refuse."""
    figures(w, stopped=4.4, daily=1000)                                                  # 780 units a day
    assert compare(w, 780 * 5)["recommended"]["working_days_needed"] == 5 and compare(w, 780 * 5 + 1)["recommended"] is None
    w.lines(client)                                                                      # 800 units a day
    for rejected in (0, 1, 3, 14, 51, 247, 333):
        figures(w, rejected=rejected)
        for days in (1, 2, 3, 4, 5):
            n = 800 * days
            assert compare(w, n, MON + D(days - 1))["recommended"]["working_days_needed"] == days, (rejected, days)
            assert compare(w, n + 1, MON + D(days - 1))["recommended"] is None, (rejected, days)
            assert split(w, 2 * n, MON + D(days - 1))["status"] == "optimal", (rejected, days)
            x = split(w, 2 * n + 1, MON + D(days - 1)); assert (x["status"], x["shortfall"]) == ("infeasible", 1), (rejected, days)


def test_half_units_at_two_plants_are_not_one_unit_more(client, w):
    figures(w, stopped=1.5, daily=1777)                                                  # 1,643.7 a day: 1,643 whole units at each plant
    assert split(w, 3286, MON)["status"] == "optimal"
    x = split(w, 3287, MON)
    assert (x["status"], x.get("shortfall")) == ("infeasible", 1)


def test_very_large_orders_are_planned_to_the_unit():
    rnd = random.Random(5)
    for case in range(250):
        size = rnd.choice([1_000_000, 30_000_000, 400_000_000])
        P = [dict(plant_id=i, plant=str(i), cap=rnd.randint(size // 3, size), rej=rnd.uniform(.001, .3), good_cost=round(rnd.uniform(1, 90), 4), truck_cost=float(rnd.randint(0, 30_000)), eff=1000.0, busy_days=0, transit=1, plant_eff=None, plant_busy=0.0) for i in range(3)]
        total = sum(p["cap"] for p in P); qty = rnd.choice([total, total - 1, rnd.randint(size // 2, total)])
        left, best = qty, 0.0                                                            # fewest rejects: fill the best plant first
        for p in sorted(P, key=lambda p: p["rej"]):
            n = min(left, p["cap"]); best += n * p["rej"] / (1 - p["rej"]); left -= n
        for goal in ("landed", "quality"):
            q = al._solve(P, qty, 1000, 15_000, 0, goal)
            assert q is not None and sum(q.values()) == qty and all(q.get(p["plant_id"], 0) <= p["cap"] for p in P), (case, goal, qty, q)
        assert sum(q.get(p["plant_id"], 0) * p["rej"] / (1 - p["rej"]) for p in P) <= best * (1 + 1e-5) + 1, case
        s = op._solve([{**p, "cost": p["good_cost"], "risk": .5} for p in P], qty, 0, "cost")
        assert sum(s) == qty and all(v <= p["cap"] for v, p in zip(s, P)), (case, qty, s)


def test_the_investment_page_opens_when_the_records_hold_no_capacity(client, w):
    """The limit of the whole plant is on file, the capacity of its products is not."""
    r = client.get(f"/api/investments-start?dataset_id={w.ds}")
    assert r.status_code == 200, r.text
    assert len(r.json()["plants"]) == 2 and all(x["capacity"] is None and x["used"] is None for x in r.json()["plants"])


def test_records_without_output_say_that_capacity_is_not_known(client, w):
    """Without a complete order book the past output says how busy a plant is."""
    figures(w, w.b, daily=4000)
    with SessionLocal() as db:
        db.execute(update(m.ProductionRecord).where(m.ProductionRecord.dataset_id == w.ds, m.ProductionRecord.plant_id == w.a).values(planned_qty=None, produced_qty=None)); al.set_book_complete(db, w.ds, False); db.commit()
    try:
        r = compare(w, 100)
    finally:
        with SessionLocal() as db:
            al.set_book_complete(db, w.ds, True); db.commit()
    assert "Capacity cannot be determined" in " ".join(next(x for x in r["excluded"] if x["plant_id"] == w.a)["reasons"]) and r["recommended"]["plant_id"] == w.b


def test_a_decision_without_records_can_still_be_followed(client, w):
    with SessionLocal() as db:
        ds = m.Dataset(name="Nothing in it", data_type="simulated"); db.add(ds); db.flush()
        d = m.Decision(dataset_id=ds.id, title="Cut rejects on Soap at Works", category="rejects", status="in_progress", evidence={}, history=[]); db.add(d); db.commit(); did, dsid = d.id, ds.id
    try:
        assert client.post(f"/api/decisions/{did}/outcome", json={"started_on": str(MON - D(30))}).status_code == 200
        r = client.get(f"/api/decisions/{did}/measure")
        assert r.status_code == 200 and r.json()["state"] == "too_early" and "no records" in r.json()["text"]
    finally:
        with SessionLocal() as db:
            for t, k in ((m.DecisionOutcome, m.DecisionOutcome.decision_id == did), (m.Decision, m.Decision.id == did), (m.Dataset, m.Dataset.id == dsid)):
                db.query(t).filter(k).delete()
            db.commit()


def test_the_total_saved_counts_every_decision_not_only_the_newest(client, w):
    with SessionLocal() as db:
        db.add_all([m.Decision(dataset_id=w.ds, title=f"Order {i}", category="order_allocation", status="completed", expected_saving=100, actual_saving=100, evidence={}, history=[]) for i in range(520)]); db.commit()
        real = next(s for s in sv.stages(db, an.Filters(w.ds))["stages"] if s["key"] == "realised")
    s = client.get(f"/api/decisions?dataset_id={w.ds}").json()["stats"]
    assert (s["completed"], s["realised"]) == (520, 52_000) == (real["count"], real["value"])
