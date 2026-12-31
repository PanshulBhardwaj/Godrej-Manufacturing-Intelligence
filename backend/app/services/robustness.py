"""Does the ranking survive reasonable changes in the weights? (Monte-Carlo + one-at-a-time flip points.)"""
from __future__ import annotations

import numpy as np
from sqlalchemy.orm import Session

from . import analytics as an
from . import recommend as rc
from . import scoring as sc
from .analytics import ApiError


def analyse(items: dict[str, dict], weights: dict[str, float], delta: float = 0.25, trials: int = 1000, seed: int = 42, labels: dict | None = None) -> dict:
    """items: {name: {criterion: score or None}}; weights: {criterion: weight}."""
    labels = labels or {}
    crit = [c for c, w in weights.items() if w > 0]
    names = list(items)
    if len(names) < 2 or not crit:
        raise ApiError(422, "not_enough_to_compare", "At least two plants and one weighted criterion are needed for a robustness check.")
    S = np.array([[items[n].get(c) if items[n].get(c) is not None else np.nan for c in crit] for n in names], dtype=float)
    M = ~np.isnan(S)
    S0 = np.where(M, S, 0.0)
    w0 = np.array([weights[c] for c in crit], dtype=float)

    def overall(W):  # W: trials x criteria -> trials x items
        den = W @ M.T.astype(float)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(den > 0, (W @ S0.T) / den, np.nan)

    base = overall(w0[None, :])[0]
    valid = ~np.isnan(base)
    if valid.sum() < 2:
        raise ApiError(422, "not_enough_data", "Fewer than two plants have a score, so they cannot be compared.")
    order = np.argsort(-np.where(valid, base, -np.inf), kind="stable")
    base_rank = np.empty(len(names), dtype=int); base_rank[order] = np.arange(1, len(names) + 1)

    rng = np.random.default_rng(seed)
    W = w0[None, :] * rng.uniform(1 - delta, 1 + delta, size=(trials, len(crit)))
    sc_t = overall(W)
    k = int(valid.sum())
    ranks = np.zeros((trials, len(names)), dtype=int)
    for t in range(trials):
        row = np.where(np.isnan(sc_t[t]), -np.inf, sc_t[t])
        o = np.argsort(-row, kind="stable")
        ranks[t, o] = np.arange(1, len(names) + 1)
    items_out = []
    for i, n in enumerate(names):
        if not valid[i]:
            items_out.append({"name": n, "base_rank": None, "base_score": None, "p_rank": [], "mean_rank": None, "min_rank": None, "max_rank": None, "p_top": 0.0}); continue
        r = ranks[:, i]
        items_out.append({"name": n, "base_rank": int(base_rank[i]), "base_score": float(base[i]), "p_rank": [float((r == j).mean()) for j in range(1, k + 1)],
                          "mean_rank": float(r.mean()), "min_rank": int(r.min()), "max_rank": int(r.max()), "p_top": float((r == 1).mean())})
    items_out.sort(key=lambda x: (x["base_rank"] is None, x["base_rank"] or 0))
    top = items_out[0]
    gap = float(base[order[0]] - base[order[1]])
    verdict = ("Robust" if top["p_top"] >= 0.95 else "Fairly stable" if top["p_top"] >= 0.75 else "Sensitive")
    text = {"Robust": f"{top['name']} stays first in {top['p_top'] * 100:.0f}% of {trials:,} trials where every weight moves up to ±{delta * 100:.0f}%.",
            "Fairly stable": f"{top['name']} stays first in {top['p_top'] * 100:.0f}% of trials, but the lead can change when weights move by up to ±{delta * 100:.0f}%.",
            "Sensitive": f"The leader depends on the weights: {top['name']} is first in only {top['p_top'] * 100:.0f}% of trials. Treat the top positions as a close call."}[verdict]

    # one-at-a-time: how far must one criterion's weight move before the leader changes?
    flips = []
    share0 = w0 / w0.sum() * 100
    leader0 = int(order[0])
    for ci, c in enumerate(crit):
        others = w0.copy(); others[ci] = 0
        if others.sum() <= 0:
            continue
        def leader_at(g):
            w = others / others.sum() * (100 - g); w[ci] = g
            sc1 = overall(w[None, :])[0]
            return int(np.nanargmax(np.where(np.isnan(sc1), -np.inf, sc1)))
        up = next(((g, leader_at(g)) for g in range(int(np.ceil(share0[ci])), 101) if leader_at(g) != leader0), None)
        down = next(((g, leader_at(g)) for g in range(int(np.floor(share0[ci])), -1, -1) if leader_at(g) != leader0), None)
        flips.append({"criterion": c, "label": labels.get(c, c), "base_share": float(share0[ci]),
                      "raise_to": None if not up else {"share": up[0], "new_leader": names[up[1]]},
                      "lower_to": None if not down else {"share": down[0], "new_leader": names[down[1]]}})
    return {"verdict": verdict, "summary": text, "leader": top["name"], "lead_points": gap, "trials": trials, "delta": delta, "seed": seed,
            "items": items_out, "flips": flips, "criteria": [{"key": c, "label": labels.get(c, c), "weight": float(weights[c]), "share": float(share0[i])} for i, c in enumerate(crit)],
            "notes": ["Weights are perturbed independently and uniformly within ±the chosen percentage; scores themselves are not changed.",
                      "A flip point is where changing ONE weight alone (others rescaled) makes a different plant first.",
                      "Robustness shows sensitivity to the weights, not to errors in the data."]}


def for_rankings(db: Session, f: an.Filters, delta: float, trials: int) -> dict:
    r = an.rankings(db, f, compare_previous=False)
    if r.get("empty"):
        raise ApiError(404, "no_data", r.get("message", "No data."))
    items = {p["plant"]: {c: v["score"] for c, v in p["categories"].items()} for p in r["plants"] if p["overall_score"] is not None}
    res = analyse(items, {c: w for c, w in r["weights"].items()}, delta, trials, labels=sc.CATEGORY_LABELS)
    res.update(scope="Plant performance ranking", dataset=r["dataset"], period=r.get("period"))
    return res


def for_selection(db: Session, req: dict, delta: float, trials: int) -> dict:
    rc.not_past(db, req.get("start_date"), req.get("deadline"))
    r = rc.recommend(db, req, persist=False)
    if len(r["ranking"]) < 2:
        raise ApiError(422, "need_two_plants", "At least two feasible plants are needed to test the ranking. " + (r.get("message") or ""))
    items = {p["plant"]: {c["key"]: c["score"] for c in p["suitability"]["criteria"]} for p in r["ranking"]}
    res = analyse(items, r["request"]["weights"], delta, trials, labels={k: v[0] for k, v in rc.CRITERIA.items()})
    res.update(scope=f"Plant selection for {r['product']['name']}", dataset=r["dataset"], period=None)
    return res
