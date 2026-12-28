"""Questions about demand, stock, suppliers and sustainability. Used only when that data is loaded; otherwise the question is still refused honestly.

Each topic is one engine call plus a plain summary. The same rows become the facts an AI model may refer to.
"""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import exists, select

from ..models import EnvironmentRecord, PurchaseRecord, SalesRecord, StockRecord, WorkforceRecord
from . import assistant as A
from . import askcauses, askplan, demand, green, manpower, whyscore
from .allocation import inr
from .toolbox import TOOLS, Fact, Tool

PEOPLE = r"manpower|workforce|\bovertime|\bpayroll|\bheadcount|\bpermanent\b|\bcontract(ual|ors?)?\b.{0,20}\b(labou?r|staff|worker|employee|expenditure|cost|spend)|\b(labou?r|staff|worker|employee)s?\b.{0,20}\bcontract|\bstaff (cost|expen|spend)|\bemployees?\b|\bworkers?\b|\blabou?r (expen|hours)|\bproductivity\b|\bstate\b.{0,30}\b(labou?r|wage)|\blabou?r\b.{0,30}\bstate"
ASKS = {"manpower": PEOPLE, "stock": r"inventor|\bstocks?\b|stock ?out|\brun(s|ning)? out\b|\breorder|\brestock", "suppliers": r"supplier|procure|vendor|purchas",
        "sustainability": r"carbon|emission|\bwater\b|\bco2\b|sustainab|renewable|\bgreen(er|est)?\b|\bfootprint", "demand": r"forecast|\bdemand\b|\bseason"}
MODEL = {"manpower": WorkforceRecord, "stock": StockRecord, "suppliers": PurchaseRecord, "sustainability": EnvironmentRecord, "demand": SalesRecord}
n0 = lambda v: "–" if v is None else f"{v:,.0f}"
pc = lambda v, n=0: "–" if v is None else f"{v * 100:.{n}f}%"


def find(db, ds_id: int, low: str) -> str | None:
    """The topic of a question, if its data is loaded for this dataset."""
    if own := askplan.find(db, ds_id, low):
        return own
    k = next((k for k, rx in ASKS.items() if re.search(rx, low)), None)
    return k if k and db.scalar(select(exists().where(MODEL[k].dataset_id == ds_id))) else None


def _scope(e):
    a = e.get("access")
    return a.plants if a else None


def _of(e, rows, key="product"):
    """Only the product named in the question, when there is one."""
    x = [r for r in rows if r.get(key) == e.get("product")] if e.get("product") else []
    return x or rows


# ---------------- answers ----------------
def demand_say(e, d):
    ok = [p for p in _of(e, d["products"]) if p["enough"]]
    if not ok:
        return {"headline": "There is not enough sales history to forecast this.", "points": [_of(e, d["products"])[0]["why"]] if d["products"] else [d["why"]]}
    ch = lambda p: p["next_total"] / p["past_total"] - 1 if p["past_total"] else None
    word = lambda c: "about the same as" if c is None or abs(c) < 0.01 else f"{abs(c) * 100:.0f}% {'more' if c > 0 else 'less'} than"
    if len(ok) == 1:
        p = ok[0]
        head = f"{p['product']} is forecast to sell {n0(p['next_total'])} units in the next {d['horizon_weeks']} weeks, {word(ch(p))} in the last {d['horizon_weeks']}."
    else:
        a, b = sum(p["next_total"] for p in ok), sum(p["past_total"] for p in ok)
        head = f"Demand for the next {d['horizon_weeks']} weeks is forecast at {n0(a)} units, {word(a / b - 1 if b else None)} in the last {d['horizon_weeks']}."
    pts = [f"{p['product']}: {p['method'].lower()} worked best. In tests on past weeks it missed by {pc(p['error'])} on average" + (f", against {pc(p['error_last_week'])} for simply repeating last week." if p["error_last_week"] else ".") for p in ok[:3]]
    return {"headline": head, "points": pts, "table": {"columns": ["Product", "Next 13 weeks", "Last 13 weeks", "Average miss", "Reliability"], "rows": [[p["product"], n0(p["next_total"]), n0(p["past_total"]), pc(p["error"]), p["reliability"]] for p in ok]},
            "assumptions": d["notes"][:2], "missing": [f"{p['product']}: {p['why']}" for p in d["products"] if not p["enough"]], "link": {"to": "/demand", "label": "Open Inventory forecast"}}


