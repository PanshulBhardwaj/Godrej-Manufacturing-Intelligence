"""Detailed production planning for one plant: lines, shifts, breaks, closed days, maintenance, changeovers, people and materials.

It answers two questions, minute by minute: how much of a product can this plant have ready by a moment, and when is an order finished?
Time runs forward. In every stretch of time the fastest free lines work, as long as there are people and material for them.

Rules
- Work only inside a shift, outside its breaks, closed days and planned stops. Time before now never counts.
- An approved order owns its time on a line. A new order fits in between, with the changeover before it and after it.
- A line makes only the products listed for it. People and material are shared by all lines of the plant.
- Material that arrives is usable from the next day. Released, unexpired stock only, first the stock that expires first,
  less what approved orders have reserved and the safety stock.
- Something that is not set up is never assumed: it is reported as not verified (`known`), and the plan says so.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..models import (CalendarDay, Changeover, CustomerOrder, LabourNeed, LineProduct, LineStop, Material, MaterialIncoming, MaterialLot, MaterialPolicy, MaterialReservation, Plant, ProductionLine,
                      Recipe, RecipeItem, ScheduleSlot, Setting, StaffGroup, WorkShift)
from . import bizcal, units

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MIN = timedelta(minutes=1)


def clock(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def span(d: date, a: str, b: str) -> tuple[datetime, datetime]:
    """From a to b on day d. An end that is not later than the start is on the next day."""
    s, e = datetime.combine(d, clock(a)), datetime.combine(d, clock(b))
    return s, e + timedelta(days=1) if e <= s else e


def cut(parts: list[tuple], holes: list[tuple]) -> list[tuple]:
    """Take (start, end) holes out of (start, end) parts."""
    for a, b in holes:
        out = []
        for s, e in parts:
            if b <= s or a >= e:
                out.append((s, e)); continue
            if s < a:
                out.append((s, a))
            if b < e:
                out.append((b, e))
        parts = out
    return parts


@dataclass
class Window:
    start: datetime
    end: datetime
    rate: float
    shift: int
    overtime: bool = False


@dataclass
class Resources:
    """Everything that is set up, for all plants, as plain rows. A scenario works on a changed copy."""
    now: datetime
    lines: dict = field(default_factory=dict)          # id -> ProductionLine
    makes: dict = field(default_factory=lambda: defaultdict(dict))      # line -> product -> LineProduct
    shifts: dict = field(default_factory=lambda: defaultdict(list))     # plant -> shifts
    days: list = field(default_factory=list)
    stops: dict = field(default_factory=lambda: defaultdict(list))
    changes: list = field(default_factory=list)
    change_default: float | None = None
    slots: dict = field(default_factory=lambda: defaultdict(list))      # line -> slots of approved orders, in time order
    staff: dict = field(default_factory=lambda: defaultdict(list))
    needs: dict = field(default_factory=lambda: defaultdict(list))      # product -> labour needs
    materials: dict = field(default_factory=dict)
    recipes: list = field(default_factory=list)
    items: dict = field(default_factory=lambda: defaultdict(list))
    lots: dict = field(default_factory=lambda: defaultdict(list))       # (plant, material) -> [(expires, usable from, quantity, incoming?)]
    waiting: dict = field(default_factory=lambda: defaultdict(float))   # unconfirmed or unreleased, never used
    reserved: dict = field(default_factory=lambda: defaultdict(list))   # (plant, material) -> [(needed on, quantity)]
    safety: dict = field(default_factory=dict)
    counted: dict = field(default_factory=dict)        # (plant, material) -> day of the last count
    company_closed: frozenset = frozenset()
    slow: list = field(default_factory=list)           # what-if only: (plant, line or None, first day, last day, share of the speed that is left)
    seen: dict = field(default_factory=dict)

    def any(self) -> bool:
        return bool(self.lines or self.shifts or self.days or self.recipes)

    def copy(self, **k) -> "Resources":
        return replace(self, seen={}, **k)


def load(db: Session, dataset_id: int, exclude_order: int | None = None) -> Resources:
    R = Resources(now=bizcal.now().replace(tzinfo=None, second=0, microsecond=0), company_closed=frozenset(date.fromisoformat(d) for d in bizcal.closed(db)))
    live = lambda m: db.scalars(select(m).where(m.active.is_(True)).order_by(m.id)).all()
    R.lines = {x.id: x for x in live(ProductionLine)}
    for x in live(LineProduct):
        if x.line_id in R.lines:
            R.makes[x.line_id][x.product_id] = x
    for x in live(WorkShift):
        R.shifts[x.plant_id].append(x)
    R.days = live(CalendarDay)
    for x in live(LineStop):
        R.stops[x.line_id].append((x.starts_at, x.ends_at))
    R.changes = live(Changeover)
    row = db.get(Setting, "changeover_default")
    R.change_default = (row.value or {}).get("minutes") if row else None
    if R.lines:
        S = ScheduleSlot          # plain rows: there can be thousands, and nobody changes them here
        q = (select(S.id, S.order_id, S.line_id, S.product_id, S.shift_id, S.starts_at, S.ends_at, S.kind, S.units).join(CustomerOrder, CustomerOrder.id == ScheduleSlot.order_id)
             .where(CustomerOrder.dataset_id == dataset_id, or_(CustomerOrder.status == "approved", and_(CustomerOrder.status == "completed", ScheduleSlot.ends_at <= R.now)), ScheduleSlot.ends_at > R.now - timedelta(days=60)))
        for x in db.execute(q.where(ScheduleSlot.order_id != exclude_order) if exclude_order else q):
            R.slots[x.line_id].append(x)
        for l in R.slots.values():
            l.sort(key=lambda s: s.starts_at)
    for x in live(StaffGroup):
        R.staff[x.plant_id].append(x)
    for x in live(LabourNeed):
        R.needs[x.product_id].append(x)
    R.recipes = [r for r in live(Recipe) if r.status == "approved"]
    if R.recipes:
        R.materials = {x.id: x for x in live(Material)}
        for x in live(RecipeItem):
            R.items[x.recipe_id].append(x)
        for x in db.scalars(select(MaterialLot).where(MaterialLot.dataset_id == dataset_id, MaterialLot.active.is_(True))):
            k = (x.plant_id, x.material_id)
            R.counted[k] = max(R.counted.get(k, date.min), x.counted_on)
            if x.status == "released":
                R.lots[k].append((x.expires_on or date.max, date.min, x.quantity, False))
            else:
                R.waiting[k] += x.quantity
        for x in db.scalars(select(MaterialIncoming).where(MaterialIncoming.dataset_id == dataset_id, MaterialIncoming.active.is_(True))):
            k = (x.plant_id, x.material_id)
            if x.confirmed and x.due_on > R.counted.get(k, date.min):      # due before the last count: it is in the count already, or it is late
                R.lots[k].append((date.max, max(x.due_on, R.now.date()) + timedelta(days=1), x.quantity, True))
            else:
                R.waiting[k] += x.quantity
        q = select(MaterialReservation.plant_id, MaterialReservation.material_id, MaterialReservation.needed_on, MaterialReservation.quantity).join(CustomerOrder, CustomerOrder.id == MaterialReservation.order_id).where(CustomerOrder.dataset_id == dataset_id, CustomerOrder.status.in_(("approved", "completed")))
        last = select(MaterialLot.plant_id, MaterialLot.material_id, func.max(MaterialLot.counted_on).label("day")).where(MaterialLot.dataset_id == dataset_id, MaterialLot.active.is_(True)).group_by(MaterialLot.plant_id, MaterialLot.material_id).subquery()
        q = q.outerjoin(last, and_(last.c.plant_id == MaterialReservation.plant_id, last.c.material_id == MaterialReservation.material_id)).where(or_(last.c.day.is_(None), MaterialReservation.needed_on >= last.c.day))      # used before the last count: the count shows it
        for x in db.execute(q.where(MaterialReservation.order_id != exclude_order) if exclude_order else q):
            R.reserved[(x.plant_id, x.material_id)].append((x.needed_on, x.quantity))
        for x in live(MaterialPolicy):
            R.safety[(x.plant_id, x.material_id)] = x.safety_stock
    return R


# ---------------- time ----------------
def _closed_parts(R: Resources, plant: int, d: date) -> list[tuple] | None:
    """Hours of a day on which the plant is closed. None = the whole day."""
    k = ("closed", plant, d)
    if k not in R.seen:
        on = [c for c in R.days if c.kind == "closed" and (c.plant_id is None or c.plant_id == plant) and c.date_from <= d <= c.date_to]
        R.seen[k] = None if any(not (c.start and c.end) for c in on) else [span(d, c.start, c.end) for c in on]
    return R.seen[k]


def _opened(R: Resources, plant: int, d: date) -> bool:
    return any(c.kind == "open" and (c.plant_id is None or c.plant_id == plant) and c.date_from <= d <= c.date_to for c in R.days)


def shift_parts(R: Resources, s: WorkShift, d: date) -> list[tuple]:
    """Working time of the shift that starts on day d, without breaks and closed hours, whether or not it lies in the past."""
    if (s.valid_from and d < s.valid_from) or (s.valid_to and d > s.valid_to):
        return []
    extra = _opened(R, s.plant_id, d)
    if DAYS[d.weekday()] not in s.weekdays.split() and not extra:
        return []
    if d in R.company_closed and not extra:
        return []
    a, b = span(d, s.start, s.end)
    holes = []
    for x in (s.breaks or "").replace(",", ";").split(";"):
        if x.strip():
            p, q = (t.strip() for t in x.split("-"))
            s0, e0 = span(d, p, q)
            if s0 < a:                                     # a break after midnight in a night shift
                s0, e0 = s0 + timedelta(days=1), e0 + timedelta(days=1)
            holes.append((s0, e0))
    for day in (d, d + timedelta(days=1)):                 # part of a night shift can fall on a day that is partly closed
        c = _closed_parts(R, s.plant_id, day)
        if c is None:
            if day == d:
                return []
            continue                                       # a closed day stops the shifts that start on it
        holes += c
    return cut([(a, b)], holes)


def left_over(R: Resources, plant: int, line: int | None, d: date) -> float:
    """Share of the normal speed on a day. 1 unless a what-if says otherwise."""
    f = 1.0
    for p, l, a, b, share in R.slow:
        if p == plant and (l is None or l == line) and a <= d <= b:
            f *= share
    return f


def windows(R: Resources, plant: int, line: int | None, a: datetime, b: datetime, overtime: bool = False) -> list[Window]:
    key = (plant, line, a, b, overtime)
    if key in R.seen:
        return R.seen[key]
    out: list[Window] = []
    d = a.date() - timedelta(days=1)
    while d <= b.date():
        for s in R.shifts.get(plant, ()):
            if (s.line_id is None or s.line_id == line) and (overtime or not s.overtime):
                for p, q in cut(shift_parts(R, s, d), R.stops.get(line, ()) if line else ()):
                    p, q = max(p, a), min(q, b)
                    f = left_over(R, plant, line, d) if R.slow else 1.0
                    if p < q and f > 0:
                        out.append(Window(p, q, s.rate_pct / 100 * f, s.id, s.overtime))
        d += timedelta(days=1)
    out.sort(key=lambda w: (w.start, w.overtime))
    clean: list[Window] = []
    for w in out:                                          # two shifts over the same minutes are still one line
        if clean and w.start < clean[-1].end:
            w = replace(w, start=clean[-1].end)
        if w.start < w.end:
            clean.append(w)
    R.seen[key] = clean
    return clean


def day_share(R: Resources, plant: int, d: date) -> float:
    """How much of a normal day's work the plant can still do on day d: 1 = a full day, 0 = closed or over.

    Without shifts: Monday to Saturday count in full, closed days not at all, and today counts in full because the hours are not known."""
    if d < R.now.date():
        return 0.0
    k = ("day", plant, d)
    if k not in R.seen:
        sh = [s for s in R.shifts.get(plant, ()) if not s.overtime]
        if not sh:
            c = _closed_parts(R, plant, d)
            part = 0.0 if c is None else max(0.0, 1 - sum((e - s) / timedelta(hours=24) for s, e in c))
            R.seen[k] = part if _opened(R, plant, d) or (d.weekday() != 6 and d not in R.company_closed) else 0.0
        else:
            full = max(1.0, _normal_day(R, plant, sh))
            left = sum((q - max(p, R.now)) / MIN for s in sh for p, q in shift_parts(R, s, d) if q > R.now)
            R.seen[k] = min(1.0, left / full)
        if R.slow:
            R.seen[k] *= left_over(R, plant, None, d)
    return R.seen[k]


def _normal_day(R, plant, sh) -> float:
    k = ("normal", plant)
    if k not in R.seen:
        by_day = defaultdict(float)
        for s in sh:
            a, b = span(date(2026, 1, 5), s.start, s.end)
            holes = [span(date(2026, 1, 5), *(t.strip() for t in x.split("-"))) for x in (s.breaks or "").replace(",", ";").split(";") if x.strip()]
            m = (b - a) / MIN - sum((q - p) / MIN for p, q in holes)
            for w in s.weekdays.split():
                by_day[w] += m
        R.seen[k] = max(by_day.values(), default=1.0)
    return R.seen[k]


def workdays(R: Resources, plant: int, a: date, b: date) -> float:
    return sum(day_share(R, plant, a + timedelta(days=i)) for i in range((b - a).days + 1)) if b >= a else 0.0


def own_days(R: Resources, plant: int) -> bool:
    """Does the plant have a calendar of its own? If not, the company's Monday to Saturday applies."""
    return bool(R.shifts.get(plant)) or any(x.plant_id in (None, plant) for x in R.days) or any(x[0] == plant for x in R.slow)


