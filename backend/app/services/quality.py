"""Data-quality report: what is missing, what looks odd, and what the data still lets you conclude."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from . import analytics as an
from . import bizcal
from . import scoring as sc

GROUPS = {  # KPI group -> columns that must be (mostly) present
    "Plan achievement": ["planned_qty"], "Quality (rejects)": ["rejected_qty"], "Cost": ["total_cost"],
    "Capacity": ["capacity_available"], "Machine availability": ["scheduled_hours", "downtime_hours"],
    "Delivery": ["orders_completed", "orders_on_time"], "Lead time": ["lead_time_days"],
}
WEEK = "Mon Tue Wed Thu Fri Sat"
NICE = {"planned_qty": "Planned quantity", "produced_qty": "Production quantity", "rejected_qty": "Rejected quantity", "total_cost": "Total cost",
        "target_unit_cost": "Target unit cost", "energy_cost": "Energy cost", "labor_cost": "Labor cost", "capacity_available": "Available capacity",
        "scheduled_hours": "Scheduled hours", "downtime_hours": "Downtime hours", "maintenance_downtime_hours": "Maintenance downtime",
        "orders_completed": "Orders completed", "orders_on_time": "Orders on time", "lead_time_days": "Lead time",
        "material_availability_pct": "Material availability", "material_wastage_pct": "Material wastage", "energy_kwh": "Energy (kWh)"}


def _mod_z(x: pd.Series) -> pd.Series:
    med = x.median()
    mad = (x - med).abs().median()
    if not mad or np.isnan(mad):          # most values identical: fall back to the mean absolute deviation
        mean_ad = (x - med).abs().mean()
        if not mean_ad or np.isnan(mean_ad):
            return pd.Series(0.0, index=x.index)
        return (x - med) / (1.253314 * mean_ad)
    return 0.6745 * (x - med) / mad


def quality_report(df: pd.DataFrame, today: date | None = None, intake: dict | None = None) -> dict:
    """df needs: date (datetime), plant, product (optional) and any of scoring.NUM_COLS.
    intake: what the import had to leave out. Without it the score would only describe the rows that survived."""
    df = df.copy()
    for c in sc.NUM_COLS:
        if c not in df.columns:
            df[c] = np.nan
    if "product" not in df.columns:
        df["product"] = None
    n = len(df)
    if n == 0:
        return {"empty": True, "message": "No records to assess."}
    today = today or bizcal.today()
    out: dict = {"empty": False, "rows": int(n), "date_min": str(df.date.min().date()), "date_max": str(df.date.max().date()),
                 "plants": int(df.plant.nunique()), "products": int(df["product"].dropna().nunique())}
    span_days = (df.date.max() - df.date.min()).days + 1
    out["span_days"] = int(span_days)

    # ---- completeness ----
    comp = []
    for c in sc.NUM_COLS:
        share = float(df[c].notna().mean())
        comp.append({"field": c, "label": NICE.get(c, c), "share": share, "status": "not provided" if share == 0 else "complete" if share >= 0.98 else "partial"})
    out["completeness"] = comp
    prod_share = float(df["product"].notna().mean())
    out["product_share"] = prod_share
    groups_ok = {g: all(df[c].notna().mean() >= 0.8 for c in cols) for g, cols in GROUPS.items()}
    out["kpi_groups"] = [{"group": g, "ok": ok, "missing": [] if ok else [NICE[c] for c in GROUPS[g] if df[c].notna().mean() < 0.8]} for g, ok in groups_ok.items()]

    # ---- date coverage per plant ----
    cov, gap_missing, gap_expected, issues = [], 0, 0, []
    for plant, g in df.groupby("plant"):
        days = pd.DatetimeIndex(sorted(g.date.dt.normalize().unique()))
        row = {"plant": plant, "rows": int(len(g)), "first": str(days.min().date()), "last": str(days.max().date()), "days": int(len(days)), "gaps": [], "missing_days": 0, "expected_days": None}
        med_step = float(np.median(np.diff(days.values).astype("timedelta64[D]").astype(int))) if len(days) > 1 else 0
        if med_step > 2:
            row["note"] = f"Records are about every {med_step:.0f} days, so a daily gap check is skipped."
        elif len(days) > 1:
            allw = pd.date_range(days.min(), days.max(), freq=pd.offsets.CustomBusinessDay(weekmask=WEEK))
            miss = allw.difference(days)
            row["missing_days"], row["expected_days"] = int(len(miss)), int(len(allw))
            gap_missing += len(miss); gap_expected += len(allw)
            if len(miss):
                pos = allw.get_indexer(miss)
                runs, start = [], 0
                for i in range(1, len(pos) + 1):
                    if i == len(pos) or pos[i] != pos[i - 1] + 1:
                        runs.append((miss[start], miss[i - 1], i - start)); start = i
                runs = [r for r in runs if r[2] >= 3]
                runs.sort(key=lambda r: -r[2])
                row["gaps"] = [{"from": str(a.date()), "to": str(b.date()), "days": int(k)} for a, b, k in runs[:5]]
        if len(days) < 30:
            issues.append({"severity": "warning", "text": f"{plant} has only {len(days)} days of records; scores for it will be unreliable."})
        cov.append(row)
    out["coverage"] = cov
    gap_share = (gap_missing / gap_expected) if gap_expected else 0.0
    out["gap_share"] = gap_share
    if gap_share > 0.05:
        issues.append({"severity": "warning", "text": f"About {gap_share * 100:.0f}% of expected working days have no record. Look at the gap list per plant."})
    if df.date.max().date() > today:
        issues.append({"severity": "warning", "text": f"Some records are dated after today ({df.date.max().date()}). Check the date format."})

    # ---- outliers and rule breaks ----
    d = df.copy()
    pos = d.produced_qty > 0
    d["unit_cost"] = np.where(pos & d.total_cost.notna(), d.total_cost / d.produced_qty.where(pos), np.nan)
    d["rejection"] = np.where(pos & d.rejected_qty.notna(), d.rejected_qty / d.produced_qty.where(pos), np.nan)
    d["utilization"] = np.where(d.capacity_available > 0, d.produced_qty / d.capacity_available.where(d.capacity_available > 0), np.nan)
    d["downtime_share"] = np.where(d.scheduled_hours > 0, d.downtime_hours / d.scheduled_hours.where(d.scheduled_hours > 0), np.nan)
    metrics = {"unit_cost": "Cost per unit", "rejection": "Rejection rate", "utilization": "Capacity utilization", "downtime_share": "Downtime share", "lead_time_days": "Lead time"}
    flagged = pd.Series(False, index=d.index)
    samples, per_metric = [], {}
    d["_prod"] = d["product"].fillna("(none)")
    groups = list(d[["plant", "_prod", *metrics]].groupby(["plant", "_prod"]))
    for m, label in metrics.items():
        cnt = 0
        for (plant, prod), g in groups:
            x = g[m].dropna()
            if len(x) < 15:
                continue
            z = _mod_z(x)
            bad = z[z.abs() > 4.0]
            cnt += len(bad)
            for idx, zz in bad.items():
                flagged.loc[idx] = True
                samples.append({"date": str(d.date[idx].date()), "plant": plant, "product": None if prod == "(none)" else prod, "metric": label,
                                "value": float(x[idx]), "typical": float(x.median()), "score": float(abs(zz))})
        per_metric[label] = cnt
    samples.sort(key=lambda s: -s["score"])
    out["outliers"] = {"by_metric": per_metric, "rows_flagged": int(flagged.sum()), "share": float(flagged.mean()), "samples": samples[:12]}
    rules = {
        "Production above 105% of capacity": int(((d.utilization > 1.05)).sum()),
        "Rejection rate above 10%": int((d.rejection > 0.10).sum()),
        "Downtime longer than scheduled hours": int((d.downtime_hours > d.scheduled_hours).sum()),
        "Cost recorded but nothing produced": int(((d.produced_qty == 0) & (d.total_cost > 0)).sum()),
        "On-time orders above completed orders": int((d.orders_on_time > d.orders_completed).sum()),
    }
    out["rule_breaks"] = [{"rule": k, "count": v} for k, v in rules.items()]
    for k, v in rules.items():
        if v:
            issues.append({"severity": "warning" if "105%" in k else "error", "text": f"{k}: {v} record(s)." + (" Kept as exceptions if intentional." if "105%" in k else "")})
    if flagged.mean() > 0.02:
        issues.append({"severity": "warning", "text": f"{flagged.mean() * 100:.1f}% of rows have a value far from that plant-product's usual level. Review the sample list."})
    if prod_share < 0.95:
        issues.append({"severity": "warning" if prod_share > 0 else "info", "text": f"Only {prod_share * 100:.0f}% of rows have a product, so product-level analysis covers part of the data."})

    # ---- things that cannot be right, and what the import lost ----
    off: list[dict] = []                        # points taken off, each with its reason
    if intake and intake.get("left_out"):
        share = max(intake["left_out"] / max(1, intake["left_out"] + intake["rows"]), intake.get("production_left_out") or 0)
        off.append({"text": f"{intake['left_out']:,} row(s) of the file could not be used" + (f", with {intake['production_left_out'] * 100:.1f}% of the production" if (intake.get("production_left_out") or 0) >= 0.001 else ""), "points": min(60.0, 100 * share)})
    if intake and intake.get("unsure_dates"):
        off.append({"text": f"{intake['unsure_dates'] * 100:.0f}% of the dates can be read day first or month first", "points": min(20.0, 100 * intake["unsure_dates"])})
    holes = [1 - c["share"] for c in comp if c["share"] > 0]
    if holes and np.mean(holes) >= 0.001:
        off.append({"text": f"{np.mean(holes) * 100:.1f}% of the cells in the supplied columns are empty" + (f". {intake['emptied']:,} of them could not be read or were far off" if intake and intake.get("emptied") else ""), "points": min(25.0, 100 * float(np.mean(holes)))})
    broken = ((d.rejection > 0.10) | (d.downtime_hours > d.scheduled_hours) | ((d.produced_qty == 0) & (d.total_cost > 0)) | (d.orders_on_time > d.orders_completed)).mean()
    if broken:
        off.append({"text": f"{broken * 100:.1f}% of the rows break a rule below", "points": min(40.0, 100 * float(broken))})
    from .cleaning import FAR, stuck, unit_gap
    wrong_cost = False
    for g in unit_gap(d.rename(columns={"product": "_x"}).rename(columns={"_x": "product"})):
        t = f"One unit costs {g['ratio']:,.0f} times as much at {g['plant']} as at the other plants" if g["ratio"] > 1 else f"One unit costs {1 / g['ratio']:,.0f} times less at {g['plant']} than at the other plants"
        issues.append({"severity": "error", "text": t + " for the same products. That plant probably counts in another unit, such as boxes, or reports cost in another unit. Its scores cannot be trusted."})
        off.append({"text": f"{g['plant']} seems to use another unit", "points": 30.0}); wrong_cost = True
    t = (d.unit_cost / d.target_unit_cost.where(d.target_unit_cost > 0)).replace([np.inf, -np.inf], np.nan).dropna()
    if len(t) >= 15 and not 1 / FAR < (r := float(t[t > 0].median() if (t > 0).any() else 1)) < FAR:
        issues.append({"severity": "error", "text": f"The cost per unit is {r:,.0f} times the target." if r > 1 else f"The cost per unit is {1 / r:,.0f} times smaller than the target. The cost column is probably in another unit, such as lakh."})
        off.append({"text": "Cost and target cost do not fit together", "points": 40.0}); wrong_cost = True
    u = d.utilization.dropna()
    if len(u) >= 15 and (u.median() < 0.02 or u.median() > FAR):
        issues.append({"severity": "error", "text": f"Production is only {u.median() * 100:.2g}% of the capacity. One of the two columns is probably in another unit." if u.median() < 0.02 else f"Production is {u.median():,.0f} times the capacity. One of the two columns is probably in another unit."})
        off.append({"text": "Production and capacity do not fit together", "points": 40.0})
    frozen = stuck(d)
    for g in frozen[:6]:
        issues.append({"severity": "warning", "text": f"{g['label']} at {g['plant']} is exactly {g['value']:,.6g} on {g['days']} days in a row. A meter may be stuck, or rows were copied."})
    if frozen:
        off.append({"text": "Figures that never change for weeks", "points": min(15.0, 5.0 * len(frozen))})
    if df.date.max().date() > today:
        off.append({"text": "Dates in the future", "points": 10.0})
    out["issues"] = issues

    # ---- score ----
    ok_groups = sum(groups_ok.values()) / len(groups_ok)
    comp_s, gap_s = 100 * ok_groups, 100 - min(100, gap_share * 200)
    out_s, hist_s = 100 - min(100, flagged.mean() * 500), min(100, span_days / 180 * 100)
    base = 0.35 * comp_s + 0.25 * gap_s + 0.20 * out_s + 0.20 * hist_s
    score = max(0.0, base - sum(o["points"] for o in off))
    out["score_before"], out["deductions"] = float(base), [o for o in off if o["points"] >= 0.05]
    out["score"] = float(score)
    out["grade"] = "Good" if score >= 80 else "Fair" if score >= 60 else "Poor"
    out["score_parts"] = [{"part": "Completeness of KPI groups", "score": comp_s, "weight": 35}, {"part": "Date coverage (no gaps)", "score": gap_s, "weight": 25},
                          {"part": "Absence of outliers", "score": out_s, "weight": 20}, {"part": "History length (180 days = full marks)", "score": hist_s, "weight": 20}]

    # ---- what the data still lets you conclude ----
    line_days = d.dropna(subset=["product"]).groupby(["product", "plant"]).date.nunique()
    prod_ok = [p for p, g in line_days.groupby(level=0) if (g >= 30).sum() >= 2]
    concl = []
    n_cat = sum(1 for g in ["Plan achievement", "Quality (rejects)", "Cost", "Capacity", "Machine availability", "Delivery"] if groups_ok[g])
    if out["plants"] < 2:
        concl.append(("Plant ranking", "not possible", "Needs at least two plants."))
    elif span_days < 30:
        concl.append(("Plant ranking", "limited", f"Only {span_days} days of history; scores are noisy."))
    else:
        concl.append(("Plant ranking", "reliable" if n_cat >= 4 else "limited", f"{n_cat} of 6 scoring categories have enough data" + ("." if n_cat >= 4 else "; the others are left out and weights re-balanced.")))
    if wrong_cost or score < 40:
        concl = [("Plant ranking", "not possible" if out["plants"] < 2 else "limited", "The figures contradict each other. Solve the points marked as errors first." if wrong_cost else "Too much of the data is missing or wrong.")]
    cost_ok = groups_ok["Cost"] and prod_share >= 0.8 and not wrong_cost
    concl.append(("Cost comparison between plants", "reliable" if cost_ok else "not possible", "Cost cannot be compared: at least one plant or column is in another unit." if wrong_cost else "Needs cost on at least 80% of rows and a product on most rows." if not cost_ok else "Cost and product are well covered."))
    sel_ok = bool(prod_ok) and groups_ok["Cost"] and not wrong_cost
    concl.append(("Plant selection for a product", "reliable" if sel_ok and len(prod_ok) >= max(1, int(d["product"].nunique() * 0.5)) else "limited" if prod_ok else "not possible",
                  f"{len(prod_ok)} product(s) have 30+ days of history at two or more plants." if prod_ok else "No product has 30+ days of history at two plants."))
    concl.append(("Order allocation (optimiser)", "reliable" if sel_ok and groups_ok["Capacity"] else "limited" if sel_ok else "not possible",
                  "Needs cost per plant and product" + (", plus capacity in the data." if not groups_ok["Capacity"] else ", and capacity is available.") + " Capacity can also come from Plants and products."))
    concl.append(("Backtest of recommendations", "reliable" if span_days >= 150 and cost_ok else "limited" if span_days >= 90 else "not possible", f"{span_days} days of history (150+ recommended)."))
    out["conclusions"] = [{"feature": a, "status": b, "reason": c} for a, b, c in concl]
    return an._clean(out)


def dataset_quality(db, dataset_id: int | None) -> dict:
    df, ds = an.load_frame(db, an.Filters(dataset_id=dataset_id))
    rep = quality_report(df, intake=_intake(db, ds.id if hasattr(ds, "id") else dataset_id, len(df)))
    rep["dataset"] = an.dataset_summary(db, ds)
    return rep


def _intake(db, dataset_id: int, rows: int) -> dict | None:
    """What the production imports of this dataset had to leave out, all files together."""
    from sqlalchemy import select

    from ..models import UploadBatch
    got = [u.validation_summary["intake"] for u in db.scalars(select(UploadBatch).where(UploadBatch.dataset_id == dataset_id, UploadBatch.status == "imported")) if (u.validation_summary or {}).get("intake")]
    if not got:
        return None
    w = sum(i["rows"] for i in got) or 1
    return {"rows": rows, "left_out": sum(i["left_out"] for i in got), "emptied": sum(i["emptied"] for i in got), "cells": sum(i["cells"] for i in got), "unsure_dates": max((i.get("unsure_dates") or 0) for i in got), "production_left_out": sum(i["production_left_out"] * i["rows"] for i in got) / w}
