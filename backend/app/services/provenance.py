"""What a result was made from. Fingerprints tell whether production data, scoring rules or reference data changed between two runs,
and the scoring rules are stored with every run, so an old result can be worked out again after the settings have changed."""
from __future__ import annotations

import hashlib
import json
from datetime import date

import numpy as np
import pandas as pd

from . import scoring as sc

DATA = [c for c in sc.NUM_COLS if c != "target_unit_cost"]          # what the plants recorded; the target cost is reference data
MOVE = 3.0            # points of score that count as a material movement
SHARE_GAP = 0.20      # a metric whose share of filled-in records moved more than this is a change in the data, not at the plant


# ---------------- fingerprints ----------------
def _hash(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()


def _rows(df: pd.DataFrame, cols: list[str]) -> str:
    """Independent of row order and of record numbers, so an undone and repeated import counts as unchanged."""
    m = np.column_stack([df.date.dt.normalize().to_numpy("datetime64[D]").astype("int64").astype("float64"), *[pd.to_numeric(df[c], errors="coerce").to_numpy("float64") for c in ("plant_id", "product_id", *cols)]]) if len(df) else np.zeros((0, 1))
    m = np.where(np.isnan(m), -1.7e308, m) + 0.0
    m = m[np.lexsort(m.T[::-1])] if len(m) else m
    return hashlib.sha256(m.astype("<f8").tobytes()).hexdigest()


def fingerprint(df: pd.DataFrame, weights: dict, rules: dict, settings: dict, ref: dict, names: dict, version: int | None, extra: dict | None = None) -> dict:
    """Four separate marks: production data, scoring rules, reference data and the settings of the automation."""
    month = df.date.dt.strftime("%Y-%m") if len(df) else pd.Series(dtype=str)
    parts = {f"{int(p)}|{m}": [int(len(g)), _rows(g, DATA)[:12]] for (p, m), g in df.groupby([df.plant_id, month])} if len(df) else {}
    t = df[df.target_unit_cost.notna()]
    targets = {str(int(p)): sorted({round(float(v), 6) for v in g.target_unit_cost}) for p, g in t.groupby("product_id")} if len(t) else {}
    out = {"records": int(len(df)), "production": _rows(df, DATA), "parts": parts, "target_rows": _rows(df, ["target_unit_cost"]), "targets": targets, "reference_costs": {names.get(k, str(k)): round(v, 6) for k, v in ref.items()},
           "scoring": _hash([sc.VERSION, {k: float(v) for k, v in weights.items()}, rules, sc.METRICS]), "settings": _hash(settings), "dataset_version": version, "extra": {k: _hash(v) for k, v in (extra or {}).items()}}
    out["dataset"] = _hash([out["production"], out["target_rows"]])[:16]
    out["all"] = _hash([out["production"], out["target_rows"], out["scoring"], out["settings"], out["extra"]])
    return out


def _month(m: str) -> str:
    return f"{date.fromisoformat(m + '-01'):%B %Y}"


def _and(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else f"{', '.join(xs[:-1])} and {xs[-1]}" if xs else ""


EXTRA = {"prices": "selling prices", "orders": "approved orders"}


def compare(old: dict | None, new: dict, old_rules: dict | None, new_rules: dict | None, plants: dict, previous: int | None, scored: bool = True) -> dict:
    """What changed since the last run, kept apart: production data, scoring rules, reference data, settings."""
    out = {"previous_run": previous, "known": bool(old), "production": {"changed": None}, "scoring": {"changed": None}, "reference": {"changed": None}, "settings": {"changed": None}, "nothing": False}
    if not old:
        out["summary"] = "This is the first run on this dataset, so there is nothing to compare with." if not previous else f"Run {previous} was made by an older version that kept no fingerprint of its data, so changes since then cannot be told."
        return out
    lines = []
    if old["production"] != new["production"]:
        a, b = old["parts"], new["parts"]
        where, edited, add = {}, 0, new["records"] - old["records"]
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                p, m = k.split("|")
                where.setdefault(plants.get(int(p), f"Plant {p}"), []).append(m)
                edited += a.get(k, [0])[0] == b.get(k, [0])[0]
        n = f"{abs(add):,} {'record' if abs(add) == 1 else 'records'}"
        how = [*([f"{n} {'more' if add > 0 else 'fewer'}"] if add else []), *(["values of existing records were changed"] if edited or not add else [])]
        places = [f"{p} ({_month(ms[0]) if len(ms) == 1 else f'{_month(ms[0])} to {_month(ms[-1])}'})" for p, ms in where.items()]
        out["production"] = {"changed": True, "records_before": old["records"], "records_now": new["records"], "where": places, "text": f"Production data changed: {_and(how)}. Where: {_and(places)}."}
        lines.append(out["production"]["text"])
    else:
        out["production"] = {"changed": False, "text": "The production data is exactly the same."}
    if scored:
        if old["scoring"] != new["scoring"]:
            w0, w1 = (old_rules or {}).get("weights") or {}, (new_rules or {}).get("weights") or {}
            diff = [{"label": sc.CATEGORY_LABELS[k], "was": w0.get(k), "now": w1.get(k)} for k in w1 if w0.get(k) != w1.get(k)]
            more = [t for t in (f"minimum coverage {(old_rules or {}).get('min_coverage', 0) * 100:.0f}% to {(new_rules or {}).get('min_coverage', 0) * 100:.0f}%" if (old_rules or {}).get("min_coverage") != (new_rules or {}).get("min_coverage") else None,
                                f"method version {(old_rules or {}).get('version')} to {(new_rules or {}).get('version')}" if (old_rules or {}).get("version") != (new_rules or {}).get("version") else None) if t]
            out["scoring"] = {"changed": True, "weights": diff, "text": "The scoring rules changed: " + "; ".join([*[f"{d['label'].lower()} {d['was']:g} to {d['now']:g}" for d in diff if d["was"] is not None], *more] or ["see the configuration"]) + ". This changes the scores, not what the plants did."}
            lines.append(out["scoring"]["text"])
        else:
            out["scoring"] = {"changed": False, "text": "The scoring rules are the same."}
    ref = old["targets"] != new["targets"] or (old["production"] == new["production"] and old["target_rows"] != new["target_rows"])
    ex = [EXTRA.get(k, k) for k in new["extra"] if old.get("extra", {}).get(k) != new["extra"][k]]
    if ref or ex:
        c = [k for k, v in new["reference_costs"].items() if old["reference_costs"].get(k) != v] if ref else []
        out["reference"] = {"changed": True, "text": "Reference data changed: " + _and([*([f"target cost{' of ' + _and(c) if c else 's'}"] if ref else []), *ex]) + ". This is what results are measured against, not what the plants did."}
        lines.append(out["reference"]["text"])
    else:
        out["reference"] = {"changed": False, "text": "The reference data is the same."}
    out["settings"] = {"changed": old["settings"] != new["settings"], "text": "The settings of this automation changed." if old["settings"] != new["settings"] else "The settings of this automation are the same."}
    if out["settings"]["changed"]:
        lines.append(out["settings"]["text"])
    out["nothing"] = not lines
    out["summary"] = " ".join(lines) or f"No relevant input changed since run {previous}: same production data, reference data{', scoring rules' if scored else ''} and settings."
    return out


# ---------------- the rules a run used ----------------
def rules_used(weights: dict, min_coverage: float, ref: dict, names: dict, prints: dict, fresh: dict, detection: list[dict], at: str) -> dict:
    """Everything needed to work the scores out again later."""
    return {"version": sc.VERSION, "weights": {k: float(v) for k, v in weights.items()}, "min_coverage": min_coverage, "reference_costs": {names.get(k, str(k)): v for k, v in ref.items()}, "freshness_limits": fresh["limits"],
            "metrics": [{"key": k, "category": c, "category_label": sc.CATEGORY_LABELS[c], "label": m[0], "unit": m[1], "share_of_category": m[2], "band": m[3], "points": m[4]} for c, ms in sc.METRICS.items() for k, m in ms.items()],
            "detection": detection, "material_score_change": MOVE, "dataset_version": prints["dataset_version"], "dataset_fingerprint": prints["dataset"], "records": prints["records"], "executed_at": at,
            "formula": "Score = sum of (category weight x category score) / sum of the weights of categories that have data. A category score is the weighted mean of its metric scores. A metric score lies on a straight line between the points of its band."}


def compact(r: dict) -> dict:
    """One plant as a run keeps it: enough to show the score, its parts and what is missing."""
    return {"plant_id": r["plant_id"], "plant": r["plant"], "score": r["overall_score"], "partial_score": r["partial_score"], "coverage": r["coverage"], "status": r["status"], "rank": r["rank"], "reliability": r["reliability"],
            "metrics": {m["key"]: {"category": c, "label": m["label"], "value": m["value"], "score": m["score"], "filled": m["filled"], "scored": v["weight"] > 0, "points": v["weight_normalised"] * m["score"] * m["weight_in_category"] / sum(x["weight_in_category"] for x in v["metrics"])}
                        for c, v in r["categories"].items() for m in v["metrics"]}}


SHORT = {"target_achievement": "output against plan", "consistency": "steadiness of daily output", "cost_index": "unit cost", "acceptance_rate": "units accepted", "capacity_utilization": "capacity used", "machine_availability": "machine availability", "on_time_delivery": "orders on time", "lead_time_days": "lead time",
         "material_availability_pct": "material availability", "material_wastage_pct": "material wastage"}


def movement(now: dict, before: dict | None, findings: list[dict]) -> dict | None:
    """Why a plant's score moved between the two periods, both under today's rules."""
    if not before:
        return None
    out = {"plant_id": now["plant_id"], "plant": now["plant"], "now": now["score"], "before": before["score"]}
    a, b = ({k: v for k, v in x["metrics"].items() if v["scored"]} for x in (now, before))      # both under the same rules
    gaps = [SHORT[k] for k in SHORT if (k in a) != (k in b) or (k in a and abs(a[k]["filled"] - b[k]["filled"]) > SHARE_GAP)]
    if now["score"] is None or before["score"] is None:
        return {**out, "change": None, "kind": "data_quality", "material": True, "drivers": [], "text": f"{now['plant']}'s scores cannot be compared, because {'the latest' if now['score'] is None else 'the earlier'} period has too little data" + (f" ({_and(gaps)})." if gaps else ".")}
    ch = now["score"] - before["score"]
    parts = sorted(({"metric": k, "label": SHORT[k], "points": a.get(k, {}).get("points", 0.0) - b.get(k, {}).get("points", 0.0)} for k in {*a, *b}), key=lambda x: -abs(x["points"]))
    drive = [p for p in parts if p["points"] * ch > 0 and abs(p["points"]) >= 0.2 * abs(ch)][:3]
    out |= {"change": ch, "material": abs(ch) >= MOVE, "drivers": drive, "parts": parts}
    head = f"{now['plant']}'s score {'rose' if ch > 0 else 'fell'} {abs(ch):.1f} points"
    if gaps:
        return {**out, "kind": "data_quality", "text": f"{head}, but the data itself changed: {_and(gaps)} {'is' if len(gaps) == 1 else 'are'} not filled in to the same extent in both periods. Do not read this as better or worse performance."}
    if not out["material"]:
        return {**out, "kind": "normal", "text": f"{now['plant']}'s score hardly moved ({ch:+.1f} points)."}
    real = {f["metric"]: f["good"] for f in findings if f["plant_id"] == now["plant_id"]}
    named = [f"{d['label']} ({d['points']:+.1f})" for d in drive]
    hit = [d for d in drive if real.get(d["metric"]) == (ch > 0)]
    if hit:
        return {**out, "kind": "improvement" if ch > 0 else "deterioration", "text": f"{head}, mainly because {_and([d['label'] for d in hit])} {'improved' if ch > 0 else 'got worse'}. Points: {', '.join(named)}."}
    return {**out, "kind": "normal_variation", "text": f"{head}, from {_and(named)}. Each of these is within the plant's normal ups and downs, so it is not reported as {'an improvement' if ch > 0 else 'a problem'}."}


def rescored(plants: list[dict], old: dict | None) -> list[dict]:
    """The same latest period under the rules of the last run: the difference is what the change of rules did."""
    if not old:
        return []
    out = []
    for p in plants:
        w, cats = old["weights"], {}
        for k, m in p["metrics"].items():
            o = next((x for x in old["metrics"] if x["key"] == k), None)
            if o:
                cats.setdefault(o["category"], []).append((o["share_of_category"], float(np.interp(m["value"], o["band"], o["points"]))))
        tw = sum(w.get(c, 0) for c in cats)
        s = sum(w.get(c, 0) * sum(x * y for x, y in v) / sum(x for x, _ in v) for c, v in cats.items()) / tw if tw else None
        if s is not None and p["score"] is not None:
            out.append({"plant_id": p["plant_id"], "plant": p["plant"], "old_rules": s, "new_rules": p["score"], "effect": p["score"] - s})
    return out
