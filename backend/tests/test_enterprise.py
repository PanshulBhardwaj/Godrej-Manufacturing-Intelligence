"""Landed-cost allocation, order book, profit, decisions, lifecycle and regressions for the December audit."""
import itertools
import json
import math
from datetime import date, timedelta

import pytest

from app.database import SessionLocal
from app.models import CustomerOrder, Dataset, Decision, OrderAllocation, PlantProduct, ProductionRecord
from app.services import allocation as al
from app.services import logistics as lg
from app.services import optimize as op

NET = "Demo - Five-plant network (Jan-Sep 2026)"
S, DUE = "2027-01-04", "2027-03-01"


@pytest.fixture(scope="module")
def ref(client):
    ds = {d["name"]: d["id"] for d in client.get("/api/datasets").json()}
    for p in client.get("/api/master/plants").json():            # other test files change plant status; start from a known state
        if p["is_demo"] and p["status"] != "Operational":
            client.patch(f"/api/master/plants/{p['id']}", json={"status": "Operational"})
    return {"ds": ds[NET], "P": {p["code"]: p["id"] for p in client.get("/api/master/products").json()},
            "PL": {p["code"]: p["id"] for p in client.get("/api/master/plants").json()},
            "D": {d["name"]: d["id"] for d in client.get("/api/allocation/options").json()["destinations"]}}


def ev(client, ref, city="Mumbai", qty=50_000, product="CINTHOL-ORG", code=200, **kw):
    r = client.post("/api/allocation/evaluate", json={"dataset_id": ref["ds"], "product_id": ref["P"][product], "destination_id": ref["D"][city], "quantity": qty, "start_date": S, "due_date": DUE, **kw})
    assert r.status_code == code, r.text
    return r.json()


# ---------------- landed cost ----------------
def test_landed_cost_reconciles_line_by_line(client, ref):
    client.put("/api/logistics/public-rates", json={"on": False})          # the plain estimate from distance; published prices have tests of their own
    try:
        r = ev(client, ref, qty=180_000)
    finally:
        client.put("/api/logistics/public-rates", json={"on": True})
    p = r["plan"]
    assert p["landed"] == pytest.approx(p["manufacturing"] + p["quality_loss"] + p["freight"] + p["handling"] + p["setup"], abs=0.01)
    assert p["contribution"] == pytest.approx(p["revenue"] - p["landed"], abs=0.01) and p["revenue"] == 180_000 * 13.2
    opt = {o["plant_id"]: o for o in r["options"]}
    for x in p["rows"]:
        o = opt[x["plant_id"]]
        assert x["trucks"] == math.ceil(x["units"] / 70_000)
        assert x["manufacturing"] + x["quality_loss"] == pytest.approx(x["units"] * o["unit_cost"] / o["acceptance"], abs=0.02)   # cost per GOOD unit
        assert x["freight"] == pytest.approx(x["trucks"] * round(o["distance_km"] * 55, 2), abs=0.05 * x["trucks"])


def test_transport_changes_the_chosen_plant(client, ref):
    south, north = ev(client, ref, "Chennai"), ev(client, ref, "Delhi")
    assert [x["plant"] for x in south["plan"]["rows"]] == ["Chengalpattu Plant"]
    assert [x["plant"] for x in north["plan"]["rows"]] == ["Malanpur Plant"]            # dearer to make, cheaper delivered
    assert north["transport_effect"]["changes_plan"] and north["transport_effect"]["extra_cost_if_ignored"] > 0
    assert any("Transport changes the answer" in x for x in north["reasons"])


def test_solver_matches_brute_force():
    P = [dict(plant_id=1, cap=60, good_cost=10.0, truck_cost=70.0, rej=.01, eff=5, busy_days=0, transit=2),
         dict(plant_id=2, cap=45, good_cost=11.5, truck_cost=20.0, rej=.02, eff=9, busy_days=1, transit=1),
         dict(plant_id=3, cap=80, good_cost=12.0, truck_cost=5.0, rej=.03, eff=4, busy_days=0, transit=4)]
    cost = lambda q: sum(p["good_cost"] * x + p["truck_cost"] * math.ceil(x / 20) + (30 if x else 0) for p, x in zip(P, q))
    for qty, mb in itertools.product((7, 40, 73, 120, 185), (0, 25)):
        feas = [(a, b, qty - a - b) for a in range(61) for b in range(46) if 0 <= qty - a - b <= 80 and all(x == 0 or x >= mb for x in (a, b, qty - a - b))]
        got = al._solve(P, qty, 20, 30.0, mb, "landed")
        if not feas:
            assert got is None
            continue
        q = [got.get(p["plant_id"], 0) for p in P]
        assert sum(q) == qty and cost(q) == pytest.approx(min(map(cost, feas)), abs=1e-6)


