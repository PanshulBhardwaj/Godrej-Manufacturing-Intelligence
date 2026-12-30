"""The set-up centre: forms, templates, imports, checks, history, rights and the example."""
import io

import pytest
from sqlalchemy import select

from app.database import SessionLocal
from app.models import AuditLog, ProductionLine

from .small import MON, D, Small, freeze


@pytest.fixture(scope="module")
def world(client):
    s = Small(); yield s; s.remove()


@pytest.fixture(autouse=True)
def clean(world, monkeypatch):
    freeze(monkeypatch); yield; world.clear()


def send(client, world, kind, text, save=False, name="x.csv", want=200):
    r = client.post(f"/api/setup/{kind}/file?dataset_id={world.ds}", files={"file": (name, text if isinstance(text, bytes) else text.encode())}, data={"save": str(save).lower()})
    assert r.status_code == want, r.text
    return r.json()


def wrong(client, world, kind, field, **x):
    e = world.add(client, kind, want=422, **x)["error"]
    assert field in e["details"]["fields"], e
    return e["details"]["fields"][field]


def test_every_list_has_a_template_that_its_own_import_accepts(client, world):
    from app.services.resources import KINDS
    for k in KINDS:
        for f in ("csv", "xlsx"):
            r = client.get(f"/api/setup/{k}/template?format={f}")
            assert r.status_code == 200 and k in r.headers["content-disposition"]
            out = send(client, world, k, r.content, name=f"t.{f}")
            assert out["rows"] == 0 and out["ignored_columns"] == [], (k, f, out)      # the example row is recognised and skipped


def test_a_file_is_checked_first_and_saved_as_a_whole(client, world):
    csv = "Plant,Line code,Line name\nSW-A,L1,First\nSmall Works B,L1,Second\nNOWHERE,L1,Third\nSW-A,L1,Again\n"
    out = send(client, world, "lines", csv)
    assert (out["ready"], out["new"], out["error_count"]) == (2, 2, 2) and [e["row"] for e in out["errors"]] == [4, 5]
    assert send(client, world, "lines", csv, True, want=422)["error"]["code"] == "has_errors" and client.get("/api/setup/lines").json() == []
    good = "\n".join(csv.splitlines()[:3])
    assert send(client, world, "lines", good, True)["new"] == 2
    again = send(client, world, "lines", good)
    assert (again["same"], again["new"], again["changed"]) == (2, 0, 0)
    assert send(client, world, "lines", good.replace("First", "Best"), True)["changed"] == 1
    assert {r["name"] for r in client.get("/api/setup/lines").json()} == {"Best", "Second"}


def test_wrong_values_are_refused_with_a_reason(client, world):
    L = world.lines(client, [world.a], material=10)
    A = world.a
    assert "outside" in wrong(client, world, "shifts", "breaks", plant_id=A, name="X", start="06:00", end="14:00", breaks="15:00-15:30")
    assert "same time" in wrong(client, world, "shifts", "end", plant_id=A, name="X", start="06:00", end="06:00")
    assert "time" in wrong(client, world, "shifts", "start", plant_id=A, name="X", start="25:00", end="06:00")
    assert "before" in wrong(client, world, "stops", "ends_at", line_id=L[A], starts_at="2028-01-04 08:00", ends_at="2028-01-04 07:00")
    assert "future" in wrong(client, world, "stock", "counted_on", plant_id=A, material_id=world.mat, quantity=5, counted_on=str(MON + D(1)), batch="z")
    assert "at least 0" in wrong(client, world, "stock", "quantity", plant_id=A, material_id=world.mat, quantity=-5, counted_on=str(MON), batch="z")
    assert "same product" in wrong(client, world, "changeovers", "to_product_id", from_product_id=world.p1, to_product_id=world.p1, minutes=5)
    assert "More people" in wrong(client, world, "people", "absent", plant_id=A, skill="Fitter", people=2, absent=3)
    assert "may not start" in wrong(client, world, "materials", "name", code="Z", name="=HYPERLINK(1)", unit="kg")
    assert "known unit" in wrong(client, world, "materials", "unit", code="Z", name="Zed", unit="bucket")
    assert "not both" in wrong(client, world, "recipes", "product_id", product_id=world.p1, material_id=world.mat, version="q", output_quantity=1)
    draft = world.add(client, "recipes", product_id=world.p2, version="d", output_quantity=1)["id"]
    assert "cannot be turned into" in wrong(client, world, "recipe-items", "unit", recipe_id=draft, material_id=world.mat, quantity=1, unit="l")
    assert "empty recipe" in client.put(f"/api/setup/recipes/{draft}", json={"status": "approved"}).json()["error"]["message"].lower()
    assert world.add(client, "lines", want=409, plant_id=A, code="L1", name="Twin")["error"]["code"] == "duplicate"
    assert world.add(client, "lines", want=422, plant_id=A, code="L9", name="x", is_demo=True)["error"]["code"] == "unknown_field"


def test_an_approved_recipe_is_fixed(client, world):
    world.lines(client, [world.a], material=10)
    r = client.get("/api/setup/recipes").json()[0]; item = client.get("/api/setup/recipe-items").json()[0]
    assert client.put(f"/api/setup/recipes/{r['id']}", json={"output_quantity": 5}).json()["error"]["code"] == "recipe_fixed"
    assert client.put(f"/api/setup/recipe-items/{item['id']}", json={"quantity": 5}).json()["error"]["code"] == "recipe_fixed"
    assert client.delete(f"/api/setup/recipe-items/{item['id']}").status_code == 409
    assert client.put(f"/api/setup/recipes/{r['id']}", json={"status": "ended", "valid_to": str(MON)}).status_code == 200


