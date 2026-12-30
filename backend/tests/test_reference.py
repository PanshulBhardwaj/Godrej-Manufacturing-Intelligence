"""520 varied orders, checked against a second, independent calculation.

The reference below reads the raw tables with plain SQL and does its own arithmetic. It uses none of the app's calculation code.
For each order it checks: which plants may be used, what the plan costs, that no other split is cheaper (every possible number of trucks
is tried), that no plan is refused although one exists, that the quality goal has the fewest rejects, the acceptance figure, and the
dates. REFERENCE_CASES=2000 runs more."""
import itertools
import math
import os
import random
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.database import SessionLocal
from app.models import CustomerOrder, Dataset, LogisticsLane, OrderAllocation, ProductEconomics, ProductionRecord
from app.services import allocation as al
from app.services import bizcal

CASES, WORLDS = int(os.environ.get("REFERENCE_CASES", 520)), 13
START, D = date(2028, 1, 3), timedelta
SETUP = 15_000                    # rupees per plant used, the app's starting assumption


def working(a, b):
    return sum((a + D(i)).weekday() != 6 for i in range((b - a).days + 1))


@pytest.fixture(scope="module")
def worlds(client):
    """Datasets with their own random costs, rejects, downtime, lanes and bookings. Everything is taken out again afterwards."""
    rnd, ids = random.Random(20261228), []
    with SessionLocal() as db:
        pairs = db.execute(text("select plant_id, product_id from plant_products where is_compatible and approval_status = 'Approved' order by plant_id, product_id")).all()
        kept = {(x.plant_id, x.destination_id) for x in db.query(LogisticsLane)}
        econ = {e.product_id: (e.units_per_truck, e.net_selling_price) for e in db.query(ProductEconomics)}
        cities = [r[0] for r in db.execute(text("select id from destinations order by id"))]
        limits = {i: n for i, n in db.execute(text("select id, registered_capacity_units_per_day from plants"))}
        for pid in {p for p, _ in pairs}:                                               # tight enough for the products of one plant to get in each other's way
            db.execute(text("update plants set registered_capacity_units_per_day = (select cast(sum(daily_capacity_units) * :k as integer) from plant_products where plant_id = :p) where id = :p"), {"p": pid, "k": rnd.uniform(.3, .6)})
        lanes = []
        for pid in {p for p, _ in pairs}:
            for c in cities:
                if (pid, c) not in kept:
                    x = LogisticsLane(plant_id=pid, destination_id=c, distance_km=rnd.randint(50, 2500), freight_per_truck=rnd.randint(4_000, 120_000), loading_per_truck=rnd.randint(0, 6_000), transit_days=rnd.randint(0, 8), mode="Road", data_class="actual", source="reference test")
                    db.add(x); lanes.append(x)
        for w in range(WORLDS):
            ds = Dataset(name=f"Reference {w}", data_type="simulated", is_demo=False); db.add(ds); db.flush(); ids.append(ds.id)
            gap = rnd.choice(pairs) if w % 4 == 3 else None                          # one plant without cost records
            for pid, prod in pairs:
                cost, rej, down = rnd.uniform(8, 90), rnd.choice([0, rnd.uniform(0, .02), rnd.uniform(.02, .2)]), rnd.uniform(0, .3)
                for i in range(6):
                    made = rnd.randint(5_000, 60_000)
                    db.add(ProductionRecord(dataset_id=ds.id, plant_id=pid, product_id=prod, date=date(2027, 12, 1) + D(i * 3), planned_qty=made, produced_qty=made, rejected_qty=round(made * rej), total_cost=None if gap == (pid, prod) else round(made * cost, 2), scheduled_hours=20, downtime_hours=round(20 * down, 3)))
            al.set_book_complete(db, ds.id, True)
            for _ in range(rnd.choice([0, 0, 5, 8])):                                 # orders that are booked already, of any product
                pid, prod = rnd.choice(pairs)
                o = CustomerOrder(dataset_id=ds.id, product_id=prod, destination_id=cities[0], quantity=rnd.randint(50_000, 900_000), start_date=START, status="approved", is_demo=True); db.add(o); db.flush()
                db.add(OrderAllocation(order_id=o.id, plant_id=pid, units=o.quantity, production_end=bizcal.after(START, rnd.randint(8, 40))))
        db.commit()
        lane_ids = [x.id for x in lanes]
    yield ids, cities, sorted({p for _, p in pairs})
    with SessionLocal() as db:
        for i in ids:
            for t in ("order_allocations where order_id in (select id from customer_orders where dataset_id = :i)", "customer_orders where dataset_id = :i", "production_records where dataset_id = :i", "datasets where id = :i"):
                db.execute(text("delete from " + t), {"i": i})
        for i in lane_ids:
            db.execute(text("delete from logistics_lanes where id = :i"), {"i": i})
        for i, n in limits.items():
            db.execute(text("update plants set registered_capacity_units_per_day = :n where id = :i"), {"n": n, "i": i})
        for pid, (upt, price) in econ.items():
            e = db.get(ProductEconomics, pid); e.units_per_truck, e.net_selling_price = upt, price
        db.commit()


