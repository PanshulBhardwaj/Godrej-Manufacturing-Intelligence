"""The production schedule as people see it: what runs where and when, what is reserved, and which approved plans no longer fit."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CustomerOrder, Destination, MaterialReservation, OrderAllocation, Product, ProductionLine, ScheduleSlot
from . import analytics as an
from . import planner as pl
from .feasible import day, say_qty


def board(db: Session, dataset_id: int | None, plant_id: int | None, start: date | None, days: int, plants: tuple | None = None, R: pl.Resources | None = None) -> dict:
    """R: the set-up, if the caller has just loaded it."""
    ds = an.resolve_dataset(db, dataset_id)
    R = R or pl.load(db, ds.id)
    start = start or R.now.date()
    a, b = datetime.combine(start, time()), datetime.combine(start + timedelta(days=days), time())
    name, prod = pl.plants_known(db), dict(db.execute(select(Product.id, Product.name)).all())
    dest = dict(db.execute(select(Destination.id, Destination.name)).all())
    mine = [i for i in sorted({l.plant_id for l in R.lines.values()}, key=lambda i: name[i]) if (plants is None or i in plants)]
    show = [i for i in mine if plant_id in (None, i)]
    S = db.execute(select(ScheduleSlot, CustomerOrder).join(CustomerOrder, CustomerOrder.id == ScheduleSlot.order_id)
                   .where(CustomerOrder.dataset_id == ds.id, CustomerOrder.status.in_(("approved", "completed")), ScheduleSlot.ends_at > a, ScheduleSlot.starts_at < b).order_by(ScheduleSlot.starts_at)).all()
    by = defaultdict(list)
    for s, o in S:
        by[s.line_id].append({"order_id": o.id, "product_id": s.product_id, "product": prod.get(s.product_id), "to": dest.get(o.destination_id), "start": s.starts_at.isoformat(), "end": s.ends_at.isoformat(), "kind": s.kind, "units": round(s.units), "status": o.status})
    out = []
    for i in show:
        p = pl.PlantPlan(R, i, 0, start, 1.0)
        lines = []
        for l in (x for x in R.lines.values() if x.plant_id == i):
            W = _open(R, i, l.id, a, b)
            tot = sum((q - s) / pl.MIN for s, q, _ in W)
            used = sum((min(b, datetime.fromisoformat(x["end"])) - max(a, datetime.fromisoformat(x["start"]))) / pl.MIN for x in by[l.id])
            lines.append({"line_id": l.id, "code": l.code, "line": l.name, "products": sorted(prod[k] for k in R.makes[l.id]), "open": [{"start": s.isoformat(), "end": q.isoformat(), "shift": n} for s, q, n in W], "work": by[l.id],
                          "stops": [{"start": max(s, a).isoformat(), "end": min(q, b).isoformat()} for s, q in R.stops.get(l.id, ()) if q > a and s < b],
                          "minutes_open": round(tot), "minutes_used": round(used), "load": used / tot if tot else None})
        crew = [{"shift": s.name, "skill": sk, "people": n} for s in R.shifts.get(i, ()) for sk, n in p._staff(s.id, start).items()]
        tot, used = sum(l["minutes_open"] for l in lines), sum(l["minutes_used"] for l in lines)
        out.append({"plant_id": i, "plant": name[i], "lines": lines, "people": crew, "load": used / tot if tot else None, "example": any(R.lines[l["line_id"]].is_demo for l in lines)})
    untimed = db.execute(select(OrderAllocation.plant_id, CustomerOrder.id).join(CustomerOrder, CustomerOrder.id == OrderAllocation.order_id)
                         .where(CustomerOrder.dataset_id == ds.id, CustomerOrder.status == "approved", OrderAllocation.production_end >= R.now.date(), ~select(ScheduleSlot.id).where(ScheduleSlot.order_id == CustomerOrder.id).exists())).all()
    return {"now": R.now.isoformat(), "start": start.isoformat(), "days": days, "dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "plants": out, "plant_list": [{"id": i, "name": name[i]} for i in mine],
            "without_times": len({o for p_, o in untimed if (plants is None or p_ in plants) and plant_id in (None, p_)}), "set_up": bool(mine)}


def _open(R, plant, line, a, b) -> list[tuple]:
    """Open hours of a line, also in the past, with the shift name. windows() starts where it is told to, so the past is included here."""
    n = {s.id: s.name for s in R.shifts.get(plant, ())}
    return [(w.start, w.end, n[w.shift]) for w in pl.windows(R, plant, line, a, b)]


def conflicts(db: Session, dataset_id: int | None, plants: tuple | None = None, R: pl.Resources | None = None) -> dict:
    """Approved work that no longer fits what is on file now: a stop or closed day was added, a delivery is late, people are missing.

    Every approved order is tested against today's set-up exactly as it was promised. Nothing is moved: a person decides."""
    ds = an.resolve_dataset(db, dataset_id)
    R, name, out = R or pl.load(db, ds.id), pl.plants_known(db), []
    prod = dict(db.execute(select(Product.id, Product.name)).all())
    S = db.execute(select(ScheduleSlot, ProductionLine).join(ProductionLine, ProductionLine.id == ScheduleSlot.line_id).join(CustomerOrder, CustomerOrder.id == ScheduleSlot.order_id)
                   .where(CustomerOrder.dataset_id == ds.id, CustomerOrder.status == "approved", ScheduleSlot.ends_at > R.now).order_by(ScheduleSlot.starts_at)).all()

    def put(kind, order, plant, text, when):
        if plants is None or plant in plants:
            out.append({"kind": kind, "order_id": order, "plant_id": plant, "plant": name.get(plant), "text": text, "when": when.isoformat()})
    seen, crew = set(), defaultdict(list)
    for s, l in S:
        a = max(s.starts_at, R.now)
        inside = sum((min(w.end, s.ends_at) - max(w.start, a)) / pl.MIN for w in pl.windows(R, l.plant_id, l.id, a, s.ends_at, True)) if l.active else 0
        need = (s.ends_at - a) / pl.MIN
        if need - inside > 1 and (s.order_id, l.id) not in seen:
            seen.add((s.order_id, l.id))
            put("time", s.order_id, l.plant_id, f"Order {s.order_id} ({prod.get(s.product_id)}) is planned on {l.name} from {say(s.starts_at)}, but the line does not work then any more: a shift, a closed day or a stop has changed.", s.starts_at)
        if s.kind == "make":
            crew[(l.plant_id, s.shift_id)].append((a, s.ends_at, s.product_id, l.id, s.order_id))
    for (pid, sh), xs in crew.items():
        if not R.staff.get(pid):
            continue
        p = pl.PlantPlan(R, pid, 0, R.now.date(), 1.0)
        for t in sorted({x[0] for x in xs}):
            now, need = [x for x in xs if x[0] <= t < x[1]], defaultdict(int)
            for x in now:
                for sk, n in p._needs(x[2], x[3]).items():
                    need[sk] += n
            have = p._staff(sh, t.date())
            for sk, n in need.items():
                if n > have.get(sk, 0) and ("people", pid, sh, sk) not in seen:
                    seen.add(("people", pid, sh, sk))
                    put("people", now[-1][4], pid, f"{name[pid]} needs {n} people with the skill {sk} on {say(t)}, and has {have.get(sk, 0)}.", t)
    if R.recipes:
        for (pid, m), res in sorted(R.reserved.items()):
            lots, short = sorted([list(x) for x in R.lots.get((pid, m), ())], key=lambda x: (x[0], x[1])), None
            for on, q in sorted(res):
                for l in lots:
                    if q > 1e-9 and l[1] <= on < l[0]:
                        t = min(q, l[2]); l[2] -= t; q -= t
                if q > .01 and short is None:
                    short = (on, q)
            if short and m in R.materials:
                lack = sum(q for on, q in res) - sum(l[2] for l in R.lots.get((pid, m), ()))
                who = db.scalar(select(MaterialReservation.order_id).join(CustomerOrder, CustomerOrder.id == MaterialReservation.order_id).where(CustomerOrder.dataset_id == ds.id, CustomerOrder.status == "approved", MaterialReservation.plant_id == pid, MaterialReservation.material_id == m, MaterialReservation.needed_on >= short[0]).order_by(MaterialReservation.needed_on).limit(1))
                mat = R.materials[m]
                put("material", who, pid, f"{name[pid]} runs short of {mat.name} on {day(short[0])}, for work that is already approved." + (f" In total {say_qty(round(lack, 2), mat.unit)} are missing." if lack > .01 else " Enough is on its way, but it arrives too late."), datetime.combine(short[0], time()))
    late = db.execute(select(CustomerOrder, OrderAllocation).join(OrderAllocation, OrderAllocation.order_id == CustomerOrder.id).where(CustomerOrder.dataset_id == ds.id, CustomerOrder.status == "approved", CustomerOrder.is_demo.is_(False), CustomerOrder.due_date.is_not(None), CustomerOrder.due_date < R.now.date())).all()
    for o, x in late:
        put("late", o.id, x.plant_id, f"Order {o.id} was due on {day(o.due_date)} and is not marked as completed.", datetime.combine(o.due_date, time()))
    out.sort(key=lambda x: x["when"])
    return {"checked_at": R.now.isoformat(), "orders": len({s.order_id for s, _ in S}), "conflicts": out, "note": "Nothing was moved or cancelled. Plan the order again, or change the set-up."}