def day_after(R: Resources, plant: int, start: date, days: float) -> date:
    """The day on which `days` full days of work are done."""
    got, d = 0.0, start
    for _ in range(3000):
        got += day_share(R, plant, d)
        if got >= days - 1e-9:
            return d
        d += timedelta(days=1)
    return d


# ---------------- changeovers ----------------
def change(R: Resources, line: int, a: int | None, b: int) -> tuple[float, float, bool]:
    """(minutes, cost, known) from product a to product b. The most exact record wins. a = None: what ran before is not known, so the longest applies."""
    if a == b:
        return 0.0, 0.0, True
    if a is None:                                          # any other product of the line may have run before: the longest changeover applies
        every = [change(R, line, x, b) for x in R.makes.get(line, ()) if x != b]
        return (*max((m, c) for m, c, _ in every), all(k for *_, k in every)) if every else (0.0, 0.0, True)
    fit = [c for c in R.changes if (c.line_id in (None, line)) and c.from_product_id in (None, a) and c.to_product_id in (None, b)]
    if fit:
        c = max(fit, key=lambda c: ((c.line_id is not None) + (c.from_product_id is not None) + (c.to_product_id is not None), c.minutes))
        return c.minutes, c.cost, True
    if R.change_default is not None:
        return float(R.change_default), 0.0, True
    return 0.0, 0.0, False