def test_fifty_plants_solve_quickly():
    import random, time
    r = random.Random(1)
    P = [dict(plant_id=i, cap=r.randint(20_000, 400_000), good_cost=r.uniform(9, 11), truck_cost=r.uniform(4e3, 1.5e5), rej=.01, eff=r.uniform(5e3, 5e4), busy_days=0, transit=r.randint(1, 6)) for i in range(50)]
    t = time.time(); q = al._solve(P, 2_500_000, 70_000, 15_000.0, 0, "landed")
    assert sum(q.values()) == 2_500_000 and all(v <= P[k]["cap"] for k, v in q.items()) and time.time() - t < 16


def test_every_plan_is_feasible_and_on_time(client, ref):
    for city, qty, pr, ob in itertools.product(("Mumbai", "Kolkata"), (1_000, 1_900_000, 3_500_000), ("normal", "critical"), ("landed", "fastest", "quality")):
        r = ev(client, ref, city, qty, priority=pr, objective=ob)
        assert r["status"] == "optimal"
        caps = {o["plant_id"]: o["available_units"] for o in r["options"]}
        assert sum(x["units"] for x in r["plan"]["rows"]) == qty
        for x in r["plan"]["rows"]:
            assert 0 < x["units"] <= caps[x["plant_id"]]
            assert date.fromisoformat(x["delivery_date"]) <= date.fromisoformat(DUE) - timedelta(days=al.SAFETY_DAYS[pr])


def test_infeasible_order_reports_shortfall_and_a_date_that_works(client, ref):
    r = ev(client, ref, "Delhi", 9_000_000, due_date="2027-02-01")
    assert r["status"] == "infeasible" and r["plan"] is None and r["shortfall"] == 9_000_000 - r["max_deliverable"]
    assert ev(client, ref, "Delhi", 9_000_000, due_date=r["earliest_full_delivery"])["status"] == "optimal"
    before = (date.fromisoformat(r["earliest_full_delivery"]) - timedelta(days=1)).isoformat()
    assert ev(client, ref, "Delhi", 9_000_000, due_date=before)["status"] == "infeasible"


def test_free_capacity_never_makes_an_existing_booking_late():
    s = date(2027, 1, 4)                                       # a Monday; 6 working days a week
    f = lambda ready, book: al._free_capacity(100.0, s, ready, book)
    assert f(date(2027, 1, 9), []) == (600, 0)
    assert f(date(2027, 1, 9), [(date(2027, 1, 6), 250)]) == (350, 250)
    assert f(date(2027, 1, 9), [(date(2027, 1, 16), 1000)]) == (200, 0)      # the later job needs 400 of the first 600
    assert f(date(2027, 1, 9), [(date(2027, 1, 16), 5000)]) == (0, 0)


def test_input_errors(client, ref):
    ev(client, ref, code=422, quantity=0); ev(client, ref, code=422, quantity=10.5); ev(client, ref, code=404, destination_id=999)
    ev(client, ref, code=422, due_date="2026-12-01"); ev(client, ref, code=422, priority="asap")


def test_stored_lane_overrides_estimate_and_can_be_reverted(client, ref):
    lane = dict(plant_id=ref["PL"]["CGP"], destination_id=ref["D"]["Ahmedabad"], distance_km=1800, freight_per_truck=61000, loading_per_truck=2000, transit_days=5, source="Contract")
    assert client.put("/api/logistics/lane", json=lane).status_code == 200
    o = next(o for o in ev(client, ref, "Ahmedabad")["options"] if o["plant_id"] == lane["plant_id"])
    assert o["lane_class"] == "actual" and o["plan"]["freight"] == 61000 and o["transit_days"] == 5
    client.delete("/api/logistics/lane", params={"plant_id": lane["plant_id"], "destination_id": lane["destination_id"]})
    assert next(o for o in ev(client, ref, "Ahmedabad")["options"] if o["plant_id"] == lane["plant_id"])["lane_class"] == "public"


