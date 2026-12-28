"""One test for every defect of the independent audit of Plant Performance Monitoring (27 December 2026).
Expected scores are worked out here with plain arithmetic, not with the app's own functions."""
import json
import statistics
from datetime import date, timedelta

import pytest
from sqlalchemy import delete, func, select, update

from app.database import SessionLocal
from app.models import AutomationRun, Dataset, Decision, Plant, ProductionRecord, Setting
from app.services import automation as au
from app.services import freshness as fr
from app.services import provenance as pv
from app.services import scoring as sc
from tests.test_automation import go

R = ProductionRecord
COLS = [c.name for c in R.__table__.columns if c.name not in ("id", "dataset_id")]
NOW, BEFORE = (date(2026, 9, 3), date(2026, 9, 30)), (date(2026, 8, 6), date(2026, 9, 2))


@pytest.fixture(autouse=True)
def _settings_back(client):
    yield
    with SessionLocal() as db:
        for k in ("rules", "weights"):
            if row := db.get(Setting, k):
                db.delete(row)
        db.commit()


def make(name="Audit copy", days=0, rows=True):
    """A disposable copy of the simulated five-plant dataset, moved in time if asked."""
    with SessionLocal() as db:
        src = db.scalar(select(Dataset.id).where(Dataset.name.like("%Five-plant%")))
        d = Dataset(name=name, source="test", data_type="simulated"); db.add(d); db.flush()
        if rows:
            data = [dict(zip(COLS, r)) for r in db.execute(select(*[getattr(R, c) for c in COLS]).where(R.dataset_id == src))]
            db.execute(R.__table__.insert(), [{**x, "dataset_id": d.id, "date": x["date"] + timedelta(days=days)} for x in data])
        db.commit(); return d.id


def pid(n):
    with SessionLocal() as db:
        return db.scalar(select(Plant.id).where(Plant.name.like(n + "%")))


def change(ds, plant, a=NOW[0], b=NOW[1], **v):
    with SessionLocal() as db:
        db.execute(update(R).where(R.dataset_id == ds, *([R.plant_id == pid(plant)] if plant else []), R.date >= a, R.date <= b).values(**v)); db.commit()


def breakdown(ds, k=0.88):
    """Chengalpattu makes 12% less at the same unit cost, with twice the stoppages. Exactly the edit of the audit."""
    change(ds, "Chengalpattu", produced_qty=R.produced_qty * k, rejected_qty=R.rejected_qty * k, total_cost=R.total_cost * k, labor_cost=R.labor_cost * k, energy_cost=R.energy_cost * k, downtime_hours=R.downtime_hours * 2)


def restore(ds):
    with SessionLocal() as db:
        src = db.scalar(select(Dataset.id).where(Dataset.name.like("%Five-plant%")))
        db.execute(delete(R).where(R.dataset_id == ds)); data = [dict(zip(COLS, r)) for r in db.execute(select(*[getattr(R, c) for c in COLS]).where(R.dataset_id == src))]
        db.execute(R.__table__.insert(), [{**x, "dataset_id": ds} for x in data]); db.commit()


def run(client, ds):
    d = go(client, "plant_performance", ds); assert d["status"] == "succeeded", d["error"]
    return d


def age(ds):
    with SessionLocal() as db:
        return (au.today() - db.scalar(select(func.max(R.date)).where(R.dataset_id == ds))).days


def band(v, xs, ys):
    if v <= xs[0]:
        return ys[0]
    for (a, b), (p, q) in zip(zip(xs, xs[1:]), zip(ys, ys[1:])):
        if v <= b:
            return p + (v - a) / (b - a) * (q - p)
    return ys[-1]


