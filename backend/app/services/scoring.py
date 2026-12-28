"""KPI computation and configurable weighted multi-criteria plant scoring.

Rules (see README 'Methodology'):
* A KPI is computed only from rows where every input it needs is present. Missing != 0.
* Each KPI maps onto a 0-100 score with a piecewise-linear band (np.interp). Bands are
  absolute (not min-max across plants) so a plant's score does not change merely because
  another plant is added, and so two plants can both score highly.
* Category score = weighted mean of its AVAILABLE metric scores.
* Overall score = weighted mean of AVAILABLE category scores (weights re-normalised);
  `coverage` reports the share of configured weight that had data, record by record.
* Below the minimum coverage a plant gets no overall score and no rank: leaving metrics out can make a plant
  look better than it is. The mean of what is there is kept as `partial_score`, for explanation only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

VERSION = "1.1"             # 1.0: bands and weights. 1.1: same formula; coverage per record, and no score below the minimum coverage
MIN_COVERAGE = 0.70         # a plant may lack the largest single category (25%) and a minor measure, but not two main categories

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
    """All KPIs for a slice of records (None = not computable from the data).

    Works on plain arrays: this runs once per plant and month, and table operations on such small slices cost far more than the sums."""
    k: dict = {"records": int(len(df))}
    if df.empty:
        return k
    c = {n: df[n].to_numpy(dtype=float) for n in NUM_COLS}
    has = {n: ~np.isnan(v) for n, v in c.items()}
    ref = _reference(df.product_id.to_numpy(dtype=float), ref_costs)
    k["filled"] = _filled(has, ~np.isnan(ref))
    tot = lambda n, m: float(c[n][m].sum())
    p, hp = c["produced_qty"], has["produced_qty"]
    with np.errstate(invalid="ignore"):
        made, orders = p > 0, c["orders_completed"] > 0
    days, day = np.unique(df["date"].to_numpy(), return_inverse=True)
    k["days"] = int(len(days) - (1 if len(days) and pd.isna(days[-1]) else 0))
    k["total_production"] = tot("produced_qty", hp) if hp.any() else None
    if k["total_production"] is None:
        return k
    k["avg_daily_output"] = _div(k["total_production"], k["days"])
    daily = np.bincount(day[hp], weights=p[hp], minlength=len(days))[np.bincount(day[hp], minlength=len(days)) > 0]
    if len(daily) >= 5 and daily.mean() > 0:
        cv = float(daily.std() / daily.mean())
        k["output_cv"] = cv
        k["consistency"] = max(0.0, 1 - cv)

    m = has["planned_qty"] & hp
    if m.any() and tot("planned_qty", m) > 0:
        k["planned_total"] = tot("planned_qty", m)
        k["target_achievement"] = tot("produced_qty", m) / k["planned_total"]
        k["plan_variance"] = tot("produced_qty", m) - k["planned_total"]
        m3 = m & has["rejected_qty"]
        if m3.any():
            k["production_efficiency"] = float(np.divide((p[m3] - c["rejected_qty"][m3]).sum(), c["planned_qty"][m3].sum()))

    # cost
    mc = has["total_cost"] & made
    if mc.any():
        k["total_cost"] = tot("total_cost", mc)
        k["cost_per_unit"] = k["total_cost"] / tot("produced_qty", mc)
        mi = mc & ~np.isnan(ref)
        denom = float((p[mi] * ref[mi]).sum()) if mi.any() else 0.0
        if denom > 0:
            k["cost_index"] = tot("total_cost", mi) / denom
        mt = mc & has["target_unit_cost"]
        if mt.any():
            tgt = float((p[mt] * c["target_unit_cost"][mt]).sum())
            if tgt > 0:
                k["cost_deviation_pct"] = (tot("total_cost", mt) - tgt) / tgt
    for src, name in (("energy_cost", "energy_cost_per_unit"), ("labor_cost", "labor_cost_per_unit")):
        me = has[src] & made
        if me.any():
            k[name] = tot(src, me) / tot("produced_qty", me)
            k[src + "_total"] = tot(src, me)

    # quality
    with np.errstate(invalid="ignore"):
        mr = has["rejected_qty"] & hp & (p >= 0)
    if mr.any() and tot("produced_qty", mr) > 0:
        k["rejected_total"] = tot("rejected_qty", mr)
        k["rejection_rate"] = k["rejected_total"] / tot("produced_qty", mr)
        k["acceptance_rate"] = 1 - k["rejection_rate"]

    # capacity
    mk = has["capacity_available"] & hp
    if mk.any() and tot("capacity_available", mk) > 0:
        cap = tot("capacity_available", mk)
        k["capacity_total"] = cap
        k["capacity_utilization"] = tot("produced_qty", mk) / cap
        k["remaining_capacity"] = cap - tot("produced_qty", mk)

    # machine / operations
    for n in ("downtime_hours", "maintenance_downtime_hours"):
        if has[n].any():
            k[n] = tot(n, has[n])
    ms = has["scheduled_hours"] & has["downtime_hours"]
    if ms.any() and tot("scheduled_hours", ms) > 0:
        k["machine_availability"] = 1 - tot("downtime_hours", ms) / tot("scheduled_hours", ms)

    # delivery
    mo = has["orders_on_time"] & orders
    if mo.any():
        k["orders_completed"] = tot("orders_completed", mo)
        k["orders_on_time"] = tot("orders_on_time", mo)
        k["on_time_delivery"] = k["orders_on_time"] / k["orders_completed"]
    ml = has["lead_time_days"] & orders
    if ml.any():
        k["lead_time_days"] = float((c["lead_time_days"][ml] * c["orders_completed"][ml]).sum()) / tot("orders_completed", ml)
    elif has["lead_time_days"].any():
        k["lead_time_days"] = float(c["lead_time_days"][has["lead_time_days"]].mean())

    # resources
    for n in ("material_availability_pct", "material_wastage_pct"):
        if has[n].any():
            k[n] = float(c[n][has[n]].mean())
    mw = has["energy_kwh"] & made
    if mw.any():
        k["energy_kwh_per_unit"] = tot("energy_kwh", mw) / tot("produced_qty", mw)
    return k


def _reference(pid: np.ndarray, ref_costs: dict) -> np.ndarray:
    """The reference cost of each record's product, empty where there is none."""
    u, at = np.unique(pid, return_inverse=True)
    return np.array([ref_costs.get(x, np.nan) for x in u.tolist()], dtype=float)[at] if len(u) else np.empty(0)


