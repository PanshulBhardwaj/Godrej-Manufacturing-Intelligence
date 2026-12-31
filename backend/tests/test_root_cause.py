"""Root cause intelligence: imports, sums worked out by hand, evidence levels, money, investigations, automations, questions, access."""
import csv
import io
import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app.database import SessionLocal
from app.models import (AuditLog, AutomationRun, CostAssumption, DataCorrection, Dataset, Decision, DowntimeEvent, Investigation, Machine, OrderDelivery, Plant, Product, ProductEconomics, ProductionRecord, PurchaseRecord,
                        QualityInspection, ReasonCode, Setting, UploadBatch)
from app.services import automation as au
from app.services import causes as cs
from app.services import governance as G
from app.services import impact, investigate as iv
from app.services import reasons as rs
from app.services import rootcause as rc
from tests.test_governance import H, ask, plants  # noqa: F401
from tests.test_operations import ds, empty, go, tick, up  # noqa: F401

DT = "Downtime event ID,Plant,Machine ID,Production line,Product,Production order,Start,End,Duration (minutes),Planned,Primary reason,Severity\n"
OD = "Order ID,Plant,Product,Customer or destination,Order quantity,Order date,Promised delivery date,Actual dispatch date,Actual delivery date,Primary delay reason,Production order\n"
QC = "Quality event ID,Plant,Product,Batch ID,Machine ID,Inspected at,Units inspected,Units accepted,Units rejected,Defect category,Rework quantity,Scrap quantity,Inspection stage\n"
P1, P2, A, B = "Guwahati Plant", "Baddi (Katha) Plant", "Cinthol Original", "Godrej aer Spray"


@pytest.fixture(scope="module")
def keys(client, ds, plants):
    out = {}
    for name, role, ps in (("Rana", "Administrator", []), ("Rohan", "CEO / Executive", []), ("Ritu", "Finance Manager", []), ("Rafi", "Operations Manager", []), ("Rekha", "Plant Manager", [plants["Baddi"]])):
        r = client.post("/api/access/users", json={"name": name, "role": role, "plant_ids": ps}); assert r.status_code == 201, r.text
        out[role.split()[0]] = r.json()["access_key"]
    assert client.put("/api/access/policy", json={"enabled": True}).status_code == 200
    yield out
    with SessionLocal() as db:
        db.delete(db.get(Setting, "governance")); db.commit()


@pytest.fixture(autouse=True)
def _clean(request, client):
    signed = "keys" in request.fixturenames
    if signed:
        request.getfixturevalue("keys")
    with SessionLocal() as db:
        if row := db.get(Setting, "governance"):
            row.value = {**row.value, "enabled": signed}; db.commit()
    G.LIMITER.seen.clear()
    yield
    with SessionLocal() as db:
        db.execute(update(AutomationRun).where(AutomationRun.status.in_(("queued", "running"))).values(status="failed")); db.commit()


def send(client, kind, ds_id, text, edits=None, name="t.csv"):
    u = client.post("/api/uploads", files={"file": (name, text.encode())}); assert u.status_code == 201, u.text
    uid = u.json()["upload_id"]
    p = client.get(f"/api/business-data/{kind}/{uid}").json()
    m = {f: s["column"] for f, s in p["suggestions"].items()}
    c = client.post(f"/api/business-data/{kind}/{uid}/check", json={"mapping": m, "dataset_id": ds_id, "edits": edits or []}); assert c.status_code == 200, c.text
    return uid, p, m, c.json()


def load(client, kind, ds_id, text):
    uid, _, m, c = send(client, kind, ds_id, text)
    r = client.post(f"/api/business-data/{kind}/{uid}/import", json={"mapping": m, "dataset_id": ds_id, "approved": [a["id"] for a in c["approvals"]]}); assert r.status_code == 200, r.text
    return uid, r.json()


def codes(c, k="issues"):
    return [(i["row"], i["code"]) for i in c[k]]


def pid(name):
    with SessionLocal() as db:
        return db.scalar(select(Plant.id).where(Plant.name.like(name + "%")))


def prod(name):
    with SessionLocal() as db:
        return db.scalar(select(Product.id).where(Product.name == name))


def make(ds_id, plant, day, product=A, **v):
    """One production record."""
    d = dict(produced_qty=1000, rejected_qty=20, total_cost=5000, scheduled_hours=20, downtime_hours=2, maintenance_downtime_hours=0.5, orders_completed=10, orders_on_time=9, lead_time_days=5, capacity_available=1500) | v
    return ProductionRecord(dataset_id=ds_id, plant_id=pid(plant), product_id=prod(product), date=day, **d)


def save(*rows):
    with SessionLocal() as db:
        db.add_all(rows); db.commit()


def fresh(client, name, days=0, start=date(2026, 7, 1), **by):
    """A dataset of its own with `days` equal production days at two plants."""
    with SessionLocal() as db:
        d = Dataset(name=name, data_type="simulated", source="test"); db.add(d); db.commit(); i = d.id
    if days:
        save(*[make(i, p, start + timedelta(days=n), **by.get(k, {})) for n in range(days) for p, k in ((P1, "a"), (P2, "b"))])
    return i


# ================= import =================
def test_a_valid_file_is_recognised_checked_and_stored(client):
    i = fresh(client, "rc import")
    t = DT + f"D1,{P1},M-01,L1,{A},PO-1,2026-09-01 08:00,2026-09-01 09:30,90,Unplanned,Mechanical failure,High\nD2,{P1},M-01,L1,{A},,02/09/2026 22:00,03/09/2026 01:00,,Planned,PM,\n"
    uid, p, m, c = send(client, "downtime", i, t)
    assert c["good"] == 2 and not c["issues"] and {"ref", "plant", "start_at", "end_at", "reason"} <= set(m)
    assert client.get(f"/api/business-data/detect/{uid}").json()["kind"] == "downtime"
    r = client.post(f"/api/business-data/downtime/{uid}/import", json={"mapping": m, "dataset_id": i, "approved": []}); assert r.status_code == 409 and "M-01" in str(r.json())      # a new machine needs a yes
    assert client.post(f"/api/business-data/downtime/{uid}/import", json={"mapping": m, "dataset_id": i, "approved": ["new_machines"]}).status_code == 200
    with SessionLocal() as db:
        a, b = db.scalars(select(DowntimeEvent).where(DowntimeEvent.dataset_id == i).order_by(DowntimeEvent.ref)).all()
        assert a.minutes == 90 and a.start_at == datetime(2026, 9, 1, 8) and a.planned is False and a.source_row == 2 and a.upload_id == uid and db.get(Machine, a.machine_id).code == "M-01"
        assert b.minutes == 180 and b.end_at == datetime(2026, 9, 3, 1) and db.get(ReasonCode, b.reason_id).key == "preventive"       # over midnight, day first, other spelling
    h = client.get(f"/api/business-data/history?dataset_id={i}").json(); assert h[0]["kind"] == "downtime" and h[0]["imported"] == 2
    p2 = send(client, "downtime", i, t.replace("D1,", "D3,").replace("D2,", "D4,"))[1]; assert p2["remembered"]["mapping"] == m
    other = send(client, "downtime", i, t.replace("Severity", "Seriousness"))[1]; assert other["remembered"] is None                      # other headings: never reused


