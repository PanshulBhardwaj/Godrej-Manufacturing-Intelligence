"""Backtest: replay past production against the recommendation engine, using ONLY information that existed before each window.

For every (product, window): the units actually produced become the "order". The optimiser sees only history from the 90 days before the
window (no look-ahead) and allocates that order across the plants. Both the real split and the recommended split are then valued with the
unit cost and rejection rate each plant REALLY had in that window, so the comparison is out-of-sample and like-for-like.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from ..models import OptimizationResult
from . import analytics as an
from .solver import SOLVED
from . import optimize as op
from .analytics import ApiError


def _real(d: pd.DataFrame) -> dict:
    out = {}
    for pid, g in d.groupby("plant_id"):
        prod = float(g.produced_qty.sum())
        c = g[g.total_cost.notna() & (g.produced_qty > 0)]
        r = g[g.rejected_qty.notna() & (g.produced_qty > 0)]
        out[int(pid)] = {"plant": g["plant"].iloc[0], "units": prod,
                         "unit_cost": (c.total_cost.sum() / c.produced_qty.sum()) if c.produced_qty.sum() > 0 and c.produced_qty.sum() >= 0.95 * prod else None,
                         "rej": (r.rejected_qty.sum() / r.produced_qty.sum()) if r.produced_qty.sum() > 0 and r.produced_qty.sum() >= 0.95 * prod else None}
    return out


def backtest(db: Session, req: dict, actor: str | None = None) -> dict:
    wd = int(req.get("window_days") or 28)
    lookback, min_hist = int(req.get("lookback_days") or 90), int(req.get("min_history_days") or 30)
    if not 7 <= wd <= 120:
        raise ApiError(422, "bad_window", "window_days must be between 7 and 120.")
    df, ds = an.load_frame(db, an.Filters(dataset_id=req.get("dataset_id")))
    if df.empty:
        raise ApiError(422, "no_history", "The dataset has no records.")
    dmin, dmax = df.date.min().date(), df.date.max().date()
    first = dmin + timedelta(days=min_hist)
    wins, s = [], first
    while s <= dmax:
        e = s + timedelta(days=wd - 1)
        if e > dmax:
            if (dmax - s).days + 1 < 0.8 * wd:
                break
            e = dmax
        wins.append((s, e)); s = e + timedelta(days=1)
    if not wins:
        raise ApiError(422, "too_little_history", f"The dataset spans {(dmax - dmin).days + 1} days; a backtest needs at least {min_hist + wd} days.")
    pids = req.get("product_ids") or sorted(int(x) for x in df.product_id.dropna().unique())
    names = df.dropna(subset=["product_id"]).drop_duplicates("product_id").set_index("product_id")["product"].to_dict()

    rows, skipped = [], []
    for pid in pids:
        for (a, b) in wins:
            d = df[(df.product_id == pid) & (df.date >= pd.Timestamp(a)) & (df.date <= pd.Timestamp(b))]
            label = f"{names.get(float(pid), pid)} {a}→{b}"
            if d.empty or d.produced_qty.sum() <= 0:
                continue
            real = _real(d)
            if any(v["unit_cost"] is None for v in real.values() if v["units"] > 0):
                skipped.append({"product": names.get(float(pid)), "window": f"{a} → {b}", "reason": "Cost data is missing for part of this window, so the real cost cannot be valued."}); continue
            q = sum(v["units"] for v in real.values())
            try:
                r = op.optimize(db, {"dataset_id": ds.id, "product_id": int(pid), "quantity": q, "start_date": a, "deadline": b, "objective": req.get("objective") or "cost",
                                     "history_from": a - timedelta(days=lookback), "history_to": a - timedelta(days=1), "_skip_alternatives": True, "_ignore_commitments": True}, persist=False)
            except ApiError as e:
                skipped.append({"product": names.get(float(pid)), "window": f"{a} → {b}", "reason": e.message}); continue
            if r["status"] not in SOLVED:
                skipped.append({"product": names.get(float(pid)), "window": f"{a} → {b}", "reason": (r.get("message") or "No feasible plan from the earlier history.")[:200]}); continue
            rec = {x["plant_id"]: x["quantity"] for x in r["allocation"] if x["quantity"] > 0}
            miss = [x for x in rec if x not in real or real[x]["unit_cost"] is None]
            if miss:
                skipped.append({"product": names.get(float(pid)), "window": f"{a} → {b}", "reason": "The recommendation used a plant that made none of this product in the window, so its real cost is unknown."}); continue
            act_cost = sum(v["units"] * v["unit_cost"] for v in real.values())
            rec_cost = sum(rec[k] * real[k]["unit_cost"] for k in rec)
            have_rej = all(v["rej"] is not None for v in real.values() if v["units"] > 0) and all(real[k]["rej"] is not None for k in rec)
            act_acc = (1 - sum(v["units"] * v["rej"] for v in real.values() if v["units"] > 0) / q) if have_rej else None
            rec_acc = (1 - sum(rec[k] * real[k]["rej"] for k in rec) / q) if have_rej else None
            overlap = sum(min(real.get(k, {"units": 0})["units"], rec.get(k, 0)) for k in set(real) | set(rec)) / q
            sav = act_cost - rec_cost
            rows.append({"product_id": int(pid), "product": names.get(float(pid)), "window_start": str(a), "window_end": str(b), "units": q, "actual_cost": act_cost,
                         "recommended_cost": rec_cost, "saving": sav, "saving_pct": sav / act_cost if act_cost else None, "actual_acceptance": act_acc, "recommended_acceptance": rec_acc,
                         "overlap": overlap, "actual_split": {v["plant"]: v["units"] for v in real.values() if v["units"] > 0},
                         "recommended_split": {real[k]["plant"]: rec[k] for k in rec}, "outcome": "better" if sav > 0.001 * act_cost else "worse" if sav < -0.001 * act_cost else "same"})
    if not rows:
        raise ApiError(422, "nothing_evaluable", "No window could be evaluated. " + (skipped[0]["reason"] if skipped else ""))

    def agg(rs):
        ac, rc = sum(r["actual_cost"] for r in rs), sum(r["recommended_cost"] for r in rs)
        u = sum(r["units"] for r in rs)
        acc = [r for r in rs if r["actual_acceptance"] is not None]
        ua = sum(r["units"] for r in acc)
        return {"windows": len(rs), "units": u, "actual_cost": ac, "recommended_cost": rc, "saving": ac - rc, "saving_pct": (ac - rc) / ac if ac else None,
                "saving_per_million_units": (ac - rc) / u * 1e6 if u else None, "better": sum(r["outcome"] == "better" for r in rs), "same": sum(r["outcome"] == "same" for r in rs),
                "worse": sum(r["outcome"] == "worse" for r in rs), "avg_overlap": float(np.mean([r["overlap"] for r in rs])),
                "actual_acceptance": sum(r["actual_acceptance"] * r["units"] for r in acc) / ua if ua else None,
                "recommended_acceptance": sum(r["recommended_acceptance"] * r["units"] for r in acc) / ua if ua else None}
    summary = agg(rows)
    by_product = []
    for name in sorted({r["product"] for r in rows}):
        by_product.append({"product": name, **agg([r for r in rows if r["product"] == name])})
    claims = [f"Across {summary['windows']} product-windows ({summary['units']:,.0f} units), replaying the cost-minimising recommendation would have cost about ₹{abs(summary['saving']):,.0f} "
              f"({abs(summary['saving_pct']) * 100:.1f}%) {'less' if summary['saving'] >= 0 else 'more'} than what was actually done, valued at each plant's real unit cost in that window.",
              f"It was cheaper in {summary['better']} windows, equal in {summary['same']} and more expensive in {summary['worse']}.",
              f"The recommended split matched the real split by {summary['avg_overlap'] * 100:.0f}% on average (share of units placed at the same plant)."]
    if summary["actual_acceptance"] is not None:
        claims.append(f"Expected quality: {summary['recommended_acceptance'] * 100:.2f}% accepted with the recommendations vs {summary['actual_acceptance'] * 100:.2f}% in reality.")
    limits = ["Each plant's unit cost is assumed unchanged if it makes more or fewer units; real costs may move with volume and mix.",
              "Capacity is taken from master data/history before the window and the replayed order replaces the plant's regular load.",
              "Only historical production is replayed. Customer deadlines, transport, changeovers and raw-material limits are not modelled.",
              "Past performance does not guarantee future results; this is evidence about the method, not a promise of savings."]
    if ds.data_type == "simulated":
        limits.insert(0, "SIMULATED DATA: the 'real' split here comes from the data generator, not from planners' decisions. This run shows how the backtest works, not how much Godrej could save.")
    out = an._clean({"kind": "backtest", "dataset": an.dataset_summary(db, ds), "request": {"window_days": wd, "lookback_days": lookback, "min_history_days": min_hist,
                     "objective": req.get("objective") or "cost", "products": [names.get(float(p)) for p in pids], "history_start": str(first), "history_end": str(dmax)},
                     "summary": summary, "by_product": by_product, "windows": rows, "skipped": skipped, "claims": claims, "limits": limits})
    rec = OptimizationResult(dataset_id=ds.id, request={**out["request"], "actor": actor}, result=out)
    db.add(rec); db.commit()
    out["id"], out["created_at"] = rec.id, rec.created_at.isoformat()
    return out