NEEDS = {"target_achievement": ("planned_qty", "produced_qty"), "consistency": ("produced_qty",), "acceptance_rate": ("rejected_qty", "produced_qty"), "capacity_utilization": ("capacity_available", "produced_qty"),
         "machine_availability": ("scheduled_hours", "downtime_hours"), "on_time_delivery": ("orders_completed", "orders_on_time"), "lead_time_days": ("lead_time_days",),
         "material_availability_pct": ("material_availability_pct",), "material_wastage_pct": ("material_wastage_pct",)}


def _filled(has: dict, ref: np.ndarray) -> dict:
    """For each metric, the share of records that hold everything it needs."""
    return {**{k: float(np.logical_and.reduce([has[c] for c in cols]).mean()) for k, cols in NEEDS.items()}, "cost_index": float((has["total_cost"] & has["produced_qty"] & ref).mean())}


def _present(v) -> bool:
    return v is not None and not (isinstance(v, float) and np.isnan(v))


def score_plant(kpis: dict, weights: dict) -> dict:
    cats: dict = {}
    share = kpis.get("filled") or {}
    for cat, mets in METRICS.items():
        avail, missing = [], []
        for key, (label, unit, w, xp, fp, req) in mets.items():
            v = kpis.get(key)
            if _present(v):
                avail.append({"key": key, "label": label, "unit": unit, "value": float(v),
                              "score": float(np.interp(v, xp, fp)), "weight_in_category": w, "filled": share.get(key, 1.0),
                              "band": {"x": xp, "score": fp}})
            else:
                missing.append({"key": key, "label": label, "requires": req})
        tw = sum(a["weight_in_category"] for a in avail)
        cats[cat] = {"label": CATEGORY_LABELS[cat], "weight": float(weights.get(cat, 0)),
                     "score": (sum(a["score"] * a["weight_in_category"] for a in avail) / tw) if avail else None,
                     "metrics": avail, "missing": missing, "coverage": sum(a["weight_in_category"] * a["filled"] for a in avail) / sum(m[2] for m in mets.values())}
    active = {c: v for c, v in cats.items() if v["weight"] > 0}
    avail_w = sum(v["weight"] for v in active.values() if v["score"] is not None)
    total_w = sum(v["weight"] for v in active.values())
    overall = (sum(v["weight"] * v["score"] for v in active.values() if v["score"] is not None) / avail_w) if avail_w > 0 else None
    for v in cats.values():
        v["weight_normalised"] = (v["weight"] / avail_w) if (avail_w > 0 and v["score"] is not None and v["weight"] > 0) else 0.0
    return {"overall_score": overall, "coverage": (sum(v["weight"] * v["coverage"] for v in active.values()) / total_w) if total_w > 0 else 0.0, "categories": cats}


