"""The simple view may leave things out. It may never say something the detailed pages do not."""
import re
from datetime import date

import pytest

from app.services import plain
from app.services import reasons as rs

LANGS = ("en", "hi")
pytestmark = pytest.mark.filterwarnings("ignore")


@pytest.fixture(scope="module")
def ids(client):
    return [d["id"] for d in client.get("/api/datasets").json()]


def test_every_plant_and_figure_matches_the_rankings(client, ids):
    for n in ids[:3]:
        r = {p["plant_id"]: p for p in client.get(f"/api/rankings?dataset_id={n}").json()["plants"]}
        s = client.get(f"/api/simple?dataset_id={n}").json()
        assert {p["id"] for p in s["plants"]} == set(r)
        for p in s["plants"]:
            k = r[p["id"]]["kpis"]
            assert p["score"] == pytest.approx(r[p["id"]]["overall_score"]) if p["score"] is not None else r[p["id"]]["overall_score"] is None
            for a in p["areas"]:
                if a["light"] == "none":
                    continue
                want = {"delivery": lambda: (1 - k["on_time_delivery"]) * 100, "quality": lambda: k["rejection_rate"] * 1000, "machines": lambda: (1 - k["machine_availability"]) * 100, "cost": lambda: k["cost_index"] * 100, "output": lambda: k["target_achievement"] * 100}[a["area"]]()
                assert a["value"] == pytest.approx(want, rel=1e-6), (p["name"], a)
                if a["area"] == "cost":                  # a percentage above or below the usual level, never an amount
                    gap = re.findall(r"(\d+)% (above|below)", a["text"])
                    said = 100 if not gap else 100 + int(gap[0][0]) * (1 if gap[0][1] == "above" else -1)
                    assert "₹" not in a["text"] and said == pytest.approx(want, abs=.5)
                    continue
                said = float(re.findall(r"[\d,]+\.?\d*", a["text"])[{"delivery": 0, "quality": 0, "machines": 0, "cost": 0, "output": 0}[a["area"]]].replace(",", ""))
                assert said == pytest.approx(want, abs=.5)


def test_words_and_lights_never_contradict_each_other(client, ids):
    for n in ids:
        s = client.get(f"/api/simple?dataset_id={n}").json()
        for p in s["plants"]:
            bad = [a for a in p["areas"] if a["light"] == "help"]
            assert not (p["light"] == "good" and bad) and (p["light"] == "help" or len(bad) < 2)
            assert (p["line"] == "Everything is fine") == (p["light"] == "good")
            for a in p["areas"]:
                assert not (a["area"] == "cost" and a["light"] in ("help", "watch") and a["value"] < 100.5)          # "costs are too high" next to "₹98"
        want = sum(p["light"] == "help" for p in s["plants"])
        assert s["head"].startswith(f"{want} plant") if want else "plants need help" not in s["head"]
        assert [x["light"] for x in s["problems"]] == sorted((x["light"] for x in s["problems"]), key=lambda v: v != "help")


def test_hindi_has_every_sentence_and_the_same_figures(client, ids):
    for t in (plain.SAY, plain.DO, plain.B):
        for k, (en, hi) in t.items():
            assert set(re.findall(r"{(\w+)}", en)) == set(re.findall(r"{(\w+)}", hi)), k
            assert re.search(r"[\u0900-\u097f]", hi) and not re.search(r"[\u0900-\u097f]", en), k
    for name in (r[1] for l in rs.DEFAULT.values() for r in l):
        assert name in plain.HI or name in ("Other", "Unknown"), name
    a, b = (client.get(f"/api/simple?dataset_id={ids[0]}&lang={l}").json() for l in LANGS)
    assert [(p["id"], p["light"], [x["light"] for x in p["areas"]]) for p in a["plants"]] == [(p["id"], p["light"], [x["light"] for x in p["areas"]]) for p in b["plants"]]
    assert client.get(f"/api/simple?dataset_id={ids[0]}&lang=xx").status_code == 422


def test_why_page_for_every_plant_and_area(client, ids):
    s = client.get(f"/api/simple?dataset_id={ids[0]}").json()
    for p in s["plants"]:
        for a in p["areas"]:
            r = client.get(f"/api/simple/why/{p['id']}?area={a['area']}&dataset_id={ids[0]}")
            if a["light"] == "none":
                assert r.status_code == 404; continue
            w = r.json()
            assert w["text"] == a["text"] and w["do"] and w["light"] == a["light"]
            assert sum(x["of100"] for x in w["reasons"]) + (w["missing"]["of100"] if w["missing"] else 0) <= 100.01
            if not w["loaded"]:
                assert not w["reasons"] and "cannot say why" in " ".join(w["facts"])                                      # nothing recorded: say so, never guess
    assert client.get(f"/api/simple/why/99999?area=cost&dataset_id={ids[0]}").status_code == 404


