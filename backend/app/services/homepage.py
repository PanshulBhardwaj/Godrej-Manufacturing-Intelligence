"""The first page: at most five figures and the few things that need someone now.

Every figure comes from the same services as its detailed page and says what it covers. A part the person may not open is left out,
and a part without records says so; nothing is filled in."""
from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import CustomerOrder, Decision, Destination, OrderInbox, Product
from . import analytics as an
from . import bizcal, demand, orderstate, plain, planner, roi, savings, severity, timetable
from .allocation import inr

W = {
    "output": ("Production against plan", "योजना के मुकाबले उत्पादन"), "health": ("Plant health", "प्लांट की हालत"), "approvals": ("Pending approvals", "बाकी मंज़ूरी"), "savings": ("Estimated annual opportunity", "सालाना बचत का अनुमान"), "risk": ("Orders at risk", "जोखिम वाले ऑर्डर"),
    "late": ("Late orders", "देर वाले ऑर्डर"), "rejects": ("Rejects", "रिजेक्ट"), "stops": ("Machine downtime", "मशीन बंद"),
    "out_t": ("{a} to {b}", "{a} से {b}"), "up": ("{n} points higher than the 28 days before", "पिछले 28 दिनों से {n} अंक ऊपर"), "down": ("{n} points lower than the 28 days before", "पिछले 28 दिनों से {n} अंक नीचे"), "same": ("Same as the 28 days before", "पिछले 28 दिनों जैसा"),
    "h_v": ("{n} of {m} on track", "{m} में से {n} ठीक"), "h_t": ("Needs attention: {a}", "मदद चाहिए: {a}"), "h_w": ("Keep an eye on: {a}", "नज़र रखें: {a}"), "h_g": ("No plant stands out", "किसी प्लांट में बड़ी समस्या नहीं"),
    "s_t": ("Largest identified opportunity. Not yet validated by finance", "सबसे बड़ा पहचाना गया मौका। वित्त ने अभी नहीं जाँचा"),
    "r_v": ("{n} of {m} open", "{m} खुले में से {n}"), "r_overdue": ("{n} overdue", "{n} की तारीख निकली"), "r_delayed": ("{n} delayed", "{n} देर से"), "r_risk": ("{n} at risk", "{n} जोखिम में"), "r_soon": ("{n} due soon", "{n} जल्द देना है"), "r_unknown": ("{n} without a plan", "{n} बिना योजना के"), "r_ok": ("All are on track by their plans", "सभी अपनी योजना के हिसाब से समय पर"), "r_0": ("No open orders", "कोई खुला ऑर्डर नहीं"),
    "capacity": ("Line time booked", "लाइन का बुक समय"), "materials": ("Material shortages", "सामान की कमी"), "unplanned": ("Orders without a plan", "बिना योजना के ऑर्डर"), "spend": ("Production cost", "उत्पादन खर्च"), "verified": ("Verified savings", "जाँची हुई बचत"), "exposure": ("Cost of orders at risk", "जोखिम वाले ऑर्डर की लागत"),
    "c_t": ("Next 7 days. {h} hours are still free", "अगले 7 दिन। {h} घंटे खाली हैं"), "m_t": ("{n} short, {m} below the point to order again", "{n} कम, {m} दोबारा मँगाने के स्तर से नीचे"), "m_0": ("Enough for the approved orders", "मंज़ूर ऑर्डर के लिए काफ़ी"), "u_t": ("{a} not planned, {b} wait for approval", "{a} की योजना नहीं, {b} मंज़ूरी के इंतज़ार में"),
    "sp_t": ("{a} to {b}", "{a} से {b}"), "v_0": ("Nothing yet", "अभी कुछ नहीं"), "v_t0": ("Finance has not verified a saving", "वित्त ने अभी कोई बचत नहीं जाँची"), "v_t": ("After costs, from {n} finished projects", "खर्च घटाकर, {n} पूरे काम से"), "e_t": ("Delivered cost of {n} orders that are overdue, delayed or at risk", "देर वाले या जोखिम वाले {n} ऑर्डर की लागत"),
}
LIMIT, EACH = 5, 2      # alerts shown at first, and of one kind among them
ORDER = {      # which figures come first for whom. What a person may not open never appears, whatever this says
    "Plant Manager": ("output", "capacity", "risk", "materials", "approvals", "health", "late", "rejects", "stops"), "Operations Manager": ("capacity", "late", "unplanned", "health", "savings", "output", "stops", "rejects", "risk"),
    "CEO / Executive": ("output", "spend", "verified", "exposure", "approvals"),
    "Finance Manager": ("savings", "approvals", "output", "health", "rejects")}
