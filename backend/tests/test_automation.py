"""The engine (with small fake workflows) and the three real workflows (with problems planted on purpose)."""
import io
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import func, select, update

from app.config import get_settings
from app.database import SessionLocal
from app.models import Automation, AutomationEvent, AutomationRun, AutomationStep, CustomerOrder, Decision, OrderAllocation, OrderInbox
from app.services import assistant as A
from app.services import automation as au
from app.services import llm
from app.services import workflows as W

NET = "Demo - Five-plant network (Jan-Sep 2026)"
SAMPLE = Path(__file__).resolve().parents[2] / "sample_data" / "simulated_oct_2026_problems.csv"
IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture(scope="module")
def ds(client):
    for p in client.get("/api/master/plants").json():
        if p["is_demo"] and p["status"] != "Operational":
            client.patch(f"/api/master/plants/{p['id']}", json={"status": "Operational"})
    return next(d["id"] for d in client.get("/api/datasets").json() if d["name"] == NET)


@pytest.fixture(autouse=True)
def quiet(client):
    """No test leaves work behind for the next one."""
    yield
    with SessionLocal() as db:
        db.execute(update(AutomationRun).where(AutomationRun.status.in_(("queued", "running"))).values(status="failed"))
        db.execute(update(AutomationEvent).where(AutomationEvent.processed_at.is_(None)).values(processed_at=au.now_utc()))
        db.commit()


def tick(now=None):
    return au.ENGINE.tick(now, inline=True)


def detail(client, rid):
    return client.get(f"/api/automation-runs/{rid}").json()


def go(client, key, ds):
    r = client.post(f"/api/automations/{key}/run", json={"dataset_id": ds}).json()
    tick()
    return detail(client, r["id"])


# ---------------- engine ----------------
class Fake:
    """Replaces the plant workflow's steps, so engine behaviour can be tested exactly."""
    def __init__(self, monkeypatch):
        self.log, self.mp = [], monkeypatch

    def use(self, *steps):
        self.mp.setattr(W.PLANT, "steps", list(steps))

    def step(self, key, fn=None, **k):
        def f(c):
            self.log.append(key)
            return fn(c) if fn else {"summary": key}
        return au.Step(key, key.title(), "Tester", f, **k)


@pytest.fixture
def fake(client, monkeypatch):
    return Fake(monkeypatch)


REPORT = {"report": {"headline": "Done", "findings": [], "attention": [], "ai": {"status": "not_used", "comments": []}}}


def test_steps_run_in_order_and_in_parallel(client, ds, fake):
    both = threading.Barrier(2, timeout=5)
    fake.use(fake.step("a"), fake.step("b", lambda c: both.wait() and None or {"x": 1}, deps=("a",)), fake.step("c", lambda c: both.wait() and None or {"x": 2}, deps=("a",)),
             fake.step("end", lambda c: {**REPORT, "sum": c.out["b"]["x"] + c.out["c"]["x"]}, deps=("b", "c")))
    d = go(client, "plant_performance", ds)                        # b and c can only pass the barrier if they run at the same time
    assert d["status"] == "succeeded" and d["headline"] == "Done" and fake.log[0] == "a" and fake.log[-1] == "end" and [s["status"] for s in d["steps"]] == ["ok"] * 4
    assert all(s["started_at"] and s["finished_at"] and s["duration_ms"] is not None for s in d["steps"])


def test_retry_then_success_and_permanent_failure(client, ds, fake):
    n = []
    def flaky(c):
        n.append(1)
        if len(n) < 3:
            raise ConnectionError("blip")
        return {"summary": "third time"}
    fake.use(fake.step("flaky", flaky), fake.step("bad", lambda c: 1 / 0), fake.step("child", deps=("bad",)), fake.step("end", lambda c: REPORT, deps=("flaky",)))
    d = go(client, "plant_performance", ds)
    s = {x["key"]: x for x in d["steps"]}
    assert s["flaky"]["status"] == "ok" and s["flaky"]["attempts"] == 3
    assert s["bad"]["status"] == "failed" and s["bad"]["attempts"] == 1 and "division" not in s["bad"]["error"]       # a bug is not retried, and its details stay in the log
    assert s["child"]["status"] == "skipped" and s["end"]["status"] == "ok" and d["status"] == "failed" and d["error"].startswith("Bad:")


def test_optional_and_conditional_steps(client, ds, fake):
    def no(c): raise A.NotNeeded("Nothing new.")
    def boom(c): raise llm.LLMError("The AI provider took too long to answer.")
    fake.use(fake.step("cond", no), fake.step("after_cond", deps=("cond",)), fake.step("ai", boom, optional=True), fake.step("end", lambda c: REPORT, after=("cond", "ai")))
    d = go(client, "plant_performance", ds)
    s = {x["key"]: x["status"] for x in d["steps"]}
    assert s == {"cond": "not_needed", "after_cond": "not_needed", "ai": "failed", "end": "ok"} and d["status"] == "partial" and "too long" in d["error"]


