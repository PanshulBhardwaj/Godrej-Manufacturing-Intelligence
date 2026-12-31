"""Business data, versions, forecasts, stock, suppliers, sustainability, company profit, investments, outcomes and connections.
Expected values are worked out here by hand or with plain SQL, not copied from the engines."""
import io
import json
import threading
import zipfile
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.database import SessionLocal
from app.models import AutomationEvent, AutomationRun, CustomerOrder, DataCorrection, Dataset, Decision, DecisionOutcome, EnvironmentRecord, OrderInbox, Plant, Product, ProductionRecord, PurchaseRecord, SalesRecord, Setting, StockRecord
from app.services import allocation as al
from app.services import analytics as an
from app.services import automation as au
from app.services import decisions as dc
from app.services import demand as dm
from app.services import green, invest, maximise

NET = "Demo - Five-plant network (Jan-Sep 2026)"


@pytest.fixture(scope="module")
def ds(client):
    for p in client.get("/api/master/plants").json():
        if p["is_demo"] and p["status"] != "Operational":
            client.patch(f"/api/master/plants/{p['id']}", json={"status": "Operational"})
    return next(d["id"] for d in client.get("/api/datasets").json() if d["name"] == NET)


@pytest.fixture
def empty(client):
    with SessionLocal() as db:
        d = Dataset(name=f"Empty {id(object())}", data_type="simulated"); db.add(d); db.commit()
        return d.id