def test_records_in_use_stay_and_removed_ones_are_kept_as_history(client, world):
    L = world.lines(client, [world.a])[world.a]
    assert client.delete(f"/api/setup/lines/{L}").json()["error"]["code"] == "in_use"
    x = world.add(client, "lines", plant_id=world.a, code="L2", name="Spare")["id"]
    assert client.delete(f"/api/setup/lines/{x}").status_code == 204
    with SessionLocal() as db:
        assert db.get(ProductionLine, x).active is False
    assert world.add(client, "lines", plant_id=world.a, code="L2", name="Back")["id"] == x      # switched on again, not a second one
    h = client.get("/api/setup-history").json()
    assert [e["action"] for e in h[:3]] == ["setup_added", "setup_switched_off", "setup_added"]
    client.put(f"/api/setup/lines/{x}", json={"name": "Newer"})
    e = client.get("/api/setup-history").json()[0]
    assert e["before"]["name"] == "Back" and e["after"]["name"] == "Newer" and e["title"] == "Production lines"


def test_readiness_counts_only_what_is_there(client, world):
    part = lambda k: next(x for p in client.get(f"/api/setup?dataset_id={world.ds}").json()["plants"] if p["plant_id"] == world.a for x in p["parts"] if x["key"] == k)
    assert part("limits")["complete"] and part("freight")["complete"] and not part("lines")["complete"] and "Small Soap" in part("lines")["missing"]
    world.lines(client, [world.a], people=True, material=10)
    assert (part("lines")["done"], part("lines")["total"]) == (1, 2) and part("shifts")["complete"] and part("recipes")["done"] == 1 and part("stock")["complete"]


def test_costs_are_hidden_from_people_without_the_right(client, world):
    from app.services import resources as rs
    world.lines(client, [world.a], material=10)
    with SessionLocal() as db:
        m = next(x for x in rs.rows(db, "materials", None, data=frozenset({"production"})) if x["code"] == "SM-1")
        assert m["unit_cost"] is None and m["hidden"] == ["unit_cost"]
        assert rs.rows(db, "lines", None, plants=(world.b,)) == []
        h = [x for x in rs.history(db, 100, frozenset({"production"})) if x.get("list") == "materials"][0]
        assert h["after"]["unit_cost"] == "hidden" and h["after"]["name"] == "Small powder" and [x for x in rs.history(db) if x.get("list") == "materials"][0]["after"]["unit_cost"] == 5


def test_import_errors_never_repeat_what_was_in_the_file(client, world):
    out = send(client, world, "people", "Plant,Skill,People,Average cost per hour (₹)\nSW-A,Operator,3,secret-481\n")
    assert out["error_count"] == 1 and "481" not in str(out["errors"])


def test_bad_files_are_refused(client, world):
    assert send(client, world, "lines", "Name\nx\n", want=422)["error"]["code"] == "missing_columns"
    assert send(client, world, "lines", b"\x00\x01", name="x.xlsx", want=422)["error"]["code"] == "unreadable"
    assert send(client, world, "lines", "x", name="x.exe", want=422)["error"]["code"] == "file_type"
    assert client.get("/api/setup/nothing").status_code == 404


def test_the_example_is_only_for_demo_plants_and_can_be_taken_out(client, world, monkeypatch):
    monkeypatch.undo()
    assert client.post(f"/api/setup-example?dataset_id={world.ds}").status_code == 200
    try:
        r = client.get(f"/api/setup?dataset_id={world.ds}").json()
        assert r["example_loaded"] and all(p["is_demo"] or not any(x["complete"] for x in p["parts"] if x["key"] in ("lines", "shifts")) for p in r["plants"])
        assert all(x["is_demo"] for x in client.get("/api/setup/lines").json())
        assert client.post(f"/api/setup-example?dataset_id={world.ds}").json()["error"]["code"] == "already_there"
        b = client.get(f"/api/schedule?dataset_id={world.ds}").json()
        assert b["set_up"] and all(p["example"] for p in b["plants"])
    finally:
        assert client.delete(f"/api/setup-example?dataset_id={world.ds}").json()["example_loaded"] is False
    assert client.get("/api/setup/lines").json() == []
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "setup_example_removed"))
    assert client.post(f"/api/setup-example?dataset_id={world.ds}").status_code == 200       # and it can come back
    assert client.delete(f"/api/setup-example?dataset_id={world.ds}").status_code == 200


def test_the_template_opens_in_excel_with_instructions():
    from openpyxl import load_workbook

    from app.services.resources import template
    wb = load_workbook(io.BytesIO(template("shifts", True)))
    assert wb.sheetnames == ["Data", "How to fill in"] and wb["Data"]["A1"].value == "Plant *"


def test_the_database_upgrade_only_adds_tables_and_can_be_undone(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    import sqlalchemy as sa

    from app.models import RESOURCE_TABLES
    url = f"sqlite:///{tmp_path}/m.db"
    go = lambda *a: subprocess.run([sys.executable, "-m", "alembic", *a], cwd=Path(__file__).resolve().parents[1], env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True).returncode
    shape = lambda: (lambda i: {t: [c["name"] for c in i.get_columns(t)] for t in i.get_table_names()})(sa.inspect(sa.create_engine(url)))
    assert go("upgrade", "0008") == 0
    before = shape()
    assert go("upgrade", "head") == 0
    after = shape()
    assert set(after) - set(before) == {t.__tablename__ for t in RESOURCE_TABLES} and all(after[t] == before[t] for t in before)
    assert go("downgrade", "0008") == 0 and shape() == before


def test_the_data_requirements_document_is_up_to_date():
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "backend" / "scripts"))
    import make_data_requirements as d
    assert (root / "docs" / "DATA_REQUIREMENTS.md").read_text(encoding="utf-8").replace("\r\n", "\n") == d.text()
