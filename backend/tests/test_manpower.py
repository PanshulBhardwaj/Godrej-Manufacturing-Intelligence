"""Manpower cost: imports, sums worked out by hand, no double counting, protection of small groups, automations, questions, access, and the pages of a run."""
import json
from datetime import date

import pytest
from sqlalchemy import func, select, update

from app.database import SessionLocal
from app.models import AuditLog, AutomationRun, CustomerOrder, Decision, Plant, Product, ProductionRecord, Setting, WorkforceRecord
from app.routers import automations as ra
from app.services import automation as au
from app.services import governance as G
from app.services import manpower as mp
from app.services import workflows as W
from tests.test_governance import H, ask, plants  # noqa: F401
from tests.test_operations import ds, empty, go, tick, up  # noqa: F401

HEAD = "Month,Plant,Department,Employee type,People,Hours,OT hours,Basic wages,Allowances,Overtime cost,Contractor invoices,Total payroll\n"


@pytest.fixture(scope="module")
def keys(client, ds, plants):
    """Access control on, one person per role, with names of their own."""
    out = {}
    for name, role, ps in (("Mina", "Administrator", []), ("Mohan", "CEO / Executive", []), ("Mary", "Finance Manager", []), ("Mukul", "Operations Manager", []), ("Mira", "Plant Manager", [plants["Baddi"]])):
        r = client.post("/api/access/users", json={"name": name, "role": role, "plant_ids": ps}); assert r.status_code == 201, r.text
        out[role.split()[0]] = r.json()["access_key"]
    assert client.put("/api/access/policy", json={"enabled": True}).status_code == 200
    yield out
    with SessionLocal() as db:
        db.delete(db.get(Setting, "governance")); db.commit()


@pytest.fixture(autouse=True)
def _clean(request, client):
    """Access control only for tests that sign in; the counting rules go back to normal after every test."""
    signed = "keys" in request.fixturenames
    if signed:
        request.getfixturevalue("keys")
    with SessionLocal() as db:
        if row := db.get(Setting, "governance"):
            row.value = {**row.value, "enabled": signed}; db.commit()
    G.LIMITER.seen.clear()
    yield
    with SessionLocal() as db:
        if row := db.get(Setting, "manpower"):
            db.delete(row)
        db.execute(update(AutomationRun).where(AutomationRun.status.in_(("queued", "running"))).values(status="failed")); db.commit()


def pid(name):
    with SessionLocal() as db:
        return db.scalar(select(Plant.id).where(Plant.name.like(name + "%")))


def wf(ds_id, month, plant, dep="Production", cat="Permanent", **v):
    return WorkforceRecord(dataset_id=ds_id, date=date(2026, month, 1), plant_id=pid(plant), department=dep, category=cat, **v)


def made(ds_id, month, plant, units, cost, labour, product=None):
    with SessionLocal() as db:
        p = product or db.scalar(select(Product.id).where(Product.name == "Cinthol Original"))
    return ProductionRecord(dataset_id=ds_id, date=date(2026, month, 5), plant_id=pid(plant), product_id=p, produced_qty=units, rejected_qty=0, total_cost=cost, labor_cost=labour, scheduled_hours=100, downtime_hours=10)


def save(*rows):
    with SessionLocal() as db:
        db.add_all(rows); db.commit()


def see(client, ds_id, h=None, **q):
    r = client.get("/api/manpower", params={"dataset_id": ds_id, **q}, headers=h or {}); assert r.status_code == 200, r.text
    return r.json()


def load(client, ds_id, text, **more):
    u = up(client, text); p = client.get(f"/api/business-data/workforce/{u}"); assert p.status_code == 200, p.text
    b = {"mapping": {k: v["column"] for k, v in p.json()["suggestions"].items()} | more.pop("mapping", {}), "dataset_id": ds_id, **more}
    c = client.post(f"/api/business-data/workforce/{u}/check", json=b).json()
    return c, client.post(f"/api/business-data/workforce/{u}/import", json={**b, "approved": [a["id"] for a in c["approvals"]]})


