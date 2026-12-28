"""The network strategy engine, checked against independent methods."""
import pandas as pd
import pytest

from app.database import SessionLocal
from app.services import analytics as an
from app.services import profit as pf
from app.services import strategy as st

NET = "Demo - Five-plant network (Jan-Sep 2026)"


@pytest.fixture(scope="module")
def f(client):
    for p in client.get("/api/master/plants").json():
        if p["is_demo"] and p["status"] != "Operational":
            client.patch(f"/api/master/plants/{p['id']}", json={"status": "Operational"})
    return an.Filters(dataset_id=next(d["id"] for d in client.get("/api/datasets").json() if d["name"] == NET))


@pytest.fixture(scope="module")
def res(f):
    with SessionLocal() as db:
        return st.compare(db, f)


def test_two_plants_by_hand(monkeypatch):
    # A makes 100 good units at 10, room for 60 more. B makes 100 at 14 and rejects 10%, A rejects none. Product sells at 20.
    t = pd.DataFrame([dict(product_id=1, product="X", plant_id=1, plant="A", good=100.0, made=100.0, rej=0.0, unit=10.0, good_cost=10.0, labour=2.0, energy=1.0, max_made=160.0, fr=0.0, can_gain=True, locked=False),
                      dict(product_id=1, product="X", plant_id=2, plant="B", good=100.0, made=100 / 0.9, rej=0.1, unit=12.6, good_cost=14.0, labour=3.0, energy=1.0, max_made=200.0, fr=0.0, can_gain=True, locked=False)])
    assert st._split(t, {}) == pytest.approx([160, 40])                                   # saves 60 x (14 - 10) = 240
    assert st._split(t, {1: 130.0}) == pytest.approx([130, 70])                           # plant-wide limit binds first
    n, mk, _ = st._run(t, {}, ("rejects",), False, 0.5)
    assert n.rej[1] == pytest.approx(0.05) and mk == pytest.approx(100 * 10 + 100 * 12.6 / 0.95)
    n, mk, _ = st._run(t, {}, ("rejects", "labour"), False, 0.5)                          # labour gap 1.00, half closed = 0.50 a unit
    assert mk == pytest.approx(100 * 10 + 100 * 12.1 / 0.95)
    t.loc[1, "locked"] = True
    assert st._split(t, {}) == pytest.approx([100, 100])


def test_combined_never_double_counts(res):
    s = {x["id"]: x["saving"] for x in res["strategies"]}
    assert s["S5"] < s["S2"] + s["S3"] + s["S4"]                 # overlapping gains
    assert s["S6"] >= max(s.values()) - 1
    assert all(v > 0 for v in s.values())


def test_agrees_with_the_older_engines(res, f):
    with SessionLocal() as db:
        old, fin = pf.opportunities(db, f), pf.summary(db, f)["total"]
    k = res["scale"]
    assert res["baseline"]["making_cost"] / k == pytest.approx(fin["cost"], rel=1e-9)
    assert (res["baseline"]["contribution"] + res["baseline"]["freight"]) / k == pytest.approx(fin["contribution"], rel=1e-6)
    s = {x["id"]: x["saving"] / k for x in res["strategies"]}
    for sid, kind in (("S2", "rejects"), ("S3", "labour"), ("S4", "energy")):
        assert s[sid] == pytest.approx(sum(o["saving"] for o in old["items"] if o["kind"] == kind), rel=0.05)
    assert s["S1"] >= sum(o["saving"] for o in old["items"] if o["kind"] == "shift_volume") - 1      # same optimum, plus moves too small for the old list


def test_checker_catches_tampering(res, f):
    import copy
    with SessionLocal() as db:
        assert len(st.check(db, f, res)) == 4
        for change in (lambda s: s["split"][0].update(units=s["split"][0]["units"] * 1.01), lambda s: s.update(saving=s["saving"] + 1e5), lambda s: s["split"][0].update(units=1e12, made=1e12)):
            bad = copy.deepcopy(res); change(bad["strategies"][0])
            with pytest.raises(an.ApiError):
                st.check(db, f, bad)


def test_horizon_scales_and_is_bounded(f):
    with SessionLocal() as db:
        a, b = st.compare(db, f, 12), st.compare(db, f, 6)
        assert a["strategies"][0]["saving"] == pytest.approx(2 * b["strategies"][0]["saving"])
        with pytest.raises(an.ApiError):
            st.compare(db, f, 0)


def test_rules_answer_the_ceo_question_without_ai(client, f):
    import json
    r = client.post("/api/assistant/ask", json={"question": "How can we increase the overall profitability of our manufacturing network over the next 12 months?", "dataset_id": f.dataset_id})
    a = json.loads(r.text.splitlines()[-1])["answer"]
    assert a["intent"] == "strategy" and len(a["table"]["rows"]) == 6 and a["engine"]["mode"] == "rules" and a["engine"]["reasoning_agents"] == [] and len(a["checks"]) == 4
    assert {t["layer"] for t in a["trace"]} == {"Calculation", "Check"} and all(t["model"] is None for t in a["trace"])