def test_one_line_summaries_answer_on_every_dataset(client, ids):
    for n in ids:
        for k in plain.PAGES:
            for l in LANGS:
                r = client.get(f"/api/simple/page/{k}?dataset_id={n}&lang={l}")
                assert r.status_code == 200 and 1 <= len(r.json()["lines"]) <= 2, (n, k, r.text)


def test_an_empty_company_is_told_to_add_records():
    assert plain.light(None) == "none" and [plain.light(x) for x in (75, 74.9, 55, 54.9)] == ["good", "watch", "watch", "help"]


def test_what_the_best_plant_page_claims_is_true(client):
    """'Cheapest', 'no other plan arrives earlier', 'fewest rejects': checked for every product and city against every other plan."""
    from datetime import date, timedelta
    ds = next(d["id"] for d in client.get("/api/datasets").json() if "Five-plant" in d["name"])
    cities, seen, winners = client.get(f"/api/allocation/options?dataset_id={ds}").json()["destinations"], 0, {}
    for p in client.get("/api/master/products").json():
        for c in cities:
            r = {g: client.post("/api/allocation/evaluate", json={"dataset_id": ds, "product_id": p["id"], "destination_id": c["id"], "quantity": 50000, "start_date": str(date.today() + timedelta(1)), "due_date": str(date.today() + timedelta(60)), "objective": g}).json() for g in ("landed", "fastest", "quality")}
            if "error" in r["landed"]:                                         # a product without a truck load cannot be costed, and says so
                assert all(x["error"]["code"] == "missing_truck_load" for x in r.values()); continue
            if any(x["status"] != "optimal" for x in r.values()):
                assert all(not x["plan"] for x in r.values() if x["status"] != "optimal"); continue
            seen += 1
            plans = [x["plan"] for x in r.values()] + [o["plan"] for o in r["landed"]["options"] if o["plan"]]
            assert r["landed"]["plan"]["landed"] <= min(x["landed"] for x in plans) + 1
            assert r["fastest"]["plan"]["delivery_date"] <= min(x["delivery_date"] for x in plans), (p["name"], c["name"])
            assert r["quality"]["plan"]["expected_acceptance"] >= max(x["expected_acceptance"] for x in plans) - 1e-9
            winners.setdefault(p["name"], set()).add(r["landed"]["plan"]["rows"][0]["plant"])
    assert seen >= 20 and any(len(w) > 1 for w in winners.values())          # the city changes the answer: transport really counts


def test_every_figure_on_the_first_page_matches_its_detailed_page(client, ids):
    for t in (plain.T,):
        for k, (en, hi) in t.items():
            assert set(re.findall(r"{(\w+)}", en)) == set(re.findall(r"{(\w+)}", hi)), k
    seen = set()
    for n in ids:
        q = f"dataset_id={n}"
        x = {k: client.get(f"/api/simple/tile/{k}?{q}").json() for k in plain.TILES}
        for k, v in x.items():
            assert v["key"] == k and client.get(f"/api/simple/tile/{k}?{q}&lang=hi").json()["value" if v["big"] else "big"] == (v["value"] if v["big"] else None), (n, k)
            if v["big"]:
                seen.add(k); assert v["text"] and v["to"]
        ks = [p["kpis"] for p in client.get(f"/api/rankings?{q}").json()["plants"]]
        if x["late"]["big"]:
            o = [k for k in ks if k.get("orders_on_time") is not None and k.get("orders_completed")]                  # a plant without order records is left out, not counted as late
            assert x["late"]["value"] == pytest.approx(100 * (1 - sum(k["orders_on_time"] for k in o) / sum(k["orders_completed"] for k in o)))
        if x["rejects"]["big"]:
            o = [k for k in ks if k.get("rejection_rate") is not None and k.get("total_production")]
            assert x["rejects"]["value"] == pytest.approx(1000 * sum(k["rejection_rate"] * k["total_production"] for k in o) / sum(k["total_production"] for k in o))
        s = client.get(f"/api/stock?{q}").json()
        assert bool(x["stock"]["big"]) == bool(s["enough"])
        if s["enough"]:
            assert x["stock"]["value"] == sum(i["status"] == "urgent" for i in s["items"]) and x["stock"]["alert"] == (x["stock"]["value"] > 0)
        if x["money"]["big"]:
            r = client.get(f"/api/profit/opportunities?{q}").json()
            days = (date.fromisoformat(r["period"][-10:]) - date.fromisoformat(r["period"][:10])).days + 1
            o = [(i["saving"] or 0) * 365 / days for i in r["items"]]                       # every saving is stated for a year
            assert x["money"]["value"] == pytest.approx(max(o)) if o else True
            assert not o or "Estimate, not proven" in x["money"]["text"]
        if x["power"]["big"]:
            g = client.get(f"/api/sustainability?{q}").json()
            assert x["power"]["value"] == pytest.approx(g["total"]["electricity_kwh"] / len(g["months"]))
    assert {"late", "rejects", "stops", "money"} <= seen
    assert client.get(f"/api/simple/tile/nothing?dataset_id={ids[0]}").status_code == 422