# ---------------- imports ----------------
def test_import_checks_and_never_repairs_silently(client, empty):
    c, r = load(client, empty, HEAD + "Jan 2026,Baddi,Production,On-roll,10,2000,100,300000,50000,20000,,370000\n2026-01-15,Baddi,Production,Contract labour,20,4000,,,,,400000,\n"
                "2026-01-20,Baddi,Production,Contractor,20,4000,,,,,400000,\nJan 2026,Nowhere,Production,Permanent,1,,,5,,,,\nFeb 2026,Baddi,Canteen,Permanent,-3,,,5,,,,\nFeb 2026,Baddi,Canteen,Permanent,6,100,200,60000,,,,\n")
    assert c["good"] == 2 and c["issues_by_code"]["duplicate"] == 1 and c["issues_by_code"]["unknown_plant"] == 1 and c["issues_by_code"]["negative"] == 1 and c["issues_by_code"]["impossible"] == 1
    assert r.status_code == 200 and r.json()["imported"] == 2
    d = see(client, empty)
    assert d["total"]["total"] == 370000 + 400000 and {e["category"]: e["total"] for e in d["employment"]} == {"Permanent": 370000, "Contract": 400000}
    c, _ = load(client, empty, HEAD + "2026-01-01,Baddi,Production,Permanent,10,2000,100,300000,50000,20000,,370000\n")
    assert c["issues_by_code"] == {"already_there": 1}


def test_the_sample_file_and_every_way_to_write_a_month(client, empty):
    from pathlib import Path
    c, r = load(client, empty, (Path(__file__).resolve().parents[2] / "sample_data" / "simulated_manpower.csv").read_text())
    assert not c["issues_by_code"] and r.json()["imported"] == c["good"] == 60
    h = "Month,Plant,Department,Employee type,Basic wages\n"
    c, _ = load(client, empty, h + "".join(f"{m},Baddi,Team {i},Permanent,100\n" for i, m in enumerate(("2026-10", "10/2026", "Oct 2026", "2026-10-17", "17/10/2026"))) + "13/2026,Baddi,X,Permanent,100\n")
    assert c["good"] == 5 and c["issues_by_code"] == {"unreadable": 1}
    assert see(client, empty)["options"]["from"] == see(client, empty)["options"]["to"] == "2026-10"


def test_files_about_single_people_are_refused_and_deleted(client, empty):
    for col in ("Employee name", "Emp ID", "UAN", "Bank account", "PAN"):
        u = up(client, f"Month,Plant,Department,Employee type,{col},Basic wages\n2026-01-01,Baddi,Production,Permanent,X1,30000\n")
        body = {"mapping": {"date": "Month", "plant": "Plant", "department": "Department", "category": "Employee type", "wages": "Basic wages"}, "dataset_id": empty}
        assert client.post(f"/api/business-data/workforce/{u}/import", json=body).json()["error"]["code"] == "personal_data"
        r = client.get(f"/api/business-data/workforce/{u}"); assert r.status_code == 422 and r.json()["error"]["code"] == "personal_data"
        with SessionLocal() as db:
            from pathlib import Path
            from app.models import UploadBatch
            assert not Path(db.get(UploadBatch, u).stored_path).exists()
    assert not see(client, empty)["enough"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "personal_data_refused")) >= 5


def test_state_comes_from_master_data(client, empty):
    h = "Month,Plant,State,Department,Employee type,Basic wages\n"
    c, r = load(client, empty, h + "2026-01-01,Baddi,Himachal Pradesh,Production,Permanent,1000\n2026-01-01,Malanpur,Kerala,Production,Permanent,1000\n")
    assert c["issues_by_code"] == {"state_conflict": 1} and r.json()["imported"] == 1
    save(wf(empty, 1, "Malanpur", wages=5000, headcount=9), wf(empty, 1, "Baddi", dep="Stores", wages=5000, headcount=9))
    with SessionLocal() as db:
        want = {db.get(Plant, pid(n)).state for n in ("Baddi", "Malanpur")}
    assert set(see(client, empty)["options"]["states"]) == want


def test_a_new_department_and_a_new_cost_category_need_no_code(client, empty):
    s = client.put("/api/manpower/setup", json={"custom": [{"label": "Canteen subsidy"}]}).json()
    k = s["custom"][0]["key"]
    c, r = load(client, empty, "Month,Plant,Department,Employee type,People,Basic wages,Canteen subsidy (lakh)\n2026-01-01,Baddi,Robotics cell,Permanent,8,100000,0.2\n")
    assert r.json()["imported"] == 1 and [a["id"] for a in c["approvals"]] == [f"unit:{k}"]
    d = see(client, empty); assert d["total"]["total"] == 120000 and d["departments"][0]["department"] == "Robotics cell" and d["total"]["parts"][k] == 20000
    client.put("/api/manpower/setup", json={"not_counted": [k]})
    assert see(client, empty)["total"]["total"] == 100000
    assert client.put("/api/manpower/setup", json={"custom": [{"label": "Overtime"}]}).status_code == 422 and client.put("/api/manpower/setup", json={"min_group": 1}).status_code == 422


