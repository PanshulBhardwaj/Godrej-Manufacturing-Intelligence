"""Questions about causes: why machines stop, why orders are late, why units are rejected, what to look at first, what it costs.

Every answer has the same parts: the answer, the evidence, the sums, the comparison with other plants, how sure it is, what is missing, and the next step.
"""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import exists, select

from . import causes as cs
from . import dashboard_causes as board
from . import impact
from . import rootcause as rc
from .allocation import inr

STOP = r"(?:downtime|stoppages?|machines? (?:stop|fail|break)\w*|breakdowns?|machine failures?)"
LATE = r"(?:late orders?|orders? (?:\w+ ){0,3}(?:late|delay\w*)|delay\w* (?:orders?|deliver\w+)|deliver\w+ (?:\w+ ){0,3}(?:late|delay\w*)|delays?)"
BAD = r"(?:reject\w*|defect\w*|quality (?:problems?|issues?|loss\w*))"
WHY = r"(?:\bwhy\b|\bcaus\w*|\breasons?\b|\bbehind\b|\bdriv(?:es?|ing)\b|\bexplain)"
MOVE = r"\b(fall|fell|fallen|falling|drop\w*|declin\w*|rise|rising|rose|risen|increas\w*|decreas\w*|chang\w*|worsen\w*|went (up|down)|compared? (to|with))\b"
PCT = r"(\d+(?:\.\d+)?) ?(?:%|per ?cent)"


def asked(low: str, loaded: bool, plants: list) -> str | None:
    """Which of these questions is it? None if another part of the app answers it."""
    has = lambda rx: re.search(rx, low) is not None
    if has(rf"\b(if|suppose|happens?)\b.*\b(downtime|late orders?|late deliver\w+|rejects?|rejection)\b.*{PCT}") and has(r"\b(fall|drop|reduc|cut|lower|less|decreas|ris|increas|grow|goes?|went|chang)") and loaded:
        return "what_if"
    if has(r"\b(investigate|look (at|into)|tackle|fix|address|work on)\b.{0,30}\bfirst\b|\bfirst\b.{0,20}\binvestigat|\b(top|main|highest) (priorit\w+|investigations?)\b.{0,30}\b(investigat\w*|problem|plant)|\bwhich (problem|issue)s? .{0,30}\bfirst\b"):
        return "first"
    if has(r"\b(these|those|operational|root cause) (problems?|issues?|losses|failures?)\b.{0,40}\b(cost|money|rupees?|worth)|\b(cost|money|rupees?|expensive)\b.{0,50}\b(these|those|operational) (problems?|issues?)|\b(cost|lose|losing|money)\b.{0,25}\b(of|from|to|because of|due to|through) (the )?downtime|\bdowntime\b.{0,15}\bcost(s|ing)?\b(?! (per|index))"):
        return "money"
    if has(r"\b(problems?|issues?|plants?|areas?)\b.{0,25}\b(improv\w+|got (better|worse)|worsen\w*|getting (better|worse))|\bwhat (has )?improved\b") and has(r"\b(problems?|issues?)\b|\bwhat (has )?improved") and not has(r"\bhow (can|could|do|should|to)\b"):
        return "improved"
    if has(rf"\b(same|recurr\w*|repeat\w*|again|keep\w* (coming|happening|stopping|failing))\b.{{0,40}}({BAD}|{STOP}|failures?|problems?)|({BAD}|{STOP}|failures?|problems?).{{0,40}}\b(recurr\w*|repeat\w*|again and again|coming back)"):
        return "recurring"
    if has(rf"\b(unexplained|unknown|unrecorded|no (recorded )?reason|without (a |any )?(recorded )?reason|not recorded|missing reasons?)\b") and has(rf"{STOP}|{LATE}|{BAD}|\breasons?\b"):
        return "unexplained"
    if has(rf"{STOP}.{{0,40}}\b(contribut\w*|caus\w*|lead\w*|affect\w*|relat\w*|link\w*|connect\w*|responsible|behind|hurt\w*|mak\w*)\b.{{0,40}}({BAD}|\bquality\b|{LATE}|\bdeliver\w*|\borders?\b)|\b(quality|{BAD}|{LATE})\b.{{0,40}}\b(because of|due to|caused by|linked to|related to|connected (to|with))\b.{{0,20}}{STOP}|\brework\b.{{0,30}}\b(delay\w*|late)\b"):
        return "links"
    if has(rf"\bwhich (machines?|equipment|lines?)\b.{{0,50}}\b(los\w+|stop\w*|fail\w*|break\w*|downtime|hours|unreliable|worst|most)\b|\bmachines?\b.{{0,30}}\b(most|highest|worst) (downtime|hours|failures?)|\bmtbf\b|\bmttr\b"):
        return "machines"
    if plants and has(r"\bwhy\b.{0,60}\b(under-?perform\w*|perform\w* (so |this )?(badly|poorly|worse)|so (bad|weak|poor)|struggl\w*)|\bwhat('s| is) wrong (with|at)\b"):
        return "plant"
    if has(MOVE) and not has(r"\b(rising|caus\w* the (highest|most|biggest))\b.{0,10}$"):
        return None                                  # a change over time belongs to the trend engine
    if has(rf"{WHY}.{{0,60}}{STOP}|{STOP}.{{0,40}}{WHY}"):
        return "downtime"
    if has(rf"{WHY}.{{0,60}}{LATE}|{LATE}.{{0,40}}{WHY}"):
        return "delivery"
    if has(rf"\bwhy\b.{{0,60}}{BAD}|\b(which|what|main|most common|top|biggest) (kinds? of |types? of |are the )?defects?\b|\bdefect (categor\w+|types?|kinds?)\b|\b(reasons?|causes?) (for|of|behind) (the |our )?{BAD}") or loaded and has(rf"\bwhich products?\b.{{0,40}}{BAD}"):
        return "quality"
    return None


