"""Ask: schedule, materials, blocked orders and verified savings. Answers come from the same calculations as the pages."""
import pytest

from app.services import access as ac

from .small import MON, Small, freeze


@pytest.fixture(scope="module")
def world(client):
    s = Small(); yield s; s.remove()


@pytest.fixture(autouse=True)
def clean(world, monkeypatch):
    freeze(monkeypatch); yield; world.clear()


def ask(client, world, q):
    r = client.post("/api/assistant/ask", json={"question": q, "dataset_id": world.ds, "ai": False})
    assert r.status_code == 200, r.text
    import json
    last = [json.loads(x[6:] if x.startswith("data: ") else x) for x in r.text.splitlines() if x.strip() and not x.startswith("event:")][-1]
    a = last.get("answer") or last
    return a


def test_questions_are_answered_from_the_plan(client, world):
    q = lambda s: ask(client, world, s)["headline"]
    assert "not set up" in q("How much capacity remains in the evening shift?")
    world.lines(client, [world.a], people=True, material=500)
    world.approve(client, 700)
    assert q("How many hours are free on the lines today?").startswith("1 line hours are free")
    assert "8" in q("How much time is free in the Day shift tomorrow?") and "Day shift" in q("How much time is free in the Day shift tomorrow?")
    assert "Every counted material covers" in q("Which raw materials are running short?")
    lot = client.get(f"/api/setup/stock?dataset_id={world.ds}").json()[0]["id"]; client.put(f"/api/setup/stock/{lot}?dataset_id={world.ds}", json={"quantity": 100})
    assert "1 material does not cover" in q("Which raw materials are running short?")
    assert "1 approved order needs attention" in q("Which orders require attention today?")


def test_what_blocks_an_order_and_what_was_really_saved(client, world):
    o = world.propose(client, 500)
    assert "Nothing blocks order" in ask(client, world, f"What is preventing order {o['id']} from being produced?")["headline"]
    for p in (world.a, world.b):
        client.patch(f"/api/master/plants/{p}", json={"status": "Inactive"})
    try:
        a = ask(client, world, f"What is preventing order {o['id']} from being produced?")
        assert "cannot be made as asked" in a["headline"] and any("Small Works A" in r for r in a["table"]["rows"])
    finally:
        for p in (world.a, world.b):
            client.patch(f"/api/master/plants/{p}", json={"status": "Operational"})
    assert "No order" in ask(client, world, "What is preventing order 99999 from being produced?")["headline"] or "no order 99999" in ask(client, world, "What is preventing order 99999 from being produced?")["headline"]
    assert "No saving has been verified" in ask(client, world, "How much money did we actually save last month?")["headline"]
    assert "none can be judged" in ask(client, world, "Which recommendation performed poorly?")["headline"] and MON


def test_the_new_questions_respect_rights():
    p = ac.DEFAULT_POLICY
    me = lambda role, plants=None: ac.build(p, role, "x", "x", plants)
    assert me("Plant Manager", [1]).refuse("line_time") is None and me("Plant Manager", [1]).refuse("order_block") and me("Operations Manager").refuse("verified_savings")