def up(client, text, name="x.csv"):
    r = client.post("/api/uploads", files={"file": (name, text if isinstance(text, bytes) else text.encode(), "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()["upload_id"]


def tick():
    au.ENGINE.tick(inline=True)


def last(key, ds):
    with SessionLocal() as db:
        return db.scalars(select(AutomationRun).where(AutomationRun.automation == key, AutomationRun.dataset_id == ds).order_by(AutomationRun.id.desc()).limit(1)).first()


def go(client, key, ds):
    r = client.post(f"/api/automations/{key}/run", json={"dataset_id": ds}); assert r.status_code == 202, r.text
    for _ in range(12):
        tick()
        x = last(key, ds)
        if x.status in ("succeeded", "partial", "failed"):
            return x
    raise AssertionError(x.status)


# ---------------- imports ----------------
SALES = 'Invoice Date,SKU,State,Qty,Net Sales (lakh)\n05/01/2026,Cinthol Original,Delhi,"1,200",0.15\n12/01/2026,  Cinthol   Original ,Delhi,900,0.11\n12/01/2026,Unknown soap,Delhi,5,1\n19/01/2026,Cinthol Original,Delhi,-4,1\n05/01/2026,Cinthol Original,Delhi,1200,0.15\n01/01/2031,Cinthol Original,Delhi,10,1\nnot a date,Cinthol Original,Delhi,10,1\n'


def test_mapping_checks_corrections_and_approval(client, empty):
    u = up(client, SALES)
    p = client.get(f"/api/business-data/sales/{u}").json()
    m = {k: v["column"] for k, v in p["suggestions"].items()}
    assert m == {"date": "Invoice Date", "product": "SKU", "region": "State", "units": "Qty", "revenue": "Net Sales (lakh)"}
    body = {"mapping": m, "dataset_id": empty}
    c = client.post(f"/api/business-data/sales/{u}/check", json=body).json()
    assert c["good"] == 2 and c["issues_by_code"] == {"unknown_product": 1, "negative": 1, "duplicate": 1, "future": 1, "unreadable": 1}
    assert [a["id"] for a in c["approvals"]] == ["unit:revenue"] and "lakh to rupees" in c["approvals"][0]["what"]
    r = client.post(f"/api/business-data/sales/{u}/import", json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "approval_needed"                      # a unit change is never silent
    r = client.post(f"/api/business-data/sales/{u}/import", json={**body, "approved": ["unit:revenue"]}).json()
    assert r["imported"] == 2 and r["refused"] == 5 and r["version"] == 1
    with SessionLocal() as db:
        s = db.scalars(select(SalesRecord).where(SalesRecord.dataset_id == empty).order_by(SalesRecord.date)).all()
        assert [(str(x.date), x.units, x.revenue) for x in s] == [("2026-01-05", 1200.0, pytest.approx(15000)), ("2026-01-12", 900.0, pytest.approx(11000))]
    k = client.get(f"/api/uploads/{u}/corrections").json()
    assert {"row": 2, "field": "units", "original": "1,200", "corrected": "1200", "rule": "number format", "approved_by": None} in k and any(x["rule"] == "extra spaces" for x in k) and any(x["approved_by"] for x in k)
    u2 = up(client, SALES)
    assert client.post(f"/api/business-data/sales/{u2}/check", json=body).json()["issues_by_code"]["already_there"] == 2


def test_odd_values_need_a_person(client, empty):
    rows = "".join(f"{date(2026, 1, 1) + timedelta(days=i)},Cinthol Original,{1000 + i}\n" for i in range(20))
    u = up(client, "date,product,units\n" + rows + "2026-02-10,Cinthol Original,980000\n")
    b = {"mapping": {"date": "date", "product": "product", "units": "units"}, "dataset_id": empty}
    a = client.post(f"/api/business-data/sales/{u}/check", json=b).json()["approvals"]
    assert [x["id"] for x in a] == ["odd:units:22"]


def test_versions_undo_and_events(client, ds, empty):
    head = "date,plant,electricity (MWh),solar kWh,water\n"
    b = lambda: {"mapping": {"date": "date", "plant": "plant", "electricity_kwh": "electricity (MWh)", "renewable_kwh": "solar kWh", "water_m3": "water"}, "dataset_id": empty, "approved": ["unit:electricity_kwh"]}
    u1 = up(client, head + "2026-01-01,Malanpur,100,20000,50\n2026-01-01,Baddi,100,200000,50\n")
    r = client.post(f"/api/business-data/environment/{u1}/import", json=b()).json()
    assert r["imported"] == 1 and r["refused"] == 1                                                      # solar above the total is impossible
    u2 = up(client, head + "2026-02-01,Malanpur,110,20000,51\n")
    client.post(f"/api/business-data/environment/{u2}/import", json=b())
    v = client.get(f"/api/datasets/{empty}/versions").json()
    assert [x["number"] for x in v] == [2, 1] and v[0]["summary"]["before"]["total"] == 100000 and v[0]["summary"]["after"]["total"] == 210000
    assert client.post(f"/api/versions/{v[0]['id']}/undo", json={"reason": " "}).status_code == 422
    assert client.post(f"/api/versions/{v[0]['id']}/undo", json={"reason": "wrong month"}).json()["removed"] == 1
    assert client.post(f"/api/versions/{v[0]['id']}/undo", json={"reason": "again"}).status_code == 409
    v = client.get(f"/api/datasets/{empty}/versions").json()
    assert v[0]["action"] == "undo" and v[0]["summary"]["undoes"] == 2 and v[1]["undone"] and v[0]["cannot_undo"]
    assert client.post(f"/api/business-data/environment/{u2}/import", json=b()).status_code == 409       # an undone file must be uploaded again
    with SessionLocal() as db:
        assert db.scalar(select(func.count(EnvironmentRecord.id)).where(EnvironmentRecord.dataset_id == empty)) == 1
        assert db.scalar(select(func.count(AutomationEvent.id)).where(AutomationEvent.dataset_id == empty, AutomationEvent.type == "environment.imported")) == 3


def test_production_append_can_be_undone_but_the_only_import_cannot(client):
    a = up(client, "Date,Plant,Product,Output,Total Cost\n2026-01-05,Malanpur,Cinthol Original,\"1,000\",9500\n")
    m = {"date": "Date", "plant": "Plant", "product": "Product", "produced_qty": "Output", "total_cost": "Total Cost"}
    r = client.post(f"/api/uploads/{a}/import", json={"mapping": m, "dataset_name": "Versions", "data_type": "simulated"}).json()
    assert r["version"] == 1 and r["corrections"] == 1
    d = r["dataset_id"]
    b = up(client, "Date,Plant,Product,Output,Total Cost\n2026-01-06,Malanpur,Cinthol Original,1100,9900\n")
    client.post(f"/api/uploads/{b}/import", json={"mapping": m, "dataset_name": "", "data_type": "simulated", "append_to_dataset_id": d})
    v = client.get(f"/api/datasets/{d}/versions").json()
    assert v[0]["summary"]["before"]["rows"] == 1 and v[0]["cannot_undo"] is None
    client.post(f"/api/versions/{v[0]['id']}/undo", json={"reason": "test"})
    v = client.get(f"/api/datasets/{d}/versions").json()
    assert "only production data" in v[-1]["cannot_undo"]


def test_dangerous_files_are_refused(client):
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("xl/vbaProject.bin", b"x")
    assert client.post("/api/uploads", files={"file": ("a.xlsx", z.getvalue())}).status_code == 415
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
        f.writestr("xl/a.xml", b"0" * (401 * 1024 * 1024))
    assert client.post("/api/uploads", files={"file": ("a.xlsx", z.getvalue())}).status_code == 413
    assert client.post("/api/uploads", files={"file": ("a.xlsx", b"PK broken")}).status_code == 422


def test_a_changed_price_and_capacity_start_the_right_work(client, ds):
    tick()
    with SessionLocal() as db:
        c, n0 = db.scalar(select(Product).where(Product.name.like("Cinthol%"))).id, db.scalar(select(func.max(AutomationEvent.id))) or 0
        o = OrderInbox(source="form", dedupe_key="ops-test", dataset_id=ds, raw={"product": "Cinthol Original", "destination": "Mumbai", "quantity": "1000"}, status="cannot_fulfil", issues=["x"]); db.add(o); db.commit(); oid = o.id
    client.put(f"/api/products/{c}/economics", json={"net_selling_price": 13.2})
    comp = client.get("/api/master/compatibility").json()[0]
    client.patch(f"/api/master/compatibility/{comp['id']}", json={"daily_capacity_units": comp["daily_capacity_units"]})
    with SessionLocal() as db:
        ev = [e.type for e in db.scalars(select(AutomationEvent).where(AutomationEvent.id > n0))]
        assert {"prices.changed", "capacity.changed", "order.received"} <= set(ev) and db.get(OrderInbox, oid).status == "received"
    for _ in range(12):
        tick()
    with SessionLocal() as db:
        assert db.get(OrderInbox, oid).status != "cannot_fulfil"


# ---------------- forecasts ----------------
def test_forecast_recovers_a_known_pattern_and_says_when_it_cannot():
    rng = np.random.default_rng(1)
    t = np.arange(130)
    s = pd.Series(1000 + 2 * t + 150 * np.sin(2 * np.pi * t / 52) + rng.normal(0, 20, 130), index=pd.date_range("2024-01-01", periods=130, freq="7D"))
    r = dm.forecast_series(s)
    f = np.arange(130, 143); real = 1000 + 2 * f + 150 * np.sin(2 * np.pi * f / 52)
    assert r["method"] == "Trend and yearly season" and np.abs(np.array(r["forecast"]) - real).mean() < 30 and r["reliability"] == "good" and 0.7 <= r["inside_range"] <= 0.9
    assert not dm.forecast_series(s[:20])["enough"] and "Only 20 weeks" in dm.forecast_series(s[:20])["why"]
    assert dm.forecast_series(pd.Series(rng.lognormal(3, 1.2, 80), index=s.index[:80]))["reliability"] == "weak"
    z = s[:60].copy(); z[rng.random(60) < 0.7] = 0
    assert "fewer than half" in dm.forecast_series(z)["why"]
    assert all("season" not in m["name"] for m in dm.forecast_series(s[:70])["methods"])                 # too short to know a season


def test_no_data_means_no_numbers(client, empty):
    d, s, u = (client.get(f"/api/{x}?dataset_id={empty}").json() for x in ("demand", "stock", "suppliers"))
    assert not (d["enough"] or s["enough"] or u["enough"]) and "not used instead" in d["why"] and d["products"] == [] and s["items"] == []
    g = client.get(f"/api/sustainability?dataset_id={empty}").json()
    assert not g["enough"] and "total" not in g


def test_stock_rules(client, ds):
    s = client.get(f"/api/stock?dataset_id={ds}").json()
    by = {i["item"]: i for i in s["items"]}
    x = by["Godrej No.1 Sandal"]
    assert x["status"] == "urgent" and x["days_cover"] == pytest.approx(x["units"] / x["per_day"]) and x["days_cover"] < x["lead_days"]
    assert x["order_point"] == pytest.approx(x["per_day"] * x["lead_days"] + x["safety_stock"]) and x["order_now"] == pytest.approx(x["per_day"] * (x["lead_days"] + 14) + x["safety_stock"] - x["units"])
    y = by["Good Knight Gold Flash"]
    assert y["status"] == "excess" and y["excess_units"] == pytest.approx(y["units"] - 90 * y["per_day"] - y["safety_stock"]) and s["excess_value"] >= y["excess_value"]
    safer = {i["item"]: i for i in client.get(f"/api/stock?dataset_id={ds}&service=0.99").json()["items"]}
    assert safer["Godrej No.1 Sandal"]["safety_stock"] > x["safety_stock"] and client.get(f"/api/stock?dataset_id={ds}&service=0.5").status_code == 422


def test_supplier_figures_by_hand(client, empty):
    with SessionLocal() as db:
        for i in range(6):
            d = date(2026, 1, 1) + timedelta(days=30 * i)
            db.add(PurchaseRecord(dataset_id=empty, order_date=d, promised_date=d + timedelta(days=10), received_date=d + timedelta(days=9), supplier="Good", material="Oil", quantity=100, unit_price=10, rejected_quantity=0))
            db.add(PurchaseRecord(dataset_id=empty, order_date=d, promised_date=d + timedelta(days=10), received_date=d + timedelta(days=9 if i else 16), supplier="Cheap", material="Oil", quantity=100, unit_price=9.8, rejected_quantity=10))
        db.commit()
    u = client.get(f"/api/suppliers?dataset_id={empty}").json()
    s = {x["supplier"]: x for x in u["suppliers"]}
    assert s["Good"]["on_time"] == 1 and s["Cheap"]["on_time"] == pytest.approx(5 / 6) and s["Cheap"]["rejects"] == pytest.approx(0.1)
    v = u["materials"][0]["suppliers"]
    assert [x["supplier"] for x in v] == ["Good", "Cheap"] and v[1]["real_price"] == pytest.approx(9.8 / 0.9)                     # cheaper on paper, dearer in fact
    assert "Good" in u["opportunities"][0]["title"] and u["opportunities"][0]["saving_year"] == pytest.approx((9.8 / 0.9 - 10) * 0.5 * 1200 * 0.5 * 365 / 150)


# ---------------- sustainability ----------------
def test_carbon_by_hand_and_the_planted_leak(client, ds):
    g = client.get(f"/api/sustainability?dataset_id={ds}").json()
    with SessionLocal() as db:
        E = EnvironmentRecord
        e, r, d, gas = db.execute(select(func.sum(E.electricity_kwh), func.sum(E.renewable_kwh), func.sum(E.diesel_l), func.sum(E.gas_m3)).where(E.dataset_id == ds)).one()
        made = db.scalar(select(func.sum(ProductionRecord.produced_qty)).where(ProductionRecord.dataset_id == ds))
    want = (e - r) * 0.727 + d * 2.68 + gas * 1.9
    assert g["total"]["co2_kg"] == pytest.approx(want) and g["rates"]["co2"] == pytest.approx(want / made) and g["rates"]["renewable"] == pytest.approx(r / e * 100)
    assert [(x["plant"], x["measure"], x["month"]) for x in g["unusual"]] == [("Pondicherry Plant", "water", "2026-09")]
    assert "Not counted" in g["boundary"] and "coal" in g["missing"][0]
    assert all(p["rupees"] is None for p in g["openings"])                                             # the recorded energy cost cannot be electricity alone, so no rupee claim


def test_unmeasured_is_never_zero(client, empty):
    with SessionLocal() as db:
        p = db.scalar(select(Plant).where(Plant.name.like("Malanpur%"))).id
        for i in range(25):
            db.add(ProductionRecord(dataset_id=empty, date=date(2026, 1, 1) + timedelta(days=i), plant_id=p, produced_qty=100))
        db.add(EnvironmentRecord(dataset_id=empty, date=date(2026, 1, 1), plant_id=p, water_m3=5)); db.commit()
    g = client.get(f"/api/sustainability?dataset_id={empty}").json()
    assert g["rates"]["co2"] is None and g["rates"]["energy"] is None and g["rates"]["water"] == pytest.approx(5 / 2500 * 1000) and g["total"]["co2_kg"] is None


def test_factor_needs_a_source_and_changes_the_result(client, ds):
    f = lambda v, s: client.put("/api/sustainability/factors", json={"grid_kg_per_kwh": {"value": v, "source": s}})
    assert f(0.7, " ").status_code == 422 and f(-1, "x").status_code == 422
    a = client.get(f"/api/sustainability?dataset_id={ds}").json()["total"]["co2_kg"]
    f(0.5, "Auditor 2026"); b = client.get(f"/api/sustainability?dataset_id={ds}").json()
    assert b["total"]["co2_kg"] < a and b["factors"]["grid_kg_per_kwh"]["source"] == "Auditor 2026"
    with SessionLocal() as db:
        db.delete(db.get(Setting, "emission_factors")); db.commit()


def test_sustainable_mode_changes_an_order_only_when_carbon_is_worth_it(client, ds):
    with SessionLocal() as db:
        c, dest = db.scalar(select(Product).where(Product.name.like("Cinthol%"))).id, next(d["id"] for d in client.get("/api/allocation/options").json()["destinations"] if d["name"] == "Lucknow")
    ask = lambda: client.post("/api/allocation/evaluate", json={"dataset_id": ds, "product_id": c, "destination_id": dest, "quantity": 60000}).json()
    try:
        a = ask()
        client.put("/api/sustainability/mode", json={"mode": "sustainable", "carbon_price": 0}); z = ask()
        client.put("/api/sustainability/mode", json={"mode": "sustainable", "carbon_price": 1000000}); b = ask()
        assert a["emissions"]["known"] and z["plan"]["landed"] == a["plan"]["landed"]
        assert b["emissions"]["co2_kg"] <= a["emissions"]["co2_kg"] + 1e-6 and b["plan"]["landed"] >= a["plan"]["landed"]
        assert any("CO₂ counts as" in x for x in b["assumptions"]) and not any("CO₂ counts as" in x for x in a["assumptions"])
        r = client.post(f"/api/maximise?dataset_id={ds}", json={"growth": 0.1, "service": 0.9}).json()
        best, eco = (next(p for p in r["plans"] if p["key"] == k) for k in ("best", "green"))
        assert eco["chosen"] and eco["co2_kg"] < best["co2_kg"] and eco["contribution"] < best["contribution"]
    finally:
        client.put("/api/sustainability/mode", json={"mode": "profit", "carbon_price": 2000})


# ---------------- company profit ----------------
def test_best_plan_beats_every_other_and_respects_limits(client, ds):
    r = client.post(f"/api/maximise?dataset_id={ds}", json={"growth": 0.1, "service": 0.9}).json()
    p = {x["key"]: x for x in r["plans"]}
    assert all(p["best"]["contribution"] >= x["contribution"] - 1 for x in p.values()) and p["cheapest"]["units"] == pytest.approx(p["best"]["units"], rel=1e-6) and p["spread"]["largest_share"] <= 0.6 + 1e-6
    for x in p["best"]["rows"]:
        assert x["used"] is None or x["used"] <= 1 + 1e-6
    today = {}
    for x in p["today"]["rows"]:
        today[x["product"]] = today.get(x["product"], 0) + x["units"]
    for prod, u in today.items():
        v = sum(x["units"] for x in p["best"]["rows"] if x["product"] == prod)
        assert 0.9 * u - 1 <= v <= 1.1 * u + 1
    c = [x["contribution"] for x in r["curve"]]
    assert c == sorted(c, reverse=True) and p["cut"]["co2_kg"] <= p["best"]["co2_kg"] * 0.9 + 1


def test_optimiser_matches_brute_force(ds):
    """A tiny network where the right answer can be found by trying every split."""
    t = pd.DataFrame([dict(product_id=1, plant_id=a, good=50.0, line=c, may_grow=True, per_good=1.0, price=10.0, good_cost=g, fr=f, co2_unit=0.0) for a, c, g, f in ((1, 80.0, 5.0, 4.0), (2, 70.0, 6.0, 1.0))] + [dict(product_id=2, plant_id=1, good=10.0, line=60.0, may_grow=True, per_good=1.0, price=20.0, good_cost=8.0, fr=1.0, co2_unit=0.0)])
    x = maximise._solve(t, {1: 90.0}, {1: 120.0, 2: 60.0}, {1: 0.0, 2: 0.0})
    best = max(((a * 1 + b * 3 + c * 11), a, b, c) for a in range(0, 81, 5) for b in range(0, 71, 5) for c in range(0, 61, 5) if a + b <= 120 and a + c <= 90)
    assert (x[0] * 1 + x[1] * 3 + x[2] * 11) == pytest.approx(best[0]) and x == pytest.approx(best[1:])


def test_closing_a_plant_and_bad_settings(client, ds):
    with SessionLocal() as db:
        ids = {n: i for i, n in db.execute(select(Plant.id, Plant.name)).all()}
    r = client.post(f"/api/maximise?dataset_id={ds}", json={"closed": [ids["Baddi (Katha) Plant"]]}).json()
    best = next(p for p in r["plans"] if p["key"] == "best")
    assert best["unmet"] > 0 and not [x for x in best["rows"] if x["plant"].startswith("Baddi") and x["units"] > 1] and any("cannot be made" in w for w in r["why"])
    assert client.post(f"/api/maximise?dataset_id={ds}", json={"closed": list(ids.values())}).status_code == 422 and client.post("/api/maximise", json={"growth": 9}).status_code == 422
    assert client.get(f"/api/maximise/{r['id']}").json()["gain"] == r["gain"]


# ---------------- investments ----------------
def test_npv_irr_and_payback_against_textbook_values():
    f = [-1000, 300, 400, 500, 200]
    assert invest.npv(0.10, f) == pytest.approx(-1000 + 300 / 1.1 + 400 / 1.21 + 500 / 1.331 + 200 / 1.4641) and invest.npv(invest.irr(f), f) == pytest.approx(0, abs=1e-6)
    assert invest.payback(f) == pytest.approx(2.6) and invest.irr([-100, 230, -132]) is None and invest.irr([-100, 10, 10]) == pytest.approx(-0.6, abs=0.1) and invest.payback([-100, 10]) is None


def test_investment_comparison(client, ds):
    o = dict(type="other", capex=1e7, saving=2.5e6)
    b = {"options": [{**o, "name": "Plain"}, {**o, "name": "Late", "ramp": [0, 1]}, {**o, "name": "Poor", "saving": 5e5}], "years": 10, "rate": 0.1, "tax": 0, "inflation": 0, "budget": 2e7}
    r = client.post(f"/api/investments?dataset_id={ds}", json=b).json()
    x = {i["name"]: i for i in r["options"]}
    assert x["Plain"]["npv"] == pytest.approx(-1e7 + 2.5e6 * (1 - 1.1 ** -10) / 0.1) and x["Plain"]["payback"] == pytest.approx(4) and x["Late"]["npv"] < x["Plain"]["npv"]
    assert x["Poor"]["verdict"].startswith("Loses") and x["Plain"]["break_even"] == pytest.approx(1e7 / (2.5e6 * (1 - 1.1 ** -10) / 0.1), rel=1e-4) and set(r["portfolio"]["names"]) == {"Plain", "Late"} and r["gaps"]
    assert x["Plain"]["low"] < x["Plain"]["npv"] < x["Plain"]["high"] and client.post("/api/investments", json={"options": [{**o, "name": "A1"}, {**o, "name": "a1"}]}).status_code == 422


# ---------------- decisions: approved is not done, estimated is not saved ----------------
def test_lifecycle_and_measured_result(client, ds):
    prod, plant = "Cinthol Original", "Malanpur Plant"
    with SessionLocal() as db:
        d = Decision(title=f"Cut labour cost on {prod} at {plant}", category="labour", dataset_id=ds, data_class="simulated", expected_saving=100000, status="proposed", evidence={"per_month": 100000}, history=[{"at": "2026-07-01", "status": "proposed", "by": "Test"}])
        db.add(d); db.commit(); i = d.id
        pid, pl = db.scalar(select(Product.id).where(Product.name == prod)), db.scalar(select(Plant.id).where(Plant.name == plant))
        q = [ProductionRecord.dataset_id == ds, ProductionRecord.plant_id == pl, ProductionRecord.product_id == pid, ProductionRecord.date >= date(2026, 8, 1)]
        old = [(r.id, r.labor_cost) for r in db.scalars(select(ProductionRecord).where(*q))]
        for r in db.scalars(select(ProductionRecord).where(*q)):
            r.labor_cost *= 0.8                                          # the change really worked: 20% less from 1 August
        db.commit()
    try:
        assert client.post(f"/api/decisions/{i}/outcome", json={"started_on": "2026-08-01"}).status_code == 409       # not approved yet
        client.post(f"/api/decisions/{i}/move", json={"status": "approved", "owner": "Asha", "due_date": "2026-08-15"})
        v = client.post(f"/api/decisions/{i}/outcome", json={"started_on": "2026-08-01"}).json()
        assert v["implementation"] == "Approved, not started" and v["actual_saving"] is None and v["overdue"] and v["reference"] == f"R-{i:04d}"
        assert client.post(f"/api/decisions/{i}/outcome", json={"actual_saving": 5}).status_code == 409                # nothing is saved before the work is done
        m = client.get(f"/api/decisions/{i}/measure").json()
        with SessionLocal() as db:
            made = db.scalar(select(func.sum(ProductionRecord.produced_qty)).where(*q)); spent = db.scalar(select(func.sum(ProductionRecord.labor_cost)).where(*q))
        assert m["state"] == "measured" and m["saving"] == pytest.approx(0.25 * spent, rel=0.15) and made and "not proof" in m["caution"]
        client.post(f"/api/decisions/{i}/move", json={"status": "in_progress"})
        r = go(client, "decision_tracking", ds)
        assert r.status == "succeeded" and any(f["key"] == f"seen:{i}" and f["good"] for f in r.result["findings"]) and any(f["key"] == f"late:{i}" for f in r.result["findings"])
        with SessionLocal() as db:
            assert db.get(Decision, i).status == "in_progress" and db.get(Decision, i).actual_saving is None and db.get(DecisionOutcome, i).evaluation["state"] == "measured"      # it never closes a decision
        client.post(f"/api/decisions/{i}/move", json={"status": "completed", "actual_saving": 40000})
        v = client.post(f"/api/decisions/{i}/outcome", json={"difference_reason": "Started late", "actual_co2_kg": 120, "basis": "finance"}).json()
        assert v["variance"] == -60000 and v["outcome"]["difference_reason"] == "Started late" and v["history"][-1]["status"] == "result recorded"
        late = client.get("/api/decisions").json()["stats"]
        assert late["realised"] >= 40000 and late["co2_realised_kg"] >= 120
    finally:
        with SessionLocal() as db:
            for k, c in old:
                db.get(ProductionRecord, k).labor_cost = c
            db.commit()


def test_following_many_decisions_at_once_gives_what_each_gives_alone(client, ds):
    """The run reads the records once and works out orders with the same start once. Each result must be the one of the decision alone, measured ones included."""
    cut, move = "Cut labour cost on Cinthol Original at Malanpur Plant", "Move Cinthol Original volume to lower-cost plants"
    many = [(cut, "labour", 8), (move, "shift_volume", 8), ("Order A", "order_allocation", 8), ("Order B", "order_allocation", 8), ("Order C", "order_allocation", 12),
            (cut, "order_allocation", 8), (move, "order_allocation", 8)]                          # a person can choose any title and category
    with SessionLocal() as db:
        new = [Decision(title=t, category=c, dataset_id=ds, status="in_progress", expected_saving=1) for t, c, _ in many]
        db.add_all(new); db.flush()
        db.add_all([DecisionOutcome(decision_id=d.id, started_on=date(2026, m, 1)) for d, (_, _, m) in zip(new, many)]); db.commit(); ids = [d.id for d in new]
    try:
        assert go(client, "decision_tracking", ds).status == "succeeded"
        with SessionLocal() as db:
            got = [{k: v for k, v in db.get(DecisionOutcome, i).evaluation.items() if k not in ("at", "run")} for i in ids]
            assert got == [json.loads(json.dumps(dc.evaluate(db, db.get(Decision, i), date(2026, m, 1)))) for i, (_, _, m) in zip(ids, many)]
        assert [g["state"] for g in got[:2]] == ["measured"] * 2 and got[4]["state"] == "too_early"
    finally:
        with SessionLocal() as db:
            for i in ids:
                db.delete(db.get(DecisionOutcome, i)); db.flush(); db.delete(db.get(Decision, i))
            db.commit()


def test_too_early_is_said(client, ds):
    with SessionLocal() as db:
        d = Decision(title="Cut rejects on Cinthol Original at Malanpur Plant", category="rejects", dataset_id=ds, status="in_progress", expected_saving=1); db.add(d); db.commit()
        assert dc.evaluate(db, d, date(2026, 9, 20))["state"] == "too_early" and dc.evaluate(db, d, date(2026, 12, 1))["state"] == "too_early"
        db.delete(d); db.commit()


# ---------------- the new automations ----------------
def test_each_new_automation_runs_and_reports(client, ds):
    q = go(client, "data_quality", ds); assert q.status == "succeeded" and "quality score" in q.result["numbers"][0]["label"].lower()
    s = go(client, "stock_watch", ds)
    assert s.status == "succeeded" and any(f["key"] == "short:Godrej No.1 Sandal" for f in s.result["findings"]) and any("No order is placed" in a for a in s.result["assumptions"])
    g = go(client, "sustainability", ds)
    assert g.status == "succeeded" and "Pondicherry" in g.headline and g.result["proposals"]
    again = go(client, "sustainability", ds)
    assert not again.result["proposals"] and all(f["state"] == "" for f in again.result["findings"])     # the same leak is not sent twice, and is not called new
    with SessionLocal() as db:
        n = db.scalar(select(func.count(Decision.id)).where(Decision.category == "sustainability", Decision.dataset_id == ds)); assert n == 1
    x = go(client, "executive_daily", ds)
    assert x.status == "succeeded" and {"Demand and stock", "Sustainability", "Data"} <= {r[0] for r in x.result["tables"][0]["rows"]} and any(st.status == "not_needed" for st in _steps(x.id))
    assert client.get(f"/api/automation-runs/{x.id}/export").status_code == 200
    c = go(client, "connections", ds); assert c.status == "succeeded" and "No connection" in c.headline


def _steps(rid):
    with SessionLocal() as db:
        return list(db.get(AutomationRun, rid).steps)


def test_automations_say_so_without_data(client, empty):
    s = go(client, "stock_watch", empty); g = go(client, "sustainability", empty); q = go(client, "data_quality", empty)
    assert s.status == g.status == q.status == "succeeded" and "not loaded" in s.headline and "nothing could be checked" in g.headline and not s.result["findings"]


def test_suspicious_import_is_flagged(client, empty):
    rows = lambda d0, k: "date,product,units\n" + "".join(f"{d0 + timedelta(days=i)},Cinthol Original,{k + i}\n" for i in range(40))
    b = {"mapping": {"date": "date", "product": "product", "units": "units"}, "dataset_id": empty}
    for t in (rows(date(2026, 1, 1), 1000), rows(date(2026, 3, 1), 90000)):
        client.post(f"/api/business-data/sales/{up(client, t)}/import", json=b)
    q = go(client, "data_quality", empty)
    assert any(f["key"].startswith("odd:2") for f in q.result["findings"])


# ---------------- connections ----------------
@pytest.fixture
def erp(monkeypatch):
    got = {"body": json.dumps([{"date": "2026-01-05", "product": "Cinthol Original", "units": 10}]).encode(), "seen": [], "code": 200}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            got["seen"].append(self.headers.get("Authorization"))
            self.send_response(got["code"]); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(got["body"]))); self.end_headers(); self.wfile.write(got["body"])
    s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    got["host"] = f"127.0.0.1:{s.server_port}"
    monkeypatch.setattr(get_settings(), "integration_hosts", got["host"])
    monkeypatch.setenv("INTEGRATION_ERP_TOKEN", "tok-123")
    yield got
    s.shutdown()


def test_connection_imports_reviews_and_fails_honestly(client, empty, erp):
    base = {"name": f"ERP {empty}", "system": "erp", "adapter": "https", "kind": "sales", "address": f"http://{erp['host']}/sales", "secret_env": "INTEGRATION_ERP_TOKEN", "dataset_id": empty, "enabled": True}
    add = lambda **k: client.post("/api/integrations", json={**base, **k})
    assert add(address="https://169.254.169.254/latest").status_code == 422 and add(address="http://localhost:1/").status_code == 422 and add(secret_env="DATABASE_URL").status_code == 422 and add(address=f"http://a:b@{erp['host']}/").status_code == 422
    i = add().json(); sync = lambda: client.post(f"/api/integrations/{i['id']}/sync", json={}).json()
    assert sync()["status"] == "imported" and erp["seen"] == ["Bearer tok-123"] and sync()["status"] == "nothing_new"
    erp["body"] = b'[{"date":"2026-01-06","product":"Nobody knows","units":5}]'; assert sync()["status"] == "needs_review"
    erp["body"] = b"<html>"; assert sync()["status"] in ("failed", "needs_review")
    erp["code"] = 500; r = sync(); assert r["status"] == "failed" and "500" in r["detail"]
    s = client.get("/api/integrations").text
    assert "tok-123" not in s and "INTEGRATION_ERP_TOKEN" in s
    with SessionLocal() as db:
        assert db.scalar(select(func.count(SalesRecord.id)).where(SalesRecord.dataset_id == empty)) == 1
    client.delete(f"/api/integrations/{i['id']}")


def test_folder_connection_stays_in_its_folder(client, empty, tmp_path, monkeypatch):
    (tmp_path / "drop").mkdir(); (tmp_path / "drop" / "s.csv").write_text("date,product,units\n2026-01-05,Cinthol Original,7\n")
    b = {"name": f"Drop {empty}", "system": "mes", "adapter": "folder", "kind": "sales", "address": "..", "dataset_id": empty, "enabled": True}
    assert client.post("/api/integrations", json={**b, "address": "drop"}).status_code == 422                # nothing is allowed by default
    monkeypatch.setattr(get_settings(), "integration_folder", str(tmp_path))
    assert client.post("/api/integrations", json=b).status_code == 422 and client.post("/api/integrations", json={**b, "address": "/etc"}).status_code == 422
    i = client.post("/api/integrations", json={**b, "address": "drop"}).json()
    r = go(client, "connections", empty)
    assert r.result["tables"][0]["rows"][0][2] == "Imported"
    client.delete(f"/api/integrations/{i['id']}")


def test_mail_is_off_until_an_administrator_allows_it(client, ds, monkeypatch):
    import socketserver
    got = []

    class S(socketserver.StreamRequestHandler):
        def handle(self):
            w = lambda t: self.wfile.write((t + "\r\n").encode()); w("220 x"); data = False
            for ln in self.rfile:
                t = ln.decode().rstrip()
                if data:
                    got.append(t)
                    if t == ".":
                        data = False; w("250 ok")
                elif t.upper().startswith("DATA"):
                    data = True; w("354 go")
                elif t.upper().startswith("QUIT"):
                    w("221 bye"); return
                else:
                    got.append(t); w("250 ok")
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), S); threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert client.put("/api/notifications", json={"enabled": True, "to": ["a@example.com"]}).status_code == 422
        for k, v in dict(smtp_host="127.0.0.1", smtp_port=srv.server_address[1], smtp_from="app@example.com").items():
            monkeypatch.setattr(get_settings(), k, v)
        assert client.put("/api/notifications", json={"enabled": True, "to": ["not an address"]}).status_code == 422
        go(client, "executive_weekly", ds); assert not got
        client.put("/api/notifications", json={"enabled": True, "to": ["boss@example.com"]})
        r = go(client, "executive_weekly", ds)
        assert r.status == "succeeded" and any("boss@example.com" in g for g in got) and any("SIMULATED" in g or "Simulated" in g for g in got)
        monkeypatch.setattr(get_settings(), "smtp_password", "x"); got.clear()
        r = go(client, "executive_weekly", ds); assert r.status == "partial" and r.result["headline"] and not any("boss" in g for g in got)      # no encryption: refused, report still there
    finally:
        client.put("/api/notifications", json={"enabled": False, "to": []}); srv.shutdown()


