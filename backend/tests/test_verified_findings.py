"""One test for each defect that the verification of 31 December 2026 confirmed. The expected figures are worked out by hand from tests/small.py:
two plants that each make 2,000 units a day of each product, 5,000 a day in total, at 10 and 12 rupees a unit; Monday 3 January 2028; one truck holds 1,000."""
import asyncio
import io
import os
import threading
from datetime import date, datetime

import pandas as pd
import pytest
from sqlalchemy import delete, func, select, update

from app import models as m
from app.database import SessionLocal
from app.services import allocation as al
from app.services import ingestion as ing
from tests.small import MON, D, Small, freeze


@pytest.fixture(scope="module")
def world(client):
    s = Small()
    yield s
    s.remove()


@pytest.fixture(autouse=True)
def clean(world, monkeypatch):
    freeze(monkeypatch)
    yield
    world.clear()


def upload(client, df, name="x.csv", url="/api/uploads"):
    b = io.BytesIO()
    df.to_csv(b, index=False) if name.endswith("csv") else df.to_excel(b, index=False)
    return client.post(url, files={"file": (name, b.getvalue())})


def day_rows(plant, n=3, product="Small Soap", qty=500, first=MON - D(400)):
    return pd.DataFrame([{"Plant": plant, "Date": str(first + D(i)), "Product": product, "Production": qty} for i in range(n)])


MAP = {"plant": "Plant", "date": "Date", "product": "Product", "produced_qty": "Production"}


def logged(action):
    with SessionLocal() as db:
        return [a.detail for a in db.scalars(select(m.AuditLog).where(m.AuditLog.action == action).order_by(m.AuditLog.id))]


# ---------------- 3: the same row written with the plant's code and with its name ----------------
def test_code_and_name_of_one_plant_are_the_same_row(world):
    df = pd.concat([day_rows("SW-A"), day_rows("Small Works A")], ignore_index=True)
    with SessionLocal() as db:
        v = ing.validate(db, df, MAP)
    assert v["counts"]["valid_rows"] == 3 and float(v["clean"].produced_qty.sum()) == 1500        # not 3,000


def test_new_plants_are_still_told_apart_by_name(world):
    df = pd.concat([day_rows("Brand New North"), day_rows("Brand New South")], ignore_index=True)
    with SessionLocal() as db:
        assert ing.validate(db, df, MAP, create_missing=True)["counts"]["valid_rows"] == 6


# ---------------- 6: a demo price is not the company's price ----------------
def test_a_demo_price_stays_a_demo_price_until_somebody_enters_one(client, world):
    def econ():
        return next(p for p in client.get("/api/logistics").json()["products"] if p["product_id"] == world.p1)
    with SessionLocal() as db:
        db.execute(update(m.ProductEconomics).where(m.ProductEconomics.product_id == world.p1).values(data_class="simulated", source="Demo assumption")); db.commit()
    try:
        assert client.put(f"/api/products/{world.p1}/economics", json={"units_per_truck": 1000}).status_code == 200
        assert econ()["data_class"] == "simulated"
        assert client.put(f"/api/products/{world.p1}/economics", json={"units_per_truck": 1000, "net_selling_price": 50}).status_code == 200
        assert econ()["data_class"] == "simulated"                       # the form sends the old price along
        assert any("price" in x and "demo" in x for x in world.plan(1000)["confidence"]["issues"])
        assert client.put(f"/api/products/{world.p1}/economics", json={"net_selling_price": 51}).status_code == 200
        assert econ()["data_class"] == "actual"
        assert not any("demo" in x for x in world.plan(1000)["confidence"]["issues"])
    finally:
        with SessionLocal() as db:
            db.execute(update(m.ProductEconomics).where(m.ProductEconomics.product_id == world.p1).values(data_class="actual", source=None, net_selling_price=50, units_per_truck=1000)); db.commit()


# ---------------- 7: an order and its decision end together ----------------
def decision(oid):
    with SessionLocal() as db:
        return db.scalar(select(m.Decision).where(m.Decision.order_id == oid))


def test_a_cancelled_order_is_no_longer_an_approved_saving(client, world):
    o = world.approve(client, 1000)
    assert decision(o["id"]).status == "approved"
    assert client.post(f"/api/orders/{o['id']}/status", json={"status": "cancelled", "reason": "Customer withdrew"}).status_code == 200
    d = decision(o["id"])
    assert d.status == "cancelled" and d.history[-1]["reason"] == "Customer withdrew"
    assert client.post(f"/api/decisions/{d.id}/move", json={"status": "completed", "actual_saving": 5000}).status_code == 409


