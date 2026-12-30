"""The simple view: the same figures as everywhere else, said in one short sentence.

Nothing is worked out differently here. Lights use the plant score and the limits the detailed pages use for their colours
(75 and above is good, below 55 needs help), with three additions, so that a light never contradicts the words beside it:
a plant needs help when two or more of its areas do; it is never green while one area needs help; and cost is only called
a problem when the plant really spends more than normal.
Sentences exist in English and Hindi. No language model writes them.
"""
from __future__ import annotations

import re

from datetime import date

from sqlalchemy.orm import Session

from . import analytics as an
from . import causes, demand, green, investigate, manpower, profit
from . import reasons as rs
from . import rootcause as rc
from .analytics import ApiError

GOOD, HELP = 75, 55
AREAS = {"delivery": "delivery", "quality": "quality", "machines": "operational", "cost": "cost", "output": "production"}      # our word -> score category
DOMAIN = {"delivery": "delivery", "quality": "quality", "machines": "downtime"}

SAY = {
    "delivery": ("{n} of every 100 orders are late", "हर 100 में से {n} ऑर्डर देर से पहुँचते हैं"),
    "quality": ("{n} of every 1,000 units are rejected", "हर 1,000 में से {n} नग रिजेक्ट होते हैं"),
    "machines": ("Machines stand still {n} of every 100 hours", "हर 100 घंटे में मशीनें {n} घंटे बंद रहती हैं"),
    "cost": ("Operating cost is {n}% above the usual level", "चलाने का खर्च सामान्य स्तर से {n}% ज़्यादा है"), "cost_low": ("Operating cost is {n}% below the usual level", "चलाने का खर्च सामान्य स्तर से {n}% कम है"), "cost_ok": ("Operating cost is at the usual level", "चलाने का खर्च सामान्य स्तर पर है"),
    "output": ("Makes {n} of every 100 planned units", "योजना के हर 100 में से {n} नग बनते हैं"),
    "others": ("Other plants: {n}", "दूसरे प्लांट: {n}"),
    "t_delivery": ("Late deliveries", "ऑर्डर देर से जा रहे हैं"), "t_quality": ("High rejection rate", "रिजेक्ट ज़्यादा हैं"), "t_quality_other": ("Rejection rate above other plants", "दूसरे प्लांट से ज़्यादा रिजेक्ट"), "t_machines": ("Frequent machine downtime", "मशीनें ज़्यादा बंद रहती हैं"),
    "t_cost": ("Operating cost {n}% above benchmark", "खर्च सामान्य स्तर से {n}% ज़्यादा"), "t_output": ("Production below plan", "योजना से कम उत्पादन"),
    "p_good": ("Everything is fine", "सब ठीक है"), "p_none": ("Not enough records", "रिकॉर्ड काफ़ी नहीं हैं"),
    "h_all_good": ("All plants are doing fine", "सभी प्लांट ठीक चल रहे हैं"), "h_one": ("1 plant needs help", "1 प्लांट को मदद चाहिए"), "h_many": ("{n} plants need help", "{n} प्लांट को मदद चाहिए"),
    "h_watch": ("No plant needs help. {n} to keep an eye on", "किसी प्लांट को तुरंत मदद नहीं चाहिए। {n} पर नज़र रखें"), "h_none": ("Add your records to begin", "शुरू करने के लिए रिकॉर्ड जोड़ें"),
    "rec_stop": ("stopped hours", "बंद घंटों"), "rec_delivery": ("late orders", "देर वाले ऑर्डरों"), "rec_quality": ("rejected units", "रिजेक्ट नगों"),
    "machine": ("Machine {m} stops the most: {h} hours", "मशीन {m} सबसे ज़्यादा बंद रहती है: {h} घंटे"),
    "product": ("Worst with {p}", "सबसे ज़्यादा {p} में"),
    "missing": ("For {n} of every 100 {what}, nobody wrote down why", "हर 100 में से {n} {what} का कारण किसी ने नहीं लिखा"),
    "no_records": ("No reasons are recorded yet, so the app cannot say why", "अभी कोई कारण दर्ज नहीं है, इसलिए ऐप कारण नहीं बता सकता"),
    "do_records": ("Write down the reason every time, then load that list here", "हर बार कारण लिखें, फिर वह सूची यहाँ जोड़ें"),
    "do_cost": ("Compare materials, energy and overtime with a cheaper plant", "सामान, बिजली और ओवरटाइम की तुलना सस्ते प्लांट से करें"), "do_output": ("Ask the plant what held production back", "प्लांट से पूछें कि उत्पादन क्यों रुका"),
    "why_cost": ("Compared with the usual cost of the same products", "उन्हीं उत्पादों के सामान्य खर्च की तुलना में"), "why_output": ("Compared with the plant's own plan", "प्लांट की अपनी योजना की तुलना में"),
    "do_check": ("Go and look at it on site first", "पहले मौके पर जाकर देखें"),
}
# what to do about the reason written down most, by the tags and keys of the reason list
DO = {
    "mechanical": ("Have maintenance check this machine", "मेंटेनेंस से यह मशीन जाँच कराएँ"), "electrical": ("Have an electrician check this machine", "इलेक्ट्रीशियन से यह मशीन जाँच कराएँ"), "breakdown": ("Have maintenance check this machine", "मेंटेनेंस से यह मशीन जाँच कराएँ"),
    "material": ("Check stock and the supplier of this material", "इस सामान का स्टॉक और सप्लायर देखें"), "power": ("Check the power supply and the generator", "बिजली सप्लाई और जनरेटर देखें"), "changeover": ("Plan product changes together, so there are fewer", "उत्पाद बदलने का काम एक साथ करें, ताकि कम बार हो"),
    "operator": ("Check whether enough people are on the shift", "देखें कि शिफ्ट में लोग पूरे हैं या नहीं"), "machine": ("Fix the machine that stops most first", "जो मशीन सबसे ज़्यादा रुकती है, पहले उसे ठीक करें"), "transport": ("Talk to the transporter and book trucks earlier", "ट्रांसपोर्टर से बात करें और ट्रक पहले बुक करें"),
    "capacity": ("Move some work to a plant with free time", "कुछ काम खाली प्लांट को दें"), "supplier": ("Talk to the supplier", "सप्लायर से बात करें"), "scheduling": ("Look at the order plan with the planner", "प्लानर के साथ ऑर्डर की योजना देखें"),
    "packaging": ("Check the packing machine and the packing material", "पैकिंग मशीन और पैकिंग सामान देखें"), "surface": ("Compare a good and a bad batch", "एक अच्छे और एक खराब बैच की तुलना करें"), "dimensional": ("Check the machine settings", "मशीन की सेटिंग देखें"), "process": ("Check the machine settings", "मशीन की सेटिंग देखें"), "handling": ("Watch how the goods are moved and stored", "देखें कि माल कैसे उठाया और रखा जाता है"),
}
HI = {  # reasons and defects in Hindi; an unknown one is shown as it was entered
    "Mechanical failure": "मशीन की खराबी", "Electrical failure": "बिजली की खराबी", "Equipment breakdown": "मशीन टूटना", "Preventive maintenance": "नियमित मेंटेनेंस", "Corrective maintenance": "मरम्मत", "Material shortage": "सामान की कमी", "Power interruption": "बिजली जाना", "Operator-related interruption": "ऑपरेटर से जुड़ी रुकावट", "Changeover/setup": "उत्पाद बदलना / सेटिंग", "Quality-related stoppage": "क्वालिटी के कारण रुकावट", "Production planning issue": "योजना की समस्या", "External disruption": "बाहरी रुकावट", "Other": "अन्य",
    "Production capacity shortage": "क्षमता की कमी", "Machine breakdown": "मशीन खराब", "Raw material shortage": "कच्चे माल की कमी", "Supplier delay": "सप्लायर की देरी", "Quality rejection/rework": "क्वालिटी रिजेक्ट / दोबारा काम", "Labour availability": "मज़दूरों की कमी", "Production scheduling": "उत्पादन की योजना", "Transportation/logistics": "ट्रांसपोर्ट", "Inventory shortage": "स्टॉक की कमी", "Customer-side delay": "ग्राहक की ओर से देरी", "Documentation issue": "कागज़ात की समस्या",
    "Dimensional defect": "नाप में गड़बड़ी", "Surface defect": "सतह की खराबी", "Material defect": "सामान की खराबी", "Assembly defect": "जोड़ने में गड़बड़ी", "Packaging defect": "पैकिंग की खराबी", "Contamination": "मिलावट / गंदगी", "Functional failure": "काम न करना", "Process variation": "प्रक्रिया में बदलाव", "Equipment-related defect": "मशीन से हुई खराबी", "Supplier material defect": "सप्लायर के सामान की खराबी", "Handling/storage damage": "उठाने-रखने में नुकसान",
}