def test_bad_rows_are_refused_with_row_field_problem_and_advice(client):
    i = fresh(client, "rc bad")
    t = DT + "\n".join([f"E1,{P1},,,,,2026-09-02 10:00,2026-09-02 09:00,,,,", f"E2,{P1},,,,,nonsense,2026-09-02 09:00,,,,", "E3,Guwahti Plant,,,,,2026-09-02 08:00,2026-09-02 09:00,,,,", f"E4,{P1},,,Cinthol Orignal,,2026-09-02 08:00,2026-09-02 09:00,,,,",
                        f"E5,{P1},,,,,2026-09-02 08:00,,-5,,,", f"E6,{P1},,,,,2026-09-02 08:00,,,,,", f"E7,{P1},,,,,2099-01-02 08:00,2099-01-02 09:00,,,,", f"E8,{P1},,,,,2026-09-02 08:00,2026-09-02 08:00,,,,", f",{P1},,,,,2026-09-02 08:00,2026-09-02 09:00,,,,", f"OK,{P1},,,,,2026-09-02 08:00,2026-09-02 09:00,,,,"]) + "\n"
    uid, _, m, c = send(client, "downtime", i, t); by = dict(codes(c))
    assert by == {2: "impossible", 3: "unreadable", 4: "unknown_plant", 5: "unknown_product", 6: "negative", 7: "missing", 8: "future", 9: "impossible", 10: "missing"} and c["good"] == 1 and c["refused"] == 9
    assert all(x["fix"] for x in c["issues"]) and "Guwahati Plant" in next(x["fix"] for x in c["issues"] if x["row"] == 4)
    rows = list(csv.reader(io.StringIO(client.post(f"/api/business-data/downtime/{uid}/report", json={"mapping": m, "dataset_id": i}).content.decode("utf-8-sig"))))
    assert rows[0] == ["Row", "Result", "Field", "Problem", "Value in the file", "What to do"] and len([r for r in rows[1:] if r[1] == "Refused"]) >= 9


def test_duplicates_conflicts_and_records_already_loaded(client):
    i = fresh(client, "rc dup")
    a, b = f"X1,{P1},,,,,2026-09-02 08:00,2026-09-02 09:00,,,Mechanical failure,\n", f"X2,{P1},,,,,2026-09-03 08:00,2026-09-03 09:00,,,Mechanical failure,\n"
    c = send(client, "downtime", i, DT + a + a + b + b.replace("Mechanical", "Electrical"))[3]
    assert codes(c) == [(3, "duplicate"), (4, "conflict"), (5, "conflict")] and c["good"] == 1          # two versions of one event: neither is trusted
    load(client, "downtime", i, DT + a); assert codes(send(client, "downtime", i, DT + a.lower().replace("guwahati plant", P1))[3]) == [(2, "already_there")]


def test_a_missing_reason_stays_missing_and_says_why(client):
    i = fresh(client, "rc missing")
    rows = [("", "not_recorded"), ("Unknown", "unknown"), ("n/a", "not_applicable"), ("Mechancal failure", "invalid"), ("Mechanical failure", "recorded")]
    t = DT + "".join(f"N{n},{P1},,,,,2026-09-0{n + 1} 08:00,2026-09-0{n + 1} 09:00,,,{r},\n" for n, (r, _) in enumerate(rows))
    c = send(client, "downtime", i, t)[3]; assert c["reasons"]["recorded"] == 1 and c["reasons"]["needed"] == 5 and codes(c, "warnings") == [(2 + n, "no_machine") for n in range(3)] + [(5, "no_machine"), (5, "unknown_reason"), (6, "no_machine")] or (5, "unknown_reason") in codes(c, "warnings")
    assert "Mechanical failure" in next(w["fix"] for w in c["warnings"] if w["code"] == "unknown_reason")                                # suggested, never used
    load(client, "downtime", i, t)
    with SessionLocal() as db:
        got = {e.ref: e for e in db.scalars(select(DowntimeEvent).where(DowntimeEvent.dataset_id == i))}
        for n, (r, s) in enumerate(rows):
            assert got[f"N{n}"].reason_state == s and (got[f"N{n}"].reason_id is not None) == (s == "recorded")
        assert got["N3"].reason_text == "Mechancal failure"
    j = fresh(client, "rc no column"); load(client, "downtime", j, f"Downtime event ID,Plant,Start,End\nZ,{P1},2026-09-01 08:00,2026-09-01 09:00\n")
    with SessionLocal() as db:
        assert db.scalar(select(DowntimeEvent.reason_state).where(DowntimeEvent.dataset_id == j)) == "not_supplied"


def test_order_and_inspection_rules(client):
    i = fresh(client, "rc rules")
    o = OD + "\n".join([f"O1,{P1},{A},,100,2026-09-05,2026-09-10,,2026-09-04,,", f"O2,{P1},{A},,100,2026-09-05,2026-09-01,,2026-09-08,,", f"O3,{P1},{A},,100,2026-09-05,2026-09-10,2026-09-09,2026-09-08,,", f"O4,{P1},{A},,0,2026-09-05,2026-09-10,,2026-09-08,,",
                        f"O5,{P1},{A},,100,2026-09-05,2026-09-10,,2026-09-08,Transport,", f"O6,{P1},{A},,100,2026-09-05,2026-09-10,,,,"]) + "\n"
    c = send(client, "deliveries", i, o)[3]
    assert dict(codes(c)) == {2: "impossible", 3: "impossible", 4: "impossible", 5: "impossible"} and c["good"] == 2 and (6, "reason_not_late") in codes(c, "warnings") and c["reasons"]["needed"] == 0
    q = QC + "\n".join([f"Q1,{P1},{A},B1,,2026-09-05,100,95,10,,,,", f"Q2,{P1},{A},B2,,2026-09-05,100,,120,,,,", f"Q3,{P1},{A},B3,,2026-09-05,100,90,10,Surface defect,8,5,", f"Q4,{P1},{A},B4,,2026-09-05,100,90,5,Surface defect,,,",
                        f"Q5,{P1},{A},B5,,2026-09-05,100,90,6,Surface defect,,,Final", f"Q6,{P1},{A},B5,,2026-09-05,100,90,6,Packing,,,Final", f"Q7,{P1},{A},B6,,2026-09-05,100,90,6,Surface defect,6,,Final", f"Q8,{P1},{A},B6,,2026-09-05,100,90,4,Packing,,4,Final", f"Q9,{P1},{A},B7,,2026-09-05,1.5,1,0,,,,"]) + "\n"
    c = send(client, "inspections", i, q)[3]; by = codes(c)
    assert {(2, "impossible"), (3, "impossible"), (4, "impossible")} <= set(by) and (5, "undecided") in codes(c, "warnings") and (9, "undecided") not in codes(c, "warnings") and (10, "fraction") in codes(c, "warnings")
    c2 = send(client, "inspections", i, QC + f"R1,{P1},{A},B9,,2026-09-05,100,0,60,Packing,,,F\nR2,{P1},{A},B9,,2026-09-05,100,0,60,Surface defect,,,F\n")[3]; assert [x[1] for x in codes(c2)] == ["impossible", "impossible"]      # 120 defects in 100 units


