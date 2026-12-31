"""The workflows. Each step is a small deterministic function over the existing engines; only 'investigate' steps use a language model,
and they are optional, so a report never depends on an AI provider being available.

Findings need two tests before anyone is told about them: the change must be big enough to matter, and bigger than the normal
week-to-week movement of that same plant.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import func, select

from ..models import AuditLog, AutomationRun, AutomationStep, CustomerOrder, DatasetVersion, Decision, OrderInbox, ProductEconomics
from . import allocation as al
from . import analytics as an
from . import assistant as A
from . import automation as au
from . import llm
from . import profit as pf
from . import freshness as fr
from . import provenance as pv
from . import scoring as sc
from . import strategy as st
from .allocation import inr
from .analytics import ApiError
from .automation import Ctx, Option, Step, Workflow
from .logistics import money

MONTH = 30.0
DAILY = {"frequency": "daily", "time": "06:00", "weekday": 0, "day": 1}
SENSITIVITY = Option("sensitivity", "How easily to raise a finding", "normal", "Strict reports only large changes. Alert also reports smaller ones.", "choice", choices=(("strict", "Strict"), ("normal", "Normal"), ("alert", "Alert")))
SCALE = {"strict": 1.6, "normal": 1.0, "alert": 0.6}
USE_AI = Option("use_ai", "Ask the AI agents to look into new findings", True, "Used only if an AI provider is set up. The report is complete without it.", "flag")


def _f(c: Ctx, a: date | None = None, b: date | None = None) -> an.Filters:
    return an.Filters(dataset_id=c.dataset_id, date_from=a, date_to=b)


def _day(d) -> str:
    d = date.fromisoformat(str(d)[:10])
    return f"{d.day} {d:%b %Y}"


# ================= shared: load and check the data =================
def load(c: Ctx) -> dict:
    """Which data is there, which two windows are compared, and has anything changed since the last run?"""
    ds = an.resolve_dataset(c.db, c.dataset_id)
    s = an.dataset_summary(c.db, ds)
    f = s["freshness"]
    if f["state"] == "none":
        raise ApiError(422, "no_data", f["text"])
    end, first, w = date.fromisoformat(f["to"]), date.fromisoformat(f["from"]), int(c.config.get("window_days") or 28)
    if w != 28:                                       # the window is a setting, so the history needed depends on it
        f = fr.describe(first, end, f["records"], f["usable"], au.today(), f["limits"], 2 * w)
    prices = [(e.product_id, str(e.net_selling_price)) for e in c.db.scalars(select(ProductEconomics).order_by(ProductEconomics.product_id))]
    orders = c.db.scalar(select(func.count(CustomerOrder.id)).where(CustomerOrder.dataset_id == ds.id, CustomerOrder.status == "approved"))
    run = c.db.get(au.AutomationRun, c.run_id)
    prev = au.previous(c.db, c, run.automation)
    df, _ = an.load_frame(c.db, _f(c))
    scored, weights, least, ref = run.automation == "plant_performance", an.get_weights(c.db), an.get_min_coverage(c.db), sc.reference_costs(df)
    names = {int(i): n for i, n in df[df.product_id.notna()].groupby("product_id")["product"].first().items()}
    ver = c.db.scalar(select(func.max(DatasetVersion.number)).where(DatasetVersion.dataset_id == ds.id))
    prints = pv.fingerprint(df, weights if scored else {}, {"min_coverage": least} if scored else {}, c.config, ref, names, ver, None if scored else {"prices": prices, "orders": orders})
    was = (prev.result or {}) if prev else {}
    rules = {"version": sc.VERSION, "weights": {k: float(v) for k, v in weights.items()}, "min_coverage": least}
    changes = pv.compare(was.get("inputs"), prints, was.get("scoring"), rules, {int(i): n for i, n in df.groupby("plant_id").plant.first().items()}, prev.id if prev else None, scored)
    return {"dataset": s, "window_days": w, "now": [str(end - timedelta(days=w - 1)), str(end)], "before": [str(end - timedelta(days=2 * w - 1)), str(end - timedelta(days=w))],
            "enough": (end - first).days + 1 >= 2 * w, "age_days": f["days_old"], "freshness": f, "mark": prints["all"], "inputs": prints, "rules": rules, "names": {str(k): v for k, v in names.items()}, "changes": changes, "same_data": changes["nothing"], "previous_run": prev.id if prev else None,
            "summary": f"{s['record_count']:,} records up to {_day(end)}. {changes['summary']}"}


FIELDS = {"produced_qty": "production", "capacity_available": "capacity", "total_cost": "cost", "rejected_qty": "rejected units", "orders_on_time": "on-time orders", "downtime_hours": "downtime"}


def check_data(c: Ctx) -> dict:
    """Completeness of the two windows. Gaps become stated limits; nothing is filled in."""
    m = c.out["load"]
    a, b = date.fromisoformat(m["before"][0]), date.fromisoformat(m["now"][1])
    df = an.slice_dates(an.load_frame(c.db, _f(c))[0], a, b)
    limits, missing = [], []
    for col, name in FIELDS.items():
        share = float(df[col].notna().mean()) if len(df) else 0.0
        if share == 0:
            missing.append(name); limits.append(f"There is no {name} data in this period, so it is not judged.")
        elif share < 0.95:
            limits.append(f"{name.capitalize()} is filled in for only {share * 100:.0f}% of the records.")
    if not m["enough"]:
        limits.insert(0, f"There is less than {2 * m['window_days']} days of data, so changes over time cannot be measured yet.")
    if m["freshness"]["state"] == "stale":            # first, so that it is never hidden behind another limit
        limits.insert(0, f"The newest data is from {_day(b)}, {fr.days(m['age_days'])} ago. This report describes that period, not today.")
    now = df[df.date >= pd.Timestamp(m["now"][0])]
    quiet = sorted(set(df.plant) - set(now.plant))
    limits += [f"{p} has no records in the latest {m['window_days']} days." for p in quiet]
    return {"limits": limits, "missing": missing, "summary": "The data is complete enough to use." if not limits else f"Usable, with {len(limits)} {'limit' if len(limits) == 1 else 'limits'} to state."}


def history(findings: list[dict], prev: list[dict] | None) -> list[dict]:
    """Mark each finding new or ongoing, and return those that have gone away."""
    old = {f["key"] for f in prev or []}
    for f in findings:
        f["state"] = "ongoing" if f["key"] in old else "new"
    return [f for f in prev or [] if f["key"] not in {x["key"] for x in findings}]


def _before(c: Ctx, load_out: dict) -> dict:
    r = c.db.get(au.AutomationRun, load_out["previous_run"]) if load_out["previous_run"] else None
    return (r.result or {}) if r else {}


def investigate(question: str, source: str):
    """Optional AI step. It runs only if there is something new to look into, and an AI provider that may be used."""
    def fn(c: Ctx) -> dict:
        from . import orchestrator
        from .toolbox import Fact
        d, m = c.out["findings"], c.out["load"]
        if not c.config.get("use_ai", True):
            raise A.NotNeeded("AI investigation is switched off in the settings.")
        s = llm.status(m["dataset"]["data_type"])
        if not s["available"]:
            raise A.NotNeeded(f"AI investigation unavailable. {s['reason']}")
        news = [f for f in d["findings"] if f["state"] == "new"]
        if not news:
            raise A.NotNeeded("There is nothing new to investigate.")
        facts = [Fact(x["label"], x["value"], tuple(x["about"])) for f in news[:12] for x in f["facts"]]
        r = orchestrator.brief(question, c.dataset_id, {"name": m["dataset"]["name"], "data_type": m["dataset"]["data_type"]}, facts, source)
        return {**r, "summary": f"{len(r['findings'])} checked {'comment' if len(r['findings']) == 1 else 'comments'} from {', '.join(r['models'])}."}
    return fn


def ai_part(c: Ctx) -> dict:
    """What to tell the reader about the AI step, whatever happened to it."""
    r = c.out.get("investigate")
    if r:
        return {"status": "used", "models": r["models"], "comments": r["findings"], "evidence": r["evidence"], "removed": r["removed"]}
    s = c.db.scalar(select(au.AutomationStep).where(au.AutomationStep.run_id == c.run_id, au.AutomationStep.key == "investigate"))
    return {"status": "failed" if s and s.status == "failed" else "not_used", "reason": (s.error if s else None) or "The AI step did not run.", "comments": []}


# ================= 1. plant performance =================
# metric: label, better direction, smallest change that matters, is it relative?, how to write it, what to do if it gets worse
P = lambda v: f"{v * 100:.1f}%"
METRICS = {
    "cost_index": ("Unit cost, same product mix", -1, 0.015, True, lambda v: f"{v:.3f} of reference", "Compare this plant's labour, energy and material cost per unit with the earlier period{for_product}."),
    "acceptance_rate": ("Units accepted", 1, 0.003, False, lambda v: f"{v * 100:.2f}%", "Check the reject reasons{for_product}, and hold extra volume until the rate recovers."),
    "on_time_delivery": ("Orders on time", 1, 0.03, False, P, "Review late orders with the plant and check whether planned volume exceeds what it can finish."),
    "machine_availability": ("Machine availability", 1, 0.02, False, P, "Review the longest stoppages and bring forward maintenance on the machines behind them."),
    "avg_daily_output": ("Output per day", 1, 0.05, True, lambda v: f"{v:,.0f} units", "Check whether orders, staffing or stoppages held output back."),
    "capacity_utilization": ("Capacity used", 0, 0.05, False, P, "Check whether the plant is running too full or too empty, and whether volume should move."),
    "target_achievement": ("Output against plan", 1, 0.05, False, P, "Ask the plant why it made less than planned, and whether the plan is still realistic."),
    "consistency": ("Steadiness of daily output", 1, 0.05, False, P, "Look at which days fell short and what they have in common."),
    "lead_time_days": ("Lead time", -1, 0.10, True, lambda v: f"{v:.1f} days", "Find out where orders wait, and check material and changeover delays."),
}
EXTRA_METRICS = {          # scored only when an administrator gives this category a weight
    "material_availability_pct": ("Material availability", 1, 3.0, False, lambda v: f"{v:.1f}%", "Check deliveries and stock of the materials that ran short."),
    "material_wastage_pct": ("Material wastage", -1, 0.5, False, lambda v: f"{v:.2f}%", "Check where material is lost and whether a machine needs adjusting."),
}
ALL_METRICS = {**METRICS, **EXTRA_METRICS}
FAMILY = {"avg_daily_output": "output", "target_achievement": "output", "consistency": "output", "capacity_utilization": "output"}      # different views of one problem: never two proposals


def judged(weights: dict) -> dict:
    """Every metric that counts toward the score is also checked for change."""
    return ALL_METRICS if weights.get("resource") else METRICS


def family(key: str) -> tuple[str, str]:
    metric, pid, *_ = key.split(":")
    return FAMILY.get(metric, metric), pid


WORDS = {"cost_index": "unit cost (same product mix)", "acceptance_rate": "share of units accepted", "on_time_delivery": "share of orders on time", "machine_availability": "machine availability", "avg_daily_output": "output per day", "capacity_utilization": "share of capacity used", "target_achievement": "output against plan", "consistency": "steadiness of daily output", "lead_time_days": "lead time", "material_availability_pct": "material availability", "material_wastage_pct": "material wastage"}


def _weekly(df: pd.DataFrame, before: pd.Timestamp, ref: dict) -> dict:
    """Normal week-to-week movement of each metric at one plant: standard deviation of up to 12 weeks before the current window."""
    h = df[(df.date < before) & (df.date >= before - pd.Timedelta(days=84))]
    if h.empty:
        return {}
    ks = [sc.compute_kpis(g, ref) for _, g in h.groupby((before - pd.Timedelta(days=1) - h.date).dt.days // 7)]
    v = {k: [x[k] for x in ks if x.get(k) is not None] for k in ALL_METRICS}
    return {k: float(pd.Series(x).std(ddof=1)) for k, x in v.items() if len(x) >= 4}


def measure(c: Ctx) -> dict:
    m = c.out["load"]
    full, _ = an.load_frame(c.db, _f(c))
    ref, use = sc.reference_costs(full), judged(m["rules"]["weights"])
    (a1, b1), (a0, b0) = ([date.fromisoformat(x) for x in m[k]] for k in ("now", "before"))
    rows, net = [], {}
    for tag, a, b in (("now", a1, b1), ("before", a0, b0)):
        net[tag] = {k: sc.compute_kpis(an.slice_dates(full, a, b), ref).get(k) for k in use}
    for (pid, name), g in full.groupby(["plant_id", "plant"]):
        k1, k0 = sc.compute_kpis(an.slice_dates(g, a1, b1), ref), sc.compute_kpis(an.slice_dates(g, a0, b0), ref)
        normal = _weekly(g, pd.Timestamp(a1), ref)
        for key in use:
            v1, v0 = k1.get(key), k0.get(key)
            if v1 is None:
                continue
            rows.append({"plant_id": int(pid), "plant": name, "metric": key, "now": v1, "before": v0 if m["enough"] else None, "normal": normal.get(key), "network": net["now"][key], "filled": [x.get("filled", {}).get(key, 1.0) for x in (k0, k1)]})
    n = len({r["plant"] for r in rows})
    return {"rows": rows, "network": net, "summary": f"Measured {n} plants over {m['window_days']} days, against the {m['window_days']} days before."}


def score(c: Ctx) -> dict:
    m = c.out["load"]
    full, _ = an.load_frame(c.db, _f(c))
    ref, w, least = sc.reference_costs(full), m["rules"]["weights"], m["rules"]["min_coverage"]
    board = lambda k: sc.rank_plants(an._plant_kpis(an.slice_dates(full, *[date.fromisoformat(x) for x in m[k]]), ref), w, least)
    now, before = board("now"), {r["plant_id"]: pv.compact(r) for r in board("before")} if m["enough"] else {}
    ps = []
    for r in now:
        b = before.get(r["plant_id"])
        ps.append({**pv.compact(r), "change": r["overall_score"] - b["score"] if b and b["score"] is not None and r["overall_score"] is not None else None, "weak": (r["weaknesses"] or [None])[0], "before": b})
    ps = an._clean(ps)
    top = next((p for p in ps if p["rank"] == 1), None)
    return {"plants": ps, "summary": f"{top['plant']} leads with {top['score']:.1f} out of 100." if top else "No plant has enough data for a score."}


def _driver(df: pd.DataFrame, plant_id: int, key: str, m: dict, ref: dict) -> dict | None:
    """The product that explains most of a cost or quality change at a plant, with its effect in rupees per month."""
    g = df[(df.plant_id == plant_id) & df.product_id.notna()]
    (a1, b1), (a0, b0) = ([date.fromisoformat(x) for x in m[k]] for k in ("now", "before"))
    out = []
    for _, p in g.groupby("product_id"):
        k1, k0 = sc.compute_kpis(an.slice_dates(p, a1, b1), ref), sc.compute_kpis(an.slice_dates(p, a0, b0), ref)
        col = "cost_per_unit" if key == "cost_index" else "rejection_rate"
        if k1.get(col) is None or k0.get(col) is None or not k1.get("cost_per_unit"):
            continue
        rate = (k1[col] - k0[col]) * (1 if key == "cost_index" else k1["cost_per_unit"])
        out.append({"product": p["product"].iloc[0], "now": k1[col], "before": k0[col], "per_month": rate * k1["total_production"] / m["window_days"] * MONTH})
    if not out:
        return None
    return {**max(out, key=lambda x: abs(x["per_month"])), "total_per_month": sum(x["per_month"] for x in out)}


def detect(c: Ctx) -> dict:
    m, rows, k = c.out["load"], c.out["measure"]["rows"], SCALE[c.config.get("sensitivity", "normal")]
    full, _ = an.load_frame(c.db, _f(c))
    ref, found, small, gaps = sc.reference_costs(full), [], 0, []
    for r in rows:
        label, better, least, rel, show, todo = ALL_METRICS[r["metric"]]
        if r["before"] is None:
            continue
        if min(r["filled"]) < 0.5 or abs(r["filled"][1] - r["filled"][0]) > pv.SHARE_GAP:       # the records changed, not necessarily the plant
            gaps.append(f"{r['plant']}: {label[0].lower() + label[1:]} cannot be compared. It is filled in for {r['filled'][0] * 100:.0f}% of the earlier records and {r['filled'][1] * 100:.0f}% of the latest.")
            continue
        if better == 0:                                   # best inside a band: judged by whether it moved toward or away from it
            _, _, _, band, pts, _ = sc.METRICS["capacity"]["capacity_utilization"]
            s1, s0 = (float(np.interp(x, band, pts)) for x in (r["now"], r["before"]))
            if abs(s1 - s0) < 5:
                continue
            better = 1 if (s1 > s0) == (r["now"] > r["before"]) else -1
        d = r["now"] - r["before"]
        size = d / r["before"] if rel and r["before"] else d
        noise = 2.5 * r["normal"] * math.sqrt(2 * 7 / m["window_days"]) if r["normal"] is not None else 0.0      # error of a difference between two window averages
        if abs(size) < least * k:
            continue
        if abs(d) < noise * k:
            small += 1
            continue
        good, dr = d * better > 0, _driver(full, r["plant_id"], r["metric"], m, ref) if r["metric"] in ("cost_index", "acceptance_rate") else None
        same_way = dr and (dr["total_per_month"] < 0) == good
        change = f"{abs(size) * 100:.1f}%" if rel else f"{abs(size) * 100:.{2 if r['metric'] == 'acceptance_rate' else 1}f} points"
        ev = [f"{label}: {show(r['before'])} before, {show(r['now'])} now."]
        if r["metric"] == "capacity_utilization":
            ev.append("70% to 90% is the healthy range.")
        if r["network"] is not None and r["metric"] != "avg_daily_output":
            ev.append(f"Whole network now: {show(r['network'])}.")
        if r["normal"] is not None:
            ev.append("This is larger than the plant's normal week-to-week movement.")
        if same_way:
            u = (lambda v: f"₹{v:.2f} a unit") if r["metric"] == "cost_index" else (lambda v: f"{v * 100:.2f}% rejected")
            ev.append(f"Largest part: {dr['product']}, from {u(dr['before'])} to {u(dr['now'])}.")
        verb = f"{'rose' if d > 0 else 'fell'} by {change}"
        t = f"{r['plant']}: {WORDS[r['metric']]} {verb}"
        facts = [{"label": f"{r['plant']}: {label[0].lower() + label[1:]}, earlier {m['window_days']} days", "value": show(r["before"]), "about": [r["plant"]]}, {"label": f"{r['plant']}: {label[0].lower() + label[1:]}, latest {m['window_days']} days", "value": show(r["now"]), "about": [r["plant"]]}]
        cost = dr["total_per_month"] if same_way else None
        if cost is not None:
            facts.append({"label": f"{r['plant']}: {'monthly saving' if cost < 0 else 'extra cost a month'} at current volume from this change", "value": inr(abs(cost)), "about": [r["plant"]]})
        found.append({"key": f"{r['metric']}:{r['plant_id']}:{'up' if good else 'down'}", "metric": r["metric"], "plant": r["plant"], "plant_id": r["plant_id"], "good": good, "title": t, "sentence": f"{WORDS[r['metric']]} at {r['plant']} {verb}", "evidence": ev, "impact_per_month": -cost if cost is not None else None,
                      "action": None if good else todo.replace("{for_product}", f", starting with {dr['product']}" if same_way else ""), "size": abs(size) / (least * k), "facts": facts, "baseline": {"before": r["before"], "now": r["now"], "allowed": max(least * k * (r["before"] if rel else 1), noise * k), "better": better}})
    found.sort(key=lambda f: (f["good"], -(abs(f["impact_per_month"]) if f["impact_per_month"] is not None else 0), -f["size"]))
    prev = _before(c, m)
    gone = history(found, prev.get("findings"))
    bad = sum(not f["good"] for f in found)
    return {"findings": found, "cleared": [f["title"] for f in gone], "ignored_as_noise": small, "not_comparable": gaps, "summary": f"{bad} {'thing' if bad == 1 else 'things'} got worse and {len(found) - bad} improved. {small} smaller {'change was' if small == 1 else 'changes were'} within normal variation."}


def propose_actions(c: Ctx) -> dict:
    """Ask for a decision only when a plant got clearly worse. Small, normal or good changes stay in the report."""
    if not c.config.get("propose", True):
        raise A.NotNeeded("Proposals are switched off in the settings.")
    m, bad = c.out["load"], [f for f in c.out["findings"]["findings"] if not f["good"]]
    least = float(c.config.get("min_problem", 200000))
    # a change in rupees must cost enough; one without a rupee value must be at least twice the size that counts as a change
    big = [f for f in bad if (-f["impact_per_month"] >= least if f["impact_per_month"] is not None else f["size"] >= 2)]
    made, known, plants = [], 0, {}
    for f in big:
        plants.setdefault(f["plant_id"], []).append(f)
    past = [d for d in c.db.scalars(select(Decision).where(Decision.dataset_id == c.dataset_id, Decision.category == "plant_action"))]
    for fs in plants.values():
        mine = next((d for d in past if d.evidence.get("automation_run") == c.run_id and d.evidence.get("plant_id") == fs[0]["plant_id"]), None)
        if mine:                                     # this run was interrupted right after saving it
            made.append({"id": mine.id, "title": mine.title}); continue
        def handled(f):                              # still open, or decided on the basis of data that overlaps this period. A proposal closed because the problem had gone does not stop a new one
            return next((d for d in past if family(f["key"]) in {family(k) for k in d.evidence.get("finding_keys", [])} and (d.status in OPEN or (d.status != "closed" and m["now"][0] <= d.evidence.get("period_end", "")))), None)
        new = []
        for f in fs:
            d = handled(f)
            if not d:
                new.append(f)
            elif d.status in OPEN and f["key"] not in {*d.evidence.get("finding_keys", []), *(u["key"] for u in d.evidence.get("updates", []))}:      # the same problem seen from another side: added to the open proposal
                d.evidence = {**d.evidence, "updates": [*d.evidence.get("updates", []), {"key": f["key"], "run": c.run_id, "at": str(au.today()), "text": f["title"] + "."}]}
                d.history = [*(d.history or []), {"at": str(au.today()), "status": "new finding linked", "by": "Plant Performance Monitoring", "reason": f"Run {c.run_id}: {f['title']}."}]
        known += len(fs) - len(new)
        if not new:
            continue
        cost = -sum(f["impact_per_month"] or 0 for f in new)
        d = Decision(title=f"Act on {new[0]['plant']}: {pv._and([WORDS[f['key'].split(':')[0]] + (' rose' if ' rose ' in f['title'] else ' fell') for f in new])}"[:300], category="plant_action", dataset_id=c.dataset_id, data_class=m["dataset"]["data_type"], status="proposed",
                     evidence={"problem": " ".join(f["title"] + "." for f in new), "evidence": [e for f in new for e in [f["title"] + ".", *f["evidence"]]], "action": " ".join(dict.fromkeys(f["action"] for f in new)), "cost_per_month": cost or None, "plant_id": new[0]["plant_id"], "plant": new[0]["plant"],
                               "finding_keys": [f["key"] for f in new], "normal": {f["key"]: f["baseline"] for f in new}, "condition": {"status": "active", "run": c.run_id, "at": str(au.today())}, "data_age_days": m["age_days"], "period": " to ".join(m["now"]), "period_end": m["now"][1], "risk": "The cause is not known from this data. The plant should confirm it before money is spent." + (f" The data was {fr.days(m['age_days'])} old, so the problem may already have changed." if m["freshness"]["state"] == "stale" else ""), "confidence": "medium" if m["dataset"]["data_type"] == "actual" else "low", "automation_run": c.run_id},
                     history=[{"at": str(au.today()), "status": "proposed", "by": "Plant Performance Monitoring", "reason": f"Run {c.run_id}"}])
        c.db.add(d); c.db.flush(); made.append({"id": d.id, "title": d.title})
    c.db.commit()
    why = f"{len(made)} {'plant needs' if len(made) == 1 else 'plants need'} a decision." if made else "No plant got worse, so there is nothing to approve." if not bad else f"{len(bad)} {'change' if len(bad) == 1 else 'changes'} for the worse, but none large enough to ask for a decision." if not big else "Nothing new to propose."
    return {"proposed": made, "already_known": known, "summary": why + (f" {known} {'problem was' if known == 1 else 'problems were'} already proposed or decided." if known else "")}


def _baseline(c: Ctx, d: Decision, key: str) -> dict | None:
    """What was normal when the problem was reported. Proposals made before this was stored: read it from the steps of the run that made them."""
    b = (d.evidence.get("normal") or {}).get(key)
    if b:
        return b
    s = c.db.scalar(select(au.AutomationStep).where(au.AutomationStep.run_id == (d.evidence.get("automation_run") or 0), au.AutomationStep.key == "measure"))
    metric, pid, *_ = key.split(":")
    r = next((r for r in ((s.output or {}).get("rows", []) if s else []) if r["metric"] == metric and str(r["plant_id"]) == pid), None)
    if not r or r["before"] is None or metric not in ALL_METRICS:
        return None
    _, better, least, rel, *_ = ALL_METRICS[metric]
    noise = 2.5 * r["normal"] * math.sqrt(2 * 7 / c.out["load"]["window_days"]) if r["normal"] is not None else 0.0
    return {"before": r["before"], "now": r["now"], "allowed": max(least * (r["before"] if rel else 1), noise), "better": better}


def conditions(c: Ctx) -> dict:
    """For every open plant problem: is it still there? It compares the latest period with what was normal BEFORE the problem, so a problem that has simply become usual is not called cleared.
    It only records the condition and tells the reviewer. It never approves, closes, implements or deletes anything."""
    m, rows = c.out["load"], {(str(r["plant_id"]), r["metric"]): r for r in c.out["measure"]["rows"]}
    period, out = f"{_day(m['now'][0])} to {_day(m['now'][1])}", {"cleared": [], "returned": [], "partly": []}
    for d in c.db.scalars(select(Decision).where(Decision.dataset_id == c.dataset_id, Decision.category == "plant_action", Decision.status.in_(OPEN)).order_by(Decision.id)):
        e, keys = d.evidence or {}, (d.evidence or {}).get("finding_keys") or []
        gone, still = [], []
        for key in keys:
            metric, pid, *_ = key.split(":")
            b, r = _baseline(c, d, key), rows.get((pid, metric))
            if not b or not r or min(r.get("filled") or [1]) < 0.5:
                still.append(None); continue                                # unknown counts as not cleared
            show, label = ALL_METRICS[metric][4], ALL_METRICS[metric][0]
            worse = (b["before"] - r["now"]) * b["better"]
            (gone if worse < b["allowed"] else still).append(f"{label} is {show(r['now'])} in {period}. It was {show(b['before'])} before the problem and {show(b['now'])} when this was proposed.")
        cond = e.get("condition") or {"status": "active"}
        was = cond["status"]
        now = "cleared" if keys and not still else "partly_cleared" if gone else "active"
        if now == "active" and was in ("cleared", "partly_cleared", "returned"):
            now = "returned"
        ref = {"id": d.id, "title": d.title, "status": d.status}
        if now != was:
            why = {"cleared": "The problem no longer shows in the data. " + " ".join(gone) + " That is back within the size of change that is not reported.", "partly_cleared": "Part of the problem no longer shows in the data. " + " ".join(gone),
                   "returned": "The problem shows in the data again. " + " ".join(x for x in still if x), "active": "The problem is still there."}[now]
            d.evidence = {**e, "condition": {"status": now, "run": c.run_id, "at": str(au.today()), "period": m["now"], "why": why, "data_age_days": m["age_days"]}}
            d.history = [*(d.history or []), {"at": str(au.today()), "status": {"cleared": "condition cleared", "partly_cleared": "condition partly cleared", "returned": "condition returned", "active": "condition active"}[now], "by": "Plant Performance Monitoring", "reason": f"Run {c.run_id}: {why}"}]
            cond = d.evidence["condition"]
        if cond.get("run") == c.run_id and now in ("cleared", "returned", "partly_cleared"):                # also after a repeated step
            out["partly" if now == "partly_cleared" else now].append({**ref, "why": cond["why"]})
    c.db.commit()
    n = {k: len(v) for k, v in out.items()}
    say = [t for t in (f"{n['cleared']} earlier {'problem has' if n['cleared'] == 1 else 'problems have'} cleared and {'waits' if n['cleared'] == 1 else 'wait'} for your review." if n["cleared"] else None, f"{n['partly']} partly cleared." if n["partly"] else None, f"{n['returned']} came back." if n["returned"] else None) if t]
    return {**out, "summary": " ".join(say) or "No open proposal changed its condition."}


def performance_report(c: Ctx) -> dict:
    m, q, s, d = c.out["load"], c.out["check"], c.out["score"], c.out["findings"]
    bad, good = [f for f in d["findings"] if not f["good"]], [f for f in d["findings"] if f["good"]]
    att = {}
    for f in bad:
        att.setdefault(f["plant"], {"plant": f["plant"], "plant_id": f["plant_id"], "reasons": [], "impact_per_month": 0.0})
        att[f["plant"]]["reasons"].append(f["title"].split(": ", 1)[1])
        att[f["plant"]]["impact_per_month"] += f["impact_per_month"] or 0
    ranked = [p for p in s["plants"] if p["score"] is not None]
    low = min(ranked, key=lambda p: p["score"]) if ranked else None
    if low and low["score"] < 65:
        e = att.setdefault(low["plant"], {"plant": low["plant"], "plant_id": low["plant_id"], "reasons": [], "impact_per_month": 0.0})
        e["reasons"].append(f"lowest score in the network, {low['score']:.1f} out of 100" + (f"; weakest on {low['weak'].split(':')[0].lower()}" if low["weak"] else ""))
    attention = sorted(att.values(), key=lambda a: a["impact_per_month"])
    news = sum(f["state"] == "new" for f in bad)
    fresh, moves = m["freshness"], [x for x in (pv.movement(p, p["before"], d["findings"]) for p in s["plants"]) if x]
    if not m["enough"]:
        head = f"There is not enough history to measure change yet. The scores below describe {_day(m['now'][0]) if m['now'][0] >= fresh['from'] else _day(fresh['from'])} to {_day(m['now'][1])}."
    elif bad:
        head = f"{len(bad)} {'measure' if len(bad) == 1 else 'measures'} got worse across {len({f['plant'] for f in bad})} {'plant' if len({f['plant'] for f in bad}) == 1 else 'plants'}. Most important: {bad[0]['sentence']}."
    elif good:
        head = f"No plant got worse. Best improvement: {good[0]['sentence']}."
    else:
        head = None
    big = [x for x in moves if x["material"] and x["kind"] in ("normal_variation", "data_quality")]
    head = (head + (f" Data is {fr.days(m['age_days'])} old." if fresh["state"] == "stale" else "")) if not m["enough"] else fr.headline(fresh, head, "Plant performance is steady. No change was larger than normal variation.")
    odd, gone = [x for x in big if x["kind"] == "normal_variation"], [x for x in big if x["kind"] == "data_quality"]
    if odd and not d["findings"]:
        head += f" {len(odd)} {'score' if len(odd) == 1 else 'scores'} moved, but only within normal ups and downs."
    if gone:
        head += f" {len(gone)} {'score is' if len(gone) == 1 else 'scores are'} not comparable, because data is missing."
    if m["changes"]["scoring"]["changed"]:
        head += " The scoring rules changed since the last run, so do not compare the scores with that run."
    use, sens = judged(m["rules"]["weights"]), SCALE[c.config.get("sensitivity", "normal")]
    nets = c.out["measure"]["network"]
    comp = [[use[k][0], use[k][4](nets["before"][k]) if m["enough"] and nets["before"][k] is not None else "n/a", use[k][4](nets["now"][k])] for k in use if nets["now"][k] is not None]
    old = _before(c, m)
    effect = pv.rescored(s["plants"], old.get("scoring")) if m["changes"]["scoring"]["changed"] else []
    names = {int(k): v for k, v in m["names"].items()}
    ref = sc.reference_costs(an.load_frame(c.db, _f(c))[0])
    detection = [{"metric": k, "label": v[0], "smallest_change": f"{v[2] * sens * 100:g}%" if v[3] else f"{v[2] * sens:g} {'points' if k in EXTRA_METRICS else ''}".strip() if k in EXTRA_METRICS else f"{v[2] * sens * 100:g} points", "and": "more than 2.5 times the plant's normal week-to-week movement, adjusted for the length of the period"} for k, v in use.items()]
    scoring = pv.rules_used(m["rules"]["weights"], m["rules"]["min_coverage"], ref, names, m["inputs"], fresh, detection, au.iso(au.now_utc()))
    follow = c.out.get("conditions") or {"cleared": [], "returned": [], "partly": []}
    cell = {(r["plant"], r["metric"]): r for r in c.out["measure"]["rows"]}
    show = [k for k in use if any((p["plant"], k) in cell for p in s["plants"])]
    rep = {"headline": head, "mark": m["mark"], "same_data": m["same_data"], "period": m["now"], "compared_with": m["before"] if m["enough"] else None, "dataset": m["dataset"]["name"], "data_type": m["dataset"]["data_type"],
           "freshness": fresh, "inputs": m["inputs"], "changes": m["changes"], "scoring": scoring, "plants": [{k: v for k, v in p.items() if k != "weak"} for p in s["plants"]], "movements": moves, "rule_effect": effect, "not_comparable": d["not_comparable"], "conditions": follow,
           "findings": d["findings"], "cleared": d["cleared"], "attention": attention, "proposals": (c.out.get("propose") or {"proposed": []})["proposed"], "ai": ai_part(c), "limits": [*q["limits"], *[f"{p['plant']}: {p['reliability']['text']}" for p in s["plants"] if p["reliability"]["level"] != "full"], *d["not_comparable"]],
           "numbers": [{"label": "Got worse", "value": str(len(bad)), "sub": f"{news} new since the last run"}, {"label": "Improved", "value": str(len(good))}, {"label": "Within normal variation", "value": str(d["ignored_as_noise"]), "sub": "noted, not raised"}],
           "tables": [{"title": "Whole network", "columns": ["Measure", "Earlier period", "Latest period"], "rows": comp},
                      {"title": "Plants in the latest period", "columns": ["Plant", "Score", "Data coverage", "Change", *[use[k][0] for k in show]],
                       "rows": [[p["plant"], f"{p['score']:.1f}" if p["score"] is not None else "Not scored", f"{p['coverage'] * 100:.0f}%", f"{p['change']:+.1f}" if p["change"] is not None else "n/a", *[use[k][4](cell[p["plant"], k]["now"]) if (p["plant"], k) in cell else "n/a" for k in show]] for p in s["plants"]]}],
           "assumptions": [f"The latest {m['window_days']} days are compared with the {m['window_days']} days before. The windows hold whole weeks, so weekends do not distort them.",
                           "A change is raised only if it is large enough to matter and larger than that plant's normal weekly movement.", "Cost is compared for the same product mix, so making more of an expensive product does not count as a cost increase.",
                           "Monthly rupee effects use the latest volume and are estimates."]}
    return {"report": rep, "summary": head}


# ================= 2. profit leakage =================
def unit_costs(c: Ctx) -> dict:
    """Like-for-like cost per unit, by product and plant: which costs went up, and which part of the cost is behind it."""
    m, k = c.out["load"], SCALE[c.config.get("sensitivity", "normal")]
    if not m["enough"]:
        return {"items": [], "summary": "Not enough history to measure cost changes."}
    full, _ = an.load_frame(c.db, _f(c))
    d = full[full.product_id.notna() & (full.produced_qty > 0) & full.total_cost.notna()]
    a1, a0, b0 = pd.Timestamp(m["now"][0]), pd.Timestamp(m["before"][0]), pd.Timestamp(m["before"][1])
    out, seen = [], 0
    for (pid, plid), g in d.groupby(["product_id", "plant_id"]):
        n, b = g[g.date >= a1], g[(g.date >= a0) & (g.date <= b0)]
        if n.empty or b.empty:
            continue
        seen += 1
        u = lambda x, col="total_cost": float(x[col].sum() / x.produced_qty.sum()) if x[col].notna().all() else None
        u1, u0 = u(n), u(b)
        h = g[(g.date < a1) & (g.date >= a1 - pd.Timedelta(days=84))]
        wk = h.groupby((a1 - pd.Timedelta(days=1) - h.date).dt.days // 7)[["total_cost", "produced_qty"]].sum()
        sd = float((wk.total_cost / wk.produced_qty).std(ddof=1)) if len(wk) >= 4 else 0.0
        up = u1 - u0
        if up < max(0.015 * k * u0, 2.5 * k * sd * math.sqrt(2 * 7 / m["window_days"])):
            continue
        parts = {n_: (u(n, col) - u(b, col)) for col, n_ in (("labor_cost", "labour"), ("energy_cost", "energy")) if u(n, col) is not None and u(b, col) is not None}
        if len(parts) == 2:
            parts["materials and other"] = up - sum(parts.values())
        main = max(parts, key=parts.get) if parts else None
        monthly = up * float(n.produced_qty.sum()) / m["window_days"] * MONTH
        name, plant = g["product"].iloc[0], g["plant"].iloc[0]
        ev = [f"Cost per unit: ₹{u0:.2f} before, ₹{u1:.2f} now ({up / u0 * 100:.1f}% more)."] + ([f"Largest part of the rise: {main}, ₹{parts[main]:.2f} a unit."] if main and parts[main] > 0 else [])
        out.append({"key": f"cost_up:{int(pid)}:{int(plid)}", "title": f"{name} costs more to make at {plant}", "plant": plant, "plant_id": int(plid), "good": False, "impact_per_month": -monthly, "evidence": ev,
                    "action": f"Ask {plant} what changed in {main or 'its costs'} for {name}, and confirm it with the invoices before acting.",
                    "facts": [{"label": f"{name} at {plant}: rise in cost per unit", "value": f"₹{up:.2f}", "about": [name, plant]}, {"label": f"{name} at {plant}: extra cost a month at current volume", "value": inr(monthly), "about": [name, plant]}]})
    out.sort(key=lambda x: x["impact_per_month"])
    return {"items": out, "summary": f"Checked {seen} product and plant pairs. {len(out)} {'costs' if len(out) == 1 else 'cost'} more than normal variation explains."}


def quality_cost(c: Ctx) -> dict:
    a, b = _look(c)
    s = pf.summary(c.db, _f(c, a, b))
    if s.get("empty"):
        raise ApiError(422, "no_cost", s["message"])
    k = MONTH / ((b - a).days + 1)
    rows = [{"plant": p["plant"], "per_month": p["rejects_cost"] * k, "share": p["rejects_cost"] / p["cost"]} for p in s["plants"] if p["rejects_cost"] is not None]
    rows.sort(key=lambda r: -r["per_month"])
    t = s["total"]["rejects_cost"]
    return {"rows": rows, "total_per_month": t * k if t is not None else None, "summary": f"Rejected units cost about {inr(t * k)} a month." if t is not None else "There is no rejection data."}


def _look(c: Ctx) -> tuple[date, date]:
    m = c.out["load"]
    b = date.fromisoformat(m["now"][1])
    return max(date.fromisoformat(m["dataset"]["date_min"]), b - timedelta(days=int(c.config.get("lookback_days") or 91) - 1)), b


def margins(c: Ctx) -> dict:
    """Contribution of each product, now and before. Lower margins with steady prices mean cost, not pricing."""
    m = c.out["load"]
    get = lambda w: {p["product"]: p for p in pf.summary(c.db, _f(c, *[date.fromisoformat(x) for x in m[w]])).get("products", [])}
    now, before = get("now"), get("before") if m["enough"] else {}
    rows = [{"product": n, "pct": p["contribution_pct"], "before": (before.get(n) or {}).get("contribution_pct"), "per_month": p["contribution"] / m["window_days"] * MONTH} for n, p in now.items() if p["contribution_pct"] is not None]
    rows.sort(key=lambda r: r["pct"])
    un = [n for n, p in now.items() if p["contribution_pct"] is None]
    return {"rows": rows, "unpriced": un, "summary": f"Lowest margin: {rows[0]['product']}, {rows[0]['pct'] * 100:.1f}% of its revenue." if rows else "No selling prices are on file, so margins cannot be compared."}


def freight(c: Ctx) -> dict:
    a, b = _look(c)
    try:
        r = st.freight(c.db, _f(c, a, b), 1)
    except ApiError as x:
        return {"rows": [], "total_per_month": None, "limit": x.message, "summary": x.message}
    return {"rows": r["by_plant"], "total_per_month": r["total"], "products": r["products"], "limit": None, "summary": f"Freight and loading cost about {inr(r['total'])} a month."}


def savings(c: Ctx) -> dict:
    """Existing opportunity and strategy engines. Single savings overlap, so only the strategy engine's total is ever shown as a total."""
    a, b = _look(c)
    f, days = _f(c, a, b), (b - a).days + 1
    o, s = pf.opportunities(c.db, f), st.compare(c.db, f, 12)
    checks = st.check(c.db, f, s)
    best = {x["id"]: x for x in s["strategies"]}
    items = [{**x, "per_month": x["saving"] / days * MONTH, "feasibility": "high" if x["kind"] == "shift_volume" else "medium"} for x in o["items"]]
    return {"items": items, "period": o["period"], "days": days, "missing": o["missing"], "checks": checks, "combined_per_year": best["S6"]["saving"] if "S6" in best else None, "low": best["S6"]["sensitivity"][0]["saving"] if "S6" in best else None,
            "high": best["S6"]["sensitivity"][1]["saving"] if "S6" in best else None, "assumptions": s["assumptions"][:3], "summary": f"Found {o.get('total_found', 0)} possible savings. Four checks passed."}


