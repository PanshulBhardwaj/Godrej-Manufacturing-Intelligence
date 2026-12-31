"""Proves that a backup can be restored, with made-up records only: fills a database, backs it up, restores it into a second one, starts the app on
both and compares rows, sums and calculated answers. Prints how long each part took and how large the files are.

  python scripts/recovery_drill.py [production records, default 200000]                         SQLite, in a temporary folder
  python scripts/recovery_drill.py 200000 postgresql+psycopg2://user@host/empty_1 postgresql+psycopg2://user@host/empty_2

Never give it a database you want to keep: both must be empty. For PostgreSQL, pg_dump and pg_restore must be in PATH."""
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
D = timedelta


def env(url: str, folder) -> dict:
    """A child of this script sees nothing of the real settings: an environment variable wins over .env."""
    return {**os.environ, "DATABASE_URL": url, "UPLOAD_DIR": f"{folder}/up", "BACKUP_DIR": f"{folder}/bk", "ENVIRONMENT": "development", "AUTO_CREATE_TABLES": "true", "AUTO_SEED_DEMO": "true", "AUTOMATION_WORKER": "false", "ADMIN_TOKEN": "", "LLM_PROVIDER": "",
            "SMTP_HOST": "", "INTEGRATION_HOSTS": "", "INTEGRATION_FOLDER": "", "STATIC_DIR": f"{folder}/none", "LOG_LEVEL": "ERROR", "PYTHONIOENCODING": "utf-8"}