def by_hand(ds, plant, a, b, w=None):
    """The documented formula in plain Python."""
    w = w or {"production": 25, "cost": 20, "quality": 20, "capacity": 15, "operational": 10, "delivery": 10}
    with SessionLocal() as db:
        every = db.scalars(select(R).where(R.dataset_id == ds)).all()
        ref = {}
        for r in every:
            x = ref.setdefault(r.product_id, [0, 0]); x[0] += r.target_unit_cost * r.produced_qty; x[1] += r.produced_qty
        g = [r for r in every if r.plant_id == plant and a <= r.date <= b]
        S = lambda k: sum(getattr(r, k) for r in g)
        q, day = S("produced_qty"), {}
        for r in g:
            day[r.date] = day.get(r.date, 0) + r.produced_qty
        v = list(day.values())
        c = {"production": .6 * band(q / S("planned_qty"), [.8, 1], [0, 100]) + .4 * band(1 - statistics.pstdev(v) / statistics.mean(v), [.65, .95], [0, 100]),
             "cost": band(S("total_cost") / sum(r.produced_qty * ref[r.product_id][0] / ref[r.product_id][1] for r in g), [.9, 1.15], [100, 0]), "quality": band(1 - S("rejected_qty") / q, [.95, .995], [0, 100]),
             "capacity": band(q / S("capacity_available"), [.3, .7, .9, 1, 1.1], [0, 100, 100, 50, 0]), "operational": band(1 - S("downtime_hours") / S("scheduled_hours"), [.8, .97], [0, 100]),
             "delivery": .7 * band(S("orders_on_time") / S("orders_completed"), [.8, .98], [0, 100]) + .3 * band(sum(r.lead_time_days * r.orders_completed for r in g) / S("orders_completed"), [2, 6], [100, 0])}
    return sum(w[k] * c[k] for k in w) / sum(w.values())


# ---------------- 1 to 3: old data ----------------
def test_the_states_and_limits_of_age():
    f = lambda n, first=300, **k: fr.describe(date(2026, 12, 27) - timedelta(days=first), date(2026, 12, 27) - timedelta(days=n), 9, 9, date(2026, 12, 27), {**fr.DEFAULT, **k})
    assert [f(n)["state"] for n in (0, 3, 4, 7, 8, 88)] == ["current", "current", "aging", "aging", "stale", "stale"]          # 7 days is still not stale, as before
    assert [f(n)["warn"] for n in (0, 4, 8)] == [False, True, True] and f(8, stale_after=30)["state"] == "aging"
    s = f(88, 100); assert s["state"] == "stale" and not s["enough"] and "88 days ago" in s["text"] and "13 days of history" in s["text"]          # stale and short are both said
    n = f(1, 20); assert n["label"] == "Insufficient data" and n["warn"]
    e = fr.describe(None, None, 0, 0, date(2026, 12, 27), fr.DEFAULT); u = fr.describe(None, None, 5, 0, date(2026, 12, 27), fr.DEFAULT)
    assert e["state"] == u["state"] == "none" and e["warn"] and "no production records" in e["text"] and "none has a produced quantity" in u["text"]


def test_old_data_is_never_described_as_current(client):
    old, new = make("Old"), make("New", 0)
    n = age(old); d = run(client, old)
    assert d["headline"].startswith(f"No significant changes detected in the latest available data (ending 30 September 2026). Data is {n} days old.") and "is steady" not in d["headline"]
    assert d["freshness"]["state"] == "stale" and d["freshness"]["at_run"] == n and d["next_steps"][-1]["to"] == "/data" and "No immediate action" not in json.dumps(d["next_steps"])
    with SessionLocal() as db:
        db.execute(delete(R).where(R.dataset_id == new)); db.commit()
    new = make("Fresh", age(old) - 1); d = run(client, new)
    assert d["headline"].startswith("Plant performance is steady") and "days old" not in d["headline"] and d["freshness"]["state"] == "current" and not d["freshness"]["warn"]
    breakdown(old); d = run(client, old); assert d["headline"].startswith("In the latest available data (ending 30 September 2026): ") and f"Data is {n} days old." in d["headline"]