WEIGHT = {"high": 1.0, "medium": 0.6}


def leaks(c: Ctx) -> dict:
    """Two lists, never mixed: costs that are rising now, and savings that are possible. Ranked by money and by how hard they are."""
    up, s = c.out["unit_costs"]["items"], c.out["savings"]
    can = [{"key": f"saving:{x['title']}", "title": x["title"], "good": False, "impact_per_month": -x["per_month"], "evidence": [*x["evidence"], x["calculation"] + "."], "action": x["action"], "feasibility": x["feasibility"], "risk": x["risk"], "confidence": x["confidence"],
            "rank": x["per_month"] * WEIGHT[x["feasibility"]], "facts": [{"label": f"{x['title']}: possible saving a month, estimate", "value": inr(x["per_month"]), "about": []}]} for x in s["items"]]
    can.sort(key=lambda x: -x["rank"])
    prev = _before(c, c.out["load"])
    found = up + can[:12]
    gone = history(found, prev.get("findings"))
    return {"findings": found, "rising": len(up), "savings_shown": len(can[:12]), "savings_total": len(can), "cleared": [f["title"] for f in gone], "summary": f"{len(up)} rising {'cost' if len(up) == 1 else 'costs'}. {len(can)} possible savings ranked by money and effort."}


OPEN = ("proposed", "deferred", "needs_analysis", "approved", "in_progress")