def child(url: str, folder, *args: str):
    r = subprocess.run([sys.executable, __file__, *args], cwd=ROOT, env=env(url, folder), capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise SystemExit(f"{args} failed:\n{r.stdout[-1500:]}\n{r.stderr[-3000:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def _client():
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def _ok(r):
    assert r.status_code < 400, r.text[:600]
    return r.json()


def network(c) -> int:
    return next(d["id"] for d in _ok(c.get("/api/datasets")) if "ive-plant" in d["name"])


def order(c, ds: int, units: int) -> dict:
    """An order in the example network that has not been approved yet."""
    from app.services import bizcal
    product = next(p["id"] for p in _ok(c.get("/api/master/products")) if p["code"] == "CINTHOL-ORG")
    T = bizcal.today()
    return {"dataset_id": ds, "product_id": product, "destination_id": _ok(c.get(f"/api/allocation/options?dataset_id={ds}"))["destinations"][0]["id"], "quantity": units, "start_date": str(T), "due_date": str(T + D(60)), "separate": True}


def build(records: int) -> dict:
    """The demo company, an example set-up with lines and materials, approved orders, decisions up to a verified saving, and more production records."""
    from app import models as m
    from app.database import SessionLocal
    from app.services import bizcal
    T = bizcal.today()
    with _client() as c:
        ds = network(c); _ok(c.post(f"/api/setup-example?dataset_id={ds}"))
        for n in (12_000, 25_000, 31_000):
            _ok(c.post(f"/api/orders/{_ok(c.post('/api/orders', json=order(c, ds, n)))['id']}/approve"))
        _ok(c.post("/api/orders", json=order(c, ds, 18_000)))                  # and one that still waits
        for i, o in enumerate(_ok(c.get(f"/api/profit/opportunities?dataset_id={ds}"))["items"][:3]):
            d = _ok(c.post(f"/api/decisions?dataset_id={ds}", json={"opportunity_id": o["id"], "title": o["title"]}))["id"]
            for s in ("approved", "in_progress", "completed")[:3 if i < 2 else 1]:
                _ok(c.post(f"/api/decisions/{d}/move", json={"status": s, **({"actual_saving": 123_456.78 + i} if s == "completed" else {})}))
            if i == 0:
                _ok(c.post(f"/api/decisions/{d}/verify", json={"baseline_cost": 900_000.55, "actual_cost": 750_000.25, "implementation_cost": 10_000, "period_from": str(T - D(40)), "period_to": str(T - D(1)), "evidence": "Made-up ledger for the drill"}))
        if records:
            rnd = random.Random(7)
            with SessionLocal() as db:
                big = m.Dataset(name="Drill, many records", data_type="simulated"); P = [m.Plant(code=f"DR{i}", name=f"Drill plant {i}", registered_capacity_units_per_day=90_000) for i in range(50)]; Q = [m.Product(code=f"DRP{i}", name=f"Drill product {i}") for i in range(4)]
                db.add_all([big, *P, *Q]); db.flush()
                rows = ((p.id, q.id, k) for k in range(1, records // 200 + 2) for p in P for q in Q)
                db.execute(m.ProductionRecord.__table__.insert(), [dict(dataset_id=big.id, plant_id=p, product_id=q, date=T - D(k), planned_qty=20_000, produced_qty=(u := rnd.randint(15_000, 20_000)), rejected_qty=rnd.randint(0, 400), total_cost=round(u * rnd.uniform(15, 40), 2), scheduled_hours=16, downtime_hours=round(rnd.uniform(0, 3), 2)) for (p, q, k), _ in zip(rows, range(records))])
                db.commit()
    return {"dataset": ds}


def gaps(a, b, at="") -> list[str]:
    """Where two answers differ. Decimals may differ in the last digits: a restored table can give its rows in another order, and so add them up in another order."""
    if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
        return [x for k in a for x in gaps(a[k], b[k], f"{at}/{k}")]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [x for i, (v, w) in enumerate(zip(a, b)) for x in gaps(v, w, f"{at}/{i}")]
    same = math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9) if isinstance(a, float) and isinstance(b, float) else a == b
    return [] if same else [f"{at}: {str(a)[:80]} and {str(b)[:80]}"]


def answers(at: str) -> dict:
    """What the app calculates from the stored records at one fixed moment. Starting it here also shows that it starts."""
    from app.services import bizcal
    bizcal.now = lambda: datetime.fromisoformat(at).replace(tzinfo=bizcal.zone())
    with _client() as c:
        assert c.get("/api/health/ready").status_code == 200
        out = {}
        for d in _ok(c.get("/api/datasets")):
            for p in ("rankings", "simple/home", "overview", "profit/opportunities", "savings", "roi", "schedule", "schedule/conflicts", "materials", "orders", "decisions"):
                out[f"{p} of {d['name']}"] = _ok(c.get(f"/api/{p}?dataset_id={d['id']}"))
        ds = network(c); out["plan of a new order"] = _ok(c.post("/api/allocation/evaluate", json={k: v for k, v in order(c, ds, 40_000).items() if k != "separate"}))
        return out


def carry_on() -> dict:
    """New work on the restored copy: an order is saved and approved, once."""
    with _client() as c:
        o = _ok(c.post("/api/orders", json=order(c, network(c), 9_000)))["id"]
        return {"approved": c.post(f"/api/orders/{o}/approve").status_code, "again": c.post(f"/api/orders/{o}/approve").status_code}


def main(records: int, first: str | None = None, second: str | None = None) -> int:
    from app.services import backup
    tmp = Path(tempfile.mkdtemp(prefix="drill_"))
    first, second = first or f"sqlite:///{tmp.as_posix()}/first.db", second or f"sqlite:///{tmp.as_posix()}/second.db"
    lite, f, good = first.startswith("sqlite"), tmp / ("copy.db" if first.startswith("sqlite") else "copy.dump"), []

    def timed(what, fn):
        t = time.perf_counter(); r = fn(); print(f"| {what} | {time.perf_counter() - t:.2f} s |", flush=True)
        return r

    def say(what, ok):
        good.append(ok); print(("ok    " if ok else "FAIL  ") + what, flush=True)
    print(f"{'SQLite' if lite else 'PostgreSQL'}\n\n| Part | Time |\n|---|---|")
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env(first, tmp), capture_output=True, text=True)      # the tables as a server makes them
    if r.returncode:
        raise SystemExit(r.stderr[-2000:])
    timed("Fill the first database", lambda: child(first, tmp, "--build", str(records)))
    at = f"{datetime.now():%Y-%m-%dT%H:%M}"
    before = timed("Start the app and calculate every answer", lambda: child(first, tmp, "--answers", at))
    m = timed("Backup, with its list", lambda: backup.save(first, f))
    now = timed("Restore into an empty database and compare rows, sums and links", lambda: backup.restore(f, second))
    after = timed("Start the app on the restored copy and calculate every answer", lambda: child(second, tmp, "--answers", at))
    print(f"\n{sum(m['tables'].values()):,} rows in {len(m['tables'])} tables, {m['tables']['production_records']:,} production records, schema version {m['schema_version']}. Backup file {m['bytes'] / 1e6:.1f} MB" + (f", database {Path(first.split('///')[1]).stat().st_size / 1e6:.1f} MB" if lite else ""))
    print("\n".join(f"  {k}: {v:,.2f} | {now['sums'][k]:,.2f}" for k, v in m["sums"].items()) + "\n")
    say("rows, sums, links and schema version are the same", not backup.differences(m, now))
    wrong = gaps(before, after)
    say(f"{len(before)} calculated answers are the same ({sum(before[k] == after.get(k) for k in before)} to the last digit, the others to 9 digits)" + "".join(f"\n      {x}" for x in wrong[:20]), not wrong)
    say("a new order can be saved and approved on the restored copy, once", child(second, tmp, "--carry-on") == {"approved": 200, "again": 409})
    try:
        backup.restore(f, second); say("a second restore over it is refused", False)
    except backup.BackupError as e:
        say(f"a second restore over it is refused ({e})", True)
    print(f"\nFiles: {tmp}")
    return 0 if all(good) else 1


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0].startswith("--"):
        print(json.dumps({"--build": lambda: build(int(a[1])), "--answers": lambda: answers(a[1]), "--carry-on": carry_on}[a[0]]()))
    else:
        sys.exit(main(int(a[0]) if a else 200_000, *a[1:3]))
