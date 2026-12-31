"""Tests of the independent audit of 31 December 2026. They try to make the app show an outdated, foreign or wrong figure."""
import random
import sqlite3
import threading
import time

import pytest
from sqlalchemy import func, select, text, update

from app import models as m
from app.database import SessionLocal, engine
from app.services import analytics as an
from app.services import frames, profit, quick
from app.services import recommend as rc

from .small import MON, D, Small, freeze

R = m.ProductionRecord


@pytest.fixture
def w(client, monkeypatch):
    freeze(monkeypatch)
    s = Small()
    yield s
    s.remove()


def outside(sql):
    """Another program (psql, a script, a second server) changes the database. The app's own connections see nothing of it."""
    if engine.dialect.name == "sqlite":
        c = sqlite3.connect(engine.url.database, timeout=30)
    else:
        import psycopg2
        c = psycopg2.connect(host=engine.url.host, port=engine.url.port, user=engine.url.username, dbname=engine.url.database)
    try:
        c.cursor().execute(sql); c.commit()
    finally:
        c.close()


def total(client, ds):
    return client.get(f"/api/overview?dataset_id={ds}").json()["network"]["total_production"]


def test_a_change_by_another_program_shows_after_the_longest_age_of_an_answer(client, w, monkeypatch):
    """docs/PROGRESS.md: 'If another program writes to the database file directly, an answer can be up to 30 minutes old.' Here those 30 minutes are over."""
    a = total(client, w.ds)
    outside(f"update production_records set produced_qty = produced_qty + 1000 where dataset_id = {w.ds}")
    monkeypatch.setattr(quick, "MAX_AGE", -1)
    assert total(client, w.ds) == a + 1000 * 200


def test_a_statement_that_starts_with_with_counts_as_a_change(client, w):
    a = total(client, w.ds)
    with SessionLocal() as db:
        db.execute(text(f"with x as (select 1000 as n) update production_records set produced_qty = produced_qty + (select n from x) where dataset_id = {w.ds}")); db.commit()
    assert total(client, w.ds) == a + 1000 * 200


def test_no_kept_answer_is_made_of_a_table_whose_changes_are_not_noticed(client, w):
    quick.M.changed()
    got = 0
    for p, ops in client.app.openapi()["paths"].items():
        g = ops.get("get")
        if g and "{" not in p and p.startswith("/api/") and not any(x in p for x in ("backup", "export")):
            got += client.get(p, params={"dataset_id": w.ds}).status_code == 200
    bad = {(k[1], t) for k, x in quick.M.answers.items() for t in x.reads & quick.QUIET}
    assert got > 30 and len(quick.M.answers) > 10 and not bad


@pytest.mark.parametrize("what", ["overview", "opportunities", "trends"])
def test_nobody_gets_a_figure_older_than_the_last_finished_change(client, w, what):
    """One writer, eight readers, no pause. Each reader notes the last finished change first; the answer may not be older."""
    done, stop, bad, seen = [0], threading.Event(), [], []
    ask = {"overview": lambda db, f: an.overview(db, f)["network"]["total_production"] / 200, "trends": lambda db, f: sum(x["production"] for x in an.trends(db, f)["network"]) / 200,
           "opportunities": lambda db, f: next((float(o["evidence"][0].split("₹")[1].split(" ")[0]) for o in profit.opportunities(db, f)["items"] if o["kind"] == "shift_volume"), None)}[what]

    def set_to(n):
        with SessionLocal() as db:
            if what == "opportunities":              # both plants make the product at n and n + 100 rupees; the cheaper one is named first
                for p, c in ((w.a, n), (w.b, n + 100)):
                    db.execute(update(R).where(R.dataset_id == w.ds, R.plant_id == p).values(total_cost=2000 * c, capacity_available=5000))
            else:
                db.execute(update(R).where(R.dataset_id == w.ds).values(produced_qty=n))
            db.commit()

    def reader(k):
        r = random.Random(k)
        while not stop.is_set():
            low = done[0]
            try:
                with SessionLocal() as db:
                    if r.random() < .3:
                        db.scalars(select(m.Plant)).all()      # some sessions hold rows from before
                        time.sleep(r.random() * .02)
                    v = ask(db, an.Filters(w.ds))
            except Exception as e:  # noqa: BLE001
                bad.append(repr(e)[:300]); return
            seen.append(v)
            if v is None or v < low - 1e-6:
                bad.append((low, v))
    set_to(1000); done[0] = 1000
    ts = [threading.Thread(target=reader, args=(k,)) for k in range(8)]
    [t.start() for t in ts]
    end, n = time.monotonic() + 6, 1000
    while time.monotonic() < end:
        n += 1; set_to(n); done[0] = n; time.sleep(random.random() * .03)
    stop.set(); [t.join(60) for t in ts]
    assert not any(t.is_alive() for t in ts), "a reader hangs"
    print(what, "changes", n - 1000, "answers", len(seen))
    assert not bad, bad[:5]
    with SessionLocal() as db:
        assert ask(db, an.Filters(w.ds)) == pytest.approx(n)


