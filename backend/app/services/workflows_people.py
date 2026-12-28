"""Manpower workflows for the shared automation engine: cost, efficiency, irregular entries and possible savings.

They read group totals and write reports. They never change headcount, wages, contracts or shifts, and small groups are never shown on their own.
"""
from __future__ import annotations

import numpy as np
from sqlalchemy import select

from ..models import Decision
from . import analytics as an
from . import assistant as A
from . import automation as au
from . import manpower as mp
from .allocation import inr
from .automation import Ctx, Option, Step, Workflow
from .workflows import DAILY, OPEN
from .workflows_ops import FAIL, IMPORTS, _finding, _known, _report, _span

NONE = "No manpower data is loaded for this dataset, so nothing could be checked."
pc = lambda v, n=1: "n/a" if v is None else f"{v * 100:+.{n}f}%"
sh = lambda v, n=1: "n/a" if v is None else f"{v * 100:.{n}f}%"
ru = lambda v, n=2: "n/a" if v is None else f"₹{v:,.{n}f}"


def read(c: Ctx) -> dict:
    o = mp.overview(c.db, c.dataset_id)
    return {**o, "summary": f"{len(o['plants'])} plants, {o['from']} to {o['to']}, {inr(o['total']['total'])} in total." if o["enough"] else o["why"]}


def check(c: Ctx) -> dict:
    """Independent re-check: three ways of adding up must give the same total, and it must match the stored rows."""
    o = c.out["read"]
    if not o["enough"]:
        raise A.NotNeeded("There is nothing to check.")
    t = o["total"]["total"]
    sums = {"plants": sum(p["total"] for p in o["plants"]), "states": sum(s["total"] for s in o["states"]), "departments": sum(d["total"] for d in o["departments"]), "months": sum(m["total"] for m in o["monthly"]), "stored rows": float(mp.protect(mp.load(c.db, c.dataset_id), o["setup"]["min_group"]).total.sum()), "cost categories": sum(v for k, v in o["total"]["parts"].items() if k not in o["setup"]["not_counted"])}
    bad = [k for k, v in sums.items() if abs(v - t) > max(1, abs(t) * 1e-6)]
    if bad:
        raise an.ApiError(500, "validation_failed", f"The {bad[0]} do not add up to the total.")
    return {"checks": [f"The {k} add up to the total" for k in sums], "summary": f"{len(sums)} ways of adding up give the same total."}


def changes(c: Ctx) -> dict:
    """The latest months against the plant's own months before, and only what is beyond its normal movement."""
    o, lim, out = c.out["read"], float(c.config.get("min_change", 5)) / 100, []
    if not o["enough"]:
        raise A.NotNeeded("There is nothing to compare.")
    for p in o["plants"]:
        h, x = p["change"], p["monthly"]
        if not h or len(x) < 5:
            continue
        v = np.array([m["total"] for m in x[:-h["months"]]]); wob = 1.4826 * float(np.median(np.abs(v - np.median(v)))) / max(1.0, float(np.median(v)))
        if h["total"] is not None and abs(h["total"]) >= max(lim, 2 * wob):
            more = h["units"] is None or h["total"] > h["units"] + 0.01
            out.append({"key": f"cost:{p['plant_id']}", "plant": p["plant"], "plant_id": p["plant_id"], "good": h["total"] < 0, "title": f"Manpower cost at {p['plant']} {'rose' if h['total'] > 0 else 'fell'} {abs(h['total']) * 100:.0f}% in the last {h['months']} months",
                        "text": f"Output changed by {pc(h['units'])}, so manpower cost per unit changed by {pc(h['per_unit'])}." + (" Cost is growing faster than output." if h["total"] > 0 and more else ""), "money": (p["total"] / p["months"]) * h["total"]})
        if h["overtime_share"] is not None and h["overtime_share"] >= 0.01:
            out.append({"key": f"ot:{p['plant_id']}", "plant": p["plant"], "plant_id": p["plant_id"], "good": False, "title": f"Overtime at {p['plant']} is rising", "text": f"It is {sh(x[-1]['overtime_share'])} of what own staff cost in the latest month, {h['overtime_share'] * 100:.1f} points more over the last {h['months']} months than before.", "money": None})
    return {"items": out, "summary": f"{len(out)} changes beyond normal variation." if out else "No change beyond normal variation."}


