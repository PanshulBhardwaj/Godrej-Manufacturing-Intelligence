"""What-if comparisons: on a copy, with the same calculation, and without touching a single real record."""
import pytest
from sqlalchemy import text

from app.database import SessionLocal

from .small import MON, D, Small, freeze


@pytest.fixture(scope="module")
def world(client):
    s = Small(); yield s; s.remove()


@pytest.fixture(autouse=True)
def clean(world, monkeypatch):
    freeze(monkeypatch); yield; world.clear()


REAL = ("customer_orders", "order_allocations", "order_approvals", "schedule_slots", "material_reservations", "material_lots", "material_incoming", "staff_groups", "line_stops", "calendar_days", "logistics_lanes", "production_lines", "decisions")


def snapshot():
    with SessionLocal() as db:
        return {t: sorted(str(tuple(r)) for r in db.execute(text(f"select * from {t}"))) for t in REAL}


def ask(client, world, *sc, want=201):
    before = snapshot()
    r = client.post("/api/what-if", json={"dataset_id": world.ds, "scenarios": list(sc)})
    assert r.status_code == want, r.text
    assert snapshot() == before, "a what-if changed a real record"
    return r.json()


def sc(name, *cases, **k):
    return {"name": name, "cases": list(cases), **k}


def test_a_plant_that_stops_moves_its_orders_and_costs_what_it_costs(client, world):
    o = world.approve(client, 2000)                       # at A: 2,000 x 10
    other = world.approve(client, 500, product=world.p2)
    r = ask(client, world, sc("A stops", {"type": "plant", "plant_id": world.a, "date_from": str(MON), "date_to": str(MON + D(12))}), sc("B stops", {"type": "plant", "plant_id": world.b}))
    a, b = r["scenarios"]
    row = next(x for x in a["orders"] if x["order_id"] == o["id"])
    assert row["after"]["split"] == {"Small Works B": 2000} and row["state"] == "moved" and row["cost_change"] == pytest.approx(4000)
    assert a["touched"] == 2 and a["cost_change"] == pytest.approx(5000) and other
    assert b["touched"] == 0 and b["cost_change"] == 0 and r["best"] == 1


def test_an_order_that_becomes_late_is_shown_as_late_and_more_time_helps(client, world):
    world.lines(client, [world.a, world.b])
    world.approve(client, 8000, due=MON + D(10))          # 800 a day at each plant
    p = {"type": "plant", "plant_id": world.a, "date_from": str(MON), "date_to": str(MON + D(20))}
    s = ask(client, world, sc("As promised", p), sc("One more week", p, extra_days=7))["scenarios"]
    assert (s[0]["late"], s[1]["late"]) == (1, 1) and s[1]["orders"][0]["after"]["delivery"] == s[0]["orders"][0]["after"]["delivery"]      # late against the promise either way
    x = s[0]["orders"][0]
    assert x["state"] == "late" and x["after"]["delivery"] > str(MON + D(10))


def test_people_material_speed_freight_and_route(client, world):
    world.lines(client, people=True, material=2000)
    world.approve(client, 1600)
    q = lambda *c, **k: ask(client, world, sc("x", *c, **k))["scenarios"][0]
    A = world.a
    assert q({"type": "people", "plant_id": A, "percent": 10})["orders"][0]["after"]["split"] == {"Small Works B": 1600}       # 3 of 4 people cannot run the line
    assert q({"type": "material_lost", "material_id": world.mat, "plant_id": A, "percent": 90})["orders"][0]["after"]["split"]["Small Works B"] > 0
    assert q({"type": "freight", "percent": 50})["cost_change"] == pytest.approx(1000)                                       # two trucks of 1,000
    assert q({"type": "route", "plant_id": A})["orders"][0]["after"]["split"] == {"Small Works B": 1600}
    s = q({"type": "speed", "plant_id": A, "percent": 50})["orders"][0]
    assert s["after"]["split"] == {"Small Works A": 1600} and s["state"] == "later"
    assert q({"type": "transit", "days": 2})["orders"][0]["state"] == "later"
    L = client.get("/api/setup/lines").json()[0]["id"]
    assert q({"type": "line", "line_id": L})["touched"] == 1


