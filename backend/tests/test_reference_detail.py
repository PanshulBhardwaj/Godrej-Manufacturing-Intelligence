"""600 orders at plants with lines, shifts, breaks, stops, closed days, people and material, checked against a second calculation.

The reference below knows nothing of the planner. It builds every minute of the calendar as arrays, decides minute by minute which lines can run,
adds up the material day by day, and then tries every combination of truck numbers for the cheapest split. DETAIL_CASES=5000 runs more."""
import math
import os
import random
from datetime import date, datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import delete, update

from app import models as m
from app.database import SessionLocal
from app.services import allocation as al

from .small import MON, D, Small, freeze
from .test_reference import cheapest

CASES, WORLDS, DAYS = int(os.environ.get("DETAIL_CASES", 600)), 12, 22
ZERO = datetime.combine(MON - D(1), datetime.min.time())
SHIFTS = [("06:00", "14:00", "10:00-10:30"), ("14:00", "22:00", "18:00-18:20"), ("22:00", "06:00", "02:00-02:30"), ("08:00", "17:00", "13:00-14:00"), ("09:30", "13:15", None)]


@pytest.fixture(scope="module")
def world(client):
    s = Small(); yield s; s.remove()


def minute(d: date, hhmm: str) -> int:
    return (d - ZERO.date()).days * 1440 + int(hhmm[:2]) * 60 + int(hhmm[3:])


def open_minutes(shifts, closed, extra) -> np.ndarray:
    a = np.zeros((DAYS + 3) * 1440, bool)
    for start, end, br, days in shifts:
        for i in range(DAYS + 1):
            d = ZERO.date() + D(i)
            if (d.strftime("%a") not in days and d not in extra) or d in closed:
                continue
            s, e = minute(d, start), minute(d, end)
            e += 1440 if e <= s else 0
            a[s:e] = True
            if br:
                p, q = br.split("-"); p, q = minute(d, p), minute(d, q)
                if p < s:
                    p, q = p + 1440, q + 1440
                a[p:q] = False
    for d in closed:                                       # a closed day also cuts off nothing of the night shift that began the day before
        pass
    return a