def test_a_change_that_is_taken_back_leaves_nothing(client, w):
    with SessionLocal() as db:
        f = an.Filters(w.ds); a = an.overview(db, f)["network"]["total_production"]
        db.execute(update(R).where(R.dataset_id == w.ds).values(produced_qty=1)); assert an.overview(db, f)["network"]["total_production"] == 200
        db.rollback(); assert an.overview(db, f)["network"]["total_production"] == a
    assert total(client, w.ds) == a


def test_a_person_limited_to_datasets_leaves_no_empty_figure_for_the_others(client, w):
    """The kept counts have no dataset rights in their key. Every page looks the dataset up first; this shows what happens where one forgets."""
    with SessionLocal() as db:
        quick.M.changed(); want = an.freshness(db, w.ds)
    quick.M.changed()
    with SessionLocal() as db:
        db.info["datasets"] = (w.ds + 1000,)
        an.freshness(db, w.ds)
    with SessionLocal() as db:
        assert an.freshness(db, w.ds) == want


def test_kept_figures_are_not_changed_by_the_pages_that_use_them(client, w):
    quick.M.changed()
    with SessionLocal() as db:
        f = an.Filters(w.ds)
        for _ in range(2):
            an.trends(db, f); an.rankings(db, f); an.overview(db, f); profit.summary(db, f); profit.opportunities(db, f)
        before = {k: repr(v[1]) for k, v in frames.SHARED.results.items()}
        for fn in (an.trends, an.rankings, an.overview, an.product_analysis, profit.summary, profit.opportunities):
            fn(db, f)
        assert {k: repr(v[1]) for k, v in frames.SHARED.results.items() if k in before} == before


def together(n, fn):
    """fn(i) in n threads at the same moment -> the results."""
    out, gate = [None] * n, threading.Barrier(n)

    def one(i):
        gate.wait(); out[i] = fn(i)
    ts = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    [t.start() for t in ts]; [t.join(120) for t in ts]
    return out


def test_eight_approvals_of_one_order_at_once_approve_it_once(client, w):
    o = w.propose(client, 3000)["id"]
    codes = together(8, lambda i: client.post(f"/api/orders/{o}/approve").status_code)
    with SessionLocal() as db:
        n = {t.__tablename__: db.scalar(select(func.count()).select_from(t).where(t.order_id == o)) for t in (m.OrderApproval, m.Decision)}
        units = db.scalar(select(func.sum(m.OrderAllocation.units)).where(m.OrderAllocation.order_id == o))
        log = sum(e.detail.get("id") == o for e in db.scalars(select(m.AuditLog).where(m.AuditLog.action == "order_approved")))
    assert (codes.count(200), n, units, log) == (1, {"order_approvals": 1, "decisions": 1}, 3000, 1), codes


def test_orders_approved_at_once_never_use_more_than_there_is(client, w):
    """Ten working days of 2,000 at two plants less a day on the road: far less than 6 x 9,000."""
    ids = [w.propose(client, 9000)["id"] for _ in range(6)]
    codes = together(6, lambda i: client.post(f"/api/orders/{ids[i]}/approve").status_code)
    with SessionLocal() as db:
        used = dict(db.execute(select(m.OrderAllocation.plant_id, func.sum(m.OrderAllocation.units)).where(m.OrderAllocation.order_id.in_(ids)).group_by(m.OrderAllocation.plant_id)).all())
    assert set(codes) <= {200, 409, 422} and 200 in codes and max(used.values()) <= 2000 * 9, (codes, used)


def test_the_same_file_imported_at_once_is_there_once(client, w):
    body = "Date,Plant,Product,Produced Qty,Rejected Qty\n2027-11-12,Small Works A,Small Soap,777,70\n"
    uid = client.post("/api/uploads", files={"file": ("day.csv", body.encode())}).json()["upload_id"]
    b = {"mapping": {"date": "Date", "plant": "Plant", "product": "Product", "produced_qty": "Produced Qty", "rejected_qty": "Rejected Qty"}, "append_to_dataset_id": w.ds, "dataset_name": "Small works", "data_type": "simulated"}
    codes = together(6, lambda i: client.post(f"/api/uploads/{uid}/import", json=b).status_code)
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(R).where(R.dataset_id == w.ds, R.produced_qty == 777)) == 1, codes
    assert codes.count(200) + codes.count(201) == 1, codes


