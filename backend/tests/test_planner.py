"""The detailed planner: units, shifts, breaks, calendars, stops, changeovers, people and materials.

The cases are worked out by hand. The random part at the end replays the finished schedules minute by minute with code that shares nothing
with the planner, so a mistake in it cannot hide."""
import math
import random
from collections import defaultdict
from datetime import date, datetime, timedelta

import pytest

from app.models import CalendarDay, Changeover, LabourNeed, LineProduct, LineStop, Material, ProductionLine, Recipe, RecipeItem, ScheduleSlot, StaffGroup, WorkShift
from app.services import planner as pl
from app.services import units

MON = date(2028, 1, 3)
D, A, B, C = timedelta, 1, 2, 3
at = lambda day, h, m=0: datetime(2028, 1, 3 + day, h, m)


def world(shifts=(("06:00", "14:00", None),), rate=60.0, products=(A,), lines=1, now=datetime(2028, 1, 1), days="Mon Tue Wed Thu Fri Sat", batch=None, pause=True):
    R = pl.Resources(now=now)
    for i in range(1, lines + 1):
        R.lines[i] = ProductionLine(id=i, plant_id=1, code=f"L{i}", name=f"Line {i}")
        for p in products:
            R.makes[i][p] = LineProduct(line_id=i, product_id=p, units_per_hour=rate, efficiency_pct=100, batch_units=batch, can_pause=pause)
    for i, (a, b, br) in enumerate(shifts, 1):
        R.shifts[1].append(WorkShift(id=i, plant_id=1, name=f"S{i}", start=a, end=b, breaks=br, weekdays=days, rate_pct=100, overtime=False))
    return R


def plan(R, product=A, start=MON, acc=1.0, **k):
    return pl.PlantPlan(R, 1, product, start, acc, **k)


def slot(R, line, a, b, product, order=99, kind="make", shift=1):
    R.slots[line].append(ScheduleSlot(order_id=order, line_id=line, product_id=product, shift_id=shift, starts_at=a, ends_at=b, kind=kind, units=0)); R.slots[line].sort(key=lambda s: s.starts_at)


# ---------------- units ----------------
def test_units_convert_only_within_one_kind():
    assert units.convert(1500, "g", "kg") == pytest.approx(1.5) and units.convert(2, "Litre", "ml") == pytest.approx(2000) and units.convert(3, "dozen", "pcs") == 36
    with pytest.raises(units.UnitError, match="mass"):
        units.convert(1, "kg", "l")
    with pytest.raises(units.UnitError, match="not a known unit"):
        units.convert(1, "bag", "kg")


# ---------------- time ----------------
def test_breaks_are_not_working_time():
    assert plan(world((("06:00", "14:00", "10:00-10:30"),))).most(MON) == 450


def test_a_night_shift_runs_past_midnight_and_its_break_counts_once():
    p = plan(world((("22:00", "06:00", "02:00-02:30"),)))
    assert (p.most(MON), p.most(MON + D(1))) == (120, 450 + 120)
    assert p.finish(400, MON + D(5)).end.replace(microsecond=0) == at(1, 5, 10)      # 4 h before the break, 160 units after 02:30


def test_the_first_day_starts_now_and_not_at_midnight():
    R = world(now=at(0, 11, 0))
    assert plan(R).most(MON) == 180 and plan(world(now=at(0, 15, 0))).most(MON) == 0


def test_sunday_and_closed_days_give_nothing_unless_opened():
    R = world(); sunday = MON + D(6)
    assert plan(R, start=sunday).most(sunday) == 0
    R.days = [CalendarDay(plant_id=1, date_from=sunday, date_to=sunday, kind="open")]
    assert plan(R.copy(), start=sunday).most(sunday) == 480
    R.days = [CalendarDay(plant_id=None, date_from=MON, date_to=MON + D(1), kind="closed")]
    assert plan(R.copy()).most(MON + D(2)) == 480
    R.days = [CalendarDay(plant_id=2, date_from=MON, date_to=MON, kind="closed")]      # another plant
    assert plan(R.copy()).most(MON) == 480


