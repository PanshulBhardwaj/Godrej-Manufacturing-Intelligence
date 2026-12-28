"""Why is a category score what it is? Splits it into its measures, the raw records behind them, the products, and a like-for-like comparison.

It also says what the records cannot tell (for example the cause of a stoppage), so an explanation never goes further than the data."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from ..models import Plant
from . import analytics as an
from . import scoring as sc
from .analytics import ApiError

CATS = {"delivery": r"\bdeliver(y|ies)\b", "operational": r"\boperational\b|\bmachines? (score|performance)", "quality": r"\bquality\b", "production": r"\bproduction (score|performance)|\bproduction only\b", "cost": r"\bcost (efficiency|score|performance)", "capacity": r"\bcapacity (score|performance)|\bcapacity utili[sz]ation (score|only)"}
WHY = r"\bwhy\b|\bexplain|\breasons?\b|\bwhat (is |are )?(caus|driv|behind|respons|mak)|\bbreak ?down\b|\bhow is\b.{0,40}\b(calculated|worked out|built)"
SCORE = r"\bscores?\b|\bperformance\b|\befficiency\b|\bcategory\b|(?<![\d₹,.])\d{1,3}\.\d(?!\d|\s*(%|percent|per ?cent|lakh|crore|points|days))"
MOVE = r"\b(fall|fell|fallen|falling|drop\w*|declin\w*|ris(e|en|ing)|rose|increas\w*|decreas\w*|chang\w*|worsen\w*|improv\w*|went (up|down)|compared? (to|with)|last month|this month)\b"
NUM = r"(?<![\d₹,.])(\d{1,3}\.\d)(?!\d)"
MORE = r"^(or\b|(is|are|was|were) (it|this|that|they|these|the|rejects?|rejection|rejected|defect\w*|accepted|downtime|machine|maintenance|late|lead)\b|(which|what) (underlying |of the )?(\w+ )?(metrics?|measures?|factors?|figures?)\b)"
PLURAL = {"delivery": "late orders", "quality": "rejected units", "operational": "hours of downtime"}


def asked(low: str) -> list[str]:
    """The categories a question wants explained. A question about a change over time belongs to the trend engine."""
    if not re.search(WHY, low) or not re.search(SCORE, low) or re.search(MOVE, low):
        return []
    return [k for k, rx in CATS.items() if re.search(rx, low)]


def belongs(prev: str, part: str) -> bool:
    """'Why is quality 32.0? Are rejects driving it?' is one question."""
    return bool(asked(prev.lower()) and re.search(MORE, part.lower()))


def _pct(v, n=1):
    return "–" if v is None or pd.isna(v) else f"{v * 100:.{n}f}%"


def _val(m: dict) -> str:
    return _pct(m["value"], 2 if m["key"] == "acceptance_rate" else 1) if m["unit"] == "%" else f"{m['value']:.1f} days" if m["unit"] == "days" else f"{m['value']:.3f}"


def _scale(m: dict) -> str:
    v = lambda x: f"{x * 100:g}%" if m["unit"] == "%" else f"{x:g} days" if m["unit"] == "days" else f"{x:g}"
    return ", ".join(f"{v(x)} gives {s}" for x, s in zip(m["band"]["x"], m["band"]["score"]))


# measure: (events, out of, worse when higher?, product column title)
RATE = {"delivery": (lambda d: d.orders_completed - d.orders_on_time, "orders_completed", "Late orders", "orders"), "operational": (lambda d: d.downtime_hours, "scheduled_hours", "Downtime", "scheduled hours"),
        "quality": (lambda d: d.rejected_qty, "produced_qty", "Rejected", "units made")}


def _split(df: pd.DataFrame, plant_id: int, cat: str) -> dict | None:
    """By product and month, and the gap to the other plants split into product mix and the plant itself."""
    f, base, title, unit = RATE[cat]
    d = df.assign(ev=f(df), n=df[base]).dropna(subset=["ev", "n"])
    me, rest = d[d.plant_id == plant_id], d[d.plant_id != plant_id]
    if me.empty or me.n.sum() <= 0:
        return None
    a, b = (x.groupby("product_id")[["ev", "n"]].sum() for x in (me, rest))
    names = me.groupby("product_id")["product"].first()
    rows = [{"product": names[p], "rate": r.ev / r.n, "events": float(r.ev), "others": float(b.ev[p] / b.n[p]) if p in b.index and b.n[p] else None} for p, r in a.iterrows() if r.n > 0]
    mon = me.groupby(me.date.dt.strftime("%Y-%m"))[["ev", "n"]].sum()
    om = rest.groupby(rest.date.dt.strftime("%Y-%m"))[["ev", "n"]].sum()
    both = [m for m in mon.index if m in om.index and mon.n[m] and om.n[m]]
    out = {"title": title, "unit": unit, "rate": float(a.ev.sum() / a.n.sum()), "events": float(a.ev.sum()), "of": float(a.n.sum()), "rows": sorted(rows, key=lambda r: -r["rate"]), "months": [{"month": m, "rate": float(mon.ev[m] / mon.n[m])} for m in mon.index if mon.n[m]],
           "months_worse": sum(mon.ev[m] / mon.n[m] > om.ev[m] / om.n[m] for m in both), "months_compared": len(both), "others": float(b.ev.sum() / b.n.sum()) if len(b) and b.n.sum() else None}
    shared = [r for r in rows if r["others"] is not None]
    w = sum(a.n[p] for p in a.index if p in b.index)
    if shared and w:
        out["same_products"] = float(sum(a.n[p] * b.ev[p] / b.n[p] for p in a.index if p in b.index and b.n[p]) / w)      # what the others would have had on this plant's mix
        out["shared"] = float(w / a.n.sum())
    return out


def _category(df: pd.DataFrame, me: dict, cat: str) -> dict:
    c = me["categories"][cat]
    out = {"key": cat, "label": c["label"], "weight": c["weight"], "score": c["score"], "lost": None, "measures": [], "points": [], "unknown": [], "split": None, "missing": [m["label"] for m in c["missing"]]}
    if c["score"] is None:
        return {**out, "headline": f"{c['label']} has no score: the records do not hold what it needs, or your role does not include it."}
    tw = sum(m["weight_in_category"] for m in c["metrics"])
    for m in sorted(c["metrics"], key=lambda m: -(100 - m["score"]) * m["weight_in_category"]):
        out["measures"].append({"key": m["key"], "label": sc_name(m["key"]), "value": _val(m), "score": m["score"], "share": m["weight_in_category"] / tw, "lost": (100 - m["score"]) * m["weight_in_category"] / tw, "scale": _scale(m)})
    out["lost"] = c["weight_normalised"] * (100 - c["score"])
    top, d = out["measures"][0], df[df.plant_id == me["plant_id"]]
    head = f"{me['plant']}'s {c['label'].lower()} is {c['score']:.1f} out of 100"
    if len(out["measures"]) == 1:
        head += f", and it rests on one measure: {top['label']}, {top['value']}."
    elif top["lost"] < 1:
        head += ": every measure is at or near its best."
    else:
        second = out["measures"][1]
        head += f", mainly because of {top['label']} ({top['value']}): it costs {top['lost']:.0f} of the {100 - c['score']:.0f} points that are missing." + (f" {second['label'][0].upper() + second['label'][1:]} ({second['value']}) costs the other {second['lost']:.0f}." if second["lost"] >= 1 else "")
    pts = out["points"]
    s = out["split"] = _split(df, me["plant_id"], cat) if cat in RATE else None
    if cat == "delivery" and s:
        pts.append(f"{s['events']:,.0f} of {s['of']:,.0f} orders were late ({_pct(s['rate'])}).")
        out["unknown"].append("Why each order was late: the reason is not recorded.")
    elif cat == "quality" and s:
        pts.append(f"{s['events']:,.0f} of {s['of']:,.0f} units were rejected ({_pct(s['rate'], 2)}). Accepted units are simply the rest, so rejection rate and acceptance rate are one fact, not two causes.")
        pts.append("The volume made does not count here. Only the share that was rejected does.")
        out["unknown"].append("What was wrong with the units: records hold how many were rejected, not the kind of defect.")
    elif cat == "operational" and s:
        pts.append(f"Machine availability is the time machines ran out of the time planned. {s['events']:,.0f} of {s['of']:,.0f} hours were downtime ({_pct(s['rate'])}), so downtime and availability are the same fact.")
        if d.maintenance_downtime_hours.notna().all():
            m, down = float(d.maintenance_downtime_hours.sum()), s["events"]
            if down > 0:
                met = c["metrics"][0]
                without = float(np.interp(1 - (down - m) / s["of"], met["band"]["x"], met["band"]["score"]))
                pts.append(f"Maintenance is {m:,.0f} of those hours ({_pct(m / down)}). The other {down - m:,.0f} hours ({_pct(1 - m / down)}) are stoppages without a recorded reason. With no maintenance time at all, the score would be {without:.1f}.")
        else:
            out["unknown"].append("How much of the downtime was maintenance: it is not filled in for all records.")
        out["unknown"].append("What caused the other stoppages, such as breakdowns, changeovers or missing material: the reason is not recorded.")
    elif cat == "production":
        pts.append(f"{d.produced_qty.sum():,.0f} units were made against a plan of {d.planned_qty.sum():,.0f}.")
        out["unknown"].append("Why the plan was missed: the reason is not recorded.")
    elif cat == "cost":
        pts.append("The cost index compares the cost with the reference cost of the same products, so product mix does not distort it.")
    elif cat == "capacity":
        pts.append("Both too little and too much use lose points. 70% to 90% is the healthy range.")
    if s:
        n = 2 if cat == "quality" else 1
        if s.get("same_products") is not None:
            r, o = s["rate"], s["same_products"]
            pts.append(f"On the same products, the other plants together have {_pct(o, n)}. " + (f"The plant is {r / o:.1f} times that, so the products it makes do not explain the gap." if o > 0 and r / o >= 1.1 else "That is about the same or worse, so much of the result comes from the products it makes." if o > 0 else ""))
        if s["months_compared"] >= 3:
            k, t = s["months_worse"], s["months_compared"]
            lo, hi = min(x["rate"] for x in s["months"]), max(x["rate"] for x in s["months"])
            pts.append(f"It was worse than the other plants in {k} of {t} months, between {_pct(lo, n)} and {_pct(hi, n)}. " + ("So this is a lasting problem, not one bad month." if k >= .8 * t else "So it comes and goes."))
        if len(s["rows"]) > 1:
            a, z = s["rows"][0], s["rows"][-1]
            pts.append(f"{a['product']} is worst ({_pct(a['rate'], n)}), {z['product']} best ({_pct(z['rate'], n)})." + (" The products are close together, so look at the plant, not at one product." if z["rate"] > 0 and a["rate"] / z["rate"] < 1.3 else ""))
    pts.append("Scale: " + "; ".join(f"{m['label']}: {m['scale']}" for m in out["measures"]) + ". These limits are the app's own assumptions, not a company standard.")
    return {**out, "headline": head}


def _with_records(db: Session, f: an.Filters, plant_id: int, c: dict) -> dict:
    """Once detailed records are loaded, the explanation names the recorded reasons and says how much is still unknown. The score stays as it is."""
    from . import rootcause as rc
    from .access import COLUMNS, DATA
    dom = {"operational": "downtime", "delivery": "delivery", "quality": "quality"}.get(c["key"])
    if not dom or c["score"] is None:
        return c
    g = rc.F(dataset_id=f.dataset_id, plant_ids=(plant_id,), product_id=f.product_id, date_from=f.date_from, date_to=f.date_to, scope=f.scope, data=frozenset(k for k in DATA if not set(COLUMNS.get(k, ())) & set(f.hide)))
    e = rc.load(db, dom, g)
    if not g.may(dom) or not len(e) or f.category_id or f.upload_id:
        return c
    x = rc.explained(rc.production(db, g)[0], e, dom, False)
    rows = [r for r in rc.by_reason(e, x) if r["known"] and r["reason_id"]][:3]
    c["points"] = [p.replace("are stoppages without a recorded reason.", "are other stoppages.") for p in c["points"]]      # that sentence was true only while nobody recorded reasons
    if rows:
        c["points"].insert(1, f"Reasons on record: {', '.join(r['reason'].lower() + ' (' + _pct(r['amount'] / x['total'], 0) + ')' for r in rows)}. They cover {_pct(x['explained'] / x['total'], 0)} of all {PLURAL[c['key']]}.")
    c["unknown"] = [f"Why the other {_pct(x['unexplained_share'], 0)} happened: no reason is recorded."] if x["unexplained_share"] and x["unexplained_share"] > .005 else []
    return c


def sc_name(k: str) -> str:
    from .provenance import SHORT
    return SHORT[k]


def explain(db: Session, f: an.Filters, plant_id: int | None, cats: list[str], numbers: list[float] = ()) -> dict:
    """Same data, dates, weights and scales as Compare plants with the same filters."""
    df, ds = an.load_frame(db, an.Filters(**{**f.__dict__, "plant_ids": []}))
    cur = an.slice_dates(df, f.date_from, f.date_to)
    if cur.empty:
        return {"plant": None, "why": "There are no records for this selection.", "categories": []}
    ranked = sc.rank_plants(an._plant_kpis(cur, sc.reference_costs(df)), an.get_weights(db), an.get_min_coverage(db))
    shown = lambda r, c: r["categories"][c]["score"]
    guessed = False
    if plant_id is None and numbers:                      # "why is delivery only 24.8?": the plant that shows this number
        hit = [r for r in ranked if any(shown(r, c) is not None and round(shown(r, c), 1) == n for c in cats for n in numbers)]
        if len(hit) == 1:
            plant_id, guessed = hit[0]["plant_id"], True
    me = next((r for r in ranked if r["plant_id"] == plant_id), None)
    if not me:
        if plant_id is not None and not db.get(Plant, plant_id):
            raise ApiError(404, "plant_not_found", f"Plant {plant_id} does not exist.")
        return {"plant": None, "why": "Which plant do you mean? No single plant shows that score for this period." if plant_id is None else "This plant has no records for this selection.", "categories": [], "plants": [r["plant"] for r in ranked]}
    cards = [_with_records(db, f, me["plant_id"], _category(cur, me, c)) for c in cats]
    return an._clean({"plant": me["plant"], "plant_id": me["plant_id"], "guessed": guessed, "rank": me["rank"], "of": sum(1 for r in ranked if r["rank"]), "score": me["overall_score"], "coverage": me["coverage"], "from": cur.date.min().date().isoformat(), "to": cur.date.max().date().isoformat(), "records": int((cur.plant_id == me["plant_id"]).sum()),
                      "data_type": ds.data_type, "categories": cards})


# ---------------- Ask ----------------
def topic(db, e, r) -> dict:
    from datetime import date
    x, q = e.get("access"), e["asked"]
    f = an.Filters(dataset_id=e["dataset_id"], scope=x.plants if x else None, hide=x.hide if x else (), date_from=date.fromisoformat(e["start"]) if e.get("start") else None, date_to=date.fromisoformat(e["end"]) if e.get("end") else None)
    nums = [float(n) for n in re.findall(NUM, q)]
    return {**explain(db, f, (e.get("plant_ids") or [None])[0], e["cats"], nums), "numbers": nums}


def say(e: dict, d: dict) -> dict:
    if not d["plant"]:
        return {"headline": d["why"], "points": [], "suggestions": [f"Why is the {sc.CATEGORY_LABELS[(e.get('cats') or ['delivery'])[0]].lower()} score of {p} what it is?" for p in d.get("plants", [])[:4]]}
    cs = d["categories"]
    pts = [p for c in cs for p in ([c["headline"]] if len(cs) > 1 else []) + c["points"]]
    if d["guessed"]:
        pts.insert(0, f"You did not name a plant. {d['plant']} is the only one with this score.")
    said = [n for n in d.get("numbers", []) if not any(c["score"] is not None and round(c["score"], 1) == n for c in cs)]
    miss = [u for c in cs for u in c["unknown"]] + ([f"You mentioned {said[0]:g}. For {d['from']} to {d['to']} the score is {cs[0]['score']:.1f}; another period or filter gives another score."] if said and cs[0]["score"] is not None else [])
    rows = [[m["label"][0].upper() + m["label"][1:], m["value"], f"{m['score']:.1f}", f"{m['lost']:.1f}"] for c in cs for m in c["measures"]]
    if len(cs) == 1 and cs[0]["split"] and len(cs[0]["split"]["rows"]) > 1:
        s, n = cs[0]["split"], 2 if cs[0]["key"] == "quality" else 1
        table = {"columns": ["Product", s["title"], "Other plants, same product"], "rows": [[r["product"], _pct(r["rate"], n), _pct(r["others"], n)] for r in s["rows"]]}
    else:
        table = {"columns": ["Measure", "Value", "Score", "Points lost in its category"], "rows": rows} if rows else None
    head = cs[0]["headline"] if len(cs) == 1 else f"{d['plant']}: {', '.join(c['label'].lower() + ' ' + (format(c['score'], '.1f') if c['score'] is not None else 'not scored') for c in cs)}."
    return {"headline": head, "points": pts, "table": table, "missing": miss, "period": {"from": d["from"], "to": d["to"]}, "link": {"to": f"/plants/{d['plant_id']}", "label": f"Open {d['plant']}"}}
