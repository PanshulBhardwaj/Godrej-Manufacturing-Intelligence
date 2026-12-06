import numpy as np
import pandas as pd
import pytest

from app.services import scoring as sc


def frame(rows):
    cols = ["date", "plant_id", "plant", "product_id", "product", "category", "category_id"] + sc.NUM_COLS
    df = pd.DataFrame(rows)
    for c in cols:
        if c not in df:
            df[c] = np.nan
    df["date"] = pd.to_datetime(df["date"])
    return df


def test_kpis_basic_and_missing_not_zero():
    df = frame([dict(date="2026-01-01", plant_id=1, plant="A", product_id=1, produced_qty=900, planned_qty=1000, rejected_qty=18),
                dict(date="2026-01-02", plant_id=1, plant="A", product_id=1, produced_qty=1100, planned_qty=1000, rejected_qty=22)])
    k = sc.compute_kpis(df, {})
    assert k["total_production"] == 2000
    assert k["target_achievement"] == pytest.approx(1.0)
    assert k["rejection_rate"] == pytest.approx(0.02)
    assert k["acceptance_rate"] == pytest.approx(0.98)
    # nothing supplied for cost / capacity / downtime -> must be ABSENT, never 0
    for key in ("cost_index", "capacity_utilization", "machine_availability", "on_time_delivery", "downtime_hours"):
        assert key not in k


def test_rejection_only_counts_rows_with_data():
    df = frame([dict(date="2026-01-01", plant_id=1, plant="A", produced_qty=1000, rejected_qty=10),
                dict(date="2026-01-02", plant_id=1, plant="A", produced_qty=9000)])  # rejected missing
    assert sc.compute_kpis(df, {})["rejection_rate"] == pytest.approx(0.01)


def test_cost_index_uses_reference_and_is_mix_neutral():
    df = frame([dict(date="2026-01-01", plant_id=1, plant="A", product_id=1, produced_qty=100, total_cost=1000),
                dict(date="2026-01-01", plant_id=1, plant="A", product_id=2, produced_qty=100, total_cost=5000)])
    k = sc.compute_kpis(df, {1: 10.0, 2: 50.0})
    assert k["cost_index"] == pytest.approx(1.0)       # exactly at reference for both products
    assert k["cost_per_unit"] == pytest.approx(30.0)   # raw figure is mix dependent, hence not scored


def test_reference_costs_median_needs_two_plants():
    rows = [dict(date="2026-01-01", plant_id=1, plant="A", product_id=1, produced_qty=100, total_cost=1000),
            dict(date="2026-01-01", plant_id=2, plant="B", product_id=1, produced_qty=100, total_cost=1200)]
    assert sc.reference_costs(frame(rows))[1] == pytest.approx(11.0)
    assert sc.reference_costs(frame(rows[:1])) == {}     # a single plant has no benchmark -> no free points


@pytest.mark.parametrize("u,expected", [(0.30, 0), (0.50, 50), (0.80, 100), (0.90, 100), (1.00, 50), (1.10, 0)])
def test_utilization_is_not_monotonic(u, expected):
    s = sc.score_plant({"capacity_utilization": u}, sc.DEFAULT_WEIGHTS)
    assert s["categories"]["capacity"]["score"] == pytest.approx(expected)


def test_scores_renormalise_over_available_categories_and_report_coverage():
    k = {"acceptance_rate": 0.995, "machine_availability": 0.80}   # quality 100, operational 0
    s = sc.score_plant(k, sc.DEFAULT_WEIGHTS)
    assert s["overall_score"] == pytest.approx((20 * 100 + 10 * 0) / 30)
    assert s["coverage"] == pytest.approx(30 / 100)


def test_weights_change_overall_and_zero_weight_category_ignored():
    k = {"acceptance_rate": 0.995, "machine_availability": 0.80}
    quality_only = sc.score_plant(k, {"quality": 50, "operational": 0})
    assert quality_only["overall_score"] == pytest.approx(100)
    ops_heavy = sc.score_plant(k, {"quality": 10, "operational": 90})
    assert ops_heavy["overall_score"] == pytest.approx(10)


def test_no_data_means_no_score_not_zero():
    s = sc.score_plant({}, sc.DEFAULT_WEIGHTS)
    assert s["overall_score"] is None and s["coverage"] == 0


def test_ranking_orders_and_flags_unrankable_plants():
    plants = {1: ("A", {"acceptance_rate": 0.99, "machine_availability": 0.95, "capacity_utilization": 0.8, "on_time_delivery": 0.95, "cost_index": 0.95}),
              2: ("B", {"acceptance_rate": 0.96, "machine_availability": 0.85, "capacity_utilization": 0.5, "on_time_delivery": 0.85, "cost_index": 1.1}),
              3: ("C", {})}
    r = sc.rank_plants(plants, sc.DEFAULT_WEIGHTS)
    assert [x["plant"] for x in r] == ["A", "B", "C"]
    assert r[0]["rank"] == 1 and r[1]["rank"] == 2 and r[2]["rank"] is None
    assert r[2]["status"] == "insufficient_data"
    assert r[0]["key_factors"] and r[1]["weaknesses"]
