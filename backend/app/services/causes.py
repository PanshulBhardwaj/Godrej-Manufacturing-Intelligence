"""Turns the records into findings and says how strong the evidence is. Fixed rules only: a language model never sets or raises a level.

confirmed    a plain count, or: the record states the cause, a second record with the same number agrees, and such a match is not common anyway
strong       the people on site recorded the cause for most of it, or records are linked by a number and the link clearly matters
possible     same plant, machine or product and the right time, but no number that links the records; or the cause is recorded for only a part
correlation  two figures move together. That alone never shows a cause
insufficient too few records to say anything
unknown      no reason is recorded
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import PurchaseRecord
from . import analytics as an
from . import impact
from . import rootcause as rc

STATUS = {"confirmed": "Confirmed by records", "strong": "Strongly supported by evidence", "possible": "Possible contributing factor", "correlation": "Correlation only", "insufficient": "Insufficient evidence", "unknown": "Unknown"}
MEANS = {"confirmed": "The records themselves show it.", "strong": "The cause is recorded for most of it, or records with the same number support it.", "possible": "Place and time fit, but nothing proves the link.", "correlation": "Two figures move together. This does not show a cause.", "insufficient": "There are too few records to say anything.", "unknown": "No reason is recorded."}
RULES = {"unexplained": 0.30, "machine_share": 0.20, "repeat": 3, "repeat_days": 30, "ratio": 1.25, "rise": 0.15, "min_records": 5}       # an automation may change these
POINTS = {"confirmed": 15, "strong": 12, "unknown": 10, "possible": 8, "correlation": 3, "insufficient": 0}
PRIORITY = "Up to 30 points for its share of the whole problem, 15 for the gap to the other plants, 15 for how often it happens, 15 for severity, 15 for the strength of the evidence, 10 for the money. High from 60, medium from 35."

pc = lambda v, n=1: "–" if v is None else f"{v * 100:.{n}f}%"
n0 = lambda v: f"{v:,.0f}"
day = lambda d: f"{d.day} {d:%b %Y}"
UNIT = {"downtime": lambda v: f"{v:,.0f} {'hour' if round(v) == 1 else 'hours'}", "delivery": lambda v: f"{v:,.0f} late {'order' if round(v) == 1 else 'orders'}", "quality": lambda v: f"{v:,.0f} rejected {'unit' if round(v) == 1 else 'units'}"}
WHAT = {"downtime": "downtime", "delivery": "late orders", "quality": "rejected units"}


def two_rates(a, n, b, m) -> float:
    """How many standard errors two shares are apart."""
    if min(n, m) <= 0:
        return 0.0
    q = (a + b) / (n + m)
    s = math.sqrt(q * (1 - q) * (1 / n + 1 / m)) if 0 < q < 1 else 0.0
    return (a / n - b / m) / s if s else 0.0


def together(x, y) -> dict | None:
    """Correlation of two series, only from 12 pairs, with the chance that it is an accident (Fisher)."""
    d = pd.DataFrame({"x": list(x), "y": list(y)}).dropna()
    if len(d) < 12 or d.x.std() == 0 or d.y.std() == 0:
        return None
    r = float(d.x.corr(d.y))
    z = math.atanh(max(-.9999, min(.9999, r))) * math.sqrt(len(d) - 3)
    return {"r": r, "n": len(d), "p": math.erfc(abs(z) / math.sqrt(2)), "clear": abs(r) >= .3 and math.erfc(abs(z) / math.sqrt(2)) < .01}


def _finding(key, dom, kind, title, status, why, *, plant=None, plant_id=None, subject=None, dates=(None, None), n=0, query=None, calc=(), baseline=None, limits=(), next_=None, amount=0.0, share=None, ratio=None, severe=None, measure=None, text=()):
    return {"key": key, "domain": dom, "kind": kind, "title": title, "status": status, "status_label": STATUS[status], "why": why, "plant": plant, "plant_id": plant_id, "subject": subject or {}, "from": dates[0], "to": dates[1], "records": n, "query": query, "text": list(text), "calculations": list(calc), "baseline": baseline, "limits": [x for x in limits if x], "next": next_,
            "amount": amount, "unit": rc.DOMAINS[dom][1] if dom in rc.DOMAINS else None, "share": share, "ratio": ratio, "severe": severe, "measure": measure, "money": None}


def _span(e: pd.DataFrame) -> tuple:
    return (str(e.day.min().date()), str(e.day.max().date())) if len(e) else (None, None)


def _severe(e: pd.DataFrame) -> float | None:
    x = e[e.severity.notna() & (e.amount > 0)] if "severity" in e else e.iloc[0:0]
    return float(x.amount[x.severity.isin(["High", "Critical"])].sum() / x.amount.sum()) if len(x) and x.amount.sum() else None


NEXT = {
    "downtime": {"none": "Ask the shift supervisors to write down the reason of every stoppage for two weeks, starting with this machine or line.", "failure": "Have maintenance inspect the part that fails, and compare its age and service history with the same machine elsewhere.", "maintenance": "Compare the maintenance plan with the stops: is it done too often, or too late?", "material": "Check the stock and the delivery dates of the materials for these stops.", "planned": "Time a few changeovers and compare the steps with the best plant.", "": "Talk to the people on that line and check whether the recorded reason is right."},
    "delivery": {"none": "Ask dispatch to record a reason for every late order, starting with this plant.", "machine": "Look at the stoppages of the production orders behind these orders.", "material": "Compare the promised and actual receipt dates of the materials.", "quality": "Check how long rework holds these orders back.", "supplier": "Speak with the supplier about its delivery dates.", "": "Follow five of these orders from order to delivery and note where the time was lost."},
    "quality": {"none": "Ask the quality lab to record the kind of defect on every inspection.", "machine": "Check the settings and the condition of the machine that made these batches.", "material": "Test the incoming material of the affected batches.", "supplier": "Trace the material lots of the affected batches to the supplier.", "": "Take samples from a good and a bad batch and compare the process settings."},
}


def _next(dom: str, tags) -> str:
    return next((NEXT[dom][t] for t in ("none", *NEXT[dom]) if t in tags), NEXT[dom][""])


def _rate_text(dom: str, share, other) -> str | None:
    if share is None:
        return None
    w = {"downtime": "of planned hours", "delivery": "of orders", "quality": "of units made"}[dom]
    n = 2 if dom == "quality" else 1
    return f"{pc(share, n)} {w}" + (f", against {pc(other, n)} at the other plants on the same products" if other is not None else "") + "."


def of_plant(dom: str, x: pd.DataFrame, e: pd.DataFrame, plant_id: int, T: dict, mix: pd.DataFrame) -> list[dict]:
    """Findings about one subject at one plant. `x`: its production records; `mix`: the sums of all plants per product."""
    y = e[e.plant_id == plant_id]
    if x.empty and y.empty:
        return []
    name = (x if len(x) else y).plant.iloc[0]
    ex, u, out = rc.explained(x, y, dom, False), UNIT[dom], []
    other = rc.same_products(mix, plant_id)
    ratio = ex["share"] / other if ex["share"] and other else None
    base = _rate_text(dom, ex["share"], other)
    q = lambda **k: {"kind": dom, "plant_ids": [plant_id], "only": "problem", **k}
    whole = (str(x.date.min().date()), str(x.date.max().date())) if len(x) else _span(y)
    M = lambda **k: {"domain": dom, "plant_id": plant_id, **k}
    w = WHAT[dom]
    bad = y[y.amount > 0]
    # 1. what nobody can explain
    if ex["total"] and ex["unexplained_share"] is not None and ex["unexplained_share"] >= T["unexplained"]:
        miss = bad[~bad.known]
        top = None
        if dom == "downtime" and len(miss) and miss.machine_id.notna().any():
            g = miss[miss.machine_id.notna()].groupby("machine").agg(h=("amount", "sum"), n=("amount", "size")).sort_values("h", ascending=False)
            top = f"Most of the recorded stops without a reason are at {g.index[0]}: {g.n.iloc[0]} stops, {g.h.iloc[0]:,.0f} hours."
        gone = ex["total"] - min(ex["detailed"], ex["total"])
        out.append(_finding(f"{dom}:unexplained:{plant_id}", dom, "unexplained", f"{pc(ex['unexplained_share'], 0)} of {w} at {name} {'has' if dom == 'downtime' else 'have'} no recorded reason", "unknown", "A missing reason proves nothing. It does not mean that maintenance, operators, suppliers or managers are responsible.", plant=name, plant_id=plant_id, dates=whole, n=len(x), query=q(missing=True), amount=ex["unexplained"], share=ex["unexplained_share"], ratio=ratio, severe=_severe(miss),
                            text=[f"{u(ex['unexplained'])} of {n0(ex['total'])} cannot be explained.", *([f"For {u(gone)} there is no detailed record at all."] if gone > max(1, .02 * ex["total"]) else []), *([top] if top else [])], calc=[f"{n0(ex['total'])} in total − {n0(ex['explained'])} with a reason = {n0(ex['unexplained'])}"], baseline=base, limits=[ex["conflict"], None if len(y) else "No detailed records are loaded for this plant."], next_=NEXT[dom]["none"], measure=M(what="unexplained")))
    # 2. the reason people recorded most
    k = bad[bad.known]
    if len(k) >= T["min_records"]:
        g = k.groupby("reason").amount.agg(["sum", "size"]).sort_values("sum", ascending=False)
        r, amt, cnt = g.index[0], float(g["sum"].iloc[0]), int(g["size"].iloc[0])
        tags, part = k.tags[k.reason == r].iloc[0], amt / ex["total"] if ex["total"] else None
        in_det = amt / float(bad.amount.sum())
        level = "insufficient" if cnt < T["min_records"] else "strong" if ex["explained"] / ex["total"] >= .7 else "possible"
        if part and "vague" not in tags:
            out.append(_finding(f"{dom}:reason:{plant_id}:{int(k.reason_id[k.reason == r].iloc[0])}", dom, "reason", f"{r} is the reason recorded most for {w} at {name}", level, {"strong": "People on site recorded this reason, and most of the total has a reason.", "possible": f"People on site recorded this reason. But only {pc(ex['explained'] / ex['total'], 0)} of all {w} has any reason, so the picture could change.", "insufficient": f"Only {cnt} records name it."}[level],
                                plant=name, plant_id=plant_id, subject={"reason": r}, dates=_span(k), n=cnt, query=q(reason_id=int(k.reason_id[k.reason == r].iloc[0])), amount=amt, share=part, ratio=ratio, severe=_severe(k[k.reason == r]), text=[f"{cnt} records, {u(amt)}. That is {pc(in_det, 0)} of the {w} with a detailed record, and {pc(part, 0)} of all {w} at this plant."], calc=[f"{n0(amt)} ÷ {n0(float(bad.amount.sum()))} = {pc(in_det)}"],
                                baseline=base, limits=["One record is one person's judgement. Nobody has checked it here."], next_=_next(dom, tags), measure=M(what="reason", reason_id=int(k.reason_id[k.reason == r].iloc[0]), reason=r)))
    # 3. where it is concentrated
    if dom == "downtime" and len(y) >= T["min_records"]:
        for m in [m for m in _machines(y) if m["share"] >= T["machine_share"] and m["n"] >= T["min_records"]][:2]:
            z = y[y.machine_id == m["id"]]
            out.append(_finding(f"downtime:machine:{plant_id}:{m['id']}", dom, "machine", f"{m['name']} loses the most hours at {name}" if m["rank"] == 1 else f"{m['name']} is second in lost hours at {name}", "confirmed", "Added up from the stoppage records. It shows where time is lost, not why.", plant=name, plant_id=plant_id, subject={"machine_id": m["id"], "machine": m["name"]}, dates=_span(z), n=m["n"], query=q(machine_id=m["id"]), amount=m["sum"], share=m["share"], ratio=m["share"] * m["of"], severe=_severe(z),
                                text=[f"{m['n']} stops, {m['sum']:,.0f} hours. That is {pc(m['share'], 0)} of all recorded stoppage time, and the plant has {m['of']} machines on record.", *([f"Recorded most: {m['reason']}."] if m["reason"] else [])], calc=[f"{m['sum']:,.1f} h ÷ {float(y.amount.sum()):,.1f} h = {pc(m['share'])}"], baseline=f"With equal shares, each machine would have {pc(1 / m['of'], 0)}.", limits=["A machine that runs more hours also stops more. Running hours of single machines are not on record." if not m["hpd"] else None], next_=_next(dom, k.tags[(k.machine_id == m["id"])].iloc[0] if (k.machine_id == m["id"]).any() else ("none",)), measure=M(what="machine", machine_id=m["id"], machine=m["name"])))
        # the same failure again and again
        f = y[y.machine_id.notna() & y.known & y.is_fail]
        reps = []
        for (mid, r), g in f.groupby(["machine_id", "reason"]):
            t = g.start_at.sort_values()
            best = int((t.searchsorted(t + pd.Timedelta(days=T["repeat_days"]), side="right") - np.arange(len(t))).max())          # most stops inside any window
            if best >= T["repeat"]:
                reps.append((float(g.amount.sum()), best, mid, r, g))
        for amt, best, mid, r, g in sorted(reps, key=lambda v: -v[0])[:2]:
            part = g.failure.dropna().mode()
            out.append(_finding(f"downtime:repeat:{plant_id}:{int(mid)}:{int(g.reason_id.iloc[0])}", dom, "repeat", f"{g.machine.iloc[0]} at {name} keeps stopping for the same reason: {r[0].lower() + r[1:]}", "confirmed" if part.empty or g.failure.notna().mean() < .6 else "strong", "Every stop and its reason is on record." + (" The part that failed is named on most of them, which points to one lasting fault." if len(part) and g.failure.notna().mean() >= .6 else " Why it comes back is not recorded."), plant=name, plant_id=plant_id, subject={"machine_id": int(mid), "machine": g.machine.iloc[0], "reason": r}, dates=_span(g), n=len(g),
                                query=q(machine_id=int(mid), reason_id=int(g.reason_id.iloc[0])), amount=amt, share=amt / float(y.amount.sum()), ratio=best / T["repeat"], severe=_severe(g), text=[f"{len(g)} times, {amt:,.0f} hours, up to {best} times within {T['repeat_days']} days.", *([f"Part named most often: {part.iloc[0]} ({int((g.failure == part.iloc[0]).sum())} of {len(g)} records)."] if len(part) else [])], calc=[f"most stops with this reason inside any {T['repeat_days']} days: {best}"], baseline=f"A finding starts at {T['repeat']} times.", limits=["A repeated failure shows that the repair did not last. It does not show whether part, repair or use is at fault."], next_=NEXT[dom]["failure"], measure=M(what="machine", machine_id=int(mid), machine=g.machine.iloc[0])))
    # 4. products that do worse here than the same product elsewhere
    a, b = rc.AGG[dom]
    me, rest = (v.groupby("product_id")[[a, b]].sum() for v in (mix[mix.plant_id == plant_id], mix[mix.plant_id != plant_id]))
    worst = []
    for pid in me.index:
        n, m = float(me[b][pid]), float(rest[b][pid]) if pid in rest.index else 0
        if n > 0 and m > 0 and rest[a][pid] > 0:
            r1, r2 = me[a][pid] / n, rest[a][pid] / m
            clear = two_rates(me[a][pid], n, rest[a][pid], m) >= 2.5 if dom == "delivery" else True
            if r1 / r2 >= T["ratio"] and clear:
                worst.append(((r1 - r2) * n, pid, r1, r2, n))
    if worst:
        over, pid, r1, r2, n = max(worst)
        pn, d2 = mix["product"][mix.product_id == pid].iloc[0], 2 if dom == "quality" else 1
        head = {"downtime": f"Machines at {name} stop more while making {pn} than at other plants", "delivery": f"{pn} is late more often at {name} than at other plants", "quality": f"{pn} is rejected more often at {name} than at other plants"}[dom]
        out.append(_finding(f"{dom}:product:{plant_id}:{int(pid)}", dom, "product", head, "confirmed", "Counted from production records of the same product. So the product itself is not the reason. What is different at this plant is not recorded here.", plant=name, plant_id=plant_id, subject={"product_id": int(pid), "product": pn}, dates=whole, n=int(mix.rows[(mix.plant_id == plant_id) & (mix.product_id == pid)].iloc[0]), query=q(product_id=int(pid)), amount=float(over), share=float(over / ex["total"]) if ex["total"] else None, ratio=float(r1 / r2),
                            text=[f"{pc(r1, d2)} here, {pc(r2, d2)} elsewhere. That is {u(over)} more than the other plants would have had.", *([f"The same is true for {len(worst) - 1} more {'product' if len(worst) == 2 else 'products'} here, so look at the plant before the product."] if len(worst) > 1 else [])], calc=[f"({pc(r1, d2)} − {pc(r2, d2)}) × {n0(n)} = {n0(over)}"], baseline=f"The same product at the other plants: {pc(r2, d2)}.", next_="Compare how the two plants make this product: machine, settings, material and shift.", measure=M(what="product", product_id=int(pid), product=pn)))
    if dom == "quality" and len(k) >= T["min_records"]:
        out += _defects(name, plant_id, y, bad, T, q, M)
    if dom == "downtime" and len(bad):
        # a machine whose stops nobody explains
        g = bad[bad.machine_id.notna()].groupby("machine_id").agg(n=("amount", "size"), un=("known", lambda s: int((~s).sum())), h=("amount", "sum"), name=("machine", "first"))
        g = g[(g.un >= 5) & (g.un >= .4 * g.n)]
        for mid, r in g.sort_values("un", ascending=False).head(1).iterrows():
            z = bad[(bad.machine_id == mid) & ~bad.known]
            out.append(_finding(f"downtime:unexplained_machine:{plant_id}:{int(mid)}", dom, "unexplained_machine", f"{r['name']} at {name} often stops without a recorded reason", "unknown", "No reason is recorded for these stops. That proves nothing about the cause.", plant=name, plant_id=plant_id, subject={"machine_id": int(mid), "machine": r["name"]}, dates=_span(z), n=len(z), query=q(machine_id=int(mid), missing=True), amount=float(z.amount.sum()), share=float(z.amount.sum() / bad.amount.sum()), ratio=float(r.un / r.n / max(.05, (~bad.known).mean())), severe=_severe(z),
                                text=[f"{int(r.un)} of its {int(r.n)} stops have no reason, {float(z.amount.sum()):,.0f} hours."], calc=[f"{int(r.un)} ÷ {int(r.n)} = {pc(r.un / r.n, 0)}"], baseline=f"All machines at the plant: {pc(float((~bad.known).mean()), 0)} of stops without a reason.", next_=NEXT[dom]["none"], measure=M(what="machine", machine_id=int(mid), machine=r["name"])))
    # a reason that is suddenly much more frequent than before
    if len(k):
        end = k.day.max()
        now, old = k[k.day > end - pd.Timedelta(days=rc.WINDOW)], k[(k.day <= end - pd.Timedelta(days=rc.WINDOW)) & (k.day > end - pd.Timedelta(days=3 * rc.WINDOW))]
        weeks = (end - pd.Timedelta(days=rc.WINDOW) - old.day.min()).days + 1 if len(old) else 0
        best = None
        for r, g in now.groupby("reason"):
            was = float((old.reason == r).sum()) * rc.WINDOW / weeks if weeks >= rc.WINDOW else None
            if was is not None and len(g) >= 8 and len(g) >= 1.5 * max(was, 1) and (len(g) - was) / math.sqrt(max(was, 1) * (1 + rc.WINDOW / weeks)) >= 2.5 and (best is None or len(g) / max(was, 1) > best[1]):
                best = (r, len(g) / max(was, 1), g, was)
        if best:
            r, times, g, was = best
            out.append(_finding(f"{dom}:spike:{plant_id}:{int(g.reason_id.iloc[0])}", dom, "spike", f"{r} is recorded {times:.1f} times as often at {name} as before", "confirmed", "Counted from the records, and more than chance explains. It may also mean that people record this reason more carefully now.", plant=name, plant_id=plant_id, subject={"reason": r}, dates=_span(g), n=len(g), query=q(reason_id=int(g.reason_id.iloc[0]), date_from=str(g.day.min().date())), amount=float(g.amount.sum()), share=float(g.amount.sum() / now.amount.sum()), ratio=float(times), severe=_severe(g),
                                text=[f"{len(g)} records in the latest four weeks. The weeks before, it was {was:.0f} in the same time."], calc=[f"{len(g)} ÷ {max(was, 1):.1f} = {times:.1f}"], baseline=f"{was:.0f} in four weeks before.", next_=_next(dom, g.tags.iloc[0]), measure=M(what="reason", reason_id=int(g.reason_id.iloc[0]), reason=r)))
    # 5. getting worse
    t = rc.trend(x, dom) if len(x) else None
    if t and t["clear"] and t["change"] and t["change"] >= T["rise"]:
        out.append(_finding(f"{dom}:rising:{plant_id}", dom, "rising", f"{w[0].upper() + w[1:]} at {name} rose {pc(t['change'], 0)} in four weeks", "confirmed", "Counted from production records, and larger than the usual weekly ups and downs. The cause is not shown by this figure.", plant=name, plant_id=plant_id, dates=(str((x.date.max() - pd.Timedelta(days=rc.WINDOW - 1)).date()), whole[1]), n=int((x.date > x.date.max() - pd.Timedelta(days=rc.WINDOW)).sum()), query=q(date_from=str((x.date.max() - pd.Timedelta(days=rc.WINDOW - 1)).date())),
                            amount=ex["total"] * t["now"] / ex["share"] * rc.WINDOW / max(1, x.date.nunique()) if ex["share"] else 0, share=.25, ratio=1 + t["change"], text=[f"{pc(t['before'], 2)} in the four weeks before, {pc(t['now'], 2)} in the latest four."], calc=[f"{pc(t['now'], 2)} ÷ {pc(t['before'], 2)} − 1 = {pc(t['change'], 0)}"], baseline=f"The four weeks before: {pc(t['before'], 2)}.", next_="Find out what changed at this plant about four weeks ago: product mix, people, material or a repair.", measure=M(what="plant")))
    return out


def _machines(y: pd.DataFrame) -> list[dict]:
    g = y[y.machine_id.notna()].groupby("machine_id").agg(sum=("amount", "sum"), n=("amount", "size"), name=("machine", "first")).sort_values("sum", ascending=False)
    t, out = float(y.amount.sum()), []
    by = {m: s.droplevel(0) for m, s in y[y.machine_id.notna() & y.known].groupby(["machine_id", "reason"]).amount.sum().groupby(level=0)}
    for i, (mid, r) in enumerate(g.iterrows()):
        k = by.get(mid, ())
        out.append({"id": int(mid), "name": r["name"], "sum": float(r["sum"]), "n": int(r.n), "share": float(r["sum"]) / t if t else 0, "of": len(g), "rank": i + 1, "reason": k.idxmax() if len(k) else None, "hpd": None})
    return out


def _defects(name, plant_id, y, bad, T, q, M) -> list[dict]:
    """The same defect again on the same machine, line or product, over several batches."""
    out, k = [], bad[bad.known]
    for by, col, word in (("machine", "machine_id", "machine"), ("line", "line", "line")):
        if k[by].notna().sum() < T["min_records"] or out:
            continue
        rows, seen, total = [], y[y[by].notna()].groupby(col).base.sum(), float(y.base.sum())
        of_reason = k.groupby("reason").amount.sum()
        for (v, r), g in k[k[by].notna()].groupby([col, "reason"]):
            inn = float(seen[v])
            out_, rest = total - inn, float(of_reason[r]) - float(g.amount.sum())
            nb = g.batch.nunique() if g.batch.notna().any() else g.day.nunique()
            if inn > 0 and out_ > 0 and nb >= T["repeat"] and len(g) >= T["min_records"]:
                r1, r2 = float(g.amount.sum()) / inn, rest / out_
                if r2 == 0 or r1 / r2 >= T["ratio"]:
                    rows.append((float(g.amount.sum()) - r2 * inn, v, r, g, r1, r2, nb))
        if rows:
            over, v, r, g, r1, r2, nb = max(rows, key=lambda t: t[0])
            tag = g[by].iloc[0]
            eq = "machine" in g.tags.iloc[0]
            out.append(_finding(f"quality:repeat:{plant_id}:{by}:{v}:{int(g.reason_id.iloc[0])}", "quality", "repeat", f"{r} keeps coming back on {tag} at {name}", "strong" if eq else "possible", ("The lab recorded an equipment defect, and the batches are linked to this machine." if eq else f"Each batch is linked to this {word} by number, and the defect is more frequent there. That the {word} causes it is not proven."), plant=name, plant_id=plant_id, subject={**({"machine_id": int(v), "machine": tag} if by == "machine" else {"line": tag}), "reason": r}, dates=_span(g), n=len(g),
                                query=q(reason_id=int(g.reason_id.iloc[0]), **({"machine_id": int(v)} if by == "machine" else {"line": tag})), amount=float(g.amount.sum()), share=float(g.amount.sum() / bad.amount.sum()), ratio=float(r1 / r2) if r2 else 3.0, severe=_severe(g), text=[f"{nb} batches, {n0(float(g.amount.sum()))} rejected units.", f"{pc(r1, 2)} of the units from this {word} have this defect, {pc(r2, 2)} of all others at the plant."], calc=[f"{pc(r1, 2)} ÷ {pc(r2, 2)} = {r1 / r2:.1f} times" if r2 else "no other case at this plant"], baseline=f"The other {word}s of the plant: {pc(r2, 2)}.",
                                limits=[f"The products made on this {word} can differ from the others. This is not corrected here."], next_=NEXT["quality"]["machine"], measure=M(what="machine" if by == "machine" else "line", reason_id=int(g.reason_id.iloc[0]), reason=r, **({"machine_id": int(v), "machine": tag} if by == "machine" else {"line": tag}))))
    return out


# ---------------- do the three problems hang together? ----------------
def _link(key, title, a, b, status, headline, why, n=0, facts=(), limits=(), finding=None, plant=None, plant_id=None, next_=None):
    return {"key": key, "title": title, "from_domain": a, "to_domain": b, "status": status, "status_label": STATUS[status], "headline": headline, "why": why, "records": n, "facts": list(facts), "limits": [x for x in limits if x], "finding": finding, "plant": plant, "plant_id": plant_id, "next": next_}


def _weekly(p: pd.DataFrame) -> pd.DataFrame:
    """Every plant and week, each compared with the plant's own average, so differences between plants do not look like a link."""
    if p.empty:
        return pd.DataFrame()
    day, week = np.unique(p.date.to_numpy(), return_inverse=True)
    weeks, week_of = np.unique(pd.DatetimeIndex(day).to_period("W").astype(str).to_numpy(dtype=str), return_inverse=True)
    pl, at = np.unique(p.plant_id.to_numpy(), return_inverse=True)
    k, n = at * len(weeks) + week_of[week], len(pl) * len(weeks)
    days = np.bincount(np.unique(k * len(day) + week) // len(day), minlength=n)
    v = {c: p[c].to_numpy(dtype=float) for c in ("scheduled_hours", "maintenance_downtime_hours", "produced_qty", "capacity_available", *{x for d in rc.DOMAINS for x in rc.AGG[d]})}
    ok = {c: ~np.isnan(x) for c, x in v.items()}
    add = lambda c, m: np.bincount(k[m & ok[c]], weights=v[c][m & ok[c]], minlength=n)
    share = lambda a, b, good: np.divide(a, b, out=np.full(n, np.nan), where=good)
    t = pd.DataFrame({"plant_id": np.repeat(pl, len(weeks)), "w": np.tile(weeks, len(pl))})
    for d in rc.DOMAINS:
        a, b = rc.AGG[d]
        both = ok[a] & ok[b]; of = add(b, both)
        t[d] = share(add(a, both), of, of > 0)
    cap, hours = add("capacity_available", ok["capacity_available"]), add("scheduled_hours", ok["scheduled_hours"])
    t["use"] = share(add("produced_qty", ok["capacity_available"]), cap, cap != 0)
    t["maint"] = share(add("maintenance_downtime_hours", ok["maintenance_downtime_hours"]), hours, (hours != 0) & (np.bincount(k[ok["maintenance_downtime_hours"]], minlength=n) > 0))
    t["stops"] = share(add("downtime_hours", ok["downtime_hours"]), hours, hours != 0) - t.maint
    t = t[days >= 4].reset_index(drop=True)
    if len(t):
        c = [x for x in t.columns if x not in ("plant_id", "w")]
        t[c] = t[c].astype(float); t[c] = t[c] - t.groupby("plant_id")[c].transform("mean")
    return t


def _corr_link(key, title, a, b, t, x, y, same, words) -> dict:
    c = together(t[x], t[y]) if len(t) else None
    if c is None:
        return _link(key, title, a, b, "insufficient", "There are too few weeks to compare.", "At least 12 plant weeks with both figures are needed.")
    f = [f"{c['n']} plant weeks compared. Correlation {c['r']:+.2f} (0 means no link, 1 a perfect one)."]
    if not c["clear"]:
        return _link(key, title, a, b, "insufficient", "No clear link shows up in the weekly figures.", "The figures do not move together more than chance would allow.", c["n"], f)
    return _link(key, title, a, b, "correlation", words[0] if (c["r"] > 0) == same else words[1], "Both figures move together from week to week. A third thing could move both, so this shows no cause.", c["n"], f, ["Compared within each plant. Only production records were used."])


def links(db: Session, f: rc.F, p: pd.DataFrame, es: dict, T: dict) -> tuple[list[dict], list[dict]]:
    """Checks eight possible connections. Records are linked by production order, machine or supplier number. Where no number exists, the result stays a possibility or a correlation."""
    out, finds = [], []
    t = _weekly(p)
    D, O, Q = (es.get(k, pd.DataFrame()) for k in ("downtime", "delivery", "quality"))
    # --- stoppages and late orders
    title = "Do stoppages make orders late?"
    done = O[~O.open & O.production_order.notna()] if len(O) else O
    stop = D[D.production_order.notna() & D.is_fail] if len(D) else D
    linked = False
    if len(done) and len(stop):
        po = pd.concat([done[["production_order", "plant_id"]], stop[["production_order", "plant_id"]]]).groupby("production_order").plant_id.nunique()
        wrong = set(po.index[po > 1])                     # one production order at two plants: the link cannot be right
        stop, done = stop[~stop.production_order.isin(wrong)], done[~done.production_order.isin(wrong)]
        h = stop.groupby("production_order").agg(h=("amount", "sum"), first=("start_at", "min"))
        done = done[done.production_order.map(lambda v: True)].join(h, on="production_order")
        done["hit"] = (done.h >= 1) & (done["first"] < done.done + pd.Timedelta(days=1))
        linked = done.hit.sum() >= 10 and (~done.hit).sum() >= 10
        for pid, g in done.groupby("plant_id"):
            name = g.plant.iloc[0]
            covered = D[D.plant_id == pid]
            g = g[g.day.between(covered.day.min(), covered.day.max())]
            says = g[g.late & g.tags.map(lambda v: "machine" in v)]
            both, alone = says[says.hit], says[~says.hit]
            a, n, b, m = int((g.hit & g.late).sum()), int(g.hit.sum()), int((~g.hit & g.late).sum()), int((~g.hit).sum())
            z = two_rates(a, n, b, m) if n >= 10 and m >= 10 else 0
            lim = [f"{len(alone)} more late {'order names' if len(alone) == 1 else 'orders name'} a breakdown, but no machine failure of at least an hour is recorded for {'its' if len(alone) == 1 else 'their'} production order. These records contradict each other and are not counted." if len(alone) else None, f"{len(wrong)} production orders appear at two plants. Their links were left out." if wrong else None]
            facts = ([f"Orders whose production order had machine failures of an hour or more: {a} of {n} late ({pc(a / n)}). All others: {b} of {m} ({pc(b / m)})."] if n and m else [])
            common = n / (n + m) if n + m else 1.0                 # if most orders have such a stop anyway, finding one behind a late order proves little
            more = n > 0 and m > 0 and a / n >= T["ratio"] * b / m      # are such orders late more often at all?
            sure, lvl = common <= .5 and more, "confirmed" if common <= .5 and more else "strong" if more else "possible"
            if len(both) >= T["min_records"]:
                late = int(g.late.sum())
                x = _finding(f"cross:stops_orders:{int(pid)}", "delivery", "cross", f"Machine failures made {len(both)} orders late at {name}" if sure else f"Machine failures {'probably' if more else 'may have'} made {len(both)} orders late at {name}", lvl, "Each of these orders names a breakdown as its reason, and its production order has a machine failure before delivery. Two separate records agree." + ("" if sure else f" But {pc(common, 0)} of all orders have such a failure behind them, on-time orders too. So the match alone is not proof." if common > .5 and more else " But orders with such a failure are not clearly late more often than others. So the match alone is not proof."), plant=name, plant_id=int(pid), subject={"links": "production order"}, dates=_span(both), n=len(both), query={"kind": "delivery", "plant_ids": [int(pid)], "ids": [int(i) for i in both.id[:500]]}, amount=float(len(both)), share=len(both) / late if late else None, ratio=(a / n) / (b / m) if n and b and m else None,
                             text=[f"That is {pc(len(both) / late, 0)} of the {late} late orders with a detailed record.", *facts, f"The stoppages behind them add up to {both.drop_duplicates('production_order').h.sum():,.0f} hours."], calc=["late, reason = breakdown, and machine failures of 1 h or more on the same production order before delivery"], baseline=f"Orders without such a failure: {pc(b / m)} late." if m else None, limits=lim, next_="Protect the production orders with the nearest promised dates when this machine stops, and fix the failure that repeats most.", measure={"domain": "delivery", "plant_id": int(pid), "what": "plant"})
                finds.append(x); out.append(_link("stops_orders", title, "downtime", "delivery", x["status"], x["title"] + ".", x["why"], len(both), x["text"], lim, x["key"], name, int(pid), x["next"]))
            elif z >= 2 and a / n >= T["ratio"] * max(b / m, 1e-9):
                out.append(_link("stops_orders", title, "downtime", "delivery", "strong", f"Orders at {name} are late more often when their production order had a machine failure.", "The records are linked by production order and the difference is larger than chance. The orders do not name the stoppage as the reason.", n, facts, lim, None, name, int(pid), NEXT["delivery"]["machine"]))
            elif n >= 10 and m >= 10:
                out.append(_link("stops_orders", title, "downtime", "delivery", "insufficient", f"At {name}, orders with a machine failure behind them are not clearly later than others.", "The records are linked, but the difference is within chance.", n, facts, lim, None, name, int(pid)))
    if not any(x["key"] == "stops_orders" for x in out):
        near = _near(D, O) if len(D) and len(O) and not linked else None
        out.append(near or _corr_link("stops_orders", title, "downtime", "delivery", t, "downtime", "delivery", True, ("In weeks with more downtime, more orders are late.", "In weeks with more downtime, fewer orders are late.")) if {"downtime", "delivery"} <= set(es) else None)
    # --- stoppages and rejects on the same machine
    title = "Do stoppages cause rejects?"
    q = Q[Q.machine_id.notna() & (Q.base > 0) & ~Q.again] if len(Q) else Q
    s = D[D.machine_id.notna() & (D.is_planned != True)].sort_values("end_at") if len(D) else D  # noqa: E712
    if len(q) >= 40 and len(s) >= 10 and set(q.machine_id) & set(s.machine_id):
        rej = Q.groupby(["plant_id", "product_id", "batch", "stage", "inspected_at"], dropna=False).amount.sum().rename("all").reset_index()
        q = q.merge(rej, on=["plant_id", "product_id", "batch", "stage", "inspected_at"], how="left").sort_values("inspected_at")
        q["rate"] = q["all"] / q.base
        q["machine_id"], s = q.machine_id.astype(int), s.assign(machine_id=s.machine_id.astype(int), stop_end=s.end_at)
        q = pd.merge_asof(q, s[["machine_id", "end_at", "stop_end"]], left_on="inspected_at", right_on="end_at", by="machine_id", tolerance=pd.Timedelta(hours=24))
        q["hit"] = q.stop_end.notna()
        for pid, g in q.groupby("plant_id"):
            g = g.assign(rel=g["rate"] / g.groupby("product_id")["rate"].transform("mean"))
            a, b = g.rel[g.hit].dropna(), g.rel[~g.hit].dropna()
            name = g.plant.iloc[0]
            if min(len(a), len(b)) < 10:
                continue
            se = math.sqrt(a.var() / len(a) + b.var() / len(b))
            d, sig = a.mean() - b.mean(), (a.mean() - b.mean()) / se if se else 0
            facts = [f"{len(a)} inspections within 24 hours after an unplanned stop of the same machine, {len(b)} without one. Reject rate, corrected for the product: {a.mean():.2f} against {b.mean():.2f} times the usual."]
            if sig >= 2.5 and d >= .1:
                eq = Q[(Q.plant_id == pid) & Q.known & Q.tags.map(lambda v: "machine" in v)]
                x = _finding(f"cross:stops_rejects:{int(pid)}", "quality", "cross", f"Rejects at {name} are higher in the day after a machine stops", "possible", "Machine and time fit. But no record says that the stoppage caused the rejects." + ("" if len(eq) else " The lab did not record equipment defects."), plant=name, plant_id=int(pid), subject={"links": "machine and time"}, dates=_span(g), n=len(a), query={"kind": "quality", "plant_ids": [int(pid)], "ids": [int(i) for i in g.id[g.hit][:500]]}, amount=float((g["all"][g.hit] * (1 - b.mean() / a.mean())).sum()), share=None, ratio=float(a.mean() / b.mean()), text=facts, calc=[f"{a.mean():.2f} ÷ {b.mean():.2f} = {a.mean() / b.mean():.2f} times"], baseline="The same products at the same plant without a stop in the 24 hours before.", limits=["Another cause, such as a bad material lot, could stop the machine and spoil the goods."], next_="Inspect the first units after every restart of this machine for two weeks, and record them separately.", measure={"domain": "quality", "plant_id": int(pid), "what": "plant"})
                finds.append(x); out.append(_link("stops_rejects", title, "downtime", "quality", "possible", x["title"] + ".", x["why"], len(a), facts, x["limits"], x["key"], name, int(pid), x["next"]))
            else:
                out.append(_link("stops_rejects", title, "downtime", "quality", "insufficient", f"At {name}, rejects are not clearly higher after a stoppage.", "Machine and time were compared. The difference is small or within chance.", len(a), facts, (), None, name, int(pid)))
    elif {"downtime", "quality"} <= set(es):
        out.append(_corr_link("stops_rejects", title, "downtime", "quality", t, "downtime", "quality", True, ("In weeks with more downtime, more units are rejected.", "In weeks with more downtime, fewer units are rejected.")))
    # --- rework and late orders
    title = "Does rework delay orders?"
    if len(O) and len(Q) and O.production_order.notna().any() and Q.production_order.notna().any():
        w = Q[Q.production_order.notna()].groupby("production_order").agg(rw=("reworked", "sum"), base=("base", "sum"))
        g = O[~O.open & O.production_order.notna()].join(w, on="production_order")
        g = g[g.base > 0]
        g["part"] = g.rw / g.base
        says = g[g.late & g.tags.map(lambda v: "quality" in v)]
        both = says[says.rw > 0]
        facts = [f"{len(says)} late orders name rework or rejection as the reason. For {len(both)} of them, rework is on record for the same production order."]
        if len(g) >= 60:
            cut = g.part.quantile(2 / 3)
            a, b = g[g.part >= cut], g[g.part < cut]
            base = g.groupby("plant_id").late.transform("mean")
            z = (g.late - base)[g.part >= cut].mean() / (g.late - base).std() * math.sqrt(len(a)) if (g.late - base).std() else 0
            facts.append(f"Production orders with the most rework: {pc(a.late.mean())} late. The others: {pc(b.late.mean())}.")
            status = "possible" if len(both) >= T["min_records"] else "correlation" if z >= 3 else "insufficient"
            head = f"{len(both)} late orders name rework, and rework is on record for them." if status == "possible" else "Orders with more rework are late more often." if status == "correlation" else "Orders with more rework are not clearly later than others."
            out.append(_link("rework_orders", title, "quality", "delivery", status, head, {"possible": "The orders name the reason and the production order had rework. But nearly every production order has some rework, so the match proves little.", "correlation": "Larger than chance, but the orders do not name rework as the reason.", "insufficient": "The difference is within chance."}[status], len(g), facts, ["Nearly every production order has some rework, so its presence alone says little."] if (g.rw > 0).mean() > .8 else (), next_=NEXT["delivery"]["quality"] if status != "insufficient" else None))
        else:
            out.append(_link("rework_orders", title, "quality", "delivery", "insufficient", "Too few orders can be linked to an inspection.", "At least 60 orders with the same production order number are needed.", len(g), facts))
    elif {"quality", "delivery"} <= set(es):
        out.append(_link("rework_orders", title, "quality", "delivery", "insufficient", "Orders and inspections cannot be linked.", "Both files need the production order number."))
    # --- suppliers and stoppages
    if "downtime" in es and "cost" in f.data and f.scope is None:
        out.append(_supply(db, f, D, O))
    # --- from production records only
    if "downtime" in es:
        x = t.sort_values(["plant_id", "w"]).assign(nxt=lambda v: v.groupby("plant_id").stops.shift(-1)) if len(t) else t
        out.append(_corr_link("maintenance", "Does maintenance prevent stoppages?", "downtime", "downtime", x, "maint", "nxt", False, ("After weeks with more maintenance, other stoppages are fewer.", "After weeks with more maintenance, other stoppages are more, not fewer.")))
    if "delivery" in es and "capacity" in f.data:
        out.append(_corr_link("capacity", "Do fuller plants deliver late?", "capacity", "delivery", t, "use", "delivery", True, ("In weeks with higher capacity use, more orders are late.", "In weeks with higher capacity use, fewer orders are late.")))
    if "quality" in es:
        out.append(_by_product(p))
        if len(Q) and Q.line.notna().any():
            r = [x for x in finds if x["domain"] == "quality" and x["kind"] == "repeat"]
            out.append(_link("line", "Does the line matter for defects?", "quality", "quality", "possible" if r else "insufficient", "See the repeated defects per machine and line." if r else "No line stands out with one defect.", "Batches are linked to lines by number."))
    qs = {x["key"]: x["query"] for x in finds}
    for x in out:
        if x:
            x["query"] = qs.get(x["finding"])
    order = {k: i for i, k in enumerate(STATUS)}
    return [x for x in sorted((x for x in out if x), key=lambda x: (order[x["status"]], -x["records"]))], finds


def _near(D: pd.DataFrame, O: pd.DataFrame) -> dict | None:
    """No common number: was the same product at the same plant stopped between order and promise?"""
    s = D[(D.is_planned != True) & D.product_id.notna() & (D.amount >= 1)]  # noqa: E712
    g = O[~O.open & O.product_id.notna()]
    if len(s) < 10 or len(g) < 40:
        return None
    days = {k: np.sort(v.day.to_numpy()) for k, v in s.groupby(["plant_id", "product_id"])}
    hit = np.array([(lambda d: d is not None and np.searchsorted(d, np.datetime64(b), side="right") > np.searchsorted(d, np.datetime64(a)))(days.get((pl, pr))) for pl, pr, a, b in zip(g.plant_id, g.product_id, g.created_on, g.promised_on)])
    a, n, b, m = int(g.late[hit].sum()), int(hit.sum()), int(g.late[~hit].sum()), int((~hit).sum())
    if min(n, m) < 20:
        return None
    ok = two_rates(a, n, b, m) >= 2.5 and a / n >= 1.25 * max(b / m, 1e-9)
    return _link("stops_orders", "Do stoppages make orders late?", "downtime", "delivery", "possible" if ok else "insufficient", "Orders are late more often when their product was stopped at the plant before the promised date." if ok else "Orders are not clearly later when their product was stopped.", "Plant, product and time fit, but no number links an order to a stoppage." if ok else "The difference is within chance.", n, [f"With such a stoppage: {a} of {n} late ({pc(a / n)}). Without: {b} of {m} ({pc(b / m)})."], ["Longer orders have more time to meet a stoppage. Add the production order number to both files to be certain."])


def _supply(db: Session, f: rc.F, D: pd.DataFrame, O: pd.DataFrame) -> dict:
    title = "Do late suppliers stop the machines?"
    ds = an.resolve_dataset(db, f.dataset_id)
    b = [(r.promised_date, r.received_date, r.supplier) for r in db.scalars(select(PurchaseRecord).where(PurchaseRecord.dataset_id == ds.id, PurchaseRecord.promised_date.is_not(None), PurchaseRecord.received_date.is_not(None)))]
    m = D[D.known & D.tags.map(lambda v: "material" in v)] if len(D) else D
    late = [x for x in b if x[1] > x[0]]
    if len(m) < 5 or len(late) < 5:
        return _link("supplier_stops", title, "supplier", "downtime", "insufficient", "There are too few records to compare.", "Needs at least five stoppages for missing material and five late deliveries from suppliers.", len(m))
    days = pd.date_range(D.day.min(), D.day.max())
    wait = {d for a, z, _ in late for d in pd.date_range(max(pd.Timestamp(a), days[0]), min(pd.Timestamp(z), days[-1])) if pd.Timestamp(a) <= days[-1]}
    part, usual = float(m.day.isin(wait).mean()), len(wait) / len(days)
    facts = [f"{len(m)} stoppages for missing material. {pc(part, 0)} fell on a day when a supplier's delivery was overdue. On average, {pc(usual, 0)} of all days were such days."]
    if len(O):
        x = O[O.late & O.tags.map(lambda v: "supplier" in v)]
        if len(x):
            facts.append(f"{len(x)} late orders name a supplier as the reason.")
    ok = usual < .9 and part >= usual * 1.25 and two_rates(part * len(m), len(m), usual * len(days), len(days)) >= 2
    return _link("supplier_stops", title, "supplier", "downtime", "possible" if ok else "insufficient", "Machines stop for missing material more often while a supplier is late." if ok else "Missing material does not clearly follow late suppliers.", "Purchases name neither plant nor stoppage, so only the time can be compared.", len(m), facts, ["Purchase records do not say which plant the material was for."])


def _by_product(p: pd.DataFrame) -> dict:
    x = p[p.rejected_qty.notna() & p.product_id.notna()]
    if x.empty:
        return _link("product", "Does the product matter for rejects?", "quality", "quality", "insufficient", "Rejects are not recorded per product.", "")
    g = x.groupby("product")[["rejected_qty", "produced_qty"]].sum()
    r = (g.rejected_qty / g.produced_qty).sort_values()
    k = x.groupby(["product", "plant"])[["rejected_qty", "produced_qty"]].sum()
    k = k.rejected_qty / k.produced_qty
    s = [float(v.max() / v.min()) for _, v in k.groupby(level=0) if len(v) > 1 and v.min() > 0]
    return _link("product", "Does the product matter for rejects?", "quality", "quality", "confirmed", f"{r.index[-1]} is rejected most ({pc(r.iloc[-1], 2)}), {r.index[0]} least ({pc(r.iloc[0], 2)}).", "Counted from production records.", len(x), [f"The same product differs up to {max(s):.1f} times between plants." + (" So the plant matters more than the product." if max(s) > r.iloc[-1] / r.iloc[0] else "")] if s else [])


# ---------------- all together ----------------
def prioritise(items: list[dict], totals: dict) -> list[dict]:
    """A number from 0 to 100 with its parts, so nobody has to believe an unexplained order."""
    top = max([(x["money"] or {}).get("high") or 0 for x in items], default=0)
    for x in items:
        part = x["amount"] / totals[x["domain"]] if totals.get(x["domain"]) else 0
        x["parts"] = {"Share of the whole problem": round(30 * min(1, part / .25), 1), "Gap to the other plants": round(15 * min(1, max(0, (x["ratio"] or 1) - 1)), 1), "How often": round(15 * min(1, x["records"] / 60), 1), "Severity": round(15 * (x["severe"] if x["severe"] is not None else .3), 1), "Strength of evidence": POINTS[x["status"]], "Money": round(10 * ((x["money"] or {}).get("high") or 0) / top, 1) if top else 0.0}
        x["priority_score"] = round(sum(x["parts"].values()), 1)
        x["priority"] = "high" if x["priority_score"] >= 60 else "medium" if x["priority_score"] >= 35 else "low"
        x["of_network"] = part
    return sorted(items, key=lambda x: (-x["priority_score"], x["key"]))


def analyse(db: Session, f: rc.F, rules: dict | None = None, cross: bool = True, loaded: tuple | None = None) -> dict:
    """All findings for a selection. The other plants are always read too, as the yardstick, but findings are given only for the chosen ones."""
    from dataclasses import replace
    T = {**RULES, **(rules or {})}
    wide = replace(f, plant_ids=(), machine_id=None, line=None, department=None, reason_id=None, missing=False, severity=None)
    p, ds, es = loaded if loaded and wide == f else (*rc.production(db, wide), {d: rc.load(db, d, wide) for d in rc.DOMAINS if f.may(d)})      # records the caller has read already are not read twice
    ids = [i for i in sorted({int(i) for i in p.plant_id.dropna().unique()} | {int(i) for e in es.values() for i in e.plant_id.unique()}) if not f.plant_ids or i in f.plant_ids]
    own, mixes = dict(list(p.groupby("plant_id"))), {d: rc.mix(p, d) for d in es}
    items = [x for d, e in es.items() for i in ids for x in of_plant(d, own.get(i, p.iloc[0:0]), e, i, T, mixes[d])]
    con: list[dict] = []
    if cross:
        con, more = links(db, f, p, es, T)
        items += [x for x in more if x["plant_id"] in ids]
        con = [c for c in con if c["plant_id"] is None or c["plant_id"] in ids]
        if any(x["domain"] == "quality" and x["kind"] == "repeat" for x in items):
            r = next(x for x in items if x["domain"] == "quality" and x["kind"] == "repeat")
            for c in con:
                if c["key"] == "line":
                    c.update(query=r["query"], status=r["status"], status_label=STATUS[r["status"]], headline=r["title"] + ".", why=r["why"], records=r["records"], finding=r["key"], facts=r["text"], plant=r["plant"], plant_id=r["plant_id"], next=r["next"])
    if f.data >= {"cost", "profit"}:
        unit, ready = {}, impact.prepare(db, p)      # what 1,000 hours, orders or units cost at a plant: worked out once
        for x in items:
            if x["plant_id"] and x["amount"] > 0 and x["domain"] in es:
                d, i = x["domain"], x["plant_id"]
                if (d, i) not in unit:
                    unit[(d, i)] = {"downtime": lambda: impact.downtime(db, p, i, 1000, ready), "quality": lambda: impact.rejects(db, p, es["quality"], i, 1000, ready), "delivery": lambda: impact.late(db, p, i, 1000, ready)}[d]()
                l = unit[(d, i)]
                if l["high"] is not None:
                    one = lambda v: f"₹{v / 1000:,.2f}"
                    each = f"{one(l['low'])} to {one(l['high'])}" if l["low"] != l["high"] else one(l["high"])
                    x["money"] = {**{k: l[k] for k in ("kind_label", "formula", "assumptions", "confidence")}, "low": l["low"] * x["amount"] / 1000, "high": l["high"] * x["amount"] / 1000, "inputs": [f"{UNIT[d](x['amount'])} × {each} each"]}
    tot = {d: rc.rate(p, d)[0] or float(e.amount.sum()) for d, e in es.items()}
    return an._clean({"items": prioritise(items, tot), "links": con, "dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "rules": T, "priority_rule": PRIORITY, "levels": [{"key": k, "label": v, "means": MEANS[k]} for k, v in STATUS.items()]})


def one(db: Session, f: rc.F, key: str, rules: dict | None = None) -> dict | None:
    return next((x for x in analyse(db, f, rules, cross=key.startswith("cross:"))["items"] if x["key"] == key), None)