def propose(c: Ctx) -> dict:
    """Put the largest new savings in Decisions for a person to judge. Nothing is approved here, and nothing is proposed twice."""
    n, least, s = int(c.config.get("max_proposals", 3)), float(c.config.get("min_saving", 200000)), c.out["savings"]
    if n == 0:
        raise A.NotNeeded("Proposals are switched off in the settings.")
    by, ds, made, known, small, over = {x["title"]: x for x in s["items"]}, c.out["load"]["dataset"], [], 0, 0, 0
    top = max((x["per_month"] for x in s["items"]), default=0)
    for f in [f for f in c.out["findings"]["findings"] if f["key"].startswith("saving:")]:
        o = by[f["title"]]
        if o["per_month"] < least:
            small += 1; continue
        past = c.db.scalars(select(Decision).where(Decision.title == o["title"], Decision.dataset_id == c.dataset_id).order_by(Decision.id.desc())).first()
        if past and (past.evidence or {}).get("automation_run") == c.run_id:        # this very run was interrupted after proposing it
            made.append({"id": past.id, "title": past.title}); continue
        if past and (past.status in OPEN or past.status == "rejected" and float(past.expected_saving or 0) * 1.25 >= o["saving"]):
            known += 1; continue                                                     # already being handled, or turned down and not much bigger since
        if len(made) >= n:
            over += 1; continue
        d = Decision(title=o["title"], category=o["kind"], dataset_id=c.dataset_id, data_class=ds["data_type"], expected_saving=money(o["saving"]), status="proposed",
                     evidence={**{k: o[k] for k in ("problem", "evidence", "action", "current_cost", "alternative_cost", "calculation", "risk", "assumptions", "confidence", "feasibility")}, "period": s["period"], "per_month": o["per_month"], "automation_run": c.run_id},
                     history=[{"at": str(au.today()), "status": "proposed", "by": "Profit Leakage Detection", "reason": f"Run {c.run_id}"}])
        c.db.add(d); c.db.flush()
        made.append({"id": d.id, "title": d.title})
    c.db.commit()
    why = f"{len(made)} new {'proposal is' if len(made) == 1 else 'proposals are'} waiting for a decision." if made else "No possible savings were found." if not s["items"] else \
        f"{len(s['items'])} possible savings were found, but the largest is about {inr(top)} a month, below your limit of {inr(least)}." if top < least else "Nothing new to propose."
    if known:
        why += f" {known} {'was' if known == 1 else 'were'} already proposed or decided earlier."
    if over:
        why += f" {over} more {'waits' if over == 1 else 'wait'} for the next run, because at most {n} are proposed at a time."
    return {"proposed": made, "already_known": known, "below_limit": small, "summary": why}