def test_a_part_day_closure_takes_only_its_hours():
    R = world(); R.days = [CalendarDay(plant_id=1, date_from=MON, date_to=MON, kind="closed", start="12:00", end="20:00")]
    assert plan(R).most(MON) == 360


def test_shift_dates_and_weekdays_are_respected():
    R = world(days="Mon Wed"); assert plan(R).most(MON + D(2)) == 960
    R = world(); R.shifts[1][0].valid_from = MON + D(1); R.shifts[1][0].valid_to = MON + D(1)
    assert plan(R).most(MON + D(5)) == 480


def test_overlapping_shifts_do_not_count_a_minute_twice():
    assert plan(world((("06:00", "14:00", None), ("12:00", "20:00", None)))).most(MON) == 14 * 60


def test_overtime_is_used_only_when_allowed_and_is_priced():
    R = world(); R.shifts[1].append(WorkShift(id=9, plant_id=1, name="OT", start="14:00", end="16:00", weekdays="Mon", rate_pct=100, overtime=True, extra_cost_hour=500))
    assert plan(R).most(MON) == 480
    r = plan(R, overtime=True).finish(540, MON)
    assert r.overtime_hours == pytest.approx(1, abs=1e-4) and r.overtime_cost == pytest.approx(500, abs=.1)
    R.shifts[1][1].extra_cost_hour = None
    assert plan(R.copy(), overtime=True).finish(540, MON).overtime_cost is None      # not free: unknown


def test_maintenance_stops_only_its_own_line():
    R = world(lines=2); R.stops[1] = [(at(0, 8), at(0, 12))]
    assert plan(R).most(MON) == 240 + 480


# ---------------- existing work and changeovers ----------------
def test_new_work_goes_around_approved_work_with_both_changeovers():
    R = world(products=(A, B))
    R.changes = [Changeover(from_product_id=A, to_product_id=B, minutes=60, cost=1000), Changeover(from_product_id=B, to_product_id=A, minutes=30, cost=400)]
    slot(R, 1, at(0, 10), at(0, 12), B)
    p = plan(R)                                    # 06-10 less 30 (not known what ran before) less 60 (A to B); 12-14 less 30 (B to A)
    assert p.most(MON) == 150 + 90
    makes = [s for s in p.run(at(1, 0)).slots if s.kind == "make"]
    assert [(s.start, s.end.replace(microsecond=0)) for s in makes] == [(at(0, 6, 30), at(0, 9)), (at(0, 12, 30), at(0, 14))]


def test_the_same_product_needs_no_changeover_and_directions_differ():
    R = world(products=(A, B)); R.changes = [Changeover(from_product_id=A, to_product_id=B, minutes=60, cost=0), Changeover(from_product_id=B, to_product_id=A, minutes=10, cost=0)]
    slot(R, 1, at(0, 6), at(0, 10), A)
    assert plan(R).most(MON) == 240 and plan(R, B).most(MON) == 180
    assert pl.change(R, 1, B, A)[0] == 10 and pl.change(R, 1, A, B)[0] == 60


def test_the_most_exact_changeover_wins_and_a_missing_one_is_reported():
    R = world(products=(A, B)); R.changes = [Changeover(minutes=45, cost=0), Changeover(line_id=1, from_product_id=A, to_product_id=B, minutes=15, cost=0)]
    assert pl.change(R, 1, A, B) == (15, 0, True) and pl.change(R, 1, B, A) == (45, 0, True)
    R.changes = []
    assert pl.change(R, 1, A, B) == (0.0, 0.0, False)
    assert pl.change(world(), 1, None, A) == (0.0, 0.0, True)       # a line with one product


def test_a_product_not_listed_for_any_line_cannot_be_made():
    p = plan(world(), product=B)
    assert not p.detailed and p.lines_only_elsewhere


def test_whole_batches_only_and_a_batch_that_may_not_pause():
    assert plan(world(batch=100)).most(MON) == 400
    R = world(rate=30, batch=100, pause=False)      # 240 units of work a day, so two batches of 200 min
    assert plan(R).most(MON) == 200 and plan(R).most(MON + D(1)) == 400


