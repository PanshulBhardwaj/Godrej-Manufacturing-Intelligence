"""Every change of business data leaves one entry in the audit log, stored together with the change: who, what, the old and the new values, the result.

`story` uses the app once from beginning to end and keeps, for every request, the entries it wrote and what each database commit contained.
A new route that changes something fails test_every_route_that_changes_something_is_accounted_for until it is part of the story, or is on EXEMPT with a reason."""
import io
import json
import re
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, select

from app import models as m
from app.config import get_settings
from app.database import Base, SessionLocal, engine
from app.main import app
from app.services import automation as au
from app.services import access as ac
from app.services import backup
from app.services import governance as G
from app.services import logistics as lg
from tests.small import MON, Small, freeze
from tests.test_operations import NET

PW, PW2 = "correct horse 7 battery", "another horse 8 battery"
CALC = "works something out and keeps only the result, with the name of the person in it. No business data changes"
READS = "only calculates or checks. Nothing is stored"
EXEMPT = {
    "PUT /api/me/tour": "how far a person is with the guided tour. Personal, not business data (test_tour.py requires that it leaves no entry)",
    "POST /api/allocation/evaluate": READS, "POST /api/robustness/selection": READS, "POST /api/uploads/{uid}/validation-report": READS,
    "POST /api/business-data/{kind}/{uid}/check": READS, "POST /api/business-data/{kind}/{uid}/report": READS,
    "POST /api/uploads/{uid}/validate": "keeps the column choices of a file that is not imported yet. The upload and the import have entries",
    "POST /api/replays": CALC, "POST /api/what-if": CALC, "POST /api/backtests": CALC, "POST /api/scenarios/outage": CALC, "POST /api/optimizations": CALC, "POST /api/recommendations": CALC,
    "POST /api/assistant/ask": "questions have their own record (agent_runs). Refused ones do have an entry",
}
# working tables: written by the machinery, or a record of their own
MACHINERY = {"automation_events", "automation_runs", "automation_steps", "agent_runs", "conversation_turns", "app_sessions", "capacity_locks", "integration_runs", "audit_log"}
WRITE = re.compile(r'\s*(?:insert\s+into|update|delete\s+from)\s+"?(\w+)', re.I)


def entries(after=0, action=None):
    with SessionLocal() as db:
        q = select(m.AuditLog).where(m.AuditLog.id > after).order_by(m.AuditLog.id)
        return list(db.scalars(q.where(m.AuditLog.action == action) if action else q))


def newest():
    with SessionLocal() as db:
        return db.scalar(select(func.max(m.AuditLog.id))) or 0


class Story:
    def __init__(self, client):
        self.client, self.steps, self.commits = client, [], []
        self.paths = [(k.upper(), p, re.compile("^" + re.sub(r"\\{\w+\\}|\{\w+\}", "[^/]+", p) + "$")) for p, ops in app.openapi()["paths"].items() for k in ops if k in ("post", "put", "patch", "delete")]
        self.paths.sort(key=lambda x: x[1].count("{"))

    def written(self, conn, _cur, sql, *_):
        w = WRITE.match(sql)
        if w and "last_seen" not in sql.split("WHERE")[0]:
            conn.info.setdefault("story", set()).add(w[1].lower())

    def committed(self, conn):
        self.commits.append(conn.info.pop("story", set()))

    def undone(self, conn):
        conn.info.pop("story", None)

    def __call__(self, method, path, body=None, want=(200, 201, 202, 204), **kw):
        last = newest(); self.commits = []
        r = (kw.pop("client", None) or self.client).request(method, "/api" + path, **({"json": body} if body is not None else {}), **kw)
        commits, self.commits = self.commits, []
        assert r.status_code in (want if isinstance(want, tuple) else (want,)), (method, path, r.status_code, r.text[:600])
        t = next(p for k, p, rx in self.paths if k == method and rx.match("/api" + path.split("?")[0]))
        self.steps.append((f"{method} {t}", r, entries(last), commits))
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else None

    def of(self, route):
        return [e for k, _, es, _ in self.steps if k == route for e in es]

    def one(self, route, action):
        return next(e for e in self.of(route) if e.action == action)


@pytest.fixture(scope="module")
def story(client, tmp_path_factory):
    s, mp, w = Story(client), pytest.MonkeyPatch(), None
    hooks = (("before_cursor_execute", s.written), ("commit", s.committed), ("rollback", s.undone))
    for k, f in hooks:
        event.listen(engine, k, f)
    try:
        freeze(mp); w = Small(); mp.setattr(backup, "make", lambda: Path("copy.db"))
        _tell(s, w, mp, tmp_path_factory.mktemp("drop"))
        yield s
    finally:
        for k, f in hooks:
            event.remove(engine, k, f)
        mp.undo()
        if w:
            _clear(w)