def test_an_urgent_order_makes_room_only_when_it_has_to(client, world):
    world.lines(client, [world.a])
    world.approve(client, 800, due=MON + D(20))
    rush = lambda n, days: {"type": "rush_order", "product_id": world.p1, "destination_id": world.city, "quantity": n, "due_date": str(MON + D(days))}
    s = ask(client, world, sc("small", rush(800, 20)))["scenarios"][0]
    assert s["touched"] == 0 and s["orders"][0]["new"] and s["orders"][0]["state"] == "ok"
    for p in ("a",):
        world.add(client, "lines", plant_id=world.b, code="Z", name="Other"); world.add(client, "shifts", plant_id=world.b, name="Z", start="06:00", end="14:00")      # B cannot make it
    s = ask(client, world, sc("tight", rush(800, 1)))["scenarios"][0]
    new, old = s["orders"]
    assert new["new"] and new["state"] == "ok" and new["after"]["delivery"] == str(MON + D(1)) and old["state"] == "later" and p


def test_what_the_set_up_does_not_know_cannot_be_asked(client, world):
    o = {t["key"]: t for t in client.get(f"/api/what-if/options?dataset_id={world.ds}").json()["types"]}
    assert not o["line"]["possible"] and not o["people"]["possible"] and not o["material_late"]["possible"] and o["plant"]["possible"]
    assert ask(client, world, sc("x", {"type": "people", "plant_id": world.a, "percent": 5}), want=422)["error"]["code"] == "no_people"
    assert ask(client, world, sc("x", {"type": "speed", "plant_id": world.a}), want=422)["error"]["code"] == "incomplete"
    assert ask(client, world, sc("x", {"type": "plant", "plant_id": world.a}), sc("X", {"type": "plant", "plant_id": world.a}), want=422)["error"]["code"] == "same_name"


def test_a_plan_can_be_proposed_once_and_approving_it_changes_no_order(client, world):
    o = world.approve(client, 2000)
    r = ask(client, world, sc("A stops", {"type": "plant", "plant_id": world.a}), sc("B stops", {"type": "plant", "plant_id": world.b}))
    d = client.post(f"/api/what-if/{r['id']}/propose", json={"scenario": 0}).json()
    assert "decision_id" in d, d
    d = d["decision_id"]
    assert client.post(f"/api/what-if/{r['id']}/propose", json={"scenario": 0}).json()["error"]["code"] == "already_there"
    assert client.post(f"/api/what-if/{r['id']}/propose", json={"scenario": 1}).json()["error"]["code"] == "nothing_to_do"
    it = next(x for x in client.get(f"/api/approvals?dataset_id={world.ds}").json()["items"] if x["type"] == "decision" and x["id"] == d)
    assert "Small Works B 2,000" in " ".join(it["evidence"])
    same = lambda: client.get(f"/api/orders/{o['id']}").json()["split"]
    old = same()
    assert client.post(f"/api/decisions/{d}/move", json={"status": "approved"}).status_code == 200 and same() == old
    assert client.get(f"/api/what-if/{r['id']}").json()["scenarios"][0]["name"] == "A stops" and len(client.get(f"/api/what-if?dataset_id={world.ds}").json()) >= 1


def test_costs_rejects_demand_and_an_extra_shift(client, world):
    world.lines(client, [world.a], people=True)
    world.add(client, "shifts", plant_id=world.b, name="Z", start="06:00", end="14:00"); world.add(client, "lines", plant_id=world.b, code="Z", name="Other")      # only A can make it
    world.approve(client, 1600)
    q = lambda *c, **k: ask(client, world, sc("x", *c, **k))["scenarios"][0]
    assert q({"type": "cost", "percent": 10})["cost_change"] == pytest.approx(1600)
    assert q({"type": "rejects", "percent": 20})["cost_change"] == pytest.approx(16000 / .8 - 16000)
    d = q({"type": "demand", "percent": 50})
    assert d["units"] == 2400 and d["cost_change"] == pytest.approx(8000 + 1000)              # 800 more units, and a third truck
    slow = {"type": "speed", "plant_id": world.a, "percent": 50}
    one, two = q(slow)["orders"][0], q(slow, {"type": "extra_shift", "plant_id": world.a})
    assert "extra shift 14:00 to 22:00" in " ".join(two["problem"]) and two["orders"][0]["after"]["delivery"] < one["after"]["delivery"]


def test_value_at_risk_and_when_things_are_normal_again(client, world):
    world.approve(client, 2000)
    s = ask(client, world, sc("both", {"type": "speed", "plant_id": world.a, "percent": 95}, {"type": "speed", "plant_id": world.b, "percent": 95}))["scenarios"][0]
    assert s["late"] == 1 and s["at_risk_value"] == pytest.approx(100000) and s["normal_again"] == s["orders"][0]["after"]["delivery"]