def say(k: str, lang: str, **v) -> str:
    return SAY[k][lang == "hi"].format(**v)


def light(score: float | None) -> str:
    return "none" if score is None else "good" if score >= GOOD else "help" if score < HELP else "watch"


def _n(x: float, small: bool = False) -> str:
    return f"{x:.1f}" if small and x < 9.95 and abs(x - round(x)) >= .05 else f"{x:,.0f}"


def _raw(area: str, k: dict) -> tuple[float, float] | None:
    """(top, bottom) of the ratio behind an area, so that several plants can be added up."""
    g = lambda *c: all(k.get(x) is not None for x in c)
    if area == "delivery" and g("orders_completed", "orders_on_time") and k["orders_completed"]:
        return k["orders_completed"] - k["orders_on_time"], k["orders_completed"]
    if area == "quality" and g("rejection_rate", "total_production") and k["total_production"]:
        return k["rejection_rate"] * k["total_production"], k["total_production"]
    if area == "machines" and g("machine_availability", "downtime_hours") and k["machine_availability"] < 1:
        return k["downtime_hours"], k["downtime_hours"] / (1 - k["machine_availability"])
    if area == "output" and g("target_achievement", "planned_total") and k["planned_total"]:
        return k["target_achievement"] * k["planned_total"], k["planned_total"]
    if area == "cost" and g("cost_index"):
        return k["cost_index"], 1.0
    return None


