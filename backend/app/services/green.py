"""Sustainability: energy, carbon, water and waste, from measured readings only.

Boundary: what each plant burned or bought (fuel, grid electricity) and trucks from plant to customer. Purchased materials, packaging, staff
travel and product use are outside it, and every answer says so. Factors turn readings into CO2; they are settings with a named source.
Nothing here claims compliance with any standard.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..models import CustomerOrder, EnvironmentRecord, Plant, ProductionRecord, Setting
from . import analytics as an
from . import logistics as lg
from .allocation import inr
from .analytics import ApiError

FACTORS = {"grid_kg_per_kwh": (0.727, "Grid electricity, kg CO₂ per kWh", "Central Electricity Authority CO₂ Baseline Database, version 20.0, 2023-24 average including renewables. Newer versions exist: check cea.nic.in."),
           "diesel_kg_per_l": (2.68, "Diesel, kg CO₂ per litre", "Typical published value. Replace it with the one your auditor uses."), "gas_kg_per_m3": (1.9, "Natural gas, kg CO₂ per m³", "Typical published value. Replace it with the one your auditor uses."),
           "coal_kg_per_kg": (1.7, "Coal, kg CO₂ per kg", "Typical for Indian coal; varies a lot by grade. Replace it with your fuel's value."), "truck_kg_per_km": (0.9, "Truck, kg CO₂ per km", "Estimate: about 3 km per litre of diesel, one way, full truck.")}
READ = ["electricity_kwh", "renewable_kwh", "diesel_l", "gas_m3", "coal_kg", "water_m3", "water_recycled_m3", "waste_kg", "waste_recycled_kg"]
MEASURES = {"energy": ("Energy per unit", "kWh", -1, 3), "co2": ("CO₂ per unit", "kg", -1, 3), "water": ("Water per unit", "litres", -1, 2), "waste": ("Waste per unit", "g", -1, 1), "renewable": ("Renewable electricity", "%", 1, 1), "water_recycled": ("Water recycled", "%", 1, 1), "waste_recycled": ("Waste recycled", "%", 1, 1), "material": ("Material used well", "%", 1, 1)}
MODE = {"mode": "profit", "carbon_price": 2000.0}
OUTSIDE = "Counted: electricity and fuel at the plants, and trucks to customers where shown. Not counted: purchased materials, packaging and product use."


def factors(db: Session) -> dict:
    row = db.get(Setting, "emission_factors")
    v = row.value if row else {}
    return {k: {"value": float(v.get(k, {}).get("value", d)), "label": lab, "source": v.get(k, {}).get("source", src), "changed": k in v} for k, (d, lab, src) in FACTORS.items()}


def set_factors(db: Session, new: dict) -> dict:
    cur = {k: {"value": x["value"], "source": x["source"]} for k, x in factors(db).items() if x["changed"]}
    for k, x in new.items():
        if k not in FACTORS or not isinstance(x, dict) or not str(x.get("source", "")).strip():
            raise ApiError(422, "bad_factor", "Every factor needs a value and its source.")
        v = x.get("value")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v) or not 0 <= v <= 20:
            raise ApiError(422, "bad_factor", "A factor must be between 0 and 20.")
        cur[k] = {"value": float(v), "source": str(x["source"]).strip()[:300]}
    row = db.get(Setting, "emission_factors") or Setting(key="emission_factors", value={})
    row.value = cur
    db.add(row); db.commit()
    return factors(db)


def mode(db: Session) -> dict:
    row = db.get(Setting, "decision_mode")
    return {**MODE, **(row.value if row else {})}


def set_mode(db: Session, m: str, price: float) -> dict:
    if m not in ("profit", "sustainable") or isinstance(price, bool) or not np.isfinite(price) or not 0 <= price <= 1e6:
        raise ApiError(422, "bad_mode", "Choose profit or sustainable, and a carbon value between ₹0 and ₹10 lakh a tonne.")
    row = db.get(Setting, "decision_mode") or Setting(key="decision_mode", value={})
    row.value = {"mode": m, "carbon_price": float(price)}
    db.add(row); db.commit()
    return mode(db)


# ---------------- readings ----------------
def readings(db: Session, ds_id: int, scope=None) -> tuple[pd.DataFrame, str]:
    """One row per plant and month with readings and the units made in the same month. Falls back to the electricity in production records."""
    E, R = EnvironmentRecord, ProductionRecord
    q = select(E.date, E.plant_id, *[getattr(E, c) for c in READ]).where(E.dataset_id == ds_id)
    p = select(R.date, R.plant_id, R.produced_qty, R.energy_kwh, R.material_wastage_pct, R.energy_cost).where(R.dataset_id == ds_id)
    if scope is not None:
        q, p = q.where(E.plant_id.in_(scope)), p.where(R.plant_id.in_(scope))
    prod = pd.DataFrame(db.execute(p).all(), columns=["date", "plant_id", "made", "kwh_line", "waste_pct", "energy_cost"])
    names = {x.id: x.name for x in db.scalars(select(Plant))}
    if prod.empty:
        return pd.DataFrame(), "none"
    for c in ("made", "kwh_line", "waste_pct", "energy_cost"):
        prod[c] = pd.to_numeric(prod[c], errors="coerce")
    prod["m"] = pd.to_datetime(prod.date).dt.to_period("M")
    prod["mat"] = prod.waste_pct * prod.made
    pm = prod.groupby(["plant_id", "m"]).agg(made=("made", "sum"), kwh_line=("kwh_line", lambda s: s.sum(min_count=1)), mat=("mat", lambda s: s.sum(min_count=1)), energy_cost=("energy_cost", lambda s: s.sum(min_count=1)), days=("date", "nunique")).reset_index()
    pm = pm[(pm.days >= 15) & (pm.made > 0)]
    env = pd.DataFrame(db.execute(q).all(), columns=["date", "plant_id", *READ])
    if len(env):
        env["m"] = pd.to_datetime(env.date).dt.to_period("M")
        for c in READ:
            env[c] = pd.to_numeric(env[c], errors="coerce")
        em = env.groupby(["plant_id", "m"])[READ].sum(min_count=1).reset_index()
        t, src = em.merge(pm, on=["plant_id", "m"]), "readings"
    else:
        t, src = pm.assign(**{c: np.nan for c in READ}), "production"
        t["electricity_kwh"] = t.kwh_line
        if t.electricity_kwh.isna().all():
            return pd.DataFrame(), "none"
    t["plant"] = t.plant_id.map(names)
    f = {k: v["value"] for k, v in factors(db).items()}
    fuel = [("diesel_l", f["diesel_kg_per_l"]), ("gas_m3", f["gas_kg_per_m3"]), ("coal_kg", f["coal_kg_per_kg"])]
    grid = (t.electricity_kwh - t.renewable_kwh.fillna(0)).clip(lower=0) * f["grid_kg_per_kwh"]
    t["co2"] = sum((t[c].fillna(0) * k for c, k in fuel), grid)                      # empty electricity leaves CO2 empty: a partial total would flatter the plant
    t["co2_fuel"] = sum(t[c].fillna(0) * k for c, k in fuel)
    return t.sort_values(["plant", "m"]), src


def rates(g: pd.DataFrame) -> dict:
    """Totals first, then divide, so a small month does not count as much as a large one."""
    v: dict = {}

    def col(c):
        if c not in v:
            v[c] = g[c].to_numpy(dtype=float)
        return v[c]

    def r(a, b, k=1.0):
        x, y = col(a), col(b)
        m = ~(np.isnan(x) | np.isnan(y))
        n = float(y[m].sum())
        return float(x[m].sum() / n * k) if n > 0 else None
    mat = r("mat", "made")
    return {"energy": r("electricity_kwh", "made"), "co2": r("co2", "made"), "water": r("water_m3", "made", 1000), "waste": r("waste_kg", "made", 1000), "renewable": r("renewable_kwh", "electricity_kwh", 100),
            "water_recycled": r("water_recycled_m3", "water_m3", 100), "waste_recycled": r("waste_recycled_kg", "waste_kg", 100), "material": 100 - mat if mat is not None else None}


def transport(db: Session, ds_id: int, scope=None) -> dict | None:
    """CO2 of trucks for approved orders, by plant."""
    f, by, km_all = factors(db)["truck_kg_per_km"]["value"], {}, 0.0
    lanes, econ = lg.all_lanes(db), lg.all_economics(db)
    for o in db.scalars(select(CustomerOrder).options(selectinload(CustomerOrder.allocations)).where(CustomerOrder.dataset_id == ds_id, CustomerOrder.status.in_(("approved", "completed")))):
        upt = econ.get(o.product_id, lg.NO_ECONOMICS)["units_per_truck"]
        for a in o.allocations:
            ln = lanes.get(o.destination_id, {}).get(a.plant_id)
            if ln and upt and (scope is None or a.plant_id in scope):
                km = float(ln["road_km"]) * -(-a.units // upt)
                km_all += km; by[a.plant_id] = by.get(a.plant_id, 0.0) + km * f
    names = {x.id: x.name for x in db.scalars(select(Plant))}
    return {"kg": sum(by.values()), "km": km_all, "by_plant": sorted(({"plant": names[p], "kg": v} for p, v in by.items()), key=lambda x: -x["kg"])} if by else None


def unusual(t: pd.DataFrame) -> list[dict]:
    """The latest month against the same plant's own earlier months. Needs four earlier months, a 10% change, and more than its normal movement."""
    out = []
    for plant, g in t.groupby("plant"):
        g = g.sort_values("m")
        if len(g) < 5:
            continue
        each = [rates(g.iloc[[i]]) for i in range(len(g))]
        for k in ("energy", "co2", "water", "waste"):
            v = [x[k] for x in each]
            if any(x is None for x in v[-5:]):
                continue
            past = np.array([x for x in v[:-1] if x is not None][-8:])
            mid = float(np.median(past)); spread = max(1.4826 * float(np.median(np.abs(past - mid))), 0.01 * mid)
            ch = v[-1] / mid - 1 if mid else 0
            if abs(ch) >= 0.10 and abs(v[-1] - mid) >= 3 * spread:
                lab, unit, _, dp = MEASURES[k]
                out.append({"plant": plant, "plant_id": int(g.plant_id.iloc[0]), "measure": k, "label": lab, "now": v[-1], "usual": mid, "change": ch, "good": ch < 0, "month": str(g.m.iloc[-1]), "made": float(g.made.iloc[-1]),
                            "title": f"{lab} at {plant} {'rose' if ch > 0 else 'fell'} {abs(ch) * 100:.0f}% in {g.m.iloc[-1].strftime('%B')}", "text": f"{v[-1]:.{dp}f} {unit}, against a usual {mid:.{dp}f} {unit}."})
    return sorted(out, key=lambda x: (x["good"], -abs(x["change"])))


