"""Five root-cause automations for the shared engine. They read records, write a report and open investigations for a person to review.

They never change production settings, buy anything, judge a person or contact anybody. An investigation that is already open is updated, never opened twice.
"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd
from sqlalchemy import select

from ..models import Investigation
from . import analytics as an
from . import assistant as A
from . import causes as cs
from . import investigate as iv
from . import rootcause as rc
from .allocation import inr
from .automation import Ctx, Option, Step, Workflow
from .workflows import DAILY
from .workflows_ops import FAIL, _finding, _known, _report, _span

RANK = {"high": 2, "medium": 1, "low": 0}
SPEC = {  # automation: (subjects, kinds of finding)
    "rc_downtime": (("downtime",), {"machine", "repeat", "rising", "product", "reason", "spike"}), "rc_unknown": (("downtime",), {"unexplained", "unexplained_machine"}),
    "rc_orders": (("delivery",), {"unexplained", "reason", "product", "rising", "spike"}), "rc_quality": (("quality",), {"unexplained", "reason", "product", "rising", "repeat", "spike"}), "rc_cross": (("downtime", "delivery", "quality"), {"cross"}),
}


def _f(c: Ctx) -> rc.F:
    """The latest days of the dataset, as set for this automation."""
    s = an.dataset_summary(c.db, an.resolve_dataset(c.db, c.dataset_id))
    if not s["record_count"]:
        return rc.F(dataset_id=c.dataset_id)
    end = pd.Timestamp(s["date_max"]).date()
    return rc.F(dataset_id=c.dataset_id, date_from=max(pd.Timestamp(s["date_min"]).date(), end - timedelta(days=int(c.config.get("days", 91)) - 1)), date_to=end)


def read(key: str):
    def fn(c: Ctx) -> dict:
        f = _f(c)
        p, _ = rc.production(c.db, f)
        if p.empty and not any(len(rc.load(c.db, d, f)) for d in SPEC[key][0]):
            raise an.ApiError(422, "no_data", "There are no records in this dataset.")
        out = {}
        for d in SPEC[key][0]:
            e = rc.load(c.db, d, f)
            x = rc.explained(p, e, d, False)
            out[d] = {k: x[k] for k in ("total", "of", "share", "explained", "unexplained", "unexplained_share", "with_reason", "detailed", "conflict", "basis")} | {"records": len(e), "rows": rc.by_reason(e, x)}
        return an._clean({"subjects": out, "from": f.date_from, "to": f.date_to, "summary": "; ".join(f"{rc.DOMAINS[d][0]}: {v['total']:,.0f} {rc.DOMAINS[d][1]}, {v['records']:,} detailed records" for d, v in out.items()) + "."})
    return fn


def check(c: Ctx) -> dict:
    """The reasons and the unexplained part must add up to the total of the production records."""
    done = []
    for d, v in c.out["read"]["subjects"].items():
        s = sum(r["amount"] for r in v["rows"])
        if v["conflict"] is None and abs(s - v["total"]) > max(1, 0.003 * v["total"]):
            raise an.ApiError(500, "validation_failed", f"{rc.DOMAINS[d][0]}: the parts add up to {s:,.1f}, the total is {v['total']:,.1f}.")
        done.append(f"{rc.DOMAINS[d][0]}: reasons and unexplained part add up to the total")
    return {"checks": done, "summary": "All parts add up to the totals of the production records."}


def look(key: str):
    def fn(c: Ctx) -> dict:
        o = c.config
        rules = {"unexplained": float(o.get("unexplained", 30)) / 100, "repeat": int(o.get("repeat", 3)), "repeat_days": int(o.get("repeat_days", 30)), "rise": float(o.get("rise", 15)) / 100}
        r = cs.analyse(c.db, _f(c), rules, cross=key == "rc_cross")
        small = float(o.get("min_amount", 0))
        items = [x for x in r["items"] if x["domain"] in SPEC[key][0] and x["kind"] in SPEC[key][1] and x["amount"] >= small]
        return {"items": items, "links": r["links"] if key == "rc_cross" else [], "priority_rule": r["priority_rule"], "summary": f"{len(items)} {'finding' if len(items) == 1 else 'findings'}." if items else "Nothing beyond the limits."}
    return fn


def open_(key: str):
    def fn(c: Ctx) -> dict:
        """New problems become investigations, most important first. Known ones only get the newest figures."""
        ds, me = an.resolve_dataset(c.db, c.dataset_id), NAME[key]
        items = c.out["look"]["items"]
        kinds = {f"{d}:{k}" for d in SPEC[key][0] for k in SPEC[key][1]}
        upd = iv.refresh(c.db, ds.id, {x["key"]: x for x in items}, kinds, c.run_id, me)
        made, lim = [], RANK[c.config.get("least", "medium")]
        if c.config.get("open", True):
            for x in items:
                if len(made) >= int(c.config.get("max_new", 3)):
                    break
                if RANK[x["priority"]] < lim or x["status"] in ("correlation", "insufficient") or iv.find_open(c.db, ds.id, x["key"]):
                    continue
                last = c.db.scalar(select(Investigation).where(Investigation.dataset_id == ds.id, Investigation.finding_key == x["key"]).order_by(Investigation.id.desc()).limit(1))
                if last and (last.evidence or {}).get("to") == x["to"]:       # closed by a person, and nothing new has come in since
                    continue
                i = iv.create(c.db, ds.id, x, me, run_id=c.run_id)
                made.append({"id": i.id, "title": i.title, "priority": i.priority})
        c.db.commit()
        return {"opened": made, **upd, "summary": f"{len(made)} new {'investigation' if len(made) == 1 else 'investigations'}. {upd['seen_again']} known {'one' if upd['seen_again'] == 1 else 'ones'} updated." if made or upd["seen_again"] else "No new investigation was needed."}
    return fn


def report(key: str):
    def fn(c: Ctx) -> dict:
        r, x, seen = c.out["read"], c.out["look"], _known(c)
        made = {m["title"]: m["id"] for m in (c.out.get("open") or {}).get("opened", [])}
        per = [r["from"], r["to"]] if r["from"] else _span(c)
        f = [_finding(i["key"], i["title"], [*i["text"], f"Evidence: {i['status_label']}. {i['why']}", *([i["baseline"]] if i["baseline"] else []), *i["limits"]], action=i["next"], plant=i["plant"], plant_id=i["plant_id"], new=i["key"] not in seen) | {"level": i["status_label"], "investigation": made.get(i["title"])} for i in x["items"][:25]]
        sub = r["subjects"]
        nums = [{"label": f"{rc.DOMAINS[d][0]}", "value": f"{v['total']:,.0f} {rc.DOMAINS[d][1]}", "sub": f"{v['share'] * 100:.1f}% of {v['of']:,.0f}" if v["share"] is not None else None} for d, v in sub.items()] + [{"label": f"{rc.DOMAINS[d][0]} without a reason", "value": f"{v['unexplained_share'] * 100:.0f}%"} for d, v in sub.items() if v["unexplained_share"] is not None and key != "rc_cross"] + [{"label": "Findings", "value": str(len(x["items"]))}]
        head = f"{x['items'][0]['title']}." if x["items"] else {"rc_cross": "No reliable link between downtime, late orders and rejects was found."}.get(key, "Nothing went beyond the limits you set.")
        tabs = [{"title": f"{rc.DOMAINS[d][0]} by reason", "columns": ["Reason", rc.DOMAINS[d][1].capitalize(), "Share", "Records"], "rows": [[w["reason"], f"{w['amount']:,.0f}", f"{(w['share'] or 0) * 100:.0f}%", f"{w['records']:,}" if w["records"] else "none"] for w in v["rows"]]} for d, v in sub.items() if key != "rc_cross"]
        if x["links"]:
            tabs.append({"title": "Connections that were checked", "columns": ["Question", "Plant", "Result", "Evidence"], "rows": [[l["title"], l["plant"] or "All", l["headline"], l["status_label"]] for l in x["links"]]})
        out = _report(c, head, per, numbers=nums, findings=f, tables=tabs, limits=[v["conflict"] for v in sub.values()] + [f"{rc.DOMAINS[d][0]}: no detailed records are loaded, so only totals are known. Import them under Data." for d, v in sub.items() if not v["records"]],
                      assumptions=["Evidence levels follow fixed rules. No AI model takes part.", "Missing reasons are counted as unknown and prove nothing about anybody.", x["priority_rule"]], investigations=(c.out.get("open") or {}).get("opened", []))
        return out
    return fn


NAME = {"rc_downtime": "Repeated Machine Downtime", "rc_unknown": "Unexplained Downtime", "rc_orders": "Late Order Causes", "rc_quality": "Quality Defect Detection", "rc_cross": "Connected Problems"}
EV = {"downtime": {"downtime.imported": "New stoppage records were imported"}, "delivery": {"deliveries.imported": "New order records were imported"}, "quality": {"inspections.imported": "New inspection records were imported"}}
READS = {"downtime": "Stoppage records", "delivery": "Order records", "quality": "Inspection records"}
DAYS = Option("days", "Days to look at", 91, "Counted back from the newest record.", "choice", choices=((28, "4 weeks"), (91, "3 months"), (182, "6 months"), (366, "A year")))
ACT = [Option("open", "Open investigations for new problems", True, "Off: it only reports.", "flag"), Option("least", "Least priority for an investigation", "medium", "", "choice", choices=(("high", "High"), ("medium", "Medium"), ("low", "Low"))), Option("max_new", "Most new investigations per run", 3, "", lo=0, hi=20)]
UNEX = Option("unexplained", "Report from this share without a reason, %", 30, "", lo=5, hi=100)
RISE = Option("rise", "Report a rise from, %", 15, "Only if it is also larger than the usual ups and downs.", lo=5, hi=200)
REP = Option("repeat", "How many times make a repeated failure", 3, "", lo=2, hi=50)


def _wf(key, purpose, text, own, weekday, time):
    doms = SPEC[key][0]
    need = tuple(sorted({rc.DOMAINS[d][2] for d in doms}))
    return Workflow(key, NAME[key], purpose, text,
                    [Step("read", "Read the records and count what has a reason", "Root cause intelligence", read(key)), Step("check", "Check that all parts add up", "Validation", check, ("read",), kind="check"), Step("look", "Look for problems and grade the evidence", "Root cause intelligence", look(key), ("read",), timeout=240),
                     Step("open", "Open or update investigations", "Investigation service", open_(key), ("look",), ("check",), kind="action"), Step("report", "Write the report", "Report service", report(key), ("read", "look"), ("check", "open"))],
                    {**DAILY, "frequency": "weekly", "weekday": weekday, "time": time}, {k: v for d in doms for k, v in EV[d].items()}, [DAYS, *own, *ACT], [*(READS[d] for d in doms), "Production records"], ["Findings with evidence", "Investigations"],
                    "Every investigation has to be reviewed by a person. Corrective actions need approval.", FAIL, needs=need)


CAUSES = (
    _wf("rc_downtime", "Finds machines that stop again and again.", "It looks for machines with the most lost hours, for failures that repeat, and for downtime that rises above the plant's own past.", [REP, Option("repeat_days", "Within how many days", 30, "", lo=7, hi=180), RISE, Option("min_amount", "Ignore problems below, hours", 0, "", lo=0, hi=1e6)], 0, "06:20"),
    _wf("rc_unknown", "Finds downtime that nobody has explained.", "It compares the stoppage records with the plant totals and shows where reasons are missing.", [UNEX, Option("min_amount", "Ignore problems below, hours", 0, "", lo=0, hi=1e6)], 0, "06:25"),
    _wf("rc_orders", "Finds why orders are late.", "It looks for rising delays, reasons that become frequent, and products that are late again and again.", [UNEX, RISE, Option("min_amount", "Ignore problems below, orders", 0, "", lo=0, hi=1e6)], 0, "06:30"),
    _wf("rc_quality", "Finds defects that keep coming back.", "It looks for rising rejects, defects that become frequent, and the same defect on one product, machine or line.", [UNEX, RISE, REP, Option("min_amount", "Ignore problems below, units", 0, "", lo=0, hi=1e9)], 0, "06:35"),
    _wf("rc_cross", "Finds problems that hang together.", "It checks whether stoppages, late orders and rejects are linked by production order, machine or time, and says how sure that is.", [], 0, "06:45"),
)