PER = {"delivery": 100, "quality": 1000, "machines": 100, "output": 100, "cost": 100}



def title(area: str, value: float, others: float | None, lang: str) -> str:
    """Names the problem and what it is measured against. The benchmark for cost is the usual cost of the same products."""
    if area == "quality" and others is not None and value > others:
        return say("t_quality_other", lang)
    return say("t_" + area, lang, n=max(1, round(value - 100)) if area == "cost" else "")


def _cost(index: float, lang: str) -> str:
    """The cost index compares with the usual cost of the same products (= 100). It is a percentage, never an amount of money."""
    d = round(index - 100)
    return say("cost_ok" if not d else "cost" if d > 0 else "cost_low", lang, n=abs(d))


MONTHS_HI = "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split()


def long_day(d, lang: str) -> str:
    d = date.fromisoformat(str(d)[:10])
    return f"{d.day} {MONTHS_HI[d.month - 1] if lang == 'hi' else format(d, '%B')} {d.year}"


def _areas(p: dict, all_: list[dict], lang: str) -> list[dict]:
    out = []
    for a, cat in AREAS.items():
        c = p["categories"].get(cat) or {}
        r = _raw(a, p["kpis"])
        if c.get("score") is None or not r:
            out.append({"area": a, "light": "none"}); continue
        v = r[0] / r[1] * PER[a]
        colour = light(c["score"])
        if a == "cost" and v < 100.5:
            colour = "good"
        rest = [x for q in all_ if q["plant_id"] != p["plant_id"] and (x := _raw(a, q["kpis"]))] if a in ("delivery", "quality", "machines") else []
        o = sum(x[0] for x in rest) / sum(x[1] for x in rest) * PER[a] if rest else None
        out.append({"area": a, "light": colour, "value": v, "per": PER[a], "others": o, "text": _cost(v, lang) if a == "cost" else say(a, lang, n=_n(v, a in ("delivery", "machines") and v < 5)),
                    "others_text": say("others", lang, n=_n(o)) if o is not None else None, "title": title(a, v, o, lang), "lost": (100 - c["score"]) * (c.get("weight_normalised") or 0)})
    return out


