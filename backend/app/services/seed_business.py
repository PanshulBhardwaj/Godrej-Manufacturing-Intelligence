"""SIMULATED sales, stock, purchases and environmental readings for the five-plant demo dataset. Invented figures, not Godrej data.

Volumes follow the simulated production records so the numbers fit together. A few problems are planted on purpose, so the screens and
automations have something to find: a product running short, one with too much stock, a late supplier, and a jump in water use.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Dataset, EnvironmentRecord, Plant, Product, ProductionRecord, PurchaseRecord, SalesRecord, StockRecord

END = date(2026, 9, 30)
MATERIALS = {"Soap noodles": (92.0, 24000), "Perfume compound": (640.0, 950), "Packaging film": (148.0, 5200), "Aerosol cans": (11.5, 60000), "Active ingredient": (2150.0, 210)}
SUPPLIERS = {"Soap noodles": [("Demo Supplier A", 1.0, 0.94, 0.004, 0.55), ("Demo Supplier B", 1.05, 0.90, 0.006, 0.45)], "Perfume compound": [("Demo Supplier C", 1.0, 0.92, 0.003, 1.0)], "Packaging film": [("Demo Supplier D", 0.97, 0.62, 0.031, 0.6), ("Demo Supplier E", 1.03, 0.95, 0.004, 0.4)],
             "Aerosol cans": [("Demo Supplier F", 1.0, 0.91, 0.008, 0.5), ("Demo Supplier G", 1.09, 0.88, 0.010, 0.5)], "Active ingredient": [("Demo Supplier H", 1.0, 0.86, 0.002, 1.0)]}
SHARE = {"CGP": 0.18, "MLP": 0.22, "BDI": 0.05, "PDY": 0.12, "GHT": 0.02}                       # renewable share of electricity


def seed(db: Session, ds: Dataset) -> int:
    if db.scalar(select(func.count(SalesRecord.id)).where(SalesRecord.dataset_id == ds.id)):
        return 0
    rng, R = np.random.default_rng(77), ProductionRecord
    prods = {p.id: p for p in db.scalars(select(Product))}
    level = {int(i): float(u) / 39 for i, u in db.execute(select(R.product_id, func.sum(R.produced_qty - R.rejected_qty)).where(R.dataset_id == ds.id, R.product_id.is_not(None)).group_by(R.product_id))}
    n, weekly = 0, {}
    for j, (pid, lv) in enumerate(sorted(level.items())):
        for w in range(117):
            d = END - timedelta(days=7 * (116 - w))
            season = 1 + 0.10 * np.sin(2 * np.pi * (d.timetuple().tm_yday / 365 - 0.15 - 0.17 * j))
            u = lv * 0.97 * season * (1 + 0.05 * (w - 104) / 52) * rng.normal(1, 0.055)
            weekly.setdefault(pid, []).append(u)
            for reg, s in (("North", 0.34), ("South", 0.30), ("West", 0.24), ("East", 0.12)):
                db.add(SalesRecord(dataset_id=ds.id, date=d, product_id=pid, region=reg, units=float(round(u * s * rng.normal(1, 0.03))), revenue=None)); n += 1
    cover = {k: c for k, c in zip(sorted(level), (16, 3.5, 21, 175, 24))}                          # days of stock at the end: the second is short, the fourth far too high
    unit = {int(i): float(c) for i, c in db.execute(select(R.product_id, func.sum(R.total_cost) / func.sum(R.produced_qty)).where(R.dataset_id == ds.id, R.product_id.is_not(None)).group_by(R.product_id))}
    months = [date(2026, m, 1) - timedelta(days=1) for m in range(2, 11)]
    for pid, lv in level.items():
        for i, d in enumerate(months):
            days = cover[pid] if i == len(months) - 1 else rng.uniform(16, 26)
            db.add(StockRecord(dataset_id=ds.id, date=d, plant_id=None, product_id=pid, item=prods[pid].name, units=float(round(np.mean(weekly[pid][-4:]) / 7 * days)), unit_value=round(unit[pid], 2))); n += 1
    for m, (price, use) in MATERIALS.items():
        have = use * 24.0
        d, got = date(2025, 12, 31), []
        while d < END - timedelta(days=4):
            gap = int(rng.integers(8, 14)); d += timedelta(days=gap)
            sup = SUPPLIERS[m][0] if len(SUPPLIERS[m]) == 1 else SUPPLIERS[m][0 if rng.random() < SUPPLIERS[m][0][4] else 1]
            q, due = float(round(use * gap * 1.012 * rng.normal(1, 0.05))), d + timedelta(days=12)
            late = 0 if rng.random() < sup[2] else int(rng.integers(3, 13))
            rec = due + timedelta(days=late - int(rng.integers(0, 3)) * (late == 0))
            trend = 1 + (0.09 if m == "Soap noodles" and d > date(2026, 7, 1) else 0.0)
            rej = float(round(q * sup[3] * rng.uniform(0.5, 1.5)))
            db.add(PurchaseRecord(dataset_id=ds.id, order_date=d, promised_date=due, received_date=rec if rec <= END else None, supplier=sup[0], material=m, quantity=q, unit_price=round(price * sup[1] * trend * rng.normal(1, 0.012), 2), rejected_quantity=rej if rec <= END else None)); n += 1
            if rec <= END:
                got.append((rec, q - rej))
        last = date(2025, 12, 31)
        db.add(StockRecord(dataset_id=ds.id, date=last, plant_id=None, product_id=None, item=m, units=round(have), unit_value=price)); n += 1
        for c in months:
            have = max(use * 5, have + sum(q for r, q in got if last < r <= c) - use * (c - last).days * rng.normal(1, 0.04))
            db.add(StockRecord(dataset_id=ds.id, date=c, plant_id=None, product_id=None, item=m, units=round(have), unit_value=price)); last = c; n += 1
    code = {p.id: p.code for p in db.scalars(select(Plant))}
    ym = {}
    for pid, d, made, kwh in db.execute(select(R.plant_id, R.date, R.produced_qty, R.energy_kwh).where(R.dataset_id == ds.id)):
        a = ym.setdefault((pid, d.month), [0.0, 0.0]); a[0] += float(made or 0); a[1] += float(kwh or 0)
    for (pid, m), (made, kwh) in sorted(ym.items()):
        c = code.get(pid, ""); e = kwh * 1.22 * rng.normal(1, 0.02)                                # lines plus utilities and offices
        water = made * 0.00042 * {"GHT": 1.35, "BDI": 1.15}.get(c, 1.0) * rng.normal(1, 0.025) * (1.31 if c == "PDY" and m == 9 else 1)
        waste = made * 0.0019 * {"GHT": 1.5, "CGP": 1.2, "MLP": 0.8}.get(c, 1.0) * rng.normal(1, 0.03)
        db.add(EnvironmentRecord(dataset_id=ds.id, date=date(2026, m, 1), plant_id=pid, electricity_kwh=round(e), renewable_kwh=round(e * SHARE.get(c, 0.1)), diesel_l=round(made * 0.0011 * rng.normal(1, 0.05)), gas_m3=round(made * 0.0024 * rng.normal(1, 0.03)) if c in ("MLP", "BDI") else None, coal_kg=None,
                                 water_m3=round(water, 1), water_recycled_m3=round(water * {"MLP": 0.42, "CGP": 0.3}.get(c, 0.18), 1), waste_kg=round(waste), waste_recycled_kg=round(waste * {"MLP": 0.86, "GHT": 0.51}.get(c, 0.7)))); n += 1
    db.commit()
    return n
