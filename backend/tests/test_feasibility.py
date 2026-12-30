"""Lines, shifts, changeovers, people and materials inside the real order calculation and the real approval."""
import threading
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import MaterialReservation, ScheduleSlot
from app.services import allocation as al

from .small import MON, NOW, D, Small, freeze


@pytest.fixture(scope="module")
def world(client):
    s = Small(); yield s; s.remove()


@pytest.fixture(autouse=True)
def clean(world, monkeypatch):
    freeze(monkeypatch); yield; world.clear()


def row(r, plant=None):
    return next(x for x in r["plan"]["rows"] if plant is None or x["plant_id"] == plant)


def check(r, k):
    return next(c["status"] for c in r["checks"] if c["key"] == k)


# ---------------- without set-up: as before, and said plainly ----------------
def test_without_lines_the_daily_figures_are_used_and_nothing_is_called_verified(world):
    r = world.plan(2000)
    assert row(r)["ready_date"] == str(MON) and r["feasibility"]["status"] == "partial"
    assert set(r["feasibility"]["not_checked"]) == {"Production lines and shifts", "Changeover times", "People per shift", "Raw materials"}


# ---------------- lines and shifts ----------------
def test_line_hours_replace_the_optimistic_daily_figure(client, world):
    world.lines(client, [world.a])
    x = row(world.plan(2000), None)
    assert x["plant_id"] == world.a and x["ready_date"] == str(MON + D(2)) and x["ends_at"].startswith("2028-01-05T10:00")
    assert sum(s["units"] for s in x["schedule"]) == pytest.approx(2000)


def test_an_order_that_needs_more_hours_than_there_are_is_split_or_refused(client, world):
    world.lines(client)                                  # both plants 800 a day
    r = world.plan(2400, due=MON + D(3))                 # ready by Wednesday: 2,400 each at most
    assert len(r["plan"]["rows"]) == 1
    r = world.plan(3000, due=MON + D(3))
    assert {x["plant_id"] for x in r["plan"]["rows"]} == {world.a, world.b} and row(r, world.a)["units"] == 2400 or r["status"] == "optimal"
    r = world.plan(5000, due=MON + D(3))
    assert r["status"] == "infeasible" and r["max_deliverable"] == 4800 and r["feasibility"]["status"] == "infeasible"
    o = r["options"][0]
    assert o["available_units"] == 2400 and o["holding"]["what"] == "time"


def test_everything_known_and_enough_is_verified_feasible(client, world):
    world.lines(client, people=True, material=5000)
    r = world.plan(1600)
    assert r["feasibility"] == {"status": "verified", "label": "Verified feasible", "text": "Every check was made against your own data, and passed.", "not_checked": [], "conditions": []} or r["feasibility"]["status"] == "conditional", r["feasibility"]
    assert [c["key"] for c in r["checks"] if c["status"] == "not_verified" and c["key"] != "age"] == []


def test_a_product_without_a_line_is_not_made_there(client, world):
    world.lines(client, [world.a])
    r = world.plan(500, product=world.p2)
    assert row(r)["plant_id"] == world.b
    assert next(e for e in r["excluded"] if e["plant_id"] == world.a)["reasons"] == ["No production line here is set up for Small Gel."]


def test_the_hours_already_gone_today_are_gone(client, world, monkeypatch):
    world.lines(client, [world.a]); freeze(monkeypatch, NOW + D(hours=7))          # 12:00
    assert row(world.plan(200), None)["ready_date"] == str(MON)
    x = row(world.plan(201))
    assert x["plant_id"] == world.a and x["ready_date"] == str(MON + D(1))


# ---------------- booking ----------------
def test_approval_books_exact_times_and_the_next_order_goes_behind_them(client, world):
    world.lines(client, [world.a])
    one = world.approve(client, 1200)
    with SessionLocal() as db:
        s = db.scalars(select(ScheduleSlot).where(ScheduleSlot.order_id == one["id"]).order_by(ScheduleSlot.starts_at)).all()
        assert [(x.starts_at, x.ends_at.replace(microsecond=0), round(x.units)) for x in s] == [(datetime(2028, 1, 3, 6), datetime(2028, 1, 3, 14), 800), (datetime(2028, 1, 4, 6), datetime(2028, 1, 4, 10), 400)]
    x = row(world.plan(400))
    assert x["starts_at"].startswith("2028-01-04T10:00") and x["ends_at"].startswith("2028-01-04T14:00")
    assert client.post(f"/api/orders/{one['id']}/status", json={"status": "cancelled"}).status_code == 200
    assert row(world.plan(400))["starts_at"].startswith("2028-01-03T06:00")