def _plant_light(p: dict, areas: list[dict]) -> str:
    s = light(p["overall_score"])
    n = sum(a["light"] == "help" for a in areas)
    return s if s == "none" else "help" if n >= 2 else "watch" if n and s == "good" else s


def plants(db: Session, f: an.Filters, lang: str = "en") -> tuple[list[dict], dict]:
    r = an.rankings(db, f, False)
    out = []
    for p in r["plants"]:
        ar = _areas(p, r["plants"], lang)
        w = _plant_light(p, ar)
        bad = sorted((a for a in ar if a["light"] in ("help", "watch")), key=lambda a: (a["light"] != "help", -a["lost"]))
        out.append({"id": p["plant_id"], "name": p["plant"], "light": w, "score": p["overall_score"], "rank": p["rank"], "areas": ar, "line": bad[0]["title"] if bad and w != "good" else say("p_none" if w == "none" else "p_good", lang)})
    return out, r["dataset"]


def problems(ps: list[dict]) -> list[dict]:
    """The areas that cost a plant the most of its score. The same order as 'points lost' in Compare plants."""
    x = [{"plant_id": p["id"], "plant": p["name"], **a} for p in ps for a in p["areas"] if a["light"] in ("help", "watch")]
    return sorted(x, key=lambda a: (a["light"] != "help", -a["lost"]))


def home(db: Session, f: an.Filters, lang: str = "en") -> dict:
    ps, ds = plants(db, f, lang)
    help_, watch = sum(p["light"] == "help" for p in ps), sum(p["light"] == "watch" for p in ps)
    head = say("h_none", lang) if not ps else say("h_one", lang) if help_ == 1 else say("h_many", lang, n=help_) if help_ else say("h_watch", lang, n=watch) if watch else say("h_all_good", lang)
    fr = ds.get("freshness") or {}
    return an._clean({"head": head, "light": "none" if not ps else "help" if help_ else "watch" if watch else "good", "plants": ps, "problems": problems(ps),
                      "from": ds.get("date_min"), "to": ds.get("date_max"), "days_old": fr.get("days_old"), "old": bool(fr.get("warn")), "data_type": ds.get("data_type")})