def loaded(db, dataset_id: int) -> bool:
    """Is any detailed record there? Some questions are answered by older parts of the app when there is none."""
    return any(db.scalar(select(exists().where(m.dataset_id == dataset_id))) for m in rc.MODEL.values())


def _f(e: dict) -> rc.F:
    x = e.get("access")
    d = lambda k: date.fromisoformat(e[k]) if e.get(k) else None
    return rc.F(dataset_id=e["dataset_id"], plant_ids=tuple(e.get("plant_ids") or ()), product_id=(e.get("product_ids") or [None])[0], date_from=d("start"), date_to=d("end"), scope=x.plants if x else None, data=x.data if x else rc.F().data)


def topic(db, e, r) -> dict:
    from dataclasses import replace
    k, f, note = e["ask"], _f(e), None
    allowed = [d for d in rc.DOMAINS if f.may(d)]
    need = {"downtime": "downtime", "machines": "downtime", "delivery": "delivery", "quality": "quality"}.get(k)
    if need and need not in allowed or not allowed:
        return {"ask": k, "refused": f"Your role does not include {rc.DOMAINS[need][0].lower() if need else 'downtime, delivery or quality'}."}
    o = board.options(db, f)
    if not (f.date_from or f.date_to) and o["detail_from"] and k not in ("plant", "improved"):
        f = replace(f, date_from=date.fromisoformat(o["detail_from"]), date_to=date.fromisoformat(o["detail_to"]))
        if o["detail_from"] != o["from"] or o["detail_to"] != o["to"]:
            note = f"Detailed records cover {cs.day(f.date_from)} to {cs.day(f.date_to)}, so the answer covers those dates."
    p, ds = rc.production(db, f)
    span = {"from": str(p.date.min().date()), "to": str(p.date.max().date())} if len(p) else None
    out = {"ask": k, "note": note, "period": span, "plants_asked": sorted(p.plant.unique()) if f.plant_ids else [], "low": e.get("asked", "")}
    es = {d: rc.load(db, d, f) for d in allowed}
    if k == "what_if":
        low, x = e["asked"], re.search(PCT, e["asked"])
        dom = "downtime" if "downtime" in low else "quality" if "reject" in low else "delivery"
        up = re.search(r"\b(ris|increas|grow|more|higher|goes up)", low)
        if dom not in allowed:
            return {**out, "refused": f"Your role does not include {rc.DOMAINS[dom][0].lower()}."}
        return {**out, "x": impact.what_if(db, f, p, es, dom, min(100.0, float(x[1])) / 100 * (1 if up else -1), f.plant_ids[0] if len(f.plant_ids) == 1 else None)}
    if k == "money":
        return {**out, "money": impact.estimate(db, f, p, es, f.plant_ids[0] if len(f.plant_ids) == 1 else None)}
    if k == "improved":
        w = rc.production(db, replace(f, date_from=None))[0]
        rows = [{"plant": g.plant.iloc[0], "domain": rc.DOMAINS[d][0], "key": d, **t} for d in allowed for _, g in w.groupby("plant_id") if (t := rc.trend(g, d))]
        return {**out, "period": {"from": str((w.date.max() - rc.pd.Timedelta(days=2 * rc.WINDOW - 1)).date()), "to": str(w.date.max().date())} if len(w) else None, "rows": rows}
    a = cs.analyse(db, f, cross=k in ("links", "first", "plant", "delivery"))
    out["items"], out["links"] = a["items"], a["links"]
    doms = {"downtime": ["downtime"], "machines": ["downtime"], "delivery": ["delivery"], "quality": ["quality"]}.get(k, allowed)
    if k == "unexplained":
        doms = [d for d, rx in (("downtime", STOP), ("delivery", LATE), ("quality", BAD)) if d in allowed and re.search(rx, e["asked"])] or allowed
    wide = replace(f, plant_ids=())
    wp = rc.production(db, wide)[0] if f.plant_ids else p
    we = {d: rc.load(db, d, wide) for d in doms} if f.plant_ids else {d: es[d] for d in doms}
    out["doms"] = {d: {k2: v for k2, v in rc.domain(db, d, p, es[d], f).items() if k2 in ("label", "unit", "total", "of", "share", "explained", "unexplained", "unexplained_share", "reasons", "by_product", "detail", "loaded", "conflict", "covered")} for d in doms}
    out["plants"] = rc.plants(wp, we, f)
    if k == "quality":
        g = wp[wp.product_id.notna() & wp.rejected_qty.notna()].groupby("product")[["rejected_qty", "produced_qty"]].sum()
        out["products"] = sorted(({"product": n, "rate": float(v.rejected_qty / v.produced_qty), "rejected": float(v.rejected_qty)} for n, v in (p[p.product_id.notna() & p.rejected_qty.notna()].groupby("product")[["rejected_qty", "produced_qty"]].sum() if f.plant_ids else g).iterrows() if v.produced_qty > 0), key=lambda v: -v["rate"])
    if k == "plant":
        out["score"] = board.underperforming(db, f, f.plant_ids[0])
    return out