# ---------------- orders ----------------
def test_approval_reserves_capacity_and_blocks_double_booking(client, ref):
    body = {"dataset_id": ref["ds"], "product_id": ref["P"]["AER-SPRAY"], "destination_id": ref["D"]["Delhi"], "start_date": S, "due_date": "2027-02-01"}
    most = sum(o["available_units"] for o in ev(client, ref, "Delhi", 1000, "AER-SPRAY", due_date="2027-02-01")["options"])
    q = int(most * 0.7)
    a, b = (client.post("/api/orders", json={**body, "quantity": q}).json() for _ in range(2))
    assert a["status"] == "proposed"
    assert client.post(f"/api/orders/{a['id']}/approve").json()["status"] == "approved"
    x = client.post(f"/api/orders/{b['id']}/approve")
    assert x.status_code == 409 and x.json()["error"]["code"] == "no_longer_feasible"
    assert client.post(f"/api/orders/{a['id']}/approve").status_code == 409
    with SessionLocal() as db:
        assert db.query(OrderAllocation).filter_by(order_id=a["id"]).count() >= 1 and db.query(OrderAllocation).filter_by(order_id=b["id"]).count() == 0
        assert db.query(Decision).filter_by(order_id=a["id"]).one().status == "approved"
    assert client.get(f"/api/export/order/{a['id']}").status_code == 200
    assert client.post(f"/api/orders/{a['id']}/status", json={"status": "cancelled"}).status_code == 200      # capacity is released
    assert client.post(f"/api/orders/{b['id']}/approve").json()["status"] == "approved"
    client.post(f"/api/orders/{b['id']}/status", json={"status": "cancelled"})


def test_evaluate_stores_nothing(client, ref):
    def counts():
        with SessionLocal() as db:
            return db.query(CustomerOrder).count(), db.query(ProductionRecord).count(), db.query(Decision).count()
    a = counts(); ev(client, ref); client.get("/api/profit/shift", params={"dataset_id": ref["ds"], "from_plant": 1, "to_plant": 2, "share": .2})
    assert counts() == a


# ---------------- profit and decisions ----------------
def test_contribution_matches_raw_records(client, ref):
    s = client.get("/api/profit/summary", params={"dataset_id": ref["ds"]}).json()
    with SessionLocal() as db:
        rows = db.query(ProductionRecord).filter_by(dataset_id=ref["ds"]).filter(ProductionRecord.produced_qty > 0).all()
    price = {ref["P"]["CINTHOL-ORG"]: 13.2, ref["P"]["GNO1-SANDAL"]: 11.0, ref["P"]["EXPERT-CRM"]: 54.0, ref["P"]["GK-GOLDFLASH"]: 71.0, ref["P"]["AER-SPRAY"]: 128.0}
    rev, cost = sum((r.produced_qty - r.rejected_qty) * price[r.product_id] for r in rows), sum(r.total_cost for r in rows)
    assert s["total"]["revenue"] == pytest.approx(rev, rel=1e-9) and s["total"]["contribution"] == pytest.approx(rev - cost, rel=1e-9)
    assert sum(p["contribution"] for p in s["plants"]) == pytest.approx(s["total"]["contribution"], rel=1e-9)
    assert s["total"]["labour"] + s["total"]["energy"] + s["total"]["other"] == pytest.approx(s["total"]["cost"])


def test_opportunities_are_costed_and_respect_quality(client, ref):
    r = client.get("/api/profit/opportunities", params={"dataset_id": ref["ds"]}).json()
    assert r["items"] and all(o["saving"] > 0 and o["saving"] == pytest.approx(o["current_cost"] - o["alternative_cost"]) for o in r["items"])
    assert all(o[k] for o in r["items"] for k in ("problem", "evidence", "action", "calculation", "feasibility", "risk", "confidence", "assumptions"))
    gk = next(o for o in r["items"] if o["kind"] == "shift_volume" and "Good Knight" in o["title"])
    assert "Guwahati Plant +" not in gk["action"]          # cheapest, but below the 96.5% minimum acceptance


def test_decision_loop(client, ref):
    q = {"dataset_id": ref["ds"]}
    taken = {d["title"] for d in client.get("/api/decisions").json()["items"]}      # an automation may have proposed the first ones already
    o = next(x for x in client.get("/api/profit/opportunities", params=q).json()["items"] if x["title"] not in taken)
    mk = lambda **k: client.post("/api/decisions", params=q, json={"opportunity_id": o["id"], "title": o["title"], **k})
    d = mk(expected_saving=1).json()
    assert d["expected_saving"] == pytest.approx(o["saving"], abs=0.01) and mk().status_code == 409
    mv = lambda **k: client.post(f"/api/decisions/{d['id']}/move", json=k)
    assert mv(status="completed", actual_saving=5).status_code == 409        # cannot skip approval
    assert mv(status="deferred").status_code == 422                          # reason needed
    assert mv(status="approved", owner="Plant head").json()["owner"] == "Plant head"
    assert mv(status="completed").status_code == 422
    f = mv(status="completed", actual_saving=o["saving"] * 0.5).json()
    assert f["variance"] == pytest.approx(-o["saving"] * 0.5, abs=0.02) and [h["status"] for h in f["history"]] == ["proposed", "approved", "completed"]
    st = client.get("/api/decisions").json()["stats"]
    assert st["realised"] == pytest.approx(o["saving"] * 0.5, abs=0.02) and st["success_rate"] == 0