def why(db: Session, f: an.Filters, data: frozenset, plant_id: int, area: str, lang: str = "en") -> dict:
    """What is wrong, why, what to do: one plant, one area."""
    ps, ds = plants(db, f, lang)
    p = next((x for x in ps if x["id"] == plant_id), None)
    a = next((x for x in p["areas"] if x["area"] == area), None) if p else None
    if not a or a["light"] == "none":
        raise ApiError(404, "no_records", "There are no records for this plant and area.")
    out = {"plant_id": plant_id, "plant": p["name"], **a, "reasons": [], "facts": [], "missing": None, "from": None, "to": None, "finding": None, "investigation": None}
    dom = DOMAIN.get(area)
    if not dom:
        return an._clean({**out, "facts": [say("why_" + area, lang)], "do": say("do_" + area, lang), "loaded": True})
    g = rc.F(dataset_id=f.dataset_id, plant_ids=(plant_id,), scope=f.scope, data=data)
    if not g.may(dom):
        raise ApiError(403, "not_allowed", "Your role does not include these records.")
    e = rc.load(db, dom, g)
    items = [x for x in causes.analyse(db, g)["items"] if x["domain"] == dom and x["plant_id"] == plant_id]
    what = {"downtime": "rec_stop", "delivery": "rec_delivery", "quality": "rec_quality"}[dom]
    if not len(e):
        out["do"], out["facts"], out["loaded"] = say("do_records", lang), [say("no_records", lang)], False
    else:
        # reasons only for the days the detailed records cover: outside them nobody could have written one down
        span = rc.F(dataset_id=f.dataset_id, plant_ids=(plant_id,), scope=f.scope, data=data, date_from=e.day.min().date(), date_to=e.day.max().date())
        pr, _ = rc.production(db, span)
        d = rc.domain(db, dom, pr, rc.load(db, dom, span), span)
        known = [x for x in d["reasons"] if x["known"]]
        out["reasons"] = [{"name": HI.get(x["reason"], x["reason"]) if lang == "hi" else x["reason"], "of100": x["share"] * 100} for x in known[:3]]
        if d["unexplained_share"]:
            out["missing"] = {"of100": d["unexplained_share"] * 100, "text": say("missing", lang, n=_n(d["unexplained_share"] * 100), what=say(what, lang))}
        out["from"], out["to"], out["loaded"], out["what"] = str(span.date_from), str(span.date_to), True, say(what, lang)
        ms = (d["detail"].get("machines") or [])
        if dom == "downtime" and ms:
            out["facts"].append(say("machine", lang, m=ms[0]["machine"], h=_n(ms[0]["hours"])))
        code = next((k for k, name, *_ in rs.DEFAULT[rc.LIST[dom]] if known and name == known[0]["reason"]), None)
        out["do"] = say("do_records", lang) if d["unexplained_share"] and d["unexplained_share"] > .5 else DO[code][lang == "hi"] if code in DO else say("do_check", lang)
    worst = next((x for x in items if x["kind"] == "product"), None)
    if worst:
        out["facts"].append(say("product", lang, p=worst["subject"]["product"]))
    # one existing finding to follow, so that "Start" opens a normal investigation
    first = next((x for k in ("repeat", "machine", "reason", "product", "gap", "unexplained", "spike") for x in items if x["kind"] == k), items[0] if items else None)
    if first:
        out["finding"] = first["key"]
        inv = next((i for x in items if (i := investigate.find_open(db, ds["id"], x["key"]))), None)
        out["investigation"] = inv.id if inv else None
    return an._clean(out)


# ---------------- one or two sentences on top of the detailed pages ----------------
B = {
    "best": ("Best: {a}", "सबसे अच्छा: {a}"), "worst": ("Needs the most help: {a}", "सबसे ज़्यादा मदद चाहिए: {a}"),
    "rej": ("Most rejects: {p} at {a}, {n} of every 1,000", "सबसे ज़्यादा रिजेक्ट: {a} में {p}, हर 1,000 में {n}"), "dear": ("Costs the most above the usual level: {p} at {a}, {n}% more", "सामान्य स्तर से सबसे महँगा: {a} में {p}, {n}% ज़्यादा"),
    "out": ("{n} items will run out before new stock can arrive", "{n} चीज़ें नया माल आने से पहले खत्म हो जाएँगी"), "outone": ("{a} will run out before new stock can arrive", "{a} नया माल आने से पहले खत्म हो जाएगा"), "out1": ("First: {a}", "सबसे पहले: {a}"), "stock_ok": ("Nothing will run out soon", "अभी कुछ खत्म नहीं होगा"), "much": ("{v} is tied up in stock you do not need now", "{v} ऐसे स्टॉक में फँसे हैं जिसकी अभी ज़रूरत नहीं"),
    "people": ("People cost {v} a month, for {n} people", "{n} लोगों पर हर महीने {v} खर्च"), "ot": ("Of every ₹100, ₹{n} is overtime", "हर ₹100 में ₹{n} ओवरटाइम है"),
    "earn": ("Of every ₹100 sold, ₹{n} is left after making the goods", "हर ₹100 की बिक्री में माल बनाने के बाद ₹{n} बचते हैं"), "save": ("Biggest possible saving: {t}", "सबसे बड़ी संभव बचत: {t}"), "upto": ("up to {v} a year, not proven yet", "हर साल {v} तक, अभी साबित नहीं"),
    "need": ("There are no records for this page yet", "इस पेज के लिए अभी रिकॉर्ड नहीं हैं"),
}
PAGES = ("rankings", "products", "root-cause", "demand", "manpower", "profit")


