"""Writes the SIMULATED sample files for Root Cause Intelligence. Invented records, not Godrej data. They are never loaded automatically.

    python -m scripts.make_root_cause_samples            (reads the simulated five-plant demo dataset, writes ../sample_data/simulated_*.csv)

The files add up to the downtime, late orders and rejects already in the demo dataset for July to September 2026.
Planted on purpose, so the app has something to find:
  * packing machine GHT-PK-02 at Guwahati fails again and again (gearbox), and orders made in those works orders are late more often
  * a third of the stoppages, late orders and rejects at Guwahati have no reason; elsewhere about one in ten
  * packaging defects at Guwahati come mostly from the same machine
  * a few reasons are written in words that are not on the list
"""
from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

FROM, OUT = "2026-07-01", Path(__file__).resolve().parents[2] / "sample_data"
SHORT = {"Chengalpattu": "CGP", "Malanpur": "MLP", "Baddi": "BDI", "Pondicherry": "PDY", "Guwahati": "GHT"}
MACHINES = [("MX-01", "Mixing line 1", "Mixing", .15), ("FL-01", "Filling line 1", "Filling", .2), ("PK-01", "Packing line 1", "Packing", .15), ("PK-02", "Packing line 2", "Packing", .18), ("PK-03", "Packing line 3", "Packing", .12), ("CV-01", "Conveyor", "Packing", .1), ("BL-01", "Boiler house", "Utilities", .1)]
STOP = [("Mechanical failure", .2), ("Electrical failure", .12), ("Equipment breakdown", .1), ("Corrective maintenance", .08), ("Material shortage", .13), ("Power interruption", .08), ("Operator-related interruption", .05), ("Changeover/setup", .14), ("Quality-related stoppage", .04), ("Production planning issue", .04), ("External disruption", .02)]
LATE = [("Production capacity shortage", .14), ("Raw material shortage", .14), ("Supplier delay", .1), ("Quality rejection/rework", .1), ("Labour availability", .06), ("Production scheduling", .14), ("Transportation/logistics", .22), ("Inventory shortage", .05), ("Customer-side delay", .05)]
BAD = [("Surface defect", .2), ("Dimensional defect", .12), ("Packaging defect", .22), ("Material defect", .1), ("Contamination", .05), ("Process variation", .18), ("Handling/storage damage", .08), ("Supplier material defect", .05)]
CITIES = ["Delhi", "Mumbai", "Kolkata", "Chennai", "Hyderabad", "Guwahati", "Lucknow", "Pune"]


