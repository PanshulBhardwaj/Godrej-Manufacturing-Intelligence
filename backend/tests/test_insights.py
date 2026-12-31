from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from app.services import quality as ql
from app.services import robustness as rb
from tests.conftest import SAMPLES
from tests.small import freeze

BASE = "Demo - Base scenario (Jan-Sep 2026)"


@pytest.fixture(autouse=True)
def september(monkeypatch):
    """The orders in this file are for October 2026. The app refuses days that have passed, so the clock stands at 28 September."""
    freeze(monkeypatch, datetime(2026, 9, 28, 9, 0))
DISRUPT = "Demo - Malanpur disruption scenario (Jan-Sep 2026)"


# ---------------- robustness ----------------
def test_robustness_clear_winner_is_robust_and_flip_point_is_correct():
    items = {"A": {"q": 95, "c": 60}, "B": {"q": 60, "c": 95}}
    r = rb.analyse(items, {"q": 80, "c": 20}, delta=0.1, trials=500)
    assert r["leader"] == "A" and r["verdict"] == "Robust" and r["items"][0]["p_top"] == 1.0
    cost_flip = next(f for f in r["flips"] if f["criterion"] == "c")
    # equal scores when 95*(1-g)+... : A wins until cost weight g where 95-35g/100*... (check numerically)
    g = cost_flip["raise_to"]["share"]
    assert cost_flip["raise_to"]["new_leader"] == "B"
    wa = lambda s: (95 * (100 - s) + 60 * s) / 100
    wb = lambda s: (60 * (100 - s) + 95 * s) / 100
    assert wa(g) < wb(g) and wa(g - 1) >= wb(g - 1)


def test_robustness_close_call_is_flagged_sensitive():
    items = {"A": {"q": 80, "c": 70}, "B": {"q": 70, "c": 80}}
    r = rb.analyse(items, {"q": 50, "c": 50}, delta=0.5, trials=1000)
    assert r["verdict"] == "Sensitive" and 0.3 < r["items"][0]["p_top"] < 0.7


def test_robustness_missing_scores_are_not_zero_and_are_deterministic():
    items = {"A": {"q": 90, "c": None}, "B": {"q": 80, "c": 99}}
    r1, r2 = rb.analyse(items, {"q": 50, "c": 50}, trials=300), rb.analyse(items, {"q": 50, "c": 50}, trials=300)
    assert r1["items"] == r2["items"]                      # seeded
    assert next(i for i in r1["items"] if i["name"] == "A")["base_score"] == pytest.approx(90)   # cost missing -> renormalised, not 0


def test_robustness_api(client, datasets):
    r = client.get("/api/robustness/rankings", params={"dataset_id": datasets[BASE], "delta": 0.3}).json()
    assert r["leader"].startswith("Malanpur") and r["verdict"] in ("Robust", "Fairly stable", "Sensitive") and len(r["items"]) == 3
    assert all(abs(sum(i["p_rank"]) - 1) < 1e-9 for i in r["items"])
    d = client.get("/api/robustness/rankings", params={"dataset_id": datasets[DISRUPT], "date_from": "2026-07-01", "date_to": "2026-09-30"}).json()
    assert d["leader"].startswith("Malanpur") is False          # disruption changes the leader
    pid = next(p["id"] for p in client.get("/api/master/products").json() if p["name"] == "Cinthol Original")
    s = client.post("/api/robustness/selection", json={"dataset_id": datasets[BASE], "product_id": pid, "quantity": 200000, "start_date": "2026-10-01", "deadline": "2026-12-31"})
    assert s.status_code == 200 and "Cinthol" in s.json()["scope"] and len(s.json()["items"]) == 2
    assert client.get("/api/robustness/rankings", params={"dataset_id": datasets[BASE], "delta": 5}).status_code == 422


# ---------------- backtest ----------------
def test_backtest_is_out_of_sample_and_valued_with_real_costs(client, datasets):
    r = client.post("/api/backtests", json={"dataset_id": datasets[BASE], "window_days": 28}).json()
    s = r["summary"]
    # earlier tests may have changed master data (e.g. a plant set to Maintenance); skipped windows must then be explained, not hidden
    assert s["windows"] >= 10 and s["windows"] + len(r["skipped"]) >= 30 and all(k["reason"] for k in r["skipped"])
    assert s["better"] + s["same"] + s["worse"] == s["windows"]
    assert s["saving"] == pytest.approx(s["actual_cost"] - s["recommended_cost"]) and s["recommended_cost"] > 0
    assert all(w["window_start"] >= r["request"]["history_start"] for w in r["windows"])          # first 30 days are history only
    assert any("SIMULATED DATA" in l for l in r["limits"])
    w = r["windows"][0]
    assert sum(w["actual_split"].values()) == pytest.approx(w["units"]) and sum(w["recommended_split"].values()) == pytest.approx(w["units"])
    assert 0 <= w["overlap"] <= 1


