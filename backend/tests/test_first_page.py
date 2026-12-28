"""The first page: what an order status means, how serious an alert is, exact words, and nothing that can only be half seen."""
from datetime import date, timedelta

import pytest

from app.database import SessionLocal
from app.models import Decision
from app.services import analytics as an
from app.services import homepage, orderstate, severity

from .test_approval_safety import clock, only_my_orders, order, ref  # noqa: F401

T = date(2027, 1, 10)
D = lambda n: T + timedelta(days=n)


# ---------------- order status ----------------
@pytest.mark.parametrize("due,eta,status,start,clash,want", [
    (D(-1), D(-3), "approved", D(-9), None, "overdue"),          # the date has passed, whatever the plan said
    (D(5), D(6), "approved", D(-2), None, "delayed"),            # expected after the date
    (D(5), D(4), "approved", D(-2), "The line stops.", "risk"),  # in time by the plan, but something found today is in the way
    (D(5), D(4), "approved", D(-2), None, "soon"),               # close, and nothing is wrong
    (D(5), D(4), "proposed", D(0), None, "soon"),
    (D(20), D(4), "approved", D(-2), None, "track"),
    (D(20), D(20), "approved", D(0), None, "track"),             # on the day itself is in time
    (D(7), D(4), "approved", D(0), None, "soon"), (D(8), D(4), "approved", D(0), None, "track"),
    (D(0), D(0), "approved", D(-4), None, "soon"),               # today is not yet late
    (D(12), D(8), "proposed", D(-6), None, "risk"),              # six days lost while it waited: 8 + 6 is after 12
    (D(20), D(8), "proposed", D(-6), None, "track"),
    (D(20), None, "needs_analysis", D(0), None, "unknown"),      # no plan: never called on track
    (None, D(4), "approved", D(0), None, "unknown"),
])
def test_what_an_order_status_means(due, eta, status, start, clash, want):
    s = orderstate.judge(T, due, eta, status, start, clash)
    assert s["key"] == want and s["label"] and s["reason"].endswith(".")
    assert s["trouble"] == (want in ("overdue", "delayed", "risk"))


def home(client, ref):
    return client.get("/api/simple/home", params={"dataset_id": ref["ds"]}).json()


def alerts(h):
    return h["attention"] + h["rest"]


def kpi(h, k):
    return next(x for x in h["kpis"] if x["key"] == k)


def test_an_order_that_is_due_soon_with_a_plan_in_time_is_not_at_risk(client, ref, clock):
    clock(2027, 1, 4, 6)
    was = kpi(home(client, ref), "risk")["raw"]
    o = order(client, ref, 40_000)
    eta = date.fromisoformat(o["result"]["plan"]["delivery_date"])
    at = date.fromisoformat(o["due_date"]) - timedelta(days=6)
    row = lambda: next(x for x in client.get("/api/orders", params={"dataset_id": ref["ds"]}).json() if x["id"] == o["id"])["delivery"]
    assert row()["key"] == "track" and row()["expected"] == eta.isoformat()
    assert client.post(f"/api/orders/{o['id']}/approve", json={}).status_code == 200
    clock(at.year, at.month, at.day, 6)
    h = home(client, ref)
    assert row()["key"] == "soon" and kpi(h, "risk")["raw"] == was
    assert "due soon" in kpi(h, "risk")["text"] and not any(a["key"] == f"order{o['id']}" for a in alerts(h))


# ---------------- severity ----------------
def test_a_cost_above_the_benchmark_is_a_warning_and_a_missed_date_is_critical(client, ref, clock):
    clock(2027, 1, 4, 6)
    o = order(client, ref, 40_000)
    clock(2027, 2, 2, 6)
    client.put("/api/calendar", json={"closed": []})
    h = home(client, ref)
    plants = [a for a in alerts(h) if a["key"].startswith("plant")]
    assert plants and {a["tone"] for a in plants} <= {"warning", "info"}
    assert next(a for a in alerts(h) if a["key"] == f"order{o['id']}")["tone"] == "critical"
    assert all(a["tone"] == "info" for a in alerts(h) if a["key"] == "decisions")
    assert kpi(h, "health")["tone"] == "warning"
    order_of = ["critical", "high", "warning", "info"]
    assert [order_of.index(a["tone"]) for a in alerts(h)] == sorted(order_of.index(a["tone"]) for a in alerts(h))