LOW = "Low coverage — not reliably comparable"


def reliability(r: dict, least: float) -> dict:
    """In words: can this score be trusted next to the others, what is missing, and why that matters."""
    active = {c: v for c, v in r["categories"].items() if v["weight"] > 0}
    miss = [{"category": v["label"], "metric": m["label"], "filled": 0.0} for v in active.values() for m in v["missing"]] + [{"category": v["label"], "metric": m["label"], "filled": m["filled"]} for v in active.values() for m in v["metrics"] if m["filled"] < 0.95]
    cov, have = r["coverage"], [v["label"].lower() for v in active.values() if v["score"] is not None]
    gone = [v["label"].lower() for v in active.values() if v["coverage"] < 0.5]
    base = {"coverage": cov, "needed": least, "missing": miss, "comparable": False}
    if r["partial_score"] is None:
        return {**base, "level": "none", "label": "No score", "text": "None of the scored measures can be calculated from the records."}
    if cov < least:
        return {**base, "level": "low", "label": LOW, "text": f"Only {cov * 100:.0f}% of the scoring weight has data; {least * 100:.0f}% is needed. " + (f"Missing or mostly missing: {', '.join(gone)}. " if gone else "") + f"A score from {', '.join(have)} alone could make the plant look better or worse than it is, so it is not scored or ranked."}
    if cov < 0.95:
        return {**base, "level": "partial", "comparable": True, "label": f"Based on {cov * 100:.0f}% of the scoring weight", "text": f"{cov * 100:.0f}% of the scoring weight has data. " + (f"Missing: {', '.join(gone)}. " if gone else "Some records are not filled in. ") + "Compare it with care: the missing part could raise or lower the score."}
    return {**base, "level": "full", "comparable": True, "label": "Reliable", "text": "All scored measures have data."}


def rank_plants(plants: dict, weights: dict, min_coverage: float = MIN_COVERAGE) -> list[dict]:
    """plants: {plant_id: (name, kpis)} -> ranked list with strengths/weaknesses/key factors."""
    rows = []
    for pid, (name, kpis) in plants.items():
        s = score_plant(kpis, weights)
        r = {"plant_id": pid, "plant": name, "kpis": kpis, **s, "partial_score": s["overall_score"]}
        if s["coverage"] < min_coverage:
            r["overall_score"] = None
        rows.append({**r, "reliability": reliability(r, min_coverage)})
    # network average per category (over plants that have a score)
    avg = {}
    for c in CATEGORY_LABELS:
        vals = [r["categories"][c]["score"] for r in rows if r["categories"][c]["score"] is not None]
        avg[c] = float(np.mean(vals)) if vals else None
    eligible = [r for r in rows if r["overall_score"] is not None]
    eligible.sort(key=lambda r: -r["overall_score"])
    for i, r in enumerate(eligible, 1):
        r["rank"] = i
    for r in rows:
        r.setdefault("rank", None)
        if r["partial_score"] is None:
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