def page(db: Session, f: an.Filters, key: str, data: frozenset, lang: str = "en", may=lambda path: True) -> dict:
    """may(path) says whether this person could open the detailed answer behind a sentence."""
    t = lambda k, **v: B[k][lang == "hi"].format(**v)
    from .allocation import inr
    lines: list[str] = []
    if key in ("rankings", "root-cause"):
        ps, _ = plants(db, f, lang)
        if key == "rankings":
            r = [p for p in ps if p["score"] is not None]
            if r:
                lines = [t("best", a=r[0]["name"]), *([t("worst", a=r[-1]["name"])] if len(r) > 1 and r[-1]["light"] != "good" else [])]
        else:
            lines = [f"{x['plant']}: {x['title']}. {x['text']}" for x in problems(ps) if x["area"] in DOMAIN][:2]
    elif key == "products":
        rows = an.product_analysis(db, f).get("rows") or []
        q, c = [r for r in rows if r.get("rejection_rate") is not None], [r for r in rows if (r.get("cost_index") or 0) > 1.01]
        if q:
            w = max(q, key=lambda r: r["rejection_rate"]); lines.append(t("rej", p=w["product"], a=w["plant"], n=_n(w["rejection_rate"] * 1000)))
        if c and "cost" in data:
            w = max(c, key=lambda r: r["cost_index"]); lines.append(t("dear", p=w["product"], a=w["plant"], n=_n(w["cost_index"] * 100 - 100)))
    elif key == "demand" and may("stock"):
        s = demand.stock(db, f.dataset_id)
        if s.get("enough"):
            low = [i for i in s["items"] if i["status"] == "urgent"]
            old = s["count_state"] == "stale"
            lines = [T["stock_old_t"][lang == "hi"].format(c=long_day(s["counted"], lang), n=s["count_age_days"])] if old else [t("outone", a=low[0]["item"])] if len(low) == 1 else [t("out", n=len(low)), t("out1", a=min(low, key=lambda i: i.get("days_cover") or 0)["item"])] if low else [t("stock_ok")]
            if not old and not low and s.get("excess_value"):
                lines.append(t("much", v=inr(s["excess_value"])))
    elif key == "manpower" and "workforce" in data:
        m = manpower.overview(db, f.dataset_id, scope=f.scope)
        if m.get("enough") and (x := m.get("total")) and x.get("months"):
            lines = [t("people", v=inr(x["total"] / x["months"]), n=_n(x["people"] or 0))]
            if x.get("overtime_share"):
                lines.append(t("ot", n=_n(x["overtime_share"] * 100)))
    elif key == "profit" and {"cost", "profit"} <= set(data):
        s = profit.summary(db, f)
        if not s.get("empty") and s["total"].get("contribution_pct") is not None:
            lines = [t("earn", n=_n(s["total"]["contribution_pct"] * 100))]
        o = profit.opportunities(db, f)["items"] if may("profit/opportunities") else []
        if o:
            b = max(o, key=lambda x: x.get("saving") or 0)
            lines.append(t("save", t=b["title"]) + ", " + t("upto", v=inr(b.get("saving_year") or b["saving"])))
    return {"lines": lines or [t("need")], "empty": not lines}


