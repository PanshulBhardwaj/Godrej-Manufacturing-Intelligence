"""Demo master data and a reproducible synthetic dataset generator.

EVERYTHING produced here is SIMULATED. Plant locations come from public sources; plant-product
compatibility, capacities, costs and every operational figure are demonstration assumptions - they
are NOT Godrej data and must never be presented as such.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import (AuditLog, Dataset, Plant, PlantProduct, Product, ProductCategory, ProductionRecord,
                      UploadBatch)

SEED = 42
DEMO_NOTE = "Location is publicly documented. Capabilities, capacity and compatibility are DEMO ASSUMPTIONS, not Godrej data."

PLANTS = [
    dict(code="CGP", name="Chengalpattu Plant", location="Chengalpattu", state="Tamil Nadu", region="South",
         capabilities=["Toilet soap", "Household insecticides"], registered=410_000),
    dict(code="MLP", name="Malanpur Plant", location="Malanpur", state="Madhya Pradesh", region="Central",
         capabilities=["Toilet soap", "Hair care", "Air care", "Household insecticides"], registered=520_000),
    dict(code="BDI", name="Baddi (Katha) Plant", location="Baddi", state="Himachal Pradesh", region="North",
         capabilities=["Hair care", "Household insecticides", "Air care"], registered=190_000),
]
CATEGORIES = ["Toilet soaps", "Hair care", "Household insecticides", "Air care"]
# code, name, brand, category, process, target unit cost (INR/unit, demo), min acceptance %
PRODUCTS = [
    ("CINTHOL-ORG", "Cinthol Original", "Cinthol", "Toilet soaps", "Soap saponification, milling & stamping", 9.5, 97.0),
    ("GNO1-SANDAL", "Godrej No.1 Sandal", "Godrej No.1", "Toilet soaps", "Soap saponification, milling & stamping", 8.2, 97.0),
    ("EXPERT-CRM", "Godrej Expert Rich Creme", "Godrej Expert", "Hair care", "Cream blending & sachet/tube filling", 38.0, 96.5),
    ("GK-GOLDFLASH", "Good Knight Gold Flash", "Good Knight", "Household insecticides", "Liquid formulation & vaporizer filling", 52.0, 96.5),
    ("AER-SPRAY", "Godrej aer Spray", "Godrej aer", "Air care", "Aerosol filling", 95.0, 96.0),
]
# plant code -> product code -> daily capacity (units/day)  [DEMO ASSUMPTIONS]
COMPAT = {
    "CGP": {"CINTHOL-ORG": 120_000, "GNO1-SANDAL": 140_000, "GK-GOLDFLASH": 90_000},
    "MLP": {"CINTHOL-ORG": 150_000, "GNO1-SANDAL": 180_000, "EXPERT-CRM": 40_000, "AER-SPRAY": 30_000},
    "BDI": {"EXPERT-CRM": 35_000, "GK-GOLDFLASH": 60_000, "AER-SPRAY": 25_000},
}
# Plant behaviour profile (scenario A). The three plants differ deliberately so rankings are meaningful.
PROFILE = {
    "CGP": dict(cost=0.93, plan_util=0.84, ach=0.955, ach_sd=0.05, down=2.6, rej=0.019, otd=0.90, lead=3.8, mat=93, waste=2.6, kwh=0.05),
    "MLP": dict(cost=1.07, plan_util=0.78, ach=0.985, ach_sd=0.025, down=0.9, rej=0.007, otd=0.955, lead=2.9, mat=96.5, waste=1.5, kwh=0.045),
    "BDI": dict(cost=1.00, plan_util=0.93, ach=0.97, ach_sd=0.035, down=1.6, rej=0.014, otd=0.88, lead=4.4, mat=89, waste=3.4, kwh=0.06),
}
START, END = pd.Timestamp("2026-01-01"), pd.Timestamp("2026-09-30")


def seed_master(db: Session) -> None:
    cats = {}
    for n in CATEGORIES:
        c = db.scalar(select(ProductCategory).where(ProductCategory.name == n)) or ProductCategory(name=n)
        db.add(c); db.flush(); cats[n] = c
    plants, prods = {}, {}
    for p in PLANTS:
        row = db.scalar(select(Plant).where(Plant.code == p["code"]))
        if not row:
            row = Plant(code=p["code"], name=p["name"], location=p["location"], state=p["state"], region=p["region"],
                        capabilities=p["capabilities"], registered_capacity_units_per_day=p["registered"],
                        status="Operational", is_demo=True, notes=DEMO_NOTE)
            db.add(row)
        db.flush(); plants[p["code"]] = row
    for code, name, brand, cat, proc, _, minacc in PRODUCTS:
        row = db.scalar(select(Product).where(Product.code == code))
        if not row:
            row = Product(code=code, name=name, brand=brand, category_id=cats[cat].id, required_process=proc,
                          min_acceptance_pct=minacc, is_demo=True,
                          quality_requirements=f"Minimum acceptance {minacc}% (demo assumption)",
                          specifications="Demo specification placeholder")
            db.add(row)
        elif row.is_demo and row.min_acceptance_pct != minacc:   # keep demo assumptions current
            row.min_acceptance_pct = minacc
            row.quality_requirements = f"Minimum acceptance {minacc}% (demo assumption)"
        db.flush(); prods[code] = row
    for pc, items in COMPAT.items():
        for prc, cap in items.items():
            exists = db.scalar(select(PlantProduct).where(PlantProduct.plant_id == plants[pc].id, PlantProduct.product_id == prods[prc].id))
            if not exists:
                db.add(PlantProduct(plant_id=plants[pc].id, product_id=prods[prc].id, is_compatible=True,
                                    approval_status="Approved", daily_capacity_units=cap,
                                    constraints="Demo assumption - replace with approved manufacturing data"))
    db.commit()


def generate_frame(db: Session, scenario: str = "base", seed: int = SEED) -> pd.DataFrame:
    """Deterministic synthetic daily records (date x plant x product). Internally consistent by construction:
    rejected <= produced, on-time <= completed, downtime <= scheduled, production ~ capacity * utilisation."""
    rng = np.random.default_rng(seed + (0 if scenario == "base" else 7))
    plants = {p.code: p for p in db.scalars(select(Plant))}
    prods = {p.code: p for p in db.scalars(select(Product))}
    tcost = {c: t for c, _, _, _, _, t, _ in PRODUCTS}
    days = [d for d in pd.date_range(START, END) if d.dayofweek != 6]  # no Sunday production
    recs = []
    for pc, items in COMPAT.items():
        pf = dict(PROFILE[pc])
        for prc, cap in items.items():
            for d in days:
                m = d.month
                season = 1 + (0.06 if m >= 8 else 0.0) + (0.03 if m in (3, 4) else 0.0)  # festive / summer demand lift
                prof = dict(pf)
                if scenario == "disruption" and pc == "MLP" and m >= 7:  # Malanpur reliability problem in Jul-Sep
                    prof["down"] *= 4.5; prof["ach"] -= 0.07; prof["otd"] -= 0.12; prof["rej"] *= 2.2
                if scenario == "disruption" and pc == "CGP" and m >= 7:  # CGP continues to improve
                    prof["down"] *= 0.6; prof["rej"] *= 0.7
                sched = 22.0
                down = float(np.clip(rng.gamma(2.0, prof["down"] / 2.0), 0, 12))
                maint = float(min(down, rng.binomial(1, 0.15) * rng.uniform(0.5, 2.0)))
                planned = min(cap * prof["plan_util"] * season * rng.normal(1, 0.025), cap * 0.985)  # plans respect capacity
                avail = 1 - down / sched
                ach = np.clip(rng.normal(prof["ach"], prof["ach_sd"]) - 0.35 * (down / sched - prof["down"] / sched), 0.6, 1.12)
                produced = min(max(0.0, planned * ach), float(cap))  # output respects capacity ...
                if pc == "BDI" and rng.random() < 0.004:   # ... except rare, explicit over-capacity exception events
                    produced = cap * rng.uniform(1.06, 1.10)
                produced = float(round(produced))
                rej_rate = float(np.clip(prof["rej"] * rng.lognormal(0, 0.25) * (1 + 0.15 * down), 0, 0.2))
                rejected = float(rng.binomial(int(produced), rej_rate))
                util_penalty = 1 + 0.12 * max(0, 0.7 - produced / cap)  # low utilisation raises unit cost
                unit = tcost[prc] * prof["cost"] * util_penalty * rng.normal(1, 0.02) * (1 + 0.004 * m * (1 if scenario == "base" else 1.2))
                total = produced * unit
                orders = int(rng.integers(3, 8))
                p_ot = float(np.clip(prof["otd"] - 0.03 * (down - prof["down"]), 0.4, 0.995))
                on_time = int(rng.binomial(orders, p_ot))
                recs.append(dict(
                    date=d.date(), plant=plants[pc].name, product=prods[prc].name, planned_qty=float(round(planned)),
                    produced_qty=produced, rejected_qty=rejected, total_cost=round(total, 2), target_unit_cost=tcost[prc],
                    energy_cost=round(total * rng.uniform(0.07, 0.10), 2), labor_cost=round(total * rng.uniform(0.12, 0.16), 2),
                    capacity_available=float(cap), scheduled_hours=sched, downtime_hours=round(down, 2),
                    maintenance_downtime_hours=round(maint, 2), orders_completed=float(orders), orders_on_time=float(on_time),
                    lead_time_days=round(float(max(1.0, rng.normal(prof["lead"] + 0.4 * (down - prof["down"]), 0.6))), 2),
                    material_availability_pct=round(float(np.clip(rng.normal(prof["mat"], 2.0), 70, 100)), 2),
                    material_wastage_pct=round(float(np.clip(rng.normal(prof["waste"], 0.5), 0.2, 12)), 2),
                    energy_kwh=round(produced * prof["kwh"] * rng.normal(1, 0.04), 1)))
    return pd.DataFrame(recs)


def _insert_frame(db: Session, df: pd.DataFrame, ds: Dataset) -> int:
    pl = {p.name: p.id for p in db.scalars(select(Plant))}
    pr = {p.name: p.id for p in db.scalars(select(Product))}
    rows = []
    for rec in df.to_dict("records"):
        r = {k: v for k, v in rec.items() if k not in ("plant", "product")}
        r.update(plant_id=pl[rec["plant"]], product_id=pr[rec["product"]], dataset_id=ds.id)
        rows.append(r)
    db.bulk_insert_mappings(ProductionRecord, rows)
    return len(rows)


DEMO_DATASETS = [
    ("Demo - Base scenario (Jan-Sep 2026)", "base",
     "SIMULATED. Chengalpattu: low cost but higher downtime. Malanpur: excellent quality but higher cost. Baddi: moderate cost, limited spare capacity."),
    ("Demo - Malanpur disruption scenario (Jan-Sep 2026)", "disruption",
     "SIMULATED. Same plants; Malanpur suffers a reliability problem from July, Chengalpattu improves. Use it to see rankings change."),
]


def seed_demo(db: Session) -> list[int]:
    seed_master(db)
    ids = []
    for name, scen, desc in DEMO_DATASETS:
        if db.scalar(select(Dataset).where(Dataset.name == name, Dataset.is_demo.is_(True))):
            continue
        ds = Dataset(name=name, source="Synthetic generator (seeded)", data_type="simulated", is_demo=True, description=desc)
        db.add(ds); db.flush()
        _insert_frame(db, generate_frame(db, scen), ds)
        ids.append(ds.id)
    db.add(AuditLog(action="seed_demo", detail={"datasets": ids}, actor="system"))
    db.commit()
    return ids


def reset_demo(db: Session) -> list[int]:
    """Delete ONLY demo datasets (and their records) and regenerate them. User uploads are untouched."""
    demo = [d.id for d in db.scalars(select(Dataset).where(Dataset.is_demo.is_(True)))]
    if demo:
        db.execute(delete(ProductionRecord).where(ProductionRecord.dataset_id.in_(demo)))
        db.execute(delete(UploadBatch).where(UploadBatch.dataset_id.in_(demo)))
        db.execute(delete(Dataset).where(Dataset.id.in_(demo)))
        db.commit()
    return seed_demo(db)