USUAL = ("output", "health", "approvals", "savings", "risk")


def waiting(orders: int, proposals: int, lang: str = "en") -> str:
    if lang == "hi":
        return f"{orders} ऑर्डर · {proposals} प्रस्ताव"
    return f"{orders} {'order' if orders == 1 else 'orders'} · {proposals} {'proposal' if proposals == 1 else 'proposals'}"


def _orders(db: Session, ds_id: int, today: date, why: dict[int, str]) -> list[dict]:
    C = CustomerOrder
    rows = db.execute(orderstate.open_orders(db, ds_id).add_columns(Product.name, Destination.name).join(Product, Product.id == C.product_id).join(Destination, Destination.id == C.destination_id)).all()
    out = [{"id": o.id, "title": f"{o.quantity:,} {prod} to {city}", "due": o.due_date, "status": o.status, "cost": ((o.result or {}).get("plan") or {}).get("landed"), "state": orderstate.view(o, today, why)} for o, prod, city in rows]
    return sorted(out, key=lambda o: o["due"] or date.max)


def build(db: Session, f: an.Filters, role: str, lang: str = "en", may=lambda p: True, people: bool = True) -> dict:
    t = lambda k, **v: W[k][lang == "hi"].format(**v)
    ds, today, sev = an.resolve_dataset(db, f.dataset_id), bizcal.today(), severity.levels(db)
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
            k("output", f"{a:.1f}%", t("out_t", a=plain.long_day(last - timedelta(days=27), lang), b=plain.long_day(last, lang)), "good" if a >= 95 else sev["plant_output"], "/overview", a,
              change=None if d is None else t("same") if d == 0 else t("up" if d > 0 else "down", n=f"{abs(d):.1f}"), change_dir=None if d is None else (d > 0) - (d < 0))
        c = now[now.total_cost.notna()]
        if role in ORDER and "spend" in ORDER[role] and may("profit/summary") and len(c):
            k("spend", plain._inr(float(c.total_cost.sum()), lang), t("sp_t", a=plain.long_day(last - timedelta(days=27), lang), b=plain.long_day(last, lang)), "info", "/profit", float(c.total_cost.sum()))
    R = planner.load(db, ds.id) if may("schedule") or may("approvals") or may("materials") else None
    fits = orderstate.clashes(db, ds.id, f.scope, R) if may("schedule") or may("approvals") else []
    if may("schedule"):
        b = timetable.board(db, ds.id, None, today, 7, f.scope, R)
        op, us = sum(l["minutes_open"] for p in b["plants"] for l in p["lines"]), sum(l["minutes_used"] for p in b["plants"] for l in p["lines"])
        if op:
            k("capacity", f"{us / op * 100:.0f}%", t("c_t", h=f"{(op - us) / 60:,.0f}"), "warning" if us / op > .9 else "good", "/schedule", us / op)
        for x in fits:
            need(f"fit{x['kind']}{x['order_id']}-{x['plant_id']}-{x['when']}", sev["material_short" if x["kind"] == "material" else "order_risk"], {"time": "An approved order no longer fits the schedule", "people": "Too few people for approved work", "material": "Material runs short for approved work"}[x["kind"]], short(x["plant"]), x["text"], "It will be late if nothing is changed.", plain.long_day(date.fromisoformat(x["when"][:10]), "en"), "Look at the schedule" if x["kind"] != "material" else "Look at the materials", "/schedule" + ("?tab=materials" if x["kind"] == "material" else ""))
        m = timetable.materials(db, ds.id, f.scope, False, R)
        if m["rows"]:
            k("materials", str(m["short"]), t("m_t", n=m["short"], m=m["below_reorder"]) if m["short"] or m["below_reorder"] else t("m_0"), sev["material_short"] if m["short"] else "warning" if m["below_reorder"] else "good", "/schedule?tab=materials", m["short"])
    known = [p for p in ps if p["light"] != "none"]
    if known:
        bad, eye = [p for p in known if p["light"] == "help"], [p for p in known if p["light"] == "watch"]
        k("health", t("h_v", n=sum(p["light"] == "good" for p in known), m=len(known)), t("h_t", a=", ".join(short(p["name"]) for p in bad)) if bad else t("h_w", a=", ".join(short(p["name"]) for p in eye)) if eye else t("h_g"), (severity.worst(sev[f"plant_{x['area']}"] for p in bad for x in p["areas"] if x["light"] == "help") or "warning") if bad else "warning" if eye else "good", "/my-plants", len(bad))
    for key in ("late", "rejects", "stops"):
        if may("root-cause"):
            x = plain.tile(db, f, key, lang, may)
            if x["big"]:
                k(key, x["big"], f"{x['text']}. {x['more'] or ''}".strip(), "info", x["to"], x.get("value"))
    if may("approvals"):
        no = _orders(db, ds.id, today, orderstate.reasons(fits))
        dec = [d for d in db.scalars(select(Decision).where(Decision.dataset_id == ds.id, Decision.status == "proposed")) if people or d.category != "manpower"]
        wait = [o for o in no if o["status"] == "proposed"]
        n = len(wait) + len(dec)
        k("approvals", f"{n}", waiting(len(wait), len(dec), lang), sev["approvals"] if n else "good", "/approvals", n)
        risk, count = [o for o in no if o["state"]["trouble"]], {k: sum(o["state"]["key"] == k for o in no) for k in orderstate.LABEL}
        k("risk", t("r_v", n=len(risk), m=len(no)) if no else "0", (" · ".join(t(f"r_{x}", n=count[x]) for x in ("overdue", "delayed", "risk", "soon", "unknown") if count[x]) or t("r_ok")) if no else t("r_0"), severity.worst(sev[f"order_{o['state']['key']}"] for o in risk) or "good", "/allocation?tab=saved", len(risk))
        price = [o["cost"] for o in no if o["state"]["trouble"] and o["cost"]]
        if no:
            k("exposure", plain._inr(sum(price), lang) if price else "₹0", t("e_t", n=len(price)), "warning" if price else "good", "/allocation?tab=saved", sum(price))
        box = db.scalar(select(func.count(OrderInbox.id)).where(OrderInbox.dataset_id == ds.id, OrderInbox.order_id.is_(None), OrderInbox.status.in_(("needs_information", "cannot_fulfil")))) or 0
        k("unplanned", str(box + len(wait)), t("u_t", a=box, b=len(wait)), "warning" if box else "good", "/allocation" if box else "/approvals", box + len(wait))
        known = {x["order_id"] for x in fits} if may("schedule") else set()               # these are already listed with the line or the material
        for o in no:
            st, open_ = o["state"]["key"], o["status"] != "approved"
            if st in orderstate.TROUBLE and not (st == "risk" and o["id"] in known):
                what = {"overdue": "Order can no longer be approved" if open_ else "Order overdue", "delayed": "Delivery expected late", "risk": "Delivery at risk"}[st]
                need(f"order{o['id']}", sev[f"order_{st}"], f"{what}: {o['title']}", "Orders", o["state"]["reason"], {"overdue": "The customer date is missed.", "delayed": "The customer date will be missed by this plan.", "risk": "It will be late if nothing is changed."}[st],
                     plain.long_day(o["due"], "en"), ("Make a new plan" if st == "overdue" else "Decide on it") if open_ else "Check the plant", f"/approvals?focus=order{o['id']}&ds={ds.id}" if open_ else "/allocation?tab=saved")
            elif st == "soon" and open_:
                need(f"order{o['id']}", sev["order_waiting"], f"Approval needed soon: {o['title']}", "Orders", o["state"]["reason"], "It can be late if nobody decides.", plain.long_day(o["due"], "en"), "Decide on it", f"/approvals?focus=order{o['id']}&ds={ds.id}")
        if dec:
            big = max(dec, key=lambda d: savings.view(d)["per_year"] or 0)
            y = savings.view(big)["per_year"]
            need("decisions", sev["approvals"], f"{len(dec)} proposal{'' if len(dec) == 1 else 's'} awaiting approval", "Approvals", f"The largest: {big.title}.", f"About {inr(y)} a year. An estimate." if y else "No amount is known yet.", None, "Review the proposals", "/approvals")
        for o in no:
            if o["status"] == "approved" and o["due"] and o["due"] >= today and o["due"] <= today + timedelta(days=30):
                soon.append({"on": o["due"].isoformat(), "what": f"Deliver {o['title']}", "to": "/allocation?tab=saved"})
        for d in db.scalars(select(Decision).where(Decision.dataset_id == ds.id, Decision.status.in_(("approved", "in_progress")), Decision.due_date.is_not(None))):
            if d.category == "manpower" and not people:
                continue
            if d.due_date < today:
                need(f"action{d.id}", sev["action_overdue"], f"Approved work overdue: {d.title}", "Approved work", f"It was due on {plain.long_day(d.due_date, 'en')}.", "The expected result is delayed.", plain.long_day(d.due_date, "en"), "Update it", "/decisions")
            elif d.due_date <= today + timedelta(days=30):
                soon.append({"on": d.due_date.isoformat(), "what": f"Finish: {d.title}", "to": "/decisions"})
    if may("savings"):
        s = savings.stages(db, f, people)["stages"][0]
        if s["value"]:
            k("savings", plain._inr(s["value"], lang), t("s_t"), "recommendation", "/profit", s["value"])
    if may("roi") and role == "CEO / Executive":
        v = roi.report(db, ds.id, people)["verified"]
        k("verified", plain._inr(v["net"], lang) if v["count"] else t("v_0"), t("v_t", n=v["count"]) if v["count"] else t("v_t0"), "info" if not v["count"] else "good" if v["net"] >= 0 else "critical", "/evidence?tab=savings", v["net"])
    if may("stock"):
        s = demand.stock(db, ds.id)
        if s.get("enough"):
            low = [i for i in s["items"] if i["status"] == "urgent"]
            if s["count_state"] == "stale":
                gone = [i for i in low if i["forecast"] == "past"]
                need("stock", sev["inventory_old"], "Inventory update required", "Inventory", f"The last count is from {plain.long_day(s['counted'], 'en')}, {s['count_age_days']} days ago.", (f"By that count, {gone[0]['item']} ran out around {plain.long_day(gone[0]['runs_out'], 'en')}." if gone else "Stock today is not known."), None, "Load a new count", "/demand")
            elif low:
                need("stock", sev["stock_out"], f"{low[0]['item']} runs out before new stock can arrive", "Inventory", f"Restocking takes about {low[0]['lead_days']:.0f} days.", f"Expected to run out around {plain.long_day(low[0]['runs_out'], 'en')}.", plain.long_day(low[0]["runs_out"], "en"), "Order or make more", "/demand")
                soon += [{"on": i["runs_out"], "what": f"{i['item']} is expected to run out", "to": "/demand"} for i in low if i["forecast"] == "ahead"]
    for p in plain.problems(ps):
        need(f"plant{p['plant_id']}{p['area']}", sev[f"plant_{p['area']}"] if p["light"] == "help" else severity.below(sev[f"plant_{p['area']}"]), f"{short(p['plant'])}: {p['title']}", short(p["plant"]), plain.say("why_cost", lang) + "." if p["area"] == "cost" else f"{p['text']}.", p.get("others_text") and f"{p['others_text']}.", None, "Investigate", f"/problems/{p['plant_id']}/{p['area']}")
    if age["state"] in ("stale", "none"):
        need("age", sev["data_old"], "Production data outdated" if age["to"] else "No usable production data", "Data", age["text"], "New plans use old costs and speeds.", None, "Add newer records", "/add")
    seen: dict[str, int] = {}
    for x in todo:                                                                     # many of one kind must not hide the others among the first five
        g = re.match(r"[a-z]+", x["key"])[0]
        seen[g] = x["turn"] = seen.get(g, 0) + 1
    todo.sort(key=lambda x: (severity.LEVELS.index(x["tone"]), x.pop("turn") > EACH))
    want = [x for x in (*ORDER.get(role, USUAL), *USUAL, "late", "rejects", "stops") if x in kpi]
    return an._clean({"kpis": [kpi[x] for x in dict.fromkeys(want)][:LIMIT], "attention": todo[:LIMIT], "rest": todo[LIMIT:], "more": max(0, len(todo) - LIMIT), "soon": sorted(soon, key=lambda x: x["on"])[:4], "freshness": age, "data_type": ds.data_type, "today": today.isoformat(), "has_plants": bool(ps)})