def test_stopping_the_decision_alone_cannot_leave_capacity_booked(client, world):
    o = world.approve(client, 1000); d = decision(o["id"])
    r = client.post(f"/api/decisions/{d.id}/move", json={"status": "cancelled", "reason": "No longer needed"})
    assert r.status_code == 409 and "order" in r.json()["error"]["message"].lower()
    assert decision(o["id"]).status == "approved" and client.get(f"/api/orders/{o['id']}").json()["status"] == "approved"


# ---------------- 9: reading a file must not stop everybody else ----------------
def test_files_are_not_read_on_the_event_loop(client, world, monkeypatch):
    from app.services import resources as rs
    seen = []

    def spy(real):
        def f(*a, **k):
            try:
                asyncio.get_running_loop(); seen.append("on the loop")
            except RuntimeError:
                seen.append("in a worker")
            return real(*a, **k)
        return f
    monkeypatch.setattr(ing, "read_table", spy(ing.read_table)); monkeypatch.setattr(rs, "check_file", spy(rs.check_file))
    assert upload(client, day_rows("SW-A")).status_code == 201
    orders = pd.DataFrame([{"Product": "Small Soap", "Destination": "Smallville", "Quantity": 10, "Due date": "2028-01-20"}])
    assert upload(client, orders, "o.csv", f"/api/order-inbox/upload?dataset_id={world.ds}").status_code == 201
    client.post(f"/api/setup/lines/file?dataset_id={world.ds}", files={"file": ("l.csv", b"Plant,Code,Name\nSW-A,L9,Line 9\n")})
    assert seen == ["in a worker"] * 3


# ---------------- 11: no figures on rejects is not the same as no rejects ----------------
def test_fewest_rejects_never_prefers_a_plant_without_figures(world):
    R = m.ProductionRecord
    with SessionLocal() as db:
        db.execute(update(R).where(R.dataset_id == world.ds, R.plant_id == world.a).values(rejected_qty=None))
        db.execute(update(R).where(R.dataset_id == world.ds, R.plant_id == world.b).values(rejected_qty=20)); db.commit()      # 1%
    try:
        r = world.plan(1000, objective="quality")
        assert [x["plant_id"] for x in r["plan"]["rows"]] == [world.b]
        assert any(e["plant_id"] == world.a and "reject" in " ".join(e["reasons"]).lower() for e in r["excluded"])
        alt = next(c for c in world.plan(1000)["comparisons"] if c["key"] == "quality")
        assert list(alt["split"]) == ["Small Works B"]
    finally:
        with SessionLocal() as db:
            db.execute(update(R).where(R.dataset_id == world.ds).values(rejected_qty=0)); db.commit()


# ---------------- 12: 0.8 per cent is not 80 per cent ----------------
def test_wastage_below_one_per_cent_is_asked_about(world):
    df = day_rows("SW-A").assign(Wastage=[0.8, 0.6, 0.9])
    mp = {**MAP, "material_wastage_pct": "Wastage"}
    with SessionLocal() as db:
        v = ing.validate(db, df, mp)
        q = next(x for x in v["questions"] if x["field"] == "material_wastage_pct")
        assert q["id"] in v["open_questions"]                            # it blocks the import until somebody answers
        assert list(ing.validate(db, df, mp, answers={q["id"]: "no"})["clean"].material_wastage_pct) == [0.8, 0.6, 0.9]
        assert list(ing.validate(db, df, mp, answers={q["id"]: "yes"})["clean"].material_wastage_pct) == pytest.approx([80, 60, 90])


# ---------------- 13: a plant on trial is said to be on trial ----------------
def test_an_order_at_a_trial_plant_says_so(world):
    C = m.PlantProduct
    mine = (C.plant_id == world.a, C.product_id == world.p1)
    with SessionLocal() as db:
        db.execute(update(C).where(*mine).values(approval_status="Trial")); db.commit()
    try:
        r = world.plan(1000)
        assert [x["plant_id"] for x in r["plan"]["rows"]] == [world.a]
        assert any("trial" in x.lower() for x in r["risks"]) and any("trial" in x.lower() for x in r["confidence"]["issues"])
    finally:
        with SessionLocal() as db:
            db.execute(update(C).where(*mine).values(approval_status="Approved")); db.commit()