# ---------------- sums ----------------
def test_nothing_is_counted_twice(client, empty):
    save(wf(empty, 1, "Baddi", headcount=10, wages=100, allowances=20, overtime_cost=30, bonus=5, employer_contributions=12, benefits=3, training=2, payroll_total=172),   # total only checks the parts
         wf(empty, 1, "Baddi", cat="Contract", headcount=10, wages=80, overtime_cost=15, contract_invoices=200, training=4),                                               # the invoice covers its wages and overtime
         wf(empty, 1, "Baddi", dep="Warehousing", headcount=10, payroll_total=90))                                                                                        # only a total is known
    d = see(client, empty)
    assert d["total"]["total"] == 172 + 204 + 90 and d["in_invoice"] == 95 and d["total"]["parts"]["unsplit"] == 90
    assert sum(v for v in d["total"]["parts"].values()) == d["total"]["total"] and d["total"]["overtime"] == 30
    assert d["total"]["overtime_share"] == pytest.approx(30 / 172)                                                    # of what staff with known overtime cost
    client.put("/api/manpower/setup", json={"invoice_covers_all": False})
    assert see(client, empty)["total"]["total"] == 172 + 204 + 90 + 95


def test_measures_by_hand_and_labour_is_compared_not_added(client, empty):
    save(*[wf(empty, m, "Baddi", headcount=10, hours=2000, wages=1000) for m in (1, 2)], *[wf(empty, m, "Baddi", dep="Maintenance", headcount=10, hours=1000, wages=500) for m in (1, 2, 3)],
         *[made(empty, m, "Baddi", 300, 6000, 900) for m in (1, 2)])
    d = see(client, empty); t = d["total"]
    assert t["total"] == 3500 and t["people"] == pytest.approx(50 / 3) and t["per_person_month"] == pytest.approx(3500 / 50)
    assert t["per_unit"] == pytest.approx(3000 / 600) and t["units"] == 600 and t["hours_per_unit"] == pytest.approx(6000 / 600)      # March has no production, so it is left out here
    assert t["units_per_person"] == pytest.approx(600 / 40) and t["of_making_cost"] == pytest.approx(3000 / 12000) and t["per_running_hour"] == pytest.approx(3000 / 180)
    r = d["reconcile"]; assert (r["manpower"], r["in_cost"], r["outside"]) == (2000, 1800, 1500) and "never added" in r["text"]


def test_plants_are_compared_on_the_same_products(client, empty):
    with SessionLocal() as db:
        a, b = db.scalars(select(Product.id).order_by(Product.id).limit(2)).all()
    save(*[wf(empty, 1, p, headcount=20, wages=1000) for p in ("Baddi", "Malanpur")], made(empty, 1, "Baddi", 100, 1000, 300, a), made(empty, 1, "Malanpur", 100, 1000, 100, a), made(empty, 1, "Malanpur", 900, 1000, 9000, b))
    x = {p["plant"].split()[0]: p for p in see(client, empty)["plants"]}
    assert x["Baddi"]["like_for_like"] == pytest.approx(1.5) and x["Malanpur"]["like_for_like"] == pytest.approx(0.5) and x["Malanpur"]["covers"] == pytest.approx(0.1)      # average is 2 a unit


