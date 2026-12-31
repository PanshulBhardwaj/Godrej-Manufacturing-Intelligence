"""Records are read once and shared; an answer is thrown away exactly when something it was made of changes. The figures stay what they were."""
import threading
import time
from datetime import timedelta as D

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import delete, event, func, select, update

from app import models as m
from app.database import SessionLocal, engine
from app.services import analytics as an
from app.services import causes, frames, quick
from app.services import rootcause as rc
from app.services import scoring as sc

pytestmark = pytest.mark.filterwarnings("ignore")
R = m.ProductionRecord


@pytest.fixture(scope="module")
def ds(client):
    return next(d["id"] for d in client.get("/api/datasets").json() if "Five-plant" in d["name"])


def plainly(db, f):
    """The records as they were read before: one SQL statement with every filter in it."""
    q = (select(R.date, R.plant_id, m.Plant.name.label("plant"), R.product_id, m.Product.name.label("product"), m.ProductCategory.name.label("category"), m.ProductCategory.id.label("category_id"), *[getattr(R, c) for c in sc.NUM_COLS])
         .join(m.Plant, m.Plant.id == R.plant_id).outerjoin(m.Product, m.Product.id == R.product_id).outerjoin(m.ProductCategory, m.ProductCategory.id == m.Product.category_id).where(R.dataset_id == f.dataset_id).order_by(R.id))
    for on, c in ((f.plant_ids, R.plant_id.in_(f.plant_ids)), (f.product_id, R.product_id == f.product_id), (f.category_id, m.Product.category_id == f.category_id), (f.upload_id, R.upload_id == f.upload_id), (f.scope is not None, R.plant_id.in_(f.scope or ()))):
        q = q.where(c) if on else q
    d = pd.read_sql(q, db.connection()); d["date"] = pd.to_datetime(d["date"])
    for c in [*sc.NUM_COLS, "product_id", "category_id"]:
        d[c] = pd.to_numeric(d[c], errors="coerce").astype(float)
    for c in f.hide:
        d[c] = float("nan")
    return d


def big_reads(fn):
    n, read, inside = [], frames._read, threading.local()
    f = lambda *a: n.append(a[2]) if "planned_qty" in a[2] and not getattr(inside, "on", False) else None

    def counted(*a):                                   # COPY on PostgreSQL does not pass the event below
        n.append("read"); inside.on = True
        try:
            return read(*a)
        finally:
            inside.on = False
    event.listen(engine, "before_cursor_execute", f); frames._read = counted
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", f); frames._read = read
    return len(n)


def edit(ds, **v):
    with SessionLocal() as db:
        i = db.scalar(select(R.id).where(R.dataset_id == ds).limit(1))
        db.execute(update(R).where(R.id == i).values(**v)); db.commit()


def test_the_records_are_the_same_as_when_sql_does_the_filtering(client, ds):
    with SessionLocal() as db:
        pl, pr = db.scalars(select(m.Plant.id).order_by(m.Plant.id)).all(), db.scalars(select(m.Product.id)).all()
        up = db.scalar(select(m.ProductionRecord.upload_id).where(R.upload_id.is_not(None)).limit(1))
        cat = db.scalar(select(m.Product.category_id).where(m.Product.category_id.is_not(None)).limit(1))
        i = db.scalars(select(R.id).where(R.dataset_id == ds).limit(3)).all()
        db.execute(update(R).where(R.id == i[0]).values(product_id=None, planned_qty=None)); db.commit()             # also with gaps
        for k in ({}, {"plant_ids": pl[:2]}, {"product_id": pr[0]}, {"category_id": cat}, {"upload_id": up or 1}, {"scope": (pl[0],)}, {"scope": ()}, {"hide": ("total_cost", "energy_cost")}, {"plant_ids": pl[1:3], "product_id": pr[1], "scope": (pl[1],)}):
            f = an.Filters(ds, **k)
            b = plainly(db, f)
            pd.testing.assert_frame_equal(an.load_frame(db, f)[0].reset_index(drop=True), b, check_dtype=bool(len(b)), obj=str(k))          # an empty answer has no types in SQL


def test_a_page_reads_the_records_once(client, ds):
    quick.M.changed()
    assert big_reads(lambda: client.get(f"/api/simple/home?dataset_id={ds}")) == 1
    assert big_reads(lambda: client.get(f"/api/profit/opportunities?dataset_id={ds}")) == 0                      # another page uses the same records


def test_changing_what_was_handed_out_changes_nobody_elses_copy(client, ds):
    with SessionLocal() as db:
        a = an.load_frame(db, an.Filters(ds))[0]; was = float(a.produced_qty.sum())
        a["produced_qty"] = 0.0; a.loc[a.index[0], "plant"] = "Elsewhere"; a["late"] = 1
        b = an.load_frame(db, an.Filters(ds))[0]
        assert float(b.produced_qty.sum()) == was and "late" not in b and "Elsewhere" not in set(b.plant)