def test_every_page_gets_the_same_warning_also_without_a_run(client):
    ds = make("Never run"); n = age(ds)
    a = next(x for x in client.get("/api/datasets").json() if x["id"] == ds)["freshness"]
    pages = [client.get(f"/api/{p}?dataset_id={ds}").json()["dataset"]["freshness"] for p in ("overview", "rankings", f"plants/{pid('Baddi')}/analytics")]
    assert a["state"] == "stale" and a["days_old"] == n and a["warn"] and all(p == a for p in pages) and client.get(f"/api/briefing?dataset_id={ds}").json()["freshness"] == a
    with SessionLocal() as db:
        db.execute(delete(R).where(R.dataset_id == ds, R.date < date(2026, 9, 1))); db.commit()
    s = client.get(f"/api/overview?dataset_id={ds}").json()["dataset"]["freshness"]; assert s["state"] == "stale" and not s["enough"] and "30 days of history" in s["text"]
    d = run(client, ds); assert "not enough history" in d["headline"] and f"{n} days old" in d["headline"] and "Current scores" not in d["headline"] and d["result"]["limits"][0].startswith("The newest data is from")
    with SessionLocal() as db:
        db.execute(update(R).where(R.dataset_id == ds).values(produced_qty=None)); db.commit()
    for x in (client.get(f"/api/overview?dataset_id={ds}").json()["dataset"], client.get(f"/api/rankings?dataset_id={make('Empty', rows=False)}").json()["dataset"]):
        assert x["freshness"]["state"] == "none" and x["freshness"]["warn"]
    d = go(client, "plant_performance", ds); assert d["status"] == "failed" and "produced quantity" in d["error"] and d["freshness"]["state"] == "none"


def test_reports_of_older_versions_are_shown_with_the_age_of_their_data(client):
    ds = make("Legacy"); d = run(client, ds)
    with SessionLocal() as db:
        r = db.get(AutomationRun, d["id"]); r.headline = "Plant performance is steady. No change was larger than normal variation."
        r.result = {k: v for k, v in r.result.items() if k not in ("freshness", "inputs", "changes", "scoring", "plants", "movements", "conditions", "rule_effect", "not_comparable")}; db.commit()
    x = client.get(f"/api/automation-runs/{d['id']}").json()
    assert x["headline"].startswith("No significant changes detected") and x["freshness"]["state"] == "stale" and client.get(f"/api/briefing?dataset_id={ds}").json()["plants"]["headline"] == x["headline"]
    with SessionLocal() as db:
        assert db.get(AutomationRun, d["id"]).headline.startswith("Plant performance is steady")          # what was stored is not rewritten
    n = run(client, ds); assert not n["result"]["changes"]["known"] and "kept no fingerprint" in n["result"]["changes"]["summary"] and not n["result"]["same_data"]


# ---------------- 4, 5: missing data ----------------
def test_missing_data_never_makes_a_plant_look_good(client):
    ds, g = make("Missing"), pid("Guwahati")
    change(ds, "Guwahati", date(2026, 1, 1), date(2026, 12, 31), total_cost=None, rejected_qty=None, capacity_available=None, downtime_hours=None, orders_on_time=None, lead_time_days=None)
    r = client.get(f"/api/rankings?dataset_id={ds}&date_from=2026-09-03&date_to=2026-09-30").json(); p = next(x for x in r["plants"] if x["plant_id"] == g)
    assert p["overall_score"] is None and p["rank"] is None and p["coverage"] == pytest.approx(.25) and p["partial_score"] == pytest.approx(81.0912, abs=1e-3)          # the misleading 81.1 of the audit
    assert p["reliability"]["label"] == "Low coverage — not reliably comparable" and "25%" in p["reliability"]["text"] and "70%" in p["reliability"]["text"]
    assert {m["metric"].split(" (")[0] for m in p["reliability"]["missing"]} >= {"Cost index vs reference", "Quality acceptance rate", "Machine availability", "On-time delivery"}
    assert sorted(x["rank"] for x in r["plants"] if x["rank"]) == [1, 2, 3, 4]
    o = client.get(f"/api/overview?dataset_id={ds}").json(); q = next(x for x in o["plants"] if x["plant_id"] == g)
    assert q["score"] is None and q["coverage"] == pytest.approx(.25) and o["scored_count"] == 4 and o["best"]["plant"].startswith("Malanpur") and o["lowest"]["plant"] != q["plant"]
    a = client.get(f"/api/plants/{g}/analytics?dataset_id={ds}").json(); assert a["result"]["overall_score"] is None and a["result"]["reliability"]["level"] == "low" and all(h["score"] is None for h in a["history"])
    d = run(client, ds); row = next(x for x in d["result"]["tables"][1]["rows"] if x[0].startswith("Guwahati")); assert row[1] == "Not scored" and row[2] == "25%" and "81" not in row[1]
    assert not [f for f in d["result"]["findings"] if f["plant_id"] == g and f["good"]] and any("Only 25%" in x for x in d["result"]["limits"])
    assert client.get(f"/api/export/rankings?dataset_id={ds}&format=csv").status_code == 200
    t = client.post("/api/assistant/ask", json={"question": "Which plant is performing best?", "dataset_id": ds}).text; assert "81.1" not in t