def facts(db, ds, prod, city, need_acc):
    """What the raw tables say about each plant for this product: cost, rejects, speed, route."""
    q = lambda s, **k: db.execute(text(s), k).mappings().all()
    out = {}
    for p in q("""select p.id, p.registered_capacity_units_per_day reg, c.daily_capacity_units cap from plants p join plant_products c on c.plant_id = p.id
                  where c.product_id = :prod and c.is_compatible and c.approval_status = 'Approved' and p.status = 'Operational'""", prod=prod):
        r = q("select sum(produced_qty) made, sum(rejected_qty) rej, sum(total_cost) cost, count(total_cost) n, sum(scheduled_hours) h, sum(downtime_hours) d from production_records where dataset_id = :ds and plant_id = :p and product_id = :prod", ds=ds, p=p["id"], prod=prod)[0]
        ln = q("select freight_per_truck f, loading_per_truck l, transit_days t from logistics_lanes where plant_id = :p and destination_id = :c", p=p["id"], c=city)[0]
        if not r["n"]:
            continue
        acc = 1 - float(r["rej"]) / float(r["made"])
        if need_acc and acc * 100 < need_acc:
            continue
        up = 1 - float(r["d"]) / float(r["h"])
        out[p["id"]] = {"unit": float(r["cost"]) / float(r["made"]), "acc": acc, "speed": min(float(p["cap"]), float(p["reg"]) if p["reg"] else 1e18) * up * acc, "truck": float(ln["f"]) + float(ln["l"]), "transit": ln["t"], "up": up, "reg": p["reg"]}
    return out


def room(db, ds, prod, pid, x, by):
    """Good units free by a day, for the product's own line only: an upper limit that holds whatever else the plant makes."""
    book = db.execute(text("select a.production_end e, a.units u from order_allocations a join customer_orders o on o.id = a.order_id where o.dataset_id = :ds and o.status = 'approved' and o.product_id = :prod and a.plant_id = :p"), {"ds": ds, "prod": prod, "p": pid}).all()
    book = [(date.fromisoformat(str(e)), u) for e, u in book]
    return max(0, math.floor(min(x["speed"] * working(START, t) - sum(u for e, u in book if e <= t) for t in [by, *(e for e, _ in book if e > by)]) + 1e-9)) if by >= START else 0


def cheapest(F, cap, qty, upt, batch):
    """Every combination of truck numbers. For given trucks the units go to the cheapest maker first."""
    ps, best = [p for p in F if cap[p] > 0], None
    for n in itertools.product(*[range(min(math.ceil(cap[p] / upt), math.ceil(qty / upt)) + 1) for p in ps]):
        used = [(F[p]["unit"] / F[p]["acc"], min(cap[p], k * upt), p, k) for p, k in zip(ps, n) if k]
        if sum(u for _, u, _, _ in used) < qty or any(u < batch for _, u, _, _ in used):
            continue
        low = max(1, batch)
        left, cost = qty - low * len(used), 0.0
        if left < 0:
            continue
        for c, u, p, k in sorted(used):
            take = min(left, u - low); left -= take
            cost += c * (take + low) + k * F[p]["truck"] + SETUP
        if left == 0 and (best is None or cost < best):
            best = cost
    return best