def cost_report(c: Ctx) -> dict:
    o, seen = c.out["read"], _known(c)
    if not o["enough"]:
        return _report(c, NONE, _span(c), limits=[o["why"]])
    ch, t, h = c.out["changes"]["items"], o["total"], o["change"]
    f = [_finding(x["key"], x["title"], [x["text"]], good=x["good"], action=None if x["good"] else "See which departments and cost categories drive it on the Manpower page.", rupees=-x["money"] if x["money"] else None, plant=x["plant"], plant_id=x["plant_id"], new=x["key"] not in seen) for x in ch]
    bad = [x for x in ch if not x["good"]]
    top = o["states"][0]
    head = f"{bad[0]['title']}." + (f" {len(bad) - 1} more to look at." if len(bad) > 1 else "") if bad else f"Manpower cost is steady at about {inr(t['total'] / t['months'])} a month."
    return _report(c, head, [f"{o['from']}-01", _month_end(o["to"])], findings=f, limits=o["missing"], assumptions=o["notes"] + ([o["reconcile"]["text"]] if o["reconcile"] else []),
                   numbers=[{"label": "Manpower cost a month", "value": inr(t["total"] / t["months"]), "sub": f"{pc(h['total'])} over the last {h['months']} months" if h else None}, {"label": "Cost per unit made", "value": ru(t["per_unit"]), "sub": pc(h["per_unit"]) if h else None}, {"label": "Overtime", "value": sh(t["overtime_share"]), "sub": "of what own staff cost"}, {"label": "Highest state", "value": top["state"], "sub": inr(top["total"])}],
                   tables=[{"title": "States", "columns": ["State", "Plants", "Manpower cost", "People", "Cost per person a month", "Cost per unit"], "rows": [[s["state"], str(s["plants"]), inr(s["total"]), f"{s['people']:,.0f}" if s["people"] else "n/a", ru(s["per_person_month"], 0), ru(s["per_unit"])] for s in o["states"]]},
                           {"title": "Plants", "columns": ["Plant", "Manpower cost", "Permanent", "Contract", "Overtime", "Cost per unit", "Like for like"], "rows": [[p["plant"], inr(p["total"]), inr(p["permanent"]), inr(p["contract"]), sh(p["overtime_share"]), ru(p["per_unit"]), f"{p['like_for_like']:.2f}" if p["like_for_like"] else "n/a"] for p in o["plants"]]},
                           {"title": "Departments", "columns": ["Department", "Manpower cost", "Share"], "rows": [[d["department"], inr(d["total"]), sh(d["total"] / t["total"], 0)] for d in o["departments"]]}])


def _month_end(m: str) -> str:
    import pandas as pd
    return str(pd.Period(m, "M").end_time.date())


def efficiency(c: Ctx) -> dict:
    o, out = c.out["read"], []
    if not o["enough"]:
        raise A.NotNeeded("There is nothing to compare.")
    lim = float(c.config.get("min_change", 5)) / 100
    for p in o["plants"]:
        h = p["change"]
        if h and h["per_unit"] is not None and abs(h["per_unit"]) >= lim:
            out.append({"key": f"unit:{p['plant_id']}", "plant": p["plant"], "plant_id": p["plant_id"], "good": h["per_unit"] < 0, "title": f"Manpower cost per unit at {p['plant']} {'rose' if h['per_unit'] > 0 else 'fell'} {abs(h['per_unit']) * 100:.0f}%", "text": f"Total cost {pc(h['total'])}, output {pc(h['units'])}, output per person {pc(h['output_per_person'])}."})
        elif h and h["output_per_person"] is not None and abs(h["output_per_person"]) >= lim:
            out.append({"key": f"output:{p['plant_id']}", "plant": p["plant"], "plant_id": p["plant_id"], "good": h["output_per_person"] > 0, "title": f"Output per person at {p['plant']} {'rose' if h['output_per_person'] > 0 else 'fell'} {abs(h['output_per_person']) * 100:.0f}%", "text": f"Compared with the {h['months']} months before."})
        if p["like_for_like"] and p["like_for_like"] >= 1.03:
            out.append({"key": f"like:{p['plant_id']}", "plant": p["plant"], "plant_id": p["plant_id"], "good": False, "title": f"{p['plant']} uses {(p['like_for_like'] - 1) * 100:.0f}% more labour cost than average for the same products", "text": f"This compares only products that other plants make too ({sh(p['covers'], 0)} of its output), so the product mix does not explain it."})
    return {"items": out, "summary": f"{len(out)} differences found." if out else "No plant stands out."}


