"""Critical approval and capacity rules (audit P0-1 to P0-4). Every test looks at the stored records, not only at the answer."""
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select

from app.database import SessionLocal
from app.models import CustomerOrder, Decision, OrderAllocation, Plant, PlantProduct
from app.services import allocation as al
from app.services import bizcal
from app.services.analytics import ApiError

NET = "Demo - Five-plant network (Jan-Sep 2026)"
S = "2027-01-04"


@pytest.fixture(scope="module")
def ref(client):
    ds = {d["name"]: d["id"] for d in client.get("/api/datasets").json()}
    for p in client.get("/api/master/plants").json():
        if p["is_demo"] and p["status"] != "Operational":
            client.patch(f"/api/master/plants/{p['id']}", json={"status": "Operational"})
    return {"ds": ds[NET], "P": {p["code"]: p["id"] for p in client.get("/api/master/products").json()},
            "D": {d["name"]: d["id"] for d in client.get("/api/allocation/options").json()["destinations"]}}


@pytest.fixture(autouse=True)
def only_my_orders(client):
    """Other tests' orders are left as they are; mine are taken out again afterwards."""
    with SessionLocal() as db:
        top = db.scalar(select(func.max(CustomerOrder.id))) or 0
    yield
    with SessionLocal() as db:
        ids = list(db.scalars(select(CustomerOrder.id).where(CustomerOrder.id > top)))
        db.execute(delete(Decision).where(Decision.order_id.in_(ids)))
        db.execute(delete(OrderAllocation).where(OrderAllocation.order_id.in_(ids)))
        from app.models import OrderApproval
        db.execute(delete(OrderApproval).where(OrderApproval.order_id.in_(ids)))
        db.execute(delete(CustomerOrder).where(CustomerOrder.id.in_(ids)))
        db.commit()


def order(client, ref, qty, product="AER-SPRAY", city="Delhi", code=201, **kw):
    r = client.post("/api/orders", json={"dataset_id": ref["ds"], "product_id": ref["P"][product], "destination_id": ref["D"][city], "quantity": qty, "start_date": S, "due_date": "2027-02-01", **kw})
    assert r.status_code == code, r.text
    return r.json()


def approve_together(client, ids):
    gate, out = threading.Barrier(len(ids)), [None] * len(ids)

    def go(i, oid):
        gate.wait()
        out[i] = client.post(f"/api/orders/{oid}/approve")
    ts = [threading.Thread(target=go, args=x) for x in enumerate(ids)]
    [t.start() for t in ts]; [t.join() for t in ts]
    return out


def booked(ids):
    with SessionLocal() as db:
        return int(db.scalar(select(func.coalesce(func.sum(OrderAllocation.units), 0)).where(OrderAllocation.order_id.in_(ids))))


def decisions(oid):
    with SessionLocal() as db:
        return db.scalar(select(func.count(Decision.id)).where(Decision.order_id == oid))


# ---------------- P0-1 ----------------
@pytest.mark.parametrize("round_", range(5))
def test_four_approvals_at_once_book_the_order_once(client, ref, round_):
    o = order(client, ref, 40_000)
    r = approve_together(client, [o["id"]] * 4)
    assert sorted(x.status_code for x in r) == [200, 409, 409, 409]
    assert {x.json()["error"]["code"] for x in r if x.status_code == 409} == {"already_approved"}
    assert booked([o["id"]]) == 40_000 and decisions(o["id"]) == 1


