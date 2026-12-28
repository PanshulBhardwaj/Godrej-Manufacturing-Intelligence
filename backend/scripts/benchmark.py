"""Speed with 5, 25 and 50 plants. Everything is made up and goes into a temporary SQLite file, or an EMPTY PostgreSQL database given as argument.

  python scripts/benchmark.py [postgresql+psycopg2://user:pass@host/empty_db]"""
import os
import random
import resource
import statistics
import sys
import tempfile
import threading
import time
from datetime import date, timedelta

tmp = tempfile.mkdtemp(prefix="bench_")
os.environ.update(DATABASE_URL=sys.argv[1] if len(sys.argv) > 1 else f"sqlite:///{tmp}/b.db", AUTO_SEED_DEMO="false", AUTOMATION_WORKER="false", UPLOAD_DIR=tmp, BACKUP_DIR=tmp, LOG_LEVEL="ERROR", ANSWER_MEMORY="false", STATIC_DIR=tmp + "/none", LLM_PROVIDER="", ADMIN_TOKEN="")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient  # noqa: E402

from app import models as m  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.services import allocation as al, bizcal  # noqa: E402

D, rnd = timedelta, random.Random(1)


def build(plants: int, products: int, past: int) -> dict:
    """plants x 4 products each, 180 days of records, 3 shifts, 3 lines, people, recipes with 3 materials, and past orders."""
    T = bizcal.today()
    with SessionLocal() as db:
        ds = m.Dataset(name=f"Benchmark {plants}", data_type="simulated"); db.add(ds); db.flush()
        P = [m.Plant(code=f"B{plants}-{i}", name=f"Bench {plants} plant {i}", registered_capacity_units_per_day=200000) for i in range(plants)]
        Q = [m.Product(code=f"BP{plants}-{i}", name=f"Bench {plants} product {i}") for i in range(products)]
        c = m.Destination(name=f"Bench city {plants}", latitude=20, longitude=76)
        M = [m.Material(code=f"BM{plants}-{i}", name=f"Bench {plants} material {i}", unit="kg", unit_cost=10) for i in range(30)]
        db.add_all([*P, *Q, c, *M]); db.flush()
        for q in Q:
            db.add(m.ProductEconomics(product_id=q.id, units_per_truck=9000, net_selling_price=90))
            r = m.Recipe(product_id=q.id, version="1", output_quantity=1000, status="approved"); db.add(r); db.flush()
            db.add_all(m.RecipeItem(recipe_id=r.id, material_id=x.id, quantity=30, unit="kg", loss_pct=1) for x in rnd.sample(M, 3))
            db.add(m.LabourNeed(product_id=q.id, skill="Operator", people=4))
        rec, orders = [], []
        for i, p in enumerate(P):
            db.add(m.LogisticsLane(plant_id=p.id, destination_id=c.id, distance_km=rnd.randint(50, 2000), freight_per_truck=rnd.randint(9000, 90000), loading_per_truck=500, transit_days=rnd.randint(1, 5), mode="Road", data_class="actual", source="benchmark"))
            mine = Q[:1] + rnd.sample(Q[1:], 3)
            for q in mine:
                db.add(m.PlantProduct(plant_id=p.id, product_id=q.id, is_compatible=True, approval_status="Approved", daily_capacity_units=40000))
                cost = rnd.uniform(15, 40)
                rec += [dict(dataset_id=ds.id, plant_id=p.id, product_id=q.id, date=T - D(k), planned_qty=20000, produced_qty=19500, rejected_qty=200, total_cost=19500 * cost, scheduled_hours=16, downtime_hours=1) for k in range(1, 181)]
            for n in range(3):
                l = m.ProductionLine(plant_id=p.id, code=f"L{n}", name=f"Line {n}"); db.add(l); db.flush()
                db.add_all(m.LineProduct(line_id=l.id, product_id=q.id, units_per_hour=1500) for q in mine)
            for n, a, b in (("A", "06:00", "14:00"), ("B", "14:00", "22:00"), ("C", "22:00", "06:00")):
                db.add(m.WorkShift(plant_id=p.id, name=n, start=a, end=b, breaks=f"{int(a[:2]) + 4 if a != '22:00' else 2:02d}:00-{int(a[:2]) + 4 if a != '22:00' else 2:02d}:30"))
            db.add(m.StaffGroup(plant_id=p.id, skill="Operator", people=13))
            db.add_all(m.MaterialLot(dataset_id=ds.id, plant_id=p.id, material_id=x.id, quantity=60000, counted_on=T, batch="") for x in M)
            orders += [dict(dataset_id=ds.id, reference=f"O{i}-{k}", decided_on=T - D(rnd.randint(30, 140)), product_id=rnd.choice(mine).id, destination_id=c.id, plant_id=p.id, quantity=rnd.randint(5000, 60000), active=True, is_demo=False) for k in range(past // plants)]
        db.add(m.Changeover(minutes=30, cost=1000))
        db.execute(m.ProductionRecord.__table__.insert(), rec); db.execute(m.PastOrder.__table__.insert(), orders)
        al.set_book_complete(db, ds.id, True); db.commit()
        return {"ds": ds.id, "q": Q[0].id, "c": c.id, "records": len(rec), "orders": len(orders)}


def main():
    print(f"{os.cpu_count()} processors, Python {sys.version.split()[0]}, {'PostgreSQL' if len(sys.argv) > 1 else 'SQLite'}, one server process, answer memory switched off unless said\n")
    print("| Plants | Records | Request | Median | 95% within | Errors |\n|---|---|---|---|---|---|")
    with TestClient(app) as c:
        for n, prods, past in ((5, 20, 500), (25, 100, 2500), (50, 300, 5000)):
            w = build(n, prods, past)
            T = date.today(); body = lambda q: {"dataset_id": w["ds"], "product_id": w["q"], "destination_id": w["c"], "quantity": q, "start_date": str(T), "due_date": str(T + D(30))}
            for q in range(6):                             # some approved work first
                o = c.post("/api/orders", json={**body(50_000 + q * 777), "separate": True}).json(); r = c.post(f"/api/orders/{o['id']}/approve"); assert r.status_code == 200, r.text
            tests = [("Home", 12, lambda i: c.get(f"/api/simple/home?dataset_id={w['ds']}")), ("Performance dashboard", 8, lambda i: c.get(f"/api/overview?dataset_id={w['ds']}")), ("Plan one order, hour by hour", 12, lambda i: c.post("/api/allocation/evaluate", json=body(40_000 + i * 9_000))),
                     ("Schedule for a week", 8, lambda i: c.get(f"/api/schedule?dataset_id={w['ds']}")), ("Materials", 8, lambda i: c.get(f"/api/materials?dataset_id={w['ds']}")), ("Set-up progress", 6, lambda i: c.get(f"/api/setup?dataset_id={w['ds']}")), ("Check approved orders", 8, lambda i: c.get(f"/api/schedule/conflicts?dataset_id={w['ds']}"))]
            for name, k, f in tests:
                t, bad = [], 0
                for i in range(k):
                    s = time.perf_counter(); r = f(i); t.append(time.perf_counter() - s); bad += r.status_code >= 400
                t.sort(); print(f"| {n} | {w['records']:,} | {name} | {statistics.median(t):.2f} s | {t[min(k - 1, int(k * .95))]:.2f} s | {bad} |", flush=True)
            get_settings().answer_memory = True            # as in normal use: the same question at the same moment is worked out once
            t, bad, gate = [], [], threading.Barrier(10)

            def person(i):
                gate.wait()
                for k in range(3):
                    s = time.perf_counter(); r = c.get(f"/api/{('schedule', 'simple/home', 'materials')[(i + k) % 3]}?dataset_id={w['ds']}"); t.append(time.perf_counter() - s); bad.append(r.status_code >= 400)
            s = time.perf_counter(); ts = [threading.Thread(target=person, args=(i,)) for i in range(10)]; [x.start() for x in ts]; [x.join() for x in ts]
            t.sort(); print(f"| {n} | {w['records']:,} | 10 people at once, 30 page requests, answer memory on | {statistics.median(t):.2f} s | {t[28]:.2f} s | {sum(bad)} | {30 / (time.perf_counter() - s):.1f} a second")
            get_settings().answer_memory = False
    print(f"\nMost memory used: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:,.0f} MB")


if __name__ == "__main__":
    main()