# ---------------- people ----------------
def test_people_are_shared_by_the_lines_of_a_shift():
    R = world(lines=2); R.needs[A] = [LabourNeed(product_id=A, skill="Operator", people=5)]
    R.staff[1] = [StaffGroup(plant_id=1, skill="Operator", people=9, absent=0)]
    p = plan(R)
    assert p.staff_known() and p.most(MON) == 480 and p.limits(MON) == {"time": 960, "people": 480, "material": 960, "all": 480}
    R.staff[1][0].people = 12; R.staff[1][0].absent = 2
    assert plan(R.copy()).most(MON) == 960
    R.staff[1][0].absent = 8
    assert plan(R.copy()).most(MON) == 0


def test_people_busy_on_approved_work_are_not_free():
    R = world(lines=2, products=(A, B)); R.changes = [Changeover(minutes=0, cost=0)]
    R.needs[A] = [LabourNeed(product_id=A, skill="Operator", people=5)]; R.needs[B] = [LabourNeed(product_id=B, skill="Operator", people=6)]
    R.staff[1] = [StaffGroup(plant_id=1, skill="Operator", people=10, absent=0)]
    slot(R, 1, at(0, 6), at(0, 10), B)
    assert plan(R).most(MON) == 480                # one crew from 10:00 to 14:00 on both lines, none before
    R.staff[1][0].people = 11
    assert plan(R.copy()).most(MON) == 240 + 480


def test_missing_people_data_is_not_a_limit_but_is_not_called_known():
    p = plan(world())
    assert not p.staff_known() and p.most(MON) == 480


# ---------------- materials ----------------
def stock(R, m, q, expires=date.max, usable=date.min, incoming=False):
    R.lots[(1, m)].append((expires, usable, q, incoming))


def recipe(R, product, items, out=1.0, output_is="made", rid=1, material=None, **k):
    R.recipes.append(Recipe(id=rid, product_id=product, material_id=material, version=f"v{rid}", output_quantity=out, output_is=output_is, status="approved", **k))
    for m, q, u, loss in items:
        R.materials.setdefault(m, Material(id=m, code=f"M{m}", name=f"Material {m}", unit="kg"))
        R.items[rid].append(RecipeItem(recipe_id=rid, material_id=m, quantity=q, unit=u, loss_pct=loss))


def test_the_scarcest_material_limits_the_plan():
    R = world(); recipe(R, A, [(1, 500, "g", 0), (2, 1, "kg", 20)]); stock(R, 1, 100); stock(R, 2, 200)
    p = plan(R)
    assert p.need == pytest.approx({1: .5, 2: 1.25}) and p.most(MON) == 160      # 200 / 1.25


def test_rejected_units_use_material_too():
    R = world(); recipe(R, A, [(1, 1, "kg", 0)]); stock(R, 1, 100)
    assert plan(R, acc=.9).most(MON) == 90
    R = world(); recipe(R, A, [(1, 1, "kg", 0)], output_is="good"); stock(R, 1, 100)
    assert plan(R, acc=.9).most(MON) == 100        # the recipe already includes the rejects, so they are not added twice


def test_incoming_material_counts_from_the_day_after_it_arrives():
    R = world(); recipe(R, A, [(1, 1, "kg", 0)]); stock(R, 1, 100); stock(R, 1, 1000, usable=MON + D(2), incoming=True)
    p = plan(R)
    assert (p.most(MON), p.most(MON + D(1)), p.most(MON + D(2))) == (100, 100, 580)
    r = p.finish(101, MON + D(5))
    assert r.end.date() == MON + D(2) and r.incoming


def test_expired_reserved_and_safety_stock_are_not_used():
    R = world(); recipe(R, A, [(1, 1, "kg", 0)]); stock(R, 1, 100, expires=MON); stock(R, 1, 300)
    assert plan(R).most(MON) == 300
    R.reserved[(1, 1)] = [(MON + D(3), 120)]; R.safety[(1, 1)] = 50
    assert plan(R.copy()).most(MON) == 130