def stock_say(e, d):
    its = _of(e, d["items"], "item")
    known = [i for i in its if i["status"] != "unknown"]
    money = lambda v: inr(v) if v is not None else "–"
    see = e.get("access") is None or "cost" in e["access"].data
    urgent, order, over = ([i for i in known if i["status"] == s] for s in ("urgent", "order", "excess"))
    day = lambda s: demand.an_day(date.fromisoformat(s)) if s else "–"
    if not known:
        return {"headline": "Stock cover cannot be worked out for this yet.", "points": [i["why"] for i in its[:3]]}
    if e.get("product") and len(known) == 1:
        i = known[0]
        head = f"There were {n0(i['units'])} units of {i['item']} on {day(i['counted'])}, enough for {i['days_cover']:.0f} days from then. Making more takes {i['lead_days']:.0f} days."
    elif d["count_state"] == "stale" and urgent:
        head = f"Stock today is not known: the last count was on {day(d['counted'])}, {d['count_age_days']} days ago. From that count, {_names([i['item'] for i in urgent])} would have run out before new stock could arrive."
    elif d["count_state"] == "stale":
        head = f"Stock today is not known: the last count was on {day(d['counted'])}, {d['count_age_days']} days ago. At that time nothing was about to run out."
    elif urgent:
        head = f"{_names([i['item'] for i in urgent])} {'is' if len(urgent) == 1 else 'are'} likely to run out before new stock can arrive."
    else:
        head = "Nothing is likely to run out before new stock can arrive." + (f" {len(order)} {'item has' if len(order) == 1 else 'items have'} reached the level to order again." if order else "")
    pts = [f"{i['item']}: enough for {i['days_cover']:.0f} days from the count, so until about {day(i['runs_out'])}. " + (f"{n0(i['on_order'])} are on order, due {day(i['next_delivery'])}. " if i.get("on_order") else "") + (f"Order or make about {n0(i['order_now'])} units." if i["order_now"] else "") for i in (urgent + order)[:4]]
    pts += [f"{i['item']}: {n0(i['excess_units'])} units more than 90 days of use" + (f", worth {money(i['excess_value'])}." if see and i.get("excess_value") else ".") for i in over[:3]]
    lab = {"urgent": "Will run out", "order": "Order now", "excess": "Too much", "ok": "Fine", "unknown": "Not known"}
    return {"headline": head, "points": pts, "table": {"columns": ["Item", "In stock", "Days of stock at the count", "Days to restock", "Status"], "rows": [[i["item"], n0(i["units"]), n0(i.get("days_cover")), n0(i.get("lead_days")), lab.get(i["status"], i["status"])] for i in its]},
            "assumptions": d["notes"][:3], "link": {"to": "/demand", "label": "Open Inventory forecast"}}


def suppliers_say(e, d):
    s = [x for x in d["suppliers"] if not x["few"]]
    if not s:
        return {"headline": "There are too few orders to judge the suppliers.", "points": []}
    rel = sorted((x for x in s if x["on_time"] is not None), key=lambda x: (-x["on_time"], x["rejects"] or 0))
    if not rel:
        return {"headline": "Delivery dates are not recorded, so suppliers cannot be compared on reliability.", "points": []}
    a, z = rel[0], rel[-1]
    head = f"{a['supplier']} is the most reliable supplier: {pc(a['on_time'])} on time." + (f" {z['supplier']} is the least: {pc(z['on_time'])}." if z is not a else "")
    pts = [f"{o['title']}: about {inr(o['saving_year'])} a year. {o['why']}" for o in d["opportunities"][:3]] + [f"{m['material']}: price up {pc(m['price_change'])} in three months." for m in d["materials"] if (m["price_change"] or 0) > 0.03][:3]
    return {"headline": head, "points": pts, "table": {"columns": ["Supplier", "On time", "Rejected", "Days to deliver", "Spend"], "rows": [[x["supplier"], pc(x["on_time"]), pc(x["rejects"], 1), n0(x["lead_days"]), inr(x["spend"])] for x in d["suppliers"]]},
            "assumptions": [o["assumption"] for o in d["opportunities"][:1]] + d["notes"], "link": {"to": "/demand", "label": "Open Inventory forecast"}}


