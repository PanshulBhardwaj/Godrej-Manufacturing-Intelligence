"""A remembered answer must be the answer of now. After every change each page is asked twice: as people get it, and with nothing remembered. Both must say the same."""
import json
import math
import threading

import pytest
from sqlalchemy import Boolean, Float, Integer, Numeric, select, update

from app import models as m
from app.database import Base, SessionLocal, engine
from app.services import quick

from .small import Small, freeze

PAGES = ["simple/home", "simple", "overview", "analytics/rankings", "analytics/trends", "analytics/products", "profit/summary", "profit/opportunities", "savings", "root-cause", "root-cause/options", "robustness/rankings",
         "logistics", "demand", "stock", "suppliers", "manpower", "manpower/findings", "sustainability", "investments/start"]


@pytest.fixture(scope="module")
def pages(client):
    """The remembered pages that exist, for the demo company."""
    ds = next(d["id"] for d in client.get("/api/datasets").json() if "Five-plant" in d["name"])
    ok = [f"/api/{p}?dataset_id={ds}" for p in PAGES if client.get(f"/api/{p}?dataset_id={ds}").status_code == 200]
    assert len(ok) >= 14, ok
    return ds, [*ok, f"/api/datasets/{ds}/quality"]


def same(a, b) -> bool:
    """PostgreSQL may hand out rows in another order the next time, and then a sum can differ in its last digit. Everything else must be equal."""
    if isinstance(a, float) and isinstance(b, (int, float)) or isinstance(b, float) and isinstance(a, (int, float)):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    return a == b


def differences(client, urls, headers=None):
    """-> pages whose remembered answer is not today's, and all answers of now."""
    got = {u: client.get(u, headers=headers).text for u in urls}
    quick.M.changed()
    now = {u: client.get(u, headers=headers).text for u in urls}
    return [u for u in urls if got[u] != now[u] and not same(json.loads(got[u]), json.loads(now[u]))], now


def test_no_page_keeps_an_old_answer_when_any_table_changes(client, pages):
    ds, urls = pages
    _, before = differences(client, urls)
    moved, wrong = {}, []
    for t in Base.metadata.sorted_tables:
        pk = list(t.primary_key.columns)
        cols = [c for c in t.columns if isinstance(c.type, (Float, Integer, Numeric, Boolean)) and not c.primary_key and not c.foreign_keys and not c.unique]
        if t.name in quick.QUIET or len(pk) != 1 or not cols:
            continue
        with engine.connect() as c:
            rows = [dict(r._mapping) for r in c.execute(select(t).where(t.c.dataset_id == ds if "dataset_id" in t.c else True).order_by(pk[0]).limit(150))]
        if not rows:
            continue
        ids = [r[pk[0].name] for r in rows]
        for c in cols:                                                        # each column on its own: one that refuses the change does not stop the others
            try:
                with engine.begin() as k:
                    k.execute(update(t).where(pk[0].in_(ids)).values({c.name: ~c if isinstance(c.type, Boolean) else c * 2 + 1}))
            except Exception:  # noqa: BLE001
                continue
        try:
            bad, now = differences(client, urls)
            wrong += [(t.name, u) for u in bad]; moved[t.name] = sum(now[u] != before[u] for u in urls)
        finally:
            with engine.begin() as k:
                for r in rows:
                    k.execute(update(t).where(pk[0] == r[pk[0].name]).values({c.name: r[c.name] for c in cols}))
    assert not wrong
    assert moved["production_records"] >= 8 and moved["product_economics"] >= 2 and sum(v > 0 for v in moved.values()) >= 8, moved      # the changes really reached the pages


@pytest.fixture
def world(client, monkeypatch):
    freeze(monkeypatch)
    w = Small()
    yield w
    w.clear(); w.remove()