def test_times_beat_a_wrong_duration_and_hours_need_agreement(client):
    i = fresh(client, "rc units")
    c = send(client, "downtime", i, DT + f"T1,{P1},,,,,2026-09-01 08:00,2026-09-01 09:00,180,,,\n")[3]; assert (2, "mismatch") in codes(c, "warnings")
    uid, _, m, c = send(client, "downtime", i, f"Downtime event ID,Plant,Start,Duration (hours)\nH1,{P1},2026-09-01 08:00,1.5\n"); assert [a["id"] for a in c["approvals"]] == ["unit:minutes"]
    assert client.post(f"/api/business-data/downtime/{uid}/import", json={"mapping": m, "dataset_id": i}).status_code == 409
    client.post(f"/api/business-data/downtime/{uid}/import", json={"mapping": m, "dataset_id": i, "approved": ["unit:minutes"]})
    with SessionLocal() as db:
        assert db.scalar(select(DowntimeEvent.minutes).where(DowntimeEvent.dataset_id == i)) == 90
    z = send(client, "downtime", i, f"Downtime event ID,Plant,Start,End\nU1,{P1},2026-09-01T08:00:00+05:30,2026-09-01T03:30:00Z\n")[3]; assert z["good"] == 1                       # 08:00 to 09:00 India time


def test_a_correction_on_the_screen_is_checked_again_and_kept_with_the_original(client):
    i = fresh(client, "rc edit"); t = DT + f"C1,Guwahti Plant,,,,,2026-09-01 08:00,2026-09-01 09:00,,,,\n"
    uid, _, m, c = send(client, "downtime", i, t); assert not c["can_import"]
    b = {"mapping": m, "dataset_id": i, "edits": [{"row": 2, "field": "plant", "value": P1}]}
    assert client.post(f"/api/business-data/downtime/{uid}/check", json=b).json()["good"] == 1 and client.post(f"/api/business-data/downtime/{uid}/import", json=b).json()["imported"] == 1
    with SessionLocal() as db:
        x = db.scalar(select(DataCorrection).where(DataCorrection.upload_id == uid)); assert x.original == "Guwahti Plant" and x.corrected == P1 and x.approved_by and x.rule == "corrected by a person"
    assert client.post(f"/api/business-data/downtime/{uid}/check", json={**b, "edits": [{"row": 99, "field": "plant", "value": "x"}]}).status_code == 422