def green_say(e, d):
    if not d["enough"]:
        return {"headline": "Sustainability cannot be calculated yet.", "points": [d["why"]]}
    q, M = e.get("asked", ""), d["measures"]
    k = "water_recycled" if "recycl" in q and "water" in q else "water" if "water" in q else "renewable" if "renewable" in q else "co2"
    m, ps = M[k], [p for p in d["plants"] if p[k] is not None]
    v = lambda x: "–" if x is None else f"{x:,.{m['digits']}f} {m['unit']}"
    if not ps:
        return {"headline": f"{m['label']} is not known: the readings it needs are not loaded.", "points": d["missing"]}
    ps.sort(key=lambda p: -p[k] * m["better"])
    head = f"{m['label']} is {v(d['rates'][k])} across {len(ps)} plants." + (f" {ps[0]['plant']} is best at {v(ps[0][k])}, {ps[-1]['plant']} worst at {v(ps[-1][k])}." if len(ps) > 1 else "")
    pts = ([f"In total, {d['total']['co2_kg'] / 1000:,.0f} tonnes of CO₂ from {d['from']} to {d['to']}."] if k == "co2" and d["total"]["co2_kg"] else []) + [f"{u['title']}. {u['text']}" for u in d["unusual"][:3]] + [f"{o['title']}: {o['saves']}" + (f", {o['co2_kg'] / 1000:,.0f} t CO₂." if o["co2_kg"] else ".") for o in d["openings"] if o["key"].startswith("water" if k.startswith("water") else "energy")][:2]
    cols = [c for c in ("co2", "energy", "water", "waste", "renewable") if any(p[c] is not None for p in d["plants"])]
    f = lambda c, x: "–" if x is None else f"{x:,.{M[c]['digits']}f}"
    return {"headline": head, "points": pts, "table": {"columns": ["Plant", *(f"{M[c]['label']} ({M[c]['unit']})" for c in cols)], "rows": [[p["plant"], *(f(c, p[c]) for c in cols)] for p in d["plants"]]}, "assumptions": d["notes"], "missing": d["missing"], "link": {"to": "/sustainability", "label": "Open Sustainability"}}