def leakage_report(c: Ctx) -> dict:
    m, d, s, q, mg, fr = (c.out[k] for k in ("load", "findings", "savings", "quality", "margins", "freight"))
    up, can, pr = [f for f in d["findings"] if f["key"].startswith("cost_up")], [f for f in d["findings"] if f["key"].startswith("saving")], c.out.get("propose") or {"proposed": []}
    extra = -sum(f["impact_per_month"] for f in up)
    head = (f"{len(up)} product {'cost is' if len(up) == 1 else 'costs are'} rising, adding about {inr(extra)} a month. " if up else "No product cost is rising beyond normal variation. ") + \
           (f"Acting on all savings together could be worth about {inr(s['combined_per_year'])} a year (estimate)." if s["combined_per_year"] else "")
    rep = {"headline": head.strip(), "mark": m["mark"], "same_data": m["same_data"], "freshness": m["freshness"], "inputs": m["inputs"], "changes": m["changes"], "period": m["now"], "compared_with": m["before"] if m["enough"] else None, "dataset": m["dataset"]["name"], "data_type": m["dataset"]["data_type"],
           "findings": d["findings"], "cleared": d["cleared"], "attention": [{"plant": f["plant"], "plant_id": f["plant_id"], "reasons": [f["title"]], "impact_per_month": f["impact_per_month"]} for f in up], "proposals": pr["proposed"], "ai": ai_part(c),
           "limits": c.out["check"]["limits"] + ([fr["limit"]] if fr["limit"] else []) + [f"No selling price for {p}, so its margin is not shown." for p in mg["unpriced"]] + s["missing"],
           "numbers": [{"label": "Cost increases, a month", "value": inr(extra) if up else "None", "sub": "measured on recorded costs"}, {"label": "Possible saving, a year", "value": inr(s["combined_per_year"]) if s["combined_per_year"] else "n/a", "sub": f"estimate; {inr(s['low'])} to {inr(s['high'])}" if s["low"] else "estimate"},
                       {"label": "Cost of rejects, a month", "value": inr(q["total_per_month"]) if q["total_per_month"] is not None else "n/a"}, {"label": "Freight, a month", "value": inr(fr["total_per_month"]) if fr["total_per_month"] is not None else "n/a"}],
           "tables": [{"title": "Possible savings, largest and easiest first", "columns": ["Saving", "Estimate a month", "How easy", "Confidence"], "rows": [[f["title"], inr(-f["impact_per_month"]), "Easier: no project needed" if f["feasibility"] == "high" else "Needs a plant review", f["confidence"].capitalize()] for f in can]},
                      {"title": "Contribution by product", "columns": ["Product", "Earlier period", "Latest period", "Contribution a month"], "rows": [[r["product"], P(r["before"]) if r["before"] is not None else "n/a", P(r["pct"]), inr(r["per_month"])] for r in mg["rows"]]},
                      {"title": "Cost of rejected units", "columns": ["Plant", "A month", "Share of plant cost"], "rows": [[r["plant"], inr(r["per_month"]), P(r["share"])] for r in q["rows"]]},
                      {"title": "Freight and loading", "columns": ["Plant", "A month"], "rows": [[r["plant"], inr(r["cost"])] for r in fr["rows"]]}],
           "assumptions": ["Every saving here is an estimate. None has been achieved. Actual results are recorded in Decisions.", "Single savings overlap, so do not add them together. The yearly figure is recalculated for the whole network at once.", *s["assumptions"]]}
    return {"report": an._clean(rep), "summary": rep["headline"]}