def _tell(s, w, mp, drop):
    q = f"?dataset_id={w.ds}"
    # plants, products, freight, prices
    p = s("POST", "/master/plants", {"code": "AU-1", "name": "Audit Plant", "registered_capacity_units_per_day": 100})["id"]
    s("PATCH", f"/master/plants/{p}", {"registered_capacity_units_per_day": 250, "notes": "Second line"})
    s("PUT", f"/master/plants/{p}/profile", {"address": "Road 1", "latitude": 20.5, "longitude": 75.5}); s("PUT", f"/master/plants/{p}/profile", {"address": "Road 2"})
    s("POST", f"/master/plants/{p}/lifecycle", {"action": "deactivate"})
    cat = s("POST", "/master/categories?name=Audit%20Category")["id"]
    pr = s("POST", "/master/products", {"code": "AUP", "name": "Audit Soap", "category_id": cat})["id"]
    s("PATCH", f"/master/products/{pr}", {"min_acceptance_pct": 97.5})
    c = s("POST", "/master/compatibility", {"plant_id": p, "product_id": pr, "daily_capacity_units": 80})["id"]
    s("PATCH", f"/master/compatibility/{c}", {"daily_capacity_units": 90})
    d = s("POST", "/destinations", {"name": "Audit City", "latitude": 21, "longitude": 76})["id"]
    s("PUT", "/logistics/lane", {"plant_id": p, "destination_id": d, "distance_km": 50, "freight_per_truck": 900, "transit_days": 1}); s("DELETE", f"/logistics/lane?plant_id={p}&destination_id={d}")
    with SessionLocal() as db:
        old = lg.get_assumptions(db)
    s("PUT", "/logistics/assumptions", {"km_per_day": old["km_per_day"] + 10}); s("PUT", "/logistics/assumptions", {"km_per_day": old["km_per_day"]})
    s("PUT", "/logistics/public-rates", {"on": False}); s("PUT", "/logistics/public-rates", {"on": True})
    s("PUT", f"/products/{pr}/economics", {"net_selling_price": 42.5}); s("PUT", f"/datasets/{w.ds}/order-book?complete=false"); s("PUT", f"/datasets/{w.ds}/order-book?complete=true")
    s("PUT", "/calendar", {"closed": ["2028-01-26"]}); s("PUT", "/calendar", {"closed": []})
    # settings
    wts = s.client.get("/api/settings/weights").json()
    s("PUT", "/settings/weights", {"weights": {**wts["weights"], "quality": 1}}); s("PUT", "/settings/weights", {"weights": wts["defaults"]})
    s("PUT", "/settings/rules", {"aging_after": 4}); s("PUT", "/settings/rules", {"aging_after": s.client.get("/api/settings/rules").json()["defaults"]["aging_after"]})
    s("PUT", "/settings/severity", {"levels": {"order_overdue": "high"}}); s("PUT", "/settings/severity", {"levels": {"order_overdue": "critical"}})
    k, v = next(iter(_factors().items()))
    s("PUT", "/sustainability/factors", {k: {"value": 1.23, "source": "Test report"}}); s("PUT", "/sustainability/factors", {k: {"value": v["value"], "source": v["source"]}})
    s("PUT", "/sustainability/mode", {"mode": "sustainable", "carbon_price": 100}); s("PUT", "/sustainability/mode", {"mode": "profit", "carbon_price": 0})
    s("PUT", "/manpower/setup", {"min_group": 6}); s("PUT", "/manpower/setup", {"min_group": 5})
    s("PUT", "/root-cause/assumptions", {"key": "late_order_cost", "value": 500, "basis": "Finance note 1"}); s("PUT", "/root-cause/assumptions", {"key": "late_order_cost", "value": None, "basis": "Withdrawn again"})
    rid = s.client.get("/api/root-cause/reasons").json()["domains"][0]["reasons"][0]
    s("PUT", "/root-cause/reasons", {"domain": "downtime", "id": rid["id"], "label": "Audit label"}); s("PUT", "/root-cause/reasons", {"domain": "downtime", "id": rid["id"], "label": rid["label"]})
    s("PUT", "/notifications", {"enabled": False, "to": ["plant@example.com"]}); s("PUT", "/notifications", {"enabled": False, "to": []})
    s("POST", "/system/backup")
    # set-up lists
    ln = s("POST", f"/setup/lines{q}", {"plant_id": p, "code": "AL1", "name": "Audit line"})["id"]
    s("PUT", f"/setup/lines/{ln}{q}", {"name": "Audit line 2"}); s("DELETE", f"/setup/lines/{ln}{q}")
    s("POST", f"/setup/materials/file{q}", files={"file": ("m.csv", b"Code,Name,Unit\nAM1,Audit powder,kg\n")}, data={"save": "true"})
    s("PUT", "/setup-rules", {"changeover_minutes": 15}); s("PUT", "/setup-rules", {"clear_changeover": True})
    # orders and what follows from them
    o = {"dataset_id": w.ds, "product_id": w.p1, "destination_id": w.city, "quantity": 500, "start_date": str(MON), "due_date": str(MON + timedelta(days=20))}
    a, b = s("POST", "/orders", o)["id"], s("POST", "/orders", {**o, "quantity": 600})["id"]
    s("POST", f"/orders/{a}/approve", {}); s("POST", f"/orders/{b}/status", {"status": "rejected", "reason": "Too dear"}); s("POST", f"/orders/{a}/status", {"status": "cancelled", "reason": "Customer left"})
    s("POST", f"/setup-example{q}"); s("DELETE", f"/setup-example{q}")
    net = next(x["id"] for x in s.client.get("/api/datasets").json() if x["name"] == NET)
    s("POST", f"/replay-example?dataset_id={net}")
    op = next(x for x in s.client.get(f"/api/profit/opportunities?dataset_id={net}").json()["items"] if x["kind"] != "manpower")
    dec = s("POST", f"/decisions?dataset_id={net}", {"opportunity_id": op["id"], "title": op["title"]})["id"]
    for st, more in (("approved", {}), ("in_progress", {}), ("completed", {"actual_saving": 1000})):
        s("POST", f"/decisions/{dec}/move", {"status": st, **more})
    s("POST", f"/decisions/{dec}/outcome", {"basis": "finance", "actual_saving": 900})
    s("POST", f"/decisions/{dec}/verify", {"baseline_cost": 5000, "actual_cost": 4000, "period_from": "2027-11-01", "period_to": "2027-12-01", "evidence": "Ledger of December 2027"})
    wi = s("POST", "/what-if", {"dataset_id": w.ds, "scenarios": [{"name": "Rush", "cases": [{"type": "rush_order", "product_id": w.p1, "destination_id": w.city, "quantity": 700, "due_date": str(MON + timedelta(days=20))}]}]})
    s("POST", f"/what-if/{wi['id']}/propose", {"scenario": 0})
    s("POST", f"/maximise?dataset_id={net}", {}); s("POST", f"/investments?dataset_id={w.ds}", {"options": [{"name": "Robot", "type": "automation", "capex": 1000, "saving": 500}]})
    # files
    csv = lambda day, n: f"Date,Plant,Product,Output,Total Cost\n{day},Small Works A,Small Soap,{n},9500\n".encode()
    up = lambda t: s("POST", "/uploads", files={"file": ("secret-content.csv", t)})["upload_id"]
    mm = {"date": "Date", "plant": "Plant", "product": "Product", "produced_qty": "Output", "total_cost": "Total Cost"}
    imp = s("POST", f"/uploads/{up(csv('2027-06-01', 1000))}/import", {"mapping": mm, "dataset_name": "Audited import", "data_type": "simulated"})
    s("POST", f"/uploads/{up(csv('2027-06-02', 1100) + b'2027-06-02,Brand New Works,Small Soap,5,50' + bytes([10]))}/import", {"mapping": mm, "dataset_name": "", "data_type": "simulated", "append_to_dataset_id": imp["dataset_id"], "create_missing_master": True})
    v = s.client.get(f"/api/datasets/{imp['dataset_id']}/versions").json()[0]["id"]
    s("POST", f"/versions/{v}/undo", {"reason": "Wrong month"})
    days = "".join(f"D{n},Small Works A,AM-1,,,,2027-12-{n + 1:02d} 08:00,2027-12-{n + 1:02d} 11:00,,Unplanned,Mechanical failure,High\n" for n in range(20))
    u = up(("Downtime event ID,Plant,Machine ID,Production line,Product,Production order,Start,End,Duration (minutes),Planned,Primary reason,Severity\n" + days).encode())
    with SessionLocal() as db:
        db.query(m.ProductionRecord).filter(m.ProductionRecord.dataset_id == w.ds, m.ProductionRecord.plant_id == w.a).update({"downtime_hours": 3}); db.commit()
    g = {f: x["column"] for f, x in s.client.get(f"/api/business-data/downtime/{u}").json()["suggestions"].items()}
    s("POST", f"/business-data/downtime/{u}/import", {"mapping": g, "dataset_id": w.ds, "approved": ["new_machines"]})
    with SessionLocal() as db:
        mach = db.scalar(select(m.Machine.id).where(m.Machine.code == "AM-1"))
    s("PUT", f"/root-cause/machines/{mach}", {"hours_per_day": 20})
    # investigation
    fi = next(x for x in s.client.get(f"/api/root-cause{q}").json()["findings"] if x["kind"] == "machine")
    i = s("POST", f"/investigations{q}", {"finding": fi["key"]})["id"]
    s("PATCH", f"/investigations/{i}", {"owner": "Asha", "note": "Looked at it"}); s("POST", f"/investigations/{i}/move", {"status": "under_investigation"})
    s("POST", f"/investigations/{i}/cause", {"text": "Worn bearing", "level": "confirmed", "proof": "Opened and measured"})
    dd = s("POST", f"/investigations/{i}/action", {"action": "Replace the bearing", "cut": 0.3})["decision"]["id"]
    s("POST", f"/decisions/{dd}/move", {"status": "approved"}); s("POST", f"/investigations/{i}/move", {"status": "in_progress"})
    mp.setattr("app.services.investigate.evaluate", lambda *_: {k: 1 for k in ("before", "after", "change", "days", "from", "to", "confidence", "other_changes")} | {"state": "measured", "improved": True, "text": "Better."})
    s("POST", f"/investigations/{i}/move", {"status": "monitoring", "on": "2028-01-02"}); s("POST", f"/investigations/{i}/verify", {})
    # order inbox and automations
    x = {"dataset_id": w.ds, "product": "Small Soap", "destination": "Nowhere", "quantity": 100, "due_date": str(MON + timedelta(days=15)), "reference": "PO-77", "customer": "Shop"}
    n = s("POST", "/order-inbox", x)["id"]; s("PUT", f"/order-inbox/{n}", {**{k: x[k] for k in ("product", "quantity", "due_date")}, "destination": "Smallville"})
    s("POST", f"/order-inbox/upload{q}", files={"file": ("o.csv", f"product,destination,quantity,due date,reference\nSmall Soap,Smallville,50,{MON + timedelta(days=15)},R1\n".encode())})
    s("PUT", "/automations/stock_watch", {"enabled": False}); s("PUT", "/automations/stock_watch", {"enabled": True})
    run = s("POST", "/automations/data_quality/run", {"dataset_id": w.ds})["id"]; s("POST", f"/automation-runs/{run}/cancel"); s("POST", "/automation-check", {"dataset_id": w.ds})
    for _ in range(12):
        au.ENGINE.tick(inline=True)
    # connections
    mp.setattr(get_settings(), "integration_folder", str(drop)); (drop / "in").mkdir(); (drop / "in" / "s.csv").write_text("date,product,units\n2027-01-05,Small Soap,7\n")
    con = {"name": "Audit ERP", "system": "erp", "adapter": "folder", "kind": "sales", "address": "in", "dataset_id": w.ds, "enabled": False}
    n = s("POST", "/integrations", con)["id"]; s("PUT", f"/integrations/{n}", {**con, "enabled": True}); assert s("POST", f"/integrations/{n}/sync", {})["status"] == "imported"; s("DELETE", f"/integrations/{n}")
    # a question, whose record can be deleted
    s.client.post("/api/assistant/ask", json={"question": "What is the reject rate?", "dataset_id": net, "ai": False}); s("DELETE", f"/assistant/conversations/{s.client.get('/api/assistant/conversations').json()[0]['id']}")
    s("POST", "/admin/reset-demo", {})
    # people, last: from here on the app needs a sign-in
    adm = s("POST", "/access/users", {"name": "Auditor Root", "role": "Administrator", "password": PW}); s.secret = [PW, PW2, adm["access_key"]]
    use = s("POST", "/access/users", {"name": "Auditor Ravi", "role": "Plant Manager", "plant_ids": [w.a]})
    k = s("PATCH", f"/access/users/{use['id']}", {"role": "CEO / Executive", "plant_ids": [], "new_key": True}); s.secret += [use["access_key"], k["access_key"]]
    s("PATCH", f"/access/users/{use['id']}", {"datasets": [w.ds]}); s("PATCH", f"/access/users/{use['id']}", {"all_datasets": True, "password": PW2})
    s("PUT", "/access/policy", {"enabled": True})
    try:
        G.LIMITER.seen.clear(); web, h = TestClient(app), {"X-Requested-With": "gmi"}
        s("POST", "/auth/login", {"name": "Auditor Root", "password": PW}, client=web); s.secret.append(web.cookies["gmi_session"])
        s("POST", "/me/password", {"current": PW, "new": PW2}, client=web, headers=h)
        s("POST", "/auth/login", {"name": "Auditor Root", "password": PW2}, client=web); s.secret.append(web.cookies["gmi_session"]); s("POST", "/auth/logout", client=web)
    finally:
        with SessionLocal() as db:
            db.delete(db.get(m.Setting, "governance")); db.commit()