# ---------------- materials ----------------
def recipe_for(R: Resources, plant: int, on: date, product: int | None = None, material: int | None = None) -> Recipe | None:
    fit = [r for r in R.recipes if (r.product_id == product if product else r.material_id == material) and r.plant_id in (None, plant) and (not r.valid_from or r.valid_from <= on) and (not r.valid_to or on <= r.valid_to)]
    return max(fit, key=lambda r: (r.plant_id is not None, r.valid_from or date.min, r.id), default=None)


def per_unit(R: Resources, plant: int, product: int, on: date, acceptance: float) -> tuple[dict | None, Recipe | None]:
    """Material for one unit that is made (before rejects), in each material's own unit. Intermediates are made for the order, so they are opened up."""
    top = recipe_for(R, plant, on, product=product)
    if not top:
        return None, None
    need: dict[int, float] = defaultdict(float)

    def open_up(r: Recipe, amount: float, path: tuple):
        for it in R.items.get(r.id, ()):
            m = R.materials.get(it.material_id)
            if not m or m.id in path:
                raise units.UnitError(f"The recipe {r.version} uses a material that is missing or contains itself.")
            q = units.convert(it.quantity, it.unit, m.unit) / r.output_quantity * amount / (1 - it.loss_pct / 100)
            sub = recipe_for(R, plant, on, material=m.id)
            if sub:
                open_up(sub, q, (*path, m.id))
            else:
                need[m.id] += q
    open_up(top, acceptance if top.output_is == "good" else 1.0, ())      # a recipe per good unit already contains the rejects
    return dict(need), top