def test_the_company_decides_how_serious_something_is(client, ref):
    r = client.get("/api/settings/severity").json()
    assert {x["key"] for x in r["events"]} == set(severity.EVENTS) and r["levels"] == ["critical", "high", "warning", "info"]
    tones = lambda: {a["key"]: a["tone"] for a in alerts(home(client, ref)) if a["key"].endswith("cost")}
    before = tones()
    try:
        assert client.put("/api/settings/severity", json={"levels": {"plant_cost": "high"}}).status_code == 200
        up = {"warning": "high", "info": "warning"}
        assert before and tones() == {k: up[v] for k, v in before.items()}
        assert client.put("/api/settings/severity", json={"levels": {"plant_cost": "terrible"}}).status_code == 422
        assert client.put("/api/settings/severity", json={"levels": {"nonsense": "high"}}).status_code == 422
        assert next(x for x in client.get("/api/settings/severity").json()["events"] if x["key"] == "plant_cost")["level"] == "high"
    finally:
        client.put("/api/settings/severity", json={"levels": {"plant_cost": "warning"}})


# ---------------- words ----------------
def test_the_words_are_exact(client, ref, clock):
    clock(2026, 12, 28, 6)
    h = home(client, ref)
    s = kpi(h, "savings")
    assert s["label"] == "Estimated annual opportunity" and "year" not in s["value"] and "Largest identified opportunity" in s["text"] and "not yet validated by finance" in s["text"].lower()
    assert "on track" in kpi(h, "health")["value"]
    say = " ".join(a["what"] for a in alerts(h))
    assert "Inventory update required" in say and "Production data outdated" in say
    for bad in ("too high", "Too many", "must be counted", "records are old"):
        assert bad not in say
    c = next(a for a in alerts(h) if a["key"].endswith("cost"))
    assert "% above benchmark" in c["what"]


@pytest.mark.parametrize("o,p,want", [(1, 10, "1 order · 10 proposals"), (2, 1, "2 orders · 1 proposal"), (0, 0, "0 orders · 0 proposals")])
def test_one_order_is_not_one_orders(o, p, want):
    assert homepage.waiting(o, p, "en") == want


def test_every_alert_can_be_reached_and_not_only_the_first_five(client, ref, clock):
    clock(2026, 12, 28, 6)
    h = home(client, ref)
    assert len(h["attention"]) == 5 and h["more"] == len(h["rest"]) > 0 and len({a["key"] for a in alerts(h)}) == len(alerts(h))
    assert len({a["key"].rstrip("0123456789") for a in h["attention"]}) >= 3              # one kind does not hide the others
    with SessionLocal() as db:
        from app.services import plain
        ps, _ = plain.plants(db, an.Filters(dataset_id=ref["ds"]))
    assert len([a for a in alerts(h) if a["key"].startswith("plant")]) == len(plain.problems(ps))


def test_a_reject_rate_is_compared_with_the_other_plants_only_when_it_is_above_them():
    from app.services import plain
    assert plain.title("quality", 36, 18, "en") == "Rejection rate above other plants"
    assert plain.title("quality", 18, 36, "en") == "High rejection rate" and plain.title("quality", 18, None, "en") == "High rejection rate"
    assert plain.title("cost", 109, None, "en") == "Operating cost 9% above benchmark"


# ---------------- with lines and shifts on file ----------------
def test_an_order_is_at_risk_when_its_line_stops_and_healthy_again_afterwards(client, monkeypatch):
    from .small import MON, D as DAYS, Small, freeze
    freeze(monkeypatch)
    w = Small()
    try:
        L = w.lines(client, [w.a])
        o = w.approve(client, 1200)
        state = lambda: next(x for x in client.get(f"/api/orders?dataset_id={w.ds}").json() if x["id"] == o["id"])["delivery"]
        risk = lambda: next(k for k in client.get(f"/api/simple/home?dataset_id={w.ds}").json()["kpis"] if k["key"] == "risk")
        assert state()["key"] in ("soon", "track") and risk()["raw"] == 0 and risk()["tone"] == "good"
        w.add(client, "calendar", plant_id=w.a, date_from=str(MON + DAYS(1)))
        assert state()["key"] == "risk" and "does not work" in state()["reason"] and L
        h = client.get(f"/api/simple/home?dataset_id={w.ds}").json()
        assert risk()["raw"] == 1 and risk()["tone"] == "critical"
        hits = [a for a in h["attention"] + h["rest"] if a["tone"] == "critical"]
        assert len(hits) == 1 and hits[0]["key"].startswith("fit")                          # said once, not twice
    finally:
        w.remove()
