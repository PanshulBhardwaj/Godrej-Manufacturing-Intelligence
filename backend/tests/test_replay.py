"""Replay of past orders without looking ahead, and savings that only finance can verify."""
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.database import SessionLocal
from app.models import Decision, PastOrder, ProductionRecord
from app.services import replay as rp

from .small import MON, D, Small, freeze

NOW2 = MON + D(1)


@pytest.fixture(scope="module")
def world(client):
    s = Small()
    with SessionLocal() as db:                            # A costs 10 and B 12 until 5 December. After that A costs 15: nobody could know that before
        db.execute(update(ProductionRecord).where(ProductionRecord.dataset_id == s.ds, ProductionRecord.plant_id == s.a, ProductionRecord.date >= MON - D(20)).values(total_cost=30000))
        db.commit()
    yield s; s.remove()


@pytest.fixture(autouse=True)
def clean(world, monkeypatch):
    freeze(monkeypatch); yield; world.clear()


def past(client, world, ref, days_ago, plant, qty=2000, **k):
    return world.add(client, "past-orders", reference=ref, decided_on=str(MON - D(days_ago)), product_id=world.p1, destination_id=world.city, plant_id=plant, quantity=qty, due_date=str(MON - D(days_ago) + D(15)), **k)


def run(client, world, want=201, **k):
    r = client.post("/api/replays", json={"dataset_id": world.ds, "all_orders": True, **k})
    assert r.status_code == want, r.text
    return r.json()


def test_a_better_choice_and_a_worse_one_are_both_shown(client, world):
    past(client, world, "SO-1", 20, world.b)              # on that day A looked cheaper. In truth A then cost 15 and B 12
    r = run(client, world)
    x = r["rows"][0]
    assert x["advised"] == {"Small Works A": 2000} and x["outcome"] == "dearer"
    assert x["actual_cost"]["making"] == pytest.approx(24000) and x["advised_cost"]["making"] == pytest.approx(30000) and x["saving"] == pytest.approx(-6000)
    assert r["summary"]["dearer"] == 1 and r["summary"]["saving"] == pytest.approx(-6000) and r["summary"]["lost"] == pytest.approx(-6000)
    assert x["known_until"] == str(MON - D(21)) and "SIMULATED" in r["limits"][0]


def test_the_advice_never_uses_anything_from_the_day_itself_or_later(client, world):
    past(client, world, "SO-1", 20, world.b); past(client, world, "SO-2", 18, world.b)
    a = run(client, world)
    with SessionLocal() as db:                            # everything that happened later was completely different
        db.execute(update(ProductionRecord).where(ProductionRecord.dataset_id == world.ds, ProductionRecord.date >= MON - D(20)).values(total_cost=ProductionRecord.total_cost * 7, rejected_qty=900))
        db.commit()
    try:
        b = run(client, world)
    finally:
        with SessionLocal() as db:
            for p, c in ((world.a, 30000), (world.b, 24000)):
                db.execute(update(ProductionRecord).where(ProductionRecord.dataset_id == world.ds, ProductionRecord.plant_id == p, ProductionRecord.date >= MON - D(20)).values(total_cost=c, rejected_qty=0))
            db.commit()
    assert a["rows"][0]["advised"] == b["rows"][0]["advised"] and a["rows"][0]["expected_then"] == b["rows"][0]["expected_then"]
    assert a["rows"][0]["advised_cost"] != b["rows"][0]["advised_cost"]
    past(client, world, "SO-3", 15, world.a, 9000)         # a later order changes nothing for the earlier ones
    c = run(client, world)
    assert [x["advised"] for x in c["rows"][:2]] == [x["advised"] for x in a["rows"]]


def test_earlier_advice_takes_up_capacity_for_the_next(client, world):
    for i in range(4):
        world.add(client, "past-orders", reference=f"S{i}", decided_on=str(MON - D(20)), product_id=world.p1, destination_id=world.city, plant_id=world.a, quantity=6000, due_date=str(MON - D(20) + D(8)))
    r = run(client, world)
    used = {}
    for x in r["rows"]:
        for k, v in x["advised"].items():
            used[k] = used.get(k, 0) + v
    assert used["Small Works A"] <= 2000 * 7 and used["Small Works B"] > 0


def test_what_cannot_be_priced_is_left_out_and_said(client, world):
    past(client, world, "OLD", 45, world.b); past(client, world, "OK", 20, world.a, making_cost=29000, freight_cost=2000, delivered_on=str(MON - D(2)))
    r = run(client, world)
    assert [s["reference"] for s in r["skipped"]] == ["OLD"] and "30 days" in r["skipped"][0]["reason"]
    s = r["summary"]
    assert (s["orders"], s["compared"], s["left_out"], s["late"], s["late_known"]) == (2, 1, 1, 1, 1)
    assert s["cost_check"]["orders"] == 1 and s["cost_check"]["bias"] == pytest.approx(32000 / 31000 - 1)


