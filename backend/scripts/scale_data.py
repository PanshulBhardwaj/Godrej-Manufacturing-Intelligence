"""A large made-up company for speed and load tests, written into an EMPTY database. Same size, seed and day: exactly the same rows.

  python scripts/scale_data.py --url postgresql+psycopg2://user@127.0.0.1:5432/empty_db --size 1m --seed 1
  python scripts/scale_data.py --url sqlite:///C:/temp/scale.db --size 1k --today 2027-01-04

The tables are made by Alembic, so later migrations can be applied to the same database. No demo data is added.
From 10,000 orders on, nearly all customer orders are history (completed, cancelled, rejected); only a few hundred are open.
An order that is older than `detail_days` has its plan and approval, but no times on lines and no reserved material, as if lines were set up later.
A stored plan of an open order looks as the app stores it (every plant as an option). Plans of finished orders are stored short, about 2 kB,
to save space; --full-results stores them in full too, as a system that has really run for years would have them."""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from random import Random

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from sqlalchemy import create_engine, func, inspect, make_url, select, text  # noqa: E402

from app import models as m  # noqa: E402
from app.database import Base  # noqa: E402
from app.services import automation, bizcal, reasons  # noqa: E402

D = timedelta
BATCH = 20_000                              # rows held in memory before they are written
PARTS = (("A", 6, 0, 10, 0), ("A", 10, 30, 14, 0), ("B", 14, 0, 18, 0), ("B", 18, 30, 22, 0))      # the open hours between the breaks
CITIES = [("Mumbai", "Maharashtra", 19.08, 72.88), ("Delhi", "Delhi", 28.61, 77.21), ("Kolkata", "West Bengal", 22.57, 88.36), ("Chennai", "Tamil Nadu", 13.08, 80.27), ("Bengaluru", "Karnataka", 12.97, 77.59),
          ("Hyderabad", "Telangana", 17.39, 78.49), ("Ahmedabad", "Gujarat", 23.02, 72.57), ("Guwahati", "Assam", 26.14, 91.74), ("Lucknow", "Uttar Pradesh", 26.85, 80.95), ("Pune", "Maharashtra", 18.52, 73.86),
          ("Jaipur", "Rajasthan", 26.91, 75.79), ("Indore", "Madhya Pradesh", 22.72, 75.86), ("Nagpur", "Maharashtra", 21.15, 79.09), ("Patna", "Bihar", 25.59, 85.14), ("Kochi", "Kerala", 9.93, 76.27),
          ("Coimbatore", "Tamil Nadu", 11.02, 76.96), ("Ludhiana", "Punjab", 30.90, 75.86), ("Bhubaneswar", "Odisha", 20.30, 85.82), ("Vadodara", "Gujarat", 22.31, 73.18), ("Visakhapatnam", "Andhra Pradesh", 17.69, 83.22)]
CATEGORIES = ("Toilet soaps", "Hair care", "Household insecticides", "Air care", "Detergents")
DEPARTMENTS = {"Production": 90, "Maintenance": 18, "Quality assurance": 9, "Warehousing": 14, "Administration": 10}


@dataclass(frozen=True)
class Size:
    orders: int
    open: int                               # of these, not finished yet
    plants: int
    products: int
    per_plant: int                          # products made in one plant
    lines: int                              # per plant
    days: int                               # history
    detail_days: int
    downtime: int
    deliveries: int
    inspections: int
    past: int                               # past decisions for the replay
    run_days: int                           # days of automation history


SIZES = {"1k": Size(1_000, 120, 10, 30, 4, 3, 730, 730, 1_000, 1_000, 1_000, 200, 30),
         "10k": Size(10_000, 200, 12, 40, 5, 3, 730, 730, 4_000, 4_000, 4_000, 1_000, 60),
         "50k": Size(50_000, 300, 16, 60, 5, 4, 1_095, 365, 10_000, 10_000, 10_000, 3_000, 120),
         "100k": Size(100_000, 400, 20, 80, 6, 4, 1_095, 180, 10_000, 10_000, 10_000, 5_000, 180),
         "1m": Size(100_000, 400, 20, 100, 6, 4, 1_095, 420, 20_000, 20_000, 20_000, 5_000, 365)}


class NotEmpty(SystemExit):
    pass


class Sink:
    """Rows for many tables, written in the order the foreign keys need. Every column gets a value here: the defaults of the models use the clock."""

    def __init__(self, conn, stamp: datetime):
        self.conn, self.rows, self.n, self.ids, self.base = conn, defaultdict(list), 0, Counter(), {}
        for t in Base.metadata.sorted_tables:
            self.base[t] = {c.name: None if c.default is None else c.default.arg if c.default.is_scalar else stamp if hasattr(c.type, "timezone") else c.default.arg(None) for c in t.c}

    def add(self, model, **v) -> int:
        t = model.__table__
        self.ids[t.name] += 1
        if "id" in t.c:
            v["id"] = self.ids[t.name]
        self.rows[t].append({**self.base[t], **v}); self.n += 1
        return self.ids[t.name]

    def flush(self, least: int = 0) -> None:
        if self.n <= least:
            return
        for t in Base.metadata.sorted_tables:
            if rows := self.rows.pop(t, None):
                empty = [k for k in rows[0] if all(r[k] is None for r in rows)]          # left out, so that a JSON column stays NULL
                self.conn.execute(t.insert(), [{k: v for k, v in r.items() if k not in empty} for r in rows] if empty else rows)
        self.n = 0


@dataclass
class Line:
    id: int
    plant: "Plant"
    name: str
    rate: int
    makes: list
    day: date
    part: int = 0
    last: int | None = None


@dataclass
class Plant:
    id: int
    name: str
    code: str
    lat: float
    lon: float
    night: bool
    lines: list
    products: list
    shifts: dict
    closed: set
    cost: float
    rej: float
    down: float
    late: float