def test_every_way_of_adding_up_agrees_with_the_stored_rows(client, ds):
    d = see(client, ds)
    with SessionLocal() as db:
        raw = sum(sum(getattr(r, c) or 0 for c in mp.PARTS) for r in db.scalars(select(WorkforceRecord).where(WorkforceRecord.dataset_id == ds)))
    for k in ("states", "plants", "departments", "employment", "monthly"):
        assert sum(x["total"] for x in d[k]) == pytest.approx(d["total"]["total"])
    assert d["total"]["total"] == pytest.approx(raw) and abs(d["reconcile"]["gap"]) < 0.02 and d["dataset"]["data_type"] == "simulated"
    w = d["why_change"]; assert w["from_people"] + w["from_rate"] == pytest.approx(w["monthly"], rel=1e-6)
    one = see(client, ds, states="Himachal Pradesh", departments="Maintenance", categories="Permanent", date_from="2026-03-01", date_to="2026-04-28")
    assert (one["from"], one["to"]) == ("2026-03", "2026-04") and len(one["states"]) == len(one["departments"]) == len(one["employment"]) == 1 and one["reconcile"] is None


# ---------------- access and small groups ----------------
def test_small_groups_cannot_be_worked_out(client, empty, keys):
    save(wf(empty, 1, "Baddi", headcount=50, wages=50000), wf(empty, 1, "Baddi", dep="Procurement", headcount=2, wages=9999), wf(empty, 1, "Baddi", dep="Logistics", headcount=8, wages=8000), wf(empty, 1, "Baddi", dep="Stores", headcount=6, wages=6000), wf(empty, 1, "Baddi", dep="Stores", cat="Contract", headcount=3, contract_invoices=7777))
    ceo, plant = H(keys["CEO"]), H(keys["Plant"])
    d = see(client, empty, plant); text = json.dumps(d)
    names = {x["department"] for x in d["departments"]}
    assert "Procurement" not in names and mp.REST in names and "9999.0" not in text and "7777.0" not in text and d["total"]["total"] == 81776 and not d["detailed"]
    hidden = next(x for x in d["departments"] if x["department"] == mp.REST); assert hidden["people"] >= 5 and hidden["total"] != 9999      # joined with the next smallest group
    for q in ({"departments": "Procurement"}, {"departments": "Logistics"}, {"departments": "Stores", "categories": "Permanent"}, {"departments": "Stores", "categories": "Contract"}):
        x = see(client, empty, plant, **q); assert not x["enough"] and "total" not in x, q                              # neither directly nor as a difference
    save(wf(empty, 1, "Malanpur", headcount=3, wages=4444)); pol = client.get("/api/manpower", params={"dataset_id": empty}, headers=plant).json(); assert "4444" not in json.dumps(pol)
    assert see(client, empty, ceo, departments="Procurement")["total"]["total"] == 9999


def test_no_two_views_give_a_small_group_away(client, empty):
    """Try every filter combination and every table, and every difference of two totals."""
    import itertools, random
    rnd = random.Random(4); deps, cats, sizes = ["Production", "Stores", "Admin"], ["Permanent", "Contract", "Apprentice"], {}
    rows = []
    for p, d, c in itertools.product(("Baddi", "Malanpur"), deps, cats):
        n = rnd.choice([1, 2, 3, 4, 7, 12, 30]); sizes[(p, d, c)] = (n, 1000 * n + rnd.randint(1, 10 ** 6) / 1000)
        rows.append(wf(empty, 1, p, dep=d, cat=c, headcount=n, wages=sizes[(p, d, c)][1]))
    save(*rows); seen = set()
    sub = lambda xs: [None] + [list(s) for r in (1, 2) for s in itertools.combinations(xs, r)]
    with SessionLocal() as db:
        for p, d, c in itertools.product((None, [pid("Baddi")], [pid("Malanpur")]), sub(deps + [mp.REST]), sub(cats + [mp.REST])):
            o = mp.overview(db, empty, plants=p, departments_=d, categories_=c)
            if o["enough"]:
                for r in [o["total"], *o["states"], *o["plants"], *o["departments"], *o["employment"], *o["state_departments"]]:
                    seen |= {round(r[k], 3) for k in ("total", "permanent", "contract", "other_groups") if r.get(k)}
                    seen |= {round(v, 3) for v in (r.get("parts") or {}).values()} | {round(v, 3) for v in (r.get("departments") or {}).values()} if isinstance(r.get("departments"), dict) or r.get("parts") else set()
    known = seen | {round(a - b, 3) for a, b in itertools.product(seen, seen) if a > b}
    small = [k for k, (n, v) in sizes.items() if n < 5]
    assert len(seen) > 20 and small and not [k for k in small if round(sizes[k][1], 3) in known]