class Store:
    """Usable stock of the plant while time runs forward."""

    def __init__(self, R: Resources, plant: int, need: dict[int, float]):
        self.need, self.lots, self.used_incoming, self.used = need, {}, False, defaultdict(float)      # used: (material, day) -> quantity
        for m in need:
            lots = sorted([list(x) for x in R.lots.get((plant, m), ())], key=lambda x: (x[0], x[1]))
            for on, q in sorted(R.reserved.get((plant, m), ())):       # other orders first, from stock that lasts until they need it
                for l in lots:
                    if q > 0 and l[0] > on and l[1] <= on:
                        t = min(q, l[2]); l[2] -= t; q -= t
                for l in lots:                                          # not covered on its day: it is still promised, so nothing else may use it
                    if q > 0:
                        t = min(q, l[2]); l[2] -= t; q -= t
            keep = R.safety.get((plant, m), 0.0)
            for l in reversed([l for l in lots if not l[3]]):           # the safety stock stays, from what lasts longest
                t = min(keep, l[2]); l[2] -= t; keep -= t
            self.lots[m] = lots

    def units(self, d: date) -> float:
        """How many more units the material on hand on day d allows."""
        out = math.inf
        for m, n in self.need.items():
            if n > 0:
                out = min(out, sum(l[2] for l in self.lots[m] if l[1] <= d < l[0]) / n)
        return out

    def take(self, d: date, n: float):
        for m, per in self.need.items():
            q = per * n
            if q > 0:
                self.used[(m, d)] += q
            for l in self.lots[m]:
                if q <= 1e-12:
                    break
                if l[1] <= d < l[0] and l[2] > 0:
                    t = min(q, l[2]); l[2] -= t; q -= t
                    self.used_incoming |= l[3] and t > 1e-9