def test_shift_matches_hand_calculation(client, ref):
    q = {"dataset_id": ref["ds"], "product_id": ref["P"]["CINTHOL-ORG"], "from_plant": ref["PL"]["MLP"], "to_plant": ref["PL"]["CGP"], "share": 0.05}
    r = client.get("/api/profit/shift", params=q)
    assert r.status_code == 200, r.text
    x = r.json()["rows"][0]
    m = {(c["product"], c["plant"]): c for c in client.get("/api/profit/summary", params={"dataset_id": ref["ds"]}).json()["matrix"]}
    a, b = m[("Cinthol Original", "Malanpur Plant")], m[("Cinthol Original", "Chengalpattu Plant")]
    assert x["moved"] == pytest.approx(a["good"] * 0.05) and x["limited_by_capacity"] is False
    assert x["making_change"] == pytest.approx(a["good"] * 0.05 * (b["good_cost"] - a["good_cost"])) and x["making_change"] < 0
    big = client.get("/api/profit/shift", params={**q, "share": 1}).json()["rows"][0]
    assert big["limited_by_capacity"] is True and big["moved"] < big["requested"]
    assert client.get("/api/profit/shift", params={**q, "to_plant": q["from_plant"]}).status_code == 422


# ---------------- plants ----------------
def test_new_plant_from_draft_to_allocation(client, ref):
    p = client.post("/api/master/plants", json={"code": "NSK", "name": "Nashik Plant", "status": "Draft"}).json()
    life = lambda a: client.post(f"/api/master/plants/{p['id']}/lifecycle", json={"action": a})
    assert life("activate").status_code == 422
    client.post("/api/master/compatibility", json={"plant_id": p["id"], "product_id": ref["P"]["CINTHOL-ORG"], "daily_capacity_units": 50000})
    client.put(f"/api/master/plants/{p['id']}/profile", json={"latitude": 20.0, "longitude": 73.79})
    assert life("activate").json()["status"] == "Operational"
    rk = client.get("/api/rankings", params={"dataset_id": ref["ds"]}).json()
    assert any(u["plant"] == "Nashik Plant" and u["reason"] == "Insufficient data" for u in rk["unscored"]) and all(x["plant"] != "Nashik Plant" for x in rk["plants"])
    assert any(x["plant"] == "Nashik Plant" and "No history" in x["reasons"][0] for x in ev(client, ref)["excluded"])
    # once it has records it takes part automatically, with no code change
    with SessionLocal() as db:
        for i in range(60):
            db.add(ProductionRecord(dataset_id=ref["ds"], plant_id=p["id"], product_id=ref["P"]["CINTHOL-ORG"], date=date(2026, 7, 5) + timedelta(days=i), planned_qty=30000, produced_qty=30000, rejected_qty=300,
                                    total_cost=240000, capacity_available=50000, scheduled_hours=22, downtime_hours=1, orders_completed=5, orders_on_time=5))
        db.commit()
    assert [x["plant"] for x in ev(client, ref)["plan"]["rows"]] == ["Nashik Plant"]
    n = client.get(f"/api/datasets/{ref['ds']}").json()["record_count"]
    assert life("deactivate").json()["status"] == "Inactive" and "Nashik Plant" not in [x["plant"] for x in ev(client, ref)["plan"]["rows"]]
    assert life("archive").json()["status"] == "Archived" and client.get(f"/api/datasets/{ref['ds']}").json()["record_count"] == n
    with SessionLocal() as db:
        db.query(ProductionRecord).filter_by(plant_id=p["id"]).delete(); db.commit()


# ---------------- audit regressions ----------------
def test_zero_capacity_and_unapproved_plants_get_nothing(client, ref):
    pid = ref["P"]["CINTHOL-ORG"]
    with SessionLocal() as db:
        c = db.query(PlantProduct).filter_by(plant_id=ref["PL"]["CGP"], product_id=pid).one()
        keep = (c.daily_capacity_units, c.approval_status)
        for cap, ap in ((0, "Approved"), (keep[0], "Rejected")):
            c.daily_capacity_units, c.approval_status = cap, ap; db.commit()
            r = client.post("/api/optimizations", json={"dataset_id": ref["ds"], "product_id": pid, "quantity": 100000, "start_date": S, "deadline": DUE}).json()
            assert all(not (a["plant"].startswith("Chengalpattu") and a["quantity"]) for a in r["allocation"])
            assert "Chengalpattu Plant" in [x["plant"] for x in ev(client, ref)["excluded"]] or cap == 0
            assert all(x["plant"] != "Chengalpattu Plant" for x in ev(client, ref)["plan"]["rows"])
        c.daily_capacity_units, c.approval_status = keep; db.commit()
    assert client.patch("/api/master/compatibility/1", json={"approval_status": "whatever"}).status_code == 422


