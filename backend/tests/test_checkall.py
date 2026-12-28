"""One button for every check: it starts each once, keeps rights and switches, and shows nothing that no run has found."""
import pytest
from sqlalchemy import delete, func, select, update

from app.database import SessionLocal
from app.models import AutomationEvent, AutomationRun, Decision, Investigation, InvestigationLog
from app.services import automation as au
from app.services import checkall as ca

pytestmark = pytest.mark.filterwarnings("ignore")


@pytest.fixture(scope="module")
def ds(client):
    return next(d["id"] for d in client.get("/api/datasets").json() if "Five-plant" in d["name"])


@pytest.fixture(scope="module", autouse=True)
def tidy(client):
    """The runs and proposals made here are removed again: other tests look at the first run of a check."""
    with SessionLocal() as db:
        r0, d0, i0 = (db.scalar(select(func.max(m.id))) or 0 for m in (AutomationRun, Decision, Investigation))
    yield
    with SessionLocal() as db:
        db.execute(delete(InvestigationLog).where(InvestigationLog.investigation_id > i0))
        for m, n in ((Investigation, i0), (Decision, d0), (AutomationRun, r0)):
            for x in db.scalars(select(m).where(m.id > n)):
                db.delete(x)
            db.flush()
        db.commit()


@pytest.fixture(autouse=True)
def quiet(client):
    with SessionLocal() as db:
        db.execute(update(AutomationRun).where(AutomationRun.status.in_(("queued", "running"))).values(status="failed"))
        db.execute(update(AutomationEvent).where(AutomationEvent.processed_at.is_(None)).values(processed_at=au.now_utc())); db.commit()
    yield
    with SessionLocal() as db:
        db.execute(update(AutomationRun).where(AutomationRun.status.in_(("queued", "running"))).values(status="failed", dedupe_key=AutomationRun.dedupe_key + "x")); db.commit()


view = lambda client, ds: client.get(f"/api/automation-check?dataset_id={ds}").json()
press = lambda client, ds: client.post("/api/automation-check", json={"dataset_id": ds}).json()


def test_one_press_runs_every_check_once_and_shows_only_what_they_found(client, ds):
    with SessionLocal() as db:
        yes = db.query(Decision).filter(Decision.status == "approved").count()
    a = press(client, ds)
    want = [k for k, w in au.workflows().items() if w.listed and w.manual and k not in ca.REPORTS]
    assert a["started"] and a["state"] == "running" and a["done"] == 0 and a["total"] == len(want)
    b = press(client, ds)
    assert not b["started"] and b["total"] == a["total"]                                         # pressed twice: still one set
    au.ENGINE.tick(inline=True)
    d = view(client, ds)
    assert d["state"] == "done" and d["done"] == d["total"] and not d["failed"] and d["finished_at"]
    assert 1 <= len(d["top"]) <= ca.TOP and len({t["key"] for t in d["top"]}) == len(d["top"])
    for t in d["top"]:                                                                            # word for word a finding of that run, and never a good one
        f = next(f for f in client.get(f"/api/automation-runs/{t['run_id']}").json()["result"]["findings"] if f["title"] == t["title"])
        assert not f["good"] and (t["text"] is None or t["text"] == f["evidence"][0]) and t["per_month"] == f["impact_per_month"]
    listed = {k for k, w in au.workflows().items() if w.listed}
    assert {t["key"] for t in d["top"]} | {r["key"] for r in d["rest"]} == listed and not {t["key"] for t in d["top"]} & {r["key"] for r in d["rest"]}      # nothing is lost
    with SessionLocal() as db:
        assert db.query(Decision).filter(Decision.status == "approved").count() == yes            # it approves nothing


def test_stock_that_runs_out_comes_first(client, ds):
    if view(client, ds)["state"] != "done":
        press(client, ds); au.ENGINE.tick(inline=True)
    d = view(client, ds)
    s = client.get(f"/api/stock?dataset_id={ds}").json()
    short = [i for i in s["items"] if i["status"] == "urgent"] if s["enough"] else []
    assert (d["top"][0]["label"] == "Act soon") == bool(short)


def test_a_check_that_is_off_stays_off_and_a_failure_is_named(client, ds, monkeypatch):
    client.put("/api/automations/sustainability", json={"enabled": False})
    try:
        n = view(client, ds)["total"]
        d = press(client, ds)
        with SessionLocal() as db:
            assert "sustainability" not in {r.automation for r in ca._batch(db, ds)}
        wf = au.workflows()["stock_watch"]
        def broken(_):
            raise RuntimeError("broken on purpose")
        import dataclasses
        monkeypatch.setitem(au.workflows(), "stock_watch", dataclasses.replace(wf, steps=[dataclasses.replace(s, fn=broken, attempts=1) for s in wf.steps]))
        au.ENGINE.tick(inline=True)
        d = view(client, ds)
        assert d["state"] == "done" and [f["name"] for f in d["failed"]] == [wf.name] and d["paused"] >= 1 and d["total"] <= n
        assert next(r for r in d["rest"] if r["key"] == "sustainability")["on"] is False
    finally:
        client.put("/api/automations/sustainability", json={"enabled": True})


def test_a_person_sees_and_starts_only_what_the_role_allows(client, ds):
    with SessionLocal() as db:
        few = ["plant_performance", "data_quality"]
        d = ca.view(db, ds, few)
        assert {x["key"] for x in d["top"] + d["rest"]} == set(few)
    from app.services import access as ac
    assert ac.rule_for("POST", "/api/automation-check")[1:3] != ac.rule_for("GET", "/api/automation-check")[1:3]
    assert ac.rule_for("POST", "/api/automation-check")[2] == "run_automations"
