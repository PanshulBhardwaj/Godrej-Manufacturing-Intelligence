"""More workflows for the same automation engine: data quality, stock and demand, sustainability, results of decisions, and reports for management."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from ..models import AuditLog, AutomationRun, CustomerOrder, DataCorrection, DatasetVersion, Decision, DecisionOutcome, IntegrationRun
from . import analytics as an
from . import assistant as A
from . import automation as au
from . import bizdata, demand, green, integrations, quality
from . import decisions as dc
from .allocation import inr
from .automation import Ctx, Option, Step, Workflow
from .workflows import DAILY, OPEN, _day, still_wanted

NO_AI = {"status": "off", "comments": [], "models": [], "removed": 0}


def _report(c: Ctx, headline: str, period, numbers=(), findings=(), tables=(), limits=(), assumptions=(), proposals=(), **k) -> dict:
    ds = an.resolve_dataset(c.db, c.dataset_id)
    r = {"headline": headline, "period": period, "compared_with": None, "dataset": ds.name, "data_type": ds.data_type, "numbers": list(numbers), "findings": list(findings), "attention": [], "cleared": [], "proposals": list(proposals),
         "tables": [t for t in tables if t["rows"]], "limits": [x for x in limits if x], "assumptions": [x for x in assumptions if x], "ai": {**NO_AI, "reason": "This report uses calculations only."}, **k}
    return {"report": an._clean(r), "summary": headline}


def _finding(key, title, evidence=(), good=False, action=None, risk=None, rupees=None, plant=None, plant_id=None, new=True):
    return {"key": key, "title": title, "evidence": list(evidence), "good": good, "action": action, "risk": risk, "impact_per_month": rupees, "plant": plant, "plant_id": plant_id, "state": "new" if new else ""}


def _known(c: Ctx) -> set:
    prev = au.previous(c.db, c, c.db.get(AutomationRun, c.run_id).automation)
    return {f["key"] for f in ((prev.result or {}).get("findings") or [])} if prev else set()


def _span(c: Ctx) -> list[str]:
    s = an.dataset_summary(c.db, an.resolve_dataset(c.db, c.dataset_id))
    return [s["date_min"], s["date_max"]] if s["record_count"] else [str(au.today())] * 2


# ================= data quality =================
def dq_records(c: Ctx) -> dict:
    q = quality.dataset_quality(c.db, c.dataset_id)
    q.pop("dataset", None)
    return {**q, "summary": "No records." if q.get("empty") else f"Quality score {q['score']:.0f} of 100."}


def dq_changes(c: Ctx) -> dict:
    """What came in lately, what was changed on the way, and whether an import moved the totals suspiciously."""
    odd, rows = [], []
    for v in c.db.scalars(select(DatasetVersion).where(DatasetVersion.dataset_id == c.dataset_id).order_by(DatasetVersion.id.desc()).limit(10)):
        s = v.summary or {}
        b, a = s.get("before") or {}, s.get("after") or {}
        n = c.db.scalar(select(func.count(DataCorrection.id)).where(DataCorrection.upload_id == v.upload_id)) if v.upload_id else 0
        rows.append([f"Version {v.number}", v.kind.capitalize(), "Undone" if v.undone_at else v.action.capitalize(), f"{s.get('rows', 0):,}", str(n)])
        if v.action == "import" and not v.undone_at and b.get("rows", 0) > 30 and a.get("rows", 0) > b["rows"]:
            old, new = b["total"] / b["rows"], (a["total"] - b["total"]) / (a["rows"] - b["rows"])
            if old > 0 and (new > 3 * old or new < old / 3):
                odd.append({"version": v.number, "text": f"The rows in version {v.number} ({v.kind}) average {new:,.0f} each; before it the average was {old:,.0f}."})
    return {"odd": odd, "rows": rows, "summary": f"{len(odd)} suspicious imports." if odd else "No import looks suspicious."}


def dq_fresh(c: Ctx) -> dict:
    out, today = [], au.today()
    for k, v in {"production": {"label": "Production", **bizdata.totals(c.db, c.dataset_id, "production")}, **bizdata.available(c.db, c.dataset_id)}.items():
        age = (today - date.fromisoformat(v["to"])).days if v["to"] else None
        out.append({"kind": k, "label": v["label"], "rows": v["rows"], "to": v["to"], "age": age})
    lim = int(c.config.get("max_age", 45))
    old = [x for x in out if x["age"] is not None and x["age"] > lim]
    return {"kinds": out, "old": old, "summary": f"{len(old)} kinds of data are older than {lim} days." if old else "All loaded data is recent."}


def dq_report(c: Ctx) -> dict:
    q, ch, fr, seen = c.out["records"], c.out["changes"], c.out["fresh"], _known(c)
    f = []
    if not q.get("empty"):
        for r in q["rule_breaks"]:
            if r["count"]:
                f.append(_finding(f"rule:{r['rule']}", f"{r['rule']}: {r['count']} records", ["These records contradict themselves or the capacity on file."], action="Check them against the source, correct the file and import it again. Undo the old version first.", new=f"rule:{r['rule']}" not in seen))
        if q["outliers"]["share"] > 0.02:
            f.append(_finding("outliers", f"{q['outliers']['rows_flagged']:,} records are far from what is usual", [f"{s['plant']}, {s['date']}: {s['metric'].lower()} {s['value']:.3g}, usually {s['typical']:.3g}." for s in q["outliers"]["samples"][:4]], action="Ask the plant whether these are real.", new="outliers" not in seen))
        for g in q["coverage"]:
            for x in g["gaps"][:1]:
                f.append(_finding(f"gap:{g['plant']}:{x['from']}", f"{g['plant']} has no records for {x['days']} working days", [f"{_day(x['from'])} to {_day(x['to'])}."], action="Import the missing days.", plant=g["plant"], new=f"gap:{g['plant']}:{x['from']}" not in seen))
    f += [_finding(f"odd:{o['version']}", "An import does not look like the data before it", [o["text"]], action="Check the units. If they are wrong, undo that version under Data and import a corrected file.", new=f"odd:{o['version']}" not in seen) for o in ch["odd"]]
    f += [_finding(f"old:{o['kind']}", f"{o['label']} data is {o['age']} days old", [f"The newest record is from {_day(o['to'])}."], action="Import newer data.", new=f"old:{o['kind']}" not in seen) for o in fr["old"]]
    real = [x for x in f if not x["key"].startswith("old:")]
    head = f"{len(real)} data {'problem needs' if len(real) == 1 else 'problems need'} attention." if real else "The records are complete and consistent." if not q.get("empty") else "There are no production records to check."
    if fr["old"]:
        head += f" {len(fr['old'])} kinds of data have not been updated for a while."
    return _report(c, head, _span(c), numbers=[] if q.get("empty") else [{"label": "Quality score", "value": f"{q['score']:.0f} of 100", "sub": q["grade"]}, {"label": "Records checked", "value": f"{q['rows']:,}"}, {"label": "Missing working days", "value": f"{q['gap_share'] * 100:.1f}%"}, {"label": "Unusual records", "value": f"{q['outliers']['rows_flagged']:,}"}], findings=f,
                   tables=[{"title": "What is loaded", "columns": ["Data", "Records", "Newest", "Age in days"], "rows": [[x["label"], f"{x['rows']:,}", _day(x["to"]) if x["to"] else "Not loaded", str(x["age"]) if x["age"] is not None else "n/a"] for x in fr["kinds"]]},
                           {"title": "Latest changes", "columns": ["Version", "Data", "Change", "Rows", "Corrections made"], "rows": ch["rows"]}, {"title": "What the data can support", "columns": ["Feature", "Status", "Why"], "rows": [[x["feature"], x["status"].capitalize(), x["reason"]] for x in q.get("conclusions", [])]}],
                   assumptions=["Nothing is corrected automatically here. Formatting is cleaned at import, with the original kept."])


# ================= demand and stock =================
def st_demand(c: Ctx) -> dict:
    d = demand.demand(c.db, c.dataset_id)
    for p in d["products"]:
        p.pop("history", None)
    return {**d, "summary": d["why"] or f"Forecast for {sum(p['enough'] for p in d['products'])} products."}


def st_stock(c: Ctx) -> dict:
    s = demand.stock(c.db, c.dataset_id, float(c.config.get("service", 0.95)), fc=c.out["demand"])
    return {**s, "summary": s["why"] or f"{sum(i['status'] in ('urgent', 'order') for i in s['items'])} items to restock."}


def st_suppliers(c: Ctx) -> dict:
    s = demand.suppliers(c.db, c.dataset_id)
    return {**s, "summary": s["why"] or f"{len(s['suppliers'])} suppliers compared."}


def st_propose(c: Ctx) -> dict:
    """Large buying opportunities become proposals like any other saving. Orders to suppliers are never placed."""
    if not c.config.get("propose", True):
        raise A.NotNeeded("Proposals are switched off in the settings.")
    ds, made = an.resolve_dataset(c.db, c.dataset_id), []
    for o in c.out["suppliers"]["opportunities"]:
        if o["saving_year"] / 12 < float(c.config.get("min_saving", 200000)):
            continue
        past = c.db.scalars(select(Decision).where(Decision.dataset_id == ds.id, Decision.title == o["title"]).order_by(Decision.id.desc())).first()
        if past and (past.status in OPEN or past.status == "rejected"):
            continue
        d = Decision(title=o["title"], category="procurement", dataset_id=ds.id, data_class=ds.data_type, expected_saving=round(o["saving_year"], 2), status="proposed",
                     evidence={"problem": "The same material costs more from another supplier.", "evidence": [o["why"]], "action": o["title"] + ".", "assumptions": [o["assumption"]], "risk": "Depending on one supplier. Keep a second source.", "confidence": "low", "period": "a year, estimate", "per_month": o["saving_year"] / 12, "automation_run": c.run_id},
                     history=[{"at": str(au.today()), "status": "proposed", "by": "Demand and Stock Monitoring", "reason": f"Run {c.run_id}"}])
        c.db.add(d); c.db.flush(); made.append({"id": d.id, "title": d.title})
    c.db.commit()
    return {"proposed": made, "summary": f"{len(made)} sent for a decision." if made else "Nothing new to propose."}


def st_report(c: Ctx) -> dict:
    d, s, u, seen = c.out["demand"], c.out["stock"], c.out["suppliers"], _known(c)
    f = []
    for i in s["items"]:
        if i["status"] in ("urgent", "order"):
            f.append(_finding(f"short:{i['item']}", f"{i['item']} {('was about to run out at the last count' if i['forecast'] == 'past' else 'will run out before a new delivery can arrive') if i['status'] == 'urgent' else 'has reached its order point'}", [f"{i['units']:,.0f} in stock on {_day(i['counted'])}, enough for {i['days_cover']:.0f} days from then.", *([f"By that count it ran out around {_day(i['runs_out'])}. Count it again to know the stock today."] if i["forecast"] == "past" else []), f"Restocking takes about {i['lead_days']:.0f} days."], action=f"Order about {i['order_now']:,.0f}.", risk="Stock may have moved since the last count.", new=f"short:{i['item']}" not in seen))
        elif i["status"] == "excess":
            f.append(_finding(f"excess:{i['item']}", f"{i['item']}: about {i['excess_units']:,.0f} more than needed for 90 days", [f"Enough for {i['days_cover']:.0f} days." + (f" {inr(i['excess_value'])} is tied up." if i["excess_value"] else "")], action="Make or buy less until it is used up.", new=f"excess:{i['item']}" not in seen))
    for p in d["products"]:
        if p["enough"] and p["reliability"] != "weak" and p["past_total"] and abs(p["next_total"] / p["past_total"] - 1) > 0.08:
            ch = p["next_total"] / p["past_total"] - 1
            f.append(_finding(f"demand:{p['product']}", f"{p['product']}: demand is expected to {'rise' if ch > 0 else 'fall'} {abs(ch) * 100:.0f}% in the next 13 weeks", [f"Method: {p['method'].lower()}. Its average error in past tests was {p['error'] * 100:.0f}%."], good=ch > 0, new=f"demand:{p['product']}" not in seen))
    f += [_finding(f"supply:{m['material']}", f"{m['material']}: {m['risks'][0]}", m["risks"][1:], action="Look for a second supplier, or hold more stock.", new=f"supply:{m['material']}" not in seen) for m in u["materials"] if m["risks"]]
    short, ex = [x for x in f if x["key"].startswith("short:")], s.get("excess_value") or 0
    head = "Sales, stock and purchases are not loaded yet, so nothing could be checked." if not (d["enough"] or s["enough"] or u["enough"]) else (f"{len(short)} {'item needs' if len(short) == 1 else 'items need'} restocking." if short else "No item is running short.") + (f" {inr(ex)} is tied up in excess stock." if ex else "")
    return _report(c, head, _span(c), findings=f, proposals=(c.out.get("propose") or {}).get("proposed", []),
                   numbers=[{"label": "Stock value", "value": inr(s["value"]) if s.get("value") else "n/a", "sub": f"counted {_day(s['counted'])}" if s.get("counted") else None}, {"label": "Excess stock", "value": inr(ex) if s["enough"] else "n/a"}, {"label": "Items to restock", "value": str(len(short)) if s["enough"] else "n/a"}, {"label": "Forecast error", "value": f"{sum(p['error'] for p in d['products'] if p['enough']) / max(1, sum(p['enough'] for p in d['products'])) * 100:.0f}%" if d["enough"] else "n/a", "sub": "average in past tests"}],
                   tables=[{"title": "Next 13 weeks", "columns": ["Product", "Expected units", "Last 13 weeks", "Error in tests", "Reliability"], "rows": [[p["product"], f"{p['next_total']:,.0f}", f"{p['past_total']:,.0f}", f"{p['error'] * 100:.0f}%", p["reliability"].capitalize()] for p in d["products"] if p["enough"]]},
                           {"title": "Suppliers", "columns": ["Supplier", "Orders", "On time", "Rejected"], "rows": [[x["supplier"], str(x["orders"]), f"{x['on_time'] * 100:.0f}%" if x["on_time"] is not None else "n/a", f"{x['rejects'] * 100:.1f}%" if x["rejects"] is not None else "n/a"] for x in u["suppliers"]]}],
                   limits=[d["why"], s["why"], u["why"]], assumptions=(d.get("notes", [])[:1] + s.get("notes", [])[:3]) + ["No order is placed with a supplier. A person does that."])


# ================= sustainability =================
def gr_read(c: Ctx) -> dict:
    g = green.overview(c.db, c.dataset_id)
    return {**g, "summary": g["why"] or f"{len(g['plants'])} plants, {g['from']} to {g['to']}."}


def gr_check(c: Ctx) -> dict:
    g = c.out["read"]
    if not g["enough"]:
        raise A.NotNeeded("There are no readings to check.")
    bad = [p["plant"] for p in g["plants"] if (p["renewable"] or 0) > 100]
    s = sum(p["co2_kg"] or 0 for p in g["plants"])
    if bad or abs(s - (g["total"]["co2_kg"] or 0)) > 1:
        raise A.ApiError(500, "validation_failed", "Validation failed: plant totals and the network total differ.")
    return {"checks": ["Plant totals add up to the network total"], "summary": "Plant totals add up to the network total."}


def gr_propose(c: Ctx) -> dict:
    if not c.config.get("propose", True) or not c.out["read"]["enough"]:
        raise A.NotNeeded("Nothing to propose.")
    ds, made = an.resolve_dataset(c.db, c.dataset_id), []
    for x in [x for x in c.out["read"]["unusual"] if not x["good"] and x["change"] >= float(c.config.get("min_change", 20)) / 100]:
        key = f"{x['measure']}:{x['plant_id']}:{x['month']}"
        if any((d.evidence or {}).get("finding") == key for d in c.db.scalars(select(Decision).where(Decision.dataset_id == ds.id, Decision.category == "sustainability"))):
            continue
        d = Decision(title=f"Find out why {x['label'].lower()} rose at {x['plant']}"[:300], category="sustainability", dataset_id=ds.id, data_class=ds.data_type, status="proposed",
                     evidence={"problem": x["title"] + ".", "evidence": [x["text"]], "action": {"water": "Check for leaks, meter faults and a change in cleaning.", "energy": "Check compressors, heating and idle machines.", "waste": "Check start-up losses and rejected batches.", "co2": "Check fuel use and the share of renewable electricity."}[x["measure"]], "plant": x["plant"], "plant_id": x["plant_id"], "finding": key, "risk": "It may be a meter or data error.", "confidence": "medium" if ds.data_type == "actual" else "low", "period": x["month"], "automation_run": c.run_id},
                     history=[{"at": str(au.today()), "status": "proposed", "by": "Sustainability Monitoring", "reason": f"Run {c.run_id}"}])
        c.db.add(d); c.db.flush(); made.append({"id": d.id, "title": d.title})
    c.db.commit()
    return {"proposed": made, "summary": f"{len(made)} sent for a decision." if made else "Nothing new to propose."}


def gr_report(c: Ctx) -> dict:
    g, seen = c.out["read"], _known(c)
    if not g["enough"]:
        return _report(c, "No environmental readings are loaded, so nothing could be checked.", _span(c), limits=[g["why"]])
    f = [_finding(f"{x['measure']}:{x['plant_id']}:{x['month']}", x["title"], [x["text"]], good=x["good"], plant=x["plant"], plant_id=x["plant_id"], new=f"{x['measure']}:{x['plant_id']}:{x['month']}" not in seen) for x in g["unusual"]]
    f += [_finding("open:" + o["key"], o["title"], [o["why"], f"Would save about {o['saves']}" + (f" and {o['co2_kg'] / 1000:,.0f} tonnes of CO₂" if o["co2_kg"] else "") + " (estimate)."], good=True, action=None, risk=o["assumption"], plant=o["plant"], plant_id=o["plant_id"], new="open:" + o["key"] not in seen) for o in g["openings"]]
    bad, r, n = [x for x in g["unusual"] if not x["good"]], g["rates"], lambda v, d=1: "n/a" if v is None else f"{v:,.{d}f}"
    head = (f"{bad[0]['title']}." + (f" {len(bad) - 1} more {'reading is' if len(bad) == 2 else 'readings are'} unusual." if len(bad) > 1 else "")) if bad else "No plant's energy, water or waste is outside its normal range."
    return _report(c, head, _span(c), findings=f, proposals=(c.out.get("propose") or {}).get("proposed", []), numbers=[{"label": "CO₂ from plants", "value": f"{n((g['total']['co2_kg'] or 0) / 1000, 0)} t", "sub": f"{g['from']} to {g['to']}"}, {"label": "Renewable electricity", "value": n(r["renewable"]) + "%"}, {"label": "Water recycled", "value": n(r["water_recycled"]) + "%"}, {"label": "Waste recycled", "value": n(r["waste_recycled"]) + "%"}],
                   tables=[{"title": "Plants", "columns": ["Plant", "Energy, kWh a unit", "CO₂, kg a unit", "Water, litres a unit", "Waste, g a unit", "Renewable"], "rows": [[p["plant"], n(p["energy"], 3), n(p["co2"], 3), n(p["water"], 2), n(p["waste"], 1), n(p["renewable"]) + "%"] for p in g["plants"]]}],
                   limits=g["missing"], assumptions=g["notes"] + [f"{v['label']}: {v['value']:g}. {v['source']}" for v in g["factors"].values()])


# ================= results of decisions =================
def tr_measure(c: Ctx) -> dict:
    """Read the records after each approved change. The result is stored beside the decision; only a person can close it."""
    rows, same, df = [], {}, an.load_frame(c.db, an.Filters(dataset_id=c.dataset_id))[0]
    mine = (Decision.dataset_id == c.dataset_id, Decision.status.in_(("in_progress", "completed")))
    outs = {o.decision_id: o for o in c.db.scalars(select(DecisionOutcome).join(Decision, Decision.id == DecisionOutcome.decision_id).where(*mine))}
    for d in c.db.scalars(select(Decision).where(*mine).order_by(Decision.id)):
        o = outs.get(d.id)
        if not o or not o.started_on:
            rows.append({"id": d.id, "title": d.title, "status": d.status, "state": "no_start", "text": "No start date is recorded."}); continue
        k = (d.category, o.started_on) if d.category == "order_allocation" and d.title.startswith("Order ") else d.id      # nothing but the start matters for these, and there can be thousands of them; any other title may be one that can be measured
        e = same[k] = same.get(k) or dc.evaluate(c.db, d, o.started_on, df)
        o.evaluation = {**e, "at": str(au.today()), "run": c.run_id}
        rows.append({"id": d.id, "title": d.title, "status": d.status, "expected": float(d.expected_saving) if d.expected_saving is not None else None, **e})
    c.db.commit()
    return {"rows": rows, "summary": f"{sum(r['state'] == 'measured' for r in rows)} of {len(rows)} could be measured."}


def tr_chase(c: Ctx) -> dict:
    t = au.today()
    q = lambda *st: c.db.scalars(select(Decision).where(Decision.dataset_id == c.dataset_id, Decision.status.in_(st)))
    late = [{"id": d.id, "title": d.title, "owner": d.owner, "due": str(d.due_date), "days": (t - d.due_date).days} for d in q("approved", "in_progress") if d.due_date and d.due_date < t]
    idle = [{"id": d.id, "title": d.title, "owner": d.owner, "days": (datetime.now(timezone.utc).date() - date.fromisoformat((d.history or [{"at": str(t)}])[-1]["at"][:10])).days} for d in q("approved")]
    why = [{"id": d.id, "title": d.title} for d in q("completed") if d.expected_saving and d.actual_saving is not None and abs(float(d.actual_saving) / float(d.expected_saving) - 1) > 0.2 and not (getattr(c.db.get(DecisionOutcome, d.id), "difference_reason", None))]
    return {"late": late, "idle": [i for i in idle if i["days"] >= int(c.config.get("idle_days", 14))], "unexplained": why, "summary": f"{len(late)} overdue."}


def tr_report(c: Ctx) -> dict:
    m, h, o, seen = c.out["measure"], c.out["chase"], dc.overview(c.db, dataset_id=c.dataset_id)["stats"], _known(c)
    f = [_finding(f"late:{x['id']}", f"{x['title']} is {x['days']} days overdue", [f"Owner: {x['owner'] or 'nobody named'}."], action="Agree a new date, or stop it with a reason.", new=f"late:{x['id']}" not in seen) for x in h["late"]]
    f += [_finding(f"idle:{x['id']}", f"{x['title']} was approved but has not started", [f"{x['days']} days since the last step. Owner: {x['owner'] or 'nobody named'}."], action="Name an owner and a date.", new=f"idle:{x['id']}" not in seen) for x in h["idle"]]
    f += [_finding(f"why:{x['id']}", f"{x['title']}: the result differs from the estimate and nobody has said why", action="Record the reason in Decisions, so the next estimate is better.", new=f"why:{x['id']}" not in seen) for x in h["unexplained"]]
    for r in m["rows"]:
        if r["state"] == "measured" and r.get("saving") is not None:
            f.append(_finding(f"seen:{r['id']}", f"{r['title']}: the records show {inr(abs(r['per_month']))} a month {'saved' if r['per_month'] >= 0 else 'lost'}", [r["text"], r["caution"]], good=r["per_month"] >= 0, rupees=r["per_month"], new=f"seen:{r['id']}" not in seen))
    head = "No decision has been approved yet, so there is nothing to follow." if not (m["rows"] or h["idle"] or h["late"] or o["completed"]) else f"{o['implementing']} being implemented, {len(h['late'])} overdue. " + (f"{inr(o['realised'])} of savings reported so far." if o["realised"] is not None else "No saving has been reported yet.")
    return _report(c, head, _span(c), findings=f, numbers=[{"label": "Expected from open decisions", "value": inr(o["expected_open"]), "sub": "estimate, not achieved"}, {"label": "Reported savings", "value": inr(o["realised"]) if o["realised"] is not None else "None yet", "sub": "entered by a person, or the figure of finance once it exists"}, {"label": "Being implemented", "value": str(o["implementing"])}, {"label": "Reached 80% of the estimate", "value": f"{o['success_rate'] * 100:.0f}%" if o["success_rate"] is not None else "n/a"}],
                   tables=[{"title": "What the records show", "columns": ["Decision", "Finding"], "rows": [[r["title"], r["text"]] for r in m["rows"]]}], assumptions=["Approved is not implemented, and an estimate is not a saving. A saving is reported when a person closes the decision with the real figure, and verified only by finance."])


# ================= management reports =================
SPAN = {"executive_daily": ("Daily", 1), "executive_weekly": ("Weekly", 7), "executive_monthly": ("Monthly", 30)}


def ex_collect(c: Ctx) -> dict:
    key = c.db.get(AutomationRun, c.run_id).automation
    name, days = SPAN[key]
    since, runs = datetime.now(timezone.utc) - timedelta(days=days), {}
    for k in ("plant_performance", "profit_leakage", "stock_watch", "sustainability", "data_quality", "decision_tracking"):
        r = c.db.scalars(select(AutomationRun).where(AutomationRun.automation == k, AutomationRun.dataset_id == c.dataset_id, AutomationRun.status.in_(("succeeded", "partial"))).order_by(AutomationRun.id.desc()).limit(1)).first()
        if r and r.result:
            runs[k] = {"id": r.id, "at": au.iso(r.finished_at), "headline": r.headline, "numbers": r.result.get("numbers", [])[:2], "worse": [f["title"] for f in r.result.get("findings", []) if not f["good"] and not f["key"].startswith("saving:")][:3], "saving": next((n["value"] for n in r.result.get("numbers", []) if n["label"] == "Possible saving, a year"), None)}
    done = c.db.execute(select(AutomationRun.status, func.count(AutomationRun.id)).where(AutomationRun.finished_at >= since, AutomationRun.dataset_id == c.dataset_id).group_by(AutomationRun.status)).all()
    ds, d0 = c.dataset_id, since.replace(tzinfo=None)
    moved = [{"title": d.title, "status": h["status"], "by": h.get("by"), "at": h["at"]} for d in c.db.scalars(select(Decision).where(Decision.dataset_id == ds)) for h in (d.history or []) if h["at"][:10] >= str(d0.date()) and h["status"] in ("approved", "rejected", "in_progress", "completed", "cancelled")]
    orders = dict(c.db.execute(select(CustomerOrder.status, func.count(CustomerOrder.id)).where(CustomerOrder.dataset_id == ds, CustomerOrder.is_demo.is_(False)).group_by(CustomerOrder.status)).all())
    imports = c.db.scalar(select(func.count(DatasetVersion.id)).where(DatasetVersion.dataset_id == ds, DatasetVersion.created_at >= since))
    sec = c.db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "security_event", AuditLog.ts >= since))
    failed = c.db.scalar(select(func.count(IntegrationRun.id)).where(IntegrationRun.status == "failed", IntegrationRun.created_at >= since))
    pend = c.db.scalar(select(func.count(Decision.id)).where(Decision.dataset_id == ds, Decision.status == "proposed")) + orders.get("proposed", 0)
    mp = c.db.scalars(select(AutomationRun).where(AutomationRun.automation == "manpower_cost", AutomationRun.dataset_id == c.dataset_id, AutomationRun.status.in_(("succeeded", "partial"))).order_by(AutomationRun.id.desc()).limit(1)).first()
    return {"manpower": {"id": mp.id, "headline": mp.headline} if mp else None, "name": name, "days": days, "runs": runs, "ran": {s: n for s, n in done}, "moved": moved, "orders": orders, "imports": imports, "security": sec, "failed_syncs": failed, "pending": pend, "stats": dc.overview(c.db, dataset_id=c.dataset_id)["stats"], "summary": f"{len(runs)} reports read."}


def ex_report(c: Ctx) -> dict:
    x = c.out["collect"]
    r, s = x["runs"], x["stats"]
    label = {"plant_performance": "Plants", "profit_leakage": "Cost and savings", "stock_watch": "Demand and stock", "sustainability": "Sustainability", "data_quality": "Data", "decision_tracking": "Decisions"}
    f = [_finding(f"{k}:{t}", t, [f"From the {label[k].lower()} report of {_day(v['at'])}."]) for k, v in r.items() for t in v["worse"]]
    lead = next((r[k]["worse"][0] for k in ("plant_performance", "stock_watch", "sustainability", "profit_leakage") if k in r and r[k]["worse"]), None)
    head = (f"{lead}. " if lead else "No new operational problem. ") + (f"{x['pending']} {'decision is' if x['pending'] == 1 else 'decisions are'} waiting for you." if x["pending"] else "Nothing is waiting for a decision.")
    guarded = [{"needs": "workforce", "table": "In one line each", "row": ["Manpower cost", x["manpower"]["headline"]]}] if x.get("manpower") else []      # added only for people who may see it
    if not r:
        head = "No other report has run yet, so there is nothing to summarise."
    return _report(c, head, _span(c), guarded=guarded, findings=f, numbers=[{"label": "Waiting for a decision", "value": str(x["pending"])}, {"label": "Possible saving, a year", "value": (r.get("profit_leakage") or {}).get("saving") or "n/a", "sub": "estimate"}, {"label": "Reported savings", "value": inr(s["realised"]) if s["realised"] is not None else "None yet"}, {"label": "Being implemented", "value": str(s["implementing"]), "sub": f"{s['overdue']} overdue" if s["overdue"] else None}],
                   tables=[{"title": "In one line each", "columns": ["Subject", "Latest finding"], "rows": [[label[k], v["headline"]] for k, v in r.items()]}, {"title": f"Decisions in this period ({x['days']} days)", "columns": ["Decision", "Moved to", "By"], "rows": [[m["title"], m["status"].replace("_", " ").capitalize(), m["by"] or "n/a"] for m in x["moved"][-15:]]},
                           {"title": "What the system did", "columns": ["Work", "Count"], "rows": [["Automations finished", str(x["ran"].get("succeeded", 0) + x["ran"].get("partial", 0))], ["Automations failed", str(x["ran"].get("failed", 0))], ["Data imports and undos", str(x["imports"])], ["Failed connections to other systems", str(x["failed_syncs"])], ["Blocked questions", str(x["security"])]]}],
                   limits=[f"No {label[k].lower()} report exists yet." for k in label if k not in r], assumptions=["It repeats the newest result of each automation and calculates nothing new.", "Savings marked as possible are estimates. Confirmed savings were entered by a person."])


def ex_mail(c: Ctx) -> dict:
    """Only if an administrator switched e-mail on and named the recipients."""
    m = integrations.mail_settings(c.db)
    if not (m["enabled"] and m["ready"]):
        raise A.NotNeeded("E-mail is switched off.")
    r = c.out["report"]["report"]
    lines = [r["headline"], "", *(f"{n['label']}: {n['value']}" + (f" ({n['sub']})" if n.get("sub") else "") for n in r["numbers"]), "", *("- " + f["title"] for f in r["findings"][:10]), "", f"Data: {r['dataset']}" + (" (SIMULATED DATA, not real performance)" if r["data_type"] == "simulated" else "") + "."]
    # Written down first: after a crash nobody knows whether the mail went out, and a missing copy is better than two
    if c.db.scalar(select(AuditLog.id).where(AuditLog.action == "report_mail", AuditLog.detail["run_id"].as_integer() == c.run_id)):
        raise A.NotNeeded("This report was already handed to the mail server, or the computer stopped while sending it. It is not sent twice.")
    still_wanted(c, "mail")
    c.db.add(AuditLog(action="report_mail", actor="system", detail={"run_id": c.run_id})); c.db.commit()
    n = integrations.send(c.db, ("[Simulated data] " if r["data_type"] == "simulated" else "") + c.out["collect"]["name"] + " management report", "\n".join(lines))
    return {"report": r, "summary": f"Sent to {n} {'person' if n == 1 else 'people'}."}


# ================= connections =================
def _pull(c: Ctx) -> dict:
    out = []
    for i in integrations.active(c.db, c.dataset_id):
        r = integrations.sync(c.db, i, "Data Connections", lambda: still_wanted(c, "pull"))
        out.append({"id": i.id, "name": i.name, "system": integrations.SYSTEMS[i.system], "status": r.status, "detail": r.detail})
    if not out:
        raise A.NotNeeded("No connection is switched on.")
    return {"rows": out, "summary": f"{sum(x['status'] == 'imported' for x in out)} of {len(out)} brought new records."}




def _tell(c: Ctx) -> dict:
    rows, seen = (c.out.get("pull") or {}).get("rows", []), _known(c)
    f = [_finding(f"{r['status']}:{r['id']}", f"{r['name']}: {'needs a look before import' if r['status'] == 'needs_review' else 'failed'}", [r["detail"]], action="Open Data and finish the import." if r["status"] == "needs_review" else "Check the connection in Settings.", new=f"{r['status']}:{r['id']}" not in seen) for r in rows if r["status"] in ("needs_review", "failed")]
    word = {"imported": "Imported", "nothing_new": "Nothing new", "needs_review": "Needs review", "failed": "Failed"}
    return _report(c, "No connection to another system is switched on." if not rows else f"{sum(r['status'] == 'imported' for r in rows)} of {len(rows)} connections brought new records." + (f" {len(f)} {'needs' if len(f) == 1 else 'need'} attention." if f else ""), _span(c), findings=f,
                   tables=[{"title": "Connections", "columns": ["Connection", "System", "Result", "Detail"], "rows": [[r["name"], r["system"], word[r["status"]], r["detail"]] for r in rows]}], assumptions=["Records are only read from other systems. Nothing is written to them."])


# ================= definitions =================
FAIL = "Each step is tried up to three times if the database is busy. If a needed step fails, the run is marked failed and the last good report stays available."
IMPORTS = {"dataset.imported": "Production data changed"}
DQ = Workflow("data_quality", "Data Quality Monitoring", "Checks that the data can be trusted, and says what to fix.", "It looks for gaps, contradictions, values far from normal, imports that do not fit the data before them, and data that is getting old.",
              [Step("records", "Check every production record", "Data quality", dq_records, kind="check"), Step("changes", "Check recent imports", "Data quality", dq_changes, kind="check"), Step("fresh", "Check how old the data is", "Data quality", dq_fresh, kind="check"), Step("report", "Write the report", "Report service", dq_report, ("records", "changes", "fresh"))],
              {**DAILY, "time": "05:45"}, {**IMPORTS, **{v["event"]: f"{v['label']} data changed" for v in bizdata.KINDS.values()}}, [Option("max_age", "Days before data counts as old", 45, "", lo=1, hi=400)], ["All loaded data", "Version history"], ["Data quality report", "List of corrections to make"], "Nothing. It never changes data.", FAIL)
STOCK = Workflow("stock_watch", "Demand and Stock Monitoring", "Warns before something runs out, and shows money tied up in stock.", "It forecasts sales, compares them with counted stock and delivery times, and compares suppliers. It says so when the data is not good enough for a forecast.",
                 [Step("demand", "Forecast demand and test the forecast", "Demand intelligence", st_demand), Step("stock", "Compare stock with demand", "Inventory intelligence", st_stock, ("demand",)), Step("suppliers", "Compare suppliers", "Procurement intelligence", st_suppliers), Step("propose", "Send large buying opportunities for a decision", "Decision service", st_propose, ("suppliers",), kind="action"), Step("report", "Write the report", "Report service", st_report, ("demand", "stock", "suppliers"), ("propose",))],
                 {**DAILY, "time": "06:30"}, {"sales.imported": "New sales were imported", "stock.imported": "Stock was counted", "purchases.imported": "New purchases were imported"},
                 [Option("service", "How safe stock should be", 0.95, "Higher means fewer shortages and more money in stock.", "choice", choices=((0.90, "90%"), (0.95, "95%"), (0.98, "98%"), (0.99, "99%"))), Option("propose", "Send buying opportunities to Approvals", True, "", "flag"), Option("min_saving", "Smallest saving to propose, ₹ a month", 200000, "", lo=0, hi=1e10)],
                 ["Sales", "Stock counts", "Purchases", "Production lead times"], ["Restock list", "Excess stock", "Supplier comparison"], "Every proposal. It never places a purchase order.", FAIL)
GREEN = Workflow("sustainability", "Sustainability Monitoring", "Watches energy, carbon, water and waste at every plant.", "It compares each plant's latest month with its own normal range, finds possible improvements and asks for a decision when something jumps. It uses measured readings only.",
                 [Step("read", "Work out energy, carbon, water and waste", "Sustainability intelligence", gr_read), Step("check", "Check that the totals add up", "Validation", gr_check, ("read",), kind="check"), Step("propose", "Ask for a decision on large jumps", "Decision service", gr_propose, ("read",), ("check",), kind="action"), Step("report", "Write the report", "Report service", gr_report, ("read",), ("check", "propose"))],
                 {**DAILY, "frequency": "weekly", "time": "06:45"}, {**IMPORTS, "environment.imported": "New environmental readings were imported"}, [Option("propose", "Send large jumps to Approvals", True, "", "flag"), Option("min_change", "Smallest rise to send, %", 20, "", lo=10, hi=200)],
                 ["Energy, water and waste readings", "Production records", "Approved orders"], ["Sustainability report", "Possible improvements"], "Every proposal.", FAIL)
TRACK = Workflow("decision_tracking", "Decision and Results Tracking", "Follows approved decisions until their real result is known.", "It reads the records after each change, compares them with before and with other plants, and reminds you of what is overdue. Only a person can confirm a saving.",
                 [Step("measure", "Read the records after each change", "Results tracking", tr_measure), Step("chase", "Look for overdue and unexplained decisions", "Results tracking", tr_chase), Step("report", "Write the report", "Report service", tr_report, ("measure", "chase"))],
                 {**DAILY, "frequency": "weekly", "time": "07:00"}, IMPORTS, [Option("idle_days", "Days before an approved decision counts as idle", 14, "", lo=1, hi=365)], ["Decisions", "Production records"], ["Results so far", "Overdue list"], "Confirming a saving is always done by a person.", FAIL)


def _exec(key, name, freq, time):
    return Workflow(key, name, f"One {freq} page for management: what changed, what needs a decision, and what it is worth.", "It gathers the newest result of every other automation, the decisions made, and what is waiting. It adds no figures of its own.",
                    [Step("collect", "Gather the newest results", "Report service", ex_collect), Step("report", "Write the summary", "Report service", ex_report, ("collect",)),
                     Step("mail", "Send it by e-mail", "Notification service", ex_mail, ("collect", "report"), kind="action", optional=True, attempts=1)],
                    {**DAILY, "frequency": freq, "time": time}, {}, [], ["Reports of the other automations", "Decisions", "Orders"], ["Management summary", "An e-mail, if an administrator switched it on"], "Nothing.", FAIL)


OPS = (DQ, STOCK, GREEN, TRACK, _exec("executive_daily", "Daily Management Report", "daily", "07:15"), _exec("executive_weekly", "Weekly Management Report", "weekly", "07:20"), _exec("executive_monthly", "Monthly Management Report", "monthly", "07:25"))
CONNECT = Workflow("connections", "Data Connections", "Fetches new records from your other systems.", "It reads from each connection that is switched on, checks the records like a manual upload, and imports them only if nothing needs a person's judgement.",
                   [Step("pull", "Fetch and check new records", "Data service", _pull, kind="action", timeout=600), Step("report", "Write the summary", "Report service", _tell, after=("pull",))],
                   {"frequency": "daily", "time": "05:30", "weekday": 0, "day": 1}, {}, [], ["Connected systems"], ["Imported records", "List of problems"], "Any import that needs a unit conversion, or has unusual or many wrong values.", FAIL)
OPS = (*OPS, CONNECT)