def test_partly_missing_data_is_shown_and_counted_by_record(client):
    ds, b = make("Partial"), pid("Baddi"); change(ds, "Baddi", total_cost=None)
    get = lambda: next(x for x in client.get(f"/api/rankings?dataset_id={ds}&date_from=2026-09-03&date_to=2026-09-30").json()["plants"] if x["plant_id"] == b)
    p = get(); assert p["coverage"] == pytest.approx(.8) and p["rank"] and p["reliability"]["level"] == "partial" and "cost" in p["reliability"]["text"]
    change(ds, "Baddi", date(2026, 9, 3), date(2026, 9, 16), rejected_qty=None, downtime_hours=None)                # half of the days of two more measures
    p = get(); assert .6 < p["coverage"] < .7 and p["overall_score"] is None                                      # a value from half the records is not full coverage
    assert client.put("/api/settings/rules", json={"min_coverage": .6}).json()["rules"]["min_coverage"] == .6 and get()["overall_score"] is not None
    assert client.put("/api/settings/rules", json={"min_coverage": .1}).status_code == 422 and client.put("/api/settings/rules", json={"aging_after": 9, "stale_after": 9}).status_code == 422


# ---------------- 6, 7: what changed ----------------
def test_changed_values_are_noticed_and_named(client):
    ds = make("Changes"); a = run(client, ds); assert "first run" in a["result"]["changes"]["summary"]
    c = run(client, ds)["result"]; assert c["changes"]["nothing"] and c["same_data"] and "No relevant input changed" in c["changes"]["summary"]
    with SessionLocal() as db:                                                    # one value, in an old record
        r = db.scalar(select(R).where(R.dataset_id == ds, R.plant_id == pid("Malanpur"), R.date == date(2026, 2, 3)).limit(1)); r.downtime_hours += 1; db.commit(); one = r.id
    c = run(client, ds)["result"]; x = c["changes"]
    assert not c["same_data"] and x["production"]["changed"] and x["production"]["where"] == ["Malanpur Plant (February 2026)"] and "values of existing records" in x["production"]["text"] and x["scoring"]["changed"] is x["reference"]["changed"] is False
    with SessionLocal() as db:
        db.execute(delete(R).where(R.id == one)); db.commit()
    x = run(client, ds)["result"]["changes"]["production"]; assert "1 record fewer" in x["text"]
    change(ds, None, date(2026, 1, 1), date(2026, 1, 31), target_unit_cost=R.target_unit_cost * 1.5)
    x = run(client, ds)["result"]["changes"]; assert x["reference"]["changed"] and not x["production"]["changed"] and "target cost" in x["reference"]["text"]
    x = go(client, "profit_leakage", ds)["result"]["changes"]; assert x["scoring"]["changed"] is None and "first run" in x["summary"]


def test_the_fingerprint_ignores_order_and_record_numbers(client):
    ds = make("Print"); a = run(client, ds)["result"]["inputs"]; restore(ds); b = run(client, ds)["result"]
    assert b["inputs"]["production"] == a["production"] and b["changes"]["nothing"]