# ================= 3. customer orders =================
ORDER_COLUMNS = {"product": ("product", "product name", "item", "sku", "material"), "destination": ("destination", "city", "ship to", "delivery city", "location"), "quantity": ("quantity", "qty", "units", "order quantity"),
                 "due_date": ("due date", "deadline", "delivery date", "required date", "need by", "due"), "priority": ("priority",), "reference": ("reference", "order no", "order number", "order id", "po number", "po", "customer reference"), "customer": ("customer", "customer name", "buyer")}


def _resolve(db, raw: dict) -> tuple[dict, list[str]]:
    """Turn the words on an order into records. Anything unclear is a question for a person, never a guess."""
    from . import ingestion as ing
    from .toolbox import _find, names
    known, ok, ask = names(db), {}, []
    for k in ("product", "destination"):
        v = str(raw.get(k) or "").strip()
        if not v:
            ask.append(f"The {k} is missing."); continue
        try:
            ok[k + "_id"], ok[k] = _find(k, v, known)
        except ValueError as x:
            options = ", ".join(n for _, n in known[k][:8])
            ask.append(f"The {x}. Known {k}s: {options}.")
    q, bad = ing.parse_numbers(pd.Series([raw.get("quantity")], dtype=object))
    v = q.iloc[0]
    if pd.isna(v) or v <= 0 or v != int(v) or v > 2_000_000_000:
        ask.append("The quantity must be a whole number above zero.")
    else:
        ok["quantity"] = int(v)
    if raw.get("due_date"):
        t = str(raw["due_date"]).strip()
        d = ing.parse_dates(pd.Series([t], dtype=object)).iloc[0]
        if pd.isna(d):
            ask.append(f"The delivery date '{t[:30]}' could not be read.")
        elif d.date() < au.today():
            ask.append(f"The delivery date {_day(d.date())} has already passed.")
        else:
            ok["due_date"] = str(d.date())
    else:
        ask.append("The delivery date is missing.")
    pr = str(raw.get("priority") or "normal").strip().lower()
    if pr not in al.SAFETY_DAYS:
        ask.append(f"The priority must be one of: {', '.join(al.SAFETY_DAYS)}.")
    ok["priority"] = pr
    return ok, ask


def read_order(c: Ctx) -> dict:
    o = c.db.get(OrderInbox, c.input.get("inbox_id"))
    if not o:
        raise ApiError(404, "not_found", "The order is no longer in the inbox.")
    if o.order_id:
        raise A.NotNeeded(f"This order already has a recommendation (order {o.order_id}).")
    ok, ask = _resolve(c.db, o.raw)
    if not ask:
        twin = c.db.scalar(select(CustomerOrder).where(CustomerOrder.dataset_id == o.dataset_id, CustomerOrder.product_id == ok["product_id"], CustomerOrder.destination_id == ok["destination_id"], CustomerOrder.quantity == ok["quantity"],
                                                       CustomerOrder.due_date == date.fromisoformat(ok["due_date"]), CustomerOrder.status.in_(("proposed", "needs_analysis", "approved")), CustomerOrder.is_demo.is_(False)))
        if twin and not o.raw.get("confirmed_not_duplicate"):
            ask.append(f"This looks the same as order {twin.id}: same product, city, quantity and date. Confirm that it is a separate order.")
    label = f"{ok['quantity']:,} {ok['product']} to {ok['destination']} by {_day(ok['due_date'])}" if not ask else (o.reference or f"Inbox order {o.id}")
    return {"inbox_id": o.id, "order": ok, "questions": ask, "label": label, "summary": label + "." if not ask else f"{len(ask)} {'question' if len(ask) == 1 else 'questions'} must be answered first."}


def _ready(c: Ctx) -> dict:
    r = c.out["read"]
    if r["questions"]:
        raise A.NotNeeded("The order needs more information first.")
    return r["order"]


def _request(c: Ctx, o: dict, **k) -> dict:
    return {"dataset_id": c.dataset_id, "product_id": o["product_id"], "destination_id": o["destination_id"], "quantity": o["quantity"], "due_date": date.fromisoformat(o["due_date"]), "priority": o["priority"], "objective": "landed", **k}


