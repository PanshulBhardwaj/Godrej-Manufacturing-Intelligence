"""How complete the company's set-up is, and what the missing parts would add. Also the example set-up for the demo plants."""
from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (AuditLog, LabourNeed, LineProduct, LogisticsLane, Material, MaterialIncoming, MaterialLot, MaterialPolicy, Plant, PlantProduct, Product, ProductEconomics, ProductionLine,
                      Recipe, RecipeItem, StaffGroup, WorkShift, Changeover, LineStop)
from . import allocation as al
from . import analytics as an
from . import bizcal, planner
from .analytics import ApiError
from .feasible import STALE_DAYS, names


def report(db: Session, dataset_id: int | None = None, plants: tuple | None = None) -> dict:
    """For each plant: every part, how much of it is there, what is missing, and what it is needed for. Counts only what is on file."""
    ds, today = an.resolve_dataset(db, dataset_id), bizcal.today()
    P = [p for p in db.scalars(select(Plant).where(Plant.status == "Operational").order_by(Plant.name)) if plants is None or p.id in plants]
    has = {r[0] for r in db.execute(select(PlantProduct.plant_id).where(PlantProduct.is_compatible.is_(True)).distinct())}
    prod = dict(db.execute(select(Product.id, Product.name)).all())
    R = planner.load(db, ds.id)
    econ = {e.product_id: e for e in db.scalars(select(ProductEconomics))}
    lanes = {i for i, in db.execute(select(LogisticsLane.plant_id).where(LogisticsLane.data_class == "actual").distinct())}
    mine: dict[int, set] = {}
    for a, b in db.execute(select(PlantProduct.plant_id, PlantProduct.product_id).where(PlantProduct.is_compatible.is_(True), PlantProduct.approval_status == "Approved")):
        mine.setdefault(a, set()).add(b)
    out = []
    for p in P:
        if p.id not in has:
            continue
        lines, want = [l for l in R.lines.values() if l.plant_id == p.id], mine.get(p.id, set())
        on = {x for l in lines for x in R.makes.get(l.id, ())}
        pairs = [(l.id, a, b) for l in lines for a in R.makes[l.id] for b in R.makes[l.id] if a != b]
        known = [t for t in pairs if planner.change(R, *t)[2]]
        rec = {x: planner.recipe_for(R, p.id, today, product=x) for x in want}
        mats = {it.material_id for r in rec.values() if r for it in R.items.get(r.id, ())}
        counts = {m: R.counted.get((p.id, m)) for m in mats}
        fresh = [m for m, d in counts.items() if d and (today - d).days <= STALE_DAYS]
        crews = [x for x in want if any(l for l in lines if x in R.makes[l.id]) and all(any(n.line_id in (None, l.id) for n in R.needs.get(x, ())) for l in lines if x in R.makes[l.id])]
        part = lambda key, title, done, total, missing, use, lst: {"key": key, "title": title, "done": done, "total": total, "complete": total > 0 and done >= total, "missing": missing, "needed_for": use, "list": lst}
        lack = lambda s: names(prod[x] for x in s)
        parts = [
            part("limits", "Daily limits", int(bool(p.registered_capacity_units_per_day)), 1, "" if p.registered_capacity_units_per_day else "The total daily limit of the plant.", "Free capacity by day", "plants"),
            part("lines", "Lines and their products", len(want & on), len(want) or 1, f"No line for {lack(want - on)}." if want - on else "", "Hour-by-hour plans", "line-products"),
            part("shifts", "Shifts", int(bool(R.shifts.get(p.id))), 1, "" if R.shifts.get(p.id) else "Start, end and breaks of every shift.", "Hour-by-hour plans, and the hours left today", "shifts"),
            part("changeovers", "Changeover times", len(known) if pairs else int(bool(lines)), len(pairs) or 1, "" if (pairs and len(known) == len(pairs)) or (lines and not pairs) else f"{len(pairs) - len(known)} of {len(pairs)} changes between products." if pairs else "Needs the lines first.", "Time lost between products", "changeovers"),
            part("recipes", "Approved recipes", sum(1 for r in rec.values() if r), len(want) or 1, f"No approved recipe for {lack(x for x, r in rec.items() if not r)}." if any(not r for r in rec.values()) else "", "Raw material checks", "recipes"),
            part("stock", "Material counts of the last week", len(fresh), len(mats) or 1, "Needs the recipes first." if not mats else f"{len(mats) - len(fresh)} of {len(mats)} materials have no count from the last {STALE_DAYS} days." if len(fresh) < len(mats) else "", "Raw material checks", "stock"),
            part("people", "People and crews", int(bool(R.staff.get(p.id))) + len(crews), 1 + (len(want) or 1), " ".join(x for x in ("" if R.staff.get(p.id) else "People per shift.", f"Crew for {lack(want - set(crews))}." if want - set(crews) else "") if x), "People checks", "people"),
            part("freight", "Contracted freight", int(p.id in lanes), 1, "" if p.id in lanes else "Only published or estimated truck prices are on file.", "Delivered cost", "logistics"),
        ]
        out.append({"plant_id": p.id, "plant": p.name, "is_demo": p.is_demo, "parts": parts, "complete": sum(x["complete"] for x in parts), "of": len(parts), "percent": round(100 * sum(min(1, x["done"] / x["total"]) for x in parts) / len(parts)),
                    "level": "Hour by hour, with materials and people" if all(x["complete"] for x in parts if x["key"] in ("lines", "shifts", "changeovers", "recipes", "stock", "people")) else "Hour by hour" if on and R.shifts.get(p.id) else "By day"})
    book, prices = al.book_complete(db, ds.id), [prod[x] for x in {y for v in mine.values() for y in v} if not (econ.get(x) and econ[x].net_selling_price)]
    trucks = [prod[x] for x in {y for v in mine.values() for y in v} if not (econ.get(x) and econ[x].units_per_truck)]
    company = [{"key": "book", "title": "Order book", "complete": book, "missing": "" if book else "Say that all open orders are in the app. Until then the load of the plants is estimated.", "list": "orders"},
               {"key": "closed", "title": "Company holidays", "complete": bool(bizcal.closed(db)), "missing": "" if bizcal.closed(db) else "No holidays are entered, so every Monday to Saturday counts as a working day.", "list": "calendar"},
               {"key": "prices", "title": "Selling prices", "complete": not prices, "missing": f"No price for {names(prices)}." if prices else "", "list": "prices"},
               {"key": "trucks", "title": "Units per truck", "complete": not trucks, "missing": f"Not set for {names(trucks)}. These products cannot be planned." if trucks else "", "list": "prices"}]
    demo = {t.__tablename__: db.scalar(select(func.count(t.id)).where(t.is_demo.is_(True), t.active.is_(True))) or 0 for t in EXAMPLE}
    every = [x for o in out for x in o["parts"]]
    return {"dataset": {"id": ds.id, "name": ds.name}, "plants": out, "company": company, "example_loaded": sum(demo.values()) > 0, "example_possible": any(o["is_demo"] for o in out),
            "percent": round(100 * (sum(min(1, x["done"] / x["total"]) for x in every) + sum(c["complete"] for c in company)) / (len(every) + len(company))) if every else 0}


