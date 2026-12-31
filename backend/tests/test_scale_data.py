"""The made-up company for speed tests, and the checks and safety stops of the load test."""
import threading
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta
from random import Random
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select, text

from app import models as m
from app.database import Base
from scripts import load_test as lt
from scripts import scale_data as sd

T = date(2027, 1, 4)
TINY = replace(sd.SIZES["1k"], orders=150, open=30, plants=4, products=8, days=150, detail_days=90, downtime=40, deliveries=40, inspections=40, past=10, run_days=10)


def rows(url):
    e = create_engine(url)
    with e.connect() as c:
        out = {t.name: [tuple(r) for r in c.execute(select(t).order_by(*t.primary_key.columns))] for t in Base.metadata.sorted_tables}
    e.dispose()
    return out


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    d = tmp_path_factory.mktemp("scale"); url = f"sqlite:///{d}/a.db"
    return url, sd.generate(url, TINY, 1, T), d


@pytest.fixture
def db(made):
    """A connection whose changes are thrown away, with what load_test.integrity() needs of an engine."""
    e = create_engine(made[0])
    with e.connect() as c:
        class Same:
            def connect(self): return self
            def __enter__(self): return c
            def __exit__(self, *a): return False
        yield c, lambda: lt.integrity(Same(), datetime(2027, 1, 4, 9))
        c.rollback()
    e.dispose()


def test_the_same_seed_makes_the_same_rows_and_another_seed_does_not(made):
    url, x, d = made
    sd.generate(f"sqlite:///{d}/b.db", TINY, 1, T); sd.generate(f"sqlite:///{d}/c.db", TINY, 2, T)
    a = rows(url)
    assert a == rows(f"sqlite:///{d}/b.db") and a["customer_orders"] != rows(f"sqlite:///{d}/c.db")["customer_orders"]
    assert x["tables"] == {k: len(v) for k, v in a.items()} and x["total_records"] == sum(map(len, a.values())) and x["customer_orders"] == 150


def test_a_database_with_rows_is_refused_and_not_touched(made):
    before = rows(made[0])
    with pytest.raises(SystemExit, match="not empty"):
        sd.generate(made[0], TINY, 1, T)
    assert rows(made[0]) == before


def test_foreign_keys_hold_and_the_data_ends_today(db):
    c, _ = db
    assert c.execute(text("PRAGMA foreign_key_check")).all() == []
    assert c.scalar(select(func.max(m.ProductionRecord.date))) == date(2027, 1, 2)          # the Saturday before that Monday
    for t in Base.metadata.sorted_tables:
        for k in ("created_at", "updated_at", "ts"):
            if k in t.c:
                assert (c.scalar(select(func.max(t.c[k]))) or datetime.min) <= datetime(2027, 1, 3, 18, 30), t.name


def test_orders_are_in_mixed_states_and_nothing_is_booked_twice(db):
    c, check = db
    n = dict(c.execute(select(m.CustomerOrder.status, func.count()).group_by(m.CustomerOrder.status)).all())
    assert set(n) == {"proposed", "approved", "completed", "cancelled", "rejected"} and n["proposed"] + n["approved"] >= 30 and n["completed"] > 70
    assert check() == {"ok": True, "problems": {}, "rules_checked": 12}
    by, ends = {}, Counter()
    for s in c.execute(select(m.ScheduleSlot).order_by(m.ScheduleSlot.line_id, m.ScheduleSlot.starts_at)).all():      # also those of cancelled orders
        assert s.starts_at < s.ends_at and s.starts_at >= by.get(s.line_id, datetime.min) and s.starts_at.weekday() != 6
        by[s.line_id] = s.ends_at; ends[s.order_id] += 1
    stops = c.execute(select(m.LineStop, m.ScheduleSlot).join(m.ScheduleSlot, m.ScheduleSlot.line_id == m.LineStop.line_id).where(m.ScheduleSlot.starts_at < m.LineStop.ends_at, m.ScheduleSlot.ends_at > m.LineStop.starts_at)).all()
    assert ends and not stops


@pytest.mark.parametrize("sql, rule", [
    ("INSERT INTO decisions (title, category, order_id, data_class, status, created_at) SELECT title, category, order_id, data_class, status, created_at FROM decisions WHERE order_id = :o", "order with more than one decision"),
    ("INSERT INTO schedule_slots (order_id, line_id, product_id, starts_at, ends_at, kind, units) SELECT (SELECT max(id) FROM customer_orders WHERE status = 'approved' AND id <> order_id), line_id, product_id, starts_at, ends_at, kind, units FROM schedule_slots WHERE order_id = :o", "two orders on one line at once"),
    ("UPDATE material_reservations SET quantity = 1e9 WHERE order_id = :o", "more material reserved than there is"),
    ("INSERT INTO audit_log (ts, action, detail) SELECT ts, action, detail FROM audit_log WHERE action = 'automation_finished' LIMIT 1", "automation finished more than once"),
    ("UPDATE automation_runs SET finished_at = '2027-01-04 00:00:00' WHERE id = (SELECT min(id) FROM automation_runs WHERE automation = 'promise_check')", "automation ran beside itself"),
    ("DELETE FROM order_approvals WHERE order_id = :o", "approved without an approval"),
    ("INSERT INTO order_allocations (order_id, plant_id, units, production_end) SELECT order_id, plant_id, units, production_end FROM order_allocations WHERE order_id = :o", "plant booked twice for one order")])
def test_the_checker_finds_a_planted_problem(db, sql, rule):
    c, check = db
    o = c.scalar(select(func.max(m.CustomerOrder.id)).where(m.CustomerOrder.status == "approved"))
    assert c.execute(text(sql), {"o": o} if ":o" in sql else {}).rowcount > 0
    assert rule in check()["problems"]


def test_only_a_server_on_this_computer_is_accepted():
    assert lt.local("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"
    for url in ("https://example.com", "http://10.0.0.5:8000", "http://127.0.0.1.example.com", "http://localhost@example.com"):
        with pytest.raises(SystemExit):
            lt.local(url)


def test_it_stops_early_when_most_requests_fail_or_memory_is_short(monkeypatch):
    w = SimpleNamespace(ds=1, plants=[1, 2], products=[1], cities=[1], today=T)
    go = lambda: lt.level("http://127.0.0.1:9", 3, 30, 0, w, [], None, 1, .2, .01)
    x = go()
    assert x["seconds"] < 15 and "half of the requests" in x["stopped_early"] and x["all"]["errors"] + x["all"]["timeouts"] == x["all"]["count"]
    monkeypatch.setattr(lt, "free_memory", lambda: 10 ** 8)
    assert "memory" in go()["stopped_early"]


def test_two_accepted_approvals_of_one_order_are_reported():
    said, r = [], Random(1); r.random = lambda: 0
    p = lt.Person(None, SimpleNamespace(ds=1, products=[1], cities=[1], today=T), r, lambda name, dt, kind: said.append(kind))
    p.ask = lambda name, *a, **k: SimpleNamespace(json=lambda: {"id": 1, "result": {}})
    p.buy()
    assert said == ["BOTH APPROVALS WERE ACCEPTED"]


def test_percentiles_are_real_measurements():
    assert [lt.pct(list(range(1, 101)), q) for q in (.5, .95, .99)] == [50, 95, 99] and lt.pct([7], .99) == 7