def eligible(c: Ctx) -> dict:
    o = _ready(c)
    r = A.a_selection(c.db, {"dataset_id": c.dataset_id, **o}, {})
    yes, no = [x["plant"] for x in r["ranking"]], [{"plant": x["plant"], "reason": x["reasons"][0]} for x in r["excluded"]]
    return {"plants": yes, "excluded": no, "raw": {"ranking": [{"plant_id": x["plant_id"]} for x in r["ranking"]]}, "summary": f"{len(yes)} of {len(yes) + len(no)} plants can make it: {', '.join(yes)}." if yes else "No plant can make this product."}


def lanes(c: Ctx) -> dict:
    o = _ready(c)
    r = A.a_lanes(c.db, o, {})
    return {"raw": r, "summary": f"Freight worked out from {len(r)} plants to {o['destination']}."}


def allocate(c: Ctx) -> dict:
    r = al.allocate(c.db, _request(c, _ready(c)))
    p = r["plan"]
    return {"result": r, "summary": f"{' and '.join(x['plant'] for x in p['rows'])}: {inr(p['landed'])} delivered." if p else r["message"]}


def verify(c: Ctx) -> dict:
    """Independent re-check, before a person is asked to approve anything."""
    a, o = c.out["allocate"]["result"], c.out["read"]["order"]
    r = A.v_allocation(c.db, o, {"allocate": a, "eligibility": c.out["eligible"]["raw"], "lanes": c.out["lanes"]["raw"]})["checks"]
    return {"checks": r, "summary": f"{len(r)} checks passed." if a["plan"] else "There is no plan to check."}


def alternatives(c: Ctx) -> dict:
    a = c.out["allocate"]["result"]
    _ready(c)
    if not a["plan"]:
        e = a.get("earliest_full_delivery")
        return {"rows": [], "later": e, "summary": f"The whole order could be delivered by {_day(e)}." if e else "No delivery date was found within two years."}
    rows, best = [], a["plan"]
    for x in a["options"]:
        if x["plan"] and [r["plant_id"] for r in best["rows"]] != [x["plant_id"]]:
            rows.append({"what": f"Only {x['plant']}", "landed": x["plan"]["landed"], "difference": x["plan"]["landed"] - best["landed"], "delivery": x["plan"]["delivery_date"]})
    for x in a["comparisons"]:
        if x["kind"] == "objective" and x["feasible"] and not x["same_as_plan"]:
            rows.append({"what": f"{x['label']}: " + " + ".join(f"{k} {v:,}" for k, v in x["split"].items()), "landed": x["landed"], "difference": x["difference"], "delivery": x["delivery_date"]})
    return {"rows": rows[:6], "later": None, "summary": f"{len(rows[:6])} other {'way' if len(rows[:6]) == 1 else 'ways'} to make it compared."}


def still_wanted(c: Ctx, step: str) -> None:
    """A step that took too long keeps working in the background. Before it changes or sends anything it looks whether the app has given up on it."""
    if c.db.scalar(select(AutomationRun.status).where(AutomationRun.id == c.run_id)) not in ("running", None) or c.db.scalar(select(AutomationStep.status).where(AutomationStep.run_id == c.run_id, AutomationStep.key == step)) == "failed":
        raise ApiError(409, "given_up", "This run was given up in the meantime, so nothing was sent.")


def submit(c: Ctx) -> dict:
    """Save the checked recommendation as a proposal. Capacity is reserved only when a person approves it."""
    r, a = c.out["read"], c.out.get("allocate")
    o = c.db.get(OrderInbox, r["inbox_id"])
    if not r["questions"] and not all(k in c.out for k in ("allocate", "verify", "alternatives")):
        raise ApiError(409, "not_verified", "The plan was not finished and checked, so it was not sent for approval.")
    if r["questions"]:
        o.status, o.issues = "needs_information", r["questions"]
    elif not a["result"]["plan"]:
        o.status, o.issues = "cannot_fulfil", [a["result"]["message"]]
    elif not o.order_id:
        note = " ".join(x for x in (f"Reference {o.reference}." if o.reference else "", f"Customer: {o.raw.get('customer')}." if o.raw.get("customer") else "") if x) or None
        x = _request(c, r["order"])
        co = CustomerOrder(dataset_id=c.dataset_id, product_id=x["product_id"], destination_id=x["destination_id"], quantity=x["quantity"], start_date=date.fromisoformat(a["result"]["request"]["start_date"]), due_date=x["due_date"], priority=x["priority"],
                           status="proposed", note=note, request=al.clean(x), result=a["result"])
        c.db.add(co); c.db.flush()                       # one transaction: the inbox can never point to an order that was not saved, or save it twice
        c.db.add(AuditLog(action="order_created", detail={"id": co.id, "inbox_id": o.id, "run_id": c.run_id, "dataset_id": co.dataset_id, "after": {"status": "proposed", "product_id": co.product_id, "destination_id": co.destination_id, "quantity": co.quantity, "due_date": co.due_date}}, actor=o.created_by))
        o.order_id, o.status, o.issues = co.id, "recommended", []
    still_wanted(c, "submit")
    c.db.commit()
    return {"status": o.status, "order_id": o.order_id, "summary": {"recommended": f"Order {o.order_id} is waiting for approval. No capacity is reserved yet.", "needs_information": "Sent back for more information.", "cannot_fulfil": "Marked as not possible by the requested date."}[o.status]}


def order_report(c: Ctx) -> dict:
    r, s, a, alt = c.out["read"], c.out["submit"], (c.out.get("allocate") or {}).get("result"), c.out.get("alternatives")
    rep = {"order_id": s["order_id"], "inbox_id": r["inbox_id"], "order_status": s["status"], "label": r["label"], "findings": [], "attention": [], "limits": [], "assumptions": [], "tables": [], "numbers": [], "questions": r["questions"], "ai": {"status": "not_used", "reason": "Orders are decided by calculation only.", "comments": []}}
    ds = an.dataset_summary(c.db, an.resolve_dataset(c.db, c.dataset_id))
    rep |= {"dataset": ds["name"], "data_type": ds["data_type"]}
    if r["questions"]:
        rep["headline"] = f"{r['label']}: more information is needed before it can be planned."
        return {"report": rep, "summary": rep["headline"]}
    rep["tables"].append({"title": "Plants that cannot take it", "columns": ["Plant", "Reason"], "rows": [[x["plant"], " ".join(x["reasons"])] for x in a["excluded"]]} if a["excluded"] else {"title": "", "columns": [], "rows": []})
    rep["assumptions"] = a["assumptions"]
    p = a["plan"]
    if not p:
        rep["headline"] = f"{r['label']}: not possible by that date. " + (f"The earliest full delivery is {_day(alt['later'])}." if alt and alt["later"] else a["message"])
        rep["attention"] = [{"plant": None, "reasons": [a["message"]], "impact_per_month": None}]
        return {"report": rep, "summary": rep["headline"]}
    who = " and ".join(f"{x['plant']} ({x['units']:,})" if len(p["rows"]) > 1 else x["plant"] for x in p["rows"])
    rep["headline"] = f"{r['label']}: make it at {who} for {inr(p['landed'])} delivered."
    rep["numbers"] = [{"label": "Making, with rejects", "value": inr(p["manufacturing"] + p["quality_loss"])}, {"label": "Freight and handling", "value": inr(p["logistics"])}, {"label": "Total delivered cost", "value": inr(p["landed"]), "sub": f"₹{p['landed_per_unit']:.2f} a unit"},
                      {"label": "Expected contribution", "value": inr(p["contribution"]) if p["contribution"] is not None else "n/a", "sub": f"{p['contribution_pct'] * 100:.1f}% of revenue" if p["contribution"] is not None else "no selling price on file"}, {"label": "Delivered by", "value": _day(p["delivery_date"]), "sub": f"needed by {_day(r['order']['due_date'])}"}]
    rep["reasons"], rep["risks"], rep["confidence"] = a["reasons"], a["risks"], a["confidence"]
    rep["tables"].insert(0, {"title": "Recommended allocation", "columns": ["Plant", "Units", "Trucks", "Ready", "Delivered", "Cost"], "rows": [[x["plant"], f"{x['units']:,}", f"{x['trucks']:,}", _day(x["ready_date"]), _day(x["delivery_date"]), inr(x["landed"])] for x in p["rows"]]})
    if alt["rows"]:
        rep["tables"].insert(1, {"title": "Other ways to make it", "columns": ["Option", "Delivered cost", "Difference", "Delivered"], "rows": [[x["what"], inr(x["landed"]), ("+" if x["difference"] >= 0 else "") + inr(x["difference"]), _day(x["delivery"])] for x in alt["rows"]]})
    rep["tables"] = [t for t in rep["tables"] if t["rows"]]
    return {"report": rep, "summary": rep["headline"]}


# ================= definitions =================
WINDOW = Option("window_days", "Days to compare", 28, "The latest days are compared with the same number of days before.", "choice", choices=((14, "14 days"), (28, "28 days"), (56, "56 days")))
DATA_STEPS = [Step("load", "Find the latest data", "Data service", load), Step("check", "Check that the data is complete", "Validation", check_data, ("load",), kind="check")]
NEW_DATA = {"dataset.imported": "New manufacturing data was imported"}
MONEY = {**NEW_DATA, "prices.changed": "Selling prices changed", "freight.changed": "Freight changed"}

PLANT = Workflow(
    "plant_performance", "Plant Performance Monitoring", "Tells you which plants improved, which got worse, and which need attention.",
    "Every morning it compares each plant's latest weeks with the weeks before, on cost, quality, delivery, machines and output. It ignores normal ups and downs and reports only changes that matter, with the evidence.",
    [*DATA_STEPS,
     Step("measure", "Measure every plant, now and before", "Plant intelligence", measure, ("load", "check")),
     Step("score", "Score and rank the plants", "Plant intelligence", score, ("load", "check")),
     Step("findings", "Separate real changes from normal variation", "Plant intelligence", detect, ("load", "measure")),
     Step("investigate", "Investigate new findings", "Profit Opportunity Investigation (AI)", investigate("Why did these plants change, what may explain it, and what should management check first?", "Plant intelligence"), ("load", "findings"), kind="reasoning", optional=True, timeout=330, attempts=1),
     Step("conditions", "Check whether earlier problems have cleared", "Decision service", conditions, ("load", "measure"), kind="action"),
     Step("propose", "Ask for a decision on serious problems", "Decision service", propose_actions, ("load", "findings"), ("conditions",), kind="action"),
     Step("report", "Write the report", "Report service", performance_report, ("load", "check", "measure", "score", "findings"), ("conditions", "propose", "investigate"))],
    DAILY, NEW_DATA, [WINDOW, SENSITIVITY, Option("propose", "Send serious problems to Approvals", True, "Steady or improving plants never create a request.", "flag"),
                      Option("min_problem", "Smallest problem to send, ₹ a month", 200000, "Problems without a rupee value, such as late orders, are sent when they are at least twice the size that counts as a change.", lo=0, hi=1e10), USE_AI], ["Production records", "Scoring weights"], ["Plant report", "Plants needing attention", "Proposed actions for serious problems"],
    "Every proposed action. The report itself needs no approval.", "Each step is tried up to three times if the database is busy. If a needed step fails, the run is marked failed and the last good report stays available. If only the AI part fails, the report is still complete.")