# ---------------- 15: who changed a price, a freight rate or a weight, and from what ----------------
def test_changes_to_what_plans_are_built_on_are_logged_with_both_values(client, world):
    lane = {"plant_id": world.a, "destination_id": world.city, "distance_km": 100, "freight_per_truck": 1000, "loading_per_truck": 0, "transit_days": 1}
    old = client.get("/api/settings/weights").json()["weights"]; k = next(iter(old))
    loading = client.get("/api/logistics").json()["assumptions"]["loading_per_truck"]
    try:
        client.put(f"/api/products/{world.p1}/economics", json={"net_selling_price": 55})
        client.put("/api/logistics/lane", json={**lane, "freight_per_truck": 1200})
        client.put("/api/logistics/assumptions", json={"loading_per_truck": loading + 1})
        client.put("/api/settings/weights", json={"weights": {**old, k: old[k] + 1}})
        client.put(f"/api/datasets/{world.ds}/order-book?complete=false")
        a = logged("price_changed")[-1]; assert (a["before"]["net_selling_price"], a["after"]["net_selling_price"]) == (50, 55)
        a = logged("lane_changed")[-1]; assert (a["before"]["freight_per_truck"], a["after"]["freight_per_truck"]) == (1000, 1200)
        a = logged("freight_assumptions")[-1]; assert (a["before"]["loading_per_truck"], a["after"]["loading_per_truck"]) == (loading, loading + 1)
        a = logged("weights_changed")[-1]; assert (a["before"][k], a["after"][k]) == (old[k], old[k] + 1)
        a = logged("order_book")[-1]; assert (a["before"], a["after"]) == (True, False)
        client.delete(f"/api/logistics/lane?plant_id={world.a}&destination_id={world.city}")
        a = logged("lane_changed")[-1]; assert a["before"]["freight_per_truck"] == 1200 and a["after"] is None
    finally:
        client.put(f"/api/products/{world.p1}/economics", json={"net_selling_price": 50}); client.put("/api/logistics/lane", json=lane)
        client.put("/api/logistics/assumptions", json={"loading_per_truck": loading}); client.put("/api/settings/weights", json={"weights": old})
        client.put(f"/api/datasets/{world.ds}/order-book?complete=true")


# ---------------- 16: nothing expected and nothing saved is not a success ----------------
def test_a_saving_of_nothing_is_not_a_success(client, world):
    def rate():
        return client.get("/api/decisions").json()["stats"]["success_rate"]
    before = rate()
    with SessionLocal() as db:
        db.add(m.Decision(title="Order with no cheaper choice", category="order_allocation", dataset_id=world.ds, status="completed", expected_saving=0, actual_saving=0)); db.commit()
    assert rate() == before


# ---------------- the plant comparison and the split tool: days that passed, and approved orders ----------------
def ask(client, world, url, qty=1000, **k):
    return client.post(url, json={"dataset_id": world.ds, "product_id": world.p1, "quantity": qty, "start_date": str(MON), **k})


@pytest.mark.parametrize("url", ["/api/recommendations", "/api/optimizations", "/api/robustness/selection", "/api/scenarios/outage"])
def test_days_that_have_passed_are_not_offered_as_capacity(client, world, url):
    out = {"outages": [{"plant_id": world.a, "start_date": str(MON), "end_date": str(MON + D(1))}]} if "outage" in url else {}
    r = ask(client, world, url, start_date=str(MON - D(20)), deadline=str(MON + D(10)), **out)
    assert r.status_code == 422 and r.json()["error"]["code"] == "past_start", r.text
    r = ask(client, world, url, start_date=None, deadline=str(MON - D(1)), **out)
    assert r.status_code == 422 and r.json()["error"]["code"] in ("past_due", "bad_deadline"), r.text


