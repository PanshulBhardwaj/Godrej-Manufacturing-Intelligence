"""Replay of past orders: what would this app have advised on the day, and what would that have cost?

For every past order, in the order of the decisions:
  1. ADVICE   made with what was known the day before: records up to that day, and the earlier orders of this replay. Nothing later is read.
  2. PRICE    afterwards, both choices, the real one and the advised one, are priced in the same way: what each plant really spent and rejected
              in the weeks after the decision, and the same truck prices for both.
A result can be worse than what people did. Those are counted and shown like the others.

What cannot be known is said and never filled in: an order whose advised plant made nothing in those weeks cannot be priced, and is left out."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, time, timedelta

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AuditLog, Destination, PastOrder, Plant, Product, ReplayRun
from . import allocation as al
from . import analytics as an
from . import bizcal, logistics as lg, planner
from .analytics import ApiError
from .solver import SOLVED
from .worlds import World

MOST, AFTER, LOOKBACK = 400, 28, 90


def _after(df: pd.DataFrame, plant: int, product: int, d: date) -> tuple | None:
    """(cost per made unit, share accepted) a plant really had for the product in the weeks from day d on. None if it is not on record."""
    g = df[(df.plant_id == plant) & (df.product_id == product) & (df.date >= pd.Timestamp(d)) & (df.date < pd.Timestamp(d + timedelta(days=AFTER)))]
    c, r = g[g.total_cost.notna() & (g.produced_qty > 0)], g[g.rejected_qty.notna() & (g.produced_qty > 0)]
    if c.produced_qty.sum() <= 0 or r.produced_qty.sum() <= 0:
        return None
    acc = 1 - float(r.rejected_qty.sum()) / float(r.produced_qty.sum())
    return (float(c.total_cost.sum()) / float(c.produced_qty.sum()), acc) if acc > 0 else None


def run(db: Session, dataset_id: int | None, actor: str | None = None, all_orders: bool = False, objective: str = "landed", keep: bool = True) -> dict:
    """all_orders: the list holds every order of the period. Then only these orders use capacity; otherwise the usual load of the plants is taken off too."""
    ds = an.resolve_dataset(db, dataset_id)
    P = db.scalars(select(PastOrder).where(PastOrder.dataset_id == ds.id, PastOrder.active.is_(True)).order_by(PastOrder.decided_on, PastOrder.id)).all()
    if not P:
        raise ApiError(422, "no_orders", "There are no past orders to replay. Import them under Set-up, “Past orders”.")
    if len(P) > MOST:
        raise ApiError(422, "too_many", f"{len(P)} orders are too many for one replay. The most is {MOST}. Switch off the older ones.")
    df, _ = an.load_frame(db, an.Filters(dataset_id=ds.id))
    if df.empty:
        raise ApiError(422, "no_history", "The dataset has no production records.")
    first, prod, city, plant = df.date.min().date(), dict(db.execute(select(Product.id, Product.name)).all()), dict(db.execute(select(Destination.id, Destination.name)).all()), planner.plants_known(db)
    bizcal.use(db)
    closed = frozenset(date.fromisoformat(d) for d in bizcal.closed(db))
    setup, book, rows, skipped = float(lg.get_assumptions(db)["order_setup_cost"]), {}, [], []
    econ = {i: lg.economics(db, i) for i in {o.product_id for o in P}}
    lanes = {i: lg.lanes_to(db, db.get(Destination, i)) for i in {o.destination_id for o in P}}

    def value(split: dict[int, int], o: PastOrder) -> dict | None:
        upt, out = econ[o.product_id]["units_per_truck"], {"making": 0.0, "rejects": 0.0, "freight": 0.0, "setup": 0.0}
        for pid, n in split.items():
            x, lane = _after(df, pid, o.product_id, o.decided_on), lanes[o.destination_id].get(pid)
            if x is None or lane is None:
                return None
            out["making"] += x[0] * n; out["rejects"] += x[0] * n / x[1] - x[0] * n
            out["freight"] += math.ceil(n / upt) * float(lane["freight_per_truck"] + lane["loading_per_truck"]); out["setup"] += setup
        return {**out, "total": sum(out.values())}
    for o in P:
        name = {"reference": o.reference, "decided_on": o.decided_on.isoformat(), "product": prod.get(o.product_id), "destination": city.get(o.destination_id), "quantity": o.quantity, "actual_plant": plant.get(o.plant_id)}
        skip = lambda why: skipped.append({**name, "reason": why})
        known = o.decided_on - timedelta(days=1)
        if (known - first).days + 1 < 30:
            skip("There are less than 30 days of records before the decision."); continue
        W = World(planner.Resources(now=datetime.combine(o.decided_on, time()), company_closed=closed), book, today=o.decided_on, history=(max(first, known - timedelta(days=LOOKBACK - 1)), known), complete=all_orders, brief=True)
        try:
            r = al.allocate(db, {"dataset_id": ds.id, "product_id": o.product_id, "destination_id": o.destination_id, "quantity": o.quantity, "start_date": o.decided_on, "due_date": o.due_date, "objective": objective}, sim=W)
        except ApiError as e:
            skip(e.message); continue
        if r["status"] not in SOLVED:
            skip("Advice of the app: not possible in time. " + (r.get("message") or "")); continue
        W.add(o.product_id, r, -o.id)                      # the next advice has to go around this one
        book = W.book
        advised = {x["plant_id"]: x["units"] for x in r["plan"]["rows"]}
        real = {o.plant_id: o.quantity}
        a, b = value(real, o), value(advised, o)
        if a is None or b is None:
            skip(f"{'The plant that made it' if a is None else 'The plant the app would have chosen'} has no cost or reject records for this product in the {AFTER} days after the decision, so it cannot be priced."); continue
        diff = a["total"] - b["total"]
        real_total = (float(o.making_cost) + float(o.freight_cost)) if o.making_cost is not None and o.freight_cost is not None else None
        rows.append({**name, "advised": {plant[k]: n for k, n in advised.items()}, "same": advised == real, "actual_cost": a, "advised_cost": b, "saving": diff, "expected_then": r["plan"]["landed"], "outcome": "same" if advised == real else "cheaper" if diff > .001 * a["total"] else "dearer" if diff < -.001 * a["total"] else "equal",
                     "booked_cost": real_total, "due_date": o.due_date and o.due_date.isoformat(), "delivered_on": o.delivered_on and o.delivered_on.isoformat(), "advised_delivery": str(r["plan"]["delivery_date"])[:10], "late": None if not (o.due_date and o.delivered_on) else o.delivered_on > o.due_date,
                     "known_until": known.isoformat()})
    if not rows:
        raise ApiError(422, "nothing_to_compare", "No order could be compared. " + (skipped[0]["reason"] if skipped else ""))
    out = an._clean({"dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "summary": _sum(rows, len(P), skipped), "by_month": _months(rows), "rows": rows, "skipped": skipped, "limits": _limits(ds, all_orders, rows)})
    if keep:
        x = ReplayRun(dataset_id=ds.id, created_by=actor, settings={"all_orders": all_orders, "objective": objective}, result=out); db.add(x); db.commit()
        out = {**out, "id": x.id, "created_at": x.created_at.isoformat(), "created_by": actor, "settings": x.settings}
    return out


def _sum(rows, n, skipped) -> dict:
    a, b = sum(r["actual_cost"]["total"] for r in rows), sum(r["advised_cost"]["total"] for r in rows)
    cnt = lambda k: sum(r["outcome"] == k for r in rows)
    booked = [r for r in rows if r["booked_cost"]]
    err = [(r["actual_cost"]["total"] - setup_of(r)) / r["booked_cost"] - 1 for r in booked]
    late = [r for r in rows if r["late"] is not None]
    guess = [r["expected_then"] / r["advised_cost"]["total"] - 1 for r in rows if r["advised_cost"]["total"]]
    days = (date.fromisoformat(max(r["decided_on"] for r in rows)) - date.fromisoformat(min(r["decided_on"] for r in rows))).days + 1
    return {"days": days, "saving_a_year": (a - b) * 365 / days if days >= 90 else None, "orders": n, "compared": len(rows), "left_out": len(skipped), "actual_cost": a, "advised_cost": b, "saving": a - b, "saving_pct": (a - b) / a if a else None, "gained": sum(r["saving"] for r in rows if r["outcome"] == "cheaper"), "lost": sum(r["saving"] for r in rows if r["outcome"] == "dearer"),
            "same": cnt("same"), "equal": cnt("equal"), "cheaper": cnt("cheaper"), "dearer": cnt("dearer"), "late": sum(r["late"] for r in late), "late_known": len(late),
            "cost_check": {"orders": len(err), "average_error": sum(abs(e) for e in err) / len(err), "bias": sum(err) / len(err)} if err else None,
            "forecast_check": {"orders": len(guess), "average_error": sum(abs(e) for e in guess) / len(guess)} if guess else None, "from": min(r["decided_on"] for r in rows), "to": max(r["decided_on"] for r in rows)}


def setup_of(r) -> float:
    return r["actual_cost"]["setup"]                       # an internal cost of the app's model. The books do not list it with the order


def _months(rows) -> list[dict]:
    m = defaultdict(lambda: [0, 0.0, 0.0])
    for r in rows:
        x = m[r["decided_on"][:7]]; x[0] += 1; x[1] += r["actual_cost"]["total"]; x[2] += r["saving"]
    return [{"month": k, "orders": v[0], "actual_cost": v[1], "saving": v[2]} for k, v in sorted(m.items())]


def _limits(ds, all_orders, rows) -> list[str]:
    out = ["This is a comparison on paper. It is not money that was saved.",
           f"Both choices are priced alike: with what each plant really spent and rejected in the {AFTER} days after the decision, and with the truck prices that are on file today. Old truck prices are not on file.",
           "It assumes that a plant's cost per unit would have stayed the same with more or less work.",
           "The figure for a year is the saving of the period at the same pace. It is shown only for 90 days or more, and no season is taken into account.",
           "Which plants may make a product, and their daily limits, are taken as they are today.",
           "Lines, shifts, material and people of that time are not on file, so they were not checked.",
           "Only the listed orders use capacity, because the list is said to be complete." if all_orders else "The usual load of each plant, from the records before the decision, is taken off its capacity, because the list may not hold every order."]
    if ds.data_type == "simulated":
        out.insert(0, "SIMULATED DATA. This shows how the replay works. It says nothing about real savings.")
    return out


def runs(db: Session, dataset_id: int | None) -> list[dict]:
    ds = an.resolve_dataset(db, dataset_id)
    return [{"id": r.id, "created_at": r.created_at.isoformat(), "created_by": r.created_by, "settings": r.settings, "summary": (r.result or {}).get("summary")} for r in db.scalars(select(ReplayRun).where(ReplayRun.dataset_id == ds.id).order_by(ReplayRun.id.desc()).limit(50))]


def one(db: Session, rid: int) -> dict:
    r = db.get(ReplayRun, rid)
    if r is None:
        raise ApiError(404, "not_found", "This replay does not exist.")
    return {**(r.result or {}), "id": r.id, "created_at": r.created_at.isoformat(), "created_by": r.created_by, "settings": r.settings}


def example_orders(db: Session, dataset_id: int | None, actor: str) -> dict:
    """Made-up past orders for simulated data, so the replay can be tried. The plant of each one follows the split in the simulated records."""
    import random
    ds = an.resolve_dataset(db, dataset_id)
    if ds.data_type != "simulated":
        raise ApiError(409, "real_data", "Example orders are only for simulated data.")
    if db.scalar(select(PastOrder.id).where(PastOrder.dataset_id == ds.id, PastOrder.active.is_(True)).limit(1)):
        raise ApiError(409, "already_there", "There are past orders already.")
    df, _ = an.load_frame(db, an.Filters(dataset_id=ds.id))
    df = df[df.product_id.notna()]
    a, b, rnd, n = df.date.min().date() + timedelta(days=45), min(df.date.max().date() - timedelta(days=AFTER), bizcal.today() - timedelta(days=1)), random.Random(ds.id), 0
    cities = list(db.scalars(select(Destination.id).order_by(Destination.id)))
    ok = set(db.scalars(select(Plant.id)))
    if b <= a or not cities:
        raise ApiError(422, "too_little_history", "There are too few records for example orders.")
    trucks = {i: lg.economics(db, int(i))["units_per_truck"] for i in df.product_id.unique()}
    for i in range(60):
        d = a + timedelta(days=round((b - a).days * i / 60))
        g = df[(df.date >= pd.Timestamp(d - timedelta(days=30))) & (df.date < pd.Timestamp(d))].groupby(["product_id", "plant_id"]).produced_qty.sum()
        g = [(k, float(v)) for k, v in g.items() if trucks.get(k[0]) and k[1] in ok]
        if not g:
            continue
        pr, pl = rnd.choices(g, weights=[v for _, v in g])[0][0]
        db.add(PastOrder(dataset_id=ds.id, reference=f"EXAMPLE-{i + 1:03d}", decided_on=d, product_id=int(pr), plant_id=int(pl), destination_id=rnd.choice(cities), quantity=max(1, round(trucks[pr] * rnd.uniform(.6, 4))), due_date=d + timedelta(days=rnd.choice([14, 21, 30])), is_demo=True, updated_by=actor)); n += 1
    db.add(AuditLog(action="example_orders_added", detail={"dataset_id": ds.id, "records": n}, actor=actor)); db.commit()
    return {"added": n}