# ---------------- the plan ----------------
@dataclass
class Slot:
    line: int
    shift: int
    start: datetime
    end: datetime
    kind: str
    units: float = 0.0
    overtime: bool = False


@dataclass
class Result:
    units: float
    end: datetime | None
    slots: list[Slot]
    incoming: bool = False
    change_cost: float = 0.0
    overtime_hours: float = 0.0
    overtime_cost: float | None = 0.0
    need: dict | None = None
    recipe: Recipe | None = None
    used: dict = field(default_factory=dict)


class PlantPlan:
    """One product at one plant, on top of what is approved already."""

    def __init__(self, R: Resources, plant: int, product: int, start: date, acceptance: float, overtime: bool = False, daily: float | None = None):
        self.daily = daily                                 # units made in a full day, for a plant without lines and shifts
        self.R, self.plant, self.product, self.acc, self.overtime = R, plant, product, acceptance, overtime
        self.start = max(datetime.combine(start, time()), R.now)
        self.lines = [l for l in R.lines.values() if l.plant_id == plant and product in R.makes.get(l.id, ())]
        self.has_shifts = bool(R.shifts.get(plant))
        self.need, self.recipe, self.recipe_error = None, None, None
        try:
            self.need, self.recipe = per_unit(R, plant, product, max(start, R.now.date()), acceptance)
        except units.UnitError as e:
            self.recipe_error = str(e)
        self.batch = math.lcm(*[R.makes[l.id][product].batch_units or 1 for l in self.lines])
        self.memo: dict = {}
        self.curves: dict = {}

    @property
    def detailed(self) -> bool:
        """Lines and shifts are both needed before time on a line means anything."""
        return bool(self.lines) and self.has_shifts

    @property
    def active(self) -> bool:
        """Is there anything to check here beyond the plant's daily figures?"""
        return self.detailed or bool(self.need)

    @property
    def lines_only_elsewhere(self) -> bool:
        """The plant has lines set up, but none of them may make this product."""
        return self.has_shifts and not self.lines and any(l.plant_id == self.plant for l in self.R.lines.values())

    def staff_known(self) -> bool:
        """People of the plant are on file, and so is the crew for this product on every line it can use."""
        return bool(self.R.staff.get(self.plant)) and bool(self.lines) and all(self._needs(self.product, l.id) for l in self.lines)

    def gross(self, good: int) -> float:
        n = good / self.acc
        return n if self.batch == 1 else math.ceil(n / self.batch - 1e-9) * self.batch

    # --- people ---
    def _needs(self, product: int, line: int) -> dict[str, int]:
        rows = [n for n in self.R.needs.get(product, ()) if n.line_id in (None, line)]
        own = {n.skill for n in rows if n.line_id == line}
        return {n.skill: n.people for n in rows if n.line_id == line or n.skill not in own}

    def _staff(self, shift: int, d: date) -> dict[str, int]:
        k = ("staff", self.plant, shift, d)
        if k not in self.R.seen:
            out: dict[str, int] = defaultdict(int)
            for g in self.R.staff.get(self.plant, ()):
                if g.shift_id in (None, shift) and (not g.valid_from or g.valid_from <= d) and (not g.valid_to or d <= g.valid_to):
                    out[g.skill] += max(0, g.people - g.absent)
            self.R.seen[k] = dict(out)
        return self.R.seen[k]

    # --- time that a new order could have on a line ---
    def _free(self, line: int, until: datetime) -> list[tuple]:
        """[(gap number, make window, setup windows, changeover)] in time order."""
        R, far = self.R, max([until, *(s.ends_at for s in self.R.slots.get(line, ()))])      # also later than `until`: a later order needs its changeover too
        W = windows(self.R, self.plant, line, self.start, far, self.overtime)
        runs: list[list] = []                              # approved orders on the line: [start, end, product, setup minutes]
        for s in R.slots.get(line, ()):
            m = (s.ends_at - s.starts_at) / MIN if s.kind == "changeover" else 0.0
            if runs and runs[-1][2] == s.product_id and runs[-1][4] == s.order_id:
                runs[-1][1] = max(runs[-1][1], s.ends_at); runs[-1][3] += m
            else:
                runs.append([s.starts_at, s.ends_at, s.product_id, m, s.order_id])
        out, a, before = [], self.start, None
        for i, r in enumerate([*runs, None]):
            b = r[0] if r else far
            after = max(0.0, change(R, line, self.product, r[2])[0] - r[3]) if r and r[2] != self.product else 0.0
            mins, cost, _ = change(R, line, before, self.product)
            if r and r[2] != self.product:                 # what the next order's changeover costs more because of this product
                cost += max(0.0, change(R, line, self.product, r[2])[1] - (0.0 if before is None else change(R, line, before, r[2])[1]))
            parts = [(max(w.start, a), min(w.end, b), w) for w in W if w.end > a and w.start < b]
            for k in range(len(parts) - 1, -1, -1):        # the next order needs its own changeover from this product
                s, e, w = parts[k]
                t = min(after, (e - s) / MIN); after -= t
                parts[k] = (s, e - t * MIN, w)
                if after <= 0:
                    break
            setup = []
            for s, e, w in parts:
                if mins > 0 and e > s:
                    t = min(mins, (e - s) / MIN); setup.append((s, s + t * MIN, w)); s += t * MIN; mins -= t
                e = min(e, until)
                if mins <= 0 and e > s:
                    out.append((i, (s, e, w), setup, cost)); setup = [] if out[-1][2] else setup
            if r:
                a, before = max(a, r[1]), r[2]
        return out

    def run(self, until: datetime, gross: float | None = None, people: bool = True, material: bool = True, curve: dict | None = None) -> Result:
        """Make as much as possible until a moment, or stop when `gross` units are made. curve: is filled with the units made up to the end of each day."""
        k = (until, gross, people, material)
        if k in self.memo and curve is None:
            return self.memo[k]
        R = self.R
        stock = Store(R, self.plant, self.need) if material and self.need else None
        if not self.detailed:
            self.memo[k] = out = self._days(until, gross, stock, curve)
            return out
        free, setups = [], {}
        for l in self.lines:
            lp = R.makes[l.id][self.product]
            for gap, (s, e, w), setup, cost in self._free(l.id, until):
                rate = lp.units_per_hour * lp.efficiency_pct / 100 * w.rate / 60
                if rate > 0:
                    free.append((s, e, l.id, rate, w, lp, gap)); setups.setdefault((l.id, gap), (setup, cost))
        cuts = {t for s, e, *_ in free for t in (s, e)}
        people = people and self.staff_known()
        others = sorted(((s.starts_at, s.ends_at, self._needs(s.product_id, s.line_id)) for l in R.lines.values() if l.plant_id == self.plant for s in R.slots.get(l.id, ()) if s.kind == "make"), key=lambda x: x[0]) if people else []
        crew = {l.id: self._needs(self.product, l.id) for l in self.lines} if people else {}
        cuts |= {t for a, b, _ in others for t in (a, b)}
        at_work, nxt = [], 0
        if stock or curve is not None:
            cuts |= {datetime.combine(d, time()) for m in stock.lots.values() for l in m for d in l[:2] if date.min < d < date.max} if stock else set()
            cuts |= {datetime.combine(s.date(), time()) + timedelta(days=1) for s, *_ in free}
        cuts = sorted(cuts)
        free.sort(key=lambda f: f[0])
        made, end, slots, i, on = 0.0, None, [], 0, []
        held: dict = {}                                    # a batch that may not be interrupted: units not yet safe, per line and shift part
        for a, b in zip(cuts, cuts[1:]):
            if gross is not None and made >= gross - 1e-6:
                break
            while i < len(free) and free[i][0] <= a:
                on.append(free[i]); i += 1
            on = [f for f in on if f[1] > a]
            while nxt < len(others) and others[nxt][0] <= a:
                at_work.append(others[nxt]); nxt += 1
            at_work = [x for x in at_work if x[1] > a]
            if not on:
                continue
            left, todo = {}, []
            for f in sorted(on, key=lambda f: (f[4].overtime, -f[3], f[2])):
                lid, rate, w, lp = f[2], f[3], f[4], f[5]
                if people:
                    if w.shift not in left:
                        have = dict(self._staff(w.shift, w.start.date()))
                        for *_, busy in at_work:
                            for sk, n in busy.items():
                                have[sk] = have.get(sk, 0) - n
                        left[w.shift] = have
                    want = crew[lid]
                    if any(left[w.shift].get(sk, 0) < n for sk, n in want.items()):
                        continue
                    for sk, n in want.items():
                        left[w.shift][sk] -= n
                n = rate * ((b - a) / MIN)
                if not lp.can_pause and lp.batch_units:    # only whole batches that finish inside this stretch of work
                    fit = math.floor(rate * ((f[1] - f[0]) / MIN) / lp.batch_units + 1e-9) * lp.batch_units
                    done = held.get((lid, f[0]), 0.0)
                    n = min(n, max(0.0, fit - done)); held[(lid, f[0])] = done + n
                if n > 1e-9:
                    todo.append((f, n))
            share = min(1.0, (gross - made) / total) if gross is not None and (total := sum(n for _, n in todo)) else 1.0      # the lines finish together
            for f, n in todo:
                lid, rate, w, n = f[2], f[3], f[4], n * share
                if stock:
                    n = min(n, stock.units(a.date()))
                if n <= 1e-9:
                    continue
                if stock:
                    stock.take(a.date(), n)
                made += n
                stop = a + timedelta(minutes=n / rate)
                stop = min(b, stop + timedelta(microseconds=1))
                end = max(end or stop, stop)
                key = (lid, f[6])
                if key in setups:
                    su, cost = setups.pop(key)
                    slots += [Slot(lid, x.shift, s, e, "changeover", 0.0, x.overtime) for s, e, x in su]
                    slots.append(Slot(lid, -1, a, a, "cost", cost))
                last = next((s for s in reversed(slots) if s.line == lid and s.kind == "make"), None)
                if last and last.shift == w.shift and last.end >= a - timedelta(seconds=1):
                    last.end, last.units = stop, last.units + n
                else:
                    slots.append(Slot(lid, w.shift, a, stop, "make", n, w.overtime))
            if curve is not None:
                curve[a.date()] = made
        cost = sum(s.units for s in slots if s.kind == "cost")
        slots = sorted((s for s in slots if s.kind != "cost"), key=lambda s: (s.start, s.line))
        ot = [s for s in slots if s.overtime]
        rate = {s.id: s.extra_cost_hour for s in R.shifts.get(self.plant, ())}
        out = Result(made, end, slots, bool(stock and stock.used_incoming), cost, sum((s.end - s.start) / timedelta(hours=1) for s in ot),
                     None if any(rate.get(s.shift) is None for s in ot) else sum((s.end - s.start) / timedelta(hours=1) * rate[s.shift] for s in ot), self.need, self.recipe, dict(stock.used) if stock else {})
        self.memo[k] = out
        return out

    def _days(self, until: datetime, gross: float | None, stock: Store | None, curve: dict | None = None) -> Result:
        """Without lines and shifts: a daily quantity, limited by the material that is there on the day."""
        made, end, d = 0.0, None, self.start.date()
        while datetime.combine(d, time()) < until and (gross is None or made < gross - 1e-6):
            n = (self.daily or 0.0) * day_share(self.R, self.plant, d)
            if gross is not None:
                n = min(n, gross - made)
            if stock:
                n = min(n, stock.units(d))
            if n > 1e-9:
                if stock:
                    stock.take(d, n)
                made += n; end = datetime.combine(d, time(23, 59))
            if curve is not None:
                curve[d] = made
            d += timedelta(days=1)
        return Result(made, end, [], bool(stock and stock.used_incoming), need=self.need, recipe=self.recipe, used=dict(stock.used) if stock else {})

    # --- answers for the allocation ---
    def most(self, last_day: date, **k) -> int:
        """Good units that can be ready by the end of a day, in whole batches."""
        if last_day < self.start.date():
            return 0
        n = self._made_by(last_day, **k)
        if self.batch > 1:
            n = math.floor(n / self.batch + 1e-6) * self.batch
        return max(0, math.floor(n * self.acc + 1e-6))

    def usual_day(self) -> float:
        """Units made on a working day of a normal week: nothing booked, no stops or closed days, enough material."""
        a = self.R.now.date() + timedelta(days=7)
        R = self.R.copy(slots=defaultdict(list), stops=defaultdict(list), days=[], slow=[], company_closed=frozenset())
        days = workdays(R, self.plant, a, a + timedelta(days=6))
        return PlantPlan(R, self.plant, self.product, a, self.acc, daily=self.daily)._made_by(a + timedelta(days=6), material=False) / days if days else 0.0

    def _made_by(self, d: date, people: bool = True, material: bool = True) -> float:
        """Units made by the end of a day. One pass over the weeks answers it for every day, because a day never depends on a later one."""
        if any(not self.R.makes[l.id][self.product].can_pause for l in self.lines):      # a batch that may not pause looks ahead to the end of its shift
            return self.run(datetime.combine(d + timedelta(days=1), time()), people=people, material=material).units
        c = self.curves.get((people, material))
        if c is None or c[0] < d:
            n = (d - self.start.date()).days + 1
            far = self.start.date() + timedelta(days=next((x for x in (35, 100, 200, 400) if x >= n), n))
            curve: dict = {}
            self.run(datetime.combine(far + timedelta(days=1), time()), people=people, material=material, curve=curve)
            days = sorted(curve)
            c = self.curves[(people, material)] = (far, days, [curve[x] for x in days])
        i = bisect_right(c[1], d)
        return c[2][i - 1] if i else 0.0

    def finish(self, good: int, last_day: date) -> Result | None:
        """The finished schedule for an order, or None if it does not fit by the end of that day."""
        g = self.gross(good)
        r = self.run(datetime.combine(last_day + timedelta(days=1), time()), gross=g)
        return r if r.units >= g - 1e-3 else None

    def limits(self, last_day: date) -> dict:
        """What the plant could do if people, or material, were no limit. Shows what really holds an order back."""
        return {"time": self.most(last_day, people=False, material=False), "people": self.most(last_day, material=False), "material": self.most(last_day, people=False), "all": self.most(last_day)}