def test_an_import_that_breaks_leaves_nothing_behind_and_undo_removes_exactly_its_rows(client, monkeypatch):
    from app.services import bizdata
    i = fresh(client, "rc atomic"); uid, _, m, c = send(client, "downtime", i, DT + f"A1,{P1},NEW-M,,,,2026-09-01 08:00,2026-09-01 09:00,,,,\n")
    real = bizdata.add_version
    monkeypatch.setattr(bizdata, "add_version", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    with pytest.raises(RuntimeError):
        client.post(f"/api/business-data/downtime/{uid}/import", json={"mapping": m, "dataset_id": i, "approved": ["new_machines"]})
    monkeypatch.setattr(bizdata, "add_version", real)
    with SessionLocal() as db:
        assert not db.scalar(select(func.count(DowntimeEvent.id)).where(DowntimeEvent.dataset_id == i)) and not db.scalar(select(Machine).where(Machine.code == "NEW-M")) and db.get(UploadBatch, uid).status != "imported"
    load(client, "downtime", i, DT + f"K,{P1},,,,,2026-09-01 08:00,2026-09-01 09:00,,,,\n"); load(client, "downtime", i, DT + f"L,{P1},,,,,2026-09-02 08:00,2026-09-02 09:00,,,,\n")
    v = client.get(f"/api/datasets/{i}/versions").json()[0]; assert client.post(f"/api/versions/{v['id']}/undo", json={"reason": "wrong file"}).json()["removed"] == 1
    with SessionLocal() as db:
        assert db.scalars(select(DowntimeEvent.ref).where(DowntimeEvent.dataset_id == i)).all() == ["K"]


def test_a_large_file_is_checked_and_imported_quickly(client):
    import time
    i = fresh(client, "rc large"); t0 = datetime(2026, 1, 1)
    t = DT + "".join(f"B{n},{P1},BIG-{n % 40},,,,{t0 + timedelta(minutes=9 * n):%Y-%m-%d %H:%M},{t0 + timedelta(minutes=9 * n + 5):%Y-%m-%d %H:%M},5,No,{'Mechanical failure' if n % 3 else ''},Low\n" for n in range(30000))
    a = time.time(); _, r = load(client, "downtime", i, t); assert r["imported"] == 30000 and time.time() - a < 60
    a = time.time(); x = client.get(f"/api/root-cause?dataset_id={i}"); assert x.status_code == 200 and x.json()["subjects"]["downtime"]["total"] == pytest.approx(2500) and time.time() - a < 30


def test_templates_and_the_list_of_reasons(client):
    import openpyxl
    for k in ("downtime", "deliveries", "inspections"):
        w = openpyxl.load_workbook(io.BytesIO(client.get(f"/api/business-data/template/{k}").content)); assert w.sheetnames == ["Data", "Columns", "Example", "Reasons", "Rules"] and w["Data"].max_row == 1
        heads = [c.value for c in w["Data"][1]]; assert client.get(f"/api/business-data/template/{k}?format=csv").content.decode("utf-8-sig").strip().split(",") == heads and {r[1].value for r in w["Columns"].iter_rows(min_row=2)} == {"Required", "Optional"}
        ex = [c.value for c in w["Example"][2]]; i = fresh(client, f"rc tmpl {k}"); c = send(client, k, i, ",".join(heads) + "\n" + ",".join(str(x) for x in ex).replace("GHT-PK-02", "") + "\n")[3]
        assert c["good"] == 1, c["issues"]                                                                                           # the example in the template passes its own rules
    put = lambda **b: client.put("/api/root-cause/reasons", json=b)
    r = put(domain="downtime", label="Compressed air failure", words=["air failure"]); assert r.status_code == 200
    new = next(x for x in r.json()["domains"][0]["reasons"] if x["label"] == "Compressed air failure"); i = fresh(client, "rc own reason"); load(client, "downtime", i, DT + f"Y,{P1},,,,,2026-09-01 08:00,2026-09-01 09:00,,,Air Failure,\n")
    with SessionLocal() as db:
        assert db.scalar(select(DowntimeEvent.reason_id).where(DowntimeEvent.dataset_id == i)) == new["id"]
    assert put(domain="downtime", label="Air failure").status_code == 409 and put(domain="downtime", label="Unknown").status_code == 422 and put(domain="downtime", id=new["id"], active=False).status_code == 200


# ================= sums =================
@pytest.fixture(scope="module")
def small(client):
    """Ten days, two plants. Worked out by hand: Guwahati 40 of 200 hours lost, 30 of 100 orders late, 500 of 10,000 rejected."""
    i = fresh(client, "rc small", 10, a=dict(downtime_hours=4, maintenance_downtime_hours=1, orders_on_time=7, rejected_qty=50), b=dict(downtime_hours=1, maintenance_downtime_hours=0.5, orders_on_time=9, rejected_qty=10))
    d = [f"S{n},{P1},M1,L1,{A},,2026-07-0{n + 1} 08:00,2026-07-0{n + 1} 10:00,,Unplanned,{'Mechanical failure' if n < 4 else ''},High" for n in range(5)]
    d += [f"S5,{P1},M1,L1,{A},,2026-07-01 09:00,2026-07-01 11:00,,Unplanned,Mechanical failure,High", f"S6,{P1},M2,L2,{A},,2026-07-10 08:00,2026-07-10 11:00,,Planned,Preventive maintenance,Low"]
    load(client, "downtime", i, DT + "\n".join(d) + "\n")
    o = [f"S{n},{P1},{A},Delhi,100,2026-07-01,2026-07-05,,2026-07-{(5 if n >= 4 else 6 + n):02d},{'Supplier delay' if n == 0 else ''}," for n in range(10)] + [f"SO,{P1},{A},Delhi,100,2026-07-01,2026-07-04,,,,"]
    load(client, "deliveries", i, OD + "\n".join(o) + "\n")
    q = [f"S1,{P1},{A},B1,M1,2026-07-01 10:00,1000,900,60,Surface defect,40,20,Final", f"S2,{P1},{A},B1,M1,2026-07-01 10:00,1000,900,40,Packing,0,30,Final", f"S3,{P1},{A},B2,M1,2026-07-10 10:00,1000,990,10,,,,Final", f"S4,{P1},{A},B1,M1,2026-07-02 10:00,40,30,10,Surface defect,,10,Re-inspection"]
    load(client, "inspections", i, QC + "\n".join(q) + "\n")
    return i


def see(client, u, i, h=None, **q):
    r = client.get(u, params={"dataset_id": i, **q}, headers=h or {}); assert r.status_code == 200, r.text
    return r.json()


def test_downtime_by_hand(client, small):
    s = see(client, "/api/root-cause/subject/downtime", small, plant_ids=pid("Guwahati")); d = s["detail"]
    # stops: 5 × 2 h, one more 2 h stop that shares 1 h with the first, 3 h planned = 14 h counted
    assert s["total"] == 40 and s["share"] == 0.2 and s["detailed"] == pytest.approx(14) and s["with_reason"] == pytest.approx(12) and s["unexplained"] == pytest.approx(28)
    assert d["planned"] == 3 and d["unplanned"] == pytest.approx(11) and d["maintenance"] == 3 and d["failures"] == 5
    assert sum(r["amount"] for r in s["reasons"]) == pytest.approx(40) and {r["reason"]: round(r["amount"], 6) for r in s["reasons"]}["No detailed record"] == 26
    m = d["machines"][0]; assert m["machine"] == "M1" and m["hours"] == pytest.approx(11) and m["failures"] == 5 and m["mttr"] == pytest.approx(9 / 5) and d["machines"][1]["mtbf"] is None and "At least 3" in d["machines"][1]["why"]
    # failures end 1 Jul 11:00, 2, 3, 4 Jul 10:00. Gaps: the overlap 0, then 21, 22, 22 hours
    assert m["basis"] == "calendar hours" and m["mtbf"] == pytest.approx((0 + 21 + 22 + 22) / 4)
    with SessionLocal() as db:
        x = db.scalar(select(Machine).where(Machine.code == "M1", Machine.plant_id == pid("Guwahati"))); mid = x.id
    assert client.put(f"/api/root-cause/machines/{mid}", json={"hours_per_day": 20}).status_code == 200
    m = see(client, "/api/root-cause/subject/downtime", small, plant_ids=pid("Guwahati"))["detail"]["machines"][0]; assert m["availability"] == pytest.approx(1 - 11 / 200) and m["mtbf"] == pytest.approx((200 - 11) / 5) and m["basis"] == "running hours"
    client.put(f"/api/root-cause/machines/{mid}", json={"hours_per_day": None})
    f = see(client, "/api/root-cause/subject/downtime", small, machine_id=mid); assert f["basis"] == "detailed records" and f["total"] == pytest.approx(11) and f["share"] is None


def test_orders_by_hand(client, small):
    s = see(client, "/api/root-cause/subject/delivery", small, plant_ids=pid("Guwahati")); d = s["detail"]
    assert s["total"] == 30 and s["share"] == pytest.approx(.3) and d["orders"] == 10 and d["late"] == 4 and d["on_time_share"] == pytest.approx(.6) and d["days_late_mean"] == 2.5 and d["days_late_median"] == 2.5 and d["open"] == 1 and d["overdue"] == 1
    assert d["lead_mean"] == pytest.approx((5 + 6 + 7 + 8 + 6 * 4) / 10) and s["explained"] == 1 and s["unexplained"] == 29 and s["by_customer"][0]["name"] == "Delhi"


def test_quality_by_hand_without_counting_a_unit_twice(client, small):
    s = see(client, "/api/root-cause/subject/quality", small, plant_ids=pid("Guwahati")); d = s["detail"]
    assert s["total"] == 500 and s["share"] == .05 and d["inspected"] == 2000                   # B1 has two defect lines, its 1,000 units count once; the re-inspection is no new inspection
    assert d["rejection_rate"] == pytest.approx(110 / 2000) and d["first_pass"]["value"] is None and "20" in d["first_pass"]["why"] and d["reworked"] == 40 and d["scrapped"] == 50 and d["undecided"] == 20 and d["rejected"] == 110
    i = fresh(client, "rc fpy", 30); load(client, "inspections", i, QC + "".join(f"F{n},{P1},{A},B{n},,2026-07-{n + 1:02d} 10:00,100,95,5,Surface defect,5,,Final\n" for n in range(25)))
    assert see(client, "/api/root-cause/subject/quality", i)["detail"]["first_pass"]["value"] == pytest.approx(.95)


def test_no_detailed_records_means_unknown_and_nothing_is_filled_in(client):
    i = fresh(client, "rc nothing", 60)
    d = see(client, "/api/root-cause", i); assert d["loaded"] == {"downtime": 0, "delivery": 0, "quality": 0} and all(not r["known"] or "Maintenance" in r["reason"] for s in d["subjects"].values() for r in s["reasons"])
    assert {f["status"] for f in d["findings"] if f["kind"] == "unexplained"} == {"unknown"} and not [f for f in d["findings"] if f["kind"] in ("reason", "machine", "repeat", "cross")]
    e = fresh(client, "rc empty"); assert see(client, "/api/root-cause", e)["findings"] == [] and see(client, "/api/root-cause/options", e)["detail_from"] is None


def test_every_figure_opens_its_records_with_file_and_row(client, small):
    r = see(client, "/api/root-cause/records/downtime", small, missing=True, only="problem"); assert r["total"] == 1 and r["rows"][0]["ref"] == "S4" and r["rows"][0]["reason"] is None and r["rows"][0]["source"] == {"file": "t.csv", "row": 6}
    c = client.get("/api/root-cause/records/quality", params={"dataset_id": small, "format": "csv"}); assert c.headers["content-type"].startswith("text/csv") and len(c.content.decode().strip().splitlines()) == 5
    f = see(client, "/api/root-cause", small)["findings"]
    for x in f:
        q = {k: ",".join(map(str, v)) if isinstance(v, list) else v for k, v in x["query"].items() if k != "kind"}
        assert see(client, f"/api/root-cause/records/{x['query']['kind']}", small, **q)["total"] >= 0
    top = next(x for x in f if x["kind"] == "machine"); n = see(client, "/api/root-cause/records/downtime", small, machine_id=top["subject"]["machine_id"], plant_ids=top["plant_id"], only="problem"); assert n["total"] == top["records"]


# ================= evidence =================
def linked(client, name, with_stop, n=40, says="Machine breakdown", same_id=True, plant2=False):
    """`n` orders on their own production orders; the first `with_stop` had a two-hour failure. Those are late; one in ten of the others is.
    The last one arrives a day after the stoppage records end, so it is left out of the comparison."""
    i = fresh(client, name, 60)
    if with_stop:
        load(client, "downtime", i, DT + "".join(f"D{k},{P2 if plant2 else P1},,,{A},{'PO' if same_id else 'ZZ'}-{k},2026-07-{k % 28 + 1:02d} 08:00,2026-07-{k % 28 + 1:02d} 10:00,,Unplanned,Mechanical failure,\n" for k in range(with_stop)))
    load(client, "deliveries", i, OD + "".join(f"O{k},{P1},{A},,100,2026-07-01,2026-07-{k % 28 + 1:02d},,2026-07-{k % 28 + 1 + (1 if k < 15 or k % 10 == 0 else 0):02d},{says if k < 15 else ''},PO-{k}\n" for k in range(n)))
    d = see(client, "/api/root-cause", i); return d, [l for l in d["links"] if l["key"] == "stops_orders"]


def test_confirmed_only_when_two_records_with_the_same_number_agree(client):
    d, l = linked(client, "rc confirmed", 15, n=80); assert l[0]["status"] == "confirmed" and "14 orders late" in l[0]["headline"] and l[0]["records"] == 14
    f = next(x for x in d["findings"] if x["key"] == l[0]["finding"]); r = see(client, "/api/root-cause/records/delivery", d["dataset"]["id"], ids=",".join(map(str, f["query"]["ids"]))); assert r["total"] == 14 and {x["reason"] for x in r["rows"]} == {"Machine breakdown"}
    assert linked(client, "rc strong", 15, n=80, says="Transport")[1][0]["status"] == "strong"          # linked and clearly later, but the orders give another reason


def test_a_match_that_is_common_anyway_is_not_called_confirmed(client):
    _, l = linked(client, "rc common", 40); assert l[0]["status"] in ("possible", "strong") and "not proof" in l[0]["why"]


def test_records_that_contradict_each_other_or_point_to_the_wrong_plant_do_not_count(client):
    d, l = linked(client, "rc conflict", 15, same_id=False); assert l[0]["status"] != "confirmed" and not [x for x in d["findings"] if x["kind"] == "cross"]
    d, l = linked(client, "rc wrong plant", 15, plant2=True); assert not [x for x in d["findings"] if x["kind"] == "cross"] and all(x["status"] not in ("confirmed", "strong") for x in l)


def test_figures_that_only_move_together_are_never_a_cause(client):
    i = fresh(client, "rc correlation"); rows = []
    for w in range(20):
        for n in range(7):
            for p in (P1, P2):
                rows.append(make(i, p, date(2026, 4, 6) + timedelta(days=7 * w + n), downtime_hours=1 + (w % 5), rejected_qty=10 + 10 * (w % 5), orders_on_time=9))
    save(*rows)
    l = {x["key"]: x for x in see(client, "/api/root-cause", i)["links"]}; assert l["stops_rejects"]["status"] == "correlation" and "no cause" in l["stops_rejects"]["why"] and l["stops_orders"]["status"] == "insufficient"
    assert not [x for x in see(client, "/api/root-cause", i)["findings"] if x["kind"] == "cross"]
    a = ask(client, i, "Is downtime contributing to quality problems?"); assert a["brief"]["level"]["key"] == "correlation" and "does not show a cause" in a["headline"]


def test_too_few_records_give_no_claim_and_every_finding_is_complete(client, small):
    d = see(client, "/api/root-cause", small)
    assert not [x for x in d["findings"] if x["kind"] == "reason" and x["domain"] == "delivery"] and all(l["status"] == "insufficient" for l in d["links"] if l["key"] in ("stops_orders", "rework_orders", "supplier_stops"))
    for x in d["findings"]:
        assert x["status"] in cs.STATUS and x["title"] and x["why"] and x["plant"] and x["next"] and x["calculations"] and x["query"] and x["from"] and x["records"] is not None and 0 <= x["priority_score"] <= 100 and x["priority_score"] == pytest.approx(sum(x["parts"].values()), abs=.2)


def test_repeated_failures_and_reproducible_results(client, small):
    a, b = (see(client, "/api/root-cause", small) for _ in range(2)); assert a["findings"] == b["findings"] and a["links"] == b["links"]
    r = next(x for x in a["findings"] if x["kind"] == "repeat" and x["domain"] == "downtime"); assert "M1" in r["title"] and r["records"] == 5 and "up to 5 times within 30 days" in r["text"][0]


# ================= money =================
def test_money_by_hand_and_nothing_counted_twice(client, small):
    g = pid("Guwahati")
    with SessionLocal() as db:
        price = float(db.get(ProductEconomics, prod(A)).net_selling_price)
    m = see(client, "/api/root-cause", small, plant_ids=g)["money"]; l = {x["key"]: x for x in m["lines"]}
    # 40 h × 10,000 units ÷ 160 running hours × (95% of the price − 5), because 500 of the 10,000 units made were rejected ; rejects 500 × 5, of the 100 with a split 50 scrapped and 40 reworked
    assert l["downtime"]["low"] == 0 and l["downtime"]["high"] == pytest.approx(40 * 62.5 * (price * .95 - 5)) and price > 5 and l["rejects"]["high"] == pytest.approx(500 * 5) and l["rejects"]["low"] == pytest.approx(500 * 5 * .5)
    assert l["late"]["high"] is None and l["late"]["missing"] and m["high"] == pytest.approx(l["downtime"]["high"] + l["rejects"]["high"]) and not m["complete"] and m["recorded_total"] is None
    put = lambda **b: client.put("/api/root-cause/assumptions", json=b)
    assert put(key="late_order_cost", value=500, basis="").status_code == 422 and put(key="lost_share", value=140, basis="Finance").status_code == 422
    for k, v in (("late_order_cost", 500), ("rework_cost_unit", 2), ("lost_share", 50)):
        assert put(key=k, value=v, basis="Finance, test figure", plant_id=g).status_code == 200
    m = see(client, "/api/root-cause", small, plant_ids=g)["money"]; l = {x["key"]: x for x in m["lines"]}
    assert l["late"]["low"] == l["late"]["high"] == 15000 and l["downtime"]["low"] == l["downtime"]["high"] == pytest.approx(40 * 62.5 * (price * .95 - 5) / 2) and l["rejects"]["low"] == pytest.approx(500 * (.5 * 5 + .4 * 2)) and "Finance, test figure" in str(l["late"]["assumptions"])
    put(key="late_order_cost", value=600, basis="Finance, corrected", plant_id=g); a = client.get("/api/root-cause/assumptions").json()
    assert next(x for x in a["current"] if x["key"] == "late_order_cost")["value"] == 600 and len([x for x in a["history"] if x["key"] == "late_order_cost"]) == 2
    with SessionLocal() as db:
        assert db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "cost_assumption")) >= 4
        db.query(CostAssumption).delete(); db.commit()


