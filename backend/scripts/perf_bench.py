"""Speed and equality of the pages people open most, on one large dataset. Everything is made up.

  python scripts/perf_bench.py build <db url> [days]         an EMPTY database: the demo data plus 'Bench' with 9 plants x 15 products x days records (2,900 days = 391,500 records)
  python scripts/perf_bench.py time  <db url> [runs] [name]  seconds, statements, processor time and memory: nothing remembered / after an unrelated change / asked again
  python scripts/perf_bench.py save  <db url> <file>         every answer as JSON, to compare two versions of the code
  python scripts/perf_bench.py diff  <file> <file>           differences above one part in a thousand million"""
import json
import math
import os
import statistics
import sys
import tempfile
import time
from datetime import date, timedelta as D

PAGES = {"home": "simple/home?lang=en", "simple first page": "simple?lang=en", "overview": "overview?", "rankings": "rankings?", "trends": "trends?granularity=month", "products": "products/analysis?", "root cause": "root-cause?", "root cause options": "root-cause/options?",
         "profit": "profit/summary?", "profit opportunities": "profit/opportunities?", "tile late": "simple/tile/late?lang=en", "tile money": "simple/tile/money?lang=en", "savings": "savings?",
         "one plant": "plants/{plant}/analytics?", "period": "rankings?date_from={a}&date_to={b}", "one product": "overview?product_id={product}", "quality": "datasets/{ds}/quality?"}
POSTS = {"plant comparison": ("recommendations", {"product_id": 0, "quantity": 20000, "objective": "balanced"}), "split": ("optimizations", {"product_id": 0, "quantity": 20000, "objective": "cost"})}


def setup(url):
    tmp = tempfile.mkdtemp(prefix="gmi_bench_")
    os.environ.update(DATABASE_URL=url, AUTOMATION_WORKER="false", UPLOAD_DIR=tmp, BACKUP_DIR=tmp, BACKUP_KEEP="0", LOG_LEVEL="ERROR", STATIC_DIR=tmp + "/none", ADMIN_TOKEN="", ENVIRONMENT="development", LLM_PROVIDER="")
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def build(url, days):
    setup(url)
    import random

    from fastapi.testclient import TestClient

    from app import models as m
    from app.database import SessionLocal
    from app.main import app
    rnd = random.Random(1)
    with TestClient(app), SessionLocal() as db:                    # starting the app on an empty database makes the demo data
        ds = m.Dataset(name="Bench", data_type="simulated"); db.add(ds); db.flush()
        P = [m.Plant(code=f"BN{i}", name=f"Bench plant {i}", registered_capacity_units_per_day=60000) for i in range(9)]
        Q = [m.Product(code=f"BNP{i}", name=f"Bench product {i}") for i in range(15)]
        db.add_all([*P, *Q]); db.flush()
        db.add_all(m.PlantProduct(plant_id=p.id, product_id=q.id, is_compatible=True, approval_status="Approved", daily_capacity_units=4000) for p in P for q in Q)
        db.add_all(m.ProductEconomics(product_id=q.id, units_per_truck=1000, net_selling_price=50) for q in Q)
        T, n = date.today(), 0
        cost = {(p.id, q.id): rnd.uniform(15, 30) for p in P for q in Q}
        for k in range(days, 0, -1):
            rows = []
            for p in P:
                for q in Q:
                    made = rnd.randint(1500, 2100)
                    rows.append(dict(dataset_id=ds.id, plant_id=p.id, product_id=q.id, date=T - D(k), planned_qty=2000, produced_qty=made, rejected_qty=rnd.randint(0, 60) if rnd.random() > .02 else None, total_cost=round(made * cost[p.id, q.id] * rnd.uniform(.95, 1.05), 2),
                                     energy_cost=made * 1.5, labor_cost=made * 2.5, capacity_available=2400, scheduled_hours=20, downtime_hours=round(rnd.uniform(0, 3), 2), orders_completed=5, orders_on_time=rnd.randint(3, 5), lead_time_days=round(rnd.uniform(2, 6), 1),
                                     material_availability_pct=round(rnd.uniform(85, 100), 1), material_wastage_pct=round(rnd.uniform(1, 5), 2), energy_kwh=made * .05))
            db.execute(m.ProductionRecord.__table__.insert(), rows); n += len(rows)
        db.commit()
    print(f"{n:,} records in dataset {ds.id}")


def client():
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app import models as m
    from app.database import SessionLocal, engine
    from app.main import app
    if engine.dialect.name == "postgresql":
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.exec_driver_sql("ANALYZE")
    with SessionLocal() as db:
        ds = db.scalar(select(m.Dataset.id).where(m.Dataset.name == "Bench"))
        ids = dict(ds=ds, plant=db.scalar(select(m.Plant.id).where(m.Plant.code == "BN0")), product=db.scalar(select(m.Product.id).where(m.Product.code == "BNP0")), a=date.today() - D(90), b=date.today() - D(1))
    return TestClient(app), ids


