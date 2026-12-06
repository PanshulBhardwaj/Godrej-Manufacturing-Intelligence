import pandas as pd
import pytest

from app.database import SessionLocal
from app.models import Plant
from app.services import ingestion as ing
from tests.conftest import SAMPLES


@pytest.fixture
def db(client):
    with SessionLocal() as s:
        yield s


def test_mapping_suggestions_for_company_style_headers(db):
    df, _ = ing.read_table(SAMPLES / "sample_messy_columns_with_errors.csv")
    sug = ing.suggest_mapping(df, list(db.query(Plant)))["suggestions"]
    expected = {"plant": "Factory", "date": "Production Date", "product": "SKU Name", "produced_qty": "Total Output",
                "rejected_qty": "Defective Units", "unit_cost": "Cost Per Unit", "downtime_hours": "Machine Idle Hours",
                "planned_qty": "Target Production", "capacity_available": "Installed Capacity"}
    for field, col in expected.items():
        assert sug[field]["column"] == col, (field, sug.get(field))
    assert len({v["column"] for v in sug.values()}) == len(sug)  # one-to-one


def _map(db):
    df, _ = ing.read_table(SAMPLES / "sample_messy_columns_with_errors.csv")
    sug = ing.suggest_mapping(df, list(db.query(Plant)))["suggestions"]
    return df, {f: v["column"] for f, v in sug.items()}


def test_validation_catches_each_injected_defect(db):
    df, mp = _map(db)
    v = ing.validate(db, df, mp)
    codes = v["issues_by_code"]
    for c in ("negative_value", "invalid_date", "unknown_plant", "rejected_exceeds_production", "invalid_number", "duplicate_in_file"):
        assert codes.get(c, 0) >= 1, (c, codes)
    assert v["counts"]["rows_with_errors"] == 6
    assert v["counts"]["valid_rows"] == v["counts"]["total_rows"] - 6
    assert all(r["row"] >= 2 for r in v["issues"] if r["row"])
    # unknown plant: suggestion is offered, not silently accepted
    assert any(i["code"] == "unknown_plant" for i in v["issues"])


def test_unit_cost_is_converted_to_total_cost(db):
    df, mp = _map(db)
    v = ing.validate(db, df, mp)
    c = v["clean"].iloc[0]
    assert c["total_cost"] == pytest.approx(c["unit_cost"] * c["produced_qty"])


def test_missing_required_fields_block_import(db):
    df, mp = _map(db)
    mp.pop("produced_qty")
    v = ing.validate(db, df, mp)
    assert not v["can_import"] and any("Production quantity" in b for b in v["blocking"])


def test_unavailable_kpis_are_reported(db):
    df, mp = _map(db)
    v = ing.validate(db, df, mp)
    names = [m["kpi"] for m in v["kpi_availability"]["unavailable"]]
    assert "Energy cost per unit" in names and "Maintenance downtime" in names
    assert "Capacity utilization" in v["kpi_availability"]["available"]


def test_fractions_in_percent_columns_are_converted_with_warning(db):
    df = pd.DataFrame({"Date": ["2026-01-01", "2026-01-02"], "Plant": ["Malanpur Plant"] * 2, "Output": [100, 120], "RM Availability": [0.9, 0.95]}, dtype=object)
    v = ing.validate(db, df, {"date": "Date", "plant": "Plant", "produced_qty": "Output", "material_availability_pct": "RM Availability"})
    assert v["can_import"] and v["clean"].material_availability_pct.tolist() == [90.0, 95.0]
    assert v["issues_by_code"].get("unit_converted") == 1


def test_bad_extension_and_corrupt_xlsx(tmp_path):
    p = tmp_path / "x.xlsx"; p.write_bytes(b"not an excel file")
    with pytest.raises(Exception) as e:
        ing.read_table(p)
    assert "could not be read" in str(getattr(e.value, "message", e.value))
