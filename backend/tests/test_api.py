import io

import pandas as pd
import pytest

from tests.conftest import SAMPLES

BASE = "Demo - Base scenario (Jan-Sep 2026)"
DISRUPT = "Demo - Malanpur disruption scenario (Jan-Sep 2026)"


def rank(client, ds, **params):
    r = client.get("/api/rankings", params={"dataset_id": ds, **params})
    assert r.status_code == 200, r.text
    return r.json()


def by_code(res):
    return {p["plant"].split()[0]: p for p in res["plants"]}


def test_health_and_seed(client, datasets):
    assert client.get("/api/health").json()["status"] == "ok"
    assert BASE in datasets and DISRUPT in datasets
    d = client.get(f"/api/datasets/{datasets[BASE]}").json()
    assert d["data_type"] == "simulated" and d["record_count"] == 2340 and d["plant_count"] == 3


def test_demo_data_is_internally_consistent(client, datasets):
    from app.database import SessionLocal
    from app.models import ProductionRecord
    with SessionLocal() as db:
        rows = db.query(ProductionRecord).filter_by(dataset_id=datasets[BASE]).all()
    assert all(r.rejected_qty <= r.produced_qty for r in rows)
    assert all(r.orders_on_time <= r.orders_completed for r in rows)
    assert all(r.downtime_hours <= r.scheduled_hours for r in rows)
    over = [r for r in rows if r.produced_qty > r.capacity_available * 1.0001]
    assert len(over) / len(rows) < 0.01     # only explicit rare exception events


def test_ranking_reflects_designed_plant_profiles(client, datasets):
    res = rank(client, datasets[BASE])
    p = by_code(res)
    assert [x["rank"] for x in res["plants"]] == [1, 2, 3]
    assert p["Malanpur"]["kpis"]["acceptance_rate"] > p["Baddi"]["kpis"]["acceptance_rate"] > p["Chengalpattu"]["kpis"]["acceptance_rate"]
    assert p["Chengalpattu"]["kpis"]["cost_index"] < p["Baddi"]["kpis"]["cost_index"] < p["Malanpur"]["kpis"]["cost_index"]
    assert p["Chengalpattu"]["kpis"]["machine_availability"] < p["Malanpur"]["kpis"]["machine_availability"]
    for pl in res["plants"]:
        assert 0 <= pl["overall_score"] <= 100 and pl["coverage"] == pytest.approx(1.0)
        assert pl["categories"]["quality"]["metrics"][0]["value"] == pytest.approx(pl["kpis"]["acceptance_rate"])


def test_dataset_switching_changes_results(client, datasets):
    a, b = by_code(rank(client, datasets[BASE], date_from="2026-07-01", date_to="2026-09-30")), by_code(rank(client, datasets[DISRUPT], date_from="2026-07-01", date_to="2026-09-30"))
    assert b["Malanpur"]["overall_score"] < a["Malanpur"]["overall_score"] - 5
    assert b["Chengalpattu"]["overall_score"] > a["Chengalpattu"]["overall_score"]
    assert b["Malanpur"]["rank"] > a["Malanpur"]["rank"]


def test_previous_period_comparison(client, datasets):
    res = rank(client, datasets[DISRUPT], date_from="2026-07-01", date_to="2026-09-30")
    assert res["previous_period"]["date_from"] == "2026-03-31" and res["previous_period"]["date_to"] == "2026-06-30"
    m = by_code(res)["Malanpur"]
    assert m["score_change"] < 0 and m["rank_change"] <= 0


def test_filters_by_product_category_plant(client, datasets):
    res = rank(client, datasets[BASE], plant_ids="1,2")
    assert len(res["plants"]) == 2
    cats = client.get("/api/master/categories").json()
    soap = next(c for c in cats if c["name"] == "Toilet soaps")["id"]
    res = rank(client, datasets[BASE], category_id=soap)
    assert {p["plant"].split()[0] for p in res["plants"]} == {"Chengalpattu", "Malanpur"}   # Baddi has no soap compatibility/data
    assert client.get("/api/rankings", params={"dataset_id": datasets[BASE], "date_from": "2030-01-01"}).json()["empty"] is True


def test_weights_are_configurable_and_change_ranking(client, datasets):
    base = rank(client, datasets[BASE])
    r = client.put("/api/settings/weights", json={"weights": {"production": 0, "cost": 100, "quality": 0, "capacity": 0, "operational": 0, "delivery": 0}})
    assert r.status_code == 200
    cost_first = rank(client, datasets[BASE])
    assert cost_first["plants"][0]["plant"].startswith("Chengalpattu")
    r = client.put("/api/settings/weights", json={"weights": {"quality": 100}})
    assert rank(client, datasets[BASE])["plants"][0]["plant"].startswith("Malanpur")
    assert client.put("/api/settings/weights", json={"weights": {"quality": -5}}).status_code == 422
    assert client.put("/api/settings/weights", json={"weights": {}}).status_code == 422
    client.put("/api/settings/weights", json={"weights": {"production": 25, "cost": 20, "quality": 20, "capacity": 15, "operational": 10, "delivery": 10}})
    assert [p["plant"] for p in rank(client, datasets[BASE])["plants"]] == [p["plant"] for p in base["plants"]]