def efficiency_report(c: Ctx) -> dict:
    o, seen = c.out["read"], _known(c)
    if not o["enough"]:
        return _report(c, NONE, _span(c), limits=[o["why"]])
    x, op = c.out["compare"]["items"], (c.out.get("chances") or {}).get("items", [])
    f = [_finding(i["key"], i["title"], [i["text"]], good=i["good"], plant=i["plant"], plant_id=i["plant_id"], new=i["key"] not in seen) for i in x]
    f += [_finding("open:" + i["key"], i["title"], i["evidence"], good=True, action=i["action"], risk=i["risk"], rupees=i["per_month"], plant=i["plant"], plant_id=i["plant_id"], new="open:" + i["key"] not in seen) for i in op]
    bad, lf = [i for i in x if not i["good"]], [p for p in o["plants"] if p["like_for_like"]]
    best = min(lf, key=lambda p: p["like_for_like"]) if lf else None
    head = f"{bad[0]['title']}." if bad else "No plant's manpower efficiency changed clearly."
    lack = [f"{p['plant']}: too little shared production to compare it fairly." for p in o["plants"] if not p["like_for_like"]]
    return _report(c, head, [f"{o['from']}-01", _month_end(o["to"])], findings=f, limits=o["missing"] + lack, assumptions=o["notes"],
                   numbers=[{"label": "Cost per unit made", "value": ru(o["total"]["per_unit"])}, {"label": "Units per person a month", "value": f"{o['total']['units_per_person']:,.0f}" if o["total"]["units_per_person"] else "n/a"}, {"label": "Best, same products", "value": best["plant"] if best else "n/a", "sub": f"{(1 - best['like_for_like']) * 100:.0f}% below average" if best else None}, {"label": "Of manufacturing cost", "value": sh(o["total"]["of_making_cost"], 0), "sub": "all departments, for scale"}],
                   tables=[{"title": "Plants compared", "columns": ["Plant", "Same products, 1.00 = average", "Cost per unit", "Hours for 1,000 units", "Units per person a month", "Change in cost per unit"], "rows": [[p["plant"], f"{p['like_for_like']:.2f}" if p["like_for_like"] else "n/a", ru(p["per_unit"]), f"{p['hours_per_unit'] * 1000:,.1f}" if p["hours_per_unit"] else "n/a", f"{p['units_per_person']:,.0f}" if p["units_per_person"] else "n/a", pc((p["change"] or {}).get("per_unit"))] for p in sorted(o["plants"], key=lambda p: p["like_for_like"] or 9)]}])


def look(c: Ctx) -> dict:
    x = mp.anomalies(c.db, c.dataset_id, float(c.config.get("sensitivity", 3)))
    has = not mp.load(c.db, c.dataset_id).empty
    return {"items": x[:60], "count": len(x), "loaded": has, "summary": f"{len(x)} entries need a look." if x else "No irregular entry found." if has else NONE}


def flag(c: Ctx) -> dict:
    """Ask a person to check the serious ones. One request for each entry, never twice."""
    if not c.config.get("propose", True):
        raise A.NotNeeded("Sending irregular entries to Approvals is switched off.")
    lim, ds, made = float(c.config.get("min_amount", 200000)), an.resolve_dataset(c.db, c.dataset_id), []
    old = {(d.evidence or {}).get("finding") for d in c.db.scalars(select(Decision).where(Decision.dataset_id == ds.id, Decision.category == "manpower"))}
    for x in c.out["look"]["items"]:
        if x["kind"] not in ("duplicate", "jump", "missing", "repeat") or abs(x["money"] or 0) < lim or x["key"] in old or len(made) >= 5:
            continue
        d = Decision(title=f"Check: {x['title']}"[:300], category="manpower", dataset_id=ds.id, data_class=ds.data_type, status="proposed", evidence={"problem": x["title"] + ".", "evidence": [x["text"]], "action": "Compare it with the payroll or the contractor's invoice, then correct the data or note the reason.", "plant": x["plant"], "plant_id": x["plant_id"], "finding": x["key"], "risk": "It may be right: a one-off job, back pay or a settlement can look like this.", "confidence": "medium" if ds.data_type == "actual" else "low", "period": x["month"], "automation_run": c.run_id},
                     history=[{"at": str(au.today()), "status": "proposed", "by": "Manpower Cost Irregularities", "reason": f"Run {c.run_id}"}])
        c.db.add(d); c.db.flush(); made.append({"id": d.id, "title": d.title})
    c.db.commit()
    return {"proposed": made, "summary": f"{len(made)} sent for a person to check." if made else "Nothing new to send."}


