"""The question engine: wordings nobody wrote a template for, and figures checked against plain SQL written here."""
from datetime import date

import pytest
from sqlalchemy import text

from app.database import SessionLocal
from app.services import analytics as an
from app.services import query as Q
from app.services import strategy as st

NET = "Demo - Five-plant network (Jan-Sep 2026)"
D0, D1 = date(2026, 1, 1), date(2026, 9, 30)


@pytest.fixture(scope="module")
def ds(client):
    for p in client.get("/api/master/plants").json():
        if p["is_demo"] and p["status"] != "Operational":
            client.patch(f"/api/master/plants/{p['id']}", json={"status": "Operational"})
    return next(d["id"] for d in client.get("/api/datasets").json() if d["name"] == NET)


@pytest.fixture(scope="module")
def names(client, ds):
    with SessionLocal() as db:
        return Q.Names.load(db)


def run(ds, names, q, prev=None):
    q = Q.parse(q, names, D0, D1, prev) if isinstance(q, str) else q
    with SessionLocal() as db:
        f = an.Filters(dataset_id=ds)
        r, info, d, a, b = Q.answer(db, q, f, names)
        checks = Q.verify(db, f, q, r, d, a, b)
        return q, r, Q.say(q, r, names, a, b, d, info), checks


def sql(s, **k):
    with SessionLocal() as db:
        return db.execute(text(s), k).all()


@pytest.mark.parametrize("q,op,metrics,group,plants,start", [
    ("What is the reject rate at Baddi in August?", "value", ["reject_rate"], None, 1, date(2026, 8, 1)),
    ("Is downtime getting worse at Guwahati since June?", "trend", ["downtime"], "month", 1, date(2026, 6, 1)),
    ("which brand makes us the most money per unit", "rank", ["contribution_unit"], "product", 0, None),
    ("Compare Malanpur and Baddi on quality and delivery", "compare", ["reject_rate", "on_time"], "plant", 2, None),
    ("which plant missed its production target the most", "rank", ["plan"], "plant", 0, None),
    ("Why is profitability declining?", "why", ["net_contribution"], None, 0, None),
    ("Is malampur cheaper than pondicherry for cinthol?", "compare", ["unit_cost"], "plant", 2, None),
    ("How much did we spend on labour in Q2?", "value", ["labour_cost"], None, 0, date(2026, 4, 1)),
    ("Give me the monthly trend of late orders at Baddi", "trend", ["late_orders"], "month", 1, None),
    ("Which month was our best?", "rank", ["net_contribution"], "month", 0, None),
    ("Which week had the lowest output at Baddi?", "rank", ["output"], "week", 1, None),
    ("Compare August and September profit", "why", ["net_contribution"], None, 0, date(2026, 9, 1)),
    ("Did freight cost fall in Q3?", "why", ["freight"], None, 0, date(2026, 7, 1)),
    ("What percentage of orders are late?", "value", ["late_share"], None, 0, None),
    ("What is the total number of units rejected?", "value", ["rejects"], None, 0, None),
    ("units made per day in september by plant", "rank", ["daily_output"], "plant", 0, date(2026, 9, 1)),
])
def test_new_wordings_are_understood(names, q, op, metrics, group, plants, start):
    x = Q.parse(q, names, D0, D1)
    assert (x.op, x.metrics, len(x.plants), x.start) == (op, metrics, plants, start) and (group is None or x.group == group)


@pytest.mark.parametrize("q,want", [
    ("What if labour and energy both rise by 8%?", [("labour", 8), ("energy", 8)]), ("What if production at Malanpur falls by 15%?", [("output", -15)]), ("Suppose freight doubles", [("freight", 100)]),
    ("What if we cut rejects by half?", [("rejects", -50)]), ("If prices drop 5% while volumes grow 12%", [("price", -5), ("sales", None), ("output", 12)]),
])
def test_changes_are_read(names, q, want):
    got = [(c.item, c.pct) for c in Q.parse(q, names, D0, D1).changes]
    assert got == [w for w in want if w[1] is not None]