LEAK = Workflow(
    "profit_leakage", "Profit Leakage Detection", "Finds costs that are rising and savings that are possible, in rupees.",
    "It checks what each product costs to make at each plant, the cost of rejects and freight, and whether products are made in the right place. The largest new savings are sent to Decisions for you to judge.",
    [*DATA_STEPS,
     Step("unit_costs", "Look for rising product costs", "Cost intelligence", unit_costs, ("load", "check")),
     Step("quality", "Work out the cost of rejects", "Cost intelligence", quality_cost, ("load", "check")),
     Step("freight", "Work out freight and loading", "Logistics intelligence", freight, ("load", "check")),
     Step("margins", "Compare product margins", "Profitability intelligence", margins, ("load", "check")),
     Step("savings", "Calculate and re-check possible savings", "Network strategy", savings, ("load", "check"), timeout=240),
     Step("findings", "Rank by money and effort", "Cost intelligence", leaks, ("load", "unit_costs", "savings")),
     Step("propose", "Send the largest savings for a decision", "Decision service", propose, ("load", "savings", "findings"), kind="action"),
     Step("investigate", "Investigate new findings", "Profit Opportunity Investigation (AI)", investigate("Where is this manufacturing network losing money, and which finding should management act on first?", "Cost intelligence"), ("load", "findings"), kind="reasoning", optional=True, timeout=330, attempts=1),
     Step("report", "Write the report", "Report service", leakage_report, ("load", "check", "findings", "savings", "quality", "margins", "freight"), ("propose", "investigate"))],
    {**DAILY, "time": "06:15"}, MONEY,
    [WINDOW, Option("lookback_days", "Days used to calculate savings", 91, "", "choice", choices=((91, "3 months"), (182, "6 months"))), SENSITIVITY,
     Option("min_saving", "Smallest saving to propose, ₹ a month", 200000, "Smaller savings still appear in the report.", lo=0, hi=1e10), Option("max_proposals", "Most new proposals per run", 3, "0 switches proposals off.", lo=0, hi=20), USE_AI],
    ["Production records", "Selling prices", "Freight lanes", "Approved orders"], ["Leakage report", "Ranked savings", "Proposals in Decisions"],
    "Every saving. A proposal does nothing until someone approves it, and it counts as achieved only when you record the actual result.", "Each step is tried up to three times if the database is busy. A saving is never proposed twice, even if a run is interrupted and continued. If only the AI part fails, the report is still complete.")

ORDER = Workflow(
    "order_processing", "Intelligent Order Processing", "Turns an incoming order into a checked recommendation, ready to approve.",
    "When an order arrives it finds the plants that can make it, compares the full delivered cost, checks the date and capacity, and prepares the best plan. If something is unclear it asks instead of guessing.",
    [Step("read", "Read the order", "Order service", read_order),
     Step("eligible", "Find plants that can make it", "Product intelligence", eligible, ("read",)),
     Step("lanes", "Work out freight to the customer", "Logistics intelligence", lanes, ("read",)),
     Step("allocate", "Find the lowest delivered cost", "Order allocation", allocate, ("read", "eligible", "lanes")),
     Step("verify", "Re-check the plan", "Validation", verify, ("read", "eligible", "lanes", "allocate"), kind="check"),
     Step("alternatives", "Compare other ways to make it", "Order allocation", alternatives, ("read", "allocate")),
     Step("submit", "Send it for approval", "Order service", submit, ("read",), ("allocate", "verify", "alternatives"), kind="action"),
     Step("report", "Write the summary", "Report service", order_report, ("read", "submit"), ("eligible", "allocate", "alternatives"))],
    {**DAILY, "frequency": "off"}, {"order.received": "A new order arrived"}, [], ["Order inbox", "Production records", "Freight lanes", "Selling prices", "Approved orders"], ["Recommended plants and quantities", "Full cost and contribution", "Alternatives"],
    "Every order. No capacity is reserved and nothing is confirmed to the customer until someone approves it. The plan is calculated again at that moment.", "If a check fails, the order is not sent for approval. An interrupted run continues without creating the order twice.", manual=False, scheduled=False)


# ================= further analysis of one proposal, asked for by a person =================
def subject(c: Ctx) -> dict:
    kind, i = c.input.get("kind"), c.input.get("id")
    x = c.db.get(Decision if kind == "decision" else CustomerOrder, i)
    if not x:
        raise ApiError(404, "not_found", "The proposal no longer exists.")
    if x.status != "needs_analysis":
        raise A.NotNeeded(f"The proposal is already {x.status.replace('_', ' ')}.")
    r = {"kind": kind, "id": i, "question": c.input.get("question") or ""}
    ds = an.dataset_summary(c.db, an.resolve_dataset(c.db, x.dataset_id))
    r |= {"dataset": {"name": ds["name"], "data_type": ds["data_type"]}, "end": ds["date_max"], "first": ds["date_min"]}
    if kind == "decision":
        e = x.evidence or {}
        r |= {"title": x.title, "type": "plant" if x.category == "plant_action" else "other" if x.category in ("manpower", "procurement", "sustainability", "corrective_action", "what_if") else "saving", "category": x.category, "finding": e.get("finding"), "keys": e.get("finding_keys", []), "was": e.get("per_month"), "period": e.get("period")}
    else:
        r |= {"title": f"Order {i}", "type": "order"}
    return {**r, "summary": f"{r['title']}. Question: {r['question']}"}


def _windows(s: dict, days: int, n: int) -> list[tuple[date, date]]:
    end, first = date.fromisoformat(s["end"]), date.fromisoformat(s["first"])
    w = [(end - timedelta(days=days * (k + 1) - 1), end - timedelta(days=days * k)) for k in range(n)]
    return [x for x in reversed(w) if x[0] >= first]


def _recheck_other(c: Ctx, s: dict) -> dict:
    """Manpower, buying and sustainability proposals are recalculated by the engine that found them."""
    from . import causes, demand, green, manpower
    from .rootcause import F
    per, text, table = None, None, []
    if s["category"] == "corrective_action":
        x = causes.one(c.db, F(dataset_id=c.dataset_id), s["finding"])
        if not x:
            return {"points": ["Calculated again on all records, this problem no longer appears."], "tables": [], "facts": [], "summary": "It is no longer found."}
        return {"points": [*x["text"], f"Evidence: {x['status_label']}. {x['why']}", *([x["baseline"]] if x["baseline"] else []), *x["limits"]], "tables": [{"title": "How it was worked out", "columns": ["Calculation"], "rows": [[v] for v in x["calculations"]]}], "facts": [], "summary": x["text"][0] if x["text"] else x["title"]}
    if s["category"] == "what_if":
        from . import disrupt
        _, rid, i = (s["finding"] or "what-if:0:0").split(":")
        old = disrupt.one(c.db, int(rid))["scenarios"][int(i)]
        new = disrupt.compare(c.db, c.dataset_id, [disrupt.asked(c.db, int(rid), int(i))], "analysis", keep=False)["scenarios"][0]
        return {"points": [f"Worked out again on today's orders and set-up. {new['text']}", f"When it was proposed: {old['text']}"], "tables": [{"title": "Orders", "columns": ["Order", "Product", "Delivered", "Result"], "rows": [[r["order_id"] or "new", r["product"], (r["after"] or {}).get("delivery") or "not possible", r["state"]] for r in new["orders"]]}], "facts": [], "summary": new["text"]}
    if s["category"] == "manpower":
        o = next((x for x in manpower.opportunities(c.db, c.dataset_id)["items"] if x["key"] == s["finding"]), None)
        if o:
            per, text = o["per_month"], " ".join(o["evidence"])
        else:
            a = next((x for x in manpower.anomalies(c.db, c.dataset_id) if x["key"] == s["finding"]), None)
            text = a and f"{a['title']}. {a['text']}"
        pid = (s["finding"] or ":").split(":")[1]
        if (o or text) and pid.isdigit():
            v = manpower.overview(c.db, c.dataset_id, plants=[int(pid)])
            if v["enough"]:
                table = [{"title": "Month by month", "columns": ["Month", "Manpower cost", "Overtime share", "Cost per unit"], "rows": [[m["month"], inr(m["total"]), f"{m['overtime_share'] * 100:.1f}%" if m["overtime_share"] is not None else "n/a", f"₹{m['per_unit']:.2f}" if m["per_unit"] else "n/a"] for m in v["monthly"]]}]
    elif s["category"] == "procurement":
        o = next((x for x in demand.suppliers(c.db, c.dataset_id).get("opportunities", []) if x["title"] == s["title"]), None)
        per, text = (o["saving_year"] / 12, o["why"]) if o else (None, None)
    else:
        t, _ = green.readings(c.db, c.dataset_id)
        o = next((x for x in green.unusual(t) if f"{x['measure']}:{x['plant_id']}:{x['month']}" == s["finding"]), None) if len(t) else None
        text = o and f"{o['title']}. {o['text']}"
    if not text:
        return {"points": ["Calculated again on the newest data, this no longer appears."], "tables": table, "facts": [], "summary": "It is no longer found."}
    pts = [*([f"Calculated again: about {inr(per)} a month" + (f", against {inr(s['was'])} when it was proposed." if s["was"] else ".")] if per else []), text]
    return {"points": pts, "tables": table, "facts": [{"label": f"{s['title']}: saving a month, estimate", "value": inr(per), "about": []}] if per else [], "summary": pts[0]}