def test_new_weights_are_a_change_of_method_not_of_production(client):
    ds = make("Weights"); a = run(client, ds); w = {"production": 0, "cost": 100, "quality": 0, "capacity": 0, "operational": 0, "delivery": 0, "resource": 0}
    client.put("/api/settings/weights", json={"weights": w}); b = run(client, ds); x = b["result"]["changes"]
    assert x["scoring"]["changed"] and x["production"]["changed"] is False and x["reference"]["changed"] is False and "cost efficiency 20 to 100" in x["scoring"]["text"] and "not what the plants did" in x["scoring"]["text"]
    assert "scoring rules changed" in b["headline"] and not b["result"]["findings"] and not b["result"]["proposals"]
    e = {p["plant_id"]: p for p in b["result"]["rule_effect"]}
    for p in a["result"]["plants"]:
        assert e[p["plant_id"]]["old_rules"] == pytest.approx(p["score"]) and e[p["plant_id"]]["effect"] == pytest.approx(next(q["score"] for q in b["result"]["plants"] if q["plant_id"] == p["plant_id"]) - p["score"])


# ---------------- 8: the rules of a run stay with it ----------------
def test_an_old_run_keeps_its_rules_and_can_be_worked_out_again(client):
    ds = make("Rules"); a = run(client, ds); s = a["result"]["scoring"]
    assert s["weights"]["production"] == 25 and s["version"] == sc.VERSION and s["min_coverage"] == .7 and s["executed_at"] and s["dataset_fingerprint"] == a["result"]["inputs"]["dataset"] and len(s["reference_costs"]) >= 4
    client.put("/api/settings/weights", json={"weights": {"production": 5, "cost": 95}}); breakdown(ds); run(client, ds)
    b = client.get(f"/api/automation-runs/{a['id']}").json()["result"]; assert b == a["result"] and b["scoring"]["weights"]["production"] == 25
    for p in b["plants"]:                                                        # from the stored values, bands and weights alone
        cats = {}
        for m in b["scoring"]["metrics"]:
            if m["key"] in p["metrics"]:
                cats.setdefault(m["category"], []).append((m["share_of_category"], band(p["metrics"][m["key"]]["value"], m["band"], m["points"])))
        w = b["scoring"]["weights"]
        assert sum(w[c] * sum(x * y for x, y in v) / sum(x for x, _ in v) for c, v in cats.items()) / sum(w[c] for c in cats) == pytest.approx(p["score"]) and sum(m["points"] for m in p["metrics"].values()) == pytest.approx(p["score"])


# ---------------- 9: the life of a proposal ----------------
def plans(ds):
    with SessionLocal() as db:
        return [(d.id, d.status, d.evidence, d.history, d.expected_saving, d.actual_saving) for d in db.scalars(select(Decision).where(Decision.dataset_id == ds, Decision.category == "plant_action").order_by(Decision.id))]


def test_a_cleared_problem_is_linked_explained_and_left_to_a_person(client):
    ds = make("Life"); breakdown(ds); run(client, ds); (i, st, ev, hist, *_), = plans(ds)
    assert st == "proposed" and ev["condition"]["status"] == "active" and set(k.split(":")[0] for k in ev["finding_keys"]) == {"machine_availability", "avg_daily_output", "target_achievement"} and "days old" in ev["risk"]
    run(client, ds); assert len(plans(ds)) == 1
    restore(ds); b = run(client, ds); (j, st2, ev2, h2, sav, act), = plans(ds)
    assert (j, st2, sav, act) == (i, "proposed", None, None)                                                         # not approved, closed or counted as a result
    assert {k: v for k, v in ev2.items() if k != "condition"} == {k: v for k, v in ev.items() if k != "condition"} and h2[:len(hist)] == hist          # evidence and history untouched
    c = ev2["condition"]; assert c["status"] == "cleared" and c["run"] == b["id"] and "86.3%" in c["why"] and "87.9% before" in c["why"] and "72.6% when" in c["why"]
    assert b["conditions"][0]["id"] == i and b["conditions"][0]["life"] == "Condition cleared — awaiting review" and f"focus=decision{i}" in b["next_steps"][0]["to"]
    item = next(x for x in client.get(f"/api/approvals?dataset_id={ds}").json()["items"] if x["id"] == i); assert item["life"] == "Condition cleared — awaiting review" and any("no longer show" in t["text"] for t in client.get(f"/api/briefing?dataset_id={ds}").json()["todo"])
    n = len(h2); run(client, ds); assert len(plans(ds)[0][3]) == n                                                    # said once
    breakdown(ds); d = run(client, ds); p = plans(ds); assert len(p) == 1 and p[0][2]["condition"]["status"] == "returned" and d["conditions"][0]["kind"] == "returned"          # the same proposal, not a second one
    restore(ds); run(client, ds)
    assert client.post(f"/api/decisions/{i}/move", json={"status": "closed"}).status_code == 422 and client.post(f"/api/decisions/{i}/move", json={"status": "closed", "reason": "Fixed itself"}).json()["life"] == "Closed"
    breakdown(ds); run(client, ds); p = plans(ds); assert [x[1] for x in p] == ["closed", "proposed"]                      # a problem that comes back after closing is a new proposal