def test_a_run_continues_after_a_restart(client, ds, fake):
    """The app dies while step b runs. A new engine takes over: a is not repeated, b and c run."""
    hold, entered = threading.Event(), threading.Event()
    first = [True]
    def b(c):
        if first[0]:
            first[0] = False; entered.set(); hold.wait(10)
        return {"from_a": c.out["a"]["n"]}
    fake.use(fake.step("a", lambda c: {"n": 42}), fake.step("b", b, deps=("a",)), fake.step("c", lambda c: {**REPORT, "got": c.out["b"]["from_a"]}, deps=("b",)))
    rid = client.post("/api/automations/plant_performance/run", json={"dataset_id": ds}).json()["id"]
    dead = au.Engine()
    t = threading.Thread(target=lambda: dead.tick(inline=True)); t.start(); assert entered.wait(5)
    fresh = au.Engine()
    fresh.tick(inline=True); assert detail(client, rid)["status"] == "running"                       # its worker was seen moments ago: leave it alone
    fresh.tick(au.now_utc() + timedelta(seconds=au.STALE_SECONDS + 5), inline=True)
    d = detail(client, rid)
    assert d["status"] == "succeeded" and d["resumes"] == 1 and fake.log == ["a", "b", "b", "c"]
    hold.set(); t.join(5)                                                                            # the old worker wakes up late and must not touch the finished run
    assert detail(client, rid)["status"] == "succeeded" and fake.log == ["a", "b", "b", "c"]


def test_gives_up_after_too_many_interruptions(client, ds, fake):
    fake.use(fake.step("a"))
    rid = client.post("/api/automations/plant_performance/run", json={"dataset_id": ds}).json()["id"]
    with SessionLocal() as db:
        db.execute(update(AutomationRun).where(AutomationRun.id == rid).values(status="running", worker="gone", resumes=au.MAX_RESUMES, heartbeat_at=au.now_utc() - timedelta(hours=1))); db.commit()
    tick()
    assert detail(client, rid)["status"] == "failed" and "several times" in detail(client, rid)["error"]


def _due(slot):
    with SessionLocal() as db:
        db.execute(update(Automation).where(Automation.key == "plant_performance").values(next_run_at=slot, enabled=True)); db.commit()


def _count(**k):
    with SessionLocal() as db:
        return db.scalar(select(func.count(AutomationRun.id)).filter_by(automation="plant_performance", **k))


def test_schedule_runs_once_and_catches_up_once(client, ds, fake):
    fake.use(fake.step("end", lambda c: REPORT))
    slot = datetime(2030, 1, 7, 6, 0, tzinfo=IST).astimezone(timezone.utc)
    _due(slot); n = _count(trigger="schedule")
    tick(slot - timedelta(seconds=1)); assert _count(trigger="schedule") == n
    tick(slot); tick(slot); tick(slot + timedelta(minutes=5)); assert _count(trigger="schedule") == n + 1
    tick(slot + timedelta(days=4, hours=2)); assert _count(trigger="schedule") == n + 2                    # the laptop was off for four mornings: one late run, not four
    with SessionLocal() as db:
        a, r = db.get(Automation, "plant_performance"), db.scalars(select(AutomationRun).where(AutomationRun.trigger == "schedule").order_by(AutomationRun.id.desc())).first()
        assert au.utc(a.next_run_at) == slot + timedelta(days=5) and "when the app started" in r.trigger_note


def test_several_servers_start_one_run(client, ds, fake):
    fake.use(fake.step("end", lambda c: (time.sleep(0.2), REPORT)[1]))
    slot = datetime(2031, 3, 3, 6, 0, tzinfo=IST).astimezone(timezone.utc); _due(slot); n = _count(trigger="schedule")
    ts = [threading.Thread(target=lambda: au.Engine().tick(slot, inline=True)) for _ in range(4)]
    [t.start() for t in ts]; [t.join(20) for t in ts]
    assert _count(trigger="schedule") == n + 1 and fake.log == ["end"]


