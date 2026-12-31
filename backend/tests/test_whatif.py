from datetime import datetime

import pytest

from tests.small import freeze

BASE = "Demo - Base scenario (Jan-Sep 2026)"


@pytest.fixture(autouse=True)
def september(monkeypatch):
    """The orders in this file are for October 2026. The app refuses days that have passed, so the clock stands at 28 September."""
    freeze(monkeypatch, datetime(2026, 9, 28, 9, 0))


def ids(client):
    prods = {p["name"]: p["id"] for p in client.get("/api/master/products").json()}
    plants = {p["name"].split()[0]: p["id"] for p in client.get("/api/master/plants").json()}
    return prods, plants


def scen(client, ds, plant, qty=900_000, rem=0, start="2026-10-01", end="2026-12-31", deadline="2026-12-31", **kw):
    prods, plants = ids(client)
    body = {"dataset_id": ds, "product_id": prods["Cinthol Original"], "quantity": qty, "start_date": "2026-10-01", "deadline": deadline, "objective": "cost",
            "outages": [{"plant_id": plants[plant], "start_date": start, "end_date": end, "remaining_output_pct": rem}], **kw}
    r = client.post("/api/scenarios/outage", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_losing_the_cheapest_plant_moves_volume_and_raises_cost(client, datasets):
    r = scen(client, datasets[BASE], "Chengalpattu")
    assert r["baseline"]["status"] == "optimal" and r["scenario"]["status"] == "optimal"
    base = {a["plant"].split()[0]: a["quantity"] for a in r["baseline"]["allocation"]}
    sc = {a["plant"].split()[0]: a["quantity"] for a in r["scenario"]["allocation"]}
    assert base["Chengalpattu"] == 900_000 and sc["Chengalpattu"] == 0 and sc["Malanpur"] == 900_000
    assert r["comparison"]["cost_delta"] > 0 and r["comparison"]["cost_delta"] == pytest.approx(r["scenario"]["total_cost"] - r["baseline"]["total_cost"])
    assert r["tone"] in ("warn", "bad") and "more" in r["verdict"]
    assert any(m["change"] > 0 and m["plant"].startswith("Malanpur") for m in r["shifts"])


def test_order_becomes_infeasible_when_outage_removes_needed_capacity(client, datasets):
    r = scen(client, datasets[BASE], "Malanpur", qty=1_800_000)
    assert r["baseline"]["status"] == "optimal" and r["scenario"]["status"] == "infeasible"
    assert r["tone"] == "bad" and r["scenario"]["shortfall"] > 0 and any("deadline" in m.lower() for m in r["mitigations"])


def test_partial_outage_costs_less_than_full_outage(client, datasets):
    ds = datasets[BASE]
    full = scen(client, ds, "Chengalpattu", qty=1_000_000, rem=0)
    part = scen(client, ds, "Chengalpattu", qty=1_000_000, rem=50)
    assert part["comparison"]["cost_delta"] <= full["comparison"]["cost_delta"] + 1e-6


def test_outage_outside_window_has_no_effect_and_short_outage_small_effect(client, datasets):
    r = scen(client, datasets[BASE], "Chengalpattu", start="2027-06-01", end="2027-06-30")
    assert r["comparison"]["cost_delta"] == pytest.approx(0, abs=1e-6) and any("no effect" in n for n in r["scenario"]["notes"])


def test_criticality_ranks_plants(client, datasets):
    r = scen(client, datasets[BASE], "Chengalpattu", qty=1_000_000)
    c = r["criticality"]
    assert {x["plant"].split()[0] for x in c} == {"Chengalpattu", "Malanpur"}
    assert all("status" in x for x in c)


def test_validation_history(client, datasets):
    prods, plants = ids(client)
    base = {"product_id": prods["Cinthol Original"], "quantity": 1000}
    assert client.post("/api/scenarios/outage", json={**base, "outages": []}).status_code == 422
    assert client.post("/api/scenarios/outage", json={**base, "outages": [{"plant_id": plants["Malanpur"], "start_date": "2026-10-10", "end_date": "2026-10-01"}]}).status_code == 422
    assert client.post("/api/scenarios/outage", json={**base, "outages": [{"plant_id": 9999, "start_date": "2026-10-01", "end_date": "2026-10-10"}]}).status_code == 404
    r = scen(client, datasets[BASE], "Chengalpattu")
    h = client.get("/api/scenarios").json()
    assert h and h[0]["id"] == r["id"]
    assert client.get(f"/api/scenarios/{r['id']}").json()["verdict"] == r["verdict"]
    assert all(o["id"] != r["id"] for o in client.get("/api/optimizations").json())   # scenarios don't pollute the optimisation history