# ---------------- one figure per service, for the first page ----------------
T = {
    "late": ("{n} in 100", "100 में {n}"), "late_t": ("orders go out late", "ऑर्डर देर से जाते हैं"),
    "rejects": ("{n} in 1,000", "1,000 में {n}"), "rejects_t": ("units are rejected", "नग रिजेक्ट होते हैं"),
    "stops": ("{n} in 100", "100 में {n}"), "stops_t": ("machine hours are lost", "मशीन के घंटे बेकार जाते हैं"),
    "most": ("Highest in {p}: {n}", "सबसे ज़्यादा {p} में: {n}"),
    "stock_n": ("{n} running out", "{n} खत्म होने वाले"), "stock_0": ("Enough stock", "स्टॉक काफ़ी है"),
    "stock_t": ("{a} is expected to run out around {d}", "{a}: लगभग {d} तक खत्म होने का अनुमान"), "stock_z": ("{a} was expected to run out around {d}. Check it now", "{a}: {d} के आसपास खत्म होने का अनुमान था। अभी जाँच करें"),
    "stock_old": ("Count again", "फिर से गिनें"), "stock_old_t": ("Last count: {c}, {n} days ago. Stock today is not known", "पिछली गिनती: {c}, {n} दिन पहले। आज का स्टॉक पता नहीं"), "stock_old_m": ("From that count, {a} was expected to run out around {d}", "उस गिनती के हिसाब से {a} लगभग {d} तक खत्म होने का अनुमान था"), "stock_old_f": ("From that count, {a} is expected to run out around {d}", "उस गिनती के हिसाब से {a} लगभग {d} तक खत्म होने का अनुमान है"),
    "stock_ex": ("{v} sits in extra stock", "{v} ज़्यादा स्टॉक में अटके हैं"), "stock_ok": ("Nothing will run out before new stock arrives", "नया माल आने से पहले कुछ खत्म नहीं होगा"),
    "money_t": ("a year could be saved. Estimate, not proven", "हर साल बच सकते हैं। अनुमान है, साबित नहीं"), "money_p": ("Largest single step, from {n} days of records", "सबसे बड़ा एक कदम, {n} दिनों के रिकॉर्ड से"),
    "left": ("₹{n} of ₹100", "₹100 में ₹{n}"), "left_t": ("is left after making the goods", "माल बनाने के बाद बचते हैं"),
    "people_t": ("a month, for {n} people", "हर महीने, {n} लोगों पर"), "people_o": ("₹{n} of every ₹100 is overtime", "हर ₹100 में ₹{n} ओवरटाइम है"),
    "power": ("{n} kWh", "{n} kWh"), "power_t": ("of electricity a month", "बिजली हर महीने"), "power_r": ("{n} of every 100 are renewable", "हर 100 में {n} अक्षय ऊर्जा से"),
}
TILES = {"late": "root-cause", "rejects": "root-cause", "stops": "root-cause", "stock": "stock", "money": "profit/summary", "people": "manpower", "power": "sustainability"}      # tile -> the request that guards its detailed page
RATIO = {"late": "delivery", "rejects": "quality", "stops": "machines"}


def _big(v: float, lang: str) -> str:
    u = ("crore", "करोड़") if v >= 1e7 else ("lakh", "लाख") if v >= 1e5 else None
    return f"{v / (1e7 if v >= 1e7 else 1e5):.1f} {u[lang == 'hi']}" if u else f"{v:,.0f}"


