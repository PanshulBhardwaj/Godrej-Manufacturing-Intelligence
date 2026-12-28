"""Published truck prices: a contract always beats them, every one names its source, and switching them off gives the old estimate back."""
import re

import pytest

from app.services import public_rates as pr


@pytest.fixture(autouse=True)
def back_on(client):
    yield
    client.put("/api/logistics/public-rates", json={"on": True})


def lanes(client):
    return {(l["plant"].split()[0], l["destination"]): l for l in client.get("/api/logistics").json()["lanes"]}


def test_every_route_of_the_table_is_complete_and_says_where_it_comes_from():
    for p, row in pr.RATES.items():
        assert set(row) <= set(pr.CITIES) and p in pr.PLANTS and len(row) == len(pr.CITIES)
        for c, (km, rs, kind, note) in row.items():
            assert kind in ("near", "worked") and note and len(note) < 150 and km >= pr_line(p, c) and 15 <= rs / km <= 240, (p, c)
            if kind == "near":
                assert re.search(r"raaho|fr8|trukky", note), (p, c)          # called published only when a platform is named


def pr_line(p, c):
    from app.services.logistics import haversine
    return haversine(*pr.PLANTS[p], *pr.CITIES[c]) * .98


def test_they_are_used_and_labelled_and_can_be_switched_off(client):
    a = lanes(client)[("Chengalpattu", "Delhi")]
    assert a["freight_per_truck"] == 77500 and a["data_class"] == "public" and "raaho" in a["source"] and pr.READ_ON in a["source"]
    assert client.put("/api/logistics/public-rates", json={"on": False}).json() == {"on": False}
    b = lanes(client)[("Chengalpattu", "Delhi")]
    assert b["data_class"] == "estimated" and b["freight_per_truck"] == pytest.approx(b["distance_km"] * 55, abs=.02)


def test_an_entered_rate_always_counts_first(client):
    x = lanes(client)[("Malanpur", "Mumbai")]
    k = dict(plant_id=x["plant_id"], destination_id=x["destination_id"])
    try:
        assert client.put("/api/logistics/lane", json={**k, "distance_km": 1200, "freight_per_truck": 41234, "loading_per_truck": 2000, "transit_days": 3, "source": "Contract"}).status_code == 200
        y = lanes(client)[("Malanpur", "Mumbai")]
        assert y["freight_per_truck"] == 41234 and y["data_class"] == "actual"
    finally:
        client.delete("/api/logistics/lane", params=k)
    assert lanes(client)[("Malanpur", "Mumbai")]["data_class"] == "public"


def test_a_place_that_is_not_listed_is_still_estimated():
    assert pr.find(12.69, 79.98, 9.93, 76.27) is None and pr.find(None, None, 28.61, 77.21) is None and pr.find(19.0, 73.0, 28.61, 77.21) is None


def test_the_plan_says_that_these_are_not_contract_rates(client):
    from datetime import date, timedelta
    ds = next(d["id"] for d in client.get("/api/datasets").json() if "Five-plant" in d["name"])
    c = next(d["id"] for d in client.get(f"/api/allocation/options?dataset_id={ds}").json()["destinations"] if d["name"] == "Delhi")
    r = client.post("/api/allocation/evaluate", json={"dataset_id": ds, "product_id": 1, "destination_id": c, "quantity": 50000, "start_date": str(date.today() + timedelta(1)), "due_date": str(date.today() + timedelta(40))}).json()
    t = str(r)
    assert "not contracted rates" in t and "straight-line distance x" not in t