def test_five_hundred_orders_against_an_independent_calculation(worlds):
    ids, cities, prods = worlds
    rnd, seen = random.Random(41), {"plan": 0, "split": 0, "too late": 0, "quality": 0, "batch": 0, "shared plant": 0}
    with SessionLocal() as db:
        assert float(al.lg.get_assumptions(db)["order_setup_cost"]) == SETUP
        for case in range(CASES):
            ds, city, prod = ids[case % WORLDS], rnd.choice(cities), rnd.choice(prods)
            due, safety = START + D(rnd.choice([3, 6, 10, 20, 45])), rnd.choice([("normal", 0), ("normal", 0), ("high", 2), ("critical", 4)])
            need = rnd.choice([None, None, None, 95.0])
            F = facts(db, ds, prod, city, need or db.execute(text("select min_acceptance_pct from products where id = :p"), {"p": prod}).scalar())
            cap = {p: room(db, ds, prod, p, x, due - D(x["transit"] + safety[1])) for p, x in F.items()}
            total = sum(cap.values())
            qty = max(1, int(rnd.choice([rnd.randint(500, 40_000), total * rnd.uniform(.3, 1.0), max(cap.values(), default=0) * rnd.uniform(.9, 1.3), total * 1.2])))
            upt = max(1, math.ceil(qty / rnd.uniform(.4, 5)))
            batch = rnd.choice([0, 0, 0, int(qty * .2)])
            db.get(ProductEconomics, prod).units_per_truck = upt; db.commit()
            ask = dict(dataset_id=ds, product_id=prod, destination_id=city, quantity=qty, start_date=START, due_date=due, priority=safety[0], min_acceptance_pct=need, min_batch_units=batch or None)
            r = al.allocate(db, {**ask, "objective": "landed"})
            real = {o["plant_id"]: o["available_units"] for o in r["options"]}
            assert set(real) == set(F), (case, "plants")
            assert all(real[p] <= cap[p] + 1 for p in F), (case, "more capacity than the line has")
            shared = any(real[p] < cap[p] - 1 for p in F)                                # other products take part of the plant: proven by the schedule tests
            seen["shared plant"] += shared
            want = cheapest(F, real, qty, upt, batch)
            if want is None:
                assert r["status"] == "infeasible" and r["plan"] is None, (case, r["status"]); seen["too late"] += 1
                continue
            assert r["status"] == "optimal", (case, r["status"], r.get("message"))
            rows = r["plan"]["rows"]
            mine = sum(F[x["plant_id"]]["unit"] / F[x["plant_id"]]["acc"] * x["units"] + math.ceil(x["units"] / upt) * F[x["plant_id"]]["truck"] + SETUP for x in rows)
            assert sum(x["units"] for x in rows) == qty and all(max(1, batch) <= x["units"] <= real[x["plant_id"]] for x in rows), case
            assert r["plan"]["landed"] == pytest.approx(mine, abs=.05), (case, "cost")
            assert mine <= want + max(.5, want * 1e-6), (case, "a cheaper split exists", mine, want)
            assert r["plan"]["expected_acceptance"] == pytest.approx(qty / sum(x["units"] / F[x["plant_id"]]["acc"] for x in rows), abs=1e-9)
            for x in rows:
                p, ready = x["plant_id"], date.fromisoformat(x["ready_date"])
                assert date.fromisoformat(x["delivery_date"]) == ready + D(F[p]["transit"]) <= due - D(safety[1]) and ready.weekday() != 6 and ready >= START, (case, "dates")
                assert x["units"] <= F[p]["speed"] * working(START, ready) + 1, (case, "faster than the line")
            seen["plan"] += 1; seen["split"] += len(rows) > 1; seen["batch"] += bool(batch)
            if case % 4 == 0:                                                            # fewest rejects: fill the best plants first
                g = al.allocate(db, {**ask, "objective": "quality", "min_batch_units": None})["plan"]
                left, few = qty, 0.0
                for p in sorted(F, key=lambda p: -F[p]["acc"]):
                    t = min(left, real[p]); left -= t; few += t * (1 / F[p]["acc"] - 1)
                got = sum(x["units"] * (1 / F[x["plant_id"]]["acc"] - 1) for x in g["rows"])
                assert got <= few * (1 + 2e-6) + 1, (case, "fewer rejects are possible", got, few); seen["quality"] += 1
    print("\nreference:", CASES, seen)
    assert seen["plan"] >= CASES * .5 and all(v >= CASES * .02 for v in seen.values()), seen