def test_what_if_is_a_copy(client, small):
    before = see(client, "/api/root-cause/subject/downtime", small)
    w = see(client, "/api/root-cause/what-if/downtime", small, change=-20, plant_ids=pid("Guwahati")); assert w["after"] == pytest.approx(32) and w["units"] == pytest.approx(8 * 62.5) and w["money"]["kind"] == "hypothetical"
    assert see(client, "/api/root-cause/subject/downtime", small) == before


# ================= scores stay the same =================
def test_new_records_never_change_a_score(client):
    i = fresh(client, "rc scores", 40, a=dict(downtime_hours=4)); q = f"/api/rankings?dataset_id={i}"; a = client.get(q).json()["plants"]
    load(client, "downtime", i, DT + "".join(f"V{n},{P1},M9,,,,2026-07-{n + 1:02d} 08:00,2026-07-{n + 1:02d} 12:00,,,Mechanical failure,\n" for n in range(20))); load(client, "deliveries", i, OD + f"V,{P1},{A},,1,2026-07-01,2026-07-02,,2026-07-09,Transport,\n")
    b = client.get(q).json()["plants"]; assert a == b
    w = client.get(f"/api/score-why?dataset_id={i}&plant_id={pid('Guwahati')}&category=operational").json()["categories"][0]
    assert any("mechanical failure" in p for p in w["points"]) and "no reason is recorded" in w["unknown"][0]
    d = see(client, f"/api/root-cause/plant/{pid('Guwahati')}", i, category="operational"); assert d["total"] == 160 and d["machines"][0]["machine"] == "M9" and d["findings"] and d["missing_share"] == pytest.approx(1 - (80 + 20 * .5) / 160)