def test_a_changed_record_a_new_name_and_a_deleted_record_show_at_once(client, ds):
    f, total = an.Filters(ds), lambda: client.get(f"/api/overview?dataset_id={ds}").json()["network"]["total_production"]
    a = total(); edit(ds, produced_qty=5_000_000); b = total()
    assert b > a + 3_000_000
    with SessionLocal() as db:
        p = db.scalars(select(m.Plant)).first(); old = p.name; p.name = "Renamed Works"; db.commit()
        try:
            assert "Renamed Works" in set(an.load_frame(db, f)[0].plant)
        finally:
            p.name = old; db.commit()
        n = len(an.load_frame(db, f)[0]); i = db.scalar(select(R.id).where(R.dataset_id == ds).order_by(R.id.desc()).limit(1))
        db.execute(delete(R).where(R.id == i))
        assert len(an.load_frame(db, f)[0]) == n - 1                                                             # its own change, not saved yet
        with SessionLocal() as other:
            if engine.dialect.name == "postgresql":
                assert len(an.load_frame(other, f)[0]) == n                                                      # nobody else sees it
        db.rollback()
        assert len(an.load_frame(db, f)[0]) == n                                                                 # taken back: nothing of it stays


def test_an_answer_stays_when_something_else_changes_and_goes_when_its_own_does(client, ds):
    ask = lambda u: client.get(f"/api/{u}dataset_id={ds}")
    with SessionLocal() as db:
        q = db.scalar(select(m.ProductEconomics.product_id).limit(1))
    ask("rankings?"); ask("profit/summary?"); kept = lambda name: any(name in k[1] for k in quick.M.answers)
    assert kept(".rankings") and kept(".profit_summary")
    old = SessionLocal().get(m.ProductEconomics, q).net_selling_price
    try:
        assert client.put(f"/api/products/{q}/economics", json={"net_selling_price": float(old or 50) + 7}).status_code == 200
        assert kept(".rankings") and not kept(".profit_summary")                                                 # a price is no part of the ranking
        assert ask("profit/summary?").json() != {} and kept(".profit_summary")
    finally:
        client.put(f"/api/products/{q}/economics", json={"net_selling_price": float(old or 50)})
    edit(ds, rejected_qty=1)
    assert not kept(".rankings") and not kept(".profit_summary")


def test_every_remembered_page_forgets_when_any_table_it_reads_changes(client, ds):
    """Not by a list somebody has to keep: each answer names the tables that were read for it, and none names too few."""
    urls = [f"/api/{u}dataset_id={ds}" for u in ("simple/home?", "overview?", "root-cause?", "profit/opportunities?", "savings?", "demand?", "manpower?", "sustainability?", "logistics?", "schedule?")]
    for u in urls:
        quick.M.changed(); seen = set()
        f = lambda c, cur, sql, *a: seen.update(quick.tables(sql))
        event.listen(engine, "before_cursor_execute", f)
        try:
            client.get(u)
        finally:
            event.remove(engine, "before_cursor_execute", f)
        for x in quick.M.answers.values():
            assert seen - x.reads <= quick.QUIET | {"app_users", "settings"} or not seen, (u, seen - x.reads)


def test_people_asking_together_make_one_read(client, ds):
    quick.M.changed(); got, gate = [], threading.Barrier(6)

    def one():
        gate.wait()
        with SessionLocal() as db:
            got.append(len(an.load_frame(db, an.Filters(ds))[0]))
    ts = [threading.Thread(target=one) for _ in range(6)]
    n = big_reads(lambda: ([t.start() for t in ts], [t.join() for t in ts]))
    assert n == 1 and len(set(got)) == 1 and len(got) == 6


def test_with_several_servers_nothing_is_kept_after_the_request(client, ds, monkeypatch):
    monkeypatch.setenv("WEB_CONCURRENCY", "2"); quick.M.changed()
    assert big_reads(lambda: client.get(f"/api/simple/home?dataset_id={ds}")) == 1                               # once within the request
    assert big_reads(lambda: client.get(f"/api/simple/home?dataset_id={ds}")) == 1                               # and again for the next


def test_old_records_leave_when_there_are_too_many(client, ds, monkeypatch):
    monkeypatch.setattr(frames, "MAX_BYTES", 1)
    with SessionLocal() as db:
        for i in db.scalars(select(m.Dataset.id)).all():
            an.load_frame(db, an.Filters(i))
    assert len(frames.SHARED.kept) == 1


