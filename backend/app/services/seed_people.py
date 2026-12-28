"""SIMULATED manpower cost for the five-plant demo dataset. Invented figures, not Godrej data.

Production manpower matches the simulated labour already in the production records, so the two can be compared. Problems planted on purpose:
overtime rising at Baddi from July, a contractor invoice that jumps at Guwahati in August, a missing entry at Pondicherry in June, and a copied month at Malanpur.
"""
from __future__ import annotations

from datetime import date

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Dataset, Plant, ProductionRecord, WorkforceRecord

SUPPORT = {"Maintenance": 0.16, "Quality assurance": 0.08, "Warehousing": 0.10, "Logistics": 0.05, "Administration": 0.09, "Procurement": 0.03}      # size beside production labour
HIRED = {"Production": 0.38, "Maintenance": 0.25, "Warehousing": 0.60, "Logistics": 0.45, "Administration": 0.06}                                      # share done by contractors
PAY = {"CGP": 1.04, "MLP": 0.95, "BDI": 0.98, "PDY": 1.0, "GHT": 0.92}
OVERTIME = {"CGP": 0.040, "MLP": 0.045, "BDI": 0.060, "PDY": 0.035, "GHT": 0.050}
MIX = {"wages": 0.575, "allowances": 0.155, "bonus": 0.065, "employer_contributions": 0.125, "benefits": 0.065, "training": 0.015}


def seed(db: Session, ds: Dataset) -> int:
    if db.scalar(select(func.count(WorkforceRecord.id)).where(WorkforceRecord.dataset_id == ds.id)):
        return 0
    rng, R, n = np.random.default_rng(91), ProductionRecord, 0
    code = {p.id: p.code for p in db.scalars(select(Plant))}
    lab: dict = {}
    for pid, d, v in db.execute(select(R.plant_id, R.date, R.labor_cost).where(R.dataset_id == ds.id, R.labor_cost.is_not(None))):
        lab[(pid, d.month)] = lab.get((pid, d.month), 0.0) + float(v)
    size, last = {}, {}
    for (pid, m), v in sorted(lab.items()):
        c = code.get(pid, "")
        if c not in PAY:
            continue
        for dep, share in {"Production": 1.0, **SUPPORT}.items():
            base = v if dep == "Production" else np.mean([x for (q, _), x in lab.items() if q == pid]) * share * rng.normal(1, 0.012)
            hired = HIRED.get(dep, 0.0)
            for cat, amt in (("Permanent", base * (1 - hired)), ("Contract", base * hired)):
                if amt <= 0 or (c == "PDY" and dep == "Maintenance" and cat == "Contract" and m == 6):
                    continue
                rate = (41000 if cat == "Permanent" else 20500) * PAY[c] * {"Production": 0.93, "Administration": 1.25, "Procurement": 1.3}.get(dep, 1.0)
                hc = size.setdefault((pid, dep, cat), max(2, round(amt / rate)))
                hc = max(2, hc + int(rng.integers(-1, 2)) * (hc > 20))
                if cat == "Contract":
                    if c == "GHT" and dep == "Warehousing" and m == 8:
                        amt *= 1.85
                    r = dict(contract_invoices=round(amt), hours=round(hc * 208 * rng.normal(1, 0.01)), overtime_hours=None)
                else:
                    o = OVERTIME[c] * rng.normal(1, 0.08) * (1.0 if dep in ("Production", "Maintenance") else 0.35)
                    o2 = o + ({7: 0.030, 8: 0.055, 9: 0.080}.get(m, 0) if c == "BDI" and dep in ("Production", "Maintenance") else 0)
                    rest = amt * (1 - o)
                    normal = rest * (MIX["wages"] + MIX["allowances"]) / (hc * 200)
                    otc = rest * o2 / (1 - o2)
                    r = {**{k: round(rest * w) for k, w in MIX.items()}, "overtime_cost": round(otc), "overtime_hours": round(otc / (2 * normal)), "hours": round(hc * 200 + otc / (2 * normal))}
                if c == "MLP" and dep == "Logistics" and cat == "Permanent" and m == 7 and (pid, dep, cat) in last:
                    r, hc = last[(pid, dep, cat)]
                last[(pid, dep, cat)] = (r, hc)
                db.add(WorkforceRecord(dataset_id=ds.id, date=date(2026, m, 1), plant_id=pid, department=dep, category=cat, headcount=hc, **r)); n += 1
    db.commit()
    return n