class Company:
    def __init__(self, conn, size: Size, seed: int, today: date, full: bool = False):
        self.z, self.r, self.today, self.full = size, Random(seed), today, full
        self.t0 = datetime.combine(today, datetime.min.time(), timezone.utc) - D(hours=5, minutes=30)          # midnight in India: nothing is stamped later
        self.start, self.s = today - D(size.days), Sink(conn, self.t0)
        self.counted = today - D(1)                                                                            # the last stock count
        self.need, self.busy = defaultdict(float), set()

    def at(self, d: date, h: float | None = None) -> datetime:
        """A moment in office hours of a day, UTC."""
        return min(self.t0, datetime.combine(d, datetime.min.time(), timezone.utc) + D(seconds=int((h if h is not None else self.r.uniform(3.6, 12)) * 3600)))

    def build(self) -> None:
        self.master(); self.resources(); self.uploads(); self.production(); self.business(); self.events()
        self.orders(); self.stock_of_materials(); self.other_decisions(); self.automations(); self.settings()
        self.s.flush()

    # ---------------- who makes what, and where it goes ----------------
    def master(self):
        r, s, z = self.r, self.s, self.z
        self.ds = s.add(m.Dataset, name=f"Scale test ({z.orders:,} orders)", source="scripts/scale_data.py", data_type="simulated", description="SIMULATED. Made up for speed and load tests.", created_at=self.at(self.start))
        for wf in automation.workflows().values():                          # the next planned run is tomorrow, so that a test today is not disturbed
            s.add(m.Automation, key=wf.key, schedule=wf.schedule, config={}, next_run_at=automation.next_slot(wf.schedule, self.t0 + D(hours=23, minutes=59)) if wf.scheduled else None)
        cat = [s.add(m.ProductCategory, name=c) for c in CATEGORIES]
        self.products = {}
        for i in range(z.products):
            c, base = i % len(cat), round(r.uniform(8, 90), 2)
            pid = s.add(m.Product, code=f"SC-{i + 1:03d}", name=f"Scale {CATEGORIES[c][:-1] if CATEGORIES[c].endswith('s') else CATEGORIES[c]} {i + 1:03d}", brand=f"Brand {i % 12 + 1}", category_id=cat[c], min_acceptance_pct=95.0)
            self.products[pid] = {"name": f"Scale {CATEGORIES[c][:-1] if CATEGORIES[c].endswith('s') else CATEGORIES[c]} {i + 1:03d}", "cost": base, "price": round(base * r.uniform(1.25, 1.6), 2), "kwh": r.uniform(.03, .07), "recipe": None, "items": []}
            s.add(m.ProductEconomics, product_id=pid, net_selling_price=self.products[pid]["price"], units_per_truck=9000, data_class="simulated", source="Scale test")
        self.city = {s.add(m.Destination, name=n, state=st, latitude=a, longitude=b): (n, a, b) for n, st, a, b in CITIES}
        ids, self.plants, order = list(self.products), [], CITIES[:]
        r.shuffle(order); r.shuffle(ids)
        for i in range(z.plants):
            n, st, a, b = order[i % len(order)]
            mine = [ids[(i * z.per_plant + k) % len(ids)] if k < 2 or i % 2 else r.choice(ids) for k in range(z.per_plant)]      # some products have few plants, others many
            mine = list(dict.fromkeys([ids[i % 4], *mine]))[:z.per_plant]
            p = Plant(i + 1, f"Scale Plant {i + 1:02d} {n}", f"SP{i + 1:02d}", a, b, i % 3 == 0, [], mine, {}, set(), r.uniform(.9, 1.12), r.uniform(.006, .025), r.uniform(.6, 2.2), r.uniform(.04, .15))
            self.plants.append(p)
            rates = [r.randrange(1200, 3001, 100) for _ in range(z.lines)]
            hours = 22.5 if p.night else 15
            s.add(m.Plant, code=p.code, name=p.name, location=n, state=st, region=("North", "South", "West", "East")[i % 4], capabilities=list(CATEGORIES[:3]), registered_capacity_units_per_day=int(sum(rates) * hours), status="Operational")
            s.add(m.PlantProfile, plant_id=p.id, latitude=a, longitude=b, shifts_per_day=3 if p.night else 2, custom={}, data_class="simulated")
            for k in ("A", "B", "C") if p.night else ("A", "B"):
                x, y, br = {"A": ("06:00", "14:00", "10:00-10:30"), "B": ("14:00", "22:00", "18:00-18:30"), "C": ("22:00", "06:00", "02:00-02:30")}[k]
                p.shifts[k] = s.add(m.WorkShift, plant_id=p.id, name=k, start=x, end=y, breaks=br)
            for j, rate in enumerate(rates):
                makes = list(dict.fromkeys(p.products[(j + k) % len(p.products)] for k in range(3)))
                lid = s.add(m.ProductionLine, plant_id=p.id, code=f"L{j + 1}", name=f"Line {j + 1}")
                p.lines.append(Line(lid, p, f"Line {j + 1}", rate, makes, self.start))
                for q in makes:
                    s.add(m.LineProduct, line_id=lid, product_id=q, units_per_hour=rate)
            for q in p.products:
                cap = int(sum(x.rate for x in p.lines if q in x.makes) * hours)
                s.add(m.PlantProduct, plant_id=p.id, product_id=q, approval_status="Approved", daily_capacity_units=cap)
            other = next(q for q in ids if q not in p.products)
            s.add(m.PlantProduct, plant_id=p.id, product_id=other, is_compatible=True, approval_status="Not approved", daily_capacity_units=None)
        self.lines = [x for p in self.plants for x in p.lines]
        self.by_product = defaultdict(list)
        for x in self.lines:
            for q in x.makes:
                self.by_product[q].append(x)
        self.lane = {}
        for p in self.plants:
            for c, (_, a, b) in self.city.items():
                km = round(60 + 1.25 * math.hypot((a - p.lat) * 111, (b - p.lon) * 103))
                self.lane[p.id, c] = x = {"km": km, "truck": round(4000 + km * r.uniform(38, 52)), "load": 1500, "days": max(1, math.ceil(km / 450))}
                s.add(m.LogisticsLane, plant_id=p.id, destination_id=c, distance_km=km, freight_per_truck=x["truck"], loading_per_truck=x["load"], transit_days=x["days"], data_class="simulated", source="Scale test")

    # ---------------- lines, shifts, people, materials ----------------
    def resources(self):
        r, s, z = self.r, self.s, self.z
        end = self.today + D(120)
        for y in range(self.start.year, end.year + 1):
            for mo, d, why in ((1, 26, "Republic Day"), (8, 15, "Independence Day"), (10, 2, "Gandhi Jayanti"), (12, 25, "Christmas")):
                s.add(m.CalendarDay, date_from=date(y, mo, d), date_to=date(y, mo, d), reason=why)
                for p in self.plants:
                    p.closed.add(date(y, mo, d))
            for p in self.plants:                                             # each plant also closes for two days of its own
                d = date(y, r.randint(1, 12), r.randint(1, 27))
                s.add(m.CalendarDay, plant_id=p.id, date_from=d, date_to=d + D(1), reason="Yearly maintenance"); p.closed |= {d, d + D(1)}
        self.stops = {}
        for x in self.lines:
            d = self.start + D(r.randint(3, 30))
            while d < end:
                if self.works(x.plant, d):
                    a = datetime(d.year, d.month, d.day, r.choice((6, 14)))
                    b = a + D(hours=r.choice((3, 4, 8)))
                    s.add(m.LineStop, line_id=x.id, starts_at=a, ends_at=b, reason="Planned maintenance"); self.stops[x.id, d] = (a, b)
                d += D(r.randint(25, 45))
            s.add(m.Changeover, line_id=x.id, minutes=30, cost=1500, note="Usual changeover")
            s.add(m.Changeover, line_id=x.id, from_product_id=x.makes[0], to_product_id=x.makes[-1], minutes=30, cost=2500)
        self.materials = {}
        for i in range(max(20, z.products // 2)):
            n, c = f"Scale material {i + 1:03d}", round(r.uniform(20, 400), 2)
            self.materials[s.add(m.Material, code=f"SM-{i + 1:03d}", name=n, category="packaging" if i % 4 == 0 else "raw", unit="kg", unit_cost=c, supplier=f"Supplier {i % 15 + 1:02d}", lead_days=r.randint(5, 30))] = {"name": n, "cost": c, "code": f"SM-{i + 1:03d}"}
        for q, x in self.products.items():
            x["recipe"] = s.add(m.Recipe, product_id=q, version="v1", output_quantity=1000, status="approved")
            for mat in r.sample(list(self.materials), 3):
                n, loss = r.randint(15, 60), r.choice((0, 1, 2))
                s.add(m.RecipeItem, recipe_id=x["recipe"], material_id=mat, quantity=n, unit="kg", loss_pct=loss); x["items"].append((mat, n * (1 + loss / 100) / 1000))
            s.add(m.LabourNeed, product_id=q, skill="Operator", people=4); s.add(m.LabourNeed, product_id=q, skill="Technician", people=1)
        for p in self.plants:
            for sh in p.shifts.values():
                s.add(m.StaffGroup, plant_id=p.id, shift_id=sh, skill="Operator", people=4 * z.lines + 3, absent=1, cost_hour=160); s.add(m.StaffGroup, plant_id=p.id, shift_id=sh, skill="Technician", people=z.lines + 1, cost_hour=260)
        self.reasons = defaultdict(list)
        for dom, rows in reasons.DEFAULT.items():
            for i, (k, label, words, flags) in enumerate(rows):
                self.reasons[dom].append((s.add(m.ReasonCode, domain=dom, key=k, label=label, words=words, flags=flags, sort=(i + 1) * 10), flags))
        self.machines = {p.id: [(s.add(m.Machine, plant_id=p.id, code=f"{p.code}-M{k + 1:02d}", line=x.name, department="Filling" if k % 2 else "Packing", hours_per_day=15, created_at=self.at(self.start)), x.name) for k, x in enumerate(2 * p.lines)] for p in self.plants}

    @staticmethod
    def works(p: Plant, d: date) -> bool:
        return d.weekday() != 6 and d not in p.closed

    # ---------------- records of the past ----------------
    def uploads(self):
        """One file a month brought the production records."""
        s, d, n = self.s, self.start.replace(day=1), 0
        self.upload, self.up_events = {}, []
        while d < self.today:
            nxt, n = (d + D(32)).replace(day=1), n + 1
            t = self.at(min(nxt, self.today - D(1)))
            u = self.upload[d.year, d.month] = s.add(m.UploadBatch, dataset_id=self.ds, file_name=f"production_{d:%Y_%m}.csv", stored_path=f"scale/production_{d:%Y_%m}.csv", sha256=f"{n:064x}", uploaded_at=t, status="imported", mapping={}, validation_summary={"counts": {}}, uploaded_by="Data desk")
            s.add(m.DatasetVersion, dataset_id=self.ds, number=n, kind="production", action="import", upload_id=u, summary={"rows": 0}, actor="Data desk", created_at=t)
            s.add(m.AuditLog, ts=t, action="dataset_import", detail={"upload_id": u, "dataset_id": self.ds}, actor="Data desk")
            s.add(m.AutomationEvent, type="dataset.imported", dedupe_key=f"upload:{u}", dataset_id=self.ds, payload={"upload_id": u}, actor="Data desk", created_at=t, processed_at=min(self.t0, t + D(seconds=4)))
            d = nxt

    def production(self):
        r, s, d = self.r, self.s, self.start
        self.weekly, self.plant_cost, self.unit = Counter(), {}, {}
        plan = {(p.id, q): sum(x.rate / len(x.makes) for x in p.lines if q in x.makes) * (22.5 if p.night else 15) * r.uniform(.68, .88) for p in self.plants for q in p.products}
        for p in self.plants:
            for q in p.products:
                self.weekly[q] += plan[p.id, q] * 6; self.unit[p.id, q] = self.products[q]["cost"] * p.cost * r.uniform(.96, 1.04)
        while d < self.today:
            up = self.upload[d.year, d.month]
            for p in self.plants:
                if not self.works(p, d):
                    continue
                hours = 22.5 if p.night else 15.0
                for q in p.products:
                    down = min(6.0, r.gammavariate(2, p.down / 2))
                    planned = round(plan[p.id, q] * r.gauss(1, .03))
                    made = round(planned * min(1.05, max(.6, r.gauss(.98, .03) - .5 * down / hours)))
                    bad = round(made * min(.2, p.rej * r.lognormvariate(0, .3)))
                    cost = round(made * self.unit[p.id, q] * r.gauss(1, .02), 2)
                    n = r.randint(2, 7)
                    s.add(m.ProductionRecord, dataset_id=self.ds, upload_id=up, date=d, plant_id=p.id, product_id=q, planned_qty=planned, produced_qty=made, rejected_qty=bad, total_cost=cost, target_unit_cost=self.products[q]["cost"],
                          energy_cost=round(cost * r.uniform(.07, .1), 2), labor_cost=round(cost * r.uniform(.12, .16), 2), capacity_available=sum(x.rate for x in p.lines if q in x.makes) * hours, scheduled_hours=hours, downtime_hours=round(down, 2),
                          maintenance_downtime_hours=round(down * r.choice((0, 0, .3)), 2), orders_completed=n, orders_on_time=sum(r.random() > p.late for _ in range(n)), lead_time_days=round(max(1, r.gauss(3.5, .6)), 2),
                          material_availability_pct=round(min(100, r.gauss(94, 2.5)), 2), material_wastage_pct=round(max(.1, r.gauss(2.2, .5)), 2), energy_kwh=round(made * self.products[q]["kwh"] * r.gauss(1, .04), 1))
            s.flush(BATCH); d += D(1)

    def business(self):
        """Sales, stock, purchases, energy and water, manpower cost."""
        r, s = self.r, self.s
        for w in range(self.z.days // 7, 0, -1):
            d = self.today - D(7 * w - 6)
            for q in self.products:
                u = self.weekly[q] * .96 * r.gauss(1, .05)
                if u <= 0:
                    continue
                for reg, share in (("North", .34), ("South", .3), ("West", .24), ("East", .12)):
                    n = round(u * share * r.gauss(1, .04)); s.add(m.SalesRecord, dataset_id=self.ds, date=d, product_id=q, region=reg, units=n, revenue=round(n * self.products[q]["price"], 2))
            for mat, x in self.materials.items():
                if r.random() < .35:
                    q, due = round(r.uniform(5_000, 40_000)), d + D(12)
                    got = due + D(r.choice((-1, 0, 0, 0, 3, 7)))
                    s.add(m.PurchaseRecord, dataset_id=self.ds, order_date=d, promised_date=due, received_date=got if got < self.today else None, supplier=f"Supplier {(mat - 1) % 15 + 1 if r.random() < .8 else r.randint(1, 15):02d}", material=x["name"], quantity=q,
                          unit_price=round(x["cost"] * r.gauss(1, .03), 2), rejected_quantity=round(q * r.uniform(0, .02)) if got < self.today else None)
            s.flush(BATCH)
        for (y, mo) in list(self.upload)[1:]:
            first = date(y, mo, 1); last = first - D(1)
            for q in self.products:
                s.add(m.StockRecord, dataset_id=self.ds, date=last, product_id=q, item=self.products[q]["name"], units=round(self.weekly[q] / 7 * r.uniform(8, 30)), unit_value=self.products[q]["cost"])
            for x in self.materials.values():
                s.add(m.StockRecord, dataset_id=self.ds, date=last, item=x["name"], units=round(r.uniform(20_000, 90_000)), unit_value=x["cost"])
            for p in self.plants:
                e = r.uniform(180_000, 420_000)
                s.add(m.EnvironmentRecord, dataset_id=self.ds, date=last.replace(day=1), plant_id=p.id, electricity_kwh=round(e), renewable_kwh=round(e * .15), diesel_l=round(e * .02), gas_m3=round(e * .04), water_m3=round(e * .01), water_recycled_m3=round(e * .003), waste_kg=round(e * .04), waste_recycled_kg=round(e * .025))
                for dep, heads in DEPARTMENTS.items():
                    n = max(2, round(heads * p.cost * r.gauss(1, .03))); w, c = n * 26_000, max(1, n // 3)
                    s.add(m.WorkforceRecord, dataset_id=self.ds, date=last.replace(day=1), plant_id=p.id, department=dep, category="Permanent", headcount=n, hours=n * 208, overtime_hours=n * 8, wages=w, allowances=round(w * .25), overtime_cost=round(w * .06), bonus=round(w * .1), employer_contributions=round(w * .2), benefits=round(w * .1), training=round(w * .02))
                    s.add(m.WorkforceRecord, dataset_id=self.ds, date=last.replace(day=1), plant_id=p.id, department=dep, category="Contract", headcount=c, hours=c * 208, contract_invoices=c * 20_500)
            s.flush(BATCH)

    def events(self):
        r, s, z = self.r, self.s, self.z

        def why(dom, k=.85):
            x = r.choice(self.reasons[dom])
            return {"reason_id": x[0], "reason_state": "recorded"} | {"flags": x[1]} if r.random() < k else {"reason_id": None, "reason_state": "not_recorded", "flags": []}
        day = lambda i, n: self.start + D(int(i * (z.days - 1) / n))
        for i in range(z.downtime):
            p, d, x = r.choice(self.plants), day(i, z.downtime), why("downtime")
            fl, (mc, line), a, n = x.pop("flags"), r.choice(self.machines[p.id]), datetime(d.year, d.month, d.day, 6) + D(minutes=r.randint(0, 900)), r.randint(5, 180)
            s.add(m.DowntimeEvent, dataset_id=self.ds, ref=f"DT-{i + 1:06d}", plant_id=p.id, machine_id=mc, product_id=r.choice(p.products), line=line, start_at=a, end_at=a + D(minutes=n), minutes=n, planned="planned" in fl, maintenance="maintenance" in fl, severity=r.choice(("Low", "Medium", "High")), units_lost=n * 25, imported_at=self.at(d), updated_at=self.at(d), **x)
        for i in range(z.deliveries):
            p, d = r.choice(self.plants), day(i, z.deliveries)
            due, late = d + D(r.randint(3, 12)), r.random() < p.late
            got = due + D(r.randint(1, 9) if late else -r.randint(0, 2))
            x = why("delay") if late else {"reason_id": None, "reason_state": "not_applicable", "flags": []}; x.pop("flags")
            s.add(m.OrderDelivery, dataset_id=self.ds, ref=f"SO-{i + 1:06d}", plant_id=p.id, product_id=r.choice(p.products), customer=f"{r.choice(CITIES)[0]} depot", quantity=r.randrange(1_000, 20_000, 100), created_on=d, promised_on=due, dispatched_on=got - D(1) if got < self.today else None, delivered_on=got if got < self.today else None, planned_lead_days=(due - d).days, imported_at=self.at(d), updated_at=self.at(d), **x)
        for i in range(z.inspections):
            p, d, x = r.choice(self.plants), day(i, z.inspections), why("defect", .9)
            x.pop("flags"); (mc, line), n = r.choice(self.machines[p.id]), r.randrange(2_000, 30_000, 100)
            bad = max(1, round(n * p.rej * r.lognormvariate(0, .4))); re = round(bad * r.uniform(.2, .6))
            s.add(m.QualityInspection, dataset_id=self.ds, ref=f"QC-{i + 1:06d}", plant_id=p.id, product_id=r.choice(p.products), machine_id=mc, line=line, batch=f"B-{i + 1:06d}", stage="Final", severity=r.choice(("Low", "Medium", "High")), inspected_at=datetime(d.year, d.month, d.day, r.randint(7, 21)), inspected=n, accepted=n - bad, rejected=bad, rework_required=re > 0, reworked=re, scrapped=bad - re, imported_at=self.at(d), updated_at=self.at(d), **x)
            s.flush(BATCH)
        for i in range(z.past):
            p, d = r.choice(self.plants), day(i, z.past)
            q, c, n, ready = r.choice(p.products), r.choice(list(self.city)), r.randrange(5_000, 60_000, 500), d + D(r.randint(3, 9))
            L = self.lane[p.id, c]; there = ready + D(L["days"])
            s.add(m.PastOrder, dataset_id=self.ds, reference=f"PO-{i + 1:06d}", decided_on=d, product_id=q, destination_id=c, plant_id=p.id, quantity=n, due_date=d + D(20), making_cost=round(n * self.unit[p.id, q], 2), freight_cost=math.ceil(n / 9000) * (L["truck"] + L["load"]), ready_on=ready if ready < self.today else None, delivered_on=there if there < self.today else None)

    # ---------------- customer orders ----------------
    def open_parts(self, x: Line, d: date) -> list[tuple]:
        if not self.works(x.plant, d):
            return []
        a, b = self.stops.get((x.id, d), (datetime.max, datetime.min))
        P = [(k, datetime(d.year, d.month, d.day, h, n), datetime(d.year, d.month, d.day, h2, n2)) for k, h, n, h2, n2 in PARTS]
        return [w for w in P if w[2] <= a or w[1] >= b]

    def place(self, x: Line, q: int, d: date, parts: int) -> list[dict]:
        """The next free time of a line from day d on. A line only moves forward, so two orders can never share a minute."""
        if x.day < d:
            x.day, x.part = d, 0
        out, first = [], x.last not in (None, q)
        while parts:
            P = self.open_parts(x, x.day)
            if x.part >= len(P):
                x.day, x.part = x.day + D(1), 0; continue
            sh, a, b = P[x.part]
            put = lambda kind, a, b, n: out.append({"line": x, "shift": x.plant.shifts[sh], "a": a, "b": b, "kind": kind, "units": n})
            if first:
                put("changeover", a, a + D(minutes=30), 0); a, first = a + D(minutes=30), False
            if parts == 1:
                b = a + (b - a) * self.r.choice((.5, .75, 1))
            put("make", a, b, int(x.rate * (b - a).total_seconds() / 3600 * (1 - x.plant.rej)))
            x.part += 1; parts -= 1
        x.last = q
        return out

    def orders(self):
        """Finished ones first, then those in progress or planned, then proposals. Numbers rise with time, as in real use."""
        z, r = self.z, self.r
        live = round(z.open * .65)
        past, span = z.orders - z.open, z.days - 35
        for i in range(past):
            self.one(self.start + D(25 + int(i * span / past)), "past")
        for i in range(live):
            self.one(self.today + D(int(-6 + i * 42 / live)), "live")
        for _ in range(z.open - live):
            self.one(self.today + D(r.randint(0, 5)), "proposed")

    def one(self, d: date, what: str):
        r, s = self.r, self.s
        lane = min(r.sample(self.lines, 3), key=lambda x: (x.day, x.part)); q = r.choice(lane.makes)
        made = min(d - D(r.randint(2, 9)), self.today - D(1 if what != "proposed" else r.randint(1, 8)))
        t = self.at(made).replace(second=40)
        while t in self.busy:                                                # one a minute: the app also plans incoming orders one after the other
            t += D(minutes=1)
        self.busy.add(t)
        status = "proposed" if what == "proposed" else "approved" if what == "live" else r.choices(("completed", "cancelled", "rejected"), (90, 6, 4))[0]
        c, runs = r.choice(list(self.city)), {}
        if status in ("proposed", "rejected"):                               # nothing was booked: only a plan
            p = lane.plant
            n = r.randrange(6_000, 45_000, 500); end = d + D(r.randint(1, 5)); runs[p.id] = [None, n, end]
        else:
            use, parts = [lane], r.choices((1, 2, 3), (55, 33, 12))[0]
            other = [x for x in self.by_product[q] if x.plant is not lane.plant]
            if other and r.random() < .12:
                use.append(r.choice(other))
            for x in use:
                S = self.place(x, q, d, parts); runs[x.plant.id] = [S, sum(k["units"] for k in S), S[-1]["b"].date()]
            if status != "approved" and max(v[2] for v in runs.values()) >= self.today:
                status = "approved"                                          # the queue on the line was longer than usual: still running
        there = max(v[2] + D(self.lane[k, c]["days"]) for k, v in runs.items())
        due = there + D(-r.randint(1, 4) if status == "completed" and r.random() < .05 else r.randint(1, 10))
        n, oid = sum(v[1] for v in runs.values()), s.ids["customer_orders"] + 1
        who, pri = f"Planner {r.randint(1, 8)}", r.choices(("normal", "high", "critical"), (80, 15, 5))[0]
        open_ = status in ("approved", "proposed")
        res = self.result(q, c, n, made, due, pri, runs, there, self.full or open_)
        s.add(m.CustomerOrder, dataset_id=self.ds, product_id=q, destination_id=c, quantity=n, start_date=made + D(1) if what != "proposed" else self.today, due_date=due, priority=pri, status=status, created_at=t, result=res,
              request={"dataset_id": self.ds, "product_id": q, "destination_id": c, "quantity": n, "start_date": str(made), "due_date": str(due), "priority": pri, "objective": "landed", "min_acceptance_pct": None, "min_batch_units": None, "allow_overtime": False, "made_by": who})
        if made > self.today - D(self.z.run_days) and r.random() < .15:
            self.from_inbox(oid, t, who, res)
        closed = self.at(min(self.today - D(1), max(v[2] for v in runs.values()) + D(1))) if status not in ("approved", "proposed") else None
        if closed:
            s.add(m.AuditLog, ts=closed, action="order_status", detail={"id": oid, "status": status, "reason": None if status == "completed" else "Customer changed the plan"}, actor=who)
        if status in ("proposed", "rejected"):
            return s.flush(BATCH)
        boss, ok = f"Approver {r.randint(1, 4)}", self.at(min(made + D(1), self.today - D(1)))
        s.add(m.OrderApproval, order_id=oid, actor=boss, plan_key=res["plan_key"], approved_at=ok)
        detailed = open_ or made > self.today - D(self.z.detail_days)
        for row in res["plan"]["rows"]:
            pid = row["plant_id"]; S, units, end = runs[pid]
            s.add(m.OrderAllocation, order_id=oid, plant_id=pid, units=units, production_end=end, landed_cost=row["landed"])
            for k in S if detailed else ():
                s.add(m.ScheduleSlot, order_id=oid, line_id=k["line"].id, product_id=q, shift_id=k["shift"], starts_at=k["a"], ends_at=k["b"], kind=k["kind"], units=k["units"])
            for mat, day, amount in self.used(q, S) if detailed else ():
                s.add(m.MaterialReservation, order_id=oid, plant_id=pid, material_id=mat, recipe_id=self.products[q]["recipe"], quantity=amount, needed_on=day)
                if status != "cancelled" and day >= self.counted:
                    self.need[pid, mat] += amount
        landed = res["plan"]["landed"]
        saving, h = round(landed * r.uniform(0, .03), 2), [{"at": str(made), "status": "approved", "by": boss, "reason": "Plan approved. Capacity is reserved; production is not started."}]
        done = status == "completed" and r.random() < .7
        if done or status == "cancelled":
            h.append({"at": closed.isoformat(timespec="minutes"), "status": "completed" if done else "cancelled", "by": boss, "reason": None if done else "The order was cancelled."})
        did = s.add(m.Decision, title=f"Order {oid}: {n:,} {self.products[q]['name']} to {self.city[c][0]}", category="order_allocation", dataset_id=self.ds, order_id=oid, status="completed" if done else "cancelled" if status == "cancelled" else "approved",
                    expected_saving=saving, actual_saving=round(saving * r.uniform(.6, 1.2), 2) if done else None, history=h, created_at=ok,
                    evidence={"action": " + ".join(f"{x['plant']} {x['units']:,}" for x in res["plan"]["rows"]), "reasons": res["reasons"], "baseline": "Saving is measured against choosing on manufacturing cost alone.", "landed": landed, "data_age": "Simulated records."})
        if done:
            s.add(m.DecisionOutcome, decision_id=did, started_on=made, completed_on=closed.date(), basis="calculated", updated_at=closed)
            if r.random() < .03:
                s.add(m.SavingCheck, decision_id=did, baseline_cost=landed + saving, actual_cost=landed, benefit=saving, period_from=made, period_to=closed.date(), evidence="Cost report of the month, simulated.", verified_by="Finance", verified_at=closed)
        s.flush(BATCH)

    def used(self, q: int, S: list[dict]) -> list[tuple]:
        """Material per day."""
        per = defaultdict(float)
        for k in S:
            if k["units"]:
                for mat, each in self.products[q]["items"]:
                    per[mat, k["a"].date()] += k["units"] * each
        return [(a, d, round(n, 3)) for (a, d), n in per.items()]

    def result(self, q, c, n, made, due, pri, runs, there, full) -> dict:
        """The plan as the app stores it. Short: without the times (they are in the tables), the other plants and the comparisons."""
        x, city = self.products[q], self.city[c][0]

        def row(p: Plant, units, end, S=None):
            L, trucks = self.lane[p.id, c], math.ceil(units / 9000)
            cost, fr, ld = round(units * self.unit[p.id, q], 2), trucks * L["truck"], trucks * L["load"]
            loss = round(cost * p.rej / (1 - p.rej), 2)
            out = {"plant_id": p.id, "plant": p.name, "units": units, "trucks": trucks, "truck_fill": units / (trucks * 9000), "manufacturing": cost, "quality_loss": loss, "freight": fr, "handling": ld, "setup": 15000.0, "changeover": 0.0, "overtime": 0.0,
                   "landed": round(cost + loss + fr + ld + 15000, 2), "production_days": 1 + len({k["a"].date() for k in S or ()}), "ready_date": str(end), "delivery_date": str(end + D(L["days"])), "transit_days": L["days"], "capacity_share": .3, "expected_rejects": units * p.rej}
            if S and full:
                out |= {"schedule": [{"line_id": k["line"].id, "line": k["line"].name, "shift_id": k["shift"], "start": k["a"].isoformat(), "end": k["b"].isoformat(), "kind": k["kind"], "units": k["units"], "overtime": False} for k in S], "changeover_minutes": 30, "overtime_hours": 0, "overtime_priced": True, "uses_incoming": False,
                        "gross_units": units, "starts_at": S[0]["a"].isoformat(), "ends_at": S[-1]["b"].isoformat(), "recipe": {"id": x["recipe"], "version": "v1"}, "material_use": [[a, str(d), k] for a, d, k in self.used(q, S)]}
            return out

        def plan(rows):
            tot = {k: round(sum(y[k] for y in rows), 2) for k in ("manufacturing", "quality_loss", "freight", "handling", "setup", "changeover", "overtime", "landed")}
            rev, units = round(n * x["price"], 2), sum(y["units"] for y in rows)
            return {"rows": rows, **tot, "logistics": tot["freight"] + tot["handling"], "landed_per_unit": tot["landed"] / units, "units": units, "delivery_date": max(y["delivery_date"] for y in rows), "plants_used": len(rows), "expected_acceptance": .985, "revenue": rev, "contribution": round(rev - tot["landed"], 2), "contribution_pct": (rev - tot["landed"]) / rev}
        by = {p.id: p for p in self.plants}
        P = plan([row(by[i], v[1], v[2], v[0]) for i, v in runs.items()])
        out = {"dataset": {"id": self.ds, "name": f"Scale test ({self.z.orders:,} orders)", "data_type": "simulated"}, "product": {"id": q, "name": x["name"]}, "destination": {"id": c, "name": city},
               "request": {"quantity": n, "start_date": str(made), "due_date": str(due), "priority": pri, "safety_days": 0, "objective": "landed", "objective_label": "Lowest total landed cost", "min_batch_units": None, "min_acceptance_pct": None, "history_from": str(made - D(90)), "history_to": str(made - D(1)), "units_per_truck": 9000},
               "capacity_basis": "order_book", "excluded": [], "status": "optimal", "plan": P, "options": [], "comparisons": [], "transport_effect": None, "reasons": [f"{P['rows'][0]['plant']} delivers for ₹{P['landed']:,.0f}, the lowest cost of all plants that can make it."], "risks": [], "assumptions": ["Plants run Monday-Saturday."],
               "freshness": {"state": "current", "text": "Simulated records."}, "checks": [], "solver": {"status": "optimal", "text": "The cheapest plan is proven: no other split of the order costs less."}, "feasibility": {"status": "verified", "label": "Verified feasible", "text": "Simulated.", "not_checked": [], "conditions": []},
               "confidence": {"level": "medium", "issues": ["The underlying data is simulated."]}, "plan_key": f"{self.r.getrandbits(64):016x}"}
        if full:
            for p in dict.fromkeys(y.plant.id for y in self.by_product[q]):
                p, L = by[p], self.lane[p, c]
                one = plan([row(p, n, there - D(L["days"]))])
                out["options"].append({"plant_id": p.id, "plant": p.name, "available_units": n * 4, "booked_units": n, "can_do_alone": True, "distance_km": L["km"], "road_km": L["km"], "lane_class": "simulated", "lane_source": "Scale test", "transit_days": L["days"], "acceptance": 1 - p.rej, "on_time": 1 - p.late, "unit_cost": self.unit[p.id, q], "history_days": 77, "holding": None, "plan": one})
            out["options"].sort(key=lambda o: o["plan"]["landed"])
            out["comparisons"] = [{"key": k, "label": l, "kind": kind, "feasible": True, "same_as_plan": True, "landed": P["landed"], "difference": 0.0, "delivery_date": P["delivery_date"], "expected_acceptance": .985, "split": {y["plant"]: y["units"] for y in P["rows"]}} for k, l, kind in (("fastest", "Earliest delivery", "objective"), ("quality", "Fewest expected rejects", "objective"), ("no_freight", "Ignoring transport (cheapest to make)", "baseline"))]
            out["checks"] = [{"key": k, "label": k.capitalize(), "status": "verified", "text": "Checked against the simulated set-up of the plant."} for k in ("eligible", "lines", "shifts", "calendar", "people", "materials", "prices", "freight", "records")]
        return out

    def from_inbox(self, oid: int, t: datetime, who: str, res: dict):
        """The order came in as a message and was planned by the automation."""
        s, box = self.s, self.s.ids["order_inbox"] + 1
        ev = s.add(m.AutomationEvent, type="order.received", dedupe_key=f"order:{box}", dataset_id=self.ds, payload={"inbox_id": box}, actor=who, created_at=t - D(seconds=30), processed_at=t - D(seconds=25))
        rid = self.run("order_processing", "event", "A new order arrived", f"event:{ev}:order_processing", t - D(seconds=20), {"inbox_id": box}, {"order_id": oid, "order_status": "recommended"}, who, 15)
        s.add(m.OrderInbox, source=("form", "file", "api")[oid % 3], reference=f"REF-{box:06d}", dedupe_key=f"scale:{box}", dataset_id=self.ds, raw={"quantity": res["request"]["quantity"], "product": res["product"]["name"], "city": res["destination"]["name"], "run": rid}, status="recommended", issues=[], order_id=oid, created_by=who, created_at=t - D(seconds=30))

    # ---------------- stock, other decisions, automation ----------------
    def stock_of_materials(self):
        """Enough for everything that is reserved. Some materials are below their order point, as in real life."""
        r, s = self.r, self.s
        for p in self.plants:
            for mat in sorted({a for q in p.products for a, _ in self.products[q]["items"]}):
                safe, booked = r.randrange(500, 3_000, 100), self.need[p.id, mat]
                total = math.ceil(booked * 1.3 + safe + r.uniform(8_000, 60_000))
                s.add(m.MaterialPolicy, material_id=mat, plant_id=p.id, safety_stock=safe, reorder_point=safe + r.randrange(8_000, 30_000, 500))
                lot = lambda n, **k: s.add(m.MaterialLot, **{"dataset_id": self.ds, "material_id": mat, "plant_id": p.id, "batch": f"B{s.ids['material_lots'] + 1:05d}", "quantity": n, "counted_on": self.counted, "location": f"R{r.randint(1, 40)}", **k})
                lot(total // 2, expires_on=self.today + D(r.randint(120, 400))); lot(total - total // 2)
                if r.random() < .15:
                    lot(r.randrange(200, 3_000, 100), status="quarantine")
                if r.random() < .1:
                    lot(r.randrange(200, 2_000, 100), expires_on=self.today - D(r.randint(1, 60)))
                for k in range(1, 9):                                       # earlier counts, replaced by the newest
                    lot(r.randrange(5_000, 80_000, 100), counted_on=self.counted - D(30 * k), active=False)
                for _ in range(r.randint(0, 3)):
                    s.add(m.MaterialIncoming, dataset_id=self.ds, material_id=mat, plant_id=p.id, quantity=r.randrange(4_000, 30_000, 500), due_on=self.today + D(r.randint(2, 40)), confirmed=r.random() < .7, reference=f"PUR-{r.randint(10000, 99999)}")

    def other_decisions(self):
        r, s = self.r, self.s
        for i, (y, mo) in enumerate(list(self.upload)[1:]):
            for k in range(5):
                mat, d, old = r.choice(list(self.materials.values())), min(date(y, mo, 1) + D(4 * k), self.today - D(1)), i < len(self.upload) - 4
                st, v = r.choice(("completed", "completed", "rejected", "cancelled") if old else ("proposed", "approved", "in_progress")), round(r.uniform(50_000, 900_000), 2)
                did = s.add(m.Decision, title=f"Buy more {mat['name']} from the cheaper supplier ({d:%b %Y}, {k + 1})", category="procurement", dataset_id=self.ds, status=st, owner=f"Buyer {r.randint(1, 5)}", due_date=d + D(60), expected_saving=v, actual_saving=round(v * r.uniform(.5, 1.2), 2) if st == "completed" else None, created_at=self.at(d),
                            evidence={"problem": "The same material costs more from another supplier.", "evidence": ["Simulated prices."], "action": f"Move part of {mat['name']}."}, history=[{"at": str(d), "status": "proposed", "by": "Demand and stock watch", "reason": "Simulated"}])
                if st in ("completed", "in_progress"):
                    s.add(m.DecisionOutcome, decision_id=did, started_on=d + D(5), completed_on=min(d + D(50), self.today - D(1)) if st == "completed" else None, updated_at=self.at(min(d + D(50), self.today - D(1))))

    def run(self, key, trigger, note, dedupe, t, input_, result, who, seconds, failed=False) -> int:
        s, wf = self.s, automation.workflows()[key]
        said = "Finished as planned (simulated)." if not failed else None
        rid = s.add(m.AutomationRun, automation=key, trigger=trigger, trigger_note=note, dedupe_key=dedupe, status="failed" if failed else "succeeded", dataset_id=self.ds, input=input_, config=wf.defaults(), headline=said, error="Simulated failure." if failed else None, created_by=who, worker="w-scale", queued_at=t, started_at=t, heartbeat_at=t, finished_at=t + D(seconds=seconds),
                    result=None if failed else {"headline": said, "findings": [], "numbers": [], "attention": [], "limits": [], "ai": {"status": "off", "comments": []}, **result})
        for i, st in enumerate(wf.steps):
            bad = failed and i == len(wf.steps) - 1
            s.add(m.AutomationStep, run_id=rid, seq=i, key=st.key, label=st.label, actor=st.actor, kind=st.kind, depends_on=[*st.deps, *st.after], status="failed" if bad else "ok", attempts=1, duration_ms=700, summary=said, error="Simulated failure." if bad else None, output=None if bad else {"summary": said}, started_at=t, finished_at=t + D(seconds=seconds))
        s.add(m.AuditLog, ts=t + D(seconds=seconds), action="automation_finished", detail={"automation": key, "run_id": rid, "status": "failed" if failed else "succeeded", "trigger": trigger}, actor=who)
        return rid

    def automations(self):
        s, W = self.s, automation.workflows().values()
        for i in range(self.z.run_days, 0, -1):
            a = self.t0 - D(i); b = a + D(1)
            for wf in W:
                t = automation.next_slot(wf.schedule, a) if wf.scheduled else None
                if t and t < b:
                    self.run(wf.key, "schedule", f"Planned for {t:%d %b %Y}", f"schedule:{wf.key}:{t:%Y-%m-%dT%H:%M}", t, {}, {}, "schedule", 20, self.r.random() < .02)
            s.flush(BATCH)

    def settings(self):
        s = self.s
        s.add(m.Setting, key="order_book_complete", value={str(self.ds): True}); s.add(m.Setting, key="changeover_default", value={"minutes": 30})
        s.add(m.CapacityLock, dataset_id=self.ds, turns=1)


def counts(conn) -> dict[str, int]:
    return {t.name: conn.scalar(select(func.count()).select_from(t)) for t in sorted(Base.metadata.tables.values(), key=lambda t: t.name)}


def generate(url: str, size: str | Size, seed: int = 1, today: date | None = None, full: bool = False) -> dict:
    """Fill an empty database. Nothing is kept if it stops half way."""
    u, began = make_url(url), time.perf_counter()
    if u.drivername in ("postgres", "postgresql"):
        u = u.set(drivername="postgresql+psycopg2")
    e = create_engine(u)
    try:
        with e.connect() as c:
            q = c.dialect.identifier_preparer.quote
            for t in inspect(c).get_table_names():
                if t != "alembic_version" and c.execute(text(f"SELECT 1 FROM {q(t)} LIMIT 1")).first():
                    raise NotEmpty(f"Refused: {u.render_as_string(True)} is not empty (table {t} has rows). Give the name of a new, empty database.")
        made = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, capture_output=True, text=True, env={**os.environ, "DATABASE_URL": u.render_as_string(False)})
        if made.returncode:
            raise SystemExit(f"The tables could not be made:\n{made.stderr[-3000:]}")
        with e.begin() as c:
            z = SIZES[size] if isinstance(size, str) else size
            Company(c, z, seed, today or bizcal.today(), full).build()
            if e.dialect.name == "postgresql":                              # the rows brought their own numbers; the counters have to follow
                for t in Base.metadata.sorted_tables:
                    if "id" in t.c:
                        c.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), (SELECT coalesce(max(id), 1) FROM {t.name}), (SELECT count(*) > 0 FROM {t.name}))"))
        with e.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text("ANALYZE"))
            n = counts(c)
            size_b = c.scalar(text("SELECT pg_database_size(current_database())")) if e.dialect.name == "postgresql" else c.scalar(text("PRAGMA page_count")) * c.scalar(text("PRAGMA page_size"))
            by = dict(c.execute(select(m.CustomerOrder.status, func.count()).group_by(m.CustomerOrder.status).order_by(m.CustomerOrder.status)).all())
        return {"database": u.database if e.dialect.name == "sqlite" else u.render_as_string(True), "seed": seed, "today": str(today or bizcal.today()), "customer_orders": n["customer_orders"], "orders_by_status": by, "total_records": sum(n.values()), "tables": n, "seconds": round(time.perf_counter() - began, 1), "database_mb": round(size_b / 1e6, 1)}
    finally:
        e.dispose()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", required=True, help="an EMPTY SQLite or PostgreSQL database")
    p.add_argument("--size", choices=SIZES, default="10k"); p.add_argument("--orders", type=int, help="another number of orders for this size")
    p.add_argument("--seed", type=int, default=1); p.add_argument("--today", type=date.fromisoformat, help="the day the data ends (default: today)")
    p.add_argument("--full-results", action="store_true", help="store the whole plan of finished orders too (much larger)"); p.add_argument("--json", type=Path, help="also write the counts to this file")
    a = p.parse_args()
    z = SIZES[a.size]
    if a.orders:
        z = replace(z, orders=a.orders, open=min(z.open, a.orders // 5))
    x = generate(a.url, z, a.seed, a.today, a.full_results)
    print(f"{x['database']}: {x['customer_orders']:,} customer orders ({', '.join(f'{v:,} {k}' for k, v in x['orders_by_status'].items())}); {x['total_records']:,} records in total; {x['database_mb']:,} MB; {x['seconds']} s\n\n| Table | Rows |\n|---|---|")
    print("\n".join(f"| {k} | {v:,} |" for k, v in x["tables"].items() if v))
    if a.json:
        a.json.write_text(json.dumps(x, indent=1))


if __name__ == "__main__":
    main()