def openings(db: Session, ds_id: int, t: pd.DataFrame, scope=None) -> list[dict]:
    """Possible improvements. Energy is compared between plants for the same product; water and waste against the plant's own best three months."""
    out, f = [], factors(db)
    R = ProductionRecord
    q = select(R.plant_id, R.product_id, func.sum(R.produced_qty), func.sum(R.energy_kwh), func.sum(R.energy_cost), func.min(R.date), func.max(R.date)).where(R.dataset_id == ds_id, R.energy_kwh.is_not(None), R.produced_qty > 0).group_by(R.plant_id, R.product_id)
    d = pd.DataFrame(db.execute(q).all(), columns=["plant_id", "pid", "made", "kwh", "cost", "a", "b"])
    names = {x.id: x.name for x in db.scalars(select(Plant))}
    if len(d) and scope is None:
        d = d.astype({"made": float, "kwh": float}); d["cost"] = pd.to_numeric(d.cost, errors="coerce")
        yr = 365 / max(30, (max(d.b) - min(d.a)).days + 1)
        d["r"], d["best"] = d.kwh / d.made, 0.0
        d["best"] = d.groupby("pid").r.transform("min")
        d["gap"] = (d.r - d.best) * d.made * yr
        green = {int(p): (rates(g)["renewable"] or 0) / 100 for p, g in t.groupby("plant_id")}
        for p, g in d.groupby("plant_id"):
            kwh, tariff = float(g.gap.sum()) * 0.5, float(g.cost.sum() / g.kwh.sum()) if g.cost.notna().all() and g.kwh.sum() else None
            tariff = tariff if tariff and 3 <= tariff <= 20 else None        # outside that, the recorded energy cost is not electricity alone
            if kwh > 0.01 * float(g.kwh.sum()) * yr:
                out.append({"key": f"energy:{p}", "plant": names[p], "plant_id": int(p), "title": f"Bring energy use at {names[p]} closer to the best plant", "saves": f"{kwh:,.0f} kWh a year", "co2_kg": kwh * (1 - green.get(int(p), 0)) * f["grid_kg_per_kwh"]["value"], "rupees": kwh * tariff if tariff else None,
                            "why": "It uses more electricity than another plant for the same products.", "assumption": "Closes half of the gap. The cost of doing it is not known." + ("" if tariff else " No rupee value: the recorded energy cost does not match the electricity used.")})
    for p, g in t.groupby("plant_id"):
        g = g.sort_values("m")
        if len(g) < 6:
            continue
        yr = 12 / len(g)
        each, whole = [rates(g.iloc[[i]]) for i in range(len(g))], rates(g)
        for k, lab, unit, div in (("water", "water use", "m³", 1000), ("waste", "waste", "kg", 1000)):
            v = [x[k] for x in each]
            if any(x is None for x in v):
                continue
            best, allr = float(np.mean(sorted(v)[:3])), whole[k]
            if allr > best * 1.05:
                out.append({"key": f"{k}:{p}", "plant": names[p], "plant_id": int(p), "title": f"Bring {lab} at {names[p]} back to its best months", "saves": f"{(allr - best) * float(g.made.sum()) * yr / div:,.0f} {unit} a year", "co2_kg": None, "rupees": None,
                            "why": "The plant has already done better itself.", "assumption": "Uses the average of its three best months. Water and waste prices are not in the data, so no rupee value is given."})
    return sorted(out, key=lambda x: -(x["co2_kg"] or 0))