def _clear(w):
    """The other tests find the database as it was."""
    with SessionLocal() as db:
        out = lambda t, *where: db.execute(delete(t).where(*where))
        ids = lambda t, *where: list(db.scalars(select(t.id).where(*where)))
        extra, made, soap = ids(m.Dataset, m.Dataset.name == "Audited import"), ids(m.Plant, m.Plant.name.in_(("Audit Plant", "Brand New Works"))), ids(m.Product, m.Product.name == "Audit Soap")
        iv = ids(m.Investigation, m.Investigation.dataset_id == w.ds)
        out(m.InvestigationLog, m.InvestigationLog.investigation_id.in_(iv)); out(m.Investigation, m.Investigation.id.in_(iv)); out(m.Integration, m.Integration.dataset_id == w.ds)
        out(m.PastOrder, m.PastOrder.reference.like("EXAMPLE-%"))
        ups = ids(m.UploadBatch, m.UploadBatch.dataset_id.in_([*extra, w.ds])); out(m.DataCorrection, m.DataCorrection.upload_id.in_(ups))
        out(m.AutomationStep, m.AutomationStep.run_id.in_(ids(m.AutomationRun, m.AutomationRun.dataset_id.in_(extra))))
        for t in reversed(Base.metadata.sorted_tables):
            if "dataset_id" in t.c and extra:
                out(t, t.c.dataset_id.in_(extra))
        out(m.Dataset, m.Dataset.id.in_(extra)); db.commit()
        out(m.DowntimeEvent, m.DowntimeEvent.dataset_id == w.ds); out(m.Machine, m.Machine.code == "AM-1")
        out(m.PlantProduct, m.PlantProduct.plant_id.in_(made)); out(m.PlantProfile, m.PlantProfile.plant_id.in_(made)); out(m.ProductEconomics, m.ProductEconomics.product_id.in_(soap)); db.commit()
    w.remove()
    with SessionLocal() as db:
        db.execute(delete(m.Plant).where(m.Plant.id.in_(made))); db.execute(delete(m.Product).where(m.Product.id.in_(soap)))
        db.execute(delete(m.ProductCategory).where(m.ProductCategory.name == "Audit Category")); db.execute(delete(m.Destination).where(m.Destination.name == "Audit City")); db.commit()