def shortages(R: Resources, plant: int, need: dict[int, float], gross: float, on: date) -> list[dict]:
    """For each material: what is needed, what is usable on the day, and what is on its way."""
    out = []
    for m, per in need.items():
        s, mat, q = Store(R, plant, {m: per}), R.materials[m], per * gross
        q = math.ceil(q - 1e-9) if units.whole(mat.unit) else q
        have = sum(l[2] for l in s.lots[m] if l[1] <= on < l[0])
        later = sorted((l[1], l[2]) for l in s.lots[m] if l[1] > on and l[3])
        got, day = have, None
        for d, n in later:
            got += n
            if got >= q - 1e-9:
                day = d; break
        out.append({"material_id": m, "code": mat.code, "material": mat.name, "unit": mat.unit, "needed": q, "usable": have, "short": max(0.0, q - have), "arrives_enough_on": day if have < q else None,
                    "physical": sum(x[2] for x in R.lots.get((plant, m), ()) if not x[3]), "reserved": sum(n for _, n in R.reserved.get((plant, m), ())), "safety_stock": R.safety.get((plant, m), 0.0),
                    "confirmed_incoming": sum(x[2] for x in R.lots.get((plant, m), ()) if x[3]), "not_usable": R.waiting.get((plant, m), 0.0), "unit_cost": mat.unit_cost, "lead_days": mat.lead_days})
    return sorted(out, key=lambda x: -(x["short"] / x["needed"] if x["needed"] else 0))


def plants_known(db: Session) -> dict[int, str]:
    return dict(db.execute(select(Plant.id, Plant.name)).all())