def overview(db: Session, dataset_id: int | None, scope=None) -> dict:
    ds = an.resolve_dataset(db, dataset_id)
    base = {"dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "factors": factors(db), "mode": mode(db), "boundary": OUTSIDE}
    t, src = readings(db, ds.id, scope)
    if t.empty:
        return {**base, "enough": False, "why": "No energy, water or waste readings are loaded, and production records have no electricity use. Import readings under Data."}
    tot = lambda c: float(t[c].sum()) if t[c].notna().any() else None
    plants = [{"plant_id": int(p), "plant": g.plant.iloc[0], "months": len(g), **rates(g), "co2_kg": float(g.co2.sum()) if g.co2.notna().any() else None} for p, g in t.groupby("plant_id")]
    k = rates(t)
    miss = [w for c, w in (("renewable_kwh", "renewable electricity (treated as none in the CO₂ figure)"), ("diesel_l", "diesel"), ("gas_m3", "gas"), ("coal_kg", "coal"), ("water_m3", "water"), ("waste_kg", "waste")) if t[c].isna().all()]
    tr = transport(db, ds.id, scope)
    months = [{"month": str(m), **rates(g)} for m, g in t.groupby("m")]
    return an._clean({**base, "enough": True, "why": None, "source": src, "from": str(t.m.min()), "to": str(t.m.max()), "total": {"electricity_kwh": tot("electricity_kwh"), "co2_kg": tot("co2"), "water_m3": tot("water_m3"), "waste_kg": tot("waste_kg"), "units": tot("made")}, "rates": k, "plants": sorted(plants, key=lambda p: p["co2"] if p["co2"] is not None else 1e9),
                      "months": months, "unusual": unusual(t), "openings": openings(db, ds.id, t, scope), "transport": tr, "measures": {k: {"label": v[0], "unit": v[1], "better": v[2], "digits": v[3]} for k, v in MEASURES.items()},
                      "missing": ([f"Not loaded: {', '.join(miss)}."] if miss else []) + (["Only the electricity in production records is known, so offices, utilities and fuel at the plants are left out."] if src == "production" else []),
                      "notes": ["Plants make different products, so a higher figure per unit is not proof of a worse plant. Compare each plant with its own past first.", OUTSIDE, "This is a management view, not a verified emissions statement."]})


# ---------------- carbon inside decisions ----------------
def per_unit(db: Session, ds_id: int) -> dict[tuple[int, int], float]:
    """kg CO2 for one unit of a product at a plant: its own electricity, plus a share of the plant's fuel in proportion to electricity."""
    t, _ = readings(db, ds_id)
    if t.empty:
        return {}
    f, R = factors(db)["grid_kg_per_kwh"]["value"], ProductionRecord
    plant = {}
    for p, g in t.groupby("plant_id"):
        line = float(g.kwh_line.sum())
        if g.co2.notna().all() and line > 0:
            plant[int(p)] = float(g.co2.sum()) / line                 # kg CO2 of the whole plant for each kWh used on its lines
        elif g.co2.isna().all():
            plant[int(p)] = f
    q = select(R.plant_id, R.product_id, func.sum(R.energy_kwh), func.sum(R.produced_qty)).where(R.dataset_id == ds_id, R.energy_kwh.is_not(None), R.product_id.is_not(None), R.produced_qty > 0).group_by(R.plant_id, R.product_id)
    return {(p, i): float(k) / float(m) * plant[p] for p, i, k, m in db.execute(q) if p in plant and m}


def order_view(db: Session, result: dict) -> dict | None:
    """Add CO2 to every way of making an order. Never changes the costs."""
    if not result.get("plan"):
        return None
    pid, u = result["product"]["id"], per_unit(db, result["dataset"]["id"])
    truck = factors(db)["truck_kg_per_km"]["value"]
    km = {o["plant_id"]: o.get("road_km", o["distance_km"]) for o in result["options"]}

    def co2(plan):
        out = 0.0
        for r in plan["rows"]:
            if (r["plant_id"], pid) not in u:
                return None
            out += u[(r["plant_id"], pid)] * r["units"] + km[r["plant_id"]] * r["trucks"] * truck
        return out
    opts = [{"plant": o["plant"], "co2_kg": co2(o["plan"]), "landed": o["plan"]["landed"]} for o in result["options"] if o["plan"]]
    here = co2(result["plan"])
    if here is None:
        return {"known": False, "why": "The electricity used for this product is not recorded at every plant in the plan."}
    low = min((o for o in opts if o["co2_kg"] is not None), key=lambda o: o["co2_kg"], default=None)
    out = {"known": True, "co2_kg": here, "options": opts, "boundary": OUTSIDE, "mode": mode(db)["mode"]}
    if low and low["co2_kg"] < here * 0.99:
        more = low["landed"] - result["plan"]["landed"]
        out["lower"] = {**low, "extra_cost": more, "text": f"{low['plant']} would emit {here - low['co2_kg']:,.0f} kg less CO₂ and cost {inr(abs(more))} {'more' if more >= 0 else 'less'}."}
    return an._clean(out)