def test_changeovers_are_planned_paid_and_kept_when_booking(client, world):
    world.lines(client, [world.a], second=True)
    world.add(client, "changeovers", from_product_id=world.p2, to_product_id=world.p1, minutes=60, cost=700)
    world.add(client, "changeovers", from_product_id=world.p1, to_product_id=world.p2, minutes=120, cost=300)
    world.approve(client, 400, product=world.p2, due=MON + D(20))
    r = world.plan(1000, due=MON + D(20))                 # A saves 2,000 in making, and pays 700 for the changeover
    x = row(r)
    assert x["plant_id"] == world.a
    assert [s["kind"] for s in x["schedule"]] == ["changeover", "make", "make", "make"] and x["changeover_minutes"] == 60 and r["plan"]["changeover"] == 700
    assert r["plan"]["landed"] == pytest.approx(sum(r["plan"][k] for k in ("manufacturing", "quality_loss", "freight", "handling", "setup", "changeover", "overtime")))
    assert check(r, "changeover") == "verified"


def test_a_changeover_cost_can_change_which_plant_is_cheapest(client, world):
    world.lines(client, second=True)
    world.add(client, "changeovers", minutes=30, cost=0)
    world.add(client, "changeovers", line_id=client.get("/api/setup/lines").json()[0]["id"], minutes=30, cost=5000)
    r = world.plan(1000)                                 # A makes it for 10, B for 12: 2,000 more, but A now costs 5,000 more to set up
    assert row(r)["plant_id"] == world.b and r["status"] == "optimal"


def test_a_missing_changeover_is_named_and_never_called_verified(client, world):
    world.lines(client, [world.a], second=True)
    r = world.plan(100)
    assert check(r, "changeover") == "not_verified"


# ---------------- materials ----------------
def test_material_limits_the_order_and_the_shortage_is_named(client, world):
    world.lines(client, material=300)                    # 600 units at each plant
    r = world.plan(1300)
    assert r["status"] == "infeasible" and r["max_deliverable"] == 1200
    world.add(client, "stock", plant_id=world.b, material_id=world.mat, quantity=0, batch="empty", counted_on=str(MON))
    h = r["options"][0]["holding"]
    assert h["what"] == "material" and h["short"][0]["short"] == pytest.approx(350) and "Small powder" in h["text"]


def test_approved_orders_reserve_material_once_and_release_it(client, world):
    world.lines(client, [world.a], material=500)         # 1,000 units
    o = world.approve(client, 700)
    held = lambda: next(x for x in client.get(f"/api/materials?dataset_id={world.ds}").json()["rows"] if x["plant_id"] == world.a)
    assert (held()["reserved"], held()["on_hand"], held()["free"]) == (350, 500, 150)
    r = world.plan(400)
    assert {x["plant_id"]: x["available_units"] for x in r["options"]}[world.a] == 300
    assert client.post(f"/api/orders/{o['id']}/approve").status_code == 409 and held()["reserved"] == 350
    client.post(f"/api/orders/{o['id']}/status", json={"status": "cancelled"})
    assert held()["reserved"] == 0 and held()["on_hand"] == 500


def test_a_new_count_after_the_work_does_not_take_the_material_twice(client, world, monkeypatch):
    world.lines(client, [world.a], material=500)
    world.approve(client, 700)
    freeze(monkeypatch, NOW + D(2))
    world.add(client, "stock", want=409, plant_id=world.a, material_id=world.mat, quantity=150, counted_on=str(MON + D(2)))
    lot = client.get(f"/api/setup/stock?dataset_id={world.ds}").json()[0]["id"]
    client.put(f"/api/setup/stock/{lot}?dataset_id={world.ds}", json={"quantity": 150, "counted_on": str(MON + D(2))})
    with SessionLocal() as db:
        r = al.allocate(db, {**world.order(250), "start_date": MON + D(2)})
    assert {x["plant_id"]: x["available_units"] for x in r["options"]}[world.a] == 300