def tile(db: Session, f: an.Filters, key: str, lang: str = "en", may=lambda path: True) -> dict:
    """One big figure and at most two short lines. The figures come from the detailed pages; a service without records says nothing."""
    t = lambda k, **v: T[k][lang == "hi"].format(**v)
    none = {"key": key, "big": None, "text": None, "more": None, "alert": False, "to": None}
    if key in RATIO:
        a, small = RATIO[key], lambda v: v < 5 and key != "rejects"
        ps = [(p["kpis"], p) for p in an.rankings(db, f, False)["plants"]]
        x = [(r, p) for k, p in ps if (r := _raw(a, k)) and r[1]]
        if not x:
            return none
        v = sum(r[0] for r, _ in x) / sum(r[1] for r, _ in x) * PER[a]
        (wr, wp) = max(x, key=lambda i: i[0][0] / i[0][1])
        w = wr[0] / wr[1] * PER[a]
        return an._clean({**none, "value": v, "big": t(key, n=_n(v, small(v))), "text": t(key + "_t"), "more": t("most", p=re.sub(r" Plant$", "", wp["plant"]), n=_n(w, small(w))) if len(x) > 1 else None,
                          "to": f"/problems/{wp['plant_id']}/{a}"})
    if key == "stock":
        s = demand.stock(db, f.dataset_id)
        if not s.get("enough"):
            return none
        low = sorted((i for i in s["items"] if i["status"] == "urgent"), key=lambda i: i.get("days_cover") or 0)
        if s["count_state"] == "stale":            # an old count says nothing about today, so it is never shown as today's stock
            i = low[0] if low else None
            return an._clean({**none, "value": len(low), "alert": True, "big": t("stock_old"), "text": t("stock_old_t", c=long_day(s["counted"], lang), n=s["count_age_days"]), "to": "/demand",
                              "more": t("stock_old_m" if i["forecast"] == "past" else "stock_old_f", a=i["item"], d=long_day(i["runs_out"], lang)) if i and i.get("runs_out") else None})
        if low:
            i = low[0]
            return an._clean({**none, "value": len(low), "alert": True, "big": t("stock_n", n=len(low)), "text": t("stock_z" if i["forecast"] == "past" else "stock_t", a=i["item"], d=long_day(i["runs_out"], lang)), "to": "/demand",
                              "more": t("stock_ex", v=_inr(s["excess_value"], lang)) if s.get("excess_value") else None})
        return an._clean({**none, "value": 0, "big": t("stock_0"), "text": t("stock_ok"), "more": t("stock_ex", v=_inr(s["excess_value"], lang)) if s.get("excess_value") else None, "to": "/demand"})
    if key == "money":
        s = profit.summary(db, f)
        pct = None if s.get("empty") else s["total"].get("contribution_pct")
        o = profit.opportunities(db, f) if may("profit/opportunities") else {"items": []}
        b = max((x.get("saving_year") or 0 for x in o["items"]), default=0)
        if b > 0:
            return an._clean({**none, "value": b, "big": _inr(b, lang), "text": t("money_t"), "more": t("money_p", n=o["period_days"]), "to": "/profit"})
        return none if pct is None else an._clean({**none, "value": pct * 100, "big": t("left", n=_n(pct * 100)), "text": t("left_t"), "to": "/profit"})
    if key == "people":
        m = manpower.overview(db, f.dataset_id, scope=f.scope)
        x = m.get("total") if m.get("enough") else None
        if not x or not x.get("months"):
            return none
        return an._clean({**none, "value": x["total"] / x["months"], "big": _inr(x["total"] / x["months"], lang), "text": t("people_t", n=_n(x["people"] or 0)), "more": t("people_o", n=_n(x["overtime_share"] * 100)) if x.get("overtime_share") else None, "to": "/manpower"})
    g = green.overview(db, f.dataset_id, f.scope)
    k = (g.get("total") or {}).get("electricity_kwh") if g.get("enough") else None
    if not k or not g["months"]:
        return none
    r = g["rates"].get("renewable")
    return an._clean({**none, "value": k / len(g["months"]), "big": t("power", n=_big(k / len(g["months"]), lang)), "text": t("power_t"), "more": t("power_r", n=_n(r)) if r else None, "to": "/sustainability"})


def _inr(v: float, lang: str) -> str:
    from .allocation import inr
    s = inr(v)
    return s.replace("crore", "करोड़").replace("lakh", "लाख") if lang == "hi" else s