def build(df: pd.DataFrame, seed: int = 407) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    r = np.random.default_rng(seed)
    pick = lambda t: t[r.choice(len(t), p=np.array([w for *_, w in t]) / sum(w for *_, w in t))]
    d = df[df.date >= FROM].copy()
    d["c"] = d.plant.map(lambda p: next(v for k, v in SHORT.items() if k in p))
    d["wk"] = d.date.dt.isocalendar().week.astype(int)
    codes = {p: f"P{i + 1:02d}" for i, p in enumerate(sorted(d["product"].unique()))}
    d["po"] = "PO-" + d.c + "-" + d["product"].map(codes) + "-W" + d.wk.astype(str)
    late = d.groupby("po")[["orders_completed", "orders_on_time"]].sum()
    late = ((late.orders_completed - late.orders_on_time) / late.orders_completed).to_dict()
    g = [p for p in late if "-GHT-" in p]
    hot = set(sorted(g, key=lambda p: -late[p])[:round(len(g) * .4)])       # works orders in which the bad machine is used and fails
    stops, orders, tests, n = [], [], [], [0, 0, 0]
    for (c, day), x in d.groupby(["c", "date"]):
        gap = .34 if c == "GHT" else .1
        left = float(x.downtime_hours.sum()) * r.uniform(.93, 1.0)
        rows = x.to_dict("records")
        clock = {}
        pm = float(x.maintenance_downtime_hours.fillna(0).sum())
        jobs = [("Preventive maintenance", pm)] if pm > .15 else []
        left -= pm
        while left > .2:
            h = min(left, max(.25, r.gamma(1.6, 1.1))); left -= h
            jobs.append((None, h))
        for why, h in jobs:
            rec = rows[r.integers(len(rows))]
            bad = c == "GHT" and why is None and rec["po"] in hot and r.random() < .5
            m = MACHINES[3] if bad else pick(MACHINES)
            code = f"{c}-{m[0]}"
            reason = why or ("Mechanical failure" if bad else pick(STOP)[0])
            start = max(clock.get(code, 0), r.uniform(6, 20)); clock[code] = start + h + .05
            t0 = day + timedelta(minutes=round(start * 60)); t1 = t0 + timedelta(minutes=max(5, round(h * 60)))
            fail = reason in ("Mechanical failure", "Electrical failure", "Equipment breakdown", "Corrective maintenance")
            shown = reason if why or r.random() > (gap * (.55 if bad else 1.1)) else ("Unknown" if r.random() < .2 else "")
            n[0] += 1
            stops.append([f"DT-{n[0]:05d}", rec["plant"], code, m[1], m[2], rec["product"] if m[2] != "Utilities" else "", rec["po"] if m[2] != "Utilities" else "", f"{t0:%Y-%m-%d %H:%M}", f"{t1:%Y-%m-%d %H:%M}", round((t1 - t0).total_seconds() / 60), "Planned" if reason in ("Preventive maintenance", "Changeover/setup") else "Unplanned", shown, "", "Yes" if "maintenance" in reason else "No",
                          ("Gearbox" if bad else ["Bearing", "Motor", "Sensor", "Seal", "Belt"][r.integers(5)]) if fail and shown else "", "High" if h > 3 else "Medium" if h > 1.2 else "Low", "", "Shift office", f"{t1 + timedelta(hours=1):%Y-%m-%d %H:%M}", ""])
    hit = {s[6] for s in stops if s[12] == "" and s[11] in ("Mechanical failure", "Electrical failure", "Equipment breakdown") and s[9] >= 60}
    for q in d.itertuples():
        gap = .34 if q.c == "GHT" else .1
        k, bad = int(round(q.orders_completed)), int(round(q.orders_completed - q.orders_on_time))
        for i in range(k):
            is_late, lead = i < bad, max(1, int(round(r.normal(q.lead_time_days, .8))))
            made = q.date - timedelta(days=lead)
            late_by = int(min(lead - 1, 1 + r.poisson(1.2))) if is_late and lead > 1 else 0
            if is_late and late_by < 1:
                made, late_by = q.date - timedelta(days=2), 1
            due = q.date - timedelta(days=late_by) if is_late else q.date + timedelta(days=int(r.integers(0, 3)))
            why = ""
            if is_late:
                why = "Machine breakdown" if q.po in hit and r.random() < (.72 if q.po in hot else .3) else pick(LATE)[0]
                why = "" if r.random() < gap else why
            n[1] += 1
            dept = {"Machine breakdown": "Production", "Transportation/logistics": "Dispatch", "Supplier delay": "Procurement", "Raw material shortage": "Procurement"}.get(why, "")
            orders.append([f"SO-{n[1]:06d}", q.plant, q.product, CITIES[r.integers(len(CITIES))] + " depot", int(r.integers(5, 60)) * 100, f"{made:%Y-%m-%d}", f"{due:%Y-%m-%d}", f"{q.date - timedelta(days=min(1, lead - 1)):%Y-%m-%d}", f"{q.date:%Y-%m-%d}", why, dept, "SUP-014" if why == "Supplier delay" else "", q.po])
        rej, made_ = int(round(q.rejected_qty)), int(round(q.produced_qty))
        parts = [rej] if rej < 60 or r.random() < .35 else [round(rej * .65), rej - round(rej * .65)]
        at, used = q.date + timedelta(hours=16, minutes=int(r.integers(0, 90))), set()
        for j, u in enumerate(parts):
            bad = q.c == "GHT" and q.po in hot
            kind = "Packaging defect" if bad and j == 0 and r.random() < .75 else pick([b for b in BAD if b[0] not in used])[0]
            used.add(kind)
            m = "PK-02" if bad else f"PK-0{1 + (q.Index + 0) % 3}"
            if r.random() < gap:
                kind = "Unknown" if r.random() < .2 else ""
            rw = round(u * r.uniform(.35, .6)); n[2] += 1
            tests.append([f"QC-{n[2]:06d}", q.plant, q.product, f"B-{q.po[3:]}-{q.date:%d%m}", q.po, f"{q.c}-{m}", f"Packing line {m[-1]}", f"{at:%Y-%m-%d %H:%M}", made_, made_ - rej, u, kind, "High" if u > 400 else "Medium" if u > 120 else "Low", "Final", "Yes" if rw else "No", rw, u - rw, "Quality lab"])
    a = pd.DataFrame(stops, columns=["Downtime event ID", "Plant", "Machine ID", "Production line", "Department", "Product", "Production order", "Start", "End", "Duration (minutes)", "Planned", "Primary reason", "Secondary reason", "Maintenance", "Failure category", "Severity", "Units not made", "Recorded by", "Recorded at", "Remarks"])
    for i, w in zip(a.index[a["Primary reason"] == "Mechanical failure"][5:400:150], ("gear box noise", "PLC reset", "jam at infeed")):
        a.at[i, "Primary reason"] = w
    b = pd.DataFrame(orders, columns=["Order ID", "Plant", "Product", "Customer or destination", "Order quantity", "Order date", "Promised delivery date", "Actual dispatch date", "Actual delivery date", "Primary delay reason", "Department responsible", "Supplier ID", "Production order"])
    c = pd.DataFrame(tests, columns=["Quality event ID", "Plant", "Product", "Batch ID", "Production order", "Machine ID", "Production line", "Inspected at", "Units inspected", "Units accepted", "Units rejected", "Defect category", "Defect severity", "Inspection stage", "Rework required", "Rework quantity", "Scrap quantity", "Recorded by"])
    return a, b, c