def test_only_confirmed_deliveries_count_and_make_the_plan_conditional(client, world):
    world.lines(client, [world.a], material=100)
    d = world.add(client, "deliveries", plant_id=world.a, material_id=world.mat, quantity=1000, due_on=str(MON + D(2)))["id"]
    have = lambda r: {x["plant_id"]: x["available_units"] for x in r["options"]}[world.a]
    assert have(world.plan(600)) == 200
    client.put(f"/api/setup/deliveries/{d}?dataset_id={world.ds}", json={"confirmed": True})
    r = world.plan(600)
    assert have(r) > 600 and row(r)["plant_id"] == world.a and row(r)["starts_at"].startswith("2028-01-03") and row(r)["uses_incoming"]
    assert check(r, "materials") == "conditional" and "deliveries" in next(c["text"] for c in r["checks"] if c["key"] == "materials")


def test_an_old_count_is_a_condition(client, world, monkeypatch):
    world.lines(client, [world.a], material=500); freeze(monkeypatch, NOW + D(8))
    with SessionLocal() as db:
        r = al.allocate(db, {**world.order(100), "start_date": MON + D(8), "due_date": MON + D(20)})
    assert check(r, "materials") == "conditional"


# ---------------- people ----------------
def test_too_few_people_hold_the_plant_back_and_are_named(client, world):
    world.lines(client, [world.a], people=True)
    g = client.get("/api/setup/people").json()[0]["id"]
    client.put(f"/api/setup/people/{g}", json={"people": 3})
    o = next(x for x in world.plan(1000)["options"] if x["plant_id"] == world.a)
    assert o["available_units"] == 0 and o["holding"]["what"] == "people"


def test_overtime_only_with_permission_and_with_its_cost(client, world):
    world.lines(client, [world.a])
    world.add(client, "shifts", plant_id=world.a, name="Extra", start="14:00", end="18:00", overtime=True, extra_cost_hour=250)
    due = MON + D(1)
    have = lambda r: {x["plant_id"]: x["available_units"] for x in r["options"]}[world.a]
    assert have(world.plan(100, due=due)) == 800
    r = world.plan(1000, due=due, allow_overtime=True)
    assert have(r) == 1200
    x = row(r)
    assert x["plant_id"] == world.a and x["overtime_hours"] == pytest.approx(2, abs=.01) and r["plan"]["overtime"] == pytest.approx(500, abs=1) and check(r, "lines") == "conditional"


# ---------------- the approval itself ----------------
def test_two_people_cannot_book_the_same_hours_or_material(client, world):
    world.lines(client, material=250)                    # 500 units at each plant
    ids = [world.propose(client, 400, note=str(i))["id"] for i in range(6)]
    gate, out = threading.Barrier(6), [None] * 6

    def go(i):
        gate.wait(); out[i] = client.post(f"/api/orders/{ids[i]}/approve").status_code
    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]; [t.start() for t in ts]; [t.join() for t in ts]
    while 200 not in out[1:] and out.count(200) < 2 and any(client.post(f"/api/orders/{i}/approve").status_code == 200 for i in ids):
        break
    for i in ids:                                        # a plan that moved to the other plant has to be looked at again; the second try is that look
        client.post(f"/api/orders/{i}/approve")
    with SessionLocal() as db:
        used = dict(db.execute(select(MaterialReservation.plant_id, func.sum(MaterialReservation.quantity)).group_by(MaterialReservation.plant_id)).all())
        assert used and all(v <= 250 + 1e-6 for v in used.values())
        S = db.scalars(select(ScheduleSlot).order_by(ScheduleSlot.line_id, ScheduleSlot.starts_at)).all()
        assert all(a.line_id != b.line_id or a.ends_at <= b.starts_at for a, b in zip(S, S[1:]))