def test_a_date_range_and_the_same_question_twice_give_one_result(client, ds):
    with SessionLocal() as db:
        last = db.scalar(select(func.max(R.date)).where(R.dataset_id == ds)); f = an.Filters(ds, date_from=last - D(60), date_to=last)
        assert an.rankings(db, f) == an.rankings(db, f)
        a = an.rankings(db, f); a["plants"][0]["kpis"]["records"] = -1
        assert an.rankings(db, f)["plants"][0]["kpis"]["records"] != -1


# ---------------- the quicker sums against the plain ones ----------------
def messy(seed):
    """Records with gaps, zeros, lone weeks and products that only one plant makes."""
    r = np.random.default_rng(seed); n = 900
    d = pd.DataFrame({"date": pd.Timestamp("2025-01-01") + pd.to_timedelta(r.integers(0, 140, n), unit="D"), "plant_id": r.integers(1, 5, n), "product_id": r.integers(1, 7, n).astype(float)})
    d["plant"], d["product"] = "Plant " + d.plant_id.astype(str), "Product " + d.product_id.astype(int).astype(str)
    for c, top in (("downtime_hours", 5), ("scheduled_hours", 20), ("orders_completed", 6), ("late", 3), ("rejected_qty", 40), ("produced_qty", 900), ("capacity_available", 1000), ("maintenance_downtime_hours", 2)):
        v = np.round(r.uniform(0, top, n), 1); v[r.random(n) < .15] = 0; v[r.random(n) < .2] = np.nan; d[c] = v
    d.loc[r.random(n) < .1, "product_id"] = np.nan; d.loc[d.plant_id == 4, "maintenance_downtime_hours"] = np.nan; d.loc[d.plant_id == 3, "scheduled_hours"] = 0
    d.loc[d.product_id == 6, "plant_id"] = 1
    return d


@pytest.mark.parametrize("seed", range(6))
def test_the_quick_sums_equal_the_plain_ones(seed):
    d = messy(seed)
    r = []
    for (pl, k), g in d.assign(w=d.date.dt.to_period("W").astype(str)).groupby(["plant_id", "w"]):
        if g.date.nunique() >= 4:
            cap, s = g[g.capacity_available.notna()], float(g.scheduled_hours.sum())
            mt = float(g.maintenance_downtime_hours.sum()) if g.maintenance_downtime_hours.notna().any() else np.nan
            r.append({"plant_id": pl, "w": k, **{x: rc.rate(g, x)[2] for x in rc.DOMAINS}, "use": float(cap.produced_qty.sum() / cap.capacity_available.sum()) if len(cap) and cap.capacity_available.sum() else np.nan,
                      "maint": mt / s if s else np.nan, "stops": (float(g.downtime_hours.sum()) - mt) / s if s else np.nan})
    t = pd.DataFrame(r); c = [x for x in t.columns if x not in ("plant_id", "w")]
    t[c] = t[c].astype(float); t[c] = t[c] - t.groupby("plant_id")[c].transform("mean")
    pd.testing.assert_frame_equal(causes._weekly(d), t, check_dtype=False)
    for dom in rc.DOMAINS:
        plain = [{"month": k, "rate": v[2], "amount": v[0]} for k, g in d.groupby(d.date.dt.strftime("%Y-%m")) if (v := rc.rate(g, dom))[2] is not None]
        assert [x["month"] for x in rc.monthly(d, dom)] == [x["month"] for x in plain] and [x["rate"] for x in rc.monthly(d, dom)] == pytest.approx([x["rate"] for x in plain])
        a, b = rc.AGG[dom]; z, mix = d[d[a].notna() & d[b].notna() & d.product_id.notna()], rc.mix(d, dom)
        for i in range(1, 6):
            own, rest = (v.groupby("product_id")[[a, b]].sum() for v in (z[z.plant_id == i], z[z.plant_id != i]))
            use = [k for k in own.index if own[b][k] > 0 and k in rest.index and rest[b][k] > 0]
            want = sum(own[b][k] * rest[a][k] / rest[b][k] for k in use) / sum(own[b][k] for k in use) if use else None
            assert rc.same_products(mix, i) == (None if want is None else pytest.approx(want))


def test_a_caller_cannot_change_the_kept_figures(ds):
    from app.database import SessionLocal
    with SessionLocal() as db:
        f = an.Filters(ds)
        full, d = an.load_frame(db, f)
        _, a = an._figures(db, d, f, full, full)
        pid = next(iter(a)); want = a[pid][1]["records"]
        a[pid][1]["records"] = -1
        assert an._figures(db, d, f, full, full)[1][pid][1]["records"] == want


