"""Freight engine. One source of truth for plant -> destination cost and transit time.

A stored lane (contracted / measured terms) always wins. Next comes a published market price for that route (public_rates.py), unless it is
switched off. Otherwise the lane is ESTIMATED from coordinates with the configurable assumptions below. Neither of the two is a contract, and
both are labelled everywhere. No live freight price is ever implied.
"""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Destination, LogisticsLane, Plant, PlantProfile, ProductEconomics, Setting
from . import public_rates as pr
from .analytics import ApiError

DEFAULTS = {"road_factor": 1.3, "rate_per_truck_km": 55.0, "loading_per_truck": 3500.0, "km_per_day": 450.0,
            "order_setup_cost": 15000.0}
LOCAL_KM = 30.0       # a delivery inside the plant's own city is still a truck trip
LABELS = {"road_factor": "Road distance / straight-line distance", "rate_per_truck_km": "Freight rate (₹ per truck-km)",
          "loading_per_truck": "Loading and unloading (₹ per truck)", "km_per_day": "Truck distance per day (km)",
          "order_setup_cost": "Fixed cost each time a plant is added to an order (₹)"}


def D(v) -> Decimal:
    return Decimal(str(v))


def money(v) -> Decimal:
    return D(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def get_assumptions(db: Session) -> dict:
    row = db.get(Setting, "logistics")
    return {**DEFAULTS, **({k: float(v) for k, v in row.value.items() if k in DEFAULTS} if row else {})}


def public_on(db: Session) -> bool:
    row = db.get(Setting, "public_rates")
    return bool((row.value if row else {}).get("on", True))


def set_public(db: Session, on: bool) -> bool:
    db.merge(Setting(key="public_rates", value={"on": bool(on)})); db.commit()
    return on


def set_assumptions(db: Session, values: dict) -> dict:
    new = {**get_assumptions(db), **{k: float(v) for k, v in values.items() if k in DEFAULTS}}
    if any(v < 0 or not math.isfinite(v) for v in new.values()) or new["km_per_day"] <= 0 or new["road_factor"] < 1:
        raise ApiError(422, "bad_assumption", "Assumptions cannot be negative; km per day must be above 0 and the road factor at least 1.")
    row = db.get(Setting, "logistics")
    if row:
        row.value = new
    else:
        db.add(Setting(key="logistics", value=new))
    db.commit()
    return new


def haversine(a_lat, a_lon, b_lat, b_lon) -> float:
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b_lon - a_lon) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def lanes_to(db: Session, dest: Destination) -> dict[int, dict]:
    """Lane terms per plant id. Plants without a stored lane or coordinates are absent (never guessed)."""
    return _lanes(dest, get_assumptions(db), db.scalars(select(PlantProfile)).all(), db.scalars(select(LogisticsLane).where(LogisticsLane.destination_id == dest.id)), public_on(db))


def all_lanes(db: Session) -> dict[int, dict[int, dict]]:
    """lanes_to for every destination, with four queries in total instead of four per destination."""
    a, pf, stored, pub = get_assumptions(db), db.scalars(select(PlantProfile)).all(), {}, public_on(db)
    for ln in db.scalars(select(LogisticsLane)):
        stored.setdefault(ln.destination_id, []).append(ln)
    return {d.id: _lanes(d, a, pf, stored.get(d.id, ()), pub) for d in db.scalars(select(Destination))}


def _lanes(dest: Destination, a: dict, profiles, stored, public: bool = False) -> dict[int, dict]:
    """distance_km belongs to the freight price. road_km is the best distance known for the route, whichever price is used; CO2 is worked out from it."""
    out = {}
    for pf in profiles:
        if pf.latitude is None or pf.longitude is None:
            continue
        known = pr.find(pf.latitude, pf.longitude, dest.latitude, dest.longitude)
        found = known if public else None
        if found:
            km, rupees, kind, note = found
            out[pf.plant_id] = {"mode": "Road", "distance_km": float(km), "road_km": float(km), "freight_per_truck": money(rupees), "loading_per_truck": money(a["loading_per_truck"]), "transit_days": max(1, math.ceil(km / a["km_per_day"])),
                                "data_class": "public", "source": f"{'Published' if kind == 'near' else 'Worked out from published'} market prices, {pr.READ_ON}. {note}"}
            continue
        km = haversine(pf.latitude, pf.longitude, dest.latitude, dest.longitude) * a["road_factor"]
        km = max(km, LOCAL_KM)
        out[pf.plant_id] = {"mode": "Road", "distance_km": km, "road_km": float(known[0]) if known else km, "freight_per_truck": money(km * a["rate_per_truck_km"]),
                            "loading_per_truck": money(a["loading_per_truck"]), "transit_days": max(1, math.ceil(km / a["km_per_day"])),
                            "data_class": "estimated", "source": "Estimated from coordinates and freight assumptions"}
    for ln in stored:
        out[ln.plant_id] = {"mode": ln.mode, "distance_km": ln.distance_km, "road_km": ln.distance_km, "freight_per_truck": money(ln.freight_per_truck),
                            "loading_per_truck": money(ln.loading_per_truck), "transit_days": ln.transit_days,
                            "data_class": ln.data_class, "source": ln.source or "Stored lane"}
    return out


def economics(db: Session, product_id: int) -> dict:
    return _economics(db.get(ProductEconomics, product_id))


def all_economics(db: Session) -> dict[int, dict]:
    return {e.product_id: _economics(e) for e in db.scalars(select(ProductEconomics))}


def _economics(e: ProductEconomics | None) -> dict:
    return {"price": D(e.net_selling_price) if e and e.net_selling_price is not None else None,
            "units_per_truck": e.units_per_truck if e and e.units_per_truck else None,
            "data_class": e.data_class if e else None, "source": e.source if e else None}


NO_ECONOMICS = _economics(None)


def full_truck_cost_per_unit(lane: dict, units_per_truck: int) -> float:
    return float((lane["freight_per_truck"] + lane["loading_per_truck"]) / units_per_truck)


def lane_matrix(db: Session) -> dict:
    plants = {p.id: p.name for p in db.scalars(select(Plant).where(Plant.status != "Archived"))}
    rows, lanes = [], all_lanes(db)
    for d in db.scalars(select(Destination).order_by(Destination.name)):
        for pid, ln in lanes[d.id].items():
            if pid in plants:
                rows.append({"plant_id": pid, "plant": plants[pid], "destination_id": d.id, "destination": d.name,
                             **{k: (float(v) if isinstance(v, Decimal) else v) for k, v in ln.items()}})
    return {"lanes": rows, "assumptions": get_assumptions(db), "labels": LABELS, "defaults": DEFAULTS, "public_rates": public_on(db), "public_read_on": pr.READ_ON}