def test_backtest_validation_and_history(client, datasets):
    assert client.post("/api/backtests", json={"dataset_id": datasets[BASE], "window_days": 3}).status_code == 422
    one = client.post("/api/backtests", json={"dataset_id": datasets[BASE], "window_days": 56, "product_ids": [1]}).json()
    assert {w["product_id"] for w in one["windows"]} == {1}
    assert client.get("/api/backtests").json()[0]["id"] == one["id"]
    assert client.get(f"/api/backtests/{one['id']}").json()["summary"]["windows"] == one["summary"]["windows"]
    assert client.get("/api/backtests/99999").status_code == 404
    assert all(o["id"] != one["id"] for o in client.get("/api/optimizations").json())


# ---------------- data quality ----------------
def frame(n=60, **over):
    d = pd.DataFrame({"date": pd.bdate_range("2026-01-01", periods=n, freq="C", weekmask="Mon Tue Wed Thu Fri Sat"), "plant": "A", "product": "P", "produced_qty": 1000.0,
                      "total_cost": 10000.0, "rejected_qty": 10.0, "capacity_available": 1500.0, "scheduled_hours": 22.0, "downtime_hours": 1.0, "planned_qty": 1000.0,
                      "orders_completed": 4.0, "orders_on_time": 4.0, "lead_time_days": 3.0})
    for k, v in over.items():
        d[k] = v
    return d


def test_quality_clean_data_scores_well_and_dataset_report(client, datasets):
    r = ql.quality_report(frame(200))
    assert r["grade"] in ("Good", "Fair") and r["gap_share"] == 0 and r["outliers"]["rows_flagged"] == 0
    api = client.get(f"/api/datasets/{datasets[BASE]}/quality").json()
    assert api["grade"] == "Good" and api["dataset"]["data_type"] == "simulated" and any(c["feature"] == "Plant selection for a product" for c in api["conclusions"])


def test_quality_detects_gaps_outliers_rule_breaks_and_missing_columns():
    d = frame(120)
    d = d.drop(index=range(40, 52)).reset_index(drop=True)                    # a 12-day hole
    d.loc[10, "total_cost"] = 900000.0                                        # cost outlier
    d.loc[20, "rejected_qty"] = 400.0                                         # rejection > 10 %
    d.loc[30, "downtime_hours"] = 30.0                                        # downtime > schedule
    d = d.drop(columns=["lead_time_days", "orders_completed", "orders_on_time"])
    r = ql.quality_report(d)
    assert r["coverage"][0]["gaps"] and r["coverage"][0]["gaps"][0]["days"] >= 10
    assert r["outliers"]["rows_flagged"] >= 1 and any(s["metric"] == "Cost per unit" for s in r["outliers"]["samples"])
    rules = {x["rule"]: x["count"] for x in r["rule_breaks"]}
    assert rules["Rejection rate above 10%"] >= 1 and rules["Downtime longer than scheduled hours"] >= 1
    assert next(g for g in r["kpi_groups"] if g["group"] == "Delivery")["ok"] is False
    assert any(c["field"] == "lead_time_days" and c["status"] == "not provided" for c in r["completeness"])


def test_quality_short_history_and_single_plant_limits_conclusions():
    r = ql.quality_report(frame(12))
    assert any("only 12 days" in i["text"] for i in r["issues"])
    assert next(c for c in r["conclusions"] if c["feature"] == "Plant ranking")["status"] == "not possible"
    assert next(c for c in r["conclusions"] if c["feature"] == "Backtest of recommendations")["status"] == "not possible"


def test_quality_is_returned_with_upload_validation(client):
    pv = client.post("/api/uploads", files={"file": ("m.csv", (SAMPLES / "sample_messy_columns_with_errors.csv").read_bytes())}).json()
    mp = {f: s["column"] for f, s in pv["suggestions"].items()}
    v = client.post(f"/api/uploads/{pv['upload_id']}/validate", json={"mapping": mp}).json()
    assert v["quality"]["rows"] == v["counts"]["valid_rows"] and v["quality"]["conclusions"]