def test_next_slot():
    z = lambda *a: datetime(*a, tzinfo=IST)
    d = {"frequency": "daily", "time": "06:00"}
    assert au.next_slot(d, z(2026, 12, 27, 5, 59)) == z(2026, 12, 27, 6) and au.next_slot(d, z(2026, 12, 27, 6)) == z(2026, 12, 28, 6)
    assert au.next_slot({"frequency": "weekly", "time": "07:30", "weekday": 0}, z(2026, 12, 27, 12)) == z(2026, 12, 28, 7, 30)
    assert au.next_slot({"frequency": "monthly", "time": "06:00", "day": 1}, z(2026, 12, 1, 7)) == z(2027, 1, 1, 6)
    assert au.next_slot({"frequency": "off"}, z(2026, 1, 1)) is None


def test_double_click_settings_and_switching_off(client, ds, fake):
    fake.use(fake.step("end", lambda c: REPORT))
    u = "/api/automations/plant_performance"
    a, b = (client.post(u + "/run", json={"dataset_id": ds}).json() for _ in range(2))
    assert a["id"] == b["id"] and b["already_running"]
    tick()
    for bad in ({"config": {"window_days": 5}}, {"config": {"nope": 1}}, {"schedule": {"frequency": "hourly"}}, {"schedule": {"frequency": "daily", "time": "25:00"}}):
        assert client.put(u, json=bad).status_code == 422
    d = client.put(u, json={"config": {"window_days": 14}, "schedule": {"frequency": "weekly", "time": "07:30", "weekday": 2}}).json()
    assert d["config"]["window_days"] == 14 and d["config"]["sensitivity"] == "normal" and d["schedule"]["weekday"] == 2 and d["next_run_at"]
    client.put(u, json={"enabled": False}); slot = datetime(2032, 1, 1, tzinfo=timezone.utc)
    with SessionLocal() as db:
        db.execute(update(Automation).where(Automation.key == "plant_performance").values(next_run_at=slot)); db.commit()
    n = _count(trigger="schedule"); tick(slot); assert _count(trigger="schedule") == n
    d = client.put(u, json={"enabled": True, "config": {"window_days": 28}, "schedule": {"frequency": "daily", "time": "06:00"}}).json()
    assert d["enabled"] and datetime.fromisoformat(d["next_run_at"]) < au.now_utc() + timedelta(days=1, minutes=1)
    assert client.put("/api/automations/order_processing", json={"schedule": {"frequency": "daily", "time": "06:00"}}).status_code == 422
    assert client.get("/api/automations/nope").status_code == 404