def test_the_comparison_subtracts_approved_orders(client, world):
    """Monday to Friday is 5 days: 10,000 units at each plant. 8,000 are booked at A, so 2,000 are left there."""
    due = MON + D(4)
    r = ask(client, world, "/api/recommendations", deadline=str(due)).json()
    assert {x["plant_id"]: x["max_units_by_deadline"] for x in r["ranking"]} == {world.a: 10_000, world.b: 10_000}
    world.approve(client, 8000, due=due + D(1))                           # one day on the road, so it is made by Friday
    r = ask(client, world, "/api/recommendations", deadline=str(due)).json()
    assert {x["plant_id"]: x["max_units_by_deadline"] for x in r["ranking"]} == {world.a: 2_000, world.b: 10_000}
    a = next(x for x in r["ranking"] if x["plant_id"] == world.a)
    assert a["working_days_needed"] == 5 and a["expected_completion"] == str(due)      # (8,000 + 1,000) / 2,000 = 4.5 days


def test_the_split_subtracts_approved_orders(client, world):
    due = MON + D(4); world.approve(client, 8000, due=due + D(1))
    r = ask(client, world, "/api/optimizations", 5000, deadline=str(due), objective="cost").json()
    q = {a["plant_id"]: a["quantity"] for a in r["allocation"]}
    assert q == {world.a: 2000, world.b: 3000} and r["plan"]["total_cost"] == 2000 * 10 + 3000 * 12
    r = ask(client, world, "/api/optimizations", 12_001, deadline=str(due)).json()
    assert r["status"] == "infeasible" and r["shortfall"] == 1 and r["earliest_completion"] == str(MON + D(5))       # 20,001 with the booking: 5.0003 days for both


def test_the_comparison_shares_the_plant_limit_with_other_products(client, world):
    """A makes 2,500 a day in all. The other product needs 2,000 a day from Monday to Thursday, so 4 x 500 are left, and on Friday the 2,000 of this product's own line: 4,000, not 10,000."""
    with SessionLocal() as db:
        db.execute(update(m.Plant).where(m.Plant.id == world.a).values(registered_capacity_units_per_day=2500)); db.commit()
    try:
        o = world.approve(client, 8000, due=MON + D(5), product=world.p2)
        assert o["result"]["plan"]["rows"][0]["ready_date"] == str(MON + D(3))
        r = ask(client, world, "/api/recommendations", deadline=str(MON + D(4))).json()
        assert next(x for x in r["ranking"] if x["plant_id"] == world.a)["max_units_by_deadline"] == pytest.approx(4000, abs=1)
    finally:
        with SessionLocal() as db:
            db.execute(update(m.Plant).where(m.Plant.id == world.a).values(registered_capacity_units_per_day=5000)); db.commit()


def test_the_comparison_and_orders_agree_on_every_plant_of_the_demo_network(client, datasets, monkeypatch):
    """Two separate calculations of the same free capacity. Orders counts good units, the comparison counts units made."""
    from app.services import recommend as rc
    ds, start, ready = datasets["Demo - Five-plant network (Jan-Sep 2026)"], date(2027, 1, 4), date(2027, 3, 4)
    freeze(monkeypatch, datetime(2027, 1, 4, 5, 0))
    n = 0
    with SessionLocal() as db:
        city = db.scalar(select(m.Destination.id).order_by(m.Destination.id))
        for prod in db.scalars(select(m.Product.id).where(m.Product.is_demo.is_(True))).all():
            r = rc.recommend(db, {"dataset_id": ds, "product_id": prod, "quantity": 1, "start_date": start, "deadline": ready, "_allow_partial": True}, persist=False)
            for x in r["ranking"]:
                ask_ = lambda due: next(o for o in al.allocate(db, {"dataset_id": ds, "product_id": prod, "destination_id": city, "quantity": 1, "start_date": start, "due_date": due})["options"] if o["plant_id"] == x["plant_id"])
                o = ask_(ready + D(ask_(None)["transit_days"]))
                assert o["available_units"] == pytest.approx(x["max_units_by_deadline"] * x["acceptance_rate"], abs=1.5); n += 1
    assert n >= 10


def test_a_closed_day_is_not_lost_twice_in_an_outage(client, world):
    """Tuesday is closed for everybody. A stop from Monday to Wednesday costs 2 days, not 3: 4 working days less 2 leaves 4,000 units."""
    keep = client.get("/api/calendar").json()["closed"]
    client.put("/api/calendar", json={"closed": [*keep, str(MON + D(1))]})
    try:
        r = ask(client, world, "/api/scenarios/outage", 13_000, deadline=str(MON + D(4)), outages=[{"plant_id": world.a, "start_date": str(MON), "end_date": str(MON + D(2))}]).json()
        assert {a["plant_id"]: a["capacity_limit"] for a in r["baseline"]["allocation"]} == {world.a: 8000, world.b: 8000}
        assert r["scenario"]["status"] == "infeasible" and r["scenario"]["shortfall"] == 13_000 - 4000 - 8000
    finally:
        client.put("/api/calendar", json={"closed": keep})