def test_outage_plan_ends_inside_the_window_and_is_not_counted_twice(client, ref):
    o = {"plant_id": ref["PL"]["CGP"], "start_date": "2026-10-01", "end_date": "2026-10-03", "remaining_output_pct": 50}
    with SessionLocal() as db:
        ds = db.query(Dataset).filter(Dataset.name.like("Demo - Base%")).one().id
        run = lambda q, outs: op.optimize(db, dict(dataset_id=ds, product_id=ref["P"]["CINTHOL-ORG"], quantity=q, start_date=date(2026, 10, 1), deadline=date(2026, 10, 13), objective="cost", _skip_alternatives=True,
                                                   outages=[{**x, "start_date": date.fromisoformat(x["start_date"]), "end_date": date.fromisoformat(x["end_date"])} for x in outs]), persist=False)
        a, b = run(200000, [o]), run(200000, [o, o])
        assert a["plan"]["completion"] <= "2026-10-13"
        assert [x["capacity_limit"] for x in a["allocation"]] == [x["capacity_limit"] for x in b["allocation"]]
        full = [{**o, "plant_id": ref["PL"][c], "end_date": "2026-10-13", "remaining_output_pct": 0} for c in ("CGP", "MLP")]
        assert run(200000, full)["earliest_completion"] > "2026-10-13"
        assert sum(x["quantity"] for x in run(1000.5, [])["allocation"]) == 1001


def test_reset_demo_keeps_saved_results(client, ref):
    n = len(client.get("/api/optimizations").json())
    r = client.post("/api/admin/reset-demo")
    assert r.status_code == 200, r.text
    assert len(client.get("/api/optimizations").json()) == n and client.get(f"/api/datasets/{ref['ds']}").json()["name"] == NET


def test_import_of_similar_new_names_and_formula_text(client):
    csv = "Date,Factory,SKU,Total Output\n" + "".join(f"2026-0{m}-01,{p},{k},100\n" for m, (p, k) in enumerate([("Hyderabad Plant 1", "Sample Soap Alpha"), ("Hyderabad Plant 2", "Sample Soap Beta"), ('"=HYPERLINK(""http://x"",""y"")"', "Sample Soap Beta")], 1))
    pv = client.post("/api/uploads", files={"file": ("n.csv", csv.encode())}).json()
    r = client.post(f"/api/uploads/{pv['upload_id']}/import", json={"mapping": {"date": "Date", "plant": "Factory", "product": "SKU", "produced_qty": "Total Output"}, "create_missing_master": True, "dataset_name": "Similar"})
    assert r.status_code == 200 and r.json()["imported"] == 3, r.text
    t = client.get("/api/export/rankings", params={"dataset_id": r.json()["dataset_id"], "format": "csv"})
    assert ",=HYPERLINK" not in t.text and ',"=HYPERLINK' not in t.text
    import io, openpyxl
    x = client.get("/api/export/rankings", params={"dataset_id": r.json()["dataset_id"], "format": "xlsx"})
    assert all(c.data_type != "f" for ws in openpyxl.load_workbook(io.BytesIO(x.content)) for row in ws for c in row)


def test_write_endpoints_need_the_token(client, ref, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "admin_token", "s3cret")
    for m, u, b in (("post", "/api/orders", {"product_id": 1, "destination_id": 1, "quantity": 5}), ("post", "/api/orders/1/approve", None), ("post", "/api/decisions/1/move", {"status": "approved"}), ("put", "/api/logistics/assumptions", {}),
                    ("put", "/api/products/1/economics", {}), ("post", "/api/master/plants/1/lifecycle", {"action": "archive"})):
        assert getattr(client, m)(u, json=b).status_code == 401, u
    assert client.get("/api/uploads/1/preview").status_code == 401
    assert client.get("/api/assistant/runs", headers={"X-Admin-Token": "é".encode("latin-1")}).status_code == 401


def test_money_is_exact_decimal():
    assert str(lg.money(0.1 + 0.2)) == "0.30" and str(lg.money("2.675")) == "2.68"