@pytest.mark.parametrize("step", ["day", "week", "month", "quarter", "year"])
def test_the_periods_of_a_trend_start_on_the_right_day(ds, step):
    from app.database import SessionLocal
    with SessionLocal() as db:
        full, _ = an.load_frame(db, an.Filters(ds))
        want = sorted(full.date.dt.to_period(an.FREQ[step]).dt.start_time.dt.strftime("%Y-%m-%d").unique())
        assert an.trends(db, an.Filters(ds), step)["periods"] == want


def test_figures_of_records_read_before_a_change_are_not_kept_as_new(client, ds):
    f = an.Filters(ds)
    with SessionLocal() as db:
        full, d = an.load_frame(db, f)
        edit(ds, produced_qty=7_000_000)                                        # somebody else saves between reading and working out
        an._figures(db, d, f, full, full)
    with SessionLocal() as db:
        full, d = an.load_frame(db, f)
        kept = an._figures(db, d, f, full, full)[1]
        assert kept == an._plant_kpis(full, sc.reference_costs(full))


def test_figures_of_a_change_that_is_taken_back_are_not_kept(client, ds):
    f = an.Filters(ds)
    with SessionLocal() as db:
        db.execute(update(R).where(R.dataset_id == ds).values(produced_qty=1)); quick.M.changed()
        full, d = an.load_frame(db, f); db.rollback()
        an._figures(db, d, f, full, full)
        full, _ = an.load_frame(db, f)
        assert an._figures(db, d, f, full, full)[1] == an._plant_kpis(full, sc.reference_costs(full))


def test_a_figure_asked_for_by_several_at_once_is_worked_out_once(client, ds):
    quick.M.changed(); times, out, gate = [], [], threading.Barrier(5)

    def one():
        with SessionLocal() as db:
            gate.wait(); out.append(frames.keep(db, ds, an.Filters(ds), "slow", lambda: (times.append(1), time.sleep(.2), "done")[2]))
    ts = [threading.Thread(target=one) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert out == ["done"] * 5 and len(times) == 1
    with SessionLocal() as db, pytest.raises(ZeroDivisionError):              # a failure frees the way for the next one
        frames.keep(db, ds, an.Filters(ds), "broken", lambda: 1 / 0)
    with SessionLocal() as db:
        assert frames.keep(db, ds, an.Filters(ds), "broken", lambda: 5) == 5


def test_a_shared_result_follows_its_tables_and_belongs_to_the_asker(client, ds):
    from app.services import profit
    f, allow = an.Filters(ds), lambda s, v: s.execute(update(m.PlantProduct).values(is_compatible=v))
    with SessionLocal() as db:
        old = dict(db.execute(select(m.PlantProduct.id, m.PlantProduct.is_compatible)).all())
        quick.M.changed(); good = profit.opportunities(db, f)["items"]; assert good and len(quick.M.shared) >= 1
        profit.opportunities(db, f)["items"].clear()
        assert profit.opportunities(db, f)["items"] == good                                          # one asker emptied his own copy only
        assert profit.opportunities(db, an.Filters(ds, hide=("total_cost",)))["items"] == []         # other rights, another result
        allow(db, False); mine = profit.opportunities(db, f)["items"]; db.rollback()
        assert mine != good and profit.opportunities(db, f)["items"] == good                         # its own unsaved change is seen, but not kept
    try:
        with SessionLocal() as db:
            held = db.scalars(select(m.PlantProduct)).all()                                          # this session already holds the old rows
            with SessionLocal() as other:
                allow(other, False); other.commit()
            profit.opportunities(db, f); assert held
        with SessionLocal() as db:
            assert profit.opportunities(db, f)["items"] == mine                                      # so what it worked out was not kept as new
    finally:
        with SessionLocal() as db:
            for i, v in old.items():
                db.execute(update(m.PlantProduct).where(m.PlantProduct.id == i).values(is_compatible=v))
            db.commit()


def test_a_shared_result_knows_every_table_it_was_made_of(client, ds):
    from app.services import profit
    f = an.Filters(ds)
    quick.M.changed(); quick.M.shared.clear()
    with SessionLocal() as db:
        profit.opportunities(db, f)
    (_, reads, _), = [x for k, x in quick.M.shared.items() if k[1] == "opportunities"]
    assert reads >= {"production_records", "products", "plants", "plant_products", "customer_orders"}


def test_several_server_processes_are_noticed_from_the_command_too(monkeypatch):
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    for argv, on in ((["uvicorn", "app.main:app", "--reload"], True), (["uvicorn", "app.main:app", "--workers", "1"], True), (["uvicorn", "app.main:app", "--workers", "2"], False), (["uvicorn", "--workers=4", "app.main:app"], False)):
        monkeypatch.setattr("sys.argv", argv)
        assert quick.M.on() is on, argv
