"""A made-up copy of the situation: bookings, lines, people, material and routes. Used by the what-if comparison and the replay of past orders.

Nothing in here is ever written to the database. The calculation itself is the same one that real orders use."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime

from ..models import ScheduleSlot
from . import planner as pl


@dataclass
class World:
    R: pl.Resources
    book: dict = field(default_factory=dict)            # plant -> [(ready day, good units, product)]
    output: dict = field(default_factory=dict)          # plant -> factor on its daily output, for the whole period
    freight: dict = field(default_factory=dict)         # plant or None -> factor on truck prices
    transit: dict = field(default_factory=dict)         # plant or None -> extra days
    cost: dict = field(default_factory=dict)            # plant or None -> factor on the making cost
    rejects: dict = field(default_factory=dict)         # plant or None -> extra share of rejected units, for example 0.05
    no_route: set = field(default_factory=set)          # plants that cannot ship, or (plant, city)
    today: date | None = None
    history: tuple | None = None                        # (first, last) day of records that may be used
    brief: bool = False                                 # only the plan, no comparisons
    memo: dict = field(default_factory=dict)            # plant figures that were worked out before in this world
    complete: bool | None = None                        # is the order book complete?

    def copy(self) -> "World":
        R = self.R.copy()
        R.slots, R.reserved = {k: list(v) for k, v in R.slots.items()}, {k: list(v) for k, v in R.reserved.items()}
        return replace(self, R=R, book={k: list(v) for k, v in self.book.items()})

    def worse(self, plant: int, r: dict) -> dict:
        """The plant's figures with a higher cost or more rejects."""
        f, x = self.cost.get(plant, 1.0) * self.cost.get(None, 1.0), self.rejects.get(plant, 0.0) + self.rejects.get(None, 0.0)
        return r if f == 1 and not x else {**r, "est_unit_cost": None if r["est_unit_cost"] is None else r["est_unit_cost"] * f, "rejection_rate": min(.99, (r["rejection_rate"] or 0) + x) if x else r["rejection_rate"]}

    def closed(self, plant: int, city: int) -> bool:
        return plant in self.no_route or (plant, city) in self.no_route

    def lane(self, plant: int, lane: dict) -> dict:
        from .logistics import D, money
        f = self.freight.get(plant, 1.0) * self.freight.get(None, 1.0)
        days = self.transit.get(plant, 0) + self.transit.get(None, 0)
        return {**lane, "freight_per_truck": money(lane["freight_per_truck"] * D(f)), "transit_days": lane["transit_days"] + days} if f != 1 or days else lane

    def add(self, product: int, result: dict, key: int) -> None:
        """Book a calculated plan in this copy, so that the next order has to go around it."""
        self.R.seen.clear()
        for x in result["plan"]["rows"]:
            pid = x["plant_id"]
            self.book.setdefault(pid, []).append((date.fromisoformat(str(x["ready_date"])[:10]), x["units"], product))
            for s in x.get("schedule") or ():
                self.R.slots.setdefault(s["line_id"], []).append(ScheduleSlot(order_id=key, line_id=s["line_id"], product_id=product, shift_id=s["shift_id"], starts_at=datetime.fromisoformat(s["start"]), ends_at=datetime.fromisoformat(s["end"]), kind=s["kind"], units=s["units"]))
                self.R.slots[s["line_id"]].sort(key=lambda s: s.starts_at)
            for m, d, q in x.get("material_use") or ():
                self.R.reserved.setdefault((pid, m), []).append((date.fromisoformat(d), q))


def of_today(db, dataset_id: int, without: set | None = None, memo: dict | None = None) -> World:
    """The real situation now, optionally without some approved orders."""
    from . import allocation as al
    from ..models import CustomerOrder, MaterialReservation, OrderAllocation
    from sqlalchemy import select
    R = pl.load(db, dataset_id)
    book = al.committed_units(db, dataset_id, R.now.date(), None, R.now if R.lines else None)
    if without:
        left = al._still_to_make(db, dataset_id, R.now) if R.lines else {}
        for oid, pid, end, n, prod in db.execute(select(CustomerOrder.id, OrderAllocation.plant_id, OrderAllocation.production_end, OrderAllocation.units, CustomerOrder.product_id)
                                                 .join(OrderAllocation, OrderAllocation.order_id == CustomerOrder.id).where(CustomerOrder.id.in_(without), OrderAllocation.production_end >= R.now.date())):
            book[pid].remove((end, n * left.get((oid, pid), 1.0), prod))
        for l in R.slots:
            R.slots[l] = [s for s in R.slots[l] if s.order_id not in without or s.ends_at <= R.now]
        for x in db.scalars(select(MaterialReservation).where(MaterialReservation.order_id.in_(without))):
            k = (x.plant_id, x.material_id)
            if (x.needed_on, x.quantity) in R.reserved.get(k, ()):
                R.reserved[k].remove((x.needed_on, x.quantity))
    return World(R, book, brief=True, memo={} if memo is None else memo)


