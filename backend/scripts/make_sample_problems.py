"""Write sample_data/simulated_oct_2026_problems.csv: SIMULATED data with problems planted on purpose, to show what the automations find.

July to September come from the five-plant demo generator. October repeats September with three known problems:
  1. Good Knight Gold Flash at Chengalpattu costs 8% more to make (labour).
  2. Baddi (Katha) rejects 60% more units than before.
  3. Malanpur loses machine time, and delivers fewer orders on time.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT.parent / "sample_data" / "simulated_oct_2026_problems.csv"


def build(db, dataset_id: int):
    import pandas as pd
    from app.services import analytics as an
    df, _ = an.load_frame(db, an.Filters(dataset_id=dataset_id))
    base = df[df.date >= "2026-07-01"].copy()
    sep = df[(df.date >= "2026-09-03") & (df.date <= "2026-09-30")].copy()
    sep["date"] = sep.date + pd.Timedelta(days=28)
    ch, ba, ma = (sep.plant.str.startswith(p) for p in ("Chengalpattu", "Baddi", "Malanpur"))
    gk = ch & sep["product"].str.startswith("Good Knight")
    add = sep.total_cost * 0.08
    sep.loc[gk, "labor_cost"] += add[gk]; sep.loc[gk, "total_cost"] += add[gk]
    sep.loc[ba, "rejected_qty"] = (sep.rejected_qty[ba] * 1.6).round()
    sep.loc[ma, "downtime_hours"] = sep.downtime_hours[ma] + sep.scheduled_hours[ma] * 0.06
    sep.loc[ma, "orders_on_time"] = (sep.orders_on_time[ma] * 0.9).round()
    out = pd.concat([base, sep])
    cols = {"date": "Date", "plant": "Plant", "product": "Product", "planned_qty": "Planned Qty", "produced_qty": "Produced Qty", "rejected_qty": "Rejected Qty", "total_cost": "Total Cost", "target_unit_cost": "Target Unit Cost", "energy_cost": "Energy Cost", "labor_cost": "Labour Cost",
            "capacity_available": "Capacity Available", "scheduled_hours": "Scheduled Hours", "downtime_hours": "Downtime Hours", "orders_completed": "Orders Completed", "orders_on_time": "Orders On Time"}
    out = out[list(cols)].rename(columns=cols).sort_values(["Date", "Plant", "Product"])
    out["Date"] = out.Date.dt.strftime("%Y-%m-%d")
    return out.round(2)


if __name__ == "__main__":
    os.environ["DATABASE_URL"], os.environ["AUTOMATION_WORKER"] = f"sqlite:///{tempfile.mkdtemp()}/x.db", "false"
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from app.database import SessionLocal
    from app.main import app
    from app.models import Dataset
    with TestClient(app), SessionLocal() as db:
        t = build(db, db.scalar(select(Dataset.id).where(Dataset.name.like("%Five-plant%"))))
    t.to_csv(OUT, index=False)
    print(f"{len(t):,} rows written to {OUT}")
