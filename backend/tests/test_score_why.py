"""Why is a score what it is? The three questions a reader asked before trusting the ranking, answered from the records and checked by hand."""
import pytest
from sqlalchemy import delete, select, update

from app.database import SessionLocal
from app.models import ProductionRecord as R
from app.models import Setting
from app.services import access as AC
from app.services import governance as G
from app.services import whyscore as wy
from tests.test_audit_fixes import make, pid
from tests.test_governance import H, ask, plants  # noqa: F401

THREE = """There are three questions I would want the application to answer before trusting this ranking:

1. Why is delivery only 24.8? Which underlying delivery metrics are responsible?
2. Why is operational performance 36.3? Is it downtime, machine availability, maintenance, or something else?
3. Why is quality 32.0? Are rejection rates, defective units, or accepted production driving this result?"""


@pytest.fixture(scope="module")
def keys(client, plants):
    r = client.post("/api/access/users", json={"name": "Wasim Admin", "role": "Administrator", "plant_ids": []}); assert r.status_code == 201
    k = client.post("/api/access/users", json={"name": "Wanda Plant", "role": "Plant Manager", "plant_ids": [plants["Baddi"]]}).json()["access_key"]
    assert client.put("/api/access/policy", json={"enabled": True}).status_code == 200
    yield {"Plant": k}
    with SessionLocal() as db:
        db.delete(db.get(Setting, "governance")); db.commit()


@pytest.fixture(autouse=True)
def _open(request, client):
    G.LIMITER.seen.clear()
    with SessionLocal() as db:
        if row := db.get(Setting, "governance"):
            row.value = {**row.value, "enabled": "keys" in request.fixturenames}; db.commit()


@pytest.fixture(scope="module")
def ds(client):
    return make("Why")


@pytest.fixture(scope="module")
def g(client, ds):
    """Guwahati's totals, added up here row by row."""
    with SessionLocal() as db:
        rs = db.scalars(select(R).where(R.dataset_id == ds, R.plant_id == pid("Guwahati"))).all()
        return {k: sum(getattr(r, k) for r in rs) for k in ("orders_completed", "orders_on_time", "downtime_hours", "maintenance_downtime_hours", "scheduled_hours", "rejected_qty", "produced_qty")}


def test_the_three_questions_exactly_as_asked(client, ds, g):
    a = ask(client, ds, THREE); d, o, q = a["parts"]
    assert "3 questions" in a["headline"] and all(x["intent"] == "score_why" and "Guwahati Plant" in x["headline"] and "only one with this score" in x["points"][0] for x in (d, o, q))
    late = g["orders_completed"] - g["orders_on_time"]; assert late == 525 and "24.8 out of 100" in d["headline"] and "orders on time (84.9%)" in d["headline"] and f"{late:.0f} of 3,481 orders were late (15.1%)" in " ".join(d["points"])
    m = g["maintenance_downtime_hours"] / g["downtime_hours"]; other = g["downtime_hours"] - g["maintenance_downtime_hours"]
    t = " ".join(o["points"]); assert f"({m * 100:.1f}%)" in t and f"{other:,.0f} hours" in t and "same fact" in t and f"the score would be {((1 - other / g['scheduled_hours']) - .8) / .17 * 100:.1f}" in t and any("reason is not recorded" in x for x in o["missing"])
    t = " ".join(q["points"]); assert f"{g['rejected_qty']:,.0f} of {g['produced_qty']:,.0f} units were rejected (3.56%)" in t and "one fact, not two causes" in t and "volume made does not count" in t and any("not the kind of defect" in x for x in q["missing"])


def test_points_add_up_and_match_the_ranking(client, ds):
    r = client.get(f"/api/rankings?dataset_id={ds}").json()
    for p in r["plants"]:
        lost = 0
        for c in wy.CATS:
            x = client.get(f"/api/score-why?dataset_id={ds}&plant_id={p['plant_id']}&category={c}").json()["categories"][0]
            assert x["score"] == pytest.approx(p["categories"][c]["score"]) and 100 - sum(m["lost"] for m in x["measures"]) == pytest.approx(x["score"]); lost += x["lost"]
        assert 100 - lost == pytest.approx(p["overall_score"])