def test_stock_that_expires_first_is_used_first():
    R = world(); recipe(R, A, [(1, 1, "kg", 0)]); stock(R, 1, 480); stock(R, 1, 480, expires=MON + D(1))
    assert plan(R).most(MON + D(1)) == 960


def test_an_intermediate_is_made_from_its_own_recipe_and_a_circle_is_refused():
    R = world(); recipe(R, A, [(1, 2, "kg", 0)]); recipe(R, None, [(2, 3, "kg", 0)], out=6, rid=2, material=1); stock(R, 2, 100)
    assert plan(R).need == pytest.approx({2: 1.0}) and plan(R).most(MON) == 100
    R.items[2] = [RecipeItem(recipe_id=2, material_id=1, quantity=1, unit="kg", loss_pct=0)]
    assert "contains itself" in plan(R.copy()).recipe_error


def test_the_recipe_of_the_day_and_of_the_plant_is_used():
    R = world(); recipe(R, A, [(1, 1, "kg", 0)], valid_to=MON); recipe(R, A, [(1, 2, "kg", 0)], rid=2, valid_from=MON + D(1)); recipe(R, A, [(1, 9, "kg", 0)], rid=3, plant_id=2)
    assert plan(R).recipe.version == "v1" and plan(R, start=MON + D(1)).recipe.version == "v2"


def test_without_lines_material_still_limits_the_days():
    R = pl.Resources(now=datetime(2028, 1, 1)); recipe(R, A, [(1, 1, "kg", 0)]); stock(R, 1, 150); stock(R, 1, 1000, usable=MON + D(3), incoming=True)
    p = plan(R, daily=100.0)
    assert [p.most(MON + D(i)) for i in range(5)] == [100, 150, 150, 250, 350]