# ================= investigations =================
def opened(client, i, **q):
    x = next(f for f in see(client, "/api/root-cause", i)["findings"] if f["kind"] == "machine")
    r = client.post(f"/api/investigations?dataset_id={i}", json={"finding": x["key"]}); return x, r


def step(client, iid, path, code=200, **b):
    r = client.post(f"/api/investigations/{iid}/{path}", json=b); assert r.status_code == code, r.text
    return r.json()


def test_the_whole_life_of_an_investigation(client):
    i = fresh(client, "rc life", 120, start=date(2026, 5, 1), a=dict(downtime_hours=4)); t0 = date(2026, 5, 1)
    # machine stops 3 h a day for 60 days, then 1 h a day: production records follow
    with SessionLocal() as db:
        db.execute(update(ProductionRecord).where(ProductionRecord.dataset_id == i, ProductionRecord.plant_id == pid("Guwahati"), ProductionRecord.date >= t0 + timedelta(days=60)).values(downtime_hours=1.3)); db.commit()
    load(client, "downtime", i, DT + "".join(f"L{n},{P1},LIFE,,{A},,{t0 + timedelta(days=n)} 08:00,{t0 + timedelta(days=n)} {'11' if n < 60 else '09'}:00,,Unplanned,Mechanical failure,High\n" for n in range(120)))
    x, r = opened(client, i); assert r.status_code == 201; v = r.json(); iid = v["id"]
    assert v["status"] == "new" and v["evidence"]["key"] == x["key"] and v["classification"] == "confirmed" and opened(client, i)[1].status_code == 409                          # one open investigation per problem
    assert client.post(f"/api/investigations?dataset_id={i}", json={"finding": "downtime:machine:1:999999"}).status_code == 409                                                  # evidence cannot be invented
    step(client, iid, "action", 409, action="Replace the gearbox"); step(client, iid, "move", status="under_investigation"); step(client, iid, "cause", 422, text="Worn bearing", level="confirmed")
    v = step(client, iid, "cause", text="Worn bearing", level="confirmed", proof="Opened and measured on 12 June"); assert v["cause_level"] == "confirmed" and v["classification"] == "confirmed"
    v = step(client, iid, "move", status="evidence_collected"); done = lambda v: {m["key"]: m["done"] for m in v["milestones"]}
    assert done(v) == {"found": True, "cause": True, "proposed": False, "approved": False, "done": False, "verified": False}
    v = step(client, iid, "action", action="Replace the gearbox bearing", preventive="Check vibration weekly", cut=.3); assert v["status"] == "action_proposed" and v["baseline"]["rate"] and v["decision"]["status"] == "proposed"
    for s in ("approved", "in_progress", "monitoring", "resolved"):
        step(client, iid, "move", 409, status=s)                                                                                                                                 # nobody gets past Approvals
    item = next(z for z in client.get(f"/api/approvals?dataset_id={i}").json()["items"] if z["id"] == v["decision"]["id"]); assert item["kind"] == "Corrective action"
    assert client.post(f"/api/decisions/{v['decision']['id']}/move", json={"status": "approved"}).status_code == 200
    v = client.get(f"/api/investigations/{iid}").json(); assert v["status"] == "approved" and done(v)["approved"] and not done(v)["done"]
    step(client, iid, "move", status="in_progress"); assert client.get("/api/decisions").json() and step(client, iid, "move", status="monitoring", on="2026-06-30")["implemented_on"] == "2026-06-30"
    v = client.get(f"/api/investigations/{iid}").json(); e = v["result"]
    # before: 60 days of 3 h in 20 planned hours; after: 60 days of 1 h
    assert e["state"] == "measured" and e["before"] == pytest.approx(.15) and e["after"] == pytest.approx(.05) and e["change"] == pytest.approx(-2 / 3) and e["reached"] and v["target"] == pytest.approx(.105) and e["baseline"]["to"] == "2026-06-29"
    assert "followed by 67% less" in e["text"] and "prove" in e["text"] and v["status"] == "monitoring" and not v["verified"]                                                   # a better figure closes nothing
    step(client, iid, "move", 422, status="resolved"); v = step(client, iid, "verify"); assert v["verified"]["result"]["confidence"] in ("low", "medium")
    v = step(client, iid, "move", status="resolved", note="Bearing replaced; stops fell for 60 days."); assert v["resolved_on"] and all(done(v).values())
    step(client, iid, "move", status="closed"); assert step(client, iid, "move", status="under_investigation", note="It is back")["implemented_on"] is None
    with SessionLocal() as db:
        assert {"investigation_opened", "investigation_cause", "investigation_action_proposed", "investigation_verified"} <= set(db.scalars(select(AuditLog.action)))