def test_the_like_for_like_comparison_by_hand(client, ds):
    s = client.get(f"/api/score-why?dataset_id={ds}&plant_id={pid('Guwahati')}&category=quality").json()["categories"][0]["split"]
    with SessionLocal() as db:
        rs, me = db.scalars(select(R).where(R.dataset_id == ds)).all(), pid("Guwahati")
    own = {}; rest = {}
    for r in rs:
        x = (own if r.plant_id == me else rest).setdefault(r.product_id, [0, 0]); x[0] += r.rejected_qty; x[1] += r.produced_qty
    assert s["same_products"] == pytest.approx(sum(own[p][1] * rest[p][0] / rest[p][1] for p in own) / sum(own[p][1] for p in own)) and s["months_worse"] == s["months_compared"] == 9


def test_filters_change_the_answer_and_a_wrong_number_is_pointed_out(client, ds):
    q = f"/api/score-why?dataset_id={ds}&plant_id={pid('Guwahati')}&category=delivery"
    a, b = client.get(q).json(), client.get(q + "&date_from=2026-09-01&date_to=2026-09-30").json(); assert a["categories"][0]["score"] != b["categories"][0]["score"] and b["from"] == "2026-09-01"
    x = ask(client, ds, "Why is delivery 24.8 at Malanpur?"); assert "Malanpur" in x["headline"] and "You mentioned 24.8" in " ".join(x["missing"])
    x = ask(client, ds, "Why is the delivery score low?"); assert "Which plant" in x["headline"] and x["suggestions"]


def test_other_questions_keep_their_own_engine(client, ds):
    for q, i in (("Why did delivery performance fall at Baddi in August?", "why"), ("Why is Guwahati ranked last?", "compare"), ("What is the reject rate at Baddi?", "value"), ("Which plant is performing best?", "ranking")):
        assert ask(client, ds, q)["intent"] == i, q
    assert not wy.asked("deliver 5000 cinthol to mumbai by 24.8") and not wy.asked("why is quality cost 24.8% higher")


def test_what_is_not_recorded_is_said_not_guessed(client):
    n = make("Gaps"); p = pid("Guwahati")
    with SessionLocal() as db:
        db.execute(update(R).where(R.dataset_id == n).values(maintenance_downtime_hours=None)); db.execute(update(R).where(R.dataset_id == n, R.plant_id == p).values(rejected_qty=None)); db.commit()
    x = client.get(f"/api/score-why?dataset_id={n}&plant_id={p}&category=operational").json()["categories"][0]; assert not any("Maintenance is" in t for t in x["points"]) and any("How much of the downtime was maintenance" in t for t in x["unknown"])
    x = client.get(f"/api/score-why?dataset_id={n}&plant_id={p}&category=quality").json()["categories"][0]; assert x["score"] is None and "has no score" in x["headline"]
    with SessionLocal() as db:
        db.execute(delete(R).where(R.dataset_id == n, R.plant_id != p)); db.commit()
    x = client.get(f"/api/score-why?dataset_id={n}&plant_id={p}&category=delivery").json()["categories"][0]; assert x["score"] and not any("other plants" in t for t in x["points"])
    assert client.get(f"/api/score-why?dataset_id={n}&plant_id=99999&category=delivery").status_code == 404 and client.get(f"/api/score-why?dataset_id={n}&plant_id={p}&category=salary").status_code == 422


def test_access(client, ds, keys, plants):
    u = f"/api/score-why?dataset_id={ds}&category=delivery&plant_id="
    assert client.get(u + str(plants["Baddi"])).status_code == 401 and client.get(u + str(plants["Baddi"]), headers=H(keys["Plant"])).status_code == 200 and client.get(u + str(plants["Malanpur"]), headers=H(keys["Plant"])).status_code == 403
    a = ask(client, ds, "Why is delivery performance at Malanpur 81.2?", keys["Plant"]); assert a["governance"]["category"] == "restricted" and "81.2" not in a["headline"]
    assert "explain_score" in AC.TOOLSET


def test_joining_parts_does_not_hide_a_forbidden_one():
    p, over = G.split(THREE, 4, wy.belongs); assert len(p) == 3 and not over
    p, _ = G.split("Why is quality 32.0? What is Ramesh's salary?", 4, wy.belongs); assert len(p) == 2
