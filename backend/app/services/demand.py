"""Demand, stock and suppliers. Deterministic statistics on recorded sales, counts and purchases; nothing is made up when data is short.

Forecast: several simple methods compete on the product's own past. Each is tested by standing at earlier weeks, forecasting forward and
comparing with what really happened. The one with the smallest error wins, and it must beat "same as last week" to be called useful.
The range comes from those real past errors.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import Product, ProductionRecord, PurchaseRecord, SalesRecord, StockRecord
from . import analytics as an
from . import bizcal
from . import freshness as fr
from .analytics import ApiError

MIN_WEEKS, SEASON_WEEKS, HORIZON = 26, 104, 13
Z = {0.90: 1.2816, 0.95: 1.6449, 0.98: 2.0537, 0.99: 2.3263}


# ---------------- forecasting ----------------
def weekly(db: Session, dataset_id: int) -> tuple[dict[int, pd.Series], dict[int, str]]:
    rows = db.execute(select(SalesRecord.date, SalesRecord.product_id, SalesRecord.units, Product.name).join(Product, Product.id == SalesRecord.product_id).where(SalesRecord.dataset_id == dataset_id)).all()
    if not rows:
        return {}, {}
    d = pd.DataFrame(rows, columns=["date", "pid", "units", "name"]); d["date"] = pd.to_datetime(d.date)
    last = d.date.max()
    d["wk"] = last - pd.to_timedelta(((last - d.date).dt.days // 7) * 7, unit="D")        # weeks end on the newest day, so the last week is always complete
    first = d.date.min()
    out = {}
    for pid, g in d.groupby("pid"):
        s = g.groupby("wk").units.sum()
        s = s.reindex(pd.date_range(s.index.min(), last, freq="7D"), fill_value=0.0)       # a week without sales is zero demand, not missing
        if (s.index[0] - first).days < 6 and len(s) > 1:
            s = s.iloc[1:]                                                                 # the oldest week may be cut short
        out[int(pid)] = s.astype(float)
    return out, dict(zip(d.pid.astype(int), d.name))


def _holt(y, h, a=0.3, b=0.05, phi=0.9):
    lv, tr = float(np.mean(y[:4])), 0.0
    for v in y:
        old = lv
        lv = a * v + (1 - a) * (lv + phi * tr); tr = b * (lv - old) + (1 - b) * phi * tr
    return np.array([lv + tr * sum(phi ** i for i in range(1, k + 1)) for k in range(1, h + 1)])


def _season(y, h):
    t = np.arange(len(y) + h)
    A = np.column_stack([np.ones(len(t)), t / 52, *[f(2 * np.pi * k * t / 52) for k in (1, 2) for f in (np.sin, np.cos)]])
    return A[len(y):] @ np.linalg.lstsq(A[:len(y)], y, rcond=None)[0]


METHODS = {"last": ("Same as last week", lambda y, h: np.full(h, y[-1]), 8), "average": ("Average of the last 8 weeks", lambda y, h: np.full(h, y[-8:].mean()), 8),
           "trend": ("Level and trend", _holt, 12), "season": ("Trend and yearly season", _season, SEASON_WEEKS - 26)}


def forecast_series(s: pd.Series, h: int = HORIZON) -> dict:
    y = s.to_numpy(float)
    if len(y) < MIN_WEEKS:
        return {"enough": False, "weeks": len(y), "why": f"Only {len(y)} weeks of sales. At least {MIN_WEEKS} are needed to test a forecast."}
    if (y > 0).mean() < 0.5:
        return {"enough": False, "weeks": len(y), "why": "It sells in fewer than half of the weeks, so a weekly forecast would be misleading."}
    ends = list(range(len(y) - h, max(MIN_WEEKS - 8, len(y) - 40) - 1, -3)) or [len(y) - min(h, len(y) // 3)]
    scores, errs = {}, {}
    for k, (_, fn, need) in METHODS.items():
        e = []
        for n in ends:
            if n < need:
                continue
            real = y[n:n + h]
            e.append((np.maximum(0, fn(y[:n], h))[:len(real)] - real, real))
        if len(e) >= max(1, len(ends) // 2):
            scores[k] = float(sum(np.abs(a).sum() for a, _ in e) / max(1e-9, sum(r.sum() for _, r in e)))
            errs[k] = e
    best = min(scores, key=scores.get)
    base, f = scores.get("last", np.inf), np.maximum(0, METHODS[best][1](y, h))
    rel = np.concatenate([a / np.maximum(1e-9, y[:].mean()) for a, _ in errs[best]])
    one, tot = float(np.quantile(np.abs(rel), 0.8)) * y.mean(), [abs(a.sum()) / max(1e-9, r.sum()) for a, r in errs[best]]
    wape, inside = scores[best], None
    band = np.array([one * math.sqrt(1 + 0.02 * i) for i in range(h)])
    hits = [np.abs(a) <= band[:len(a)] for a, _ in errs[best]]
    inside = float(np.concatenate(hits).mean())
    beat = 1 - wape / base if base and np.isfinite(base) and base > 0 else 0.0
    level = "good" if wape <= 0.15 and len(y) >= 52 else "usable" if wape <= 0.30 else "weak"
    n = len(y)
    slope = (y[-13:].mean() / y[-26:-13].mean() - 1) if y[-26:-13].mean() > 0 else 0.0
    return {"enough": True, "weeks": n, "method": METHODS[best][0], "error": wape, "error_last_week": base if np.isfinite(base) else None, "better_than_last_week": beat, "total_error": float(np.mean(tot)), "tests": len(errs[best]),
            "methods": [{"name": METHODS[k][0], "error": v} for k, v in sorted(scores.items(), key=lambda x: x[1])], "reliability": level, "inside_range": inside, "season_tested": "season" in scores,
            "forecast": [float(v) for v in f], "low": [float(max(0, v - b)) for v, b in zip(f, band)], "high": [float(v + b) for v, b in zip(f, band)], "recent_change": float(slope), "sd": float(np.std(y[-26:], ddof=1)), "next_total": float(f.sum()), "past_total": float(y[-h:].sum())}


def demand(db: Session, dataset_id: int | None, scope=None) -> dict:
    ds = an.resolve_dataset(db, dataset_id)
    ser, names = weekly(db, ds.id)
    base = {"dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "horizon_weeks": HORIZON}
    if not ser:
        return {**base, "enough": False, "why": "No sales are loaded. Import a sales file under Data. Production is not used instead, because what was made is not what customers wanted.", "products": []}
    rows = []
    for pid, s in ser.items():
        r = forecast_series(s)
        rows.append({"product_id": pid, "product": names[pid], **r, "history": [{"week": str(i.date()), "units": float(v)} for i, v in s.tail(52).items()], "next_weeks": [str((s.index[-1] + timedelta(days=7 * (k + 1))).date()) for k in range(HORIZON)]})
    rows.sort(key=lambda r: -(r.get("next_total") or 0))
    ok = [r for r in rows if r["enough"]]
    return an._clean({**base, "enough": bool(ok), "why": None if ok else rows[0]["why"], "products": rows, "last_sale": str(max(s.index[-1] for s in ser.values()).date()),
                      "notes": ["A forecast repeats patterns seen in past sales. Promotions, price changes and new competitors are not known to it.", "The range held about 8 of 10 past weeks in the tests.",
                                *([] if any(r.get("season_tested") for r in ok) else [f"Yearly seasons are not tested: that needs {SEASON_WEEKS} weeks of sales."])]})


# ---------------- stock ----------------
def _materials(db, ds_id, today) -> dict[str, dict]:
    """How fast each raw material is used: opening count + receipts - closing count, over the counted period."""
    st = pd.DataFrame(db.execute(select(StockRecord.date, StockRecord.item, StockRecord.units).where(StockRecord.dataset_id == ds_id, StockRecord.product_id.is_(None))).all(), columns=["date", "item", "units"])
    pu = pd.DataFrame(db.execute(select(PurchaseRecord.order_date, PurchaseRecord.received_date, PurchaseRecord.material, PurchaseRecord.quantity, PurchaseRecord.rejected_quantity).where(PurchaseRecord.dataset_id == ds_id)).all(), columns=["ordered", "received", "material", "qty", "rej"])
    out, bought = {}, dict(list(pu[pu.received.notna()].groupby(pu.material.str.lower())))
    for item, g in st.groupby("item"):
        c = g.groupby("date").units.sum().sort_index()
        p = bought.get(item.lower(), pu.iloc[:0])
        q = p.sort_values("received", kind="stable")
        came, at = np.concatenate([[0.0], np.nancumsum((q.qty - q.rej.fillna(0)).to_numpy(float))]), np.searchsorted(pd.DatetimeIndex(q.received), pd.DatetimeIndex(c.index), side="right")      # usable receipts up to each count
        days, left = np.diff(pd.DatetimeIndex(c.index).to_numpy()).astype("timedelta64[D]").astype(int), c.to_numpy(float)
        use = [max(0.0, left[i] + float(came[at[i + 1]] - came[at[i]]) - left[i + 1]) / n for i, n in enumerate(days) if n > 0]
        lt = (pd.to_datetime(p.received) - pd.to_datetime(p.ordered)).dt.days
        out[item] = {"per_day": float(np.mean(use)) if use else None, "sd_day": float(np.std(use, ddof=1)) if len(use) > 2 else None, "lead": float(lt.mean()) if len(lt) else None, "lead_sd": float(lt.std(ddof=1)) if len(lt) > 2 else None, "counts": len(c)}
    return out


def stock(db: Session, dataset_id: int | None, service: float = 0.95, review_days: int = 14, fc: dict | None = None) -> dict:
    if service not in Z:
        raise ApiError(422, "bad_service", "Choose a service level of 90, 95, 98 or 99%.")
    if not 1 <= review_days <= 90:
        raise ApiError(422, "bad_review", "Days between orders must be between 1 and 90.")
    ds = an.resolve_dataset(db, dataset_id)
    base = {"dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "service": service, "review_days": review_days}
    last, now = db.scalar(select(func.max(StockRecord.date)).where(StockRecord.dataset_id == ds.id)), bizcal.today()
    if not last:
        return {**base, "enough": False, "why": "No stock counts are loaded. Import a stock file under Data.", "items": []}
    rows = db.execute(select(StockRecord.item, StockRecord.product_id, StockRecord.units, StockRecord.unit_value, StockRecord.date).where(StockRecord.dataset_id == ds.id, StockRecord.date >= last - timedelta(days=35))).all()
    d = pd.DataFrame(rows, columns=["item", "pid", "units", "value", "date"])
    newest = d.groupby("item").date.transform("max")
    d = d[d.date == newest]
    f = {p["product_id"]: p for p in (fc or demand(db, ds.id))["products"]}
    lead = {int(p): (float(m), float(s or 0)) for p, m, s in ((r[0], r[1], None) for r in db.execute(select(ProductionRecord.product_id, func.avg(ProductionRecord.lead_time_days)).where(ProductionRecord.dataset_id == ds.id, ProductionRecord.lead_time_days.is_not(None), ProductionRecord.product_id.is_not(None)).group_by(ProductionRecord.product_id)))}
    mats, z, items, opened = _materials(db, ds.id, last), Z[service], [], {}
    for m, due, qty in db.execute(select(PurchaseRecord.material, PurchaseRecord.promised_date, PurchaseRecord.quantity).where(PurchaseRecord.dataset_id == ds.id, PurchaseRecord.order_date <= last, or_(PurchaseRecord.received_date.is_(None), PurchaseRecord.received_date > last))):
        if due and due < last - timedelta(days=60):
            continue                                                       # two months late: more likely a missing receipt than a delivery on its way
        a, b = opened.get(m.lower(), (0.0, []))
        due = max(due, last) if due else None                              # a late delivery can still come today at the earliest
        opened[m.lower()] = (a + float(qty), b + ([(due, float(qty))] if due else []))
    for item, g in d.groupby("item"):
        pid, have = (int(g.pid.iloc[0]) if pd.notna(g.pid.iloc[0]) else None), float(g.units.sum())
        val = float((g.units * g.value).sum() / g.units.sum()) if g.value.notna().all() and g.units.sum() > 0 else None
        r = {"item": item, "type": "Product" if pid else "Raw material", "units": have, "value": have * val if val is not None else None, "counted": str(g.date.max())}
        if pid:
            p = f.get(pid)
            if not p or not p["enough"]:
                items.append({**r, "status": "unknown", "why": p["why"] if p else "No sales are loaded for this product."}); continue
            day, sd = p["next_total"] / (HORIZON * 7), max(p["sd"] / math.sqrt(7), p["error"] * p["next_total"] / HORIZON / math.sqrt(7) * 1.25)
            L, sL = lead.get(pid, (None, 0.0))
            L, sL = (L, 0.25 * L) if L else (None, 0.0)
        else:
            m = mats[item]
            if m["per_day"] is None or not m["lead"]:
                items.append({**r, "status": "unknown", "why": "Needs at least two stock counts and received purchases, to know how fast it is used and how long it takes to arrive."}); continue
            day, sd, L, sL = m["per_day"], (m["sd_day"] or 0.2 * m["per_day"]) * math.sqrt(7), m["lead"], m["lead_sd"] or 0.25 * m["lead"]
        if not L:
            items.append({**r, "status": "unknown", "why": "The time to restock is not in the data."}); continue
        safety = z * math.sqrt((L + review_days) * sd ** 2 + day ** 2 * sL ** 2)
        point, target = day * L + safety, day * (L + review_days) + safety
        cover = have / day if day > 0 else None
        excess = max(0.0, have - day * 90 - safety) if day > 0 else have
        coming, due = opened.get(item.lower(), (0.0, [])) if not pid else (0.0, [])
        first, lasts = min((x for x, _ in due), default=None), cover     # lasts: days until the stock ends, with every delivery that comes before that
        for on, qty in sorted(due):
            if lasts is None or (on - last).days > int(lasts):
                break
            lasts += qty / day
        out_on = last + timedelta(days=int(lasts)) if lasts is not None and lasts < 3650 else None
        st = "urgent" if lasts is not None and lasts < L else "order" if have + coming <= point else "excess" if excess > 0.15 * have else "ok"
        items.append({**r, "status": st, "forecast": None if out_on is None else "past" if out_on < now else "ahead", "per_day": day, "days_cover": cover, "runs_out": str(out_on) if out_on else None, "lead_days": L, "safety_stock": safety, "order_point": point, "on_order": coming, "next_delivery": str(first) if first else None, "order_now": max(0.0, target - have - coming) if st in ("urgent", "order") else 0.0, "excess_units": excess, "excess_value": excess * val if val is not None else None, "unit_value": val})
    rank = {"urgent": 0, "order": 1, "excess": 2, "ok": 3, "unknown": 4}
    items.sort(key=lambda i: (rank[i["status"]], i.get("days_cover") or 1e9))
    vals = [i["value"] for i in items if i["value"] is not None]
    age, lim = max(0, (now - last).days), fr.limits(db)
    ex = [i["excess_value"] for i in items if i.get("excess_value")]
    return an._clean({**base, "enough": any(i["status"] != "unknown" for i in items), "why": None, "counted": str(last), "count_age_days": age, "count_state": "stale" if age > lim["stale_after"] else "aging" if age > lim["aging_after"] else "current", "items": items, "value": sum(vals) if vals else None, "excess_value": sum(ex) if ex else 0.0, "unvalued": len(items) - len(vals),
                      "notes": [f"Stock was last counted on {an_day(last)}, {age} days ago. Movements since then are not known, so dates before today are what that count predicted, not what happened.", f"Safety stock is sized so that about {service:.0%} of order cycles have no shortage, using the real errors of the forecast and the spread of delivery times.",
                                "Excess means more than 90 days of expected sales plus safety stock.", "Minimum order quantities, truck sizes and shelf life are not in the data, so check them before ordering.", "Purchases already ordered are counted as on their way until the promised date; late ones may not come then.", "For products, the restock time is the recorded production lead time; its spread is assumed to be a quarter of it."]})


def an_day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


# ---------------- suppliers ----------------
def suppliers(db: Session, dataset_id: int | None) -> dict:
    ds = an.resolve_dataset(db, dataset_id)
    base = {"dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}}
    P = PurchaseRecord
    rows = db.execute(select(P.order_date, P.promised_date, P.received_date, P.supplier, P.material, P.quantity, P.unit_price, P.rejected_quantity).where(P.dataset_id == ds.id)).all()
    if not rows:
        return {**base, "enough": False, "why": "No purchases are loaded. Import a purchase file under Data.", "suppliers": [], "materials": [], "opportunities": []}
    d = pd.DataFrame(rows, columns=["ordered", "promised", "received", "supplier", "material", "qty", "price", "rej"])
    for c in ("ordered", "promised", "received"):
        d[c] = pd.to_datetime(d[c])
    end = max(d.ordered.max(), d.received.max() if d.received.notna().any() else d.ordered.max())
    d["done"] = d.received.notna() & d.promised.notna()
    d["late"] = d.done & (d.received > d.promised) | d.received.isna() & d.promised.notna() & (d.promised < end)
    d["judged"] = d.done | d.late
    d["spend"], d["days_late"] = d.qty * d.price, (d.received - d.promised).dt.days
    total = float(d.spend.sum())

    def view(g, **k):
        good = g[g.rej.notna()]
        lt = (g.received - g.ordered).dt.days.dropna()
        return {**k, "orders": len(g), "spend": float(g.spend.sum()) if g.price.notna().all() else None, "on_time": float(1 - g.late[g.judged].mean()) if g.judged.sum() else None, "average_delay": float(g.days_late.clip(lower=0).mean()) if g.done.any() else None,
                "rejects": float(good.rej.sum() / good.qty.sum()) if len(good) else None, "lead_days": float(lt.mean()) if len(lt) else None, "open_late": int((g.received.isna() & g.late).sum()), "few": len(g) < 5}
    sup = sorted((view(g, supplier=s, materials=sorted(g.material.unique()), share=float(g.spend.sum()) / total if total else None) for s, g in d.groupby("supplier")), key=lambda r: -(r["spend"] or 0))
    mats, opp = [], []
    for m, g in d.groupby("material"):
        by = []
        for s, x in g.groupby("supplier"):
            v = view(x, supplier=s)
            pr = float((x.price * x.qty).sum() / x.qty.sum()) if x.price.notna().all() else None
            v["price"], v["real_price"], v["share"] = pr, pr / (1 - v["rejects"]) if pr and v["rejects"] is not None and v["rejects"] < 1 else pr, float(x.qty.sum() / g.qty.sum())
            by.append(v)
        by.sort(key=lambda v: v["real_price"] or 1e18)
        q = g[g.price.notna()].sort_values("ordered")
        cut = end - pd.Timedelta(days=91)
        new, old = q[q.ordered > cut], q[(q.ordered <= cut) & (q.ordered > cut - pd.Timedelta(days=91))]
        pn, po = ((x.price * x.qty).sum() / x.qty.sum() if len(x) >= 2 else None for x in (new, old))
        risk = (["Only one supplier. A stop there stops this material."] if len(by) == 1 else [f"{max(v['share'] for v in by):.0%} comes from one supplier."] if max(v["share"] for v in by) > 0.7 else []) + [f"{v['supplier']} delivers on time only {v['on_time']:.0%} of the time." for v in by if v["on_time"] is not None and v["on_time"] < 0.8 and not v["few"]]
        mats.append({"material": m, "suppliers": by, "price_change": float(pn / po - 1) if pn and po else None, "extra_cost": float((pn - po) * new.qty.sum()) if pn and po and pn > po else 0.0, "risks": risk})
        fit = [v for v in by if v["real_price"] and not v["few"] and (v["on_time"] is None or v["on_time"] >= 0.8)]
        if len(by) > 1 and fit:
            b = fit[0]
            rest = [v for v in by if v is not b and v["real_price"] and v["real_price"] > b["real_price"] * 1.02]
            days = max(30, (g.ordered.max() - g.ordered.min()).days)
            gain = sum((v["real_price"] - b["real_price"]) * v["share"] * float(g.qty.sum()) for v in rest) * 0.5 * 365 / days
            if gain > 0:
                opp.append({"title": f"Buy more {m} from {b['supplier']}", "saving_year": gain, "why": f"₹{b['real_price']:,.2f} a unit after rejects, against {', '.join(f'₹{v['real_price']:,.2f} at {v['supplier']}' for v in rest)}.", "assumption": "Estimate: moves half of the dearer volume at today's price. Ask whether the supplier has the capacity, and keep a second source."})
    opp.sort(key=lambda o: -o["saving_year"])
    return an._clean({**base, "enough": True, "why": None, "from": str(d.ordered.min().date()), "to": str(end.date()), "total_spend": total, "suppliers": sup, "materials": sorted(mats, key=lambda m: -m["extra_cost"]), "opportunities": opp,
                      "notes": ["Price after rejects divides the price by the share of good units, so a cheap supplier with many rejects is not flattered.", "An order still open after its promised date counts as late.", "Suppliers with fewer than 5 orders are marked: too few to judge."]})