def test_a_rejected_action_goes_back_and_a_withdrawn_one_leaves_approvals(client):
    i = fresh(client, "rc reject", 60); load(client, "downtime", i, DT + "".join(f"J{n},{P1},RJ,,,,2026-07-{n + 1:02d} 08:00,2026-07-{n + 1:02d} 10:00,,,Mechanical failure,\n" for n in range(20)))
    iid = opened(client, i)[1].json()["id"]; step(client, iid, "move", status="under_investigation")
    d = step(client, iid, "action", action="Buy a new machine now")["decision"]["id"]; client.post(f"/api/decisions/{d}/move", json={"status": "rejected", "reason": "Too expensive"})
    v = client.get(f"/api/investigations/{iid}").json(); assert v["status"] == "evidence_collected" and v["decision"] is None and "Too expensive" in v["log"][0]["text"]
    d = step(client, iid, "action", action="Repair the machine")["decision"]["id"]; step(client, iid, "move", 422, status="evidence_collected"); step(client, iid, "move", status="evidence_collected", note="Wrong machine")
    with SessionLocal() as db:
        assert db.get(Decision, d).status == "superseded"


def test_more_analysis_works_for_a_corrective_action(client):
    i = fresh(client, "rc analysis", 60); load(client, "downtime", i, DT + "".join(f"G{n},{P1},AN,,,,2026-07-{n + 1:02d} 08:00,2026-07-{n + 1:02d} 10:00,,,Mechanical failure,\n" for n in range(20)))
    iid = opened(client, i)[1].json()["id"]; step(client, iid, "move", status="under_investigation"); d = step(client, iid, "action", action="Repair the machine")["decision"]["id"]
    client.post(f"/api/decisions/{d}/move", json={"status": "needs_analysis", "reason": "Is it still there?"}); tick()
    with SessionLocal() as db:
        x = db.get(Decision, d); assert x.status == "proposed" and "20 stops" in " ".join(x.evidence["analysis"]["points"])


def test_missing_records_never_look_like_an_improvement(client):
    """Stoppages are recorded for July only. An action on 1 August must not seem to have worked."""
    i = fresh(client, "rc trap", 90); load(client, "downtime", i, DT + "".join(f"M{n},{P1},TR,,,,2026-07-{n + 1:02d} 08:00,2026-07-{n + 1:02d} 10:00,,,Mechanical failure,\n" for n in range(31)))
    x, r = opened(client, i); iid = r.json()["id"]
    with SessionLocal() as db:
        inv = db.get(Investigation, iid); inv.baseline = {**iv.value(db, inv, date(2026, 7, 1), date(2026, 7, 31))}; inv.implemented_on, inv.status = date(2026, 8, 1), "monitoring"; db.commit()
        assert iv.evaluate(db, inv)["state"] == "not_measurable"
    step(client, iid, "verify", 409)
    save(*[DowntimeEvent(dataset_id=i, ref=f"E{n}", plant_id=pid("Guwahati"), start_at=datetime(2026, 8, 1, 8) + timedelta(days=n), end_at=datetime(2026, 8, 1, 10) + timedelta(days=n), minutes=120, reason_state="not_recorded", machine_id=x["subject"]["machine_id"]) for n in range(10)])
    with SessionLocal() as db:
        assert iv.evaluate(db, db.get(Investigation, iid))["state"] == "not_measurable"                 # ten covered days are still too few


# ================= automations =================
def run(client, key, i):
    r = client.post(f"/api/automations/{key}/run", json={"dataset_id": i}); assert r.status_code == 202, r.text
    tick(); x = client.get(f"/api/automation-runs/{r.json()['id']}").json(); assert x["status"] == "succeeded", x["error"]
    return x


def test_automations_find_open_once_update_and_report(client):
    tick(); i = fresh(client, "rc auto", 60, a=dict(downtime_hours=4)); load(client, "downtime", i, DT + "".join(f"W{n},{P1},AUTO,,,,2026-08-{n % 28 + 1:02d} {8 + n // 28:02d}:00,2026-08-{n % 28 + 1:02d} {8 + n // 28:02d}:50,,Unplanned,{'Mechanical failure' if n < 30 else ''},High\n" for n in range(56))); tick()
    with SessionLocal() as db:
        first = db.scalars(select(Investigation).where(Investigation.dataset_id == i)).all(); assert first and all(x.status == "new" and x.run_id for x in first)                 # the import itself started them
        n = len(first)
    a = run(client, "rc_downtime", i); b = run(client, "rc_downtime", i)
    with SessionLocal() as db:
        ks = db.scalars(select(Investigation.finding_key).where(Investigation.dataset_id == i)).all(); assert len(ks) == len(set(ks)) and len(ks) >= n
    assert a["result"]["findings"] and b["result"]["findings"] and all("Evidence:" in " ".join(f["evidence"]) for f in b["result"]["findings"]) and any(s["key"] == "check" and s["status"] == "ok" for s in b["steps"])
    u = run(client, "rc_unknown", i); assert any("no recorded reason" in f["title"] or "without a recorded reason" in f["title"] for f in u["result"]["findings"])
    assert run(client, "rc_cross", i)["result"]["tables"] and run(client, "rc_orders", i) and run(client, "rc_quality", i)
    t = client.get(f"/api/briefing?dataset_id={i}").json(); assert "/investigations" in json.dumps(t)


def test_automation_limits_can_be_changed_and_a_closed_problem_is_not_reopened_without_news(client):
    i = fresh(client, "rc limits", 60, a=dict(downtime_hours=4)); assert client.put("/api/automations/rc_unknown", json={"config": {"unexplained": 101}}).status_code == 422
    client.put("/api/automations/rc_unknown", json={"config": {"open": False}}); run(client, "rc_unknown", i)
    with SessionLocal() as db:
        assert not db.scalar(select(func.count(Investigation.id)).where(Investigation.dataset_id == i))
    client.put("/api/automations/rc_unknown", json={"config": {"open": True, "least": "low"}}); run(client, "rc_unknown", i); v = client.get(f"/api/investigations?dataset_id={i}").json()["items"]; assert v
    for x in v:
        step(client, x["id"], "move", status="closed", note="Known. Reasons are being collected.")
    run(client, "rc_unknown", i); assert client.get(f"/api/investigations?dataset_id={i}").json()["open"] == 0
    client.put("/api/automations/rc_unknown", json={"config": {}})