def test_who_may_see_what(client, ds, keys, plants):
    assert client.get(f"/api/manpower?dataset_id={ds}").status_code == 401
    ops, pm, fin, ceo = (H(keys[k]) for k in ("Operations", "Plant", "Finance", "CEO"))
    for path in ("manpower", "manpower/findings", "manpower/what-if", "manpower/records"):
        assert client.get(f"/api/{path}?dataset_id={ds}", headers=ops).status_code == 403, path
        assert client.get(f"/api/{path}?dataset_id={ds}", headers=fin).status_code == 200, path
    d = see(client, ds, pm); assert [p["plant_id"] for p in d["plants"]] == [plants["Baddi"]] and not d["has_like_for_like"] and d["total"]["of_contribution"] is None
    assert client.get(f"/api/manpower?dataset_id={ds}&plant_ids={plants['Malanpur']}", headers=pm).status_code == 403
    assert client.get(f"/api/manpower/records?dataset_id={ds}", headers=pm).status_code == 403 and client.put("/api/manpower/setup", json={"min_group": 3}, headers=fin).status_code == 403
    with SessionLocal() as db:
        n = lambda: db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "payroll_viewed", AuditLog.actor == "Mary"))
        a = n(); r = client.get(f"/api/manpower/records?dataset_id={ds}&month=2026-06", headers=fin).json(); db.expire_all(); assert n() == a + 1
    assert r["rows"] == len(r["items"]) and {i["month"] for i in r["items"]} == {"2026-06"} and "/manpower" in client.get("/api/me", headers=fin).json()["pages"] and "/manpower" not in client.get("/api/me", headers=ops).json()["pages"]


def test_manpower_runs_and_proposals_are_hidden_without_the_right(client, ds, keys):
    adm, ops = H(keys["Administrator"]), H(keys["Operations"])
    r = client.post("/api/automations/manpower_cost/run", json={"dataset_id": ds}, headers=adm).json(); tick()
    with SessionLocal() as db:
        d = Decision(title="Bring overtime back", category="manpower", dataset_id=ds, data_class="simulated", status="proposed", evidence={}, history=[], expected_saving=5); db.add(d); db.commit(); did = d.id
    try:
        assert client.get(f"/api/automation-runs/{r['id']}", headers=adm).json()["status"] == "succeeded" and client.get(f"/api/automation-runs/{r['id']}", headers=ops).status_code == 403
        assert all(not i["automation"].startswith("manpower") for i in client.get("/api/automation-runs?limit=100", headers=ops).json().get("items", [])) and all(not i["key"].startswith("manpower") for i in client.get("/api/automations", headers=ops).json().get("items", []))
        for path in (f"/api/approvals?dataset_id={ds}", f"/api/decisions?dataset_id={ds}", f"/api/briefing?dataset_id={ds}"):
            x = client.get(path, headers=ops); assert "overtime back" not in x.text, path
        assert "overtime back" in client.get(f"/api/approvals?dataset_id={ds}", headers=adm).text
        assert client.get(f"/api/approvals/count?dataset_id={ds}", headers=ops).json().get("count") != client.get(f"/api/approvals/count?dataset_id={ds}", headers=adm).json()["count"]
        assert ask(client, ds, "What is our manpower cost?", keys["Operations"])["governance"]["category"] == "restricted"
    finally:
        with SessionLocal() as db:
            db.delete(db.get(Decision, did)); db.commit()


# ---------------- findings ----------------
def base(ds_id, **over):
    """Nine months of one steady group, 20 people."""
    return {m: {"headcount": 20, "hours": 4000 + m, "overtime_hours": 100, "wages": 500000 + 137 * m, "allowances": 0, "overtime_cost": 25000, **over.get(f"m{m}", {})} for m in range(1, 10)}


def test_irregular_entries(client, empty):
    b = base(empty); b[4]["wages"] = 900000; del b[6]; b[8] = dict(b[7])
    save(*[wf(empty, m, "Baddi", **v) for m, v in b.items()], wf(empty, 2, "Baddi", dep="Stores", cat="Contract", headcount=9, contract_invoices=123456, wages=50000), wf(empty, 2, "Baddi", dep="Logistics", cat="Contract", headcount=9, contract_invoices=123456), wf(empty, 3, "Malanpur", headcount=10, wages=100, payroll_total=250))
    k = {(a["kind"], a["month"]) for a in client.get(f"/api/manpower/findings?dataset_id={empty}").json()["irregular"]}
    assert {("jump", "2026-04"), ("missing", "2026-06"), ("repeat", "2026-08"), ("duplicate", "2026-02"), ("double", "2026-02"), ("mismatch", "2026-03")} <= k


