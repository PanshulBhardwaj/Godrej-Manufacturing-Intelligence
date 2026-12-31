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


def pid(client, name):
    return next(p["id"] for p in client.get("/api/master/products").json() if p["name"] == name)


def opt(client, ds, product="Cinthol Original", **kw):
    body = {"dataset_id": ds, "product_id": pid(client, product), "quantity": 1_000_000, "start_date": "2026-10-01", "deadline": "2026-12-31", "objective": "cost", **kw}
    r = client.post("/api/optimizations", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def alloc(r):
    return {a["plant"].split()[0]: a["quantity"] for a in r["allocation"]}


def test_allocation_meets_quantity_and_capacity(client, datasets):
    r = opt(client, datasets[BASE])
    assert r["status"] == "optimal"
    assert sum(a["quantity"] for a in r["allocation"]) == 1_000_000
    for a in r["allocation"]:
        assert 0 <= a["quantity"] <= a["capacity_limit"] + 1e-6
    assert r["plan"]["total_cost"] == pytest.approx(sum(a["quantity"] * a["unit_cost"] for a in r["allocation"]))


def test_only_compatible_plants_receive_units(client, datasets):
    r = opt(client, datasets[BASE])
    assert "Baddi" not in alloc(r)                       # no compatibility record for Cinthol at Baddi
    assert any(e["plant"].startswith("Baddi") and e["stage"] == "eligibility" for e in r["excluded"])


def test_one_plant_gets_everything_when_it_is_cheapest_and_has_room(client, datasets):
    r = opt(client, datasets[BASE], quantity=900_000, objective="cost")
    assert alloc(r) == {"Chengalpattu": 900_000, "Malanpur": 0}


def test_cost_objective_is_never_beaten_by_other_plans(client, datasets):
    r = opt(client, datasets[BASE], quantity=1_800_000, objective="cost")
    best = r["plan"]["total_cost"]
    for a in r["alternatives"]:
        if a["feasible"] and a["metrics"]:
            assert a["metrics"]["total_cost"] >= best - 1e-6, a["label"]
    # and it splits the order when the cheapest plant cannot do it all (more plants than one)
    assert len([v for v in alloc(r).values() if v]) == 2


def test_cheapest_plant_is_filled_to_its_limit_first(client, datasets):
    r = opt(client, datasets[BASE], quantity=1_800_000, objective="cost")
    cheap = next(a for a in r["allocation"] if a["plant"].startswith("Chengalpattu"))
    assert cheap["quantity"] == pytest.approx(cheap["capacity_limit"], abs=1)
    assert any("capacity limit" in c for c in r["constraints"])


def test_other_objectives_behave_differently(client, datasets):
    ds = datasets[BASE]
    cost, tm, bal, qual = (opt(client, ds, quantity=1_800_000, objective=o) for o in ("cost", "time", "balance", "quality"))
    assert tm["plan"]["working_days"] <= cost["plan"]["working_days"]
    assert bal["plan"]["max_load"] <= cost["plan"]["max_load"] + 1e-9
    assert qual["plan"]["expected_acceptance"] >= cost["plan"]["expected_acceptance"] - 1e-9
    assert tm["plan"]["total_cost"] >= cost["plan"]["total_cost"] - 1e-6


def test_infeasible_order_explains_shortfall_and_earliest_date(client, datasets):
    r = opt(client, datasets[BASE], quantity=50_000_000, deadline="2026-10-31")
    assert r["status"] == "infeasible" and r["allocation"] == []
    assert r["shortfall"] > 0 and "Shortfall" in r["message"] and r["earliest_completion"]


def test_small_order_goes_to_one_plant_and_inventory_reduces_need(client, datasets):
    r = opt(client, datasets[BASE], quantity=20_000)
    assert len([a for a in r["allocation"] if a["quantity"]]) == 1
    r2 = opt(client, datasets[BASE], quantity=1_000_000, inventory_on_hand=300_000)
    assert r2["request"]["net_quantity"] == 700_000 and sum(a["quantity"] for a in r2["allocation"]) == 700_000
    r3 = opt(client, datasets[BASE], quantity=100_000, inventory_on_hand=150_000)
    assert r3["status"] == "no_production_needed"


def test_min_batch_forbids_small_allocations(client, datasets):
    r = opt(client, datasets[BASE], quantity=600_000, min_batch_units=250_000, objective="cost")
    for a in r["allocation"]:
        assert a["quantity"] == 0 or a["quantity"] >= 250_000
    assert any("Minimum batch" in c for c in r["constraints"])


def test_explanations_alternatives_and_no_fabricated_numbers(client, datasets):
    r = opt(client, datasets[BASE], objective="time")
    keys = {a["key"] for a in r["alternatives"]}
    assert {"cost", "time", "quality", "balance", "risk", "single", "pro_rata"} <= keys
    assert r["explanation"] and "Estimated cost" in r["explanation"][0]
    single = next(a for a in r["alternatives"] if a["key"] == "single")
    assert (not single["feasible"]) or single["metrics"]["total_cost"] >= opt(client, datasets[BASE])["plan"]["total_cost"] - 1e-6


def test_validation_history_and_exports(client, datasets):
    p = pid(client, "Cinthol Original")
    assert client.post("/api/optimizations", json={"product_id": p, "quantity": 0}).status_code == 422
    assert client.post("/api/optimizations", json={"product_id": p, "quantity": 10, "objective": "zzz"}).status_code == 422
    assert client.post("/api/optimizations", json={"product_id": p, "quantity": 10, "start_date": "2026-10-09", "deadline": "2026-10-01"}).status_code == 422
    assert client.post("/api/optimizations", json={"product_id": 9999, "quantity": 10}).status_code == 404
    r = opt(client, datasets[BASE])
    assert client.get("/api/optimizations").json()[0]["id"] == r["id"]
    assert client.get(f"/api/optimizations/{r['id']}").json()["plan"]["total_cost"] == r["plan"]["total_cost"]
    x = client.get(f"/api/export/optimization/{r['id']}")
    sheets = pd.read_excel(io.BytesIO(x.content), sheet_name=None)
    assert {"Report info", "Allocation", "Alternatives", "Constraints", "Why", "Assumptions"} <= set(sheets)
    assert "SIMULATED" in " ".join(sheets["Report info"]["Value"].astype(str))
    assert client.get(f"/api/export/optimization/{r['id']}?format=csv").status_code == 200


def test_phase2_still_unaffected_by_partial_mode(client, datasets):
    r = client.post("/api/recommendations", json={"dataset_id": datasets[BASE], "product_id": pid(client, "Cinthol Original"), "quantity": 5_000_000,
                                                   "start_date": "2026-10-01", "deadline": "2026-10-15"}).json()
    assert r["recommended"] is None and "No eligible plant can satisfy" in r["message"]