def test_an_automation_fails_safely(client, monkeypatch):
    e = fresh(client, "rc autoempty"); r = client.post("/api/automations/rc_downtime/run", json={"dataset_id": e}).json(); tick(); x = client.get(f"/api/automation-runs/{r['id']}").json(); assert x["status"] == "failed" and "no records" in x["error"]
    i = fresh(client, "rc autofail", 40)
    monkeypatch.setattr(cs, "analyse", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret detail"))); r = client.post("/api/automations/rc_downtime/run", json={"dataset_id": i}).json(); tick(); x = client.get(f"/api/automation-runs/{r['id']}").json()
    assert x["status"] == "failed" and "secret detail" not in json.dumps(x)
    with SessionLocal() as db:
        assert not db.scalar(select(func.count(Investigation.id)).where(Investigation.dataset_id == i))


# ================= questions =================
QUESTIONS = ["Why is Guwahati underperforming?", "What is causing the highest downtime?", "Which machines lose the most production hours?", "Why are orders delayed?", "Which products have the highest rejection rates?", "Is downtime contributing to quality problems?", "Which plant has the most unexplained downtime?",
             "What should management investigate first?", "How much money are these problems costing us?", "What happens if downtime falls by 20%?", "Which problems have improved this month?", "Are the same defects recurring?"]


def test_the_twelve_questions_have_all_their_parts(client, small):
    for q in QUESTIONS:
        a = ask(client, small, q); assert a["intent"] == "root_cause" and a["headline"] and not a.get("failed"), q
        assert set(a["brief"]) == {"evidence", "calculations", "comparison", "level", "next"} and a["governance"]["category"] in ("allowed", "limited"), q
    a = ask(client, small, "Which plant has the most unexplained downtime?"); assert "Guwahati" in a["headline"] and "28 hours" in a["headline"] and a["brief"]["level"]["key"] == "unknown"
    a = ask(client, small, "What happens if downtime falls by 20%?"); assert a["basis"] == "scenario" and "what-if" in " ".join(a["brief"]["evidence"]).lower()


def test_without_records_the_answer_says_so(client):
    i = fresh(client, "rc ask nothing", 60); a = ask(client, i, "What is causing the highest downtime?"); assert "do not say why" in a["headline"] and a["brief"]["level"]["key"] == "unknown"
    a = ask(client, i, "Which machines lose the most production hours?"); assert "no stoppage with a machine" in a["headline"]


# ================= access =================
def test_roles_see_only_what_they_may(client, small, keys):
    ops, fin, ceo, mgr = (H(keys[k]) for k in ("Operations", "Finance", "CEO", "Plant"))
    d = see(client, "/api/root-cause", small, ops); assert d["money"] is None and all(f["money"] is None for f in d["findings"])
    r = see(client, "/api/root-cause/records/downtime", small, ops); assert "recorded_cost" not in r["columns"] and client.get("/api/root-cause/assumptions", headers=ops).status_code == 403
    d = see(client, "/api/root-cause", small, fin); assert set(d["subjects"]) == {"quality"} and d["hidden"] == ["Downtime", "Late orders"] and client.get(f"/api/root-cause/records/downtime?dataset_id={small}", headers=fin).status_code == 403
    d = see(client, "/api/root-cause", small, mgr); assert {p["plant"] for p in d["plants"]} == {P2} and P1 not in json.dumps(d)                                           # assigned to Baddi only
    assert client.get(f"/api/root-cause?dataset_id={small}&plant_ids={pid('Guwahati')}", headers=mgr).status_code == 403 and see(client, "/api/root-cause/records/downtime", small, mgr)["total"] == 0 and client.get(f"/api/root-cause/plant/{pid('Guwahati')}?dataset_id={small}&category=quality", headers=mgr).status_code == 403
    assert "customer" not in see(client, "/api/root-cause/records/delivery", small, mgr)["columns"] and "customer" in see(client, "/api/root-cause/records/delivery", small, ceo)["columns"]
    for h in (ops, fin, ceo, mgr):
        assert client.put("/api/root-cause/reasons", json={"domain": "downtime", "label": "Hacked"}, headers=h).status_code == 403
    assert client.put("/api/root-cause/assumptions", json={"key": "lost_share", "value": 10, "basis": "guess it"}, headers=ops).status_code == 403
    a = ask(client, small, "What is causing the highest downtime?", keys["Finance"]); assert "role" in a["headline"] and "Mechanical" not in json.dumps(a)
    assert client.get(f"/api/root-cause?dataset_id={small}").status_code == 401


def test_investigations_follow_the_same_limits(client, small, keys):
    ceo, mgr, fin = (H(keys[k]) for k in ("CEO", "Plant", "Finance"))
    with SessionLocal() as db:
        db.execute(update(Investigation).where(Investigation.dataset_id == small).values(status="closed")); db.commit()
    x = next(f for f in see(client, "/api/root-cause", small, ceo)["findings"] if f["plant"] == P1 and f["domain"] == "downtime")
    r = client.post(f"/api/investigations?dataset_id={small}", json={"finding": x["key"]}, headers=ceo); assert r.status_code == 201; iid = r.json()["id"]; assert r.json()["created_by"] == "Rohan"
    for h in (mgr, fin):
        assert client.get(f"/api/investigations/{iid}", headers=h).status_code == 404 and client.post(f"/api/investigations/{iid}/move", json={"status": "closed", "note": "x"}, headers=h).status_code == 404 and iid not in [i["id"] for i in client.get(f"/api/investigations?dataset_id={small}", headers=h).json()["items"]]
    assert client.post(f"/api/investigations?dataset_id={small}", json={"finding": x["key"]}, headers=mgr).status_code == 409
    step_ = lambda p, h, **b: client.post(f"/api/investigations/{iid}/{p}", json=b, headers=h)
    ops = H(keys["Operations"]); step_("move", ops, status="under_investigation"); d = step_("action", ops, action="Repair the machine")
    assert d.status_code == 200 and client.post(f"/api/decisions/{d.json()['decision']['id']}/move", json={"status": "approved"}, headers=ops).status_code == 403                       # who proposes may not approve without the right


def test_nobody_is_blamed_and_names_stay_out(client, small):
    d = json.dumps(see(client, "/api/root-cause", small)); r = see(client, "/api/root-cause/records/downtime", small)
    assert "recorded_by" not in d and "recorded_by" not in r["columns"] and "remarks" not in r["columns"]
    x = next(f for f in see(client, "/api/root-cause", small)["findings"] if f["kind"] == "unexplained"); assert "does not mean" in x["why"]


# ================= database =================
def test_migration_adds_only_new_tables_and_can_be_undone(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    import sqlalchemy as sa
    root = Path(__file__).resolve().parents[1]; url = f"sqlite:///{tmp_path}/m.db"; env = {**os.environ, "DATABASE_URL": url}
    al = lambda *a: subprocess.run([sys.executable, "-m", "alembic", *a], cwd=root, env=env, capture_output=True, text=True)
    assert al("upgrade", "0006").returncode == 0; e = sa.create_engine(url); before = {t: [str(c["type"]) + c["name"] for c in sa.inspect(e).get_columns(t)] for t in sa.inspect(e).get_table_names()}
    with e.begin() as c:
        c.execute(sa.text("insert into datasets (name, data_type, is_demo, created_at) values ('keep me', 'actual', 0, '2026-01-01')"))
    assert al("upgrade", "0007").returncode == 0; e.dispose(); after = {t: [str(c["type"]) + c["name"] for c in sa.inspect(e).get_columns(t)] for t in sa.inspect(e).get_table_names()}
    assert set(after) - set(before) == {"reason_codes", "machines", "downtime_events", "order_deliveries", "quality_inspections", "import_mappings", "cost_assumptions", "investigations", "investigation_log"} and all(after[t] == before[t] for t in before)
    assert al("downgrade", "0006").returncode == 0; e.dispose(); assert set(sa.inspect(e).get_table_names()) == set(before)
    with e.begin() as c:
        assert c.execute(sa.text("select name from datasets")).scalar() == "keep me"
