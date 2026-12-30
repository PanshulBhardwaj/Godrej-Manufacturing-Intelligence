"""The answers worked out as soon as the app starts, so that the first click does not have to wait for them.
Only while sign-in is off. With sign-in on, what a person may see is not known before they arrive."""
from datetime import timedelta

from sqlalchemy import select

from .database import SessionLocal
from .models import Dataset, Destination, Product
from .routers import analytics as a, enterprise as e, ops as o, rootcause as r
from .services import access, plain, rootcause as rc
from .services.analytics import Filters
from .services.automation import today
from .services.dashboard_causes import options


def first():
    with SessionLocal() as db:
        if access.get_policy(db)["enabled"]:
            return
        who = access.resolve(db, None, None)
        ds = db.scalar(select(Dataset.id).order_by(Dataset.created_at.desc(), Dataset.id.desc()).limit(1))
        if ds is None:
            return
        cities = db.scalars(select(Destination).order_by(Destination.name)).all()
        city = next((c.id for c in cities if c.name == "Delhi"), cities[0].id if cities else None)
        products = db.scalars(select(Product.id).order_by(Product.name)).all()[:6]
    f = lambda: Filters(ds, scope=who.plants, hide=who.hide)
    g = rc.F(ds, scope=who.plants, data=who.data)
    yield a.simple_home, {"lang": "en", "f": f()}, who
    yield a.simple_first_page, {"lang": "en", "f": f()}, who
    if city:
        for p in products:
            yield e.evaluate, {"b": e.AllocateIn(dataset_id=ds, product_id=p, destination_id=city, quantity=50000, start_date=today() + timedelta(1), due_date=today() + timedelta(30))}, who
    for k in plain.TILES:
        yield a.simple_tile, {"key": k, "lang": "en", "f": f()}, who
    yield r.options, {"f": g}, who
    with SessionLocal() as db:
        x = options(db, g)
    from dataclasses import replace
    from datetime import date
    if x.get("detail_from"):
        yield r.overview, {"f": replace(g, date_from=date.fromisoformat(x["detail_from"]), date_to=date.fromisoformat(x["detail_to"]))}, who
    for k in plain.PAGES:
        yield a.simple_page, {"key": k, "lang": "en", "f": f()}, who
    for area, k in (("delivery", "late"), ("quality", "rejects"), ("machines", "stops")):          # the page behind each of the three tiles
        with SessionLocal() as db:
            to = plain.tile(db, f(), k).get("to")
        if to:
            yield a.simple_why, {"plant_id": int(to.split("/")[2]), "area": area, "lang": "en", "f": f()}, who
    yield a.rankings, {"compare_previous": True, "f": f()}, who
    yield a.overview, {"f": f()}, who
    yield a.products, {"f": f()}, who
    yield o.get_demand, {"dataset_id": ds}, who
    yield o.get_manpower, {k: None for k in ("plant_ids", "states", "departments", "categories", "date_from", "date_to")} | {"dataset_id": ds}, who
    yield o.sustainability, {"dataset_id": ds}, who
    yield o.invest_start, {"f": Filters(ds, scope=who.plants)}, who
    yield e.profit_opportunities, {"f": Filters(ds, scope=who.plants)}, who