# ---------------- many random plants, replayed minute by minute ----------------
def replay(R, p, r, upto):
    """Nothing here comes from the planner except the finished slots."""
    m0 = datetime.combine(p.start.date() - D(1), datetime.min.time())
    busy, crew, made, per_day = set(), defaultdict(lambda: defaultdict(int)), 0.0, defaultdict(float)
    ok = {}
    for s in R.shifts[1]:
        d = m0.date()
        while d <= upto:
            a = datetime.combine(d, datetime.strptime(s.start, "%H:%M").time()); b = datetime.combine(d, datetime.strptime(s.end, "%H:%M").time())
            b += D(1) if b <= a else D(0)
            if d.strftime("%a") in s.weekdays and not any(c.date_from <= d <= c.date_to for c in R.days):
                for k in range(int((b - a).total_seconds() // 60)):
                    t = a + D(minutes=k)
                    br = [x.split("-") for x in (s.breaks or "").split(";") if x]
                    if not any(x <= t.strftime("%H:%M") < y for x, y in br):
                        ok[t] = s.id
            d += D(1)
    for l, xs in R.slots.items():
        for s in xs:
            t = s.starts_at
            while t < s.ends_at:
                busy.add((l, t))
                if s.kind == "make":
                    for n in R.needs[s.product_id]:
                        crew[t][n.skill] += n.people
                t += D(minutes=1)
    for s in r.slots:
        t, first = s.start.replace(second=0, microsecond=0), True
        while t < s.end - D(milliseconds=5):
            assert (s.line, t) not in busy, ("two jobs at once", t)
            assert t in ok, ("outside a shift", t)
            assert not any(a <= t < b for a, b in R.stops[s.line]), ("during maintenance", t)
            busy.add((s.line, t))
            if s.kind == "make":
                for n in R.needs[p.product]:
                    crew[t][n.skill] += n.people
                part = (min(s.end, t + D(minutes=1)) - max(s.start, t)).total_seconds() / 60
                n = part * R.makes[s.line][p.product].units_per_hour / 60
                made += n; per_day[t.date()] += n
            t += D(minutes=1)
    have = {g.skill: g.people - g.absent for g in R.staff[1]}
    for t, c in crew.items():
        for sk, n in c.items():
            assert n <= have.get(sk, 10 ** 9), ("too few people", t)
    return made, per_day


def test_three_hundred_random_plants_hold_every_rule_minute_by_minute():
    rnd, hit = random.Random(7), defaultdict(int)
    for case in range(300):
        R = world(rnd.choice([(("06:00", "14:00", "10:00-10:30"),), (("06:00", "14:00", None), ("14:00", "22:00", "18:00-18:20")), (("22:00", "06:00", "02:00-02:30"),)]), rate=rnd.choice([30, 60, 90, 120]), products=(A, B, C), lines=rnd.randint(1, 3))
        R.changes = [Changeover(from_product_id=x, to_product_id=y, minutes=rnd.choice([0, 15, 40, 90]), cost=0) for x in (A, B, C) for y in (A, B, C) if x != y]
        if rnd.random() < .4:
            R.days = [CalendarDay(plant_id=1, date_from=MON + D(1), date_to=MON + D(rnd.choice([1, 2])), kind="closed")]
        for l in R.lines:
            if rnd.random() < .5:
                R.stops[l] = [(at(rnd.randint(0, 3), rnd.randint(0, 12)), at(4, rnd.randint(0, 12)))]
        free = pl.windows(R, 1, 1, datetime.combine(MON, datetime.min.time()), at(6, 0))
        if free and rnd.random() < .7:
            w = rnd.choice(free); half = w.start + D(minutes=int((w.end - w.start).total_seconds() // 120)); slot(R, 1, w.start, half, rnd.choice([B, C]), shift=w.shift)
        if rnd.random() < .6:
            R.needs[A] = [LabourNeed(product_id=A, skill="Operator", people=rnd.randint(1, 4))]; R.needs[B] = R.needs[C] = [LabourNeed(product_id=B, skill="Operator", people=2)]
            R.staff[1] = [StaffGroup(plant_id=1, skill="Operator", people=rnd.randint(3, 9), absent=rnd.randint(0, 1))]
        if rnd.random() < .6:
            recipe(R, A, [(1, 1, "kg", 0)]); stock(R, 1, rnd.randint(50, 900)); stock(R, 1, rnd.randint(50, 900), usable=MON + D(rnd.randint(1, 4)), incoming=True)
        R = R.copy()
        acc, last = rnd.choice([1.0, .95, .8]), MON + D(rnd.randint(1, 6))
        p = plan(R, acc=acc); top = p.most(last)
        for i in range((last - MON).days + 1):        # one pass for all days gives the same as a separate calculation for each day
            alone = plan(R.copy(), acc=acc).run(datetime.combine(MON + D(i + 1), datetime.min.time())).units
            assert p.most(MON + D(i)) == math.floor(alone * acc + 1e-6), (case, i)
        made, per_day = replay(R, p, p.run(datetime.combine(last + D(1), datetime.min.time())), last)
        assert made * acc >= top - 1 and made == pytest.approx(p.run(datetime.combine(last + D(1), datetime.min.time())).units, abs=.05), case
        if p.need:                                 # never more made up to a day than the material that was there
            tot = 0.0
            for i in range((last - MON).days + 1):
                d = MON + D(i); tot += per_day[d]
                assert tot <= sum(q for e, u, q, _ in R.lots[(1, 1)] if u <= d) + .05, case
        if top:
            q = rnd.randint(1, top); f = p.finish(q, last)
            assert f and f.units * acc >= q - .01 and (f.end - D(milliseconds=1)).date() <= last
            day = (f.end - D(milliseconds=1)).date()
            assert p.most(day) >= q and (day == MON or p.most(day - D(1)) < q), (case, "earliest day")
            assert p.finish(top + 1, last) is None
            hit["made"] += 1
        hit["none"] += not top; hit["people"] += bool(R.staff[1]); hit["material"] += bool(p.need)
    assert hit["made"] > 200 and hit["people"] > 100 and hit["material"] > 100