# ---------------- two people add the same days to one dataset ----------------
def test_the_same_days_added_twice_at_once_are_stored_once(client, world):
    first = MON - D(300)
    ups = [upload(client, day_rows("Small Works A", 5, first=first).assign(Note=n)).json()["upload_id"] for n in ("one", "two")]
    gate, out = threading.Barrier(2), {}

    def go(u):
        gate.wait()
        out[u] = client.post(f"/api/uploads/{u}/import", json={"mapping": MAP, "dataset_name": "", "append_to_dataset_id": world.ds, "data_type": "simulated"})
    ts = [threading.Thread(target=go, args=(u,)) for u in ups]
    [t.start() for t in ts]; [t.join() for t in ts]
    R = m.ProductionRecord
    with SessionLocal() as db:
        n = db.scalar(select(func.count(R.id)).where(R.dataset_id == world.ds, R.date >= first, R.date < first + D(5)))
        db.execute(delete(R).where(R.dataset_id == world.ds, R.date >= first, R.date < first + D(5))); db.commit()
    assert n == 5, {k: (v.status_code, v.text[:200]) for k, v in out.items()}
    assert sorted(v.status_code for v in out.values()) == [200, 422]             # the second one is told that there is nothing new


# ---------------- moving volume: the plant as a whole must have room ----------------
@pytest.fixture
def room(world):
    """Each plant could make 4,000 a day of each product and makes 2,000 + 2,000. The whole plant is limited to 5,000, so 1,000 a day are free."""
    R = m.ProductionRecord
    with SessionLocal() as db:
        db.execute(update(R).where(R.dataset_id == world.ds).values(capacity_available=4000)); db.commit()
    yield
    with SessionLocal() as db:
        db.execute(update(R).where(R.dataset_id == world.ds).values(capacity_available=None)); db.commit()


def test_a_saving_from_moving_volume_fits_the_whole_plant(client, world, room):
    items = client.get(f"/api/profit/opportunities?dataset_id={world.ds}").json()["items"]
    move = [x for x in items if x["kind"] == "shift_volume"]
    assert len(move) == 2                                                 # one for each product
    for x in move:                                                        # 1,000 a day x 50 days x (12 - 10) rupees, not twice that
        assert x["saving"] == pytest.approx(100_000)


def test_moving_a_share_of_a_plant_fits_the_whole_plant(client, world, room):
    r = client.get(f"/api/profit/shift?dataset_id={world.ds}&from_plant={world.b}&to_plant={world.a}&share=1")
    assert r.status_code == 200, r.text
    r = r.json()
    assert sum(x["moved"] for x in r["rows"]) == pytest.approx(50_000) and all(x["limited_by_capacity"] for x in r["rows"])      # both products together
    assert r["making_change"] == pytest.approx(-100_000)


def test_profit_names_the_prices_that_nobody_entered(client, world):
    E = m.ProductEconomics
    with SessionLocal() as db:
        db.execute(update(E).where(E.product_id == world.p1).values(data_class="simulated")); db.commit()
    try:
        assert client.get(f"/api/profit/summary?dataset_id={world.ds}").json()["demo_prices"] == ["Small Soap"]
    finally:
        with SessionLocal() as db:
            db.execute(update(E).where(E.product_id == world.p1).values(data_class="actual")); db.commit()
    assert client.get(f"/api/profit/summary?dataset_id={world.ds}").json()["demo_prices"] == []