def _factors():
    from app.services import green
    with SessionLocal() as db:
        return green.factors(db)


# ---------------- the whole app ----------------
def test_every_route_that_changes_something_is_accounted_for(story):
    routes, done = {f"{k} {p}" for k, p, _ in story.paths}, {k for k, *_ in story.steps}
    assert not sorted(routes - done - set(EXEMPT)), "New routes: add them to the story (with an audit entry), or to EXEMPT with the reason"
    assert not sorted(set(EXEMPT) - routes), "These routes no longer exist"
    assert all(len(v) > 25 for v in EXEMPT.values())
    silent = sorted({k for k, _, es, _ in story.steps if not es} - set(EXEMPT))
    assert not silent, f"Changed something without an entry: {silent}"


def test_the_entry_is_stored_together_with_the_change(story):
    """A crash between the change and its entry must not be possible, so they are in the same commit."""
    bad = {(k, tuple(sorted(c - MACHINERY))) for k, _, _, cs in story.steps if k not in EXEMPT for c in cs if c - MACHINERY and "audit_log" not in c}
    assert not bad


def test_every_entry_says_who_when_what_and_how_it_ended(story):
    for k, r, es, _ in story.steps:
        for e in es:
            assert e.actor and e.ts and e.action and e.detail["outcome"] == "success", (k, e.action, e.detail)
            assert e.detail["request_id"] == r.headers["X-Request-Id"], (k, e.action)


