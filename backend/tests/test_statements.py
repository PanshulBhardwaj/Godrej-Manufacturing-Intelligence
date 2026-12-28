"""What the screens state must be true: ages, dates, periods, solver results, checks, CO2 and acceptance (audit P1 and P2)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from app.database import SessionLocal
from app.models import CustomerOrder, Decision
from app.services import allocation as al
from app.services import bizcal, demand, plain, savings, solver
from app.services import analytics as an
from app.services import optimize as op

from .test_approval_safety import NET, S, clock, only_my_orders, order, ref  # noqa: F401


def ev(client, ref, qty=50_000, product="CINTHOL-ORG", city="Mumbai", **kw):
    r = client.post("/api/allocation/evaluate", json={"dataset_id": ref["ds"], "product_id": ref["P"][product], "destination_id": ref["D"][city], "quantity": qty, "start_date": S, "due_date": "2027-03-01", **kw})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------- P1-1, P3-2: stock ----------------
def test_an_old_stock_count_is_never_shown_as_stock_today(client, ref, clock):
    clock(2026, 12, 28, 6)
    with SessionLocal() as db:
        s = demand.stock(db, ref["ds"])
        t = plain.tile(db, an.Filters(dataset_id=ref["ds"]), "stock")
    assert s["count_age_days"] == 89 and s["count_state"] == "stale"
    low = [i for i in s["items"] if i["status"] == "urgent"]
    assert low and all(i["forecast"] == "past" for i in low if i["runs_out"] < "2026-12-28")
    words = " ".join(str(t[k]) for k in ("big", "text", "more"))
    assert "days left" not in words and "30 September 2026" in words and "count" in words.lower()
    assert s["items"][0]["counted"] == "2026-09-30" and s["items"][0]["runs_out"] in words or "October 2026" in words


def test_a_fresh_count_gives_a_run_out_date_and_not_a_rounded_countdown(client, ref, clock):
    clock(2026, 10, 1, 6)
    with SessionLocal() as db:
        t = plain.tile(db, an.Filters(dataset_id=ref["ds"]), "stock")
        s = demand.stock(db, ref["ds"])
    first = min((i for i in s["items"] if i["status"] == "urgent"), key=lambda i: i["days_cover"])
    assert first["forecast"] == "ahead" and t["alert"]
    assert first["item"] in t["text"] and plain.long_day(first["runs_out"], "en") in t["text"] and "days left" not in t["text"]


# ---------------- P1-2, P1-5: age and checks at the point of decision ----------------
def test_every_plan_says_how_old_its_data_is_and_what_was_not_checked(client, ref, clock):
    clock(2026, 12, 28, 6)
    r = ev(client, ref)
    assert r["freshness"]["days_old"] == 89 and r["freshness"]["state"] == "stale"
    assert any("89 days ago" in i for i in r["confidence"]["issues"])
    assert "Raw material availability has not been verified." in r["assumptions"]
    assert not any("no inventory data" in a.lower() for a in r["assumptions"])
    m = next(c for c in r["checks"] if c["key"] == "materials")
    assert m["status"] == "not_verified" and "30 September 2026" in m["text"]
    a = client.get("/api/approvals", params={"dataset_id": ref["ds"]}).json()
    o = order(client, ref, 40_000)
    i = next(x for x in client.get("/api/approvals", params={"dataset_id": ref["ds"]}).json()["items"] if x["type"] == "order" and x["id"] == o["id"])
    assert i["freshness"]["days_old"] == 89 and i["plan_key"] == o["result"]["plan_key"] and i["checks"] and a["dataset"]


def test_profit_does_not_claim_that_no_stock_or_supplier_data_exists(client, ref):
    r = client.get("/api/profit/opportunities", params={"dataset_id": ref["ds"]}).json()
    assert not any("not loaded" in m and "nventory" in m for m in r["missing"])


# ---------------- P1-3: changed plans ----------------
def test_a_later_delivery_is_shown_and_never_approved_silently(client, ref):
    a = order(client, ref, 300_000, "CINTHOL-ORG", "Mumbai")
    first = client.post(f"/api/orders/{a['id']}/approve", json={"plan_key": a["result"]["plan_key"]})
    assert first.status_code == 200
    b, c = (order(client, ref, 300_000, "CINTHOL-ORG", "Mumbai", separate=True) for _ in range(2))
    assert client.post(f"/api/orders/{b['id']}/approve").status_code == 200
    r = client.post(f"/api/orders/{c['id']}/approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "plan_changed"
    d = {x["what"]: x for x in r.json()["error"]["details"]["changes"]}
    assert "Production ready" in d and d["Production ready"]["before"] != d["Production ready"]["after"]
    now = client.get(f"/api/orders/{c['id']}").json()
    assert now["status"] == "proposed" and now["result"]["before"]["plan"] == c["result"]["plan"]
    assert client.post(f"/api/orders/{c['id']}/approve", json={"plan_key": c["result"]["plan_key"]}).status_code == 409      # still looking at the old plan
    assert client.post(f"/api/orders/{c['id']}/approve", json={"plan_key": now["result"]["plan_key"]}).status_code == 200


def test_new_freight_and_a_closed_plant_need_a_new_review(client, ref):
    o = order(client, ref, 50_000, "CINTHOL-ORG", "Mumbai")
    pid = o["result"]["plan"]["rows"][0]["plant_id"]
    client.patch(f"/api/master/plants/{pid}", json={"status": "Maintenance"})
    try:
        r = client.post(f"/api/orders/{o['id']}/approve").json()["error"]
        w = {c["what"] for c in r["details"]["changes"]}
        assert r["code"] == "plan_changed" and {"Allocation", "Total delivered cost", "Plants that cannot take it"} <= w
    finally:
        client.patch(f"/api/master/plants/{pid}", json={"status": "Operational"})


# ---------------- P1-4: solver outcomes ----------------
@pytest.mark.parametrize("code,kind", [("NOT_SOLVED", "time_limit"), ("UNBOUNDED", "unbounded"), ("MODEL_INVALID", "invalid_model"), ("ABNORMAL", "technical")])
def test_a_solver_that_stops_never_says_the_order_is_impossible(client, ref, monkeypatch, code, kind):
    class Fake:
        def Solve(self, *a): return getattr(solver.S, code)
    with pytest.raises(solver.NoAnswer) as e:
        solver.outcome(Fake())
    assert e.value.kind == kind

    def stop(*a, **k):
        raise e.value
    monkeypatch.setattr(al, "outcome", stop); monkeypatch.setattr(op, "outcome", stop)
    r = ev(client, ref, qty=51_000)
    assert r["status"] == "not_solved" and r["solver"]["status"] == kind and "does not mean" in r["message"] and r.get("shortfall") is None
    x = client.post("/api/orders", json={"dataset_id": ref["ds"], "product_id": ref["P"]["CINTHOL-ORG"], "destination_id": ref["D"]["Mumbai"], "quantity": 51_000, "start_date": S})
    assert x.status_code == 503 and x.json()["error"]["code"] == "not_solved"
    r = client.post("/api/optimizations", json={"dataset_id": ref["ds"], "product_id": ref["P"]["CINTHOL-ORG"], "quantity": 51_000, "start_date": S}).json()
    assert r["status"] == "not_solved" and "does not mean" in r["message"]


def test_a_plan_that_is_not_proven_best_says_so(client, ref, monkeypatch):
    real = solver.outcome
    monkeypatch.setattr(al, "outcome", lambda s: False if real(s) else None)
    r = ev(client, ref, qty=52_000)
    assert r["status"] == "feasible" and r["plan"] and "before proving" in r["solver"]["text"] and any("cheaper plan may exist" in i for i in r["confidence"]["issues"])


def test_proven_impossible_and_proven_best_are_told_apart(client, ref):
    assert ev(client, ref)["solver"]["status"] == "optimal"
    r = ev(client, ref, 900_000_000)
    assert r["status"] == "infeasible" and r["solver"]["status"] == "infeasible" and r["shortfall"] > 0


# ---------------- P1-6: CO2 ----------------
def test_co2_does_not_depend_on_the_price_of_a_truck(client, ref):
    def plans():
        return {p["key"]: p["co2_kg"] for p in client.post("/api/maximise", params={"dataset_id": ref["ds"]}, json={}).json()["plans"]}
    a = plans()
    try:
        client.put("/api/logistics/public-rates", json={"on": False}); b = plans()
        client.put("/api/logistics/assumptions", json={"rate_per_truck_km": 110}); c = plans()
    finally:
        client.put("/api/logistics/assumptions", json={"rate_per_truck_km": 55}); client.put("/api/logistics/public-rates", json={"on": True})
    assert a["today"] and a["today"] == pytest.approx(b["today"], rel=1e-9) == pytest.approx(c["today"], rel=1e-9)


# ---------------- P2-6: acceptance ----------------
def test_expected_acceptance_is_good_units_divided_by_units_made(client, ref):
    r = ev(client, ref, 3_000_000, "GNO1-SANDAL", "Delhi")
    rows = r["plan"]["rows"]
    assert len(rows) > 1
    acc = {o["plant_id"]: o["acceptance"] for o in r["options"]}
    made = sum(x["units"] / acc[x["plant_id"]] for x in rows)
    assert r["plan"]["expected_acceptance"] == pytest.approx(3_000_000 / made, abs=1e-12)
    assert sum(x["expected_rejects"] for x in rows) == pytest.approx(made - 3_000_000, rel=1e-9)
    q = ev(client, ref, 3_000_000, "GNO1-SANDAL", "Delhi", objective="quality")["plan"]
    assert sum(x["expected_rejects"] for x in q["rows"]) <= sum(x["expected_rejects"] for x in rows) + 1


# ---------------- P2-4, P1-8: periods ----------------
@pytest.mark.parametrize("period,text,days", [("2026-07-02 to 2026-09-30", "2 July 2026 to 30 September 2026", 91), ("2026-09", "September 2026", 30), ("a year, estimate", "a year, estimate", 365), (None, None, None), ("2026-09-30", "30 September 2026", 1), ("2026-Q3", "2026-Q3", None), ("rubbish to rubbish", "rubbish to rubbish", None)])
def test_every_kind_of_period_can_be_read(period, text, days):
    assert savings.period_text(period) == text and savings.period_days(period) == days


def test_savings_are_compared_a_year_and_the_stages_are_kept_apart(client, ref):
    d = lambda **k: Decision(title="x", status="proposed", **{"category": "labour", "evidence": {}, **k})
    q = savings.view(d(expected_saving=910_000, evidence={"period": "2026-07-02 to 2026-09-30"}))
    assert q["per_year"] == pytest.approx(3_650_000) and "91 days" in q["basis"]
    assert savings.view(d(expected_saving=120_000, category="procurement"))["per_year"] == 120_000
    one = savings.view(d(expected_saving=500, category="order_allocation"))
    assert one["per_year"] is None and "once" in one["basis"].lower()
    assert savings.view(d(expected_saving=500))["per_year"] is None
    s = client.get("/api/savings", params={"dataset_id": ref["ds"]}).json()
    assert [x["key"] for x in s["stages"]] == ["identified", "estimated", "approved", "realised"]
    assert s["stages"][3]["value"] is None or isinstance(s["stages"][3]["value"], float)
    t = client.get("/api/simple/tile/money", params={"dataset_id": ref["ds"]}).json()
    assert "a year" in t["text"] and 0 < t["value"] <= s["stages"][0]["value"] + 1


def test_cost_is_a_percentage_and_not_an_amount(client, ref):
    r = client.get("/api/simple", params={"dataset_id": ref["ds"]}).json()
    text = " ".join(a.get("text") or "" for p in r["plants"] for a in p["areas"] if a["area"] == "cost")
    assert "₹" not in text and "above" in text and "usual level" in text


# ---------------- P2-10: duplicates ----------------
def test_the_same_open_proposal_is_reported_before_a_second_one_is_made(client, ref):
    a = order(client, ref, 41_000, separate=False)
    r = order(client, ref, 41_000, code=409, separate=False)["error"]
    assert r["code"] == "duplicate_proposal" and r["details"]["existing"][0]["id"] == a["id"]
    assert ev(client, ref, 41_000, "AER-SPRAY", "Delhi", due_date="2027-02-01")["same_orders"][0]["id"] == a["id"]
    b = order(client, ref, 41_000, separate=True, note="Second customer")
    assert b["id"] != a["id"]
    order(client, ref, 41_001, separate=False)                                       # another quantity is another order


# ---------------- P1-7, P2-8: production settings ----------------
def test_production_and_pilot_need_sign_in_and_never_load_demo_data(monkeypatch):
    from app.config import Settings
    for env in ("production", "pilot"):
        s = Settings(_env_file=None, environment=env, database_url="sqlite:///x.db")
        assert s.production and s.demo_data is False
        assert Settings(_env_file=None, environment=env, auto_seed_demo=True).demo_data is False
    assert Settings(_env_file=None, environment="development").demo_data is True
    with pytest.raises(ValueError):
        Settings(_env_file=None, environment="prodution")


# ---------------- P1-7: two-person rule ----------------
def test_with_the_two_person_rule_nobody_approves_their_own_proposal(client, ref, monkeypatch):
    from app.services import access
    o = order(client, ref, 40_000)
    real = access.get_policy
    monkeypatch.setattr(access, "get_policy", lambda db: {**real(db), "enabled": True, "two_person": True})
    with SessionLocal() as db:
        c = db.get(CustomerOrder, o["id"])
        maker = c.request["made_by"]
        assert maker
        with pytest.raises(an.ApiError) as e:
            al.approve_order(db, c, maker)
        assert e.value.code == "second_person"
        assert al.approve_order(db, db.get(CustomerOrder, o["id"]), "Someone else")["plan"]


# ---------------- P2-1: first page ----------------
def test_the_first_page_has_at_most_five_real_figures_with_a_period_and_a_way_further(client, ref, clock):
    clock(2026, 12, 28, 6)
    h = client.get("/api/simple/home", params={"dataset_id": ref["ds"]}).json()
    k = {x["key"]: x for x in h["kpis"]}
    assert list(k) == ["output", "health", "approvals", "savings", "risk"] and all(x["to"] and x["text"] and x["label"] for x in h["kpis"])
    with SessionLocal() as db:
        df, _ = an.load_frame(db, an.Filters(dataset_id=ref["ds"]))
    now = df[(df.date > "2026-09-02") & df.planned_qty.notna() & df.produced_qty.notna()]
    assert k["output"]["raw"] == pytest.approx(now.produced_qty.sum() / now.planned_qty.sum() * 100)
    assert "3 September 2026 to 30 September 2026" == k["output"]["text"] and k["output"]["change"]
    assert 3 <= len(h["attention"]) <= 5 and all(a["what"] and a["where"] and a["why"] and a["action"] and a["to"] and a["tone"] in ("critical", "warning", "recommendation") for a in h["attention"])
    assert k["approvals"]["raw"] == client.get("/api/approvals/count", params={"dataset_id": ref["ds"]}).json()["count"]


def test_an_expired_order_is_at_risk_on_the_first_page(client, ref, clock):
    clock(2027, 1, 4, 6)
    before = {x["key"]: x for x in client.get("/api/simple/home", params={"dataset_id": ref["ds"]}).json()["kpis"]}["risk"]["raw"]
    o = order(client, ref, 40_000)
    clock(2027, 2, 2, 6)
    client.put("/api/calendar", json={"closed": []})                       # any saved change makes the page fresh again
    h = client.get("/api/simple/home", params={"dataset_id": ref["ds"]}).json()
    assert {x["key"]: x for x in h["kpis"]}["risk"]["raw"] >= before + 1
    assert any(a["key"] == f"order{o['id']}" and "no longer be approved" in a["what"] for a in h["attention"])


def test_a_person_sees_only_first_page_figures_they_may_open(client, ref):
    from app.services import homepage
    with SessionLocal() as db:
        h = homepage.build(db, an.Filters(dataset_id=ref["ds"]), "Plant Manager", may=lambda p: p == "root-cause")
    assert {x["key"] for x in h["kpis"]} == {"output", "health", "late", "rejects", "stops"}
    assert not {"decisions", "stock"} & {a["key"] for a in h["attention"]}
