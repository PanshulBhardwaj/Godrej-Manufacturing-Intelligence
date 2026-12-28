"""Remembered answers must never be old, never cross the rights of two people, and never block. And reading must not go back to one query per row."""
import inspect
import threading
import time

import pytest
from sqlalchemy import event

from app import warm
from app.database import SessionLocal, engine
from app.models import AuditLog, Setting
from app.services import quick

pytestmark = pytest.mark.filterwarnings("ignore")


@pytest.fixture(scope="module")
def ds(client):
    return next(d["id"] for d in client.get("/api/datasets").json() if "Five-plant" in d["name"])


def queries(fn):
    n = []
    f = lambda *a: n.append(a[2])
    event.listen(engine, "before_cursor_execute", f)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", f)
    return n


def test_the_second_time_nothing_is_worked_out_again_and_the_answer_is_the_same(client, ds):
    quick.M.changed()
    u = f"/api/root-cause?dataset_id={ds}"
    a = client.get(u); first = len(quick.M.answers)
    n = queries(lambda: client.get(u))
    assert first and client.get(u).json() == a.json() and len(n) <= 4                                         # only the look at who is asking


def test_a_change_of_a_rule_shows_at_once(client, ds):
    old = client.get("/api/settings/weights").json()
    w = old.get("weights", old)
    a = client.get(f"/api/rankings?dataset_id={ds}").json()
    try:
        assert client.put("/api/settings/weights", json={"weights": {**{k: 0 for k in w}, "quality": 100}}).status_code == 200
        b = client.get(f"/api/rankings?dataset_id={ds}").json()
        assert b["weights"]["quality"] == 100 and [p["overall_score"] for p in b["plants"]] != [p["overall_score"] for p in a["plants"]]
    finally:
        client.put("/api/settings/weights", json={"weights": w})
    assert client.get(f"/api/rankings?dataset_id={ds}").json() == a


def test_any_write_to_figures_counts_but_logs_do_not(client):
    v = quick.M.version
    with SessionLocal() as db:
        db.add(AuditLog(action="speed_test", detail={}, actor="test")); db.commit()
    assert quick.M.version == v
    with SessionLocal() as db:
        db.merge(Setting(key="speed_test", value={"a": 1})); db.commit()
    assert quick.M.version > v
    v = quick.M.version
    with engine.begin() as c:                                                                               # also without the ORM
        c.exec_driver_sql("DELETE FROM settings WHERE key = 'speed_test'")
    assert quick.M.version > v


def test_an_answer_made_while_the_data_changed_is_not_kept():
    key = (quick.M.version, "x")
    quick.M.changed(); quick.M.put(key, b"old")
    assert quick.M.get(key) is None and quick.M.get((quick.M.version, "x")) is None


def test_the_same_question_at_the_same_moment_is_worked_out_once():
    quick.M.changed(); done, got = [], []

    def slow(n, db):
        done.append(n); time.sleep(.3)
        return {"n": n}
    ts = [threading.Thread(target=lambda: got.append(quick._answer(slow, {"n": 1}, None, None, None, hot=False))) for _ in range(6)]
    [t.start() for t in ts]; [t.join(10) for t in ts]
    assert len(done) == 1 and got == [b'{"n":1}'] * 6 and not quick.M.busy


def test_a_failure_is_not_kept_and_blocks_nobody():
    n = []

    def bad(db):
        n.append(1)
        raise ValueError("no")
    for _ in range(2):
        with pytest.raises(ValueError):
            quick._answer(bad, {}, None, None, None, hot=False)
    assert len(n) == 2 and not quick.M.busy


def test_people_with_other_rights_never_share_an_answer():
    from app.services.access import Access
    P = frozenset({"production"}); C = P | {"cost"}
    mk = lambda **k: Access(**{"owner": "o", "name": "n", "role": "r", "plants": None, "data": P, "actions": frozenset(), **k})
    base = quick._who(mk())
    assert all(quick._who(mk(**k)) != base for k in ({"plants": (1,)}, {"data": C}, {"actions": frozenset({"x"})}, {"datasets": (1,)}, {"role": "s"}))
    assert quick._who(mk(owner="p", name="m")) == base


def test_what_is_prepared_at_the_start_is_what_the_pages_ask_for(client, ds):
    """Prepares everything as at a start (this once waited for itself), then opens the pages: none of them may need new work."""
    t = threading.Thread(target=lambda: [quick._prepare(*x) for x in warm.first()], daemon=True)
    quick.M.changed(); t.start(); t.join(60)
    assert not t.is_alive() and not quick.M.busy
    newest = client.get("/api/datasets").json()[0]["id"]
    n = len(quick.M.answers)
    assert n > 15
    q = f"dataset_id={newest}"
    for u in (f"simple?{q}&lang=en", f"simple/tile/late?{q}&lang=en", f"simple/page/profit?{q}&lang=en", f"rankings?{q}", f"overview?{q}", f"products/analysis?{q}", f"demand?{q}", f"manpower?{q}", f"sustainability?{q}", f"investments-start?{q}", f"profit/opportunities?{q}", f"root-cause/options?{q}"):
        client.get(f"/api/{u}")
        assert len(quick.M.answers) == n, u


def test_only_endpoints_that_do_not_write_are_remembered():
    from app.routers import analytics, enterprise, insights, ops, rootcause
    found = 0
    for m in (analytics, enterprise, insights, ops, rootcause):
        for f in vars(m).values():
            if inspect.isfunction(f) and getattr(f, "__wrapped__", None) and f.__module__ == m.__name__:
                src = inspect.getsource(inspect.unwrap(f)); found += 1
                assert "db.add" not in src and "commit" not in src and "AuditLog" not in src, f.__name__
    assert found >= 25


def test_no_page_asks_the_database_once_per_row(client, ds):
    q = f"dataset_id={ds}"
    for u, most in ((f"simple/tile/money?{q}", 60), (f"simple/tile/power?{q}", 40), (f"sustainability?{q}", 40), (f"profit/opportunities?{q}", 60), (f"root-cause?{q}", 80), (f"overview?{q}", 30), (f"automations?{q}", 60), ("logistics", 30)):
        quick.M.changed()
        n = queries(lambda: client.get(f"/api/{u}"))
        assert len(n) <= most, (u, len(n))
