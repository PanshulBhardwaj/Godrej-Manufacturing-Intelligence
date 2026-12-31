import io
from datetime import datetime

import pandas as pd
import pytest

from tests.small import freeze

BASE = "Demo - Base scenario (Jan-Sep 2026)"


@pytest.fixture(autouse=True)
def september(monkeypatch):
    """The orders in this file are for October 2026. The app refuses days that have passed, so the clock stands at 28 September."""
    freeze(monkeypatch, datetime(2026, 9, 28, 9, 0))


def prod_id(client, name):
    return next(p["id"] for p in client.get("/api/master/products").json() if p["name"] == name)


def rec(client, ds, product, **kw):
    body = {"dataset_id": ds, "product_id": prod_id(client, product), "quantity": 200_000, "start_date": "2026-10-01", **kw}
    r = client.post("/api/recommendations", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_only_compatible_plants_are_considered(client, datasets):
    r = rec(client, datasets[BASE], "Cinthol Original")
    names = {p["plant"].split()[0] for p in r["ranking"]} | {e["plant"].split()[0] for e in r["excluded"]}
    assert "Baddi" in names                       # listed, but only as excluded: no compatibility record
    assert all(not p["plant"].startswith("Baddi") for p in r["ranking"])
    baddi = next(e for e in r["excluded"] if e["plant"].startswith("Baddi"))
    assert baddi["stage"] == "eligibility" and "never assumed" in baddi["reasons"][0]


def test_objective_changes_the_winner_and_differs_from_overall_rank(client, datasets):
    ds = datasets[BASE]
    cost = rec(client, ds, "Cinthol Original", objective="cost", deadline="2026-12-31")
    qual = rec(client, ds, "Cinthol Original", objective="quality", deadline="2026-12-31")
    assert cost["recommended"]["plant"].startswith("Chengalpattu")    # cheapest plant
    assert qual["recommended"]["plant"].startswith("Malanpur")        # best quality plant
    assert cost["ranking"][0]["suitability"]["score"] != qual["ranking"][0]["suitability"]["score"]
    # the product ranking is not simply the overall plant ranking
    assert len(cost["ranking"]) == 2 and all(p["overall_plant_rank"] for p in cost["ranking"])


def test_cost_estimate_is_quantity_times_unit_cost(client, datasets):
    r = rec(client, datasets[BASE], "Cinthol Original", deadline="2026-12-31")
    for p in r["ranking"]:
        assert p["est_total_cost"] == pytest.approx(p["est_unit_cost"] * 200_000, rel=1e-9)
        assert p["free_daily_capacity"] >= 0 and p["suitability"]["coverage"] == pytest.approx(1.0)


def test_capacity_and_deadline_gates(client, datasets):
    ds = datasets[BASE]
    r = rec(client, ds, "Cinthol Original", quantity=5_000_000, deadline="2026-10-15")
    assert r["recommended"] is None and r["ranking"] == []
    assert "No eligible plant can satisfy" in r["message"]
    assert all(e["stage"] == "feasibility" and "Cannot finish" in e["reasons"][0] for e in r["excluded"] if e["stage"] == "feasibility")
    ok = rec(client, ds, "Cinthol Original", quantity=100_000, deadline="2026-12-31")
    assert ok["recommended"] and ok["recommended"]["meets_deadline"] is True


def test_quality_requirement_excludes_plants(client, datasets):
    r = rec(client, datasets[BASE], "Cinthol Original", min_acceptance_pct=99.0)
    assert all(not p["plant"].startswith("Chengalpattu") for p in r["ranking"])
    assert any("below the required" in " ".join(e["reasons"]) for e in r["excluded"])


def test_validation_errors_and_history_and_export(client, datasets):
    pid = prod_id(client, "Cinthol Original")
    assert client.post("/api/recommendations", json={"product_id": pid, "quantity": 0}).status_code == 422
    assert client.post("/api/recommendations", json={"product_id": pid, "quantity": 10, "objective": "x"}).status_code == 422
    assert client.post("/api/recommendations", json={"product_id": pid, "quantity": 10, "start_date": "2026-10-10", "deadline": "2026-10-01"}).status_code == 422
    assert client.post("/api/recommendations", json={"product_id": 9999, "quantity": 10}).status_code == 404
    assert client.post("/api/recommendations", json={"product_id": pid, "quantity": 10, "weights": {"nope": 1}}).status_code == 422
    r = rec(client, datasets[BASE], "Godrej Expert Rich Creme")
    h = client.get("/api/recommendations").json()
    assert h and h[0]["id"] == r["id"] and h[0]["recommended"]
    assert client.get(f"/api/recommendations/{r['id']}").json()["product"]["name"] == "Godrej Expert Rich Creme"
    x = client.get(f"/api/export/recommendation/{r['id']}")
    sheets = pd.read_excel(io.BytesIO(x.content), sheet_name=None)
    assert {"Report info", "Ranking", "Assumptions"} <= set(sheets) and "SIMULATED" in " ".join(sheets["Report info"]["Value"].astype(str))
    assert "Suitability" in client.get(f"/api/export/recommendation/{r['id']}?format=csv").content.decode("utf-8-sig")


def test_missing_cost_data_is_not_scored_as_zero(client):
    csv = ("Date,Factory,SKU,Total Output,Defective Units\n" + "".join(f"2026-03-{d:02d},Malanpur Plant,Cinthol Original,100000,500\n2026-03-{d:02d},Chengalpattu Plant,Cinthol Original,100000,900\n" for d in range(1, 15))).encode()
    pv = client.post("/api/uploads", files={"file": ("p.csv", csv)}).json()
    mp = {f: s["column"] for f, s in pv["suggestions"].items()}
    ds = client.post(f"/api/uploads/{pv['upload_id']}/import", json={"mapping": mp, "dataset_name": "Rec sparse", "data_type": "actual"}).json()["dataset_id"]
    r = client.post("/api/recommendations", json={"dataset_id": ds, "product_id": prod_id(client, "Cinthol Original"), "quantity": 1000, "start_date": "2026-10-01"}).json()
    top = r["ranking"][0]
    assert top["est_unit_cost"] is None and top["est_total_cost"] is None
    assert {m["key"] for m in top["suitability"]["missing"]} >= {"cost"} and top["suitability"]["coverage"] < 1