def people_say(e, d):
    """Manpower questions: which cut (state, plant, department, permanent and contract), which measure, a reason, a change, or a what-if."""
    if not d["enough"]:
        return {"headline": "Manpower cost cannot be shown.", "points": [d["why"]]}
    q, a, link = e.get("asked", ""), d, {"to": "/manpower", "label": "Open Manpower"}
    has = lambda rx: re.search(rx, q) is not None
    t, mon = a["total"], lambda m: demand.an_day(date.fromisoformat(m + "-01"))[2:]
    one = a["from"] == a["to"]
    span, ru = mon(a["from"]) if one else f"{mon(a['from'])} to {mon(a['to'])}", lambda v, n=2: "–" if v is None else f"₹{v:,.{n}f}"
    done = lambda h, pts=(), cols=(), rows=(), **k: {"headline": h, "points": [p for p in pts if p], "table": {"columns": list(cols), "rows": [list(r) for r in rows]} if rows else None, "assumptions": a["notes"][:3], "missing": [*a.get("said", []), *a["missing"]], "link": link, **k}
    ps = [p for p in a["plants"] if not e.get("plant_ids") or p["plant_id"] in e["plant_ids"]] or a["plants"]
    if a.get("what_if"):
        w, pct = a["what_if"], a["what_if"]["pct"]
        if not w["known"]:
            return done("Overtime is not recorded separately, so this cannot be worked out.")
        net = f"If the same hours still have to be worked at normal pay, the real {'saving' if pct < 0 else 'extra cost'} is about {inr(abs(w['net']))} a year." if w.get("net") is not None else "Hours are not recorded for all of it, so the effect of moving the work to normal hours is not known."
        return done(f"{'Cutting' if pct < 0 else 'Raising'} overtime cost by {abs(pct) * 100:g}% would change manpower cost by {'-' if pct < 0 else '+'}{inr(abs(w['change']))} a year.", [net, f"Overtime is about {inr(w['overtime_year'])} a year, {pc(w['overtime_year'] / w['total_year'], 1)} of manpower cost."], ["Case", "Change a year"], [["Overtime hours are no longer needed", inr(w["change"])], *([["The same work moves to normal hours", inr(w["net"])]] if w.get("net") is not None else [])], basis="scenario")
    if has(r"\bwhy\b|reason|cause|driv") and a.get("why_change"):
        w, who = a["why_change"], ps[0]["plant"] if len(ps) == 1 and e.get("plant_ids") else "all plants together"
        lab = {c["key"]: c["label"] for c in a["categories"]}
        up = lambda v: f"{'+' if v >= 0 else '-'}{inr(abs(v))} a month"
        up_ = "rose" if w["total"] >= 0 else "fell"
        pts = [f"Output changed by {w['units'] * 100:+.1f}% and cost per unit by {w['per_unit'] * 100:+.1f}%." if w["units"] is not None and w["per_unit"] is not None else None, f"More or fewer people: {up(w['from_people'])}. Cost per person: {up(w['from_rate'])}." if w.get("from_people") is not None else None, f"Overtime went from {pc(w['was']['overtime_share'], 1)} to {pc(w['is']['overtime_share'], 1)} of cost." if w["overtime_share"] is not None else None, "The records show where the change is, not the decision behind it."]
        return done(f"Manpower cost at {who} {up_} {abs(w['total']) * 100:.1f}% in the last {w['months']} months" + (f", mostly {w['groups'][0]['department'].lower()} ({w['groups'][0]['category'].lower()} staff)." if w["groups"] else "."), pts, ["Where", "Change"], [[f"{g['department']}, {g['category'].lower()}", up(g["monthly"])] for g in w["groups"]] + [[lab.get(x["key"], x["key"]), up(x["monthly"])] for x in w["parts"][:5]])
    if has(r"contract|permanent"):
        rows = [[p["plant"], inr(p["permanent"]), inr(p["contract"]), pc(p["contract_share"])] for p in ps]
        return done(f"Permanent staff cost {inr(t['permanent'])} and contract labour {inr(t['contract'])}, {pc(t['contract_share'])} of the total ({span})." if len(ps) > 1 else f"{ps[0]['plant']}: permanent {inr(ps[0]['permanent'])}, contract {inr(ps[0]['contract'])} ({span}).", [], ["Plant", "Permanent", "Contract", "Contract share"], rows)
    if has(r"overtime"):
        s = sorted((p for p in ps if p["overtime_share"] is not None), key=lambda p: -p["overtime_share"])
        if not s:
            return done("Overtime is not recorded separately in this data.")
        inc = [f"{p['plant']}: up {p['change']['overtime_share'] * 100:.1f} points in the last {p['change']['months']} months." for p in s if p["change"] and (p["change"]["overtime_share"] or 0) >= 0.01]
        h = f"{s[0]['plant']} relies most on overtime: {pc(s[0]['overtime_share'], 1)} of what its own staff cost ({span})." if len(s) > 1 else f"Overtime is {pc(s[0]['overtime_share'], 1)} of what {s[0]['plant']}'s own staff cost ({span})."
        if has(r"increas|rising|\brise|grow|trend|going up|falling|decreas"):
            ch = a["change"] if len(s) > 1 else s[0]["change"]
            v, hot = (ch or {}).get("overtime_share"), [p["plant"] for p in s if p["change"] and (p["change"]["overtime_share"] or 0) >= 0.01]
            h = "Two comparable periods are needed to say whether overtime is rising." if v is None else f"{'Yes, overtime is rising' if v >= 0.003 else 'No, overtime is falling' if v <= -0.003 else 'Overtime is about steady'}: {v * 100:+.1f} points in the last {ch['months']} months, compared with the {ch['months']} before." + (f" The rise is at {_names(hot)}." if hot and len(s) > 1 else "")
        return done(h, [*(inc or ["Overtime is not rising clearly at any of these plants."]), "Contractor overtime is inside the contractor's invoice and not known."], ["Plant", "Overtime cost", "Share of cost", "Share of hours"], [[p["plant"], inr(p["overtime"]), pc(p["overtime_share"], 1), pc(p["overtime_hours_share"], 1)] for p in s])
    if has(r"productiv|output per|efficien|improv"):
        k = "output_per_person"
        w, short = [p for p in ps if p["change"] and p["change"][k] is not None], not has(r"productiv") and has(r"cost")
        if not w:
            return done("Productivity needs manpower and production records for the same months, and at least two months to compare.")
        w.sort(key=lambda p: -p["change"][k]); up = [p for p in w if p["change"][k] >= 0.01]; n = w[0]["change"]["months"]
        return done((f"{_names([p['plant'] for p in up])} improved: output per person rose in the last {n} months compared with the {n} before." if up else f"No plant clearly improved its output per person in the last {n} months."), ["Output per person also rises when a plant makes more of an easy product or has a busy season, so it is not only effort."], ["Plant", "Units per person a month", f"Change, last {n} months", "Change in cost per unit"], [[p["plant"], n0(p["units_per_person"]), f"{p['change'][k] * 100:+.1f}%", f"{p['change']['per_unit'] * 100:+.1f}%" if p["change"]["per_unit"] is not None else "–"] for p in w])
    if has(r"trend|over time|month by month|monthly|histor|each month") and not one:
        m, src = (ps[0]["monthly"], ps[0]["plant"]) if len(ps) == 1 and len(a["plants"]) > 1 else (a["monthly"], "all plants shown")
        d0 = m[-1]["total"] / m[0]["total"] - 1
        return done(f"Manpower cost went from {inr(m[0]['total'])} in {mon(m[0]['month'])} to {inr(m[-1]['total'])} in {mon(m[-1]['month'])}, {d0 * 100:+.1f}% ({src}).", [], ["Month", "Manpower cost", "Cost per unit", "Overtime share"], [[mon(x["month"]), inr(x["total"]), ru(x["per_unit"]), pc(x["overtime_share"], 1)] for x in m])
    if has(r"how many|number of|headcount") and t["people"] is not None:
        return done(f"About {n0(sum(p['people'] or 0 for p in ps))} people on average, permanent and contract together ({span}).", [], ["Plant", "People", "Output per person a month"], [[p["plant"], n0(p["people"]), n0(p["units_per_person"])] for p in sorted(ps, key=lambda p: -(p["people"] or 0))])
    if has(r"department|function"):
        rows = [[x["department"], inr(x["total"]), pc(x["total"] / t["total"]), n0(x["people"])] for x in a["departments"]]
        return done(f"{a['departments'][0]['department']} costs most: {inr(a['departments'][0]['total'])}, {pc(a['departments'][0]['total'] / t['total'])} of manpower cost ({span}).", [], ["Department", "Manpower cost", "Share", "People"], rows)
    low = has(r"\b(low|lowest|least|cheapest|smallest|best)\b")
    if has(r"\bstates?\b|region"):
        unit = has(r"per unit|per piece")
        s = sorted((x for x in a["states"] if not unit or x["per_unit"] is not None), key=lambda x: (x["per_unit"] if unit else x["total"]) * (1 if low else -1))
        return done(f"{s[0]['state']} has the {'lowest' if low else 'highest'} manpower {'cost per unit: ' + ru(s[0]['per_unit']) if unit else 'cost: ' + inr(s[0]['total'])} ({span}).", ["A state with a larger plant costs more. Compare cost per unit too, and remember that plants make different products."], ["State", "Plants", "Manpower cost", "People", "Cost per unit"], [[x["state"], str(x["plants"]), inr(x["total"]), n0(x["people"]), ru(x["per_unit"])] for x in s])
    if has(r"per (unit|piece)|unit cost|cheapest"):
        s = sorted((p for p in ps if p["per_unit"] is not None), key=lambda p: p["per_unit"] * (1 if low or not has(r"high|most|worst") else -1))
        if not s:
            return done("Cost per unit needs production records for the same months.")
        f = sorted((p for p in s if p["like_for_like"]), key=lambda p: p["like_for_like"])
        return done(f"{s[0]['plant']} has the {'lowest' if low or not has(r'high|most|worst') else 'highest'} manpower cost per unit: {ru(s[0]['per_unit'])} ({span})." if len(s) > 1 else f"Manpower cost at {s[0]['plant']} is {ru(s[0]['per_unit'])} a unit ({span}).", [f"For the same products, {f[0]['plant']} is the most efficient and {f[-1]['plant']} the least. That comparison is the fairer one, because plants make different products." if len(f) > 1 else None], ["Plant", "Cost per unit", "Same products, 1.00 = average", "Manpower cost"], [[p["plant"], ru(p["per_unit"]), f"{p['like_for_like']:.2f}" if p["like_for_like"] else "–", inr(p["total"])] for p in s])
    s = sorted(ps, key=lambda p: p["total"] * (1 if low else -1))
    h = f"{s[0]['plant']} has the {'lowest' if low else 'highest'} manpower cost: {inr(s[0]['total'])} ({span})." if len(s) > 1 and has(r"which|highest|lowest|most|least|compare|rank") else f"Manpower cost {inr(sum(p['total'] for p in s))} ({span})" + ("." if one else f", about {inr(sum(p['total'] for p in s) / t['months'])} a month.")
    return done(h, [a["reconcile"]["text"] if a.get("reconcile") else None], ["Plant", "State", "Manpower cost", "People", "Cost per person a month"], [[p["plant"], p["state"], inr(p["total"]), n0(p["people"]), ru(p["per_person_month"], 0)] for p in s])