# ---------------- questions about the new data ----------------
def ask(client, ds, q, **k):
    r = client.post("/api/assistant/ask", json={"question": q, "dataset_id": ds, **k}); assert r.status_code == 200, r.text
    return json.loads(r.text.splitlines()[-1])["answer"]


@pytest.mark.parametrize("q, intent, words", [
    ("What will demand be next quarter?", "demand", "next 13 weeks"), ("Forecast demand for Cinthol", "demand", "Cinthol Original is forecast"), ("Will we run out of anything?", "stock", "Godrej No.1 Sandal"),
    ("Which products have excess inventory?", "stock", "units more than 90 days"), ("Which supplier is most reliable?", "suppliers", "most reliable"), ("Which plant emits the most CO2?", "sustainability", "CO₂ per unit"),
    ("Which plant uses the most water?", "sustainability", "Water per unit"), ("How sustainable are our plants?", "sustainability", "CO₂ per unit")])
def test_ask_uses_the_new_data(client, ds, q, intent, words):
    a = ask(client, ds, q)
    assert a["intent"] == intent and words in json.dumps(a, ensure_ascii=False) and a["table"]["rows"] and a["sources"] and a["link"] and not a.get("failed")


def test_ask_still_refuses_to_guess_without_it(client):
    bare = next(d["id"] for d in client.get("/api/datasets").json() if "Base scenario" in d["name"])
    for q in ("Which supplier is most reliable?", "How much stock do we have?", "What are our carbon emissions?"):
        a = ask(client, bare, q); assert a["governance"]["category"] == "unsupported" and not a["trace"], q