def ask(c, ids, name):
    if name in PAGES:
        r = c.get(f"/api/{PAGES[name].format(**ids)}&dataset_id={ids['ds']}")
    else:
        u, b = POSTS[name]
        r = c.post(f"/api/{u}", json={**b, "product_id": ids["product"], "dataset_id": ids["ds"]})
    if r.status_code >= 400:
        raise SystemExit(f"{name}: {r.status_code} {r.text[:300]}")
    return r


def forget():
    from app.services import analytics as an, quick
    quick.M.changed()
    if hasattr(an, "FRAMES"):
        an.FRAMES.clear()


def peak() -> float:
    """Most memory this process ever used, in MB."""
    if os.name != "nt":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    import ctypes
    from ctypes import wintypes as w

    class C(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("PageFaultCount", w.DWORD), *[(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "a", "b", "c", "d", "PagefileUsage", "PeakPagefileUsage")]]
    x = C(); x.cb = ctypes.sizeof(x)
    k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = w.HANDLE
    ctypes.windll.psapi.GetProcessMemoryInfo(w.HANDLE(k.GetCurrentProcess()), ctypes.byref(x), x.cb)
    return x.PeakWorkingSetSize / 2**20


def measure(url, runs, only):
    setup(url)
    from sqlalchemy import event

    from app.database import SessionLocal, engine
    from app.models import Setting
    n = [0, 0.0]
    event.listen(engine, "before_cursor_execute", lambda conn, *a: (n.__setitem__(0, n[0] + 1), conn.info.__setitem__("t0", time.perf_counter())))
    event.listen(engine, "after_cursor_execute", lambda conn, *a: n.__setitem__(1, n[1] + time.perf_counter() - conn.info["t0"]))
    c, ids = client()
    print(f"{engine.dialect.name}, {runs} runs each, seconds\n\n| Request | Nothing remembered: median | p95 | After an unrelated change: median | p95 | Asked again | Statements | Database s | Processor s | Answer kB |\n|---|---|---|---|---|---|---|---|---|---|")
    ask(c, ids, "rankings")                                                                              # libraries loaded, connection open
    for name in [only] if only else [*PAGES, *POSTS]:
        cold, after, warm = [], [], []
        for _ in range(runs):
            forget(); n[:] = [0, 0.0]; p = time.process_time(); t = time.perf_counter(); r = ask(c, ids, name); cold.append(time.perf_counter() - t); cpu, q = time.process_time() - p, tuple(n)
            t = time.perf_counter(); ask(c, ids, name); warm.append(time.perf_counter() - t)
            with SessionLocal() as db:
                db.merge(Setting(key="bench", value={"t": time.time()})); db.commit()
            t = time.perf_counter(); ask(c, ids, name); after.append(time.perf_counter() - t)
        p95 = lambda x: sorted(x)[max(0, math.ceil(len(x) * .95) - 1)]
        print(f"| {name} | {statistics.median(cold):.2f} | {p95(cold):.2f} | {statistics.median(after):.2f} | {p95(after):.2f} | {statistics.median(warm):.3f} | {q[0]} | {q[1]:.2f} | {cpu:.2f} | {len(r.content) / 1024:.0f} |", flush=True)
    print(f"\nMost memory used by the process: {peak():,.0f} MB")


def save(url, file):
    setup(url)
    c, ids = client()
    json.dump({n: ask(c, ids, n).json() for n in [*PAGES, *POSTS]}, open(file, "w", encoding="utf-8"))


def diff(a, b, at="", out=None):
    out = [] if out is None else out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a.keys() | b.keys():
            if at.count("/") == 1 and k in ("id", "recommendation_id", "optimization_id", "created_at"):      # stored results get a new number each time
                continue
            diff(a.get(k, "missing"), b.get(k, "missing"), f"{at}/{k}", out)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{at}/{i}", out)
    elif isinstance(a, float | int) and isinstance(b, float | int) and not isinstance(a, bool):
        if not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9):
            out.append((at, a, b))
    elif a != b:
        out.append((at, str(a)[:80], str(b)[:80]))
    return out


if __name__ == "__main__":
    what, *a = sys.argv[1:] or ["help"]
    if what == "build":
        build(a[0], int(a[1]) if len(a) > 1 else 2900)
    elif what == "time":
        measure(a[0], int(a[1]) if len(a) > 1 else 5, a[2] if len(a) > 2 else None)
    elif what == "save":
        save(*a)
    elif what == "diff":
        x, y = (json.load(open(f, encoding="utf-8")) for f in a)
        d = diff(x, y); print(f"{len(x)} answers compared, {len(d)} differences"); [print(*i) for i in d[:40]]; sys.exit(bool(d))
    else:
        print(__doc__)