def _people(db, e, r):
    q, x = e.get("asked", ""), e.get("access")
    ids = e.get("plant_ids") if re.search(r"\bwhy\b|reason|cause|driv", q) and len(e.get("plant_ids") or []) == 1 else None
    said, kw = [], {}
    rows = manpower.load(db, e["dataset_id"], scope=_scope(e))
    for col, arg in (("state", "states"), ("department", "departments_")):
        hit = [v for v in rows[col].unique() if re.search(rf"\b{re.escape(v.lower())}\b", q)]
        if hit and not (col == "department" and hit == ["Production"] and re.search(r"production (hour|cost|unit|volume)|(per|to|than|of) production", q)):
            kw[arg] = hit; said.append(f"Covers only {_names(hit)}.")
    if e.get("start"):
        kw |= {"start": date.fromisoformat(e["start"]), "end": date.fromisoformat(e["end"])}
    if e.get("product"):
        said.append(f"Manpower is recorded per plant and department, not per product, so this is not limited to {e['product']}.")
    o = {**manpower.overview(db, e["dataset_id"], scope=_scope(e), detailed=x is None or "payroll" in x.data, profit=x is None or "profit" in x.data, plants=ids, **kw), "said": said}
    m = re.search(r"(\d+(?:\.\d+)?) ?(?:%|percent|per cent)", q)
    if o["enough"] and m and "overtime" in q:
        up = re.search(r"increas|ris|rose|grow|higher|\bup\b|more", q)
        pct = min(100.0, float(m[1])) / 100 * (1 if up else -1)
        o["what_if"] = {**manpower.without_overtime(db, e["dataset_id"], pct, _scope(e), e.get("plant_ids")), "pct": pct}
    return o


