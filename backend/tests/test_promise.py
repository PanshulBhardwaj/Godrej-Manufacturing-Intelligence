"""The promise check: it runs by itself in the engine, finds what no longer fits, and changes nothing."""
import pytest
from sqlalchemy import select

from app.database import SessionLocal
from app.models import AutomationEvent, AutomationRun, CustomerOrder
from app.services import automation as au

from .small import MON, D, Small, freeze


@pytest.fixture(scope="module")
def world(client):
    s = Small(); yield s; s.remove()


@pytest.fixture(autouse=True)
def clean(world, monkeypatch):
    freeze(monkeypatch); yield
    with SessionLocal() as db:
        for r in db.scalars(select(AutomationRun).where(AutomationRun.dataset_id == world.ds)):
            db.delete(r)
        for e in db.scalars(select(AutomationEvent).where(AutomationEvent.dataset_id == world.ds)):
            db.delete(e)
        db.commit()
    world.clear()


def check(client, world):
    r = client.post("/api/automations/promise_check/run", json={"dataset_id": world.ds}).json()
    for _ in range(10):
        au.ENGINE.tick(inline=True)
        x = client.get(f"/api/automation-runs/{r['id']}").json()
        if x["status"] not in ("queued", "running"):
            break
    assert x["status"] == "succeeded", x
    return x


def test_it_finds_broken_promises_changed_proposals_and_low_material(client, world):
    L = world.lines(client, [world.a], people=True, material=700)
    ok = world.approve(client, 1200)
    wait = world.propose(client, 100)
    rep = lambda x: (x.get("result") or {}).get("report") or x["result"]
    r = rep(check(client, world))
    assert r["findings"] == [], r["findings"]
    world.add(client, "stops", line_id=L[world.a], starts_at="2028-01-03 06:00", ends_at="2028-01-05 14:00")
    lot = client.get(f"/api/setup/stock?dataset_id={world.ds}").json()[0]["id"]
    client.put(f"/api/setup/stock/{lot}?dataset_id={world.ds}", json={"quantity": 400})
    world.add(client, "stock-rules", plant_id=world.a, material_id=world.mat, safety_stock=50, reorder_point=500)
    f = {x["key"] for x in rep(check(client, world))["findings"]}
    assert f"time:{ok['id']}:{world.a}" in f and f"material:{ok['id']}:{world.a}" in f and f"waiting:{wait['id']}:impossible" in f and f"mat:{world.a}:{world.mat}" in f
    with SessionLocal() as db:
        assert db.get(CustomerOrder, ok["id"]).status == "approved" and db.get(CustomerOrder, wait["id"]).status == "proposed"


def test_a_changed_set_up_starts_one_check_and_not_one_per_change(client, world):
    world.lines(client, [world.a], people=True)
    with SessionLocal() as db:
        n = db.scalars(select(AutomationEvent).where(AutomationEvent.type == "setup.changed", AutomationEvent.processed_at.is_(None))).all()
        assert len(n) >= 1 and len({e.dataset_id for e in n}) == len(n)


def test_the_people_needed_together_are_added_up(client, world):
    from app.models import ScheduleSlot
    world.lines(client, [world.a], people=True)
    o = world.approve(client, 400)
    with SessionLocal() as db:                            # a second line at the same time, as if it had been approved before the people left
        s = db.scalar(select(ScheduleSlot).where(ScheduleSlot.order_id == o["id"]))
        l2 = world.add(client, "lines", plant_id=world.a, code="L2", name="Line 2")["id"]
        world.add(client, "line-products", line_id=l2, product_id=world.p1, units_per_hour=100)
        db.add(ScheduleSlot(order_id=o["id"], line_id=l2, product_id=world.p1, shift_id=s.shift_id, starts_at=s.starts_at, ends_at=s.ends_at, kind="make", units=1)); db.commit()
    c = client.get(f"/api/schedule/conflicts?dataset_id={world.ds}").json()["conflicts"]
    assert [x["kind"] for x in c] == ["people"] and "needs 8 people" in c[0]["text"] and "has 4" in c[0]["text"] and MON + D(0)