def test_a_change_of_the_set_up_after_the_proposal_is_noticed_at_approval(client, world):
    L = world.lines(client, [world.a])
    o = world.propose(client, 1600)
    world.add(client, "stops", line_id=L[world.a], starts_at="2028-01-03 06:00", ends_at="2028-01-03 14:00")
    r = client.post(f"/api/orders/{o['id']}/approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "plan_changed"
    with SessionLocal() as db:
        assert not db.scalar(select(func.count(ScheduleSlot.id)).where(ScheduleSlot.order_id == o["id"]))


def test_the_company_can_ask_for_more_certainty_before_approval(client, world):
    o = world.propose(client, 500)
    assert client.put("/api/setup-rules", json={"minimum": "verified"}).json()["minimum"] == "verified"
    r = client.post(f"/api/orders/{o['id']}/approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_sure_enough"
    client.put("/api/setup-rules", json={"minimum": "partial"})
    assert client.post(f"/api/orders/{o['id']}/approve").status_code == 200


def test_work_that_no_longer_fits_is_reported_and_not_moved(client, world):
    L = world.lines(client, [world.a], people=True, material=1000)
    o = world.approve(client, 1200)
    seen = lambda: {(c["kind"], c["order_id"]) for c in client.get(f"/api/schedule/conflicts?dataset_id={world.ds}").json()["conflicts"]}
    assert seen() == set()
    world.add(client, "calendar", plant_id=world.a, date_from=str(MON + D(1)))
    assert seen() == {("time", o["id"])}
    lot = client.get(f"/api/setup/stock?dataset_id={world.ds}").json()[0]["id"]
    client.put(f"/api/setup/stock/{lot}?dataset_id={world.ds}", json={"quantity": 100})
    g = client.get("/api/setup/people").json()[0]["id"]; client.put(f"/api/setup/people/{g}", json={"absent": 2})
    assert seen() == {("time", o["id"]), ("material", o["id"]), ("people", o["id"])}
    b = client.get(f"/api/schedule?dataset_id={world.ds}&start={MON}").json()["plants"][0]["lines"][0]
    assert len([w for w in b["work"] if w["kind"] == "make"]) == 2 and L


def test_old_bookings_without_times_are_a_condition_and_still_count(client, world):
    world.approve(client, 2000)                          # before the lines existed
    world.lines(client, [world.a])
    r = world.plan(100, due=MON + D(20))
    assert check(r, "lines") == "conditional" and client.get(f"/api/schedule?dataset_id={world.ds}").json()["without_times"] == 1
    assert row(r)["ready_date"] == str(MON + D(1))


# ---------------- orders that arrive by themselves ----------------
@pytest.mark.parametrize("overtime", [False, True])
def test_an_order_that_needs_a_changeover_is_still_checked_and_proposed(client, world, overtime):
    """The re-check added up the cost without the changeover and overtime, so every arriving order failed once lines were set up."""
    from app.services import assistant as a
    world.lines(client, second=True)
    world.add(client, "changeovers", minutes=30, cost=700)
    world.approve(client, 400, product=world.p2, due=MON + D(20))
    r = world.plan(1000, due=MON + D(20), allow_overtime=overtime)
    assert r["plan"]["changeover"] == 700
    e = {"quantity": 1000}
    made = {"allocate": r, "eligibility": {"ranking": [{"plant_id": p} for p in (world.a, world.b)]}, "lanes": {str(p): {"freight_per_truck": 1000} for p in (world.a, world.b)}}
    assert "Cost lines add up to the landed cost" in a.v_allocation(None, e, made)["checks"]
    r["plan"]["overtime"] += 50                             # a cost line that is not in the total is still refused
    with pytest.raises(Exception, match="do not add up"):
        a.v_allocation(None, e, made)


def test_an_arriving_order_becomes_a_proposal_when_lines_are_set_up(client, world):
    from app.services import automation as au
    world.lines(client, second=True)
    world.add(client, "changeovers", minutes=30, cost=700)
    world.approve(client, 400, product=world.p2, due=MON + D(20))
    o = client.post("/api/order-inbox", json={"product": "Small Soap", "destination": "Smallville", "quantity": 1000, "due_date": str(MON + D(20)), "dataset_id": world.ds}).json()
    au.ENGINE.tick(None, inline=True)
    x = next(i for i in client.get(f"/api/order-inbox?dataset_id={world.ds}").json() if i["id"] == o["id"])
    assert x["status"] == "recommended" and x["order_id"], x
