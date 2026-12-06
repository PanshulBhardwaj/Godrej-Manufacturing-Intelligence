"""CLI: python scripts/generate_demo_data.py [--seed-db] [--reset] [--full-reset] [--samples]

--seed-db     create tables (if needed) and seed master data + demo datasets when absent
--reset       delete and regenerate ONLY the demo datasets (user uploads untouched)
--full-reset  drop ALL tables and recreate (destroys uploaded data!)
--samples     write sample CSV/Excel files into ../sample_data
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd

from app.database import Base, SessionLocal, engine
from app.services import seed


def write_samples(db, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    base = seed.generate_frame(db, "base")
    # 1) standard column names, Jan-Mar subset
    std = base[(pd.to_datetime(base.date) < "2026-04-01")].copy()
    std.to_csv(out / "sample_standard_columns.csv", index=False)
    # 2) messy, company-style headers + deliberate defects for the validation demo (Apr-May, plants x products)
    rng = np.random.default_rng(7)
    m = base[(pd.to_datetime(base.date) >= "2026-04-01") & (pd.to_datetime(base.date) < "2026-06-01")].copy()
    m = m.drop(columns=["target_unit_cost", "energy_cost", "labor_cost", "maintenance_downtime_hours", "material_wastage_pct", "energy_kwh"])
    m["cost_per_unit"] = (m.total_cost / m.produced_qty).round(3)
    m = m.drop(columns=["total_cost"])
    m = m.rename(columns={"date": "Production Date", "plant": "Factory", "product": "SKU Name", "produced_qty": "Total Output",
                          "planned_qty": "Target Production", "rejected_qty": "Defective Units", "capacity_available": "Installed Capacity",
                          "scheduled_hours": "Shift Hours", "downtime_hours": "Machine Idle Hours", "orders_completed": "Orders Completed",
                          "orders_on_time": "Orders Delivered On Time", "lead_time_days": "Lead Time (days)",
                          "material_availability_pct": "RM Availability %", "cost_per_unit": "Cost Per Unit"})
    m = m.reset_index(drop=True).astype(object)
    m.loc[3, "Total Output"] = -500                       # negative quantity
    m.loc[8, "Production Date"] = "31-02-2026"            # invalid date
    m.loc[12, "Factory"] = "Pune Plant"                   # unknown plant
    m.loc[20, "Defective Units"] = m.loc[20, "Total Output"] + 10   # rejected > produced
    m.loc[30, "Cost Per Unit"] = "abc"                    # invalid number
    m = pd.concat([m, m.iloc[[40]]], ignore_index=True)   # exact duplicate row
    m["Production Date"] = m["Production Date"].astype(str)
    m.to_csv(out / "sample_messy_columns_with_errors.csv", index=False)
    # 3) Excel: new period (Jun-Jul) in standard columns, for the append-to-dataset test
    x = base[(pd.to_datetime(base.date) >= "2026-06-01") & (pd.to_datetime(base.date) < "2026-08-01")].copy()
    x["date"] = pd.to_datetime(x.date)
    with pd.ExcelWriter(out / "sample_new_period.xlsx", engine="openpyxl", datetime_format="YYYY-MM-DD") as w:
        x.rename(columns={"plant": "Manufacturing Unit", "product": "Product", "produced_qty": "Production Volume"}).to_excel(w, sheet_name="Production", index=False)
    print("Samples written to", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed-db", action="store_true"); ap.add_argument("--reset", action="store_true")
    ap.add_argument("--full-reset", action="store_true"); ap.add_argument("--samples", action="store_true")
    a = ap.parse_args()
    if a.full_reset:
        Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if a.full_reset or a.seed_db:
            print("Seeded datasets:", seed.seed_demo(db))
        if a.reset:
            print("Regenerated demo datasets:", seed.reset_demo(db))
        if a.samples:
            seed.seed_master(db)
            write_samples(db, Path(__file__).resolve().parents[2] / "sample_data")


if __name__ == "__main__":
    main()