def test_a_problem_that_became_usual_is_not_called_cleared(client):
    ds = make("Usual"); breakdown(ds); run(client, ds)
    with SessionLocal() as db:                                                    # four more weeks exactly as bad: no change any more, but still a problem
        rows = [dict(zip(COLS, r)) for r in db.execute(select(*[getattr(R, c) for c in COLS]).where(R.dataset_id == ds, R.date >= NOW[0]))]
        db.execute(R.__table__.insert(), [{**x, "dataset_id": ds, "date": x["date"] + timedelta(days=28)} for x in rows]); db.commit()
    d = run(client, ds); assert not [f for f in d["result"]["findings"] if f["plant"].startswith("Chengalpattu")] and plans(ds)[0][2]["condition"]["status"] == "active" and not d["conditions"]


def test_missing_data_does_not_clear_a_problem_and_parts_are_said(client):
    ds = make("Parts"); breakdown(ds); run(client, ds); change(ds, "Chengalpattu", downtime_hours=None); run(client, ds)
    assert plans(ds)[0][2]["condition"]["status"] == "active"
    restore(ds); change(ds, "Chengalpattu", downtime_hours=R.downtime_hours * 2); d = run(client, ds)
    assert plans(ds)[0][2]["condition"]["status"] == "partly_cleared" and d["conditions"][0]["kind"] == "partly" and plans(ds)[0][1] == "proposed"


def test_proposals_made_before_this_version_are_followed_too(client):
    ds = make("Before"); breakdown(ds); run(client, ds)
    with SessionLocal() as db:
        d = db.scalar(select(Decision).where(Decision.dataset_id == ds)); d.evidence = {k: v for k, v in d.evidence.items() if k not in ("normal", "condition", "data_age_days")}; db.commit()
    restore(ds); run(client, ds); assert plans(ds)[0][2]["condition"]["status"] == "cleared"


def test_an_approved_problem_that_clears_is_not_a_saving(client):
    ds = make("Approved"); breakdown(ds); run(client, ds); i = plans(ds)[0][0]
    client.post(f"/api/decisions/{i}/move", json={"status": "approved", "owner": "Asha"}); restore(ds); run(client, ds)
    p = plans(ds)[0]; assert p[1] == "approved" and p[2]["condition"]["status"] == "cleared" and p[5] is None
    d = next(x for x in client.get("/api/decisions").json()["items"] if x["id"] == i); assert d["life"] == "Approved" and d["actual_saving"] is None


# ---------------- 10: every part of the score is watched ----------------
def test_every_scored_metric_is_checked_for_change(client):
    from app.services import workflows as W
    scored = {k for c, ms in sc.METRICS.items() for k in ms}
    assert {k for k in scored if k not in sc.METRICS["resource"]} <= set(W.METRICS) and scored <= set(W.judged({"resource": 5}))
    for name, plant, edit, metric in (("Lead", "Malanpur", dict(lead_time_days=R.lead_time_days * 1.4), "lead_time_days"), ("Plan", "Baddi", dict(planned_qty=R.planned_qty * 1.15), "target_achievement"), ("Full", "Malanpur", dict(capacity_available=R.capacity_available * .78), "capacity_utilization")):
        ds = make(name); change(ds, plant, **edit); d = run(client, ds)["result"]
        assert [f["metric"] for f in d["findings"] if f["plant"].startswith(plant) and not f["good"]] == [metric], name
    ds = make("Shaky")                                                              # the same total, but every second day far less
    with SessionLocal() as db:
        for r in db.scalars(select(R).where(R.dataset_id == ds, R.plant_id == pid("Pondicherry"), R.date >= NOW[0])):
            r.produced_qty = r.produced_qty * (1.25 if r.date.toordinal() % 2 else .75)
        db.commit()
    assert "consistency" in [f["metric"] for f in run(client, ds)["result"]["findings"] if not f["good"]]