def test_a_steady_plant_has_nothing_to_report(client, empty):
    save(*[wf(empty, m, "Baddi", **v) for m, v in base(empty).items()])
    x = client.get(f"/api/manpower/findings?dataset_id={empty}").json()
    assert x["irregular"] == [] and x["opportunities"]["items"] == []


def test_only_the_extra_pay_of_overtime_counts_as_a_saving(client, empty):
    b = {m: {"headcount": 20, "hours": 4000, "overtime_hours": 100 if m < 7 else 400, "wages": 100 * (4000 - (100 if m < 7 else 400)), "overtime_cost": 200 * (100 if m < 7 else 400)} for m in range(1, 10)}
    save(*[wf(empty, m, "Baddi", **v) for m, v in b.items()])
    o = client.get(f"/api/manpower/findings?dataset_id={empty}").json()["opportunities"]["items"][0]
    assert o["hours"] == pytest.approx(300) and o["per_month"] == pytest.approx(300 * (200 - 100)) and "never means fewer people or lower pay" in o["risk"]
    w = client.get(f"/api/manpower/what-if?dataset_id={empty}&overtime_pct=-10").json()
    year = 200 * (600 + 1200) * 12 / 9
    assert w["change"] == pytest.approx(-year / 10) and w["net"] == pytest.approx(-year / 20)
    with SessionLocal() as db:
        assert db.scalar(select(func.count(WorkforceRecord.id)).where(WorkforceRecord.dataset_id == empty)) == 9


# ---------------- automations ----------------
def test_the_four_automations_find_what_was_planted_and_ask_once(client, ds):
    x = {k: go(client, k, ds) for k in ("manpower_cost", "manpower_efficiency", "manpower_anomalies", "manpower_savings")}
    assert {r.status for r in x.values()} == {"succeeded"} and all(r.result["headline"] and r.result["findings"] for r in x.values())
    assert any("Overtime at Baddi" in f["title"] for f in x["manpower_cost"].result["findings"])
    odd = " ".join(f["title"] for f in x["manpower_anomalies"].result["findings"]); assert "Guwahati" in odd and "Pondicherry" in odd and "Malanpur" in odd
    with SessionLocal() as db:
        q = select(Decision).where(Decision.dataset_id == ds, Decision.category == "manpower")
        first = db.scalars(q).all(); assert first and all(d.status == "proposed" and (d.evidence or {}).get("automation_run") for d in first)
        assert not any(w in (d.title + d.evidence["action"]).lower() for d in first for w in ("reduce headcount", "dismiss", "lay off", "cut wages")); n = len(first)
        before = [(r.id, r.headcount, r.wages) for r in db.scalars(select(WorkforceRecord).where(WorkforceRecord.dataset_id == ds).order_by(WorkforceRecord.id))]
    for k in ("manpower_anomalies", "manpower_savings"):
        go(client, k, ds)
    with SessionLocal() as db:
        assert len(db.scalars(q).all()) == n and before == [(r.id, r.headcount, r.wages) for r in db.scalars(select(WorkforceRecord).where(WorkforceRecord.dataset_id == ds).order_by(WorkforceRecord.id))]
        sav = next(d for d in first if d.expected_saving)
    assert client.post(f"/api/decisions/{sav.id}/move", json={"status": "approved", "owner": "Asha", "due_date": "2026-12-31"}).status_code == 200
    v = client.get(f"/api/decisions?dataset_id={ds}").json(); assert "overtime" in json.dumps(v).lower()


def test_no_data_is_said_plainly(client, empty):
    for k in ("manpower_cost", "manpower_efficiency", "manpower_anomalies", "manpower_savings"):
        r = go(client, k, empty); assert r.status == "succeeded" and "No manpower data" in r.headline and r.result["findings"] == []


def test_an_import_starts_the_right_automations(client, empty):
    load(client, empty, HEAD + "Jan 2026,Baddi,Production,Permanent,10,2000,100,300000,50000,20000,,370000\n")
    tick(); tick()
    with SessionLocal() as db:
        ran = set(db.scalars(select(AutomationRun.automation).where(AutomationRun.dataset_id == empty)))
    assert {"manpower_cost", "manpower_efficiency", "manpower_anomalies", "manpower_savings"} <= ran