# ---------------- a draft plant goes into use through the checks ----------------
def test_a_draft_plant_cannot_skip_the_activation_checks(client):
    p = client.post("/api/master/plants", json={"code": "DR-1", "name": "Draft Works", "status": "Draft"}).json()
    try:
        r = client.patch(f"/api/master/plants/{p['id']}", json={"status": "Operational"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "not_ready"
        assert client.patch(f"/api/master/plants/{p['id']}", json={"status": "Whatever"}).status_code == 422
        assert client.patch(f"/api/master/plants/{p['id']}", json={"location": "Pune"}).status_code == 200
    finally:
        with SessionLocal() as db:
            db.execute(delete(m.Plant).where(m.Plant.id == p["id"])); db.commit()


# ---------------- random bookings of competing products ----------------
def test_comparison_and_split_match_orders_for_random_bookings(client, world):
    """Orders is checked elsewhere against a separate calculation, minute by minute. Here the other two tools have to find the same free units, the split has to be
    the cheapest one (fill the cheapest plant first), and nothing may be promised after its deadline."""
    import random
    from app.services import optimize as op, recommend as rc
    rnd, seen, C, R, A = random.Random(77), {"booked": 0, "plan": 0, "infeasible": 0}, m.PlantProduct, m.ProductionRecord, m.OrderAllocation
    plants, products, cost = (world.a, world.b), (world.p1, world.p2), {world.a: 10, world.b: 12}
    try:
        with SessionLocal() as db:
            for case in range(int(os.environ.get("BOOKING_CASES", 150))):
                for pl in plants:
                    db.execute(update(m.Plant).where(m.Plant.id == pl).values(registered_capacity_units_per_day=rnd.choice([1500, 2500, 3000, 5000, None])))
                    for pr in products:
                        db.execute(update(C).where(C.plant_id == pl, C.product_id == pr).values(daily_capacity_units=rnd.choice([500, 1000, 2000, 2500])))
                        db.execute(update(R).where(R.dataset_id == world.ds, R.plant_id == pl, R.product_id == pr).values(rejected_qty=rnd.choice([0, 20, 100]), downtime_hours=rnd.choice([0, 2, 5])))
                ids = []
                for _ in range(rnd.randint(0, 4)):
                    o = m.CustomerOrder(dataset_id=world.ds, product_id=rnd.choice(products), destination_id=world.city, quantity=rnd.randint(100, 6000), start_date=MON, status="approved")
                    db.add(o); db.flush(); ids.append(o.id)
                    db.add(A(order_id=o.id, plant_id=rnd.choice(plants), units=o.quantity, production_end=MON + D(rnd.randint(1, 18))))
                db.commit(); seen["booked"] += bool(ids)
                ready = MON + D(rnd.randint(1, 14))
                req = {"dataset_id": world.ds, "product_id": world.p1, "start_date": MON, "deadline": ready}
                free = {o["plant_id"]: o["available_units"] for o in al.allocate(db, {**req, "destination_id": world.city, "quantity": 1, "due_date": ready + D(1)})["options"]}
                rows = {x["plant_id"]: x for x in rc.recommend(db, {**req, "quantity": 1, "_allow_partial": True}, persist=False)["ranking"]}
                for pl, x in rows.items():
                    assert x["max_units_by_deadline"] * x["acceptance_rate"] == pytest.approx(free[pl], abs=1.5), (case, pl)
                room = {pl: int(x["max_units_by_deadline"] + 1e-6) for pl, x in rows.items()}
                qty = max(1, int(sum(room.values()) * rnd.choice([.3, .8, 1.2])))
                r = op.optimize(db, {**req, "quantity": qty, "objective": "cost", "_skip_alternatives": True}, persist=False)
                if qty > sum(x["max_units_by_deadline"] for x in rows.values()):
                    assert r["status"] == "infeasible", case; seen["infeasible"] += 1
                elif qty <= sum(room.values()):
                    first = min(qty, room.get(world.a, 0))
                    assert r["plan"]["total_cost"] == pytest.approx(first * cost[world.a] + (qty - first) * cost[world.b], abs=1), case; seen["plan"] += 1
                    assert r["plan"]["completion"] <= str(ready), case
                db.execute(delete(A).where(A.order_id.in_(ids))); db.execute(delete(m.CustomerOrder).where(m.CustomerOrder.id.in_(ids))); db.commit()
    finally:
        with SessionLocal() as db:
            db.execute(update(m.Plant).where(m.Plant.id.in_(plants)).values(registered_capacity_units_per_day=5000)); db.execute(update(C).where(C.plant_id.in_(plants)).values(daily_capacity_units=2000))
            db.execute(update(R).where(R.dataset_id == world.ds).values(rejected_qty=0, downtime_hours=0)); db.commit()
    assert all(v >= 20 for v in seen.values()), seen