def _names(x: list[str]) -> str:
    return x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1]


RUN = {**askplan.RUN, "root_cause": (askcauses.topic, askcauses.say, "root_cause", "Root cause intelligence", "Adding up reasons and grading the evidence", "Stoppage, order and inspection records", "Why machines stop, orders are late and units are rejected: recorded reasons, unexplained share, repeated failures, links, cost and what to investigate first."),
       "score_why": (whyscore.topic, whyscore.say, "explain_score", "Score explanation", "Splitting the score into its measures and records", "Production records", "Why one plant's delivery, quality, operational, production, cost or capacity score is what it is."),
       "manpower": (_people, people_say, "manpower", "Manpower intelligence", "Adding up manpower cost", "Manpower records", "Employer manpower cost per state, plant and department, permanent and contract, overtime, productivity."),
       "demand": (lambda db, e, r: demand.demand(db, e["dataset_id"]), demand_say, "demand_forecast", "Demand forecasting", "Testing forecasts on past weeks", "Sales records", "Forecast units for the next 13 weeks per product, with the tested error."),
       "stock": (lambda db, e, r: demand.stock(db, e["dataset_id"]), stock_say, "stock_cover", "Inventory intelligence", "Working out how long stock lasts", "Stock counts", "Days of stock left, what to order and what is in excess, per product and raw material."),
       "suppliers": (lambda db, e, r: demand.suppliers(db, e["dataset_id"]), suppliers_say, "supplier_comparison", "Procurement intelligence", "Comparing suppliers", "Purchase records", "Delivery, rejects and real price per supplier, and possible savings."),
       "sustainability": (lambda db, e, r: green.overview(db, e["dataset_id"], _scope(e)), green_say, "sustainability", "Sustainability intelligence", "Adding up energy, CO₂, water and waste", "Energy, water and waste readings", "Energy, CO₂, water and waste per unit for every plant, and unusual changes.")}


def facts(say):
    def f(d):
        x = say({}, d)
        t = x.get("table") or {"columns": [], "rows": []}
        return [Fact(f"{r[0]}: {c.lower()}", str(v), (r[0],)) for r in t["rows"] for c, v in zip(t["columns"][1:], r[1:]) if v != "–"][:60]
    return f


def compose(e: dict, r: dict) -> dict:
    return {"points": [], "table": None, "link": None, "missing": [], **RUN[e["intent"]][1](e, r["topic"])}


for _k, (_fn, _say, _tool, _agent, _label, _src, _use) in RUN.items():
    A.PLANS[_k] = [A.Task("topic", _agent, _label, _fn, sources=(_src,), tool=_tool)]
    TOOLS[_tool] = Tool(_tool, _agent, _label, _use, _fn, facts(_say), sources=(_src,))