def test_two_periods_and_movers_compare_the_right_dates(ds, names):
    q, r, s, _ = run(ds, names, "Compare August and September profit")
    assert (q.start0, q.end) == (date(2026, 8, 1), date(2026, 9, 30)) and "31" in " ".join(s["points"])
    for t in ("Which plant improved most on rejects?", "Which products have rising unit costs?"):
        q, r, s, _ = run(ds, names, t)
        assert q.moving and all(x["change"] == pytest.approx(x["now"] - x["before"]) for x in r["moved"])
    c = Q.parse("What if we raise the price of Cinthol by 3% and labour goes up 5%?", names, D0, D1)
    assert [(x.item, x.pct, len(x.products)) for x in c.changes] == [("price", 3, 1), ("labour", 5, 0)] and not c.products


def test_missing_size_is_asked_and_unknown_words_are_reported(names):
    assert "By how much" in Q.parse("What if costs rise?", names, D0, D1).ask
    assert Q.parse("What is the reject rate on the late shift at Baddi?", names, D0, D1).unknown == ["shift"] or "shift" in Q.parse("What is the reject rate on the late shift at Baddi?", names, D0, D1).unknown
    assert Q.parse("Which plant has the happiest staff?", names, D0, D1).op == "unclear"


def test_figures_match_sql(ds, names):
    _, r, s, _ = run(ds, names, "What is the reject rate at Baddi in August?")
    v = sql("select sum(r.rejected_qty)*1.0/sum(r.produced_qty) from production_records r join plants p on p.id=r.plant_id where r.dataset_id=:d and p.name like 'Baddi%' and r.date between '2026-08-01' and '2026-08-31'", d=ds)[0][0]
    assert r["rows"][0]["reject_rate"] == pytest.approx(float(v)) and f"{float(v) * 100:.2f}%" in s["headline"]
    _, r, _, _ = run(ds, names, "How much did we spend on labour in Q2?")
    assert r["rows"][0]["labour_cost"] == pytest.approx(float(sql("select sum(labor_cost) from production_records where dataset_id=:d and date between '2026-04-01' and '2026-06-30'", d=ds)[0][0]))
    _, r, _, _ = run(ds, names, "Rank plants by cost per unit for Cinthol")
    want = dict(sql("select p.name, sum(r.total_cost)*1.0/sum(r.produced_qty) from production_records r join plants p on p.id=r.plant_id join products x on x.id=r.product_id where r.dataset_id=:d and x.name like 'Cinthol%' group by p.name", d=ds))
    assert {x["name"]: pytest.approx(x["unit_cost"]) for x in r["rows"]} == {k: float(v) for k, v in want.items()}


def test_reasons_add_up_exactly(ds, names):
    for q in ("Why did contribution change?", "Why did cost per unit change at Baddi?", "Why did the reject rate change?"):
        _, r, s, checks = run(ds, names, q)
        assert "The parts add up exactly to the difference" in checks and r["gap"] < 1e-6 * max(1, abs(r["now"]), *(abs(m) for m in r.get("money", [0])))


def test_what_if_is_exact_and_changes_nothing(ds, names):
    before = sql("select count(*), sum(total_cost), sum(produced_qty) from production_records")
    _, r, s, checks = run(ds, names, "What if freight increases by 15%?")
    b, a = r["before"], r["after"]
    assert a["freight"] == pytest.approx(b["freight"] * 1.15) and a["contribution"] == pytest.approx(b["contribution"] - 0.15 * b["freight"])
    assert s["basis"] == "scenario" and "The baseline matches the finance engine" in checks
    with SessionLocal() as db:
        base = st.compare(db, an.Filters(dataset_id=ds), 12)["baseline"]
    assert b["freight"] == pytest.approx(base["freight"], rel=1e-6)           # the same starting point as the network strategy engine
    assert sql("select count(*), sum(total_cost), sum(produced_qty) from production_records") == before
    _, r2, _, _ = run(ds, names, "What if freight increases by 15%?" .replace("15", "0"))
    assert r2["after"] == pytest.approx(r2["before"])


def test_investment_never_promises_a_return(ds, names):
    _, r, s, _ = run(ds, names, "If we invest 50 crore to add 20% capacity at Chengalpattu, what is the payback?")
    x = r["rows"][0]
    assert x["payback"][0][1] == pytest.approx(5e8 / x["gain"]) and s["basis"] == "estimate" and "not a recommendation" in s["missing"][0]


def test_impossible_requests_say_so(ds, names):
    for q, w in (("What if Baddi's production falls 150%?", "not possible"), ("What was profit in 2019?", "no data"), ("What if labour at Guwahati for Cinthol rises 5%?", "does not make")):
        with pytest.raises(an.ApiError) as x:
            run(ds, names, q)
        assert w in x.value.message