def test_only_an_authorised_person_can_change_or_start(client, ds, monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_token", "t0ken")
    calls = [("post", "/api/automations/plant_performance/run", {}), ("put", "/api/automations/plant_performance", {"enabled": False}), ("post", "/api/order-inbox", {"product": "x"}), ("put", "/api/order-inbox/1", {"product": "x"}), ("post", "/api/orders/1/approve", {})]
    assert all(getattr(client, m)(u, json=j).status_code == 401 for m, u, j in calls) and client.post("/api/order-inbox/upload", files={"file": ("a.csv", b"x")}).status_code == 401


# ---------------- plant performance and profit leakage, with planted problems ----------------
@pytest.fixture(scope="module")
def october(client, ds):
    """Upload the sample file through the normal import. The import itself must start both reports."""
    up = client.post("/api/uploads", files={"file": (SAMPLE.name, SAMPLE.read_bytes(), "text/csv")}).json()
    mapping = {k: v["column"] if isinstance(v, dict) else v for k, v in up["suggestions"].items() if (v["column"] if isinstance(v, dict) else v)}
    r = client.post(f"/api/uploads/{up['upload_id']}/import", json={"mapping": mapping, "dataset_name": "October problems", "data_type": "simulated"})
    assert r.status_code == 200, r.text
    did = r.json()["dataset_id"]
    tick()
    with SessionLocal() as db:
        runs = {x.automation: x.id for x in db.scalars(select(AutomationRun).where(AutomationRun.dataset_id == did))}
        assert {"plant_performance", "profit_leakage", "data_quality"} <= set(runs) and all(db.get(AutomationRun, i).trigger == "event" for i in runs.values())
    return did, {k: detail(client, v) for k, v in runs.items()}


def test_import_starts_both_reports_and_they_find_exactly_the_planted_problems(client, october):
    d = october[1]["plant_performance"]
    assert d["status"] == "succeeded", d["error"]
    bad = {f["key"].rsplit(":", 1)[0].split(":")[0] + "@" + f["plant"].split()[0]: f for f in d["result"]["findings"] if not f["good"]}
    assert set(bad) == {"cost_index@Chengalpattu", "acceptance_rate@Baddi", "machine_availability@Malanpur", "on_time_delivery@Malanpur"}
    assert "Good Knight" in " ".join(bad["cost_index@Chengalpattu"]["evidence"]) and bad["cost_index@Chengalpattu"]["impact_per_month"] < 0 and all(f["state"] == "new" and f["action"] and "{" not in f["action"] for f in bad.values()) and "Good Knight" in bad["cost_index@Chengalpattu"]["action"] and "rose by" in d["headline"]
    assert {a["plant"].split()[0] for a in d["result"]["attention"]} >= {"Chengalpattu", "Baddi", "Malanpur"}
    x = october[1]["profit_leakage"]["result"]
    up = [f for f in x["findings"] if f["key"].startswith("cost_up")]
    assert len(up) == 1 and "Good Knight" in up[0]["title"] and up[0]["plant"].startswith("Chengalpattu") and "labour" in " ".join(up[0]["evidence"])


def test_rupee_effects_match_a_direct_calculation(october):
    t = pd.read_csv(SAMPLE, parse_dates=["Date"])
    g = t[t.Plant.str.startswith("Chengalpattu") & t.Product.str.startswith("Good Knight")]
    n, b = g[g.Date >= "2026-10-01"], g[(g.Date >= "2026-09-03") & (g.Date <= "2026-09-30")]
    want = (n["Total Cost"].sum() / n["Produced Qty"].sum() - b["Total Cost"].sum() / b["Produced Qty"].sum()) * n["Produced Qty"].sum() / 28 * 30
    up = next(f for f in october[1]["profit_leakage"]["result"]["findings"] if f["key"].startswith("cost_up"))
    assert -up["impact_per_month"] == pytest.approx(want, rel=1e-4)


def test_steady_data_raises_nothing(client, ds):
    d = go(client, "plant_performance", ds)
    assert d["status"] == "succeeded" and not [f for f in d["result"]["findings"] if not f["good"]] and "No significant changes detected" in d["headline"] and "steady" not in d["headline"] and any("days ago" in x for x in d["result"]["limits"])


def test_second_run_knows_what_is_new(client, october):
    d = go(client, "plant_performance", october[0])
    f = [x for x in d["result"]["findings"] if not x["good"]]
    assert f and all(x["state"] == "ongoing" for x in f) and d["result"]["same_data"] and d["result"]["numbers"][0]["sub"].startswith("0 new")


def test_savings_are_proposed_once_and_never_approved(client, october):
    did = october[0]
    with SessionLocal() as db:
        first = [(d.id, d.title, d.status, d.actual_saving) for d in db.scalars(select(Decision).where(Decision.dataset_id == did))]
    assert first and all(s == "proposed" and a is None for _, _, s, a in first)
    go(client, "profit_leakage", did)
    with SessionLocal() as db:
        again = db.scalars(select(Decision).where(Decision.dataset_id == did)).all()
        titles = [d.title for d in again]
        assert len(titles) == len(set(titles))                       # nothing twice; the next-largest may be added
    client.post(f"/api/decisions/{first[0][0]}/move", json={"status": "rejected", "reason": "Line is being rebuilt"})
    client.put("/api/automations/profit_leakage", json={"config": {"min_saving": 0, "max_proposals": 20}})
    go(client, "profit_leakage", did); client.put("/api/automations/profit_leakage", json={"config": {"min_saving": 200000, "max_proposals": 3}})
    with SessionLocal() as db:
        t = [d.title for d in db.scalars(select(Decision).where(Decision.dataset_id == did))]
        assert t.count(first[0][1]) == 1 and len(t) == len(set(t)) > len(titles)             # a rejected saving does not come back
    txt = str(october[1]["profit_leakage"]["result"]).lower()
    assert "estimate" in txt and "none has been achieved" in txt


def test_ai_is_optional(client, october, monkeypatch):
    c, did = get_settings(), october[0]
    d = october[1]["plant_performance"]
    s = {x["key"]: x for x in d["steps"]}
    assert s["investigate"]["status"] == "not_needed" and "No AI provider" in s["investigate"]["error"] and d["result"]["ai"]["status"] == "not_used" and s["investigate"]["model"] is None
    def wipe():                      # make the findings new again
        with SessionLocal() as db:
            for r in db.scalars(select(AutomationRun).where(AutomationRun.dataset_id == did)):
                r.result = {**(r.result or {}), "findings": []}
            db.commit()
    for k, v in dict(llm_provider="openai", llm_model="m", llm_api_key="k", llm_base_url="http://127.0.0.1:9").items():
        monkeypatch.setattr(c, k, v)
    wipe(); d = go(client, "plant_performance", did)                                       # provider is set up but down
    assert d["status"] == "partial" and d["result"]["findings"] and d["result"]["ai"]["status"] == "failed" and "could not be reached" in d["result"]["ai"]["reason"]
    seen = []
    def reply(system, user, out, budget):
        budget.take(); seen.append(user)
        ref = next(ln.split(" | ")[0] for ln in user.splitlines() if "Baddi" in ln and "latest" in ln)
        return llm.Reply(out(findings=[f"Baddi now accepts [[{ref}]] of its units.", "Baddi loses ₹9 crore a year."], follow_ups=[]), "stub-model")
    monkeypatch.setattr(llm, "complete", reply); wipe()
    d = go(client, "plant_performance", did)
    ai = d["result"]["ai"]
    assert d["status"] == "succeeded" and ai["models"] == ["stub-model"] and len(ai["comments"]) == 1 and "%" in ai["comments"][0] and ai["removed"] == 1 and {x["key"]: x for x in d["steps"]}["investigate"]["model"] == "stub-model"
    go(client, "plant_performance", did); assert len(seen) == 1                            # nothing new: no second AI call


def test_short_history_is_said_not_guessed(client, ds):
    t = pd.read_csv(SAMPLE); t = t[t.Date >= "2026-10-10"]
    up = client.post("/api/uploads", files={"file": ("short.csv", t.to_csv(index=False).encode(), "text/csv")}).json()
    m = {k: v["column"] if isinstance(v, dict) else v for k, v in up["suggestions"].items() if (v["column"] if isinstance(v, dict) else v)}
    did = client.post(f"/api/uploads/{up['upload_id']}/import", json={"mapping": m, "dataset_name": "Short", "data_type": "simulated"}).json()["dataset_id"]
    tick(); d = go(client, "plant_performance", did)
    assert d["status"] == "succeeded" and not d["result"]["findings"] and "not enough history" in d["headline"]
    assert go(client, "profit_leakage", did)["status"] == "succeeded"


# ---------------- orders ----------------
def send(client, ds, **k):
    return client.post("/api/order-inbox", json={"product": "Cinthol", "destination": "Delhi", "quantity": 50000, "due_date": "2030-02-10", "dataset_id": ds, **k}).json()


def box(client, ds, oid):
    return next(o for o in client.get(f"/api/order-inbox?dataset_id={ds}").json() if o["id"] == oid)


def test_order_becomes_a_checked_proposal_that_only_a_person_can_approve(client, ds):
    o = send(client, ds, reference="PO-77", customer="Sharma Traders")
    assert send(client, ds, reference="po-77")["already_received"]
    tick()
    x = box(client, ds, o["id"])
    assert x["status"] == "recommended" and x["order_id"]
    d = detail(client, x["run_id"])
    assert d["trigger"] == "event" and [s["status"] for s in d["steps"]] == ["ok"] * 8 and next(s for s in d["steps"] if s["key"] == "verify")["summary"] == "4 checks passed."
    same = client.post("/api/allocation/evaluate", json={"dataset_id": ds, "product_id": client.get(f"/api/orders/{x['order_id']}").json()["result"]["product"]["id"], "destination_id": client.get(f"/api/orders/{x['order_id']}").json()["result"]["destination"]["id"], "quantity": 50000, "due_date": "2030-02-10"}).json()
    assert client.get(f"/api/orders/{x['order_id']}").json()["landed"] == same["plan"]["landed"]
    with SessionLocal() as db:
        assert db.get(CustomerOrder, x["order_id"]).status == "proposed" and not db.scalar(select(func.count(OrderAllocation.id)).where(OrderAllocation.order_id == x["order_id"]))      # no capacity reserved
    a = client.get(f"/api/approvals?dataset_id={ds}").json()["items"]
    me = next(i for i in a if i["type"] == "order" and i["id"] == x["order_id"])
    assert me["from"] == "Intelligent Order Processing" and "Sharma" in me["note"] and me["value"] > 0 and me["evidence"]
    assert client.post(f"/api/orders/{x['order_id']}/approve").status_code == 200 and box(client, ds, o["id"])["status"] == "approved"


def test_unclear_orders_are_questions_not_guesses(client, ds):
    o = send(client, ds, product="Godrej", destination="Atlantis", quantity="lots", due_date="2020-01-01"); tick()
    x = box(client, ds, o["id"])
    assert x["status"] == "needs_information" and len(x["issues"]) == 4 and x["order_id"] is None
    d = detail(client, x["run_id"]); assert d["status"] == "succeeded" and {s["key"]: s["status"] for s in d["steps"]}["allocate"] == "not_needed"
    client.put(f"/api/order-inbox/{o['id']}", json={"product": "Cinthol", "destination": "Mumbai", "quantity": "1,20,000", "due_date": "2030-03-10"}); tick()
    x = box(client, ds, o["id"]); assert x["status"] == "recommended" and client.get(f"/api/orders/{x['order_id']}").json()["quantity"] == 120000
    assert client.put(f"/api/order-inbox/{o['id']}", json={"product": "Cinthol"}).status_code == 409
    t = send(client, ds, destination="Mumbai", quantity=120000, due_date="2030-03-10"); tick()
    assert "looks the same as order" in box(client, ds, t["id"])["issues"][0]


def test_impossible_order(client, ds):
    o = send(client, ds, quantity=90_000_000, due_date=str(au.today() + timedelta(days=20))); tick()
    x = box(client, ds, o["id"])
    assert x["status"] == "cannot_fulfil" and x["order_id"] is None and "earliest full delivery" in x["headline"]


def test_a_plan_that_fails_its_check_is_not_sent_for_approval(client, ds, monkeypatch):
    def bad(c): raise W.ApiError(500, "validation_failed", "Validation failed: units do not add up to the order")
    monkeypatch.setattr(W.ORDER, "steps", [au.Step(**{**s.__dict__, "fn": bad}) if s.key == "verify" else s for s in W.ORDER.steps])
    o = send(client, ds, quantity=41000); tick(); x = box(client, ds, o["id"])
    assert x["status"] == "failed" and x["order_id"] is None and detail(client, x["run_id"])["status"] == "failed"


def test_interrupted_order_is_saved_once(client, ds):
    o = send(client, ds, quantity=43000); tick(); x = box(client, ds, o["id"])
    with SessionLocal() as db:             # as if the app died right after saving the order but before noting that the step was done
        db.execute(update(AutomationRun).where(AutomationRun.id == x["run_id"]).values(status="running", worker="gone", heartbeat_at=au.now_utc() - timedelta(hours=1)))
        db.execute(update(AutomationStep).where(AutomationStep.run_id == x["run_id"], AutomationStep.key.in_(("submit", "report"))).values(status="running", output=None)); db.commit()
        n = db.scalar(select(func.count(CustomerOrder.id)))
    tick()
    with SessionLocal() as db:
        assert db.scalar(select(func.count(CustomerOrder.id))) == n
    assert detail(client, x["run_id"])["status"] == "succeeded" and box(client, ds, o["id"])["order_id"] == x["order_id"]


def test_order_file(client, ds):
    t = pd.DataFrame([["A1", "Cinthol", "Chennai", 61000, "2030-04-10"], ["A2", "Good Knight", "Kolkata", "72,000", "2030-04-12"], ["A3", "Unknown soap", "Delhi", 10, "2030-04-12"]], columns=["PO Number", "Item", "Ship To", "Qty", "Delivery Date"])
    buf = io.BytesIO(); t.to_excel(buf, index=False)
    up = lambda: client.post(f"/api/order-inbox/upload?dataset_id={ds}", files={"file": ("orders.xlsx", buf.getvalue())})
    assert up().json() == {"received": 3, "already_received": 0} and up().json() == {"received": 0, "already_received": 3}
    tick()
    got = {o["reference"]: o["status"] for o in client.get(f"/api/order-inbox?dataset_id={ds}").json() if o["source"] == "file"}
    assert got == {"A1": "recommended", "A2": "recommended", "A3": "needs_information"}
    assert "destination" in client.post("/api/order-inbox/upload", files={"file": ("x.csv", b"product,quantity\nCinthol,5\n")}).json()["error"]["message"]
    assert client.post("/api/order-inbox/upload", files={"file": ("x.exe", b"MZ")}).status_code == 415


def test_paused_orders_wait_and_are_not_lost(client, ds):
    client.put("/api/automations/order_processing", json={"enabled": False})
    o = send(client, ds, quantity=47000); tick(); assert box(client, ds, o["id"])["status"] == "received"
    client.put("/api/automations/order_processing", json={"enabled": True}); tick()
    assert box(client, ds, o["id"])["status"] == "recommended"


# ---------------- proposals and approvals, end to end ----------------
def waiting(client, ds):
    return client.get(f"/api/approvals?dataset_id={ds}").json()


def fresh(client, name, rows=None):
    """A new dataset made through the normal import; returns its id after both reports ran."""
    data = SAMPLE.read_bytes() if rows is None else rows.to_csv(index=False).encode()
    up = client.post("/api/uploads", files={"file": (f"{name}.csv", data, "text/csv")}).json()
    m = {k: v["column"] if isinstance(v, dict) else v for k, v in up["suggestions"].items() if (v["column"] if isinstance(v, dict) else v)}
    did = client.post(f"/api/uploads/{up['upload_id']}/import", json={"mapping": m, "dataset_name": name, "data_type": "simulated"}).json()["dataset_id"]
    tick(); return did


def steady():
    """The sample without its planted problems: October is an exact repeat of September."""
    t = pd.read_csv(SAMPLE, parse_dates=["Date"])
    old = t[t.Date <= "2026-09-30"]; sep = old[old.Date >= "2026-09-03"].copy(); sep["Date"] += pd.Timedelta(days=28)
    return pd.concat([old, sep])


def test_serious_plant_problems_become_proposals(client):
    did = fresh(client, "Proposals A"); w = waiting(client, did)
    acts = {i["title"]: i for i in w["items"] if i.get("kind") == "Plant problem"}
    assert sorted(t.split(":")[0] for t in acts) == ["Act on Baddi (Katha) Plant", "Act on Chengalpattu Plant", "Act on Malanpur Plant"]
    ch = next(i for t, i in acts.items() if "Chengalpattu" in t)
    assert ch["value"] > 2e5 and ch["from"] == "Plant Performance Monitoring" and ch["data_type"] == "simulated" and ch["evidence"] and ch["risks"] and ch["run_id"]
    with SessionLocal() as db:
        d = db.get(Decision, ch["id"]); assert d.status == "proposed" and d.expected_saving is None and d.data_class == "simulated"        # a problem is not a saving
    n = len(w["items"]); go(client, "plant_performance", did); assert len([i for i in waiting(client, did)["items"] if i.get("kind") == "Plant problem"]) == 3 and n
    client.post(f"/api/decisions/{ch['id']}/move", json={"status": "rejected", "reason": "Known wage revision"}); go(client, "plant_performance", did)
    assert not [i for i in waiting(client, did)["items"] if "Chengalpattu" in i["title"] and i.get("kind") == "Plant problem"]        # turned down on this data: not asked again
    client.put("/api/automations/plant_performance", json={"config": {"min_problem": 3000000}}); did = fresh(client, "Proposals B")
    client.put("/api/automations/plant_performance", json={"config": {"min_problem": 200000}})
    t = " ".join(i["title"] for i in waiting(client, did)["items"] if i.get("kind") == "Plant problem")
    assert "Chengalpattu" in t and "Baddi" not in t                                      # a smaller problem stays in the report


def test_informational_reports_create_no_requests(client):
    did = fresh(client, "Steady", steady())
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Decision.id)).where(Decision.dataset_id == did, Decision.category == "plant_action")) == 0
    d = go(client, "plant_performance", did)
    assert d["status"] == "succeeded" and not d["result"]["proposals"] and {s["key"]: s for s in d["steps"]}["propose"]["summary"] == "No plant got worse, so there is nothing to approve."