def test_nothing_is_changed_and_each_replay_is_kept(client, world):
    past(client, world, "SO-1", 20, world.b)
    a = run(client, world)
    assert client.get(f"/api/replays/{a['id']}").json()["summary"] == a["summary"] and client.get(f"/api/replays?dataset_id={world.ds}").json()[0]["id"] == a["id"]
    assert client.get(f"/api/orders?dataset_id={world.ds}").json() == []
    assert client.get("/api/replays/999999").status_code == 404


def test_no_orders_or_no_past_is_said_clearly(client, world):
    assert run(client, world, 422)["error"]["code"] == "no_orders"
    assert "past" in world.add(client, "past-orders", want=422, reference="F", decided_on=str(MON), product_id=world.p1, destination_id=world.city, plant_id=world.a, quantity=1)["error"]["message"]


def test_example_orders_only_for_simulated_data(client, world):
    r = client.post(f"/api/replay-example?dataset_id={world.ds}")
    assert r.status_code == 422 or r.json()["added"] > 0
    with SessionLocal() as db:
        assert all(x.is_demo for x in db.scalars(select(PastOrder).where(PastOrder.dataset_id == world.ds)))
        from app.models import Dataset
        db.get(Dataset, world.ds).data_type = "actual"; db.commit()
    try:
        assert client.post(f"/api/replay-example?dataset_id={world.ds}").json()["error"]["code"] == "real_data"
        assert client.post(f"/api/setup-example?dataset_id={world.ds}").json()["error"]["code"] == "real_data"
    finally:
        with SessionLocal() as db:
            db.get(Dataset, world.ds).data_type = "simulated"; db.commit()


# ---------------- savings ----------------
def decision(world, **k):
    with SessionLocal() as db:
        d = Decision(title="Test saving", category="cost", dataset_id=world.ds, data_class="simulated", status="proposed", expected_saving=1000, evidence={}, history=[{"at": "x", "status": "proposed", "by": "Asha", "reason": None}], **k)
        db.add(d); db.commit(); return d.id


GOOD = dict(baseline_cost=10000, actual_cost=9000, adjustments=-200, implementation_cost=2000, period_from=str(MON - D(60)), period_to=str(MON - D(1)), evidence="Cost ledger December, page 4")


def steps(client, world):
    r = client.get(f"/api/roi?dataset_id={world.ds}").json()
    return r, {s["key"]: s["here"] for s in r["steps"]}


def test_a_saving_goes_through_every_step_and_only_finance_makes_it_verified(client, world):
    i = decision(world)
    move = lambda s, **k: client.post(f"/api/decisions/{i}/move", json={"status": s, **k}).status_code
    assert steps(client, world)[1]["identified"] == 1
    assert client.post(f"/api/decisions/{i}/verify", json=GOOD).json()["error"]["code"] == "not_completed"
    assert move("approved") == 200 and steps(client, world)[1]["approved"] == 1
    assert move("in_progress") == 200 and move("completed", actual_saving=900) == 200
    r, s = steps(client, world)
    assert s["recorded"] == 1 and r["verified"]["count"] == 0 and r["verified"]["benefit"] is None and r["reported"]["value"] == 900
    v = client.post(f"/api/decisions/{i}/verify", json=GOOD).json()
    assert (v["benefit"], v["net"]) == (800, -1200)
    r, s = steps(client, world)
    assert s["verified"] == 1 and r["verified"]["net"] == -1200 and r["verified"]["roi"] == pytest.approx(-.6) and r["verified"]["negative"] == 1
    assert [x["count"] for x in r["steps"]] == [1] * 6


def test_a_check_by_finance_needs_evidence_and_a_period_that_ended(client, world):
    i = decision(world)
    for s in ({"status": "approved"}, {"status": "completed", "actual_saving": 1}):
        client.post(f"/api/decisions/{i}/move", json=s)
    bad = lambda **k: client.post(f"/api/decisions/{i}/verify", json={**GOOD, **k}).json()["error"]["code"]
    assert bad(evidence="ok") == "evidence_required" and bad(period_to=str(MON + timedelta(days=5))) == "bad_period" and bad(baseline_cost=-1) == "invalid_request"
    client.post(f"/api/decisions/{i}/verify", json=GOOD); client.post(f"/api/decisions/{i}/verify", json={**GOOD, "actual_cost": 9500})
    with SessionLocal() as db:
        h = db.get(Decision, i).history
        assert len([x for x in h if x["status"] == "verified by finance"]) == 2 and "Before: 800.00" in h[-1]["reason"]