CHANGED = {      # route: (action, what the first of its entries must show)
    "PATCH /api/master/plants/{pid}": ("plant_update", {"registered_capacity_units_per_day": 100, "notes": None}, {"registered_capacity_units_per_day": 250, "notes": "Second line"}),
    "PATCH /api/master/products/{pid}": ("product_update", {"min_acceptance_pct": None}, {"min_acceptance_pct": 97.5}),
    "PATCH /api/master/compatibility/{cid}": ("compat_update", {"daily_capacity_units": 80}, {"daily_capacity_units": 90}),
    "POST /api/master/plants/{pid}/lifecycle": ("plant_deactivate", {"status": "Operational"}, {"status": "Inactive"}),
    "PUT /api/calendar": ("calendar", [], ["2028-01-26"]),
    "PUT /api/logistics/public-rates": ("public_freight_prices", True, False),
    "PUT /api/datasets/{did}/order-book": ("order_book", True, False),
    "PUT /api/settings/rules": ("data_rules_changed", {"aging_after": 3}, {"aging_after": 4}),
    "PUT /api/settings/severity": ("severity_changed", {"order_overdue": "critical"}, {"order_overdue": "high"}),
    "PUT /api/sustainability/mode": ("decision_mode", {"mode": "profit"}, {"mode": "sustainable", "carbon_price": 100}),
    "PUT /api/manpower/setup": ("manpower_setup", {"min_group": 5}, {"min_group": 6}),
    "PUT /api/root-cause/reasons": ("reason_changed", None, {"label": "Audit label"}),
    "PUT /api/notifications": ("email_settings", {"to": []}, {"to": ["plant@example.com"]}),
    "PUT /api/automations/{key}": ("automation_settings", {"enabled": True}, {"enabled": False}),
    "PUT /api/integrations/{iid}": ("integration_changed", {"enabled": False}, {"enabled": True}),
    "DELETE /api/integrations/{iid}": ("integration_deleted", {"name": "Audit ERP"}, None),
    "PUT /api/order-inbox/{oid}": ("order_corrected", {"destination": "Nowhere"}, {"destination": "Smallville"}),
    "POST /api/orders/{oid}/approve": ("order_approved", {"status": "proposed"}, {"status": "approved"}),
    "POST /api/orders/{oid}/status": ("order_status", {"status": "proposed"}, {"status": "rejected"}),
    "POST /api/decisions/{did}/move": ("decision_status", {"status": "proposed"}, {"status": "approved"}),
    "PATCH /api/access/users/{uid}": ("user_changed", {"role": "Plant Manager", "active": True}, {"role": "CEO / Executive", "plant_ids": []}),
    "PUT /api/access/policy": ("question_rules_changed", {"enabled": False}, {"enabled": True}),
    "PATCH /api/investigations/{iid}": ("investigation_changed", {"owner": None}, {"owner": "Asha"}),
}


@pytest.mark.parametrize("route", CHANGED)
def test_old_and_new_values(story, route):
    action, old, new = CHANGED[route]
    d = story.one(route, action).detail
    for k, want in (("before", old), ("after", new)):
        assert want.items() <= d[k].items() if isinstance(want, dict) else d[k] == want or (want is None and route.endswith("reasons")), (k, d[k])


def test_the_profile_the_destination_and_the_freight_are_logged(story):
    a, b = [e.detail for e in story.of("PUT /api/master/plants/{pid}/profile")]
    assert a["before"]["address"] is None and b["before"]["address"] == "Road 1" and b["after"]["address"] == "Road 2" and a["id"] == b["id"]
    assert story.one("POST /api/destinations", "destination_added").detail["after"]["name"] == "Audit City"
    f = story.one("PUT /api/logistics/assumptions", "freight_assumptions").detail; assert f["after"]["km_per_day"] == f["before"]["km_per_day"] + 10


def test_an_import_says_which_records_it_created_and_not_what_was_in_the_file(story):
    e = story.of("POST /api/uploads/{uid}/import")[1].detail
    assert e["appended"] and e["imported"] == 2 and e["new_plants"] == ["Brand New Works"] and e["new_products"] == []
    assert "9500" not in json.dumps([x.detail for x in story.of("POST /api/uploads")])


def test_decisions_made_by_an_automation_have_an_entry_too(story, client):
    """Automations save proposals in many places. One rule in services/audit.py covers them all."""
    last = newest()
    with SessionLocal() as db:
        d = m.Decision(title="Made by a run", category="energy", status="proposed", history=[{"at": "2028-01-03", "status": "proposed", "by": "Profit Leakage Detection", "reason": "Run 5"}]); db.add(d); db.commit()
        d.status, d.history = "closed", [*d.history, {"at": "2028-01-03", "status": "closed", "by": "Asha", "reason": "Gone"}]; db.commit()
        d.owner = "Ravi"; db.commit()                    # not a step in its life
        made, moved = entries(last)
        assert (made.action, made.actor, made.detail["id"], made.detail["after"]["status"]) == ("decision_created", "Profit Leakage Detection", d.id, "proposed")
        assert (moved.action, moved.actor, moved.detail["before"], moved.detail["after"], moved.detail["reason"]) == ("decision_status", "Asha", {"status": "proposed"}, {"status": "closed"}, "Gone")
        db.delete(d); db.commit()


def test_no_secret_is_ever_written(story):
    text = json.dumps([[e.action, e.actor, e.detail] for e in entries()], ensure_ascii=False)
    assert len(story.secret) >= 6 and not [x for x in story.secret if x in text]
    assert not re.search(r"gmi_\w{20}|scrypt\$|\b[0-9a-f]{64}\b", text)


def test_a_connection_address_is_logged_without_its_query(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "integration_hosts", "erp.example.com"); last = newest()
    ds = client.get("/api/datasets").json()[0]["id"]
    b = {"name": "Keyed", "system": "erp", "adapter": "https", "kind": "sales", "address": "https://erp.example.com/x?api_key=hunter2", "dataset_id": ds}
    i = client.post("/api/integrations", json=b).json()["id"]; client.put(f"/api/integrations/{i}", json={**b, "enabled": True}); client.delete(f"/api/integrations/{i}")
    es = entries(last); assert len(es) == 3 and "hunter2" not in json.dumps([e.detail for e in es]) and es[0].detail["after"]["address"] == "https://erp.example.com/x"


