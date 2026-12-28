import json
import time

import pytest
from sqlalchemy.exc import OperationalError

from app.database import SessionLocal
from app.services import assistant as A
from app.services.analytics import ApiError

NET = "Demo - Five-plant network (Jan-Sep 2026)"


@pytest.fixture(scope="module")
def ds(client):
    for p in client.get("/api/master/plants").json():
        if p["is_demo"] and p["status"] != "Operational":
            client.patch(f"/api/master/plants/{p['id']}", json={"status": "Operational"})
    return next(d["id"] for d in client.get("/api/datasets").json() if d["name"] == NET)


def ask(client, ds, q, ctx=None):
    r = client.post("/api/assistant/ask", json={"question": q, "dataset_id": ds, "context": ctx})
    ev = [json.loads(x) for x in r.text.splitlines()]
    assert ev[-1]["type"] == "answer", ev[-1]
    return ev[-1]["answer"], ev


@pytest.mark.parametrize("q,intent,tasks", [
    ("Which plant is best overall?", "ranking", {"ranking", "finance"}),
    ("Why is Malanpur performing better than Baddi?", "compare", {"ranking", "finance"}),
    ("Which plant should manufacture Cinthol?", "product_plant", {"eligibility"}),
    ("Allocate 50,000 units of Cinthol for Mumbai in 45 days", "allocate", {"eligibility", "lanes", "allocate", "validate"}),
    ("Where are we losing the most money?", "opportunities", {"opportunities"}),
    ("Which products have the highest contribution?", "contribution", {"finance", "validate"}),
    ("What if we shift 20% of production from Malanpur to Chengalpattu?", "shift", {"shift"}),
    ("Which plant is more sustainable?", "sustainability", {"topic"}),          # measured readings now exist in the demo data
    ("Where should we invest our next ₹50 crore?", "invest", {"query", "validate"}),
    ("Tell me a joke", "unknown", set()),
])
def test_only_the_needed_agents_run(client, ds, q, intent, tasks):
    a, ev = ask(client, ds, q)
    assert a["intent"] == intent and {e["task"] for e in ev if e["type"] == "step"} == tasks and not a.get("failed")


def test_answer_numbers_come_from_the_engine(client, ds):
    a, _ = ask(client, ds, "Allocate 50,000 units of Cinthol for Mumbai by 2027-03-01")
    c = a["context"]
    r = client.post("/api/allocation/evaluate", json={"dataset_id": ds, "product_id": c["product_id"], "destination_id": c["destination_id"], "quantity": 50000, "due_date": "2027-03-01"}).json()
    assert f"₹{r['plan']['landed_per_unit']:.2f} per unit" in a["headline"] and len(a["checks"]) == 4


def test_follow_up_keeps_context_and_missing_input_is_asked(client, ds):
    a, _ = ask(client, ds, "Allocate 50,000 units of Cinthol for Mumbai")
    b, _ = ask(client, ds, "What about Chennai?", a["context"])
    assert b["intent"] == "allocate" and b["context"]["destination"] == "Chennai" and b["context"]["quantity"] == 50000
    c, _ = ask(client, ds, "Allocate some Cinthol")
    assert set(c["needs_input"]) == {"quantity", "destination_id"}
    d, _ = ask(client, ds, "Which plant should make Cinthol for Delhi?")
    assert d["needs_input"] == ["quantity"] and d["context"]["destination"] == "Delhi"


@pytest.mark.parametrize("t,want", [("make 1.8 lakh cinthol", 180000), ("ship 50k cinthol", 50000), ("order of 2 million cinthol", 2000000), ("deliver 75,500 cinthol by 15 march 2027", 75500), ("shift 20% in 45 days", None)])
def test_quantities(client, t, want):
    with SessionLocal() as db:
        assert A.parse(db, t).get("quantity") == want


def test_a_city_that_is_also_a_plant(client):
    with SessionLocal() as db:
        x, y = A.parse(db, "allocate 60000 good knight to guwahati"), A.parse(db, "why is guwahati worse than malanpur?")
    assert x["destination"] == "Guwahati" and "plants" not in x
    assert y["plants"][0] == "Guwahati Plant" and "destination" not in y


def run(tasks, **k):
    ev = list(A.execute(tasks, {}, **k))
    return {r.task: r for r in ev if isinstance(r, A.AgentResult)}


def test_independent_tasks_run_in_parallel_and_dependants_wait(client):
    log = []
    def slow(n):
        def f(db, e, r):
            log.append(("s", n)); time.sleep(0.3); log.append(("e", n)); return n
        return f
    t0 = time.time()
    r = run([A.Task("a", "x", "", slow("a")), A.Task("b", "x", "", slow("b")), A.Task("c", "x", "", lambda db, e, d: d["a"] + d["b"], ("a", "b"))])
    assert time.time() - t0 < 0.55 and r["c"].data == "ab" and {x for x in log[:2]} == {("s", "a"), ("s", "b")}


def test_failures_retries_and_timeouts(client):
    n = []
    def flaky(db, e, r):
        n.append(1)
        if len(n) == 1:
            raise OperationalError("x", {}, Exception("locked"))
        return "ok"
    def bad(db, e, r): raise ApiError(422, "x", "No capacity data.")
    def crash(db, e, r): raise ZeroDivisionError("secret detail")
    r = run([A.Task("flaky", "x", "", flaky), A.Task("bad", "x", "", bad), A.Task("crash", "x", "", crash), A.Task("dep", "x", "", lambda *a: 1, ("bad",)), A.Task("hang", "x", "", lambda *a: time.sleep(1.2))], timeout=0.8)
    assert (r["flaky"].status, r["flaky"].attempts) == ("ok", 2)
    assert r["bad"].error == "No capacity data." and r["dep"].status == "skipped"
    assert r["crash"].status == "failed" and "secret" not in r["crash"].error
    assert r["hang"].status == "failed" and "too long" in r["hang"].error


def test_validator_rejects_a_tampered_plan(client, ds):
    with SessionLocal() as db:
        e = {**A.parse(db, "Allocate 50,000 units of Cinthol for Mumbai"), "dataset_id": ds}
        r = {"eligibility": A.a_selection(db, e, {}), "lanes": A.a_lanes(db, e, {})}
        r["allocate"] = A.a_allocate(db, e, r)
        assert len(A.v_allocation(db, e, r)["checks"]) == 4
        r["allocate"]["plan"]["rows"][0]["freight"] += 100
        with pytest.raises(ApiError):
            A.v_allocation(db, e, r)