@pytest.mark.parametrize("down", [1.3, 3.33, 5.55, 7.77])
def test_the_comparison_never_offers_a_whole_unit_more_than_can_be_made(client, w, down):
    with SessionLocal() as db:
        db.execute(update(R).where(R.dataset_id == w.ds).values(downtime_hours=down, rejected_qty=6)); db.commit()
    w.approve(client, 1000, due=MON + D(4))                           # only with approved work, or lines, are good units turned into made ones
    over = []
    for n in range(1, 11):
        with SessionLocal() as db:
            r = rc.recommend(db, {"dataset_id": w.ds, "product_id": w.p1, "quantity": 1, "start_date": MON, "deadline": MON + D(n), "objective": "cost"}, persist=False)
        for x in r["ranking"]:
            with SessionLocal() as db:
                booked = db.scalar(select(func.sum(m.OrderAllocation.units)).where(m.OrderAllocation.plant_id == x["plant_id"])) or 0
            true = 2000 * (1 - down / 20) * rc._wd(MON, MON + D(n)) - booked / (1 - .003)
            if x["max_units_by_deadline"] > max(0, true) + 0.99:
                over.append((n, x["plant"], x["max_units_by_deadline"], round(true, 3)))
    assert not over


def test_money_tables_against_a_plain_calculation_on_untidy_records():
    """line_table: every column worked out again with plain loops."""
    import math

    import numpy as np
    import pandas as pd
    cols = ["produced_qty", "rejected_qty", "total_cost", "labor_cost", "energy_cost", "energy_kwh", "capacity_available", "scheduled_hours", "downtime_hours"]
    for seed in range(40):
        g = np.random.default_rng(seed); n = int(g.integers(1, 250))
        d = pd.DataFrame({"date": pd.Timestamp("2026-01-01") + pd.to_timedelta(g.integers(0, 30, n), unit="D"), "plant_id": g.integers(1, 4, n), "product_id": g.choice([1.0, 2.0, 3.0, np.nan], n)})
        d["plant"], d["product"] = "P" + d.plant_id.astype(str), "Q" + d.product_id.astype(str)
        for c in cols:
            v = np.round(g.uniform(0, 100, n), 2); v[g.random(n) < .1] = 0; v[g.random(n) < g.choice([0, .1, .25, .6])] = np.nan; d[c] = v
        t = profit.line_table(d)
        rows = [r for r in d.to_dict("records") if r["product_id"] == r["product_id"] and r["produced_qty"] > 0 and r["total_cost"] == r["total_cost"]]
        keys = sorted({(r["product_id"], r["plant_id"]) for r in rows})
        assert len(t) == len(keys) and (not keys or list(zip(t.product_id, t.plant_id)) == [(int(a), b) for a, b in keys])
        for i, k in enumerate(keys):
            x = [r for r in rows if (r["product_id"], r["plant_id"]) == k]; have = lambda c: [r for r in x if not math.isnan(r[c])]
            s = lambda y, c: sum(r[c] for r in y)
            per = lambda c, least=.8: s(have(c), c) / s(have(c), "produced_qty") if have(c) and len(have(c)) >= least * len(x) else None
            both = [r for r in have("scheduled_hours") if not math.isnan(r["downtime_hours"])]
            up = 1 - s(both, "downtime_hours") / s(both, "scheduled_hours") if s(both, "scheduled_hours") > 0 else 1
            want = {"made": s(x, "produced_qty"), "cost": s(x, "total_cost"), "rej": per("rejected_qty", 0), "labour": per("labor_cost"), "energy": per("energy_cost"), "kwh": per("energy_kwh"),
                    "max_made": s(x, "capacity_available") * up if len(have("capacity_available")) == len(x) else None, "days": len({r["date"] for r in x})}
            for c, v in want.items():
                got = t[c].iloc[i]
                assert (pd.isna(got) if v is None else math.isclose(got, v, rel_tol=1e-9, abs_tol=1e-9)), (seed, k, c, got, v)


def test_a_plan_never_uses_more_than_a_plant_can_make():
    """The solver alone, with orders at and one above the limit, up to hundreds of millions of units."""
    from app.services import allocation as al
    r = random.Random(5)
    for i in range(150):
        top = r.choice([50, 5_000, 2_000_000, 90_000_000])
        P = [{"plant_id": k, "cap": r.randint(1, top), "good_cost": r.uniform(5, 50), "truck_cost": r.uniform(500, 9000), "rej": r.choice([0, .01, .2]), "landed": 1} for k in range(r.randint(1, 4))]
        total = sum(p["cap"] for p in P)
        for q in {total, max(1, total - 1), r.randint(1, total)}:
            x = al._solve(P, q, r.choice([1, 77, 1000]), 0, 0, "landed")
            assert x is not None and sum(x.values()) == q and all(0 < v <= P[k]["cap"] for k, v in x.items()), (i, q, x)
        assert al._solve(P, total + 1, 100, 0, 0, "landed") is None