@pytest.mark.parametrize("address", ["https://erp.example.com:99999/x", "https://[erp.example.com/x", "https://erp.example.com:abc/x"])
def test_a_malformed_address_is_refused_not_a_crash(client, monkeypatch, address):
    monkeypatch.setattr(get_settings(), "integration_hosts", "erp.example.com")
    r = client.post("/api/integrations", json={"name": "Broken", "system": "erp", "adapter": "https", "kind": "sales", "address": address, "dataset_id": client.get("/api/datasets").json()[0]["id"]})
    assert r.status_code == 422


# ---------------- all or nothing ----------------
@pytest.mark.parametrize("path, body, key", [("/settings/weights", {"weights": {"quality": 77}}, "weights"), ("/settings/rules", {"stale_after": 99}, "rules"), ("/settings/severity", {"levels": {"order_overdue": "high"}}, "severity"),
                                             ("/logistics/assumptions", {"km_per_day": 123}, "logistics"), ("/logistics/public-rates", {"on": False}, "public_rates"), ("/calendar", {"closed": ["2028-03-01"]}, "calendar"),
                                             ("/manpower/setup", {"min_group": 9}, "manpower"), ("/sustainability/mode", {"mode": "sustainable", "carbon_price": 9}, "decision_mode"), ("/sustainability/factors", {"grid": {"value": 1.9, "source": "xx"}}, "emission_factors"),
                                             ("/notifications", {"enabled": False, "to": ["a@b.co"]}, "email"), ("/setup-rules", {"changeover_minutes": 5}, "changeover_default"), ("/access/policy", {"two_person": True}, "governance")])
def test_without_its_entry_there_is_no_change(client, path, body, key):
    """The log cannot be written: the change must not stay either."""
    def stop(_c, _cur, sql, *_):
        if sql.lower().startswith("insert into audit_log"):
            raise RuntimeError("the log is full")
    if path.endswith("factors"):
        body = {next(iter(_factors())): {"value": 1.9, "source": "xx"}}
    with SessionLocal() as db:
        was, n = {x.key: x.value for x in db.scalars(select(m.Setting))}, newest()
    event.listen(engine, "before_cursor_execute", stop)
    try:
        assert TestClient(app, raise_server_exceptions=False).put("/api" + path, json=body).status_code == 500
    finally:
        event.remove(engine, "before_cursor_execute", stop)
    with SessionLocal() as db:
        assert {x.key: x.value for x in db.scalars(select(m.Setting))} == was and newest() == n, key


def test_a_refused_change_leaves_no_entry(client):
    n = newest()
    for path, body in (("/settings/weights", {"weights": {"quality": 900}}), ("/settings/rules", {"aging_after": 300, "stale_after": 5}), ("/settings/severity", {"levels": {"nonsense": "low"}}), ("/logistics/assumptions", {"km_per_day": 0}),
                       ("/manpower/setup", {"min_group": 1}), ("/notifications", {"enabled": False, "to": ["no"]}), ("/access/policy", {"nonsense": 1})):
        assert client.put("/api" + path, json=body).status_code == 422, path
    assert newest() == n


def test_a_person_is_added_completely_or_not_at_all(client):
    """A weak password used to leave a person behind whose key nobody had seen."""
    n, b = newest(), {"name": "Half Added", "role": "CEO / Executive", "password": "short"}
    assert client.post("/api/access/users", json=b).status_code == 422 and "Half Added" not in client.get("/api/access/users").text and newest() == n
    r = client.post("/api/access/users", json={**b, "password": PW}).json(); u = lambda: next(x for x in client.get("/api/access/users").json() if x["id"] == r["id"])
    n, was = newest(), u()
    assert client.patch(f"/api/access/users/{r['id']}", json={"role": "Finance Manager", "new_key": True, "password": "short"}).status_code == 422 and u() == was and newest() == n
    assert client.patch(f"/api/access/users/{r['id']}", json={"role": "Finance Manager", "datasets": [999999]}).status_code == 422 and u() == was and newest() == n
    client.patch(f"/api/access/users/{r['id']}", json={"active": False})


# ---------------- sign-in and refusals ----------------
ROLES = {"CEO / Executive": "Chandra", "Plant Manager": "Pia", "Finance Manager": "Farah", "Operations Manager": "Omar", "Administrator": "Adil"}


@pytest.fixture(scope="module")
def signed(client):
    """Five people, one for each role, and sign-in switched on. Runs after everything that needs it off."""
    pid, out = client.get("/api/master/plants").json()[0]["id"], {}
    for role, name in ROLES.items():
        r = client.post("/api/access/users", json={"name": name, "role": role, "plant_ids": [pid] if role == "Plant Manager" else [], "password": PW}).json()
        out[role] = {"id": r["id"], "h": {"X-Access-Key": r["access_key"]}, "name": name}
    assert client.put("/api/access/policy", json={"enabled": True}).status_code == 200
    G.LIMITER.seen.clear()
    yield out
    with SessionLocal() as db:
        db.delete(db.get(m.Setting, "governance")); db.commit()


C, F, P, O, A = "CEO / Executive", "Finance Manager", "Plant Manager", "Operations Manager", "Administrator"
MAY = [       # what is asked for (nothing that exists, so an allowed request changes nothing), and who gets past the door
    ("GET", "/profit/summary", None, {C, F, A}), ("GET", "/orders", None, {C, F, A}), ("GET", "/automations", None, {C, F, A}), ("GET", "/access/users", None, {A}), ("GET", "/system/status", None, {A}), ("GET", "/assistant/runs", None, {A}),
    ("PATCH", "/master/plants/0", {}, {A}), ("PUT", "/settings/weights", {"weights": {"quality": 900}}, {A}), ("PUT", "/products/0/economics", {}, {A}), ("PUT", "/logistics/assumptions", {"km_per_day": 0}, {A}), ("POST", "/setup/nothing", {}, {A}),
    ("POST", "/orders/0/approve", {}, {C, A}), ("PUT", "/order-inbox/0", {}, {C, A}), ("POST", "/decisions/0/move", {"status": "approved"}, {C, F, A}), ("POST", "/optimizations", {}, {C, F, A}), ("POST", "/investigations/0/move", {"status": "closed"}, {C, F, P, O, A}),
    ("POST", "/uploads", None, {A}), ("POST", "/versions/0/undo", {"reason": "x"}, {A}), ("PUT", "/automations/nothing", {}, {A}), ("DELETE", "/integrations/0", None, {A}), ("PATCH", "/access/users/0", {}, {A}), ]