pc = cs.pc
u = lambda d, v: cs.UNIT[d](v)


def _level(x: dict | None) -> dict | None:
    return x and {"key": x["status"], "label": x["status_label"], "why": x["why"]}


def _compare(d: dict, dom: str) -> list[str]:
    rows = sorted((r for r in d.get("plants", []) if r.get(dom, {}).get("share") is not None), key=lambda r: -r[dom]["share"])
    if not rows:
        return []
    n = 2 if dom == "quality" else 1
    me = [r for r in rows if r["plant"] in d["plants_asked"]] if d["plants_asked"] else rows[:1]
    out = [f"{r['plant']}: {pc(r[dom]['share'], n)}, {pc(r[dom]['same_products'], n)} at the other plants on the same products." for r in me[:2] if r[dom]["same_products"] is not None]
    if len(rows) > 1 and not d["plants_asked"]:
        out.append(f"Highest: {rows[0]['plant']} ({pc(rows[0][dom]['share'], n)}). Lowest: {rows[-1]['plant']} ({pc(rows[-1][dom]['share'], n)}).")
    return out


def say(e: dict, d: dict) -> dict:
    k = d["ask"]
    link = {"to": "/root-cause", "label": "Open Root Cause"}
    if d.get("refused"):
        return {"headline": d["refused"], "points": [], "link": None}
    miss = [d["note"]] if d.get("note") else []
    at = f" at {' and '.join(d['plants_asked'])}" if d["plants_asked"] else ""

    def done(head, evidence=(), sums=(), compare=(), level=None, next_=None, table=None, missing=(), **more):
        ev = [x for x in evidence if x]
        return {"headline": head, "points": ev, "table": table, "missing": [x for x in [*miss, *missing] if x], "link": link, "period": d["period"], "brief": {"evidence": ev, "calculations": [x for x in sums if x], "comparison": [x for x in compare if x], "level": level, "next": next_}, **more}

    if k == "what_if":
        x = d["x"]
        w = {"downtime": "downtime", "delivery": "late orders", "quality": "rejected units"}[x["domain"]]
        if x["share_before"] is None:
            return done(f"There are no {w} records to calculate with.")
        m = x["money"]
        way = "less" if x["change"] < 0 else "more"
        gain = f" {'about ' + n0(abs(x['units'])) + (' more units' if x['units'] > 0 else ' fewer units') + ' could be made' if x['units'] else ''}"
        ev = [f"Before: {u(x['domain'], x['before'])} ({pc(x['share_before'], 2)}). After: {u(x['domain'], x['after'])} ({pc(x['share_after'], 2)})."]
        if m and m["high"] is not None:
            lo, hi = sorted((m["low"], m["high"]))
            ev.append(f"In money: {inr(lo) + ' to ' + inr(hi) if lo != hi else inr(hi)} for this period, if nothing else changes. This is a what-if, not a saving.")
        return done(f"With {abs(x['change']) * 100:g}% {way} {w}{at}," + (gain if x["units"] else f" there would be {u(x['domain'], abs(x['before'] - x['after']))} {'fewer' if x['change'] < 0 else 'more'}") + ".", ev, [f"{u(x['domain'], x['before'])} × {1 + x['change']:g} = {u(x['domain'], x['after'])}", *(m["inputs"] if m else [])], level={"key": "possible", "label": "What-if, not a forecast", "why": "The sum is exact, but it assumes that nothing else changes and that the goods can be sold."}, missing=[*(m["assumptions"] if m else ["Your role does not include cost and prices, so no money is shown."]), *((m or {}).get("missing") or [])], next_="Look at which machine or reason would bring this change, under Root Cause.", basis="scenario")
    if k == "money":
        m = d["money"]
        if m is None:
            return done("Your role does not include cost and prices, so I cannot say what these problems cost.")
        if m["high"] is None:
            return done("The cost of these problems cannot be worked out from the records.", missing=[x for l in m["lines"] for x in (l["missing"] or [])], next_="Enter selling prices under Pricing and freight, or a cost per hour under Root Cause, Money.")
        rows = [[l["label"], f"{inr(l['low'])} to {inr(l['high'])}" if l["high"] is not None and l["low"] != l["high"] else inr(l["high"]) if l["high"] is not None else "Cannot be calculated", l["formula"]] for l in m["lines"]]
        return done(f"Downtime, late orders and rejects{at} cost between {inr(m['low'])} and {inr(m['high'])} in this period, as an estimate." + ("" if m["complete"] else " Not everything could be priced."), [f"{l['label']}: {r[1]}." for l, r in zip(m["lines"], rows)] + ([f"Recorded by your company: {inr(m['recorded_total'])}. This is shown apart and not added."] if m["recorded_total"] else []), [x for l in m["lines"] for x in l["inputs"][:2]], [f"If each plant did as well as the others on the same products, {inr(m['avoid_low'])} to {inr(m['avoid_high'])} of this could be avoided. This is an estimate, not a saving."] if m["avoid_high"] else [],
                    {"key": "possible", "label": "Calculated estimate", "why": "The range is wide because the records do not say how much lost output was made up later, or what a repair costs."}, "Ask Finance for the cost of an hour of downtime and of a late order, and enter them under Root Cause, Money.", {"columns": ["Problem", "Estimate", "How"], "rows": rows}, [x for l in m["lines"] for x in (l["missing"] or [])], basis="estimate")
    if k == "improved":
        good, bad = [r for r in d["rows"] if r["clear"] and r["change"] < 0], [r for r in d["rows"] if r["clear"] and r["change"] > 0]
        good.sort(key=lambda r: r["change"]); bad.sort(key=lambda r: -r["change"])
        t = lambda r: f"{r['domain']} at {r['plant']}: {pc(r['before'], 2)} → {pc(r['now'], 2)} ({r['change'] * 100:+.0f}%)."
        head = f"{len(good)} of {len(d['rows'])} figures clearly improved in the latest four weeks. The largest: {good[0]['domain'].lower()} at {good[0]['plant']}." if good else "No figure clearly improved in the latest four weeks." if d["rows"] else "There are not enough weeks to compare."
        return done(head, [t(r) for r in good[:5]] + ([f"Clearly worse: {t(r)}" for r in bad[:3]]), ["latest 28 days against the 28 days before"], [], {"key": "confirmed", "label": cs.STATUS["confirmed"], "why": "Counted from production records. Why it improved is not shown by these figures."}, "Check what changed at that plant four weeks ago, and whether it can be repeated elsewhere." if good else None, {"columns": ["Plant", "Problem", "Before", "Now", "Result"], "rows": [[r["plant"], r["domain"], pc(r["before"], 2), pc(r["now"], 2), {"better": "Better", "worse": "Worse", "steady": "No clear change"}[r["word"]]] for r in sorted(d["rows"], key=lambda r: r["change"] or 0)]} if d["rows"] else None)
    items = d["items"]
    if k == "first":
        if not items:
            return done("Nothing stands out in these records.")
        a = items[0]
        return done(f"Start here: {a['title']}.", [*a["text"], *([f"Money at stake: {inr(a['money']['low'])} to {inr(a['money']['high'])}, estimate."] if a["money"] else []), *(f"Then: {x['title']} ({x['status_label'].lower()})." for x in items[1:3])], a["calculations"], [a["baseline"]], _level(a), a["next"], {"columns": ["Problem", "Priority", "Evidence", "What to do next"], "rows": [[x["title"], f"{x['priority'].capitalize()} ({x['priority_score']:.0f})", x["status_label"], x["next"]] for x in items[:6]]}, a["limits"] + [cs.PRIORITY])
    if k == "recurring":
        x = [i for i in items if i["kind"] == "repeat"]
        want = [d2 for d2, rx in (("quality", BAD), ("downtime", STOP + r"|failure")) if re.search(rx, d["low"])]
        x = [i for i in x if not want or i["domain"] in want]
        if not x:
            return done("No failure or defect repeats clearly in these records.", missing=["Repeats can only be seen in detailed records with a machine, line or batch."])
        return done(f"Yes. {x[0]['title']}." if len(x) == 1 else f"Yes, {len(x)} of them. The largest: {x[0]['title']}.", x[0]["text"], x[0]["calculations"], [x[0]["baseline"]], _level(x[0]), x[0]["next"], {"columns": ["What repeats", "Records", "Amount", "Evidence"], "rows": [[i["title"], f"{i['records']:,}", u(i["domain"], i["amount"]), i["status_label"]] for i in x[:8]]}, x[0]["limits"])
    if k == "links":
        low = d["low"]
        want = ["rework_orders"] if "rework" in low else ["stops_rejects"] if re.search(BAD + r"|\bquality\b", low) else ["stops_orders"]
        x = [l for l in d["links"] if l["key"] in want and (not d["plants_asked"] or l["plant"] in [None, *d["plants_asked"]])]
        if not x:
            return done("The records do not allow this comparison.", missing=["It needs the production order or machine on both records."])
        a = x[0]
        head = {"confirmed": "Yes, for some of them.", "strong": "Very likely, for some of them.", "possible": "Possibly.", "correlation": "They move together, but that does not show a cause.", "insufficient": "The records do not show it."}.get(a["status"], "")
        return done(f"{head} {a['headline']}", a["facts"], [], [l["headline"] for l in x[1:5] if l["plant"]], {"key": a["status"], "label": a["status_label"], "why": a["why"]}, a["next"], {"columns": ["Plant", "Result", "Evidence"], "rows": [[l["plant"] or "All plants", l["headline"], l["status_label"]] for l in x]} if len(x) > 1 else None, a["limits"])
    if k == "unexplained":
        dom = next(iter(d["doms"]))
        rows = sorted((r for r in d["plants"] if r[dom]["unexplained_share"] is not None), key=lambda r: -(r[dom]["unexplained"] or 0))
        if not rows:
            return done("There are no records to check.")
        a, v = rows[0], d["doms"][dom]
        w = cs.WHAT[dom]
        shown = [r for r in rows if not d["plants_asked"] or r["plant"] in d["plants_asked"]] or rows
        a = shown[0]
        return done(f"{a['plant']} has the most unexplained {w}: {u(dom, a[dom]['unexplained'])}, {pc(a[dom]['unexplained_share'], 0)} of its {w}." if not d["plants_asked"] else f"{pc(a[dom]['unexplained_share'], 0)} of {w} at {a['plant']} {'have' if dom != 'downtime' else 'has'} no recorded reason: {u(dom, a[dom]['unexplained'])}.", [f"Over all plants looked at, {pc(v['unexplained_share'], 0)} of {w} {'have' if dom != 'downtime' else 'has'} no reason.", *(f"{r['reason']}: {u(dom, r['amount'])}." for r in v["reasons"] if not r["known"])], [f"{a[dom]['total']:,.0f} − {a[dom]['total'] - a[dom]['unexplained']:,.0f} with a reason = {a[dom]['unexplained']:,.0f}"], [f"{r['plant']}: {pc(r[dom]['unexplained_share'], 0)}." for r in rows if r is not a][:4],
                    {"key": "unknown", "label": cs.STATUS["unknown"], "why": "A missing reason proves nothing. It does not point to maintenance, operators, suppliers or managers."}, cs.NEXT[dom]["none"], {"columns": ["Plant", rc.DOMAINS[dom][1].capitalize(), "Without a reason", "Share"], "rows": [[r["plant"], f"{r[dom]['total']:,.0f}", f"{r[dom]['unexplained']:,.0f}", pc(r[dom]["unexplained_share"], 0)] for r in rows]})
    if k == "machines":
        ms = d["doms"]["downtime"]["detail"].get("machines") or []
        if not ms:
            return done("I can't say which machine: no stoppage with a machine number is on record.", missing=["Import stoppage records with a machine ID under Data."], next_="Download the Machine downtime template under Data and fill in the machine of every stop.")
        a = ms[0]
        x = next((i for i in items if i["kind"] in ("machine", "repeat") and i["subject"].get("machine_id") == a["machine_id"]), None)
        f1 = lambda v: "–" if v is None else f"{v:,.1f}"
        return done(f"{a['machine']} at {a['plant']} loses the most hours: {a['hours']:,.0f} in {a['stops']} stops, {pc(a['share'], 0)} of all recorded stoppage time{at}.", [*([f"Reason recorded most often: {a['repeat']['reason'].lower()} ({a['repeat']['times']} times)."] if a["repeat"] else []), *([f"It fails every {a['mtbf']:,.0f} {a['basis']} on average and takes {a['mttr']:.1f} hours to repair ({a['failures']} failures)."] if a["mtbf"] else []), f"{a['unexplained']:,.0f} of its hours have no recorded reason."], [f"{a['hours']:,.0f} h ÷ all recorded stoppage hours = {pc(a['share'])}"], [f"{m['machine']} ({m['plant']}): {m['hours']:,.0f} hours, {m['stops']} stops." for m in ms[1:4]], _level(x) or {"key": "confirmed", "label": cs.STATUS["confirmed"], "why": "Added up from the stoppage records. It shows where time is lost, not why."}, x["next"] if x else cs.NEXT["downtime"]["none"],
                    {"columns": ["Machine", "Plant", "Hours lost", "Stops", "Failures", "Hours between failures", "Hours to repair"], "rows": [[m["machine"], m["plant"], f1(m["hours"]), str(m["stops"]), str(m["failures"]), f1(m["mtbf"]), f1(m["mttr"])] for m in ms[:8]]}, ["Running hours of single machines are not on record, so a machine that runs more may also stop more."] if not a["hours_per_day"] else [])
    if k == "plant":
        s = d["score"]
        if not s["plant"]:
            return done("This plant has no records for this period.")
        low = [c for c in s["categories"] if c["lost"] >= 1][:3]
        me = [x for x in items if x["plant"] == s["plant"]]
        doms = {x["key"]: x for x in s["categories"]}
        if s["score"] is not None and s["average"] is not None and s["score"] >= s["average"]:
            head = f"{s['plant']} is not underperforming: it scores {s['score']:.1f}, against {s['average']:.1f} on average."
        else:
            head = f"{s['plant']} scores {s['score']:.1f} out of 100, rank {s['rank']} of {s['of']}. It loses most on {', '.join(c['label'].lower() for c in low[:-1]) + ' and ' + low[-1]['label'].lower() if len(low) > 1 else low[0]['label'].lower()}." if s["score"] is not None and low else f"{s['plant']} has no overall score for this period."
        seen, ev = set(), []
        for x in me:                                 # the strongest point on each subject, not five on one
            if x["domain"] not in seen:
                seen.add(x["domain"]); ev.append(f"{x['title']} ({x['status_label'].lower()}).")
        cross = next((x for x in me if x["kind"] == "cross"), None)
        if cross and f"{cross['title']} ({cross['status_label'].lower()})." not in ev:
            ev.append(f"{cross['title']} ({cross['status_label'].lower()}).")
        un = [f"{d['doms'][q]['label']}: {pc(d['doms'][q]['unexplained_share'], 0)} without a recorded reason." for q in d["doms"] if (d["doms"][q]["unexplained_share"] or 0) >= .3]
        comp = [x for q in d["doms"] for x in _compare(d, q)[:1]]
        return done(head, ev, [f"{c['label']}: score {c['score']:.1f}, costs {c['lost']:.1f} points" for c in low], [f"{rc.DOMAINS[q][0]}: {x.split(': ', 1)[1]}" for q, x in zip(d["doms"], comp)], _level(me[0]) if me else None, me[0]["next"] if me else None, {"columns": ["Category", "Score", "Points lost"], "rows": [[c["label"], f"{c['score']:.1f}", f"{c['lost']:.1f}"] for c in s["categories"]]}, un)
    dom = k
    v, w = d["doms"][dom], cs.WHAT[dom]
    known = [r for r in v["reasons"] if r["known"] and r["reason_id"]]
    mine = [x for x in items if x["domain"] == dom]
    if dom == "quality" and re.search(r"\bwhich products?\b", d["low"]):
        ps = d["products"]
        if not ps:
            return done("Rejects are not recorded per product.")
        a, hit = ps[0], next((x for x in mine if x["kind"] == "product"), None)
        return done(f"{a['product']} is rejected most{at}: {pc(a['rate'], 2)} of the units made.", [f"{n0(a['rejected'])} units were rejected.", *([f"Defects recorded most: {', '.join(r['reason'].lower() for r in known[:3])}."] if known else []), *([hit["title"] + "."] if hit else [])], [f"rejected ÷ made = {pc(a['rate'], 2)}"], _compare(d, dom), {"key": "confirmed", "label": cs.STATUS["confirmed"], "why": "Counted from production records. It does not show why."}, hit["next"] if hit else cs.NEXT[dom][""], {"columns": ["Product", "Rejected", "Units"], "rows": [[r["product"], pc(r["rate"], 2), n0(r["rejected"])] for r in ps]})
    if not v["total"]:
        return done(f"There is no {w} on record{at}.")
    gap = [f"{pc(v['unexplained_share'], 0)} of {w} {'has' if dom == 'downtime' else 'have'} no recorded reason ({u(dom, v['unexplained'])}). The answer covers only the rest."] if v["unexplained_share"] else []
    if not known:
        return done(f"The records do not say why{at}. {pc(v['unexplained_share'], 0)} of {w} {'has' if dom == 'downtime' else 'have'} no recorded reason.", [f"{u(dom, v['total'])}, {pc(v['share'], 2 if dom == 'quality' else 1)} of the total."] + [x["title"] + "." for x in mine if x["kind"] == "product"][:2], [], _compare(d, dom), {"key": "unknown", "label": cs.STATUS["unknown"], "why": "No reason is recorded. I will not guess one."}, "Import the detailed records under Data. There is a template for them.", None, gap)
    a = known[0]
    x = next((i for i in mine if i["kind"] == "reason" and (i["query"] or {}).get("reason_id") == a["reason_id"]), None)
    lead = {"downtime": f"Most stoppage time{at} with a recorded reason comes from", "delivery": f"The reason recorded most often for late orders{at} is", "quality": f"The defect recorded most{at} is"}[dom]
    more = next((i for i in mine if i["kind"] in ("repeat", "cross", "machine")), None)
    enough = v["explained"] / v["total"] >= .7
    lvl = _level(x) if x and len(d["plants_asked"]) == 1 else {"key": "strong" if enough else "possible", "label": cs.STATUS["strong" if enough else "possible"], "why": f"People on site recorded these reasons. {pc(v['explained'] / v['total'], 0)} of all {w} {'has' if dom == 'downtime' else 'have'} one."}
    return done(f"{lead} {a['reason'].lower()}: {u(dom, a['amount'])}, {pc(a['amount'] / v['total'], 0)} of all {w}.", [f"Next: {', '.join(r['reason'].lower() + ' (' + pc(r['amount'] / v['total'], 0) + ')' for r in known[1:4])}." if len(known) > 1 else "", f"{more['title']}." if more else "", *(more["text"][:1] if more else [])], [f"{a['amount']:,.0f} ÷ {v['total']:,.0f} = {pc(a['amount'] / v['total'])}"], _compare(d, dom), lvl, (more or x or {}).get("next") or cs.NEXT[dom][""],
                {"columns": ["Reason", rc.DOMAINS[dom][1].capitalize(), "Share", "Records"], "rows": [[r["reason"], f"{r['amount']:,.0f}", pc(r["share"], 0), f"{r['records']:,}" if r["records"] else "–"] for r in v["reasons"][:12]]}, gap + ([v["conflict"]] if v["conflict"] else []))


def n0(v) -> str:
    return f"{v:,.0f}"