def test_purchases_on_their_way_count(client, empty):
    with SessionLocal() as db:
        for i in range(8):
            db.add(StockRecord(dataset_id=empty, date=date(2026, 1, 1) + timedelta(days=10 * i), item="Oil", units=300))
            db.add(PurchaseRecord(dataset_id=empty, order_date=date(2026, 1, 1) + timedelta(days=10 * i - 20), promised_date=date(2026, 1, 1) + timedelta(days=10 * i), received_date=date(2026, 1, 1) + timedelta(days=10 * i), supplier="A", material="Oil", quantity=200))
        db.commit()
    get = lambda: client.get(f"/api/stock?dataset_id={empty}").json()["items"][0]
    a = get(); assert a["per_day"] == pytest.approx(20) and a["status"] == "urgent" and a["on_order"] == 0        # 15 days left, 20 to restock
    with SessionLocal() as db:
        db.add(PurchaseRecord(dataset_id=empty, order_date=date(2026, 3, 1), promised_date=date(2026, 3, 18), supplier="A", material="Oil", quantity=5000)); db.commit()
    b = get(); assert b["status"] == "ok" and b["on_order"] == 5000 and b["next_delivery"] == "2026-03-18" and b["order_now"] == 0
    with SessionLocal() as db:
        db.query(PurchaseRecord).filter_by(dataset_id=empty, quantity=5000).update({"promised_date": date(2026, 4, 20)}); db.commit()
    assert get()["status"] == "urgent"                                                                               # it comes too late


