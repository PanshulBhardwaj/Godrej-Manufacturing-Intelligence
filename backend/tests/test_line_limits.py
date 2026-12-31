"""The plant comparison, the split tool and the shutdown simulation keep to the same lines, shifts, people and materials as Orders.

By hand: one line of 100 units an hour, 06:00 to 14:00, is 800 units a day. Monday 3 to Saturday 8 January 2028 is 6 days: 4,800 at each plant, 9,600 together."""
from datetime import timedelta as D

import pytest
from sqlalchemy import update

from app import models as m
from app.database import SessionLocal
from app.services import allocation as al
from app.services import optimize as op
from app.services import recommend as rc
from app.services import scenarios as sn

from .small import MON, Small, freeze

SAT = MON + D(5)


@pytest.fixture(scope="module")
def company(client):
    s = Small(); yield s; s.remove()


@pytest.fixture
def w(company, monkeypatch):
    freeze(monkeypatch); company.clear(); yield company; company.clear()


def ask(w, qty, deadline=SAT, **k):
    return {"dataset_id": w.ds, "product_id": w.p1, "quantity": qty, "start_date": MON, "deadline": deadline, "objective": "cost", **k}


def compare(w, *a, **k):
    with SessionLocal() as db:
        return rc.recommend(db, ask(w, *a, **k), persist=False)


def split(w, *a, **k):
    with SessionLocal() as db:
        return op.optimize(db, ask(w, *a, **k), persist=False)


def test_the_comparison_recommends_only_what_the_lines_can_make(client, w):
    w.lines(client)
    assert compare(w, 4801)["recommended"] is None
    r = compare(w, 4000)["recommended"]
    assert (r["max_units_by_deadline"], r["working_days_needed"], r["expected_completion"], r["meets_deadline"]) == (4800, 5, "2028-01-07", True)
    assert r["effective_daily_output"] == pytest.approx(800)


def test_the_split_is_not_optimal_when_the_lines_cannot_make_it(client, w):
    w.lines(client)
    x = split(w, 10_000)
    assert (x["status"], x["shortfall"], x["earliest_completion"]) == ("infeasible", 400, "2028-01-10")      # 7 days x 1,600
    x = split(w, 9000)
    assert x["status"] == "optimal" and [a["quantity"] for a in x["allocation"]] == [4800, 4200]              # A is cheaper


def test_an_outage_takes_what_the_lines_make_and_not_the_daily_figure(client, w):
    w.lines(client)
    off = [{"plant_id": w.a, "start_date": MON, "end_date": MON + D(1), "remaining_output_pct": 0}]            # 2 x 800 lost: 8,000 left
    assert split(w, 8000, outages=off)["status"] == "optimal"
    assert (x := split(w, 8001, outages=off))["status"] == "infeasible" and x["shortfall"] == 1
    with SessionLocal() as db:
        assert sn.outage_scenario(db, {**ask(w, 8001), "outages": off})["scenario"]["status"] == "infeasible"


def test_material_and_people_limit_both_tools(client, w):
    w.lines(client, people=True, material=2000)                                                                # 0.5 kg a unit: 4,000 units at each plant
    assert compare(w, 4001)["recommended"] is None and compare(w, 4000)["recommended"]
    assert split(w, 8001)["status"] == "infeasible" and split(w, 8000)["status"] == "optimal"
    assert compare(w, 4001, deadline=None)["recommended"] is None                                              # no date helps when nothing more arrives


def test_a_plant_whose_lines_do_not_make_the_product_is_not_offered(client, w):
    w.lines(client)
    r = compare(w, 100, product_id=w.p2)
    assert r["recommended"] is None and all("line" in e["reasons"][0] for e in r["excluded"] if e["plant_id"] in (w.a, w.b))


@pytest.mark.parametrize("second", [False, True])
def test_all_three_tools_have_the_same_free_units(client, w, second):
    w.lines(client, second=second)
    w.approve(client, 3000, due=MON + D(4))
    if second:
        w.approve(client, 1500, due=MON + D(8), product=w.p2)
    for n in (2, 4, 5, 9, 11):
        day = MON + D(n)
        with SessionLocal() as db:
            orders = {o["plant_id"]: o["available_units"] for o in al.allocate(db, w.order(1, due=day + D(1)))["options"]}      # one day on the road
        c = compare(w, 1, deadline=day)
        mine = {r["plant_id"]: r["max_units_by_deadline"] for r in c["ranking"]}
        assert {p: mine.get(p, 0) for p in orders} == pytest.approx(orders), n
        total = sum(orders.values())
        assert split(w, total + 1, deadline=day)["status"] == "infeasible"
        assert split(w, total, deadline=day)["status"] == "optimal"


def test_an_outage_on_a_sunday_counts_where_sunday_is_worked(client, w):
    w.lines(client)
    sunday, off = MON + D(6), [{"plant_id": w.a, "start_date": MON + D(6), "end_date": MON + D(6), "remaining_output_pct": 0}]
    assert split(w, 9600, sunday, outages=off)["status"] == "optimal"                                          # nobody works on Sunday, so nothing is lost
    with SessionLocal() as db:
        db.execute(update(m.WorkShift).values(weekdays="Mon Tue Wed Thu Fri Sat Sun")); db.commit()
    assert split(w, 11_200, sunday)["status"] == "optimal"                                                     # 7 days x 1,600
    assert split(w, 10_400, sunday, outages=off)["status"] == "optimal"
    assert (x := split(w, 11_200, sunday, outages=off))["status"] == "infeasible" and x["shortfall"] == 800