def test_overview_trends_plant_compare_products(client, datasets):
    ds = datasets[BASE]
    ov = client.get("/api/overview", params={"dataset_id": ds}).json()
    assert ov["plant_count"] == 3 and ov["best"] and ov["lowest"] and ov["network"]["total_production"] > 0
    assert len({m["period"] for m in ov["monthly"]}) == 9
    t = client.get("/api/trends", params={"dataset_id": ds, "granularity": "quarter"}).json()
    assert len(t["periods"]) == 3
    assert client.get("/api/trends", params={"dataset_id": ds, "granularity": "decade"}).status_code == 422
    pid = client.get("/api/master/plants").json()[0]["id"]
    d = client.get(f"/api/plants/{pid}/analytics", params={"dataset_id": ds}).json()
    assert d["result"]["rank"] and len(d["history"]) == 9 and d["compatibility"]
    c = client.get("/api/compare", params={"dataset_id": ds, "plant_ids": "1,2"}).json()
    assert len(c["plants"]) == 2
    assert client.get("/api/compare", params={"dataset_id": ds, "plant_ids": "1"}).status_code == 422
    pa = client.get("/api/products/analysis", params={"dataset_id": ds}).json()
    assert len(pa["rows"]) == 10


def test_unknown_dataset_and_bad_params_give_structured_errors(client):
    r = client.get("/api/rankings", params={"dataset_id": 9999})
    assert r.status_code == 404 and r.json()["error"]["code"] == "dataset_not_found"
    r = client.get("/api/rankings", params={"date_from": "2026-05-01", "date_to": "2026-01-01"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "bad_date_range"


def test_exports(client, datasets):
    for fmt in ("csv", "xlsx"):
        r = client.get("/api/export/rankings", params={"dataset_id": datasets[BASE], "format": fmt})
        assert r.status_code == 200
        if fmt == "csv":
            txt = r.content.decode("utf-8-sig")
            assert "SIMULATED" in txt and "Reporting period" in txt and "Chengalpattu" in txt
        else:
            sheets = pd.read_excel(io.BytesIO(r.content), sheet_name=None)
            assert {"Report info", "Data", "KPI definitions", "Methodology"} <= set(sheets)
            assert "SIMULATED" in " ".join(sheets["Report info"]["Value"].astype(str))
    assert client.get("/api/export/plant/1", params={"dataset_id": datasets[BASE]}).status_code == 200
    assert client.get("/api/export/comparison", params={"dataset_id": datasets[BASE], "plant_ids": "1,2"}).status_code == 200


# ---------------- upload workflow ----------------
def upload(client, name, content=None):
    content = content if content is not None else (SAMPLES / name).read_bytes()
    return client.post("/api/uploads", files={"file": (name, content)})


def test_upload_rejects_bad_files(client):
    assert upload(client, "evil.exe", b"MZ").status_code == 415
    assert upload(client, "empty.csv", b"").status_code == 422
    r = upload(client, "broken.xlsx", b"hello")
    assert r.status_code == 422
    r = upload(client, "one.csv", b"a\n1\n")
    assert r.status_code == 422


def test_full_csv_upload_flow_with_errors_and_traceability(client):
    r = upload(client, "sample_messy_columns_with_errors.csv")
    assert r.status_code == 201
    pv = r.json()
    uid = pv["upload_id"]
    assert pv["row_count"] == 1021 or pv["row_count"] > 500
    mapping = {f: s["column"] for f, s in pv["suggestions"].items()}
    body = {"mapping": mapping, "create_missing_master": False}
    v = client.post(f"/api/uploads/{uid}/validate", json=body).json()
    assert v["can_import"] and v["counts"]["rows_with_errors"] == 6
    rep = client.post(f"/api/uploads/{uid}/validation-report?format=csv", json=body)
    assert rep.status_code == 200 and "unknown_plant" in rep.text
    assert client.post(f"/api/uploads/{uid}/validation-report?format=xlsx", json=body).status_code == 200
    imp = client.post(f"/api/uploads/{uid}/import", json={**body, "dataset_name": "Upload test A", "source": "pytest", "data_type": "actual"})
    assert imp.status_code == 200, imp.text
    out = imp.json()
    assert out["imported"] == v["counts"]["valid_rows"] and out["skipped"] == 6
    # cannot import twice
    assert client.post(f"/api/uploads/{uid}/import", json={**body, "dataset_name": "again"}).status_code == 409
    # history + dataset usable for analysis, flagged actual (not simulated)
    hist = client.get("/api/uploads").json()
    row = next(h for h in hist if h["id"] == uid)
    assert row["status"] == "imported" and row["dataset_id"] == out["dataset_id"]
    res = rank(client, out["dataset_id"])
    assert res["dataset"]["data_type"] == "actual" and len(res["plants"]) == 3
    # missing data is transparent: no energy/labor/maintenance columns -> those KPIs absent, categories still scored
    k = res["plants"][0]["kpis"]
    assert "energy_cost_per_unit" not in k and "maintenance_downtime_hours" not in k
    assert res["plants"][0]["categories"]["cost"]["score"] is not None   # cost index from unit cost x qty, benchmark = 3-plant median
    pytest.shared = out["dataset_id"]


def test_excel_upload_and_append_without_duplicating_history(client):
    r = upload(client, "sample_new_period.xlsx")
    assert r.status_code == 201
    pv = r.json()
    assert pv["sheets"] == ["Production"]
    mapping = {f: s["column"] for f, s in pv["suggestions"].items()}
    assert mapping["plant"] == "Manufacturing Unit" and mapping["produced_qty"] == "Production Volume"
    target = pytest.shared  # dataset from the CSV test (Apr-May) -> append Jun-Jul
    body = {"mapping": mapping, "append_to_dataset_id": target}
    out = client.post(f"/api/uploads/{pv['upload_id']}/import", json={**body, "dataset_name": "", "data_type": "actual"}).json()
    assert out["appended_to_existing"] and out["imported"] == 530
    ds = client.get(f"/api/datasets/{target}").json()
    assert ds["date_max"] == "2026-07-31"
    # re-uploading the same workbook adds nothing (duplicates against history are skipped)
    r2 = upload(client, "sample_new_period.xlsx").json()
    assert r2["duplicate_of_upload_id"] == pv["upload_id"]
    v = client.post(f"/api/uploads/{r2['upload_id']}/validate", json=body).json()
    assert v["counts"]["valid_rows"] == 0 and v["issues_by_code"]["duplicate_existing"] == 530
    assert client.post(f"/api/uploads/{r2['upload_id']}/import", json={**body, "dataset_name": ""}).status_code == 422
    assert client.get(f"/api/datasets/{target}").json()["record_count"] == out["imported"] + (ds["record_count"] - out["imported"])
    # simulated data cannot be appended into an actual dataset
    r3 = upload(client, "sample_new_period.xlsx").json()
    assert client.post(f"/api/uploads/{r3['upload_id']}/import", json={**body, "dataset_name": "", "data_type": "simulated"}).status_code in (409, 422)


def test_create_missing_master_option(client):
    csv = b"Date,Factory,Total Output\n2026-01-01,Nagpur Works,1000\n2026-01-02,Nagpur Works,1100\n"
    pv = upload(client, "new_plant.csv", csv).json()
    mapping = {f: s["column"] for f, s in pv["suggestions"].items()}
    assert client.post(f"/api/uploads/{pv['upload_id']}/validate", json={"mapping": mapping}).json()["issues_by_code"]["unknown_plant"] == 2
    v = client.post(f"/api/uploads/{pv['upload_id']}/validate", json={"mapping": mapping, "create_missing_master": True}).json()
    assert v["new_plants"] == ["Nagpur Works"] and v["can_import"]
    out = client.post(f"/api/uploads/{pv['upload_id']}/import", json={"mapping": mapping, "create_missing_master": True, "dataset_name": "Nagpur test", "data_type": "actual"}).json()
    res = rank(client, out["dataset_id"])
    p = res["plants"][0]
    # only production quantity exists: no fabricated scores for the rest
    assert p["status"] == "low_coverage" or p["overall_score"] is None
    assert p["categories"]["quality"]["score"] is None and p["categories"]["quality"]["missing"]


def test_master_data_crud_and_admin_token(client, monkeypatch):
    plants = client.get("/api/master/plants").json()
    assert any(p["is_demo"] for p in plants)
    comp = client.get("/api/master/compatibility").json()
    assert len(comp) == 15   # 10 original + 5 for Pondicherry and Guwahati
    r = client.patch(f"/api/master/compatibility/{comp[0]['id']}", json={"daily_capacity_units": 123456})
    assert r.json()["daily_capacity_units"] == 123456
    assert client.post("/api/master/plants", json={"code": "XYZ", "name": "Test Plant"}).status_code == 201
    assert client.post("/api/master/plants", json={"code": "XYZ", "name": "Other"}).status_code == 409
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "admin_token", "s3cret")
    assert client.patch(f"/api/master/plants/{plants[0]['id']}", json={"status": "Maintenance"}).status_code == 401
    ok = client.patch(f"/api/master/plants/{plants[0]['id']}", json={"status": "Maintenance"}, headers={"X-Admin-Token": "s3cret"})
    assert ok.status_code == 200
