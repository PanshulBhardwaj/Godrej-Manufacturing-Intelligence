"""The first page: at most five figures and the few things that need someone now.

Every figure comes from the same services as its detailed page and says what it covers. A part the person may not open is left out,
and a part without records says so; nothing is filled in."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import CustomerOrder, Decision, Destination, OrderAllocation, Product
from . import analytics as an
from . import bizcal, demand, plain, savings
from .allocation import inr

W = {
    "output": ("Production against plan", "योजना के मुकाबले उत्पादन"), "health": ("Plant health", "प्लांट की हालत"), "approvals": ("Pending approvals", "बाकी मंज़ूरी"), "savings": ("Savings identified", "पहचानी गई बचत"), "risk": ("Orders at risk", "जोखिम वाले ऑर्डर"),
    "late": ("Late orders", "देर वाले ऑर्डर"), "rejects": ("Rejects", "रिजेक्ट"), "stops": ("Machine downtime", "मशीन बंद"),
    "out_t": ("{a} to {b}", "{a} से {b}"), "up": ("{n} points higher than the 28 days before", "पिछले 28 दिनों से {n} अंक ऊपर"), "down": ("{n} points lower than the 28 days before", "पिछले 28 दिनों से {n} अंक नीचे"), "same": ("Same as the 28 days before", "पिछले 28 दिनों जैसा"),
    "h_v": ("{n} of {m} good", "{m} में से {n} ठीक"), "h_t": ("Needs attention: {a}", "मदद चाहिए: {a}"), "h_w": ("Keep an eye on: {a}", "नज़र रखें: {a}"), "h_g": ("No plant stands out", "किसी प्लांट में बड़ी समस्या नहीं"),
    "a_t": ("{o} orders, {p} proposals", "{o} ऑर्डर, {p} प्रस्ताव"), "s_v": ("{v} a year", "हर साल {v}"), "s_t": ("Largest single opportunity. An estimate, not approved", "सबसे बड़ा एक मौका। अनुमान है, मंज़ूर नहीं"),
    "r_v": ("{n} of {m} open", "{m} खुले में से {n}"), "r_t": ("Late, or due within {d} days", "देर हो चुकी, या {d} दिन में देना है"), "r_0": ("No open orders", "कोई खुला ऑर्डर नहीं"),
}
RISK_DAYS, LIMIT = 7, 5
ORDER = {      # which figures come first for whom. What a person may not open never appears, whatever this says
    "Plant Manager": ("output", "health", "late", "rejects", "stops"), "Operations Manager": ("output", "health", "late", "stops", "rejects", "risk"),
    "Finance Manager": ("savings", "approvals", "output", "health", "rejects")}
USUAL = ("output", "health", "approvals", "savings", "risk")


def _orders(db: Session, ds_id: int, today: date) -> list[dict]:
    C = CustomerOrder
    end = select(OrderAllocation.order_id, func.max(OrderAllocation.production_end).label("e")).group_by(OrderAllocation.order_id).subquery()
    rows = db.execute(select(C.id, C.quantity, C.due_date, C.status, Product.name, Destination.name, end.c.e, C.result["plan"]["delivery_date"].as_string()).join(Product, Product.id == C.product_id).join(Destination, Destination.id == C.destination_id)
                      .outerjoin(end, end.c.order_id == C.id).where(C.dataset_id == ds_id, C.is_demo.is_(False), C.status.in_(("proposed", "needs_analysis", "approved")))).all()
    out = []
    for i, q, due, st, prod, city, _, eta in rows:
        late = bool(due and due < today)
        out.append({"id": i, "title": f"{q:,} {prod} to {city}", "due": due, "status": st, "late": late, "risk": bool(due and (late or due <= today + timedelta(days=RISK_DAYS) or (eta and eta > due.isoformat())))})
    return sorted(out, key=lambda o: o["due"] or date.max)


def build(db: Session, f: an.Filters, role: str, lang: str = "en", may=lambda p: True, people: bool = True) -> dict:
    t = lambda k, **v: W[k][lang == "hi"].format(**v)
    ds, today = an.resolve_dataset(db, f.dataset_id), bizcal.today()
    age, kpi, todo, soon = an.freshness(db, ds.id), {}, [], []
    ps, _ = plain.plants(db, f, lang)
    short = lambda n: n.replace(" Plant", "")

    def k(key, value, text, tone, to, raw=None, **extra):
        kpi[key] = {"key": key, "label": t(key), "value": value, "text": text, "tone": tone, "to": to, "raw": raw, **extra}

    def need(key, tone, what, where, why, impact, when, action, to):
        todo.append({"key": key, "tone": tone, "what": what, "where": where, "why": why, "impact": impact, "when": when, "action": action, "to": to})

    df, _ = an.load_frame(db, f)
    df = df[df.planned_qty.notna() & df.produced_qty.notna()]
    if len(df):
        last = df.date.max().date()
        cut = lambda a, b: an.slice_dates(df, a, b)
        now, old = cut(last - timedelta(days=27), last), cut(last - timedelta(days=55), last - timedelta(days=28))
        r = lambda x: float(x.produced_qty.sum() / x.planned_qty.sum() * 100) if len(x) and x.planned_qty.sum() else None
        a, b = r(now), r(old)
        if a is not None:
            d = None if b is None else round(a - b, 1)
            k("output", f"{a:.1f}%", t("out_t", a=plain.long_day(last - timedelta(days=27), lang), b=plain.long_day(last, lang)), "good" if a >= 95 else "warning" if a >= 85 else "critical", "/overview", a,
              change=None if d is None else t("same") if d == 0 else t("up" if d > 0 else "down", n=f"{abs(d):.1f}"), change_dir=None if d is None else (d > 0) - (d < 0))
    known = [p for p in ps if p["light"] != "none"]
    if known:
        bad, eye = [p for p in known if p["light"] == "help"], [p for p in known if p["light"] == "watch"]
        k("health", t("h_v", n=sum(p["light"] == "good" for p in known), m=len(known)), t("h_t", a=", ".join(short(p["name"]) for p in bad)) if bad else t("h_w", a=", ".join(short(p["name"]) for p in eye)) if eye else t("h_g"), "critical" if bad else "warning" if eye else "good", "/my-plants", len(bad))
    for key in ("late", "rejects", "stops"):
        if may("root-cause"):
            x = plain.tile(db, f, key, lang, may)
            if x["big"]:
                k(key, x["big"], f"{x['text']}. {x['more'] or ''}".strip(), "info", x["to"], x.get("value"))
    if may("approvals"):
        no, dec = _orders(db, ds.id, today), []
        dec = [d for d in db.scalars(select(Decision).where(Decision.dataset_id == ds.id, Decision.status == "proposed")) if people or d.category != "manpower"]
        wait = [o for o in no if o["status"] == "proposed"]
        n = len(wait) + len(dec)
        k("approvals", f"{n}", t("a_t", o=len(wait), p=len(dec)), "warning" if n else "good", "/approvals", n)
        risk = [o for o in no if o["risk"]]
        k("risk", t("r_v", n=len(risk), m=len(no)) if no else "0", t("r_t", d=RISK_DAYS) if no else t("r_0"), "critical" if any(o["late"] for o in risk) else "warning" if risk else "good", "/allocation?tab=saved", len(risk))
        for o in risk[:2]:
            gone = o["late"] and o["status"] != "approved"
            need(f"order{o['id']}", "critical" if o["late"] else "warning", ("This order can no longer be approved: " if gone else "This order is past its date: " if o["late"] else "This order is due soon: ") + o["title"], "Orders", f"Its delivery date is {plain.long_day(o['due'], 'en')}.",
                 "The customer date is missed." if o["late"] else "It can be late if nobody decides or acts now.", plain.long_day(o["due"], "en"), "Make a new plan with a new date" if gone else "Decide on it" if o["status"] != "approved" else "Check the plant", f"/approvals?focus=order{o['id']}&ds={ds.id}" if o["status"] != "approved" else "/allocation?tab=saved")
        if dec:
            big = max(dec, key=lambda d: savings.view(d)["per_year"] or 0)
            y = savings.view(big)["per_year"]
            need("decisions", "recommendation", f"{len(dec)} proposals wait for a decision", "Approvals", f"The largest: {big.title}.", f"About {inr(y)} a year. An estimate." if y else "No amount is known yet.", None, "Review the proposals", "/approvals")
        for o in no:
            if o["status"] == "approved" and o["due"] and not o["late"] and o["due"] <= today + timedelta(days=30):
                soon.append({"on": o["due"].isoformat(), "what": f"Deliver {o['title']}", "to": "/allocation?tab=saved"})
        for d in db.scalars(select(Decision).where(Decision.dataset_id == ds.id, Decision.status.in_(("approved", "in_progress")), Decision.due_date.is_not(None))):
            if d.category == "manpower" and not people:
                continue
            if d.due_date < today:
                need(f"action{d.id}", "critical", f"Approved work is past its finish date: {d.title}", "Approved work", f"It was due on {plain.long_day(d.due_date, 'en')}.", "The expected result is delayed.", plain.long_day(d.due_date, "en"), "Update it", "/decisions")
            elif d.due_date <= today + timedelta(days=30):
                soon.append({"on": d.due_date.isoformat(), "what": f"Finish: {d.title}", "to": "/decisions"})
    if may("savings"):
        s = savings.stages(db, f, people)["stages"][0]
        if s["value"]:
            k("savings", t("s_v", v=plain._inr(s["value"], lang)), t("s_t"), "recommendation", "/profit", s["value"])
    if may("stock"):
        s = demand.stock(db, ds.id)
        if s.get("enough"):
            low = [i for i in s["items"] if i["status"] == "urgent"]
            if s["count_state"] == "stale":
                gone = [i for i in low if i["forecast"] == "past"]
                need("stock", "warning", "Stock must be counted again", "Inventory", f"The last count is from {plain.long_day(s['counted'], 'en')}, {s['count_age_days']} days ago.", (f"By that count, {gone[0]['item']} ran out around {plain.long_day(gone[0]['runs_out'], 'en')}." if gone else "Stock today is not known."), None, "Load a new count", "/demand")
            elif low:
                need("stock", "critical", f"{low[0]['item']} runs out before new stock can arrive", "Inventory", f"Restocking takes about {low[0]['lead_days']:.0f} days.", f"Expected to run out around {plain.long_day(low[0]['runs_out'], 'en')}.", plain.long_day(low[0]["runs_out"], "en"), "Order or make more", "/demand")
                soon += [{"on": i["runs_out"], "what": f"{i['item']} is expected to run out", "to": "/demand"} for i in low if i["forecast"] == "ahead"]
    for p in plain.problems(ps)[:2]:
        need(f"plant{p['plant_id']}{p['area']}", "critical" if p.get("light") == "help" else "warning", f"{short(p['plant'])}: {p['title']}", short(p["plant"]), f"{p['text']}.", p.get("others_text") and f"{p['others_text']}.", None, "Investigate", f"/problems/{p['plant_id']}/{p['area']}")
    if age["state"] in ("stale", "none"):
        need("age", "warning", "The records are old" if age["to"] else "There are no usable records", "Data", age["text"], "New plans use old costs and speeds.", None, "Add newer records", "/add")
    rank = {"critical": 0, "warning": 1, "recommendation": 2, "info": 3}
    todo.sort(key=lambda x: rank[x["tone"]])
    want = [x for x in (*ORDER.get(role, USUAL), *USUAL, "late", "rejects", "stops") if x in kpi]
    return an._clean({"kpis": [kpi[x] for x in dict.fromkeys(want)][:LIMIT], "attention": todo[:LIMIT], "more": max(0, len(todo) - LIMIT), "soon": sorted(soon, key=lambda x: x["on"])[:4], "freshness": age, "data_type": ds.data_type, "today": today.isoformat(), "has_plants": bool(ps)})