# ---------------- example set-up ----------------
EXAMPLE = (MaterialLot, MaterialIncoming, MaterialPolicy, RecipeItem, Recipe, Material, LabourNeed, StaffGroup, LineStop, Changeover, LineProduct, WorkShift, ProductionLine)
ITEMS = {"liquid": [("perfume", "Perfume oil (example)", "raw", "kg", .004, 950.0, 21), ("base", "Base material (example)", "raw", "kg", .12, 62.0, 10)], "pack": [("pack", "Primary pack (example)", "packaging", "pcs", 1.0, 2.4, 14), ("carton", "Shipping carton (example)", "packaging", "pcs", 1 / 24, 18.0, 7)]}


def example(db: Session, dataset_id: int | None, actor: str) -> dict:
    """Made-up lines, shifts, recipes, stock and people for the DEMO plants, so the hour-by-hour planning can be tried. Never for a real plant.

    The speeds follow from the demo capacity already on file. Everything is marked as an example and can be taken out in one step."""
    from ..config import get_settings
    if get_settings().production:
        raise ApiError(409, "no_demo_data", "Example data cannot be added on a pilot or production system.")
    ds = an.resolve_dataset(db, dataset_id)
    if ds.data_type != "simulated":
        raise ApiError(409, "real_data", "The example set-up is only for simulated data. It is not mixed with your own.")
    P = db.scalars(select(Plant).where(Plant.is_demo.is_(True), Plant.status == "Operational").order_by(Plant.id)).all()
    if not P:
        raise ApiError(409, "no_demo_plants", "There are no demo plants.")
    if db.scalar(select(func.count(ProductionLine.id)).where(ProductionLine.plant_id.in_([p.id for p in P]), ProductionLine.active.is_(True))):
        raise ApiError(409, "already_there", "Some demo plants already have lines. Remove the example first, or change the lines yourself.")
    today, who = bizcal.today(), dict(is_demo=True, updated_by=actor)
    add = lambda x: (db.add(x), db.flush(), x)[2]
    codes = {m.code: m for m in db.scalars(select(Material))}

    def mat(prefix, code, name, cat, unit, cost, lead):
        k = f"EX-{prefix}-{code}".upper()
        m = codes.get(k)
        if m is None:
            m = codes[k] = add(Material(code=k, name=name, category=cat, unit=unit, unit_cost=cost, lead_days=lead, supplier="Example supplier", **who))
        m.active = True
        return m
    prods, recipes = {p.id: p for p in db.scalars(select(Product))}, {}
    for p in P:
        make = db.scalars(select(PlantProduct).where(PlantProduct.plant_id == p.id, PlantProduct.is_compatible.is_(True), PlantProduct.approval_status == "Approved", PlantProduct.daily_capacity_units.is_not(None)).order_by(PlantProduct.product_id)).all()
        if not make:
            continue
        for name, a, b, br in (("Morning", "06:00", "14:00", "10:00-10:30"), ("Evening", "14:00", "22:00", "18:00-18:30")):
            old = db.scalar(select(WorkShift).where(WorkShift.plant_id == p.id, WorkShift.name == name, WorkShift.is_demo.is_(True)))
            s = old or WorkShift(plant_id=p.id, name=name, **who)
            s.start, s.end, s.breaks, s.weekdays, s.rate_pct, s.overtime, s.active = a, b, br, "Mon Tue Wed Thu Fri Sat", 100, False, True
            add(s)
            add(StaffGroup(plant_id=p.id, shift_id=s.id, skill="Operator", people=6 * len(make), absent=1, **who))
        for i, c_ in enumerate(make, 1):
            code = f"L{i}"
            l = db.scalar(select(ProductionLine).where(ProductionLine.plant_id == p.id, ProductionLine.code == code)) or ProductionLine(plant_id=p.id, code=code, **who)
            l.name, l.active, l.is_demo = f"Line {i} (example)", True, True
            add(l)
            for other in {c_.product_id, make[i % len(make)].product_id}:              # its own product, and the next one as a second choice
                cap = next(x.daily_capacity_units for x in make if x.product_id == other)
                lp = db.scalar(select(LineProduct).where(LineProduct.line_id == l.id, LineProduct.product_id == other)) or LineProduct(line_id=l.id, product_id=other, **who)
                lp.units_per_hour, lp.efficiency_pct, lp.active, lp.can_pause = round(cap / 15 * (1 if other == c_.product_id else .5), 1), 100, True, True      # two shifts of 7.5 hours give the daily figure on file
                add(lp)
            if i == 1:
                d = datetime.combine(today + timedelta(days=9), time(6))
                add(LineStop(line_id=l.id, starts_at=d, ends_at=d + timedelta(hours=8), kind="maintenance", reason="Example service", **who))
            for t in {c_.product_id}:
                if t not in recipes:
                    pr = prods[t]
                    r = db.scalar(select(Recipe).where(Recipe.product_id == t, Recipe.is_demo.is_(True), Recipe.version == "example-1"))
                    if r is None:
                        r = add(Recipe(product_id=t, version="example-1", output_quantity=1000, output_is="made", status="approved", **who))
                    r.active, r.status = True, "approved"
                    recipes[t] = r
                    db.query(RecipeItem).filter(RecipeItem.recipe_id == r.id).update({"active": False})
                    for group in ITEMS.values():
                        for k, nm, cat, u, per, cost, lead in group:
                            m = mat(pr.code if cat == "packaging" and k == "pack" else "ALL", k, f"{nm[:-10]} {pr.name} (example)" if k == "pack" else nm, cat, u, cost, lead)
                            add(RecipeItem(recipe_id=r.id, material_id=m.id, quantity=round(per * 1000, 4), unit=u, loss_pct=1, **who))
                    add(LabourNeed(product_id=t, skill="Operator", people=5, **who))
        use: dict[int, float] = {}
        for c_ in make:
            for it in db.scalars(select(RecipeItem).where(RecipeItem.recipe_id == recipes[c_.product_id].id, RecipeItem.active.is_(True))):
                use[it.material_id] = use.get(it.material_id, 0) + it.quantity / 1000 * c_.daily_capacity_units
        for m, n in use.items():                                                     # three weeks on hand, one confirmed delivery on its way
            add(MaterialLot(dataset_id=ds.id, material_id=m, plant_id=p.id, batch="EX-1", quantity=round(n * 18), counted_on=today, status="released", **who))
            add(MaterialIncoming(dataset_id=ds.id, material_id=m, plant_id=p.id, quantity=round(n * 12), due_on=today + timedelta(days=12), confirmed=True, reference="EXAMPLE", **who))
            old = db.scalar(select(MaterialPolicy).where(MaterialPolicy.material_id == m, MaterialPolicy.plant_id == p.id)) or MaterialPolicy(material_id=m, plant_id=p.id, **who)
            old.safety_stock, old.reorder_point, old.active = round(n * 2), round(n * 7), True
            add(old)
    add(Changeover(minutes=45, cost=2500, note="Example: any product to any other", **who))
    db.add(AuditLog(action="setup_example_added", detail={"dataset_id": ds.id, "plants": len(P)}, actor=actor)); db.commit()
    return report(db, ds.id)


def remove_example(db: Session, dataset_id: int | None, actor: str) -> dict:
    """Switches the example records off. Orders that were planned with them keep their history."""
    n = 0
    for t in EXAMPLE:
        n += db.query(t).filter(t.is_demo.is_(True), t.active.is_(True)).update({"active": False}, synchronize_session=False)
    db.add(AuditLog(action="setup_example_removed", detail={"records": n}, actor=actor)); db.commit()
    return report(db, dataset_id)