def test_the_database_itself_refuses_a_second_approval(client, ref):
    from sqlalchemy.exc import IntegrityError
    from app.models import OrderApproval
    o = order(client, ref, 40_000)
    assert client.post(f"/api/orders/{o['id']}/approve").status_code == 200
    with SessionLocal() as db:
        db.add(OrderApproval(order_id=o["id"], actor="someone else"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_a_failure_half_way_leaves_nothing_behind(client, ref, monkeypatch):
    o = order(client, ref, 40_000)

    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(al, "_record_decision", boom)
    with pytest.raises(RuntimeError):
        with SessionLocal() as db:
            al.approve_order(db, db.get(CustomerOrder, o["id"]), "Asha")
    assert booked([o["id"]]) == 0 and decisions(o["id"]) == 0
    assert client.get(f"/api/orders/{o['id']}").json()["status"] == "proposed"
    monkeypatch.undo()
    assert client.post(f"/api/orders/{o['id']}/approve").status_code == 200 and booked([o["id"]]) == 40_000


@pytest.mark.parametrize("round_", range(4))
def test_approve_and_reject_at_the_same_moment_have_one_winner(client, ref, round_):
    o, out, gate = order(client, ref, 40_000), {}, threading.Barrier(2)

    def go(k, f):
        gate.wait(); out[k] = f().status_code
    a = threading.Thread(target=go, args=("approve", lambda: client.post(f"/api/orders/{o['id']}/approve")))
    b = threading.Thread(target=go, args=("reject", lambda: client.post(f"/api/orders/{o['id']}/status", json={"status": "rejected"})))
    a.start(); b.start(); a.join(); b.join()
    assert sorted(out.values()) == [200, 409]
    s = client.get(f"/api/orders/{o['id']}").json()["status"]
    assert (s, booked([o["id"]])) == (("approved", 40_000) if out["approve"] == 200 else ("rejected", 0))


# ---------------- P0-2 ----------------
def free(client, ref, product="AER-SPRAY", due="2027-02-01", start=S):
    r = client.post("/api/allocation/evaluate", json={"dataset_id": ref["ds"], "product_id": ref["P"][product], "destination_id": ref["D"]["Delhi"], "quantity": 1000, "start_date": start, "due_date": due}).json()
    return sum(o["available_units"] for o in r["options"])


@pytest.mark.parametrize("round_", range(5))
def test_two_orders_approved_together_never_exceed_the_free_capacity(client, ref, round_):
    most = free(client, ref)
    q = int(most * 0.7)
    a, b = order(client, ref, q), order(client, ref, q)
    r = approve_together(client, [a["id"], b["id"]])
    assert sorted(x.status_code for x in r) == [200, 409]
    assert "capacity" in next(x for x in r if x.status_code == 409).json()["error"]["message"].lower()
    assert booked([a["id"], b["id"]]) == q <= most


def test_many_small_orders_together_stop_at_the_limit(client, ref):
    most = free(client, ref)
    q = int(most * 0.3)
    ids = [order(client, ref, q)["id"] for _ in range(6)]
    for _ in range(4):                          # a changed plan must be reviewed again, so the same orders are tried a few times
        approve_together(client, ids)
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(CustomerOrder).where(CustomerOrder.id.in_(ids), CustomerOrder.status == "approved"))
    assert booked(ids) == n * q <= most and n >= 2


# ---------------- P0-3 ----------------
@pytest.fixture
def clock(monkeypatch):
    def at(*a, tz=timezone.utc):
        monkeypatch.setattr(bizcal, "now", lambda: datetime(*a, tzinfo=tz).astimezone(bizcal.zone()))
    return at


def refused(client, o):
    r = client.post(f"/api/orders/{o['id']}/approve")
    assert r.status_code == 409 and booked([o["id"]]) == 0, r.text
    return r.json()["error"]


def test_new_plans_cannot_start_or_be_due_in_the_past(client, ref, clock):
    clock(2027, 1, 20, 6)
    order(client, ref, 1000, code=422)                                                                       # starts 4 January
    order(client, ref, 1000, code=422, start_date=None, due_date="2027-01-19")                               # yesterday
    assert order(client, ref, 1000, start_date=None)["result"]["request"]["start_date"] == "2027-01-20"


def test_an_expired_proposal_cannot_be_approved(client, ref, clock):
    clock(2027, 1, 4, 6)
    o = order(client, ref, 40_000)
    clock(2027, 2, 2, 6)
    e = refused(client, o)
    assert e["code"] == "due_date_passed" and "1 February 2027" in e["message"]


def test_a_plan_from_last_week_is_replanned_from_today_and_shown_again(client, ref, clock):
    clock(2027, 1, 4, 6)
    o = order(client, ref, 40_000)
    clock(2027, 1, 12, 6)
    e = refused(client, o)
    assert e["code"] == "plan_changed" and any(c["what"] == "Production start" for c in e["details"]["changes"])
    p = client.get(f"/api/orders/{o['id']}").json()["result"]
    assert p["request"]["start_date"] == "2027-01-12" and min(r["ready_date"] for r in p["plan"]["rows"]) >= "2027-01-12"
    assert client.post(f"/api/orders/{o['id']}/approve").status_code == 200
    with SessionLocal() as db:
        assert min(db.scalars(select(OrderAllocation.production_end).where(OrderAllocation.order_id == o["id"]))) >= date(2027, 1, 12)


def test_days_that_have_passed_are_not_capacity(client, ref, clock):
    clock(2027, 1, 4, 6)
    o = order(client, ref, int(free(client, ref) * 0.9))
    clock(2027, 1, 25, 6)
    assert refused(client, o)["code"] == "no_longer_feasible"


def test_the_business_day_is_the_company_time_zone(client, ref, clock):
    clock(2027, 1, 31, 18, 29)
    assert bizcal.today() == date(2027, 1, 31)           # 23:59 in India
    clock(2027, 1, 31, 18, 31)
    assert bizcal.today() == date(2027, 2, 1)            # one minute past midnight in India, still January in London
    clock(2026, 12, 31, 18, 31)
    assert bizcal.today() == date(2027, 1, 1)


def test_sundays_and_closed_days_are_not_production_days(client, ref):
    assert bizcal.workdays(date(2027, 1, 1), date(2027, 1, 4)) == 3                 # Fri, Sat, (Sun), Mon
    assert bizcal.workdays(date(2026, 12, 28), date(2027, 1, 2)) == 6               # across the new year
    assert bizcal.after(date(2027, 1, 30), 2) == date(2027, 2, 1)                   # Sat, then Monday, across the month
    before = free(client, ref)
    o = order(client, ref, int(before * 0.98))
    try:
        assert client.put("/api/calendar", json={"closed": ["2027-01-14", "2027-01-26", "2027-01-26"]}).json()["closed"] == ["2027-01-14", "2027-01-26"]
        assert free(client, ref) < before
        assert refused(client, o)["code"] == "no_longer_feasible"                   # the calendar changed after the proposal
    finally:
        client.put("/api/calendar", json={"closed": []})
    assert free(client, ref) == before
    assert client.put("/api/calendar", json={"closed": ["not a date"]}).status_code == 422


# ---------------- P0-4 ----------------
@pytest.fixture
def small_plant(client, ref):
    """One plant that can make two products at up to 100,000 a day each, but only 100,000 a day in total."""
    with SessionLocal() as db:
        d = {p.code: p for p in db.scalars(select(Plant))}
        a, b = ref["P"]["AER-SPRAY"], ref["P"]["CINTHOL-ORG"]
        both = sorted({x.plant_id for x in db.scalars(select(PlantProduct).where(PlantProduct.product_id == a, PlantProduct.is_compatible))}
                      & {x.plant_id for x in db.scalars(select(PlantProduct).where(PlantProduct.product_id == b, PlantProduct.is_compatible))})
        if not both:
            pytest.skip("No plant makes both products")
        pid = both[0]
        old = (db.get(Plant, pid).registered_capacity_units_per_day, {x.id: x.daily_capacity_units for x in db.scalars(select(PlantProduct).where(PlantProduct.plant_id == pid))},
               {p.id: p.status for p in d.values()})
        db.get(Plant, pid).registered_capacity_units_per_day = 100_000
        for x in db.scalars(select(PlantProduct).where(PlantProduct.plant_id == pid)):
            x.daily_capacity_units = 100_000
        for p in d.values():
            if p.id != pid:
                p.status = "Maintenance"
        db.commit()
    yield pid
    with SessionLocal() as db:
        db.get(Plant, pid).registered_capacity_units_per_day = old[0]
        for k, v in old[1].items():
            db.get(PlantProduct, k).daily_capacity_units = v
        for k, v in old[2].items():
            db.get(Plant, k).status = v
        db.commit()


GO, DUE = "2027-07-05", "2027-08-05"               # after every demo booking: 27 working days before the truck has to leave
WINDOW = dict(start_date=GO, due_date=DUE)


def made(pid, ids, ref):
    """Units really started for the booked good units, worked out here from the records and not by the app."""
    from app.models import ProductionRecord as R
    with SessionLocal() as db:
        total = 0
        for prod, units in db.execute(select(CustomerOrder.product_id, func.sum(OrderAllocation.units)).join(OrderAllocation).where(OrderAllocation.order_id.in_(ids), OrderAllocation.plant_id == pid).group_by(CustomerOrder.product_id)):
            p, r = db.execute(select(func.sum(R.produced_qty), func.sum(R.rejected_qty)).where(R.dataset_id == ref["ds"], R.plant_id == pid, R.product_id == prod, R.date > date(2026, 9, 30) - timedelta(days=90))).one()
            total += float(units) / (1 - float(r) / float(p))
        return total


def test_products_share_the_plant_limit(client, ref, small_plant):
    client.put(f"/api/datasets/{ref['ds']}/order-book", params={"complete": True})
    a, b = free(client, ref, "AER-SPRAY", DUE, GO), free(client, ref, "CINTHOL-ORG", DUE, GO)
    first = order(client, ref, int(a * 0.8), "AER-SPRAY", **WINDOW)
    second = order(client, ref, int(b * 0.8), "CINTHOL-ORG", **WINDOW)
    r = approve_together(client, [first["id"], second["id"]])
    assert sorted(x.status_code for x in r) == [200, 409]                   # 80% + 80% of one plant cannot both fit
    won = first if r[0].status_code == 200 else second
    other = "CINTHOL-ORG" if won is first else "AER-SPRAY"
    left = free(client, ref, other, DUE, GO)
    assert 0 < left <= (b if won is first else a) * 0.21
    third = order(client, ref, left, other, **WINDOW)                       # the rest of the plant, exactly
    assert client.post(f"/api/orders/{third['id']}/approve").status_code == 200
    ids = [first["id"], second["id"], third["id"]]
    assert made(small_plant, ids, ref) <= 100_000 * 27
    assert free(client, ref, other, DUE, GO) == 0
    assert client.post(f"/api/orders/{won['id']}/status", json={"status": "cancelled"}).status_code == 200
    assert free(client, ref, "AER-SPRAY" if won is first else "CINTHOL-ORG", DUE, GO) > 0               # cancelling gives the capacity back


def test_a_later_booking_of_another_product_is_protected(client, ref, small_plant):
    """An order that is ready later still needs its days. A shorter new order may not take them."""
    client.put(f"/api/datasets/{ref['ds']}/order-book", params={"complete": True})
    late = order(client, ref, int(free(client, ref, "AER-SPRAY", DUE, GO) * 0.95), "AER-SPRAY", **WINDOW)
    before = free(client, ref, "CINTHOL-ORG", "2027-07-19", GO)
    assert client.post(f"/api/orders/{late['id']}/approve").status_code == 200
    assert free(client, ref, "CINTHOL-ORG", "2027-07-19", GO) < before * 0.35


def test_the_shared_limit_also_holds_when_the_order_book_is_incomplete(client, ref, small_plant):
    """The plant keeps its regular load; only what is left over is shared by the approved orders."""
    from app.models import ProductionRecord as R
    client.put(f"/api/datasets/{ref['ds']}/order-book", params={"complete": False})
    with SessionLocal() as db:
        day = db.execute(select(R.date, func.sum(func.coalesce(R.planned_qty, R.produced_qty))).where(R.dataset_id == ref["ds"], R.plant_id == small_plant, R.date > date(2026, 9, 30) - timedelta(days=90)).group_by(R.date)).all()
        load = sum(float(x) for _, x in day) / len(day)
        db.get(Plant, small_plant).registered_capacity_units_per_day = int(load) + 100_000
        for x in db.scalars(select(PlantProduct).where(PlantProduct.plant_id == small_plant)):
            x.daily_capacity_units = 1_000_000
        db.commit()
    try:
        a = order(client, ref, int(free(client, ref, "AER-SPRAY", DUE, GO) * 0.8), "AER-SPRAY", **WINDOW)
        b = order(client, ref, int(free(client, ref, "CINTHOL-ORG", DUE, GO) * 0.8), "CINTHOL-ORG", **WINDOW)
        assert sorted(x.status_code for x in approve_together(client, [a["id"], b["id"]])) == [200, 409]
        assert made(small_plant, [a["id"], b["id"]], ref) <= 100_001 * 27
    finally:
        client.put(f"/api/datasets/{ref['ds']}/order-book", params={"complete": True})


def test_an_unknown_plant_limit_is_said_and_not_hidden(client, ref, small_plant):
    with SessionLocal() as db:
        db.get(Plant, small_plant).registered_capacity_units_per_day = None; db.commit()
    r = client.post("/api/allocation/evaluate", json={"dataset_id": ref["ds"], "product_id": ref["P"]["AER-SPRAY"], "destination_id": ref["D"]["Delhi"], "quantity": 1000, "start_date": S}).json()
    assert any("total daily limit" in x for x in r["confidence"]["issues"])
    c = {x["key"]: x["status"] for x in r["checks"]}
    assert c["plant_limit"] == "not_verified" and c["materials"] == "not_verified"


# ---------------- database upgrade ----------------
def test_the_upgrade_only_adds_two_tables_and_can_be_undone(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    import sqlalchemy as sa
    url = f"sqlite:///{tmp_path}/m.db"
    go = lambda *a: subprocess.run([sys.executable, "-m", "alembic", *a], cwd=Path(__file__).resolve().parents[1], env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True).returncode
    shape = lambda: (lambda i: {t: [c["name"] for c in i.get_columns(t)] for t in i.get_table_names()})(sa.inspect(sa.create_engine(url)))
    assert go("upgrade", "0007") == 0
    before = shape()
    assert go("upgrade", "0008") == 0
    after = shape()
    assert set(after) - set(before) == {"order_approvals", "capacity_locks"} and all(after[t] == before[t] for t in before)
    assert go("downgrade", "0007") == 0 and shape() == before


# ---------------- products and plant limit together ----------------
def plays_out(jobs, line, days):
    """Day by day, worked out here and not by the app: can every (product, plant-days, last day) be done in time? As a flow from work to days."""
    import numpy as np
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import maximum_flow
    k, prods = 1000, sorted(line)
    J, S, T = len(jobs), 0, 1 + len(jobs) + days * (len(prods) + 1)
    lane, day = (lambda a, d: 1 + J + d * len(prods) + prods.index(a)), (lambda d: 1 + J + days * len(prods) + d)
    c = np.zeros((T + 1, T + 1), dtype=np.int32)
    for i, (prod, work, end) in enumerate(jobs):
        c[S, 1 + i] = round(work * k)
        for d in range(end):
            c[1 + i, lane(prod, d)] = round(work * k)
    for d in range(days):
        c[day(d), T] = k
        for a in prods:
            c[lane(a, d), day(d)] = round(line[a] * k)
    return maximum_flow(csr_matrix(c), S, T).flow_value >= sum(round(w * k) for _, w, _ in jobs) - 5


def test_a_slow_line_is_not_promised_days_that_another_product_uses():
    """A needs its half-speed line for 9 of 10 days. A new order of B may not take the whole plant for the first 5 days."""
    start = date(2027, 1, 4)
    end = bizcal.after(start, 10)
    p = {"plant_eff": 100.0, "line": 1.0, "line_id": "B", "pool": [(end, 4.5, "A")], "lines": {"A": 0.5}}
    assert al._shared_fit(p, start, bizcal.after(start, 5)) == pytest.approx(300, abs=1)       # not the 500 that two separate checks would allow
    assert plays_out([("A", 4.5, 10), ("B", 3.0, 5)], {"A": .5, "B": 1}, 10) and not plays_out([("A", 4.5, 10), ("B", 3.1, 5)], {"A": .5, "B": 1}, 10)


def test_shared_capacity_equals_an_independent_schedule_in_random_cases():
    import random
    rnd, start = random.Random(7), date(2027, 1, 4)
    for _ in range(150):
        lines = {k: rnd.choice([.2, .35, .5, .8, 1.0]) for k in "ABC"}
        jobs, days = [], 14
        for _ in range(rnd.randint(1, 5)):
            j = (rnd.choice("ABC"), round(rnd.uniform(.2, 3), 2), rnd.randint(1, days))
            if plays_out([*jobs, j], lines, days):
                jobs.append(j)
        new, by = rnd.choice("ABC"), rnd.randint(1, days)
        p = {"plant_eff": 100.0, "line": lines[new], "line_id": new, "pool": [(bizcal.after(start, e), w, k) for k, w, e in jobs], "lines": lines}
        got = min(al._shared_fit(p, start, bizcal.after(start, by)) / 100, *(lambda own: [min(lines[new] * t, t) - own(t) for t in range(by, days + 1)])(lambda t: sum(w for k, w, e in jobs if k == new and e <= t)))
        assert plays_out([*jobs, (new, max(0, got - .02), by)], lines, days), (jobs, new, by, got)
        assert not plays_out([*jobs, (new, got + .05, by)], lines, days), (jobs, new, by, got)