@pytest.mark.parametrize("method, path, body, may", MAY, ids=lambda x: x if isinstance(x, str) else "")
def test_each_role_gets_exactly_what_it_should(client, signed, method, path, body, may):
    for role, who in signed.items():
        n = newest(); r = client.request(method, "/api" + path, json=body, headers=who["h"]); no = entries(n, "access_denied")
        if role in may:
            assert r.status_code not in (401, 403, 500) and not no, (role, r.status_code, r.text[:200])
        else:
            assert r.status_code == 403 and [(e.actor, e.detail["method"], e.detail["path"], e.detail["outcome"]) for e in no] == [(who["name"], method, "/api" + path, "refused")], (role, r.status_code)


def test_nothing_can_be_changed_without_sign_in(client, signed):
    for p, ops in app.openapi()["paths"].items():
        for k in set(ops) - {"get"}:
            if p not in ("/api/auth/login", "/api/auth/logout"):
                assert client.request(k.upper(), re.sub(r"\{\w+\}", "1", p), json={}).status_code == 401, (k, p)


def test_a_refusal_inside_a_page_is_written_down_too(client, signed, story):
    """The approval limit and the two-person rule are checked after the door. These refusals used to leave no trace."""
    with SessionLocal() as db:
        d = m.Decision(title="Large", category="energy", status="proposed", expected_saving=9_000_000, history=[{"at": "2028-01-03", "status": "proposed", "by": "Chandra", "reason": None}]); db.add(d); db.commit(); did = d.id
    n = newest(); r = client.post(f"/api/decisions/{did}/move", json={"status": "approved"}, headers=signed[F]["h"])
    assert r.status_code == 403 and [(e.action, e.actor, e.detail["code"]) for e in entries(n)] == [("access_denied", "Farah", "over_limit")]
    client.put("/api/access/policy", json={"two_person": True}, headers=signed[A]["h"])
    n = newest(); r = client.post(f"/api/decisions/{did}/move", json={"status": "approved"}, headers=signed[C]["h"])
    assert r.status_code == 403 and [(e.action, e.actor, e.detail["code"]) for e in entries(n)] == [("access_denied", "Chandra", "second_person")]
    client.put("/api/access/policy", json={"two_person": False}, headers=signed[A]["h"])
    with SessionLocal() as db:
        db.delete(db.get(m.Decision, did)); db.commit()


def test_a_request_from_another_website_is_refused_and_written_down(client, signed):
    web = TestClient(app); web.post("/api/auth/login", json={"name": "Adil", "password": PW}); n = newest()
    assert web.put("/api/calendar", json={"closed": []}).status_code == 403 and entries(n)[0].detail["code"] == "cross_site" and entries(n)[0].actor == "Adil"


def test_a_refusal_stays_a_refusal_when_the_log_cannot_be_written(client, signed):
    def stop(_c, _cur, sql, *_):
        if sql.lower().startswith("insert into audit_log"):
            raise RuntimeError("the log is full")
    event.listen(engine, "before_cursor_execute", stop)
    try:
        assert client.get("/api/access/users", headers=signed[F]["h"]).status_code == 403
    finally:
        event.remove(engine, "before_cursor_execute", stop)


def test_who_may_not_see_an_automation_can_neither_change_nor_start_it(client, signed):
    """The change used to be saved first and refused afterwards."""
    pol = client.get("/api/access/policy", headers=signed[A]["h"]).json()["policy"]["roles"]
    client.put("/api/access/policy", json={"roles": {**pol, O: {**pol[O], "actions": [*pol[O]["actions"], "run_automations"]}}}, headers=signed[A]["h"])
    try:
        n = newest()
        assert client.put("/api/automations/manpower_cost", json={"enabled": False}, headers=signed[O]["h"]).status_code == 403 and client.post("/api/automations/manpower_cost/run", json={}, headers=signed[O]["h"]).status_code == 403
        assert {e.action for e in entries(n)} == {"access_denied"}
        with SessionLocal() as db:
            assert db.get(m.Automation, "manpower_cost").enabled
    finally:
        client.put("/api/access/policy", json={"roles": pol}, headers=signed[A]["h"])


def test_a_person_limited_to_a_dataset_cannot_change_another(client, signed):
    a, b = [d["id"] for d in client.get("/api/datasets", headers=signed[A]["h"]).json()][:2]
    with SessionLocal() as db:
        d = m.Decision(title="Elsewhere", category="energy", status="proposed", dataset_id=b, history=[{"at": "2028-01-03", "status": "proposed", "by": "x", "reason": None}]); db.add(d); db.commit(); did = d.id
    client.patch(f"/api/access/users/{signed[C]['id']}", json={"datasets": [a]}, headers=signed[A]["h"])
    try:
        assert client.post(f"/api/decisions/{did}/move", json={"status": "approved"}, headers=signed[C]["h"]).status_code == 404
        assert client.post("/api/order-inbox", json={"dataset_id": b, "product": "x"}, headers=signed[C]["h"]).status_code == 404
    finally:
        client.patch(f"/api/access/users/{signed[C]['id']}", json={"all_datasets": True}, headers=signed[A]["h"])
        with SessionLocal() as db:
            assert db.get(m.Decision, did).status == "proposed"; db.delete(db.get(m.Decision, did)); db.commit()