ERRORS = """Downtime event ID,Plant,Machine ID,Start,End,Duration (minutes),Planned,Primary reason,Severity
DX-0001,Guwahati Plant,GHT-PK-02,2026-09-14 08:30,2026-09-14 10:15,105,Unplanned,Mechanical failure,High
DX-0002,Guwahati Plant,GHT-PK-02,2026-09-15 14:00,2026-09-15 13:20,,Unplanned,Electrical failure,Medium
DX-0003,Guwahati Plant,GHT-FL-01,2026-09-16 09:00,2026-09-16 09:45,45,Unplanned,,Low
DX-0004,Guwahti Plant,GHT-FL-01,2026-09-17 09:00,2026-09-17 09:45,45,Unplanned,Power interruption,Low
DX-0005,Baddi (Katha) Plant,BDI-PK-01,not known,2026-09-17 11:00,,Unplanned,Material shortage,Low
DX-0006,Baddi (Katha) Plant,BDI-PK-01,2026-09-18 10:00,2026-09-18 11:00,180,Unplanned,Mechancal failure,Low
DX-0007,Baddi (Katha) Plant,BDI-PK-02,2026-09-19 10:00,,-30,Unplanned,Changeover/setup,Low
DX-0001,Guwahati Plant,GHT-PK-02,2026-09-14 08:30,2026-09-14 10:15,105,Unplanned,Mechanical failure,High
DX-0008,Baddi (Katha) Plant,BDI-PK-02,2026-09-20 10:00,2026-09-20 10:40,40,Unplanned,Electrical failure,Low
DX-0008,Baddi (Katha) Plant,BDI-PK-02,2026-09-20 10:00,2026-09-20 12:40,160,Unplanned,Power interruption,Low
"""


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from sqlalchemy import select

    from app.database import SessionLocal
    from app.models import Dataset
    from app.services import analytics as an
    from app.services.seed import DEMO_DATASETS
    with SessionLocal() as db:
        ds = db.scalar(select(Dataset).where(Dataset.name == DEMO_DATASETS[-1][0], Dataset.is_demo.is_(True)))
        if not ds:
            sys.exit("The simulated five-plant demo dataset is not in this database.")
        df, _ = an.load_frame(db, an.Filters(dataset_id=ds.id))
    for name, t in zip(("downtime", "order_deliveries", "quality_inspections"), build(df)):
        t.to_csv(OUT / f"simulated_{name}.csv", index=False, lineterminator="\n"); print(name, len(t))
    (OUT / "simulated_downtime_with_errors.csv").write_text(ERRORS, encoding="utf-8")


if __name__ == "__main__":
    main()