def test_every_screen_opens_after_everything_has_run(client, ds):
    """A proposal without a rupee value once broke the briefing on PostgreSQL, which sorts empty values first."""
    for k in ("plant_performance", "profit_leakage", "stock_watch", "data_quality", "executive_monthly"):
        assert go(client, k, ds).status in ("succeeded", "partial")
    with SessionLocal() as db:
        d = Decision(title="Find out why something moved", category="sustainability", dataset_id=ds, data_class="simulated", status="proposed", evidence={}, history=[]); db.add(d); db.commit(); i = d.id
    try:
        b = client.get(f"/api/briefing?dataset_id={ds}"); assert b.status_code == 200 and b.json()["work"]["waiting_value"] and len(b.json()["watch"]) >= 3
        items = client.get(f"/api/approvals?dataset_id={ds}").json()["items"]
        x = next(z for z in items if z["type"] == "decision" and z["id"] == i); assert x["kind"] == "To check" and x["value"] is None
        assert next(z for z in items if z["title"].startswith("Buy more"))["from"] == "Demand and Stock Monitoring"
        from app.main import app
        bad = []
        for path, ops in app.openapi()["paths"].items():
            if "get" in ops:
                for v in ("1", str(i), "profit_leakage", "sales"):
                    s = client.get(__import__("re").sub(r"\{\w+\}", v, path), params={"dataset_id": ds}).status_code
                    if s >= 500:
                        bad.append((path, v, s))
        assert not bad
    finally:
        with SessionLocal() as db:
            db.delete(db.get(Decision, i)); db.commit()