def test_the_page_says_why_it_is_empty(client):
    did = fresh(client, "Quiet", steady())
    client.put("/api/automations/profit_leakage", json={"config": {"min_saving": 9e9}})
    with SessionLocal() as db:
        for d in db.scalars(select(Decision).where(Decision.dataset_id == did)): db.delete(d)
        db.commit()
    go(client, "profit_leakage", did); client.put("/api/automations/profit_leakage", json={"config": {"min_saving": 200000}})
    w = waiting(client, did); why = {x["name"]: x["text"] for x in w["why"]}
    assert w["count"] == 0 and "below your limit of ₹900.00 crore" in why["Profit Leakage Detection"] and "No plant got worse" in why["Plant Performance Monitoring"] and "No customer order" in why["Intelligent Order Processing"]
    assert w["elsewhere"] and all(e["dataset_id"] != did and e["count"] > 0 for e in w["elsewhere"])          # proposals of other datasets are pointed to, not mixed in
    base = next(d["id"] for d in client.get("/api/datasets").json() if "Base scenario" in d["name"])
    assert "Has not run" in waiting(client, base)["why"][0]["text"]


def test_further_analysis_of_a_saving_and_a_plant_problem(client):
    did = fresh(client, "Analysis"); w = waiting(client, did)
    for kind in ("Possible saving", "Plant problem"):
        i = next(x for x in w["items"] if x.get("kind") == kind)
        u = f"/api/decisions/{i['id']}/move"
        assert client.post(u, json={"status": "needs_analysis"}).status_code == 422
        assert client.post(u, json={"status": "needs_analysis", "reason": "Is this a one-off?"}).json()["status"] == "needs_analysis"
        now = next(x for x in waiting(client, did)["items"] if x["type"] == "decision" and x["id"] == i["id"])
        assert now["status"] == "needs_analysis" and client.post(u, json={"status": "approved"}).status_code == 409              # not while it is being analysed
        tick()
        now = next(x for x in waiting(client, did)["items"] if x["type"] == "decision" and x["id"] == i["id"])
        a = now["analysis"]
        assert now["status"] == "proposed" and a["question"] == "Is this a one-off?" and a["tables"] and all(t["rows"] for t in a["tables"]) and a["ai"] == "not_used"
        assert kind == "Plant problem" or any("four-week periods" in p for p in a["points"])
        assert detail(client, a["run_id"])["status"] == "succeeded"
        assert client.post(u, json={"status": "approved"}).status_code == 200
    s = client.get("/api/automations").json(); assert s["stats"]["configured"] == 21 and len(s["items"]) == 21