def odd_report(c: Ctx) -> dict:
    x, seen = c.out["look"], _known(c)
    if not x["loaded"]:
        return _report(c, NONE, _span(c), limits=["Import monthly manpower totals under Data."])
    f = [_finding(i["key"], i["title"], [i["text"]], action="Check the payroll or the invoice.", plant=i["plant"], plant_id=i["plant_id"], new=i["key"] not in seen) for i in x["items"]]
    word = {"duplicate": "Possible double invoice", "jump": "Unusual amount", "missing": "Missing entry", "repeat": "Copied month", "mismatch": "Parts and total differ", "nobody": "Cost without people", "double": "Invoice and wages together"}
    n = {k: sum(i["kind"] == k for i in x["items"]) for k in word}
    return _report(c, f"{x['count']} manpower {'entry needs' if x['count'] == 1 else 'entries need'} a look." if x["count"] else "No irregular manpower entry was found.", _span(c), findings=f, proposals=(c.out.get("flag") or {}).get("proposed", []),
                   numbers=[{"label": word[k], "value": str(v)} for k, v in n.items() if v][:4], tables=[{"title": "What was found", "columns": ["Entry", "Type", "Month", "Detail"], "rows": [[i["title"], word[i["kind"]], i["month"], i["text"]] for i in x["items"][:25]]}],
                   assumptions=["Each group is compared with its own other months. A jump counts from 25% and only beyond the group's normal movement.", "An irregular entry is not proof of an error. A person has to check it.", "Amounts of very small groups are left out to protect single salaries."])


def chances(c: Ctx) -> dict:
    x = mp.opportunities(c.db, c.dataset_id)
    return {**x, "summary": f"{len(x['items'])} possible {'saving' if len(x['items']) == 1 else 'savings'}." if x["items"] else "No avoidable cost was found."}


def suggest(c: Ctx) -> dict:
    if not c.config.get("propose", True):
        raise A.NotNeeded("Sending savings to Approvals is switched off.")
    lim, ds, made = float(c.config.get("min_saving", 100000)), an.resolve_dataset(c.db, c.dataset_id), []
    for x in c.out["chances"]["items"]:
        if (x["per_month"] or 0) < lim:
            continue
        past = c.db.scalars(select(Decision).where(Decision.dataset_id == ds.id, Decision.title == x["title"]).order_by(Decision.id.desc())).first()
        if past and (past.status in OPEN or (past.evidence or {}).get("months") == c.out["read"]["to"]):
            continue
        d = Decision(title=x["title"][:300], category="manpower", dataset_id=ds.id, data_class=ds.data_type, status="proposed", expected_saving=round(x["per_month"] * 12, 2),
                     evidence={"action": x["action"], "evidence": x["evidence"], "calculation": x["calculation"], "risk": x["risk"], "confidence": x["confidence"] if ds.data_type == "actual" else "low", "per_month": x["per_month"], "plant": x["plant"], "plant_id": x["plant_id"], "finding": x["key"], "months": c.out["read"]["to"], "automation_run": c.run_id},
                     history=[{"at": str(au.today()), "status": "proposed", "by": "Manpower Savings Investigation", "reason": f"Run {c.run_id}"}])
        c.db.add(d); c.db.flush(); made.append({"id": d.id, "title": d.title})
    c.db.commit()
    return {"proposed": made, "summary": f"{len(made)} sent for a decision." if made else "Nothing new to propose."}


def savings_report(c: Ctx) -> dict:
    o, x, seen = c.out["read"], c.out["chances"], _known(c)
    if not o["enough"]:
        return _report(c, NONE, _span(c), limits=[o["why"]])
    f = [_finding("saving:" + i["key"], i["title"], [*i["evidence"], *([f"Calculation: {i['calculation']}."] if i["calculation"] else [])], action=i["action"], risk=i["risk"], rupees=-i["per_month"] if i["per_month"] else None, plant=i["plant"], plant_id=i["plant_id"], new="saving:" + i["key"] not in seen) for i in x["items"]]
    top = x["items"][0] if x["items"] else None
    head = f"{top['title']}: about {inr(top['per_month'])} a month (estimate)." if top and top["per_month"] else f"{len(f)} points to look at, without a rupee value." if f else "No avoidable manpower cost was found against each plant's own best months."
    return _report(c, head, [f"{o['from']}-01", _month_end(o["to"])], findings=f, proposals=(c.out.get("propose") or {}).get("proposed", []), limits=x["skipped"] + o["missing"],
                   numbers=[{"label": "Points found", "value": str(len(f))}, {"label": "Largest, a year", "value": inr(top["per_month"] * 12) if top and top["per_month"] else "n/a", "sub": "estimate, not achieved"}, {"label": "Overtime a month", "value": inr((o["total"]["overtime"] or 0) / o["total"]["months"])}],
                   assumptions=[x.get("note"), "Only the extra pay of an overtime hour counts as a saving, because the work still has to be done.", mp.CARE, "The app never changes headcount, wages, contracts or shifts."])