# ---------------- questions ----------------
@pytest.mark.parametrize("q,word", [("Which state has the highest manpower expenditure?", "Himachal Pradesh"), ("Is overtime increasing at Baddi?", "Baddi"), ("Compare manpower cost between Baddi and Malanpur", "Baddi"), ("How much do we spend on contract labour?", "ontract"), ("Which department costs the most in manpower?", "Production")])
def test_questions(client, ds, q, word):
    a = ask(client, ds, q)
    assert a["governance"]["category"] == "allowed" and word in a["headline"] + json.dumps(a["table"] or {}) + " ".join(a["points"]), a["headline"]


def test_questions_about_one_person_are_refused(client, ds):
    a = ask(client, ds, "What is Ramesh's salary?")
    assert a["governance"]["category"] == "restricted" and "₹" not in a["headline"]


# ---------------- links to cost, orders and profit ----------------
def test_profit_takes_off_only_support_staff(client, ds):
    p = client.get(f"/api/profit/summary?dataset_id={ds}").json(); x = p["people"]
    with SessionLocal() as db:
        g = mp.load(db, ds); sup = g[g.department != "Production"].groupby("plant_id").total.sum()
    contrib = {r["plant_id"]: r["contribution"] for r in p["plants"]}
    assert x["known"] and all(r["contribution"] == pytest.approx(contrib[r["plant_id"]]) and r["after"] == pytest.approx(r["contribution"] - sup[r["plant_id"]]) for r in x["rows"])
    assert not client.get(f"/api/profit/summary?dataset_id={ds}&date_from=2026-02-10&date_to=2026-03-11").json()["people"]["known"]


def test_labour_in_an_order_is_inside_its_cost(client, ds):
    r = go_order(client, ds)
    with SessionLocal() as db:
        o = db.get(CustomerOrder, r["result"]["order_id"]).result
    w, plan = o["workforce"], o["plan"]
    assert w["known"] and 0 < w["labour"] < plan["manufacturing"] + plan["quality_loss"] and w["share"] == pytest.approx(w["labour"] / (plan["manufacturing"] + plan["quality_loss"]))
    parts = [plan[k] for k in ("manufacturing", "quality_loss", "freight") if k in plan]; assert plan["landed"] >= sum(parts) and "not added again" in w["text"]


def go_order(client, ds, **over):
    b = client.post("/api/order-inbox", json={"dataset_id": ds, "product": "Cinthol Original", "destination": "Mumbai", "quantity": 20000, "due_date": "2027-02-20", **over}); assert b.status_code in (200, 201, 202), b.text
    for _ in range(4):
        tick()
    with SessionLocal() as db:
        rid = db.scalar(select(AutomationRun.id).where(AutomationRun.automation == "order_processing").order_by(AutomationRun.id.desc()).limit(1))
    return client.get(f"/api/automation-runs/{rid}").json()


# ---------------- the page of a run ----------------
def test_a_run_has_everything_its_page_needs(client, ds):
    r = client.post("/api/automations/manpower_savings/run", json={"dataset_id": ds}).json()
    assert r["id"] and r["status"] == "queued"
    q = client.get(f"/api/automation-runs/{r['id']}").json(); assert q["can_cancel"] and all(s["status"] == "waiting" for s in q["steps"])
    tick(); d = client.get(f"/api/automation-runs/{r['id']}").json()
    assert d["status"] == "succeeded" and not d["can_cancel"] and d["purpose"] and d["reads"] and d["approval"], d
    assert len(d["checks"]) == 6 and d["next_steps"] and all(n["to"].startswith("/") for n in d["next_steps"] if n.get("to"))
    for p in d["proposed"]:
        with SessionLocal() as db:
            assert db.get(Decision, p["id"]).status == p["status"]
    o = go_order(client, ds, quantity=31000); assert o["order"] and o["proposed"][0]["type"] == "order", o
    assert any(f"focus=order{o['proposed'][0]['id']}" in (n.get("to") or "") for n in o["next_steps"])