def say(t: datetime) -> str:
    return f"{day(t)}, {t:%H:%M}"


def materials(db: Session, dataset_id: int | None, plants: tuple | None = None, money: bool = True, R: pl.Resources | None = None) -> dict:
    """For each plant and material: on hand, reserved, safety stock, free, on its way, and when it runs below the order point."""
    ds = an.resolve_dataset(db, dataset_id)
    R, name = R or pl.load(db, ds.id), pl.plants_known(db)
    today = R.now.date()
    from ..models import MaterialPolicy
    order_at = {(x.plant_id, x.material_id): x.reorder_point for x in db.scalars(select(MaterialPolicy).where(MaterialPolicy.active.is_(True)))}
    if not R.materials:
        from ..models import Material
        R.materials = {x.id: x for x in db.scalars(select(Material).where(Material.active.is_(True)))}
    out = []
    for (pid, m) in sorted({*R.lots, *R.reserved, *R.waiting}, key=lambda k: (name.get(k[0], ""), k[1])):
        if m not in R.materials or (plants is not None and pid not in plants):
            continue
        L, mat = R.lots.get((pid, m), ()), R.materials[m]
        usable, expired = sum(x[2] for x in L if not x[3] and x[0] > today), sum(x[2] for x in L if x[0] <= today)
        res, safe, come = sum(q for _, q in R.reserved.get((pid, m), ())), R.safety.get((pid, m), 0.0), sum(x[2] for x in L if x[3])
        free = usable - res - safe
        out.append({"plant_id": pid, "plant": name.get(pid), "material_id": m, "code": mat.code, "material": mat.name, "unit": mat.unit, "on_hand": usable, "expired": expired, "reserved": res, "safety_stock": safe, "free": free, "confirmed_incoming": come,
                    "not_usable": R.waiting.get((pid, m), 0.0), "counted_on": R.counted.get((pid, m)) and R.counted[(pid, m)].isoformat(), "reorder_point": order_at.get((pid, m)), "below_reorder": order_at.get((pid, m)) is not None and usable - res + come < order_at[(pid, m)],
                    "short": free < -1e-6, "value": usable * mat.unit_cost if money and mat.unit_cost is not None else None, "is_demo": mat.is_demo, "lead_days": mat.lead_days, "supplier": mat.supplier})
    return {"today": today.isoformat(), "rows": out, "short": sum(x["short"] for x in out), "below_reorder": sum(x["below_reorder"] for x in out), "note": "Reserved material is set aside for approved orders. It is used up only when the next count says so. Nothing is ordered by this app."}