def test_six_hundred_detailed_orders_against_an_independent_calculation(world, monkeypatch):
    rnd, seen = random.Random(2028), {k: 0 for k in ("plan", "split", "infeasible", "people", "material", "stops", "night", "two lines", "daily limit", "mid-shift")}
    A = (world.a, world.b)
    with SessionLocal() as db:
        for w in range(WORLDS):
            unit, rej, daily = {p: rnd.uniform(8, 60) for p in A}, {p: rnd.choice([0, .01, .05, .12]) for p in A}, {p: rnd.choice([1500, 6000, 400_000]) for p in A}
            for p in A:
                db.execute(update(m.ProductionRecord).where(m.ProductionRecord.dataset_id == world.ds, m.ProductionRecord.plant_id == p).values(total_cost=round(2000 * unit[p], 2), rejected_qty=round(2000 * rej[p])))
                db.execute(update(m.PlantProduct).where(m.PlantProduct.plant_id == p).values(daily_capacity_units=daily[p])); db.execute(update(m.Plant).where(m.Plant.id == p).values(registered_capacity_units_per_day=daily[p]))
                unit[p] = round(2000 * unit[p], 2) / 2000
                rej[p] = round(2000 * rej[p]) / 2000
            db.commit()
            for case in range(CASES // WORLDS):
                now = datetime.combine(MON + D(rnd.randint(0, 2)), datetime.min.time()) + D(minutes=rnd.choice([0, 300, 615, 740, 1111, 1390]))
                freeze(monkeypatch, now)
                T, t0 = now.date(), int((now - ZERO).total_seconds() // 60)
                due = T + D(rnd.choice([2, 4, 7, 12]))
                cap, F, last = {}, {}, due - D(1)
                for p in A:
                    acc, days = 1 - rej[p], rnd.choice(["Mon Tue Wed Thu Fri Sat", "Mon Tue Wed Thu Fri", "Mon Tue Wed Thu Fri Sat Sun"])
                    pick = sorted(rnd.sample([0, 1, 2], rnd.randint(1, 3))) if rnd.random() < .8 else [rnd.choice([3, 4])]
                    shifts = [(*SHIFTS[i], days) for i in pick]
                    closed = {T + D(rnd.randint(0, 5))} if rnd.random() < .3 else set()
                    extra = {T + D(rnd.randint(0, 5))} - closed if rnd.random() < .2 else set()
                    n, rates = rnd.randint(1, 3), []
                    ids = []
                    for i in range(n):
                        l = m.ProductionLine(plant_id=p, code=f"L{i}", name=f"L{i}"); db.add(l); db.flush(); ids.append(l.id)
                        r, eff = rnd.randint(20, 900), rnd.choice([100, 85]); rates.append(r * eff / 100 / 60)
                        db.add(m.LineProduct(line_id=l.id, product_id=world.p1, units_per_hour=r, efficiency_pct=eff, can_pause=True))
                    for i, (a, b, br, dd) in enumerate(shifts):
                        db.add(m.WorkShift(plant_id=p, name=f"S{i}", start=a, end=b, breaks=br, weekdays=dd, rate_pct=100, overtime=False))
                    for d in closed:
                        db.add(m.CalendarDay(plant_id=p, date_from=d, date_to=d, kind="closed"))
                    for d in extra:
                        db.add(m.CalendarDay(plant_id=p, date_from=d, date_to=d, kind="open"))
                    op = open_minutes(shifts, closed, extra)
                    lines = np.stack([op.copy() for _ in range(n)])
                    for i in range(n):
                        if rnd.random() < .35:
                            s = t0 + rnd.randint(0, 4000); e = s + rnd.randint(60, 3000); lines[i, s:e] = False; seen["stops"] += 1
                            db.add(m.LineStop(line_id=ids[i], starts_at=ZERO + D(minutes=s), ends_at=ZERO + D(minutes=e)))
                    if rnd.random() < .5:                  # each running line needs `crew` people
                        crew, people = rnd.randint(2, 5), rnd.randint(1, 14); seen["people"] += 1
                        db.add(m.StaffGroup(plant_id=p, skill="Op", people=people, absent=0)); need = m.LabourNeed(product_id=world.p1, line_id=None, skill="Op", people=crew)
                        for i in ids:
                            db.add(m.LabourNeed(product_id=world.p1, line_id=i, skill="Op", people=crew))
                        assert need is not None
                        k = people // crew
                        order = np.argsort([-r for r in rates], kind="stable")
                        run = np.cumsum(lines[order], axis=0)
                        lines[order] = lines[order] & (run <= k)
                    speed = (lines * np.array(rates)[:, None]).sum(axis=0); speed[:t0] = 0
                    per_day = speed[: (len(speed) // 1440) * 1440].reshape(-1, 1440).sum(axis=1)
                    stock = None
                    if rnd.random() < .5:
                        seen["material"] += 1
                        mat = m.Material(code=f"X{p}", name=f"X{p}", unit="kg"); db.add(mat); db.flush()
                        rc = m.Recipe(product_id=world.p1, plant_id=p, version="1", output_quantity=100, output_is="made", status="approved"); db.add(rc); db.flush()
                        db.add(m.RecipeItem(recipe_id=rc.id, material_id=mat.id, quantity=50, unit="kg", loss_pct=20))        # 0.625 kg a unit
                        have, late, on = rnd.randint(0, 9000), rnd.randint(0, 9000), T + D(rnd.randint(0, 6)); safe = rnd.choice([0, 500])
                        db.add(m.MaterialLot(dataset_id=world.ds, material_id=mat.id, plant_id=p, quantity=have, counted_on=T - D(1), status="released", batch=""))
                        db.add(m.MaterialIncoming(dataset_id=world.ds, material_id=mat.id, plant_id=p, quantity=late, due_on=on, confirmed=True))
                        if safe:
                            db.add(m.MaterialPolicy(material_id=mat.id, plant_id=p, safety_stock=safe))
                        stock = (max(0, have - safe), late, on)
                    made = 0.0
                    for i in range((last - ZERO.date()).days + 1):
                        d = ZERO.date() + D(i); made += per_day[i]
                        if stock:
                            made = min(made, (stock[0] + (stock[1] if d > stock[2] else 0)) / .625)
                    # the plant's daily limit, as a share of a normal day. The hours of a shift belong to the day it starts
                    normal = sum(((minute(MON, b) - minute(MON, a)) % 1440 or 1440) - (0 if not br else (minute(MON, br[6:]) - minute(MON, br[:5]))) for a, b, br, _ in shifts)
                    share = 0.0
                    for i in range((last - T).days + 1):
                        d = T + D(i); one = open_minutes(shifts, closed | {ZERO.date() + D(j) for j in range(DAYS + 1) if ZERO.date() + D(j) != d}, extra); one[:t0] = False
                        share += min(1.0, one.sum() / normal)
                    by_day = daily[p] * acc * share
                    cap[p] = max(0, math.floor(min(made * acc, by_day) + 1e-6)) if last >= T else 0
                    seen["daily limit"] += by_day < made * acc; seen["night"] += 2 in pick; seen["two lines"] += n > 1; seen["mid-shift"] += bool(op[t0])
                    F[p] = {"unit": unit[p], "acc": acc, "truck": 1000.0, "transit": 1}
                db.commit()
                total = sum(cap.values())
                qty = max(1, int(rnd.choice([rnd.uniform(.1, 1) * total, max(cap.values()) * rnd.uniform(.8, 1.2), total * 1.1 + 5])))
                upt = max(1, math.ceil(qty / rnd.uniform(.5, 6)))
                db.get(m.ProductEconomics, world.p1).units_per_truck = upt; db.commit()
                r = al.allocate(db, {"dataset_id": world.ds, "product_id": world.p1, "destination_id": world.city, "quantity": qty, "start_date": T, "due_date": due})
                got = {o["plant_id"]: o["available_units"] for o in r["options"]}
                for p in A:
                    assert abs(got.get(p, 0) - cap[p]) <= 1, (w, case, "free units", p, got.get(p), cap[p])
                if qty > sum(got.values()):
                    assert r["status"] == "infeasible", (w, case); seen["infeasible"] += 1
                else:
                    best = cheapest(F, {p: got.get(p, 0) for p in A}, qty, upt, 0)
                    assert r["plan"], (w, case, r.get("message"))
                    assert r["plan"]["landed"] == pytest.approx(best, abs=max(2.0, best * 1e-6)), (w, case, "cost")
                    assert sum(x["units"] for x in r["plan"]["rows"]) == qty and all(str(x["delivery_date"])[:10] <= str(due) for x in r["plan"]["rows"])
                    seen["plan"] += 1; seen["split"] += len(r["plan"]["rows"]) > 1
                db.rollback(); clear(db)
    assert seen["plan"] > CASES * .5 and all(v > CASES * .02 for v in seen.values()), seen


def clear(db):
    for t in (m.LabourNeed, m.StaffGroup, m.RecipeItem, m.Recipe, m.MaterialIncoming, m.MaterialLot, m.MaterialPolicy, m.Material, m.CalendarDay, m.LineStop, m.WorkShift, m.LineProduct, m.ProductionLine):
        db.execute(delete(t))
    db.commit()