EV = {"workforce.imported": "New manpower data was imported"}
READS = ["Manpower totals by plant, department and category", "Production records"]
MIN = Option("min_change", "Smallest change to report, %", 5, "Smaller changes still count in the totals.", lo=1, hi=50)
FIRST = [Step("read", "Add up manpower cost", "Manpower intelligence", read), Step("check", "Check that every total agrees", "Validation", check, ("read",), kind="check")]
W = {"needs": ("workforce",)}
PEOPLE = (
    Workflow("manpower_cost", "Manpower Cost Monitoring", "Watches what people cost in every state, plant and department.", "It adds up employer cost, compares the latest months with the months before, and reports rising cost and rising overtime.",
             [*FIRST, Step("changes", "Find changes beyond normal variation", "Manpower intelligence", changes, ("read",)), Step("report", "Write the report", "Report service", cost_report, ("read",), ("check", "changes"))],
             {**DAILY, "frequency": "weekly", "time": "06:50"}, {**EV, **IMPORTS}, [MIN], READS, ["Cost by state, plant and department", "Rising overtime"], "Nothing. It only reports.", FAIL, **W),
    Workflow("manpower_efficiency", "Workforce Efficiency Monitoring", "Compares manpower cost with what is produced, fairly.", "It compares cost per unit, output per person and hours, and corrects for the fact that plants make different products.",
             [*FIRST, Step("compare", "Compare plants for the same products", "Manpower intelligence", efficiency, ("read",)), Step("chances", "Look for avoidable hours", "Manpower intelligence", chances), Step("report", "Write the report", "Report service", efficiency_report, ("read",), ("check", "compare", "chances"))],
             {**DAILY, "frequency": "weekly", "time": "06:55"}, {**EV, **IMPORTS}, [MIN], READS, ["Fair plant comparison", "Productivity changes"], "Nothing. It only reports.", FAIL, **W),
    Workflow("manpower_anomalies", "Manpower Cost Irregularities", "Finds payroll and contractor entries that look wrong.", "It looks for sudden jumps, missing months, copied months, double invoices and parts that do not add up, and asks a person to check the large ones.",
             [Step("look", "Check every entry against its own history", "Validation", look, kind="check"), Step("flag", "Ask a person to check the large ones", "Decision service", flag, ("look",), kind="action"), Step("report", "Write the report", "Report service", odd_report, ("look",), ("flag",))],
             {**DAILY, "frequency": "weekly", "time": "06:40"}, EV, [Option("sensitivity", "How unusual an amount must be", 3, "Higher reports fewer.", "choice", choices=((2, "Report more"), (3, "Normal"), (5, "Only large jumps"))), Option("propose", "Send large irregular entries to Approvals", True, "", "flag"), Option("min_amount", "Smallest amount to send, ₹", 200000, "", lo=0, hi=1e10)],
             READS[:1], ["List of entries to check"], "Every irregular entry. The app never corrects payroll data.", FAIL, **W),
    Workflow("manpower_savings", "Manpower Savings Investigation", "Looks for avoidable overtime and hours, without touching jobs or pay.", "It compares each plant with its own best months, works out what the difference costs, and sends it for a decision with the risks.",
             [*FIRST, Step("chances", "Work out avoidable overtime and hours", "Manpower intelligence", chances), Step("propose", "Send savings for a decision", "Decision service", suggest, ("read", "chances"), ("check",), kind="action"), Step("report", "Write the report", "Report service", savings_report, ("read", "chances"), ("check", "propose"))],
             {**DAILY, "frequency": "monthly", "time": "07:05", "day": 2}, EV, [Option("propose", "Send savings to Approvals", True, "", "flag"), Option("min_saving", "Smallest saving to propose, ₹ a month", 100000, "", lo=0, hi=1e10)],
             READS, ["Possible savings with risks"], "Every proposal. Headcount, wages and terms of employment are never changed.", FAIL, **W),
)