def test_further_analysis_of_an_order(client, ds):
    o = send(client, ds, quantity=38000, destination="Chennai", due_date="2030-05-20"); tick(); oid = box(client, ds, o["id"])["order_id"]
    assert client.post(f"/api/orders/{oid}/status", json={"status": "needs_analysis"}).status_code == 422
    assert client.post(f"/api/orders/{oid}/status", json={"status": "needs_analysis", "reason": "What if we get more time?"}).status_code == 200
    assert box(client, ds, o["id"])["status"] == "needs_analysis" and client.post(f"/api/orders/{oid}/approve").status_code == 409
    tick(); i = next(x for x in waiting(client, ds)["items"] if x["type"] == "order" and x["id"] == oid)
    assert i["status"] == "proposed" and i["analysis"]["tables"][0]["rows"][0][0].startswith("As ordered") and any("more weeks" in p for p in i["analysis"]["points"])
    assert client.post(f"/api/orders/{oid}/approve").status_code == 200


def test_failed_analysis_still_returns_the_proposal(client, monkeypatch):
    did = fresh(client, "Analysis fails"); i = next(x for x in waiting(client, did)["items"] if x.get("kind") == "Possible saving")
    def boom(c): raise ValueError("x")
    monkeypatch.setattr(W.ANALYSIS, "steps", [au.Step(**{**s.__dict__, "fn": boom}) if s.key in ("recheck", "persistence") else s for s in W.ANALYSIS.steps])
    client.post(f"/api/decisions/{i['id']}/move", json={"status": "needs_analysis", "reason": "Check"}); tick()
    now = next(x for x in waiting(client, did)["items"] if x["type"] == "decision" and x["id"] == i["id"])
    assert now["status"] == "proposed" and "could not be finished" in now["analysis"]["points"][0]