def test_moved_scores_are_explained_by_kind_and_never_create_a_proposal_alone(client):
    ds = make("Moves"); m = {x["plant"].split()[0]: x for x in run(client, ds)["result"]["movements"]}
    assert m["Guwahati"]["kind"] == "normal_variation" and m["Guwahati"]["change"] == pytest.approx(7.3561, abs=1e-3) and sum(p["points"] for p in m["Guwahati"]["parts"]) == pytest.approx(m["Guwahati"]["change"]) and not plans(ds)
    breakdown(ds); x = next(q for q in run(client, ds)["result"]["movements"] if q["plant"].startswith("Chengalpattu"))
    assert x["kind"] == "deterioration" and "machine availability" in x["text"] and "output against plan" in x["text"] and "got worse" in x["text"]
    restore(ds); change(ds, "Guwahati", rejected_qty=R.rejected_qty * .4, total_cost=R.total_cost * .95); d = run(client, ds)
    x = next(q for q in d["result"]["movements"] if q["plant"].startswith("Guwahati")); assert x["kind"] == "improvement" and "units accepted" in x["text"] and {f["metric"] for f in d["result"]["findings"]} == {"cost_index", "acceptance_rate"} and not d["result"]["proposals"]
    restore(ds); change(ds, "Baddi", orders_on_time=None, lead_time_days=None); d = run(client, ds)["result"]
    x = next(q for q in d["movements"] if q["plant"].startswith("Baddi")); assert x["kind"] == "data_quality" and "not filled in to the same extent" in x["text"]


# ---------------- 11, 12: nothing else moved ----------------
def test_scores_of_complete_data_are_unchanged(client):
    ds = make("Same"); d = run(client, ds)["result"]; audit = {"Chengalpattu": (69.070244, 72.720701), "Malanpur": (78.185318, 79.519156), "Baddi": (70.087704, 72.729449), "Pondicherry": (74.622012, 75.638358), "Guwahati": (60.327760, 59.079191)}
    ov = {p["plant_id"]: p["score"] for p in client.get(f"/api/overview?dataset_id={ds}").json()["plants"]}
    for n, (w, y) in audit.items():
        i = pid(n); p = next(x for x in d["plants"] if x["plant_id"] == i)
        assert p["score"] == pytest.approx(w, abs=1e-6) == pytest.approx(by_hand(ds, i, *NOW), abs=1e-6) and ov[i] == pytest.approx(y, abs=1e-6) == pytest.approx(by_hand(ds, i, date(2026, 1, 1), date(2026, 9, 30)), abs=1e-6)
        assert p["before"]["score"] == pytest.approx(by_hand(ds, i, *BEFORE)) and p["coverage"] == 1.0


def test_a_small_drop_is_reported_but_not_sent_and_a_tiny_one_is_not_reported(client):
    ds = make("Six"); change(ds, "Chengalpattu", produced_qty=R.produced_qty * .94, rejected_qty=R.rejected_qty * .94, total_cost=R.total_cost * .94); d = run(client, ds)["result"]
    assert "avg_daily_output" in [f["metric"] for f in d["findings"]] and not d["proposals"]
    ds = make("Three"); change(ds, "Chengalpattu", produced_qty=R.produced_qty * .97, rejected_qty=R.rejected_qty * .97, total_cost=R.total_cost * .97); assert not run(client, ds)["result"]["findings"]


def test_the_comparison_helpers_without_a_database():
    assert pv.movement({"plant_id": 1, "plant": "A", "score": None, "metrics": {}}, {"score": 50, "metrics": {}}, [])["kind"] == "data_quality" and pv.movement({"plant_id": 1}, None, []) is None
