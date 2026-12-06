"""KPI computation and configurable weighted multi-criteria plant scoring.

Rules (see README 'Methodology'):
* A KPI is computed only from rows where every input it needs is present. Missing != 0.
* Each KPI maps onto a 0-100 score with a piecewise-linear band (np.interp). Bands are
  absolute (not min-max across plants) so a plant's score does not change merely because
  another plant is added, and so two plants can both score highly.
* Category score = weighted mean of its AVAILABLE metric scores.
* Overall score = weighted mean of AVAILABLE category scores (weights re-normalised);
  `coverage` reports the share of configured weight that had data.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DEFAULT_WEIGHTS = {"production": 25, "cost": 20, "quality": 20, "capacity": 15,
                   "operational": 10, "delivery": 10, "resource": 0}

CATEGORY_LABELS = {"production": "Production performance", "cost": "Cost efficiency",
                   "quality": "Quality performance", "capacity": "Capacity utilization",
                   "operational": "Operational efficiency", "delivery": "Delivery performance",
                   "resource": "Resource performance"}

# metric key -> (label, unit, weight inside category, band xp, band fp, required input fields)
METRICS: dict[str, dict] = {
    "production": {
        "target_achievement": ("Production target achievement", "%", 0.6, [0.80, 1.00], [0, 100], ["planned_qty", "produced_qty"]),
        "consistency": ("Output consistency (1 - CV of daily output)", "ratio", 0.4, [0.65, 0.95], [0, 100], ["produced_qty (>=5 days)"]),
    },
    "cost": {
        "cost_index": ("Cost index vs reference (1.00 = reference)", "index", 1.0, [0.90, 1.15], [100, 0],
                       ["total_cost or unit_cost", "product", "target_unit_cost or >=2 plants with cost"]),
    },
    "quality": {
        "acceptance_rate": ("Quality acceptance rate", "%", 1.0, [0.95, 0.995], [0, 100], ["rejected_qty", "produced_qty"]),
    },
    "capacity": {
        # peaks on a plateau at 70-90 %, declines above (over-load = risk, no flexibility)
        "capacity_utilization": ("Capacity utilization (target band 70-90%)", "%", 1.0,
                                 [0.30, 0.70, 0.90, 1.00, 1.10], [0, 100, 100, 50, 0], ["capacity_available", "produced_qty"]),
    },
    "operational": {
        "machine_availability": ("Machine availability", "%", 1.0, [0.80, 0.97], [0, 100], ["scheduled_hours", "downtime_hours"]),
    },
    "delivery": {
        "on_time_delivery": ("On-time delivery", "%", 0.7, [0.80, 0.98], [0, 100], ["orders_completed", "orders_on_time"]),
        "lead_time_days": ("Average production lead time (days)", "days", 0.3, [2.0, 6.0], [100, 0], ["lead_time_days"]),
    },
    "resource": {
        "material_availability_pct": ("Raw material availability", "%", 0.5, [80.0, 98.0], [0, 100], ["material_availability_pct"]),
        "material_wastage_pct": ("Material wastage", "%", 0.5, [1.0, 6.0], [100, 0], ["material_wastage_pct"]),
    },
}

KPI_DEFINITIONS = {
    "total_production": "Sum of produced quantity (units).",
    "avg_daily_output": "Total produced quantity / number of distinct production days.",
    "target_achievement": "Produced / planned quantity, over rows that have both.",
    "production_efficiency": "Good units (produced - rejected) / planned quantity, over rows that have all three.",
    "consistency": "1 - coefficient of variation of daily total output (needs >= 5 days).",
    "cost_per_unit": "Total manufacturing cost / produced units (raw; not comparable across different products).",
    "cost_index": "Actual cost / (produced units x reference unit cost of that product). Reference = target unit cost if "
                  "provided, otherwise the median cost per unit across plants (needs >= 2 plants). Mix-neutral; 1.00 = reference.",
    "cost_deviation_pct": "(Actual cost - target cost) / target cost over rows with a target unit cost.",
    "energy_cost_per_unit": "Energy cost / produced units.", "labor_cost_per_unit": "Labor cost / produced units.",
    "rejection_rate": "Rejected units / produced units.", "acceptance_rate": "1 - rejection rate.",
    "capacity_utilization": "Produced units / available capacity over rows with both.",
    "remaining_capacity": "Available capacity - produced units.",
    "machine_availability": "1 - downtime hours / scheduled hours.",
    "on_time_delivery": "Orders delivered on time / orders completed.",
    "lead_time_days": "Average production lead time (weighted by orders completed when available).",
    "material_availability_pct": "Average raw-material availability (%).",
    "material_wastage_pct": "Average material wastage (%).",
    "energy_kwh_per_unit": "Energy consumption (kWh) / produced units.",
}

NUM_COLS = ["planned_qty", "produced_qty", "rejected_qty", "total_cost", "target_unit_cost", "energy_cost",
            "labor_cost", "capacity_available", "scheduled_hours", "downtime_hours", "maintenance_downtime_hours",
            "orders_completed", "orders_on_time", "lead_time_days", "material_availability_pct",
            "material_wastage_pct", "energy_kwh"]


def _sum(s: pd.Series):
    s = s.dropna()
    return float(s.sum()) if len(s) else None


def _div(a, b):
    return float(a / b) if a is not None and b not in (None, 0) else None


def reference_costs(df: pd.DataFrame) -> dict:
    """Reference cost per unit for each product (see KPI_DEFINITIONS['cost_index'])."""
    ref: dict = {}
    if df.empty:
        return ref
    d = df[df.product_id.notna() & (df.produced_qty > 0)]
    for pid, g in d.groupby("product_id"):
        t = g[g.target_unit_cost.notna()]
        if len(t) and t.produced_qty.sum() > 0:
            ref[pid] = float((t.target_unit_cost * t.produced_qty).sum() / t.produced_qty.sum())
            continue
        c = g[g.total_cost.notna()]
        per = [float(x.total_cost.sum() / x.produced_qty.sum()) for _, x in c.groupby("plant_id") if x.produced_qty.sum() > 0]
        if len(per) >= 2:
            ref[pid] = float(np.median(per))
    return ref


def compute_kpis(df: pd.DataFrame, ref_costs: dict) -> dict:
    """All KPIs for a slice of records (None = not computable from the data)."""
    k: dict = {"records": int(len(df))}
    if df.empty:
        return k
    p = df.produced_qty
    k["days"] = int(df["date"].nunique())
    k["total_production"] = _sum(p)
    if k["total_production"] is None:
        return k
    k["avg_daily_output"] = _div(k["total_production"], k["days"])
    daily = df.groupby("date").produced_qty.sum(min_count=1).dropna()
    if len(daily) >= 5 and daily.mean() > 0:
        cv = float(daily.std(ddof=0) / daily.mean())
        k["output_cv"] = cv
        k["consistency"] = max(0.0, 1 - cv)

    m = df.planned_qty.notna() & p.notna()
    if m.any() and df.planned_qty[m].sum() > 0:
        k["planned_total"] = float(df.planned_qty[m].sum())
        k["target_achievement"] = float(p[m].sum() / df.planned_qty[m].sum())
        k["plan_variance"] = float(p[m].sum() - df.planned_qty[m].sum())
        m3 = m & df.rejected_qty.notna()
        if m3.any():
            k["production_efficiency"] = float((p[m3] - df.rejected_qty[m3]).sum() / df.planned_qty[m3].sum())

    # cost
    mc = df.total_cost.notna() & (p > 0)
    if mc.any():
        k["total_cost"] = float(df.total_cost[mc].sum())
        k["cost_per_unit"] = float(df.total_cost[mc].sum() / p[mc].sum())
        ref = df.product_id.map(ref_costs)
        mi = mc & ref.notna()
        denom = float((p[mi] * ref[mi]).sum()) if mi.any() else 0.0
        if denom > 0:
            k["cost_index"] = float(df.total_cost[mi].sum() / denom)
        mt = mc & df.target_unit_cost.notna()
        if mt.any():
            tgt = float((p[mt] * df.target_unit_cost[mt]).sum())
            if tgt > 0:
                k["cost_deviation_pct"] = float((df.total_cost[mt].sum() - tgt) / tgt)
    for src, name in (("energy_cost", "energy_cost_per_unit"), ("labor_cost", "labor_cost_per_unit")):
        me = df[src].notna() & (p > 0)
        if me.any():
            k[name] = float(df[src][me].sum() / p[me].sum())
            k[src + "_total"] = float(df[src][me].sum())

    # quality
    mr = df.rejected_qty.notna() & p.notna() & (p >= 0)
    if mr.any() and p[mr].sum() > 0:
        k["rejected_total"] = float(df.rejected_qty[mr].sum())
        k["rejection_rate"] = float(df.rejected_qty[mr].sum() / p[mr].sum())
        k["acceptance_rate"] = 1 - k["rejection_rate"]

    # capacity
    mk = df.capacity_available.notna() & p.notna()
    if mk.any() and df.capacity_available[mk].sum() > 0:
        cap = float(df.capacity_available[mk].sum())
        k["capacity_total"] = cap
        k["capacity_utilization"] = float(p[mk].sum() / cap)
        k["remaining_capacity"] = cap - float(p[mk].sum())

    # machine / operations
    if df.downtime_hours.notna().any():
        k["downtime_hours"] = _sum(df.downtime_hours)
    if df.maintenance_downtime_hours.notna().any():
        k["maintenance_downtime_hours"] = _sum(df.maintenance_downtime_hours)
    ms = df.scheduled_hours.notna() & df.downtime_hours.notna()
    if ms.any() and df.scheduled_hours[ms].sum() > 0:
        k["machine_availability"] = float(1 - df.downtime_hours[ms].sum() / df.scheduled_hours[ms].sum())

    # delivery
    mo = df.orders_completed.notna() & df.orders_on_time.notna() & (df.orders_completed > 0)
    if mo.any():
        k["orders_completed"] = float(df.orders_completed[mo].sum())
        k["orders_on_time"] = float(df.orders_on_time[mo].sum())
        k["on_time_delivery"] = float(df.orders_on_time[mo].sum() / df.orders_completed[mo].sum())
    ml = df.lead_time_days.notna() & df.orders_completed.notna() & (df.orders_completed > 0)
    if ml.any():
        k["lead_time_days"] = float((df.lead_time_days[ml] * df.orders_completed[ml]).sum() / df.orders_completed[ml].sum())
    elif df.lead_time_days.notna().any():
        k["lead_time_days"] = float(df.lead_time_days.mean())

    # resources
    for c in ("material_availability_pct", "material_wastage_pct"):
        if df[c].notna().any():
            k[c] = float(df[c].mean())
    mw = df.energy_kwh.notna() & (p > 0)
    if mw.any():
        k["energy_kwh_per_unit"] = float(df.energy_kwh[mw].sum() / p[mw].sum())
    return k


def _present(v) -> bool:
    return v is not None and not (isinstance(v, float) and np.isnan(v))


def score_plant(kpis: dict, weights: dict) -> dict:
    cats: dict = {}
    for cat, mets in METRICS.items():
        avail, missing = [], []
        for key, (label, unit, w, xp, fp, req) in mets.items():
            v = kpis.get(key)
            if _present(v):
                avail.append({"key": key, "label": label, "unit": unit, "value": float(v),
                              "score": float(np.interp(v, xp, fp)), "weight_in_category": w,
                              "band": {"x": xp, "score": fp}})
            else:
                missing.append({"key": key, "label": label, "requires": req})
        tw = sum(a["weight_in_category"] for a in avail)
        cats[cat] = {"label": CATEGORY_LABELS[cat], "weight": float(weights.get(cat, 0)),
                     "score": (sum(a["score"] * a["weight_in_category"] for a in avail) / tw) if avail else None,
                     "metrics": avail, "missing": missing}
    active = {c: v for c, v in cats.items() if v["weight"] > 0}
    avail_w = sum(v["weight"] for v in active.values() if v["score"] is not None)
    total_w = sum(v["weight"] for v in active.values())
    overall = (sum(v["weight"] * v["score"] for v in active.values() if v["score"] is not None) / avail_w) if avail_w > 0 else None
    for v in cats.values():
        v["weight_normalised"] = (v["weight"] / avail_w) if (avail_w > 0 and v["score"] is not None and v["weight"] > 0) else 0.0
    return {"overall_score": overall, "coverage": (avail_w / total_w) if total_w > 0 else 0.0, "categories": cats}


def rank_plants(plants: dict, weights: dict, min_coverage: float = 0.4) -> list[dict]:
    """plants: {plant_id: (name, kpis)} -> ranked list with strengths/weaknesses/key factors."""
    rows = []
    for pid, (name, kpis) in plants.items():
        s = score_plant(kpis, weights)
        rows.append({"plant_id": pid, "plant": name, "kpis": kpis, **s})
    # network average per category (over plants that have a score)
    avg = {}
    for c in CATEGORY_LABELS:
        vals = [r["categories"][c]["score"] for r in rows if r["categories"][c]["score"] is not None]
        avg[c] = float(np.mean(vals)) if vals else None
    eligible = [r for r in rows if r["overall_score"] is not None and r["coverage"] >= min_coverage]
    eligible.sort(key=lambda r: -r["overall_score"])
    for i, r in enumerate(eligible, 1):
        r["rank"] = i
    for r in rows:
        r.setdefault("rank", None)
        if r["overall_score"] is None:
            r["status"] = "insufficient_data"
        elif r["coverage"] < min_coverage:
            r["status"] = "low_coverage"
        else:
            r["status"] = "ranked"
        strengths, weaknesses, factors = [], [], []
        for c, v in r["categories"].items():
            if v["score"] is None or v["weight"] <= 0:
                continue
            a = avg[c]
            line = f'{v["label"]}: {v["score"]:.0f}/100 (network average {a:.0f})'
            if v["score"] >= 80 or v["score"] >= a + 5:
                strengths.append(line)
            if v["score"] < 60 or v["score"] <= a - 5:
                weaknesses.append(line)
            factors.append({"category": c, "label": v["label"], "points_vs_network_avg": v["weight_normalised"] * (v["score"] - a)})
        factors.sort(key=lambda f: -abs(f["points_vs_network_avg"]))
        r["strengths"], r["weaknesses"], r["key_factors"] = strengths, weaknesses, factors[:4]
    rows.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0, r["plant"]))
    return rows