def test_rejecting_during_analysis_wins(client):
    did = fresh(client, "Reject wins"); i = next(x for x in waiting(client, did)["items"] if x.get("kind") == "Possible saving"); u = f"/api/decisions/{i['id']}/move"
    client.post(u, json={"status": "needs_analysis", "reason": "Check"}); client.post(u, json={"status": "rejected", "reason": "No longer wanted"}); tick()
    assert next(d for d in client.get("/api/decisions").json()["items"] if d["id"] == i["id"])["status"] == "rejected"


def test_approvals_count_matches_the_list(client, ds):
    assert client.get(f"/api/approvals/count?dataset_id={ds}").json()["count"] == waiting(client, ds)["count"]


# ---------------- briefing, export, live worker ----------------
def test_briefing_comes_from_finished_runs(client, october):
    b = client.get(f"/api/briefing?dataset_id={october[0]}").json()
    assert b["plants"]["headline"] and b["profit"]["headline"] and b["waiting"] >= 1 and b["todo"] and all(t["to"].startswith("/") for t in b["todo"])
    empty = next(d["id"] for d in client.get("/api/datasets").json() if "Base scenario" in d["name"])
    e = client.get(f"/api/briefing?dataset_id={empty}").json(); assert e["plants"] is None and e["profit"] is None


def test_export_and_overview(client, october):
    for r in (go(client, k, october[0]) for k in ("plant_performance", "profit_leakage")):
        x = client.get(f"/api/automation-runs/{r['id']}/export"); assert x.status_code == 200
        assert "Findings" in pd.ExcelFile(io.BytesIO(x.content)).sheet_names
    s = client.get("/api/automations").json()["stats"]
    with SessionLocal() as db:
        assert s["succeeded"] == db.scalar(select(func.count(AutomationRun.id)).where(AutomationRun.status.in_(("succeeded", "partial")))) and s["configured"] == 21


def test_the_real_background_worker(client, ds, fake):
    fake.use(fake.step("end", lambda c: REPORT))
    e = au.ENGINE; e.start()
    try:
        rid = client.post("/api/automations/plant_performance/run", json={"dataset_id": ds}).json()["id"]
        for _ in range(60):
            if detail(client, rid)["status"] == "succeeded": break
            time.sleep(0.1)
        assert detail(client, rid)["status"] == "succeeded" and client.get("/api/automations").json()["worker_running"]
    finally:
        e.stop()
    assert not e.alive()