def test_no_page_keeps_an_old_answer_in_daily_work(client, world):
    w, urls = world, [u.replace("dataset_id=0", f"dataset_id={world.ds}") for u in [f"/api/{p}?dataset_id=0" for p in PAGES]]
    urls = [u for u in urls if client.get(u).status_code == 200]
    made = {}

    def ok(r, *codes):
        assert r.status_code in (codes or (200, 201)), r.text
        return r.json()
    def order(q): made["o"] = w.propose(client, q)["id"]
    def automation(key):
        ok(client.post(f"/api/automations/{key}/run", json={"dataset_id": w.ds}), 200, 201, 202)
    def upload():
        body = "Date,Plant,Product,Produced Qty,Rejected Qty\n2027-11-12,Small Works A,Small Soap Two,777,70\n"
        uid = ok(client.post("/api/uploads", files={"file": ("day.csv", body.encode())}))["upload_id"]
        b = {"mapping": {"date": "Date", "plant": "Plant", "product": "Product", "produced_qty": "Produced Qty", "rejected_qty": "Rejected Qty"}, "append_to_dataset_id": w.ds}
        ok(client.post(f"/api/uploads/{uid}/validate", json=b)); ok(client.post(f"/api/uploads/{uid}/import", json={**b, "dataset_name": "Small works", "data_type": "simulated"}))
    lane = {"plant_id": w.a, "destination_id": w.city, "distance_km": 100, "loading_per_truck": 0, "transit_days": 1, "source": "test"}
    steps = {
        "order proposed": lambda: order(3000), "order approved": lambda: ok(client.post(f"/api/orders/{made['o']}/approve")),
        "order cancelled": lambda: ok(client.post(f"/api/orders/{made['o']}/status", json={"status": "cancelled", "reason": "test"})),
        "second order": lambda: order(2000), "order back to the desk": lambda: ok(client.post(f"/api/orders/{made['o']}/status", json={"status": "needs_analysis", "reason": "test"})),
        "third order": lambda: order(2100), "order rejected": lambda: ok(client.post(f"/api/orders/{made['o']}/status", json={"status": "rejected", "reason": "test"})),
        "price": lambda: ok(client.put(f"/api/products/{w.p1}/economics", json={"net_selling_price": 61})), "freight": lambda: ok(client.put("/api/logistics/lane", json={**lane, "freight_per_truck": 4321})),
        "plant limit": lambda: ok(client.patch(f"/api/master/plants/{w.a}", json={"registered_capacity_units_per_day": 3100})), "product name": lambda: ok(client.patch(f"/api/master/products/{w.p1}", json={"name": "Small Soap Two"})),
        "lines, shifts, people, material": lambda: w.lines(client, people=True, material=900), "stock counted": lambda: ok(client.put(f"/api/setup/stock/{client.get(f'/api/setup/stock?dataset_id={w.ds}').json()[0]['id']}?dataset_id={w.ds}", json={"quantity": 50})),
        "line stopped": lambda: w.add(client, "stops", line_id=client.get(f"/api/setup/lines?dataset_id={w.ds}").json()[0]["id"], starts_at="2028-01-04T06:00", ends_at="2028-01-05T14:00", reason="Repair"),
        "file loaded": upload, "automation": lambda: automation("plant_performance"), "recommendation": lambda: ok(client.post("/api/recommendations", json={"dataset_id": w.ds, "product_id": w.p1, "quantity": 100})),
        "weights": lambda: ok(client.put("/api/settings/weights", json={"weights": {"production": 0, "cost": 100, "quality": 0, "capacity": 0, "operational": 0, "delivery": 0}})),
        "weights back": lambda: ok(client.put("/api/settings/weights", json={"weights": {"production": 20, "cost": 25, "quality": 20, "capacity": 15, "operational": 10, "delivery": 10}})),
    }
    _, last = differences(client, urls)
    moved = {}
    for name, do in steps.items():
        do()
        bad, now = differences(client, urls)
        assert not bad, (name, bad)
        moved[name] = sum(now[u] != last[u] for u in urls); last = now
    assert all(moved[k] for k in ("order approved", "price", "freight", "product name", "file loaded")), moved


def test_a_change_that_is_taken_back_leaves_nothing_behind(client, pages):
    ds, urls = pages
    _, before = differences(client, urls)
    with SessionLocal() as db:
        db.execute(update(m.ProductionRecord).where(m.ProductionRecord.dataset_id == ds).values(produced_qty=1)); db.execute(update(m.ProductEconomics).values(net_selling_price=1))
        db.rollback()
    assert all(same(client.get(u).json(), json.loads(before[u])) for u in urls)


def test_writers_and_readers_at_once_never_leave_an_old_answer(client, pages):
    ds, urls = pages; urls = urls[:6]
    with SessionLocal() as db:
        i, was = db.execute(select(m.ProductionRecord.id, m.ProductionRecord.produced_qty).where(m.ProductionRecord.dataset_id == ds, m.ProductionRecord.produced_qty > 0).limit(1)).one()
    stop, errors = threading.Event(), []

    def read(u):
        while not stop.is_set():
            r = client.get(u)
            if r.status_code != 200:
                errors.append(r.text)
    ts = [threading.Thread(target=read, args=(u,)) for u in urls]
    [t.start() for t in ts]
    try:
        for n in range(25):
            with SessionLocal() as db:
                db.execute(update(m.ProductionRecord).where(m.ProductionRecord.id == i).values(produced_qty=1000 + n)); db.commit()
    finally:
        stop.set(); [t.join() for t in ts]
    assert not errors and not differences(client, urls)[0]
    with SessionLocal() as db:
        db.execute(update(m.ProductionRecord).where(m.ProductionRecord.id == i).values(produced_qty=was)); db.commit()


def test_people_with_other_rights_never_get_each_others_answers(client, pages):
    """Everyone asks the same pages in turn, so any answer shared by mistake would show."""
    ds, urls = pages
    with SessionLocal() as db:
        plants = db.scalars(select(m.Plant.id).join(m.ProductionRecord, m.ProductionRecord.plant_id == m.Plant.id).where(m.ProductionRecord.dataset_id == ds).distinct().order_by(m.Plant.id)).all()
    people = [client.post("/api/access/users", json={"name": f"Fresh {i}", "role": r, "plant_ids": p}).json() for i, (r, p) in enumerate((("Administrator", []), ("Finance Manager", []), ("Plant Manager", plants[:1]), ("Plant Manager", plants[1:2])))]
    try:
        assert client.put("/api/access/policy", json={"enabled": True}).status_code == 200
        ask = lambda u, p: (lambda r: (r.status_code, r.json()))(client.get(u, headers={"X-Access-Key": p["access_key"]}))
        shared = {(u, i): ask(u, p) for u in urls for i, p in enumerate(people)}
        for i, p in enumerate(people):
            quick.M.changed()
            assert all((now := ask(u, p))[0] == shared[u, i][0] and same(now[1], shared[u, i][1]) for u in urls), p["role"]
        a, b = ({u: shared[u, i] for u in urls if shared[u, i][0] == 200} for i in (2, 3))
        assert sum(a[u] != b.get(u) for u in a) >= 3
    finally:
        with SessionLocal() as db:
            db.delete(db.get(m.Setting, "governance")); db.query(m.AppUser).filter(m.AppUser.name.like("Fresh %")).delete(); db.commit()