def recheck(c: Ctx) -> dict:
    """Calculate the proposal again with today's data and settings."""
    s = c.out["subject"]
    if s["type"] == "other":
        return _recheck_other(c, s)
    if s["type"] == "saving":
        end = date.fromisoformat(s["end"]); a = max(date.fromisoformat(s["first"]), end - timedelta(days=90))
        o = next((x for x in pf.opportunities(c.db, _f(c, a, end))["items"] if x["title"] == s["title"]), None)
        if not o:
            return {"points": ["Calculated again on the latest three months, this saving no longer appears."], "tables": [], "facts": [], "summary": "The saving is no longer found."}
        now = o["saving"] / ((end - a).days + 1) * MONTH
        pts = [f"Calculated again on the latest three months: about {inr(now)} a month" + (f", against {inr(s['was'])} when it was proposed." if s["was"] else ".")]
        return {"points": pts, "tables": [], "facts": [{"label": f"{s['title']}: saving a month, latest three months, estimate", "value": inr(now), "about": []}], "summary": pts[0]}
    if s["type"] == "plant":
        full, _ = an.load_frame(c.db, _f(c))
        ref, w, tables, facts = sc.reference_costs(full), _windows(s, 28, 2), [], []
        if len(w) < 2:
            raise ApiError(422, "short", "There is not enough history to compare two periods.")
        for key in s["keys"]:
            metric, pid, _ = key.split(":")
            label, _, _, _, show, _ = ALL_METRICS[metric]
            g = full[(full.plant_id == int(pid)) & full.product_id.notna()]
            rows = []
            for _, p in g.groupby("product_id"):
                v0, v1 = (sc.compute_kpis(an.slice_dates(p, *x), ref).get(metric) for x in w)
                if v0 is not None and v1 is not None:
                    rows.append([p["product"].iloc[0], show(v0), show(v1)])
                    facts.append({"label": f"{p['product'].iloc[0]} at {g.plant.iloc[0]}: {label.lower()}, latest 28 days (was {show(v0)})", "value": show(v1), "about": [p["product"].iloc[0], g.plant.iloc[0]]})
            tables.append({"title": f"{label} by product", "columns": ["Product", "Earlier 28 days", "Latest 28 days"], "rows": rows})
        return {"points": [], "tables": tables, "facts": facts, "summary": "Broken down by product."}
    o = c.db.get(CustomerOrder, s["id"])
    req = {**(o.request or {}), "dataset_id": o.dataset_id}
    for k in ("start_date", "due_date"):
        req[k] = date.fromisoformat(req[k]) if req.get(k) else None
    if req["due_date"] and req["due_date"] < A.bizcal.today():
        return {"points": [f"The delivery date, {_day(req['due_date'].isoformat())}, has passed, so the order cannot be planned as asked. Reject it and make a new one with a new date."], "tables": [], "facts": [], "fresh": None, "summary": "The delivery date has passed."}
    req["start_date"] = max(o.start_date, A.bizcal.today())
    fresh = al.allocate(c.db, req, exclude_order=o.id)
    rows, pts, base = [], [], (fresh.get("plan") or {}).get("landed")
    def add(name, r):
        p = r.get("plan")
        rows.append([name, " + ".join(f"{x['plant']} {x['units']:,}" for x in p["rows"]) if p else "Not possible", inr(p["landed"]) if p else "n/a", _day(p["delivery_date"]) if p else "n/a"])
        return p
    add("As ordered, with today's capacity", fresh)
    if req["due_date"]:
        late = add("Two weeks more time", al.allocate(c.db, {**req, "due_date": req["due_date"] + timedelta(days=14)}, exclude_order=o.id))
        if late and base:
            pts.append("Two more weeks would not lower the cost." if base - late["landed"] < 1 else f"Two more weeks would save {inr(base - late['landed'])}.")
    big = add("10% more units", al.allocate(c.db, {**req, "quantity": round(req["quantity"] * 1.1)}, exclude_order=o.id))
    if big and base:
        a, b = base / req["quantity"], big["landed"] / round(req["quantity"] * 1.1)
        pts.append(f"With 10% more units the cost per unit would go from ₹{a:.2f} to ₹{b:.2f}.")
    if fresh["plan"]:
        used = {x["plant_id"] for x in fresh["plan"]["rows"]}
        alt = next((x for x in fresh["options"] if x["plant_id"] not in used and x["plan"]), None)
        pts.append(f"If {' and '.join(x['plant'] for x in fresh['plan']['rows'])} could not make it, {alt['plant']} could, for {inr(alt['plan']['landed'] - base)} more." if alt else "No single other plant could take the whole order by that date.")
        if fresh["plan"]["contribution"] is not None:
            pts.append(f"The order contributes {inr(fresh['plan']['contribution'])}. It loses money if the delivered cost rises by more than {fresh['plan']['contribution'] / base * 100:.1f}%." if fresh["plan"]["contribution"] > 0 else "The order loses money at the price on file.")
    else:
        pts.insert(0, "With today's capacity this order can no longer be delivered as asked. " + fresh["message"])
    return {"points": pts, "tables": [{"title": "What if", "columns": ["Case", "Plan", "Delivered cost", "Delivered"], "rows": rows}], "facts": [], "fresh": fresh if fresh["plan"] else None, "summary": f"Compared {len(rows)} cases."}


def persistence(c: Ctx) -> dict:
    """Is it a one-off, or has it been there for a while?"""
    s = c.out["subject"]
    if s["type"] == "order":
        raise A.NotNeeded("A single order has no trend.")
    if s["type"] == "other":
        raise A.NotNeeded("The new calculation already covers the earlier months.")
    if s["type"] == "saving":
        rows, hits = [], 0
        ws = _windows(s, 28, 3)
        for a, b in ws:
            o = next((x for x in pf.opportunities(c.db, _f(c, a, b))["items"] if x["title"] == s["title"]), None)
            hits += o is not None
            rows.append([f"{_day(a)} to {_day(b)}", inr(o["saving"] / 28 * MONTH) if o else "Not found"])
        p = f"The saving was there in {hits} of the last {len(ws)} four-week periods" + (", so it is not a one-off." if hits == len(ws) > 1 else ".")
        return {"points": [p], "tables": [{"title": "Saving a month, by period (estimate)", "columns": ["Period", "Saving a month"], "rows": rows}], "facts": [{"label": f"{s['title']}: saving a month, {r[0]}", "value": r[1], "about": []} for r in rows], "summary": p}
    full, _ = an.load_frame(c.db, _f(c))
    ref, ws, cols, head = sc.reference_costs(full), _windows(s, 7, 8), [], []
    for key in s["keys"]:
        metric, pid, _ = key.split(":")
        g = full[full.plant_id == int(pid)]
        cols.append([ALL_METRICS[metric][4](v) if (v := sc.compute_kpis(an.slice_dates(g, *w), ref).get(metric)) is not None else "n/a" for w in ws]); head.append(ALL_METRICS[metric][0])
    return {"points": [], "tables": [{"title": "Week by week", "columns": ["Week starting", *head], "rows": [[_day(w[0]), *[x[i] for x in cols]] for i, w in enumerate(ws)]}], "facts": [], "summary": f"Listed the last {len(ws)} weeks."}


def answer_ai(c: Ctx) -> dict:
    from . import orchestrator
    from .toolbox import Fact
    s = c.out["subject"]
    st_ = llm.status(s["dataset"]["data_type"])
    if not st_["available"]:
        raise A.NotNeeded(f"The AI could not comment on your question. {st_['reason']}")
    facts = [Fact(x["label"], x["value"], tuple(x["about"])) for k in ("recheck", "persistence") for x in (c.out.get(k) or {}).get("facts", [])]
    if not facts:
        raise A.NotNeeded("There were no figures for the AI to comment on.")
    r = orchestrator.brief(f"{s['question']} (about: {s['title']})", c.dataset_id, s["dataset"], facts, "Further analysis")
    return {**r, "summary": f"{len(r['findings'])} checked comments from {', '.join(r['models'])}."}


def give_back(c: Ctx) -> dict:
    """Always runs: the proposal returns to the person who asked, with whatever could be worked out."""
    s, a, b, ai = c.out["subject"], c.out.get("recheck"), c.out.get("persistence"), ai_part(c)
    out = {"at": str(au.today()), "run_id": c.run_id, "question": s["question"], "points": [*(a or {}).get("points", []), *(b or {}).get("points", []), *ai["comments"]], "tables": [*(a or {}).get("tables", []), *(b or {}).get("tables", [])], "ai": ai["status"], "ai_reason": ai.get("reason")}
    if not a and not b:
        out["points"] = ["The analysis could not be finished. The proposal is unchanged."]
    x = c.db.get(Decision if s["kind"] == "decision" else CustomerOrder, s["id"])
    if x.status == "needs_analysis":                       # someone may have rejected it in the meantime
        if s["kind"] == "decision":
            x.evidence = {**(x.evidence or {}), "analysis": out}
            x.history = [*(x.history or []), {"at": str(au.today()), "status": "proposed", "by": "Further Analysis", "reason": f"Analysis added, run {c.run_id}"}]
        else:
            x.result = {**((a or {}).get("fresh") or x.result), "analysis": out}
        x.status = "proposed"
        c.db.commit()
    return {"analysis": out, "status": x.status, "summary": "Returned for a decision." if x.status == "proposed" else f"The proposal is now {x.status}, so it was left as it is."}


def analysis_report(c: Ctx) -> dict:
    s, o = c.out["subject"], c.out["back"]["analysis"]
    head = f"{s['title']}: " + (o["points"][0] if o["points"] else "the figures are broken down below.")
    return {"report": {"headline": head, "dataset": s["dataset"]["name"], "data_type": s["dataset"]["data_type"], "findings": [], "attention": [], "numbers": [], "reasons": o["points"], "tables": o["tables"], "limits": [f"Your question: {s['question']}"], "assumptions": ["Calculated from recorded data. It does not explain causes that are not in the data."], "ai": ai_part(c)}, "summary": head}


ANALYSIS = Workflow(
    "proposal_analysis", "Further Analysis", "Looks deeper into one proposal when you ask for it.", "It calculates the proposal again, checks whether it is a one-off, and returns it to Approvals with the result.",
    [Step("subject", "Read the proposal and your question", "Decision service", subject), Step("recheck", "Calculate it again", "Cost and order services", recheck, ("subject",), timeout=240), Step("persistence", "Check whether it is a one-off", "Cost intelligence", persistence, ("subject",), timeout=240),
     Step("investigate", "Comment on your question", "Profit Opportunity Investigation (AI)", answer_ai, ("subject",), ("recheck", "persistence"), kind="reasoning", optional=True, timeout=330, attempts=1),
     Step("back", "Return it for a decision", "Decision service", give_back, ("subject",), ("recheck", "persistence", "investigate"), kind="action"), Step("report", "Write the summary", "Report service", analysis_report, ("subject", "back"), ("investigate",))],
    {**DAILY, "frequency": "off"}, {"analysis.requested": "Someone asked for further analysis"}, [], ["The proposal", "Production records", "Approved orders"], ["Extra evidence on the proposal"],
    "The proposal itself. This only adds evidence.", "If a calculation fails, the proposal still returns to Approvals and says so.", manual=False, scheduled=False, listed=False)

from .workflows_ops import OPS  # noqa: E402 - these build on the helpers above
from .workflows_people import PEOPLE  # noqa: E402
from .workflows_causes import CAUSES  # noqa: E402
from .workflows_plan import PROMISE  # noqa: E402

WORKFLOWS = {w.key: w for w in (PLANT, LEAK, ORDER, PROMISE, *OPS, *PEOPLE, *CAUSES, ANALYSIS)}