def test_failed_sign_ins_are_written_down_without_what_was_typed(signed):
    """People sometimes type their password into the field for the name."""
    G.LIMITER.seen.clear(); web, n = TestClient(app), newest()
    web.post("/api/auth/login", json={"name": "MySecretPass 99", "password": "x"})
    for _ in range(6):
        web.post("/api/auth/login", json={"name": "Omar", "password": "wrong wrong 1"})
    es = entries(n, "login_failed"); assert len(es) == 7 and "MySecretPass" not in json.dumps([e.detail for e in es]) and es[0].detail["name"] is None and {e.detail["name"] for e in es[1:]} == {"Omar"}
    assert [e.detail["locked"] for e in es] == [False] * 5 + [True] * 2 and all(e.detail["outcome"] == "refused" for e in es)
    r = web.post("/api/auth/login", json={"name": "Omar", "password": ["hunter2 hunter2"]}); assert r.status_code == 422 and "hunter2" not in r.text


def test_a_very_long_name_does_not_stop_the_work(client, signed):
    """The log holds 80 characters. PostgreSQL refuses more, so every change by such a person used to fail."""
    long, key = "Long " * 22, "gmi_" + "k" * 43
    assert client.post("/api/access/users", json={"name": long.strip(), "role": A}, headers=signed[A]["h"]).status_code == 422
    with SessionLocal() as db:
        u = m.AppUser(name=long.strip(), role=A, plant_ids=[], key_hash=ac._hash(key), active=True); db.add(u); db.commit()
    n = newest(); assert client.put("/api/logistics/public-rates", json={"on": True}, headers={"X-Access-Key": key}).status_code == 200 and entries(n)[0].actor == long[:80]
    with SessionLocal() as db:
        db.delete(db.scalar(select(m.AppUser).where(m.AppUser.key_hash == ac._hash(key)))); db.commit()


def test_a_damaged_file_from_a_connection_is_a_failed_attempt(client, signed, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "integration_folder", str(tmp_path)); (tmp_path / "x.xlsx").write_bytes(b"PK broken")
    h = signed[A]["h"]; b = {"name": "Damaged", "system": "erp", "adapter": "folder", "kind": "sales", "address": ".", "dataset_id": client.get("/api/datasets", headers=h).json()[0]["id"]}
    i = client.post("/api/integrations", json=b, headers=h).json()["id"]; n = newest(); r = client.post(f"/api/integrations/{i}/sync", json={}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "failed" and [(e.action, e.detail["outcome"]) for e in entries(n)] == [("integration_sync", "failed")]
    client.delete(f"/api/integrations/{i}", headers=h)


def test_a_file_name_cannot_leave_the_upload_folder(client, signed):
    r = client.post("/api/uploads", files={"file": ("../../evil<b>.csv", b"Date,Plant,Product,Output\n2026-01-05,Malanpur,Cinthol Original,5\n")}, headers=signed[A]["h"]); assert r.status_code == 201
    with SessionLocal() as db:
        u = db.get(m.UploadBatch, r.json()["upload_id"]); assert Path(u.stored_path).resolve().parent == get_settings().upload_path.resolve() and "/" not in u.file_name and "<" not in u.file_name and "evil" not in Path(u.stored_path).name


def test_an_error_tells_nothing_about_the_inside(client, signed, monkeypatch):
    monkeypatch.setattr(lg, "public_on", lambda *_: 1 / 0)
    r = TestClient(app, raise_server_exceptions=False).put("/api/logistics/public-rates", json={"on": True}, headers=signed[A]["h"])
    assert r.status_code == 500 and "division" not in r.text and "Traceback" not in r.text and ".py" not in r.text


def test_a_workbook_that_unpacks_to_something_enormous_is_refused_everywhere(client, signed, tmp_path, monkeypatch):
    """The set-up lists and the connections used to open it. Only the upload page and the order file refused it."""
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
        f.writestr("xl/a.xml", b"0" * (401 * 1024 * 1024))
    h, ds = signed[A]["h"], client.get("/api/datasets", headers=signed[A]["h"]).json()[0]["id"]
    assert client.post(f"/api/setup/materials/file?dataset_id={ds}", files={"file": ("m.xlsx", z.getvalue())}, headers=h).status_code == 413
    monkeypatch.setattr(get_settings(), "integration_folder", str(tmp_path)); (tmp_path / "x.xlsx").write_bytes(z.getvalue())
    i = client.post("/api/integrations", json={"name": "Bomb", "system": "erp", "adapter": "folder", "kind": "sales", "address": ".", "dataset_id": ds}, headers=h).json()["id"]
    r = client.post(f"/api/integrations/{i}/sync", json={}, headers=h).json(); assert r["status"] == "failed" and "400 MB" in r["detail"]
    client.delete(f"/api/integrations/{i}", headers=h)


def test_a_refused_personal_file_from_a_connection_is_marked_and_deleted(client, signed, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "integration_folder", str(tmp_path)); (tmp_path / "x.csv").write_text("Month,Plant,Employee name,Wages\n2026-01-01,Malanpur,Asha,100\n")
    h, ds = signed[A]["h"], client.get("/api/datasets", headers=signed[A]["h"]).json()[0]["id"]
    i = client.post("/api/integrations", json={"name": "Payroll", "system": "erp", "adapter": "folder", "kind": "workforce", "address": ".", "dataset_id": ds}, headers=h).json()["id"]
    r = client.post(f"/api/integrations/{i}/sync", json={}, headers=h).json(); assert r["status"] == "failed" and r["upload_id"]
    with SessionLocal() as db:
        u = db.get(m.UploadBatch, r["upload_id"]); assert u.status == "refused" and not Path(u.stored_path).exists()
    client.delete(f"/api/integrations/{i}", headers=h)