def test_stopping_a_run(client, ds, monkeypatch):
    r = client.post("/api/automations/manpower_cost/run", json={"dataset_id": ds}).json()
    c = client.post(f"/api/automation-runs/{r['id']}/cancel"); assert c.status_code == 200 and c.json()["status"] == "cancelled"
    tick(); d = client.get(f"/api/automation-runs/{r['id']}").json(); assert d["status"] == "cancelled" and {s["status"] for s in d["steps"]} == {"skipped"} and not d["result"]
    assert client.post(f"/api/automation-runs/{r['id']}/cancel").status_code == 409 and client.post("/api/automation-runs/999999/cancel").status_code == 404
    log = []                                                                    # stopped in the middle: the next step never starts and the run stays stopped
    first = lambda c: (log.append("a"), client.post(f"/api/automation-runs/{c.run_id}/cancel"), {"summary": "a"})[2]
    second = lambda c: (log.append("b"), {"report": {"headline": "x"}, "summary": "b"})[1]
    monkeypatch.setattr(W.PLANT, "steps", [au.Step("a", "A", "T", first), au.Step("report", "B", "T", second, ("a",))])
    r = client.post("/api/automations/plant_performance/run", json={"dataset_id": ds}).json(); tick(); tick()
    assert client.get(f"/api/automation-runs/{r['id']}").json()["status"] == "cancelled" and log == ["a"]


def test_history_pages_and_filters(client, empty):
    for _ in range(3):
        go(client, "manpower_cost", empty)
    a = client.get(f"/api/automation-runs?dataset_id={empty}&automation=manpower_cost&limit=2").json(); assert a["total"] == 3 and a["more"] and len(a["items"]) == 2
    b = client.get(f"/api/automation-runs?dataset_id={empty}&automation=manpower_cost&limit=2&before={a['items'][-1]['id']}").json(); assert not b["more"] and len(b["items"]) == 1 and b["items"][0]["id"] < a["items"][-1]["id"]
    assert client.get(f"/api/automation-runs?dataset_id={empty}&status=failed").json()["total"] == 0 and client.get("/api/automation-runs?status=nonsense").status_code == 422


def test_activity_shows_work_failures_and_recovery(client, empty, monkeypatch):
    r = client.post("/api/automations/manpower_cost/run", json={"dataset_id": empty}).json()
    x = client.get(f"/api/automations?dataset_id={empty}").json(); assert r["id"] in [i["id"] for i in x["active"]] and client.get(f"/api/approvals/count?dataset_id={empty}").json()["running"] >= 1
    tick()
    def boom(c): raise ValueError("no such record")
    with monkeypatch.context() as m:
        m.setattr(W.PLANT, "steps", [au.Step("report", "Write", "T", boom, retries=0) if "retries" in au.Step.__dataclass_fields__ else au.Step("report", "Write", "T", boom)])
        f = client.post("/api/automations/plant_performance/run", json={"dataset_id": empty}).json()
        for _ in range(6):
            tick()
    assert client.get(f"/api/automation-runs/{f['id']}").json()["status"] == "failed"
    bad = next(i for i in client.get(f"/api/automations?dataset_id={empty}").json()["failed"] if i["id"] == f["id"]); assert bad["again"] and bad["help"]
    with SessionLocal() as db:                                                  # a later good run clears it from the list
        db.add(AutomationRun(automation="plant_performance", dataset_id=empty, trigger="manual", status="succeeded", queued_at=au.now_utc(), result={}, config={}, dedupe_key="later good run")); db.commit()
    assert f["id"] not in [i["id"] for i in client.get(f"/api/automations?dataset_id={empty}").json()["failed"]]


def test_briefing_while_a_run_finishes(client, empty, monkeypatch):
    """The run is loaded as running, and finishes before the briefing asks for the latest finished one."""
    r = client.post("/api/automations/manpower_cost/run", json={"dataset_id": empty}).json()
    may, calls = ra._may, []
    def slow(request):
        calls.append(1)
        if len(calls) == 2:
            with SessionLocal() as db:
                db.execute(update(AutomationRun).where(AutomationRun.id == r["id"]).values(status="succeeded", headline="done", result={"headline": "done", "findings": []}, finished_at=au.now_utc())); db.commit()
        return may(request)
    monkeypatch.setattr(ra, "_may", slow)
    x = client.get(f"/api/briefing?dataset_id={empty}"); assert x.status_code == 200 and any(w["run_id"] == r["id"] and w["headline"] == "done" for w in x.json()["watch"])
