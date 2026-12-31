"""Stoppages, late orders and rejects: what happened, where, how often and which reason was recorded. Plain arithmetic, no language model.

Two sources are kept apart on purpose:
  * production records hold the totals of every plant (the plant score uses them);
  * detailed records (stoppages, orders, inspections) explain part of those totals.
What the detailed records do not explain is shown as unexplained. It is never spread over the known reasons.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DowntimeEvent, Machine, OrderDelivery, Plant, Product, QualityInspection, ReasonCode
from . import analytics as an
from . import reasons as rs
from .analytics import ApiError

DOMAINS = {"downtime": ("Downtime", "hours", "operations"), "delivery": ("Late orders", "orders", "operations"), "quality": ("Rejected units", "units", "quality")}
KIND = {"downtime": "downtime", "delivery": "deliveries", "quality": "inspections"}
LIST = {"downtime": "downtime", "delivery": "delay", "quality": "defect"}
MODEL = {"downtime": DowntimeEvent, "delivery": OrderDelivery, "quality": QualityInspection}
FAILS, WINDOW = 3, 28               # least failures for MTBF and MTTR; days compared for a trend
AGG = {"downtime": ("downtime_hours", "scheduled_hours"), "delivery": ("late", "orders_completed"), "quality": ("rejected_qty", "produced_qty")}


@dataclass(frozen=True)
class F:
    """What is looked at. `scope` and `data` come from the person's role, never from the request."""
    dataset_id: int | None = None
    plant_ids: tuple = ()
    product_id: int | None = None
    machine_id: int | None = None
    line: str | None = None
    department: str | None = None
    reason_id: int | None = None
    missing: bool = False            # only records without a reason
    severity: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    scope: tuple | None = None
    data: frozenset = field(default_factory=lambda: frozenset({"production", "quality", "operations", "cost", "profit", "logistics", "capacity"}))

    @property
    def narrow(self) -> bool:
        """Filters that production records cannot follow, because they have no machine, line, department, reason or severity."""
        return bool(self.machine_id or self.line or self.department or self.reason_id or self.missing or self.severity)

    def may(self, dom: str) -> bool:
        return DOMAINS[dom][2] in self.data


def _names(db: Session) -> tuple[dict, dict, dict, dict]:
    return ({p.id: p.name for p in db.scalars(select(Plant))}, {p.id: p.name for p in db.scalars(select(Product))}, {m.id: m for m in db.scalars(select(Machine))}, {c.id: c for c in db.scalars(select(ReasonCode))})


def load(db: Session, dom: str, f: F, narrow: bool = True) -> pd.DataFrame:
    """Detailed records of one kind with names, the counted amount and the day they count for."""
    M = MODEL[dom]
    ds = an.resolve_dataset(db, f.dataset_id)
    q = select(*[c for c in M.__table__.columns if c.name not in ("remarks", "recorded_by", "recorded_at", "imported_at", "updated_at")]).where(M.dataset_id == ds.id)
    if f.scope is not None:
        q = q.where(M.plant_id.in_(f.scope))
    if f.plant_ids:
        q = q.where(M.plant_id.in_(f.plant_ids))
    d = pd.read_sql(q, db.connection())
    pl, pr, mc, rc = _names(db)
    for c in ("machine_id", "product_id", "reason_id", "reason2_id", "minutes", "units_lost", "recorded_cost", "planned_lead_days", "quantity", "inspected", "accepted", "rejected", "reworked", "scrapped"):
        if c in d:
            d[c] = pd.to_numeric(d[c], errors="coerce").astype(float)          # also when there is no row at all
    d["plant"], d["product"] = d.plant_id.map(pl), d.product_id.map(pr)
    if "machine_id" in d:
        d["machine"] = d.machine_id.map(lambda i: mc[int(i)].code if pd.notna(i) else None)
    d["known"] = (d.reason_state == "recorded") & d.reason_id.notna()
    d["reason"] = [rc[int(i)].label if k else None for i, k in zip(d.reason_id, d.known)]
    d["tags"] = [tuple(rc[int(i)].flags or ()) if k else () for i, k in zip(d.reason_id, d.known)]
    has = lambda x: d.tags.map(lambda t: x in t).astype(bool)
    if dom == "downtime":
        for c in ("start_at", "end_at"):
            d[c] = pd.to_datetime(d[c])
        d["day"] = d.start_at.dt.normalize()
        d = d.sort_values(["machine_id", "start_at", "id"])
        m = d[d.machine_id.notna()]
        prev = pd.to_datetime(m.groupby("machine_id").end_at.transform(lambda s: s.cummax().shift()) if len(m) else pd.Series(index=m.index, dtype="datetime64[ns]")).reindex(d.index)      # shared time of one machine counts once
        begin = d.start_at.where(prev.isna() | (prev <= d.start_at), prev)
        cut = (d.end_at - begin).dt.total_seconds().clip(lower=0) / 3600
        d["amount"] = np.where(prev.notna() & (prev > d.start_at), cut, d.minutes / 60)
        d["is_planned"] = d.planned.map(lambda v: None if v is None or pd.isna(v) else bool(v))
        d.loc[d.is_planned.isna() & has("planned"), "is_planned"] = True
        d["is_maint"] = (d.maintenance.map(lambda v: bool(v) if pd.notna(v) else False) | has("maintenance")).astype(bool)
        d["is_fail"] = ((d.is_planned != True) & (has("failure") | d.failure.notna())).astype(bool)  # noqa: E712 - None must not count as planned
    elif dom == "delivery":
        for c in ("created_on", "promised_on", "dispatched_on", "delivered_on"):
            d[c] = pd.to_datetime(d[c])
        d["done"] = d.delivered_on.where(d.delivered_on.notna(), d.dispatched_on)
        d["open"], d["late"] = d.done.isna(), (d.done > d.promised_on)
        d["days_late"] = (d.done - d.promised_on).dt.days.where(d.late)
        d["lead"], d["plan_lead"] = (d.done - d.created_on).dt.days, d.planned_lead_days.where(d.planned_lead_days.notna(), (d.promised_on - d.created_on).dt.days)
        d["day"] = d.done.where(d.done.notna(), d.promised_on)
        d["amount"] = d.late.astype(float)
        d["known"] = d.known & d.late                    # a reason counts only when the order was late
    else:
        d["inspected_at"] = pd.to_datetime(d.inspected_at); d["day"] = d.inspected_at.dt.normalize()
        key = ["plant_id", "product_id", "batch", "stage", "inspected_at"]
        one = d.batch.notna() & d.duplicated(key)        # further defects of the same inspection: its units are already counted
        d["base"] = d.inspected.where(~one, 0.0)
        d["passed"] = d.accepted.where(~one, 0.0)
        d["amount"] = d.rejected.astype(float)
        d["again"] = d.stage.fillna("").str.contains(r"re-?\s?(?:inspect|check|test)|rework", case=False)
        d.loc[d.again, "base"] = np.nan                  # a second look at the same units is not a new inspection
        d.loc[d.again, "amount"] = 0.0                   # and a unit that fails again is still one rejected unit
    if f.date_from:
        d = d[d.day >= pd.Timestamp(f.date_from)]
    if f.date_to:
        d = d[d.day <= pd.Timestamp(f.date_to)]
    if f.product_id:
        d = d[d.product_id == f.product_id]
    if narrow:
        for c in ("machine_id", "line", "department", "severity", "reason_id"):
            v = getattr(f, c)
            if v:
                d = d[(d[c] == v) & (d.known if c == "reason_id" else True)] if c in d else d.iloc[0:0]
        if f.missing:
            d = d[~d.known & (d.amount > 0)]
    return d


def production(db: Session, f: F) -> tuple[pd.DataFrame, object]:
    hide = tuple(c for k, cols in _columns().items() if k not in f.data for c in cols)
    d, ds = an.load_frame(db, an.Filters(dataset_id=f.dataset_id, plant_ids=list(f.plant_ids), product_id=f.product_id, scope=f.scope, hide=hide))
    d["late"] = d.orders_completed - d.orders_on_time
    return an.slice_dates(d, f.date_from, f.date_to), ds


def _columns():
    from .access import COLUMNS
    return COLUMNS


def rate(d: pd.DataFrame, dom: str) -> tuple[float, float, float | None]:
    """(events, out of, share) from production records, using only rows that hold both figures."""
    a, b = AGG[dom]
    x, y = d[a].to_numpy(dtype=float), d[b].to_numpy(dtype=float)
    m = ~(np.isnan(x) | np.isnan(y))
    t, n = float(x[m].sum()), float(y[m].sum())
    return t, n, t / n if n > 0 else None


def mix(d: pd.DataFrame, dom: str) -> pd.DataFrame:
    """Events and what they are counted against per plant and product, from rows that hold both. Everything about 'the same products elsewhere' is made of these sums."""
    a, b = AGG[dom]
    x = d[d[a].notna() & d[b].notna() & d.product_id.notna()]
    return x.groupby(["plant_id", "product_id"], as_index=False).agg(**{"product": ("product", "first"), "rows": (a, "size"), a: (a, "sum"), b: (b, "sum")}).assign(events=lambda t: t[a], base=lambda t: t[b])


def same_products(m: pd.DataFrame, plant_id: int) -> float | None:
    """What the other plants have on this plant's product mix. None if they make nothing in common."""
    own, rest = (x.groupby("product_id")[["events", "base"]].sum() for x in (m[m.plant_id == plant_id], m[m.plant_id != plant_id]))
    t = own.join(rest, rsuffix="_rest", how="inner")
    t = t[(t.base > 0) & (t.base_rest > 0)]
    return float((t.base * t.events_rest / t.base_rest).sum() / t.base.sum()) if len(t) else None


def explained(p: pd.DataFrame, e: pd.DataFrame, dom: str, narrow: bool) -> dict:
    """How much of the total has a reason. `p`: production records, `e`: detailed records, both of one plant or of all."""
    det, known = float(e.amount.sum()), float(e.amount[e.known].sum())
    total, base, share = rate(p, dom)
    out = {"detailed": det, "with_reason": known, "from": None, "to": None, "conflict": None}
    if len(e):
        out["from"], out["to"] = e.day.min().date(), e.day.max().date()
    if narrow or base <= 0:
        return {**out, "total": det, "of": None, "share": None, "explained": known, "maintenance_total": None, "unexplained": det - known, "unexplained_share": (det - known) / det if det else None, "basis": "detailed records", "covered": 1.0 if det else None}
    reason, seen, mt = 0.0, 0.0, None
    for pid, x in p.groupby("plant_id"):
        y = e[e.plant_id == pid]
        inside = x.date.between(y.day.min(), y.day.max()) if len(y) else pd.Series(False, index=x.index)
        t_in = rate(x[inside], dom)[0]
        got = float(y.amount[y.known].sum())
        if t_in and float(y.amount.sum()) > t_in * 1.05 + 1:
            out["conflict"] = f"The detailed records add up to {float(y.amount.sum()):,.0f} {DOMAINS[dom][1]}, but production records hold only {t_in:,.0f} for the same days."
        reason += min(got, t_in) if t_in else 0
        seen += min(float(y.amount.sum()), t_in) if t_in else 0
        if dom == "downtime":                   # outside those days, maintenance is the only reason production records know
            m = float(x.maintenance_downtime_hours[~inside].fillna(0).sum()); reason += m
            mt = (mt or 0) + float(x.maintenance_downtime_hours.fillna(0).sum())
    un = max(0.0, total - reason)
    return {**out, "total": total, "of": base, "share": share, "explained": min(reason, total), "maintenance_total": mt, "unexplained": un, "unexplained_share": un / total if total else None, "basis": "production records", "covered": seen / total if total else None}


def by_reason(e: pd.DataFrame, ex: dict) -> list[dict]:
    """The recorded reasons, then why the rest has none. The rows add up to the total."""
    k = e[e.known & (e.amount > 0)]
    rows = [{"reason": n, "reason_id": int(g.reason_id.iloc[0]), "amount": float(g.amount.sum()), "records": len(g), "known": True} for n, g in k.groupby("reason")]
    rows.sort(key=lambda r: -r["amount"])
    m = e[~e.known & (e.amount > 0)]
    rows += [{"reason": rs.STATES[s], "reason_id": None, "amount": float(g.amount.sum()), "records": len(g), "known": False} for s, g in m.groupby("reason_state")] if len(m) else []
    if ex["basis"] == "production records":
        rest = ex["total"] - sum(r["amount"] for r in rows)
        maint = max(0.0, ex["explained"] - ex["with_reason"]) if ex["maintenance_total"] is not None else 0.0
        if maint > 0.05:
            rows.append({"reason": "Maintenance, from production records", "reason_id": None, "amount": maint, "records": None, "known": True}); rest -= maint
        if rest > max(0.5, 0.002 * ex["total"]):
            rows.append({"reason": "No detailed record", "reason_id": None, "amount": rest, "records": None, "known": False})
    t = sum(r["amount"] for r in rows)
    return [{**r, "share": r["amount"] / t if t else None} for r in rows]


def group(e: pd.DataFrame, by: str, top: int = 15) -> list[dict]:
    if by not in e:
        return []
    t, out = float(e.amount.sum()), []
    have = e[e[by].notna()]
    sums = have.groupby(by).amount.sum()
    first = sums.index[np.argsort(-sums.to_numpy(), kind="stable")[:top]]          # only the groups that are shown are worked out in full
    for n, g in have[have[by].isin(first)].groupby(by):
        w = g[g.known].groupby("reason").amount.sum()
        out.append({"name": str(n), "id": int(g[f"{by}_id"].iloc[0]) if f"{by}_id" in g else None, "plant": g.plant.iloc[0] if g.plant.nunique() == 1 else None, "plant_id": int(g.plant_id.iloc[0]) if g.plant_id.nunique() == 1 else None, "amount": float(g.amount.sum()), "records": int((g.amount > 0).sum()),
                    "share": float(g.amount.sum()) / t if t else None, "main_reason": w.idxmax() if len(w) and w.max() > 0 else None, "unexplained": float(g.amount[~g.known].sum())})
    return sorted(out, key=lambda r: -r["amount"])[:top]


def machines(db: Session, e: pd.DataFrame) -> list[dict]:
    """MTBF and MTTR of every machine, only where at least three failures are on record."""
    if not len(e) or not e.machine_id.notna().any():
        return []
    reg, out = {m.id: m for m in db.scalars(select(Machine))}, []
    span = e.groupby("plant_id").day.agg(["min", "max"])
    tot = float(e.amount.sum())
    for mid, g in e[e.machine_id.notna()].groupby("machine_id"):
        m, x = reg[int(mid)], g[g.is_fail].sort_values("start_at")
        days = (span["max"][m.plant_id] - span["min"][m.plant_id]).days + 1
        r = {"machine_id": int(mid), "machine": m.code, "plant": g.plant.iloc[0], "plant_id": m.plant_id, "line": m.line, "department": m.department, "stops": len(g), "hours": float(g.amount.sum()), "share": float(g.amount.sum()) / tot if tot else None, "unplanned": float(g.amount[g.is_planned != True].sum()), "failures": len(x),  # noqa: E712
             "unexplained": float(g.amount[~g.known].sum()), "hours_per_day": m.hours_per_day, "availability": None, "mtbf": None, "mttr": None, "basis": None, "why": None}
        if m.hours_per_day:
            r["availability"] = max(0.0, 1 - r["hours"] / (days * m.hours_per_day))
        if len(x) >= FAILS:
            r["mttr"] = float(x.amount.mean())
            if m.hours_per_day:
                r["mtbf"], r["basis"] = max(0.0, days * m.hours_per_day - r["hours"]) / len(x), "running hours"
            else:
                gaps = (x.start_at.iloc[1:].to_numpy() - x.end_at.cummax().iloc[:-1].to_numpy()) / np.timedelta64(1, "h")
                r["mtbf"], r["basis"] = float(np.clip(gaps, 0, None).mean()), "calendar hours"
        else:
            r["why"] = f"{len(x)} {'failure' if len(x) == 1 else 'failures'} on record. At least {FAILS} are needed."
        rep = g[g.known].groupby("reason").size()
        r["repeat"] = {"reason": rep.idxmax(), "times": int(rep.max())} if len(rep) and rep.max() >= 3 else None
        out.append(r)
    return sorted(out, key=lambda r: -r["hours"])


def trend(p: pd.DataFrame, dom: str) -> dict | None:
    """The latest four weeks against the four before, from production records."""
    if p.empty:
        return None
    end = p.date.max()
    a, b = p[p.date > end - pd.Timedelta(days=WINDOW)], p[(p.date <= end - pd.Timedelta(days=WINDOW)) & (p.date > end - pd.Timedelta(days=2 * WINDOW))]
    x, y = rate(a, dom), rate(b, dom)
    if x[2] is None or y[2] is None or b.date.nunique() < 15 or a.date.nunique() < 15:
        return None
    f, g, w = p[AGG[dom][0]].to_numpy(dtype=float), p[AGG[dom][1]].to_numpy(dtype=float), ((end - p.date).dt.days // 7).to_numpy()
    k = ~(np.isnan(f) | np.isnan(g)) & (w < 26)
    top, out_of = np.bincount(w[k], weights=f[k], minlength=26), np.bincount(w[k], weights=g[k], minlength=26)
    v = (top[out_of > 0] / out_of[out_of > 0]).tolist()
    noise = 1.4826 * float(np.median(np.abs(np.array(v) - np.median(v)))) / 2 if len(v) >= 6 else 0.0        # four weekly values are averaged, so half the weekly spread
    ch = x[2] - y[2]
    clear = abs(ch) > max(2 * noise, 0.05 * y[2])
    return {"now": x[2], "before": y[2], "change": ch / y[2] if y[2] else None, "clear": bool(clear), "word": "steady" if not clear else "better" if ch < 0 else "worse", "days": WINDOW}


def monthly(p: pd.DataFrame, dom: str) -> list[dict]:
    if p.empty:
        return []
    a, b = (p[c].to_numpy(dtype=float) for c in AGG[dom])
    k = ~(np.isnan(a) | np.isnan(b))
    u, at = np.unique(p.date.to_numpy().astype("datetime64[M]"), return_inverse=True)
    top, of = (np.bincount(at[k], weights=v[k], minlength=len(u)) for v in (a, b))
    return [{"month": str(m), "rate": float(t / n), "amount": float(t)} for m, t, n in zip(u, top, of) if n > 0]


def first_pass(e: pd.DataFrame) -> dict:
    """Share of units that passed at the first inspection without rework. Needs the inspected units on nearly every line."""
    x = e[~e.again]
    ok = x[x.base.notna()]
    n = int((ok.base > 0).sum())
    if len(x) == 0 or n < 20 or len(ok) < 0.8 * len(x):
        return {"value": None, "why": f"Needs at least 20 first inspections with the units inspected. There are {n}." if n < 20 else "Units inspected is missing on too many lines."}
    st = [{"stage": s or "Not stated", "value": 1 - float(g.amount.sum() / g.base.sum()), "inspected": float(g.base.sum())} for s, g in ok.groupby(ok.stage.fillna("")) if g.base.sum() > 0]
    return {"value": float(np.prod([s["value"] for s in st])), "stages": st, "why": None if len(st) == 1 else "Several stages: the shares are multiplied, because a unit has to pass all of them."}


def detail(db: Session, dom: str, e: pd.DataFrame) -> dict:
    """The figures that only detailed records can give."""
    if not len(e):
        return {}
    if dom == "downtime":
        s = lambda m: float(e.amount[m].sum())
        return {"events": len(e), "planned": s(e.is_planned == True), "unplanned": s(e.is_planned == False), "not_stated": s(e.is_planned.isna()), "maintenance": s(e.is_maint), "failures": int(e.is_fail.sum()),  # noqa: E712
                "units_lost": float(e.units_lost.sum()) if e.units_lost.notna().any() else None, "units_lost_records": int(e.units_lost.notna().sum()), "no_machine": s(e.machine_id.isna()), "machines": machines(db, e), "mttr": float(e.amount[e.is_fail].mean()) if e.is_fail.sum() >= FAILS else None}
    if dom == "delivery":
        x = e[~e.open]
        l = x[x.late]
        last = x.done.max() if len(x) else pd.NaT
        return {"orders": len(x), "late": len(l), "on_time_share": 1 - len(l) / len(x) if len(x) else None, "days_late_mean": float(l.days_late.mean()) if len(l) else None, "days_late_median": float(l.days_late.median()) if len(l) else None, "days_late_max": float(l.days_late.max()) if len(l) else None, "lead_mean": float(x.lead.mean()) if len(x) else None, "plan_lead_mean": float(x.plan_lead.mean()) if len(x) else None,
                "open": int(e.open.sum()), "overdue": int((e.open & (e.promised_on < last)).sum()) if pd.notna(last) else 0, "judged_at_dispatch": int((x.delivered_on.isna()).sum()),
                "lead_months": [{"month": m, "lead": float(g.lead.mean()), "late": float(g.late.mean())} for m, g in x.groupby(x.day.dt.strftime("%Y-%m"))]}
    e = e[~e.again]
    b = e[e.base.notna()]
    ins = float(b.base.sum())
    rej = float(b.amount.sum())
    rw, sc, tot = float(e.reworked.sum()), float(e.scrapped.sum()), float(e.amount.sum())
    sev = e[e.amount > 0].assign(s=e.severity.fillna("Not stated")).groupby("s").amount.sum()
    return {"events": len(e), "inspected": ins or None, "rejected": tot, "rejection_rate": rej / ins if ins else None, "acceptance_rate": float(b.passed.sum()) / ins if ins and b.passed.notna().all() else None, "first_pass": first_pass(e), "reworked": rw if e.reworked.notna().any() else None, "scrapped": sc if e.scrapped.notna().any() else None,
            "undecided": max(0.0, tot - rw - sc), "rework_rate": rw / ins if ins and e.reworked.notna().any() else None, "scrap_rate": sc / ins if ins and e.scrapped.notna().any() else None, "split_known": (rw + sc) / tot if tot else None, "severity": [{"name": s, "amount": float(sev[s])} for s in ("Critical", "High", "Medium", "Low", "Not stated") if s in sev],
            "batches": group(e, "batch", 10)}


def domain(db: Session, dom: str, p: pd.DataFrame, e: pd.DataFrame, f: F) -> dict:
    """Everything about one of the three subjects for the chosen selection."""
    name, unit, _ = DOMAINS[dom]
    ex = explained(p, e, dom, f.narrow)
    if dom == "quality" and f.narrow:                    # machines and lines are known only in the detailed records
        b = e[e.base.notna()]
        ex["of"], ex["share"] = (float(b.base.sum()), float(b.amount.sum() / b.base.sum())) if b.base.sum() else (None, None)
    if dom == "delivery" and f.narrow:
        x = e[~e.open]
        ex["of"], ex["share"] = (len(x), float(x.late.mean())) if len(x) and not (f.reason_id or f.missing) else (None, None)
    out = {"key": dom, "label": name, "unit": unit, "loaded": len(e) > 0, **ex, "reasons": by_reason(e, ex), "detail": detail(db, dom, e), "trend": None if f.narrow else trend(p, dom), "monthly": [] if f.narrow else monthly(p, dom)}
    late = e[e.amount > 0]
    for k in ("product", "line", "department"):
        out[f"by_{k}"] = group(late, k)
    if dom == "quality":
        out["by_machine"] = group(late, "machine")
    if dom == "delivery" and "logistics" in f.data:
        out["by_customer"] = group(late, "customer")
        out["by_supplier"] = group(late, "supplier")
    return out


def plants(p: pd.DataFrame, es: dict[str, pd.DataFrame], f: F) -> list[dict]:
    ids = sorted(set(p.plant_id.dropna().astype(int)) | {int(i) for e in es.values() for i in e.plant_id.unique()})
    out, mixes = [], {d: mix(p, d) for d in es}
    for i in ids:
        x = p[p.plant_id == i]
        r = {"plant_id": i, "plant": x.plant.iloc[0] if len(x) else next(e.plant[e.plant_id == i].iloc[0] for e in es.values() if (e.plant_id == i).any())}
        for dom, e in es.items():
            y = e[e.plant_id == i]
            ex = explained(x, y, dom, f.narrow)
            r[dom] = {k: ex[k] for k in ("total", "of", "share", "unexplained", "unexplained_share", "covered", "detailed", "basis")} | {"trend": None if f.narrow else trend(x, dom), "same_products": None if f.narrow else same_products(mixes[dom], i)}
        out.append(r)
    return out


def options(db: Session, f: F) -> dict:
    """What can be chosen in the filters: only what is really on record and visible to this person."""
    g = replace(F(dataset_id=f.dataset_id, scope=f.scope, data=f.data))
    pl, pr, mc, rc = _names(db)
    es = {d: load(db, d, g) for d in DOMAINS if f.may(d)}
    p, _ = production(db, g)
    alls = lambda c: sorted({str(v) for e in es.values() if c in e for v in e[c].dropna().unique()})
    ms = {int(i) for e in es.values() if "machine_id" in e for i in e.machine_id.dropna().unique()}
    return {"plants": [{"id": int(i), "name": pl[int(i)]} for i in sorted(p.plant_id.dropna().unique(), key=lambda i: pl[int(i)])], "products": [{"id": int(i), "name": pr[int(i)]} for i in sorted(p.product_id.dropna().unique(), key=lambda i: pr[int(i)])],
            "machines": [{"id": i, "name": mc[i].code, "plant_id": mc[i].plant_id, "hours_per_day": mc[i].hours_per_day} for i in sorted(ms, key=lambda i: mc[i].code)], "lines": alls("line"), "departments": alls("department"), "severities": [s for s in ("Critical", "High", "Medium", "Low") if s in alls("severity")],
            "reasons": [{"id": c.id, "label": c.label, "domain": c.domain} for c in sorted(rc.values(), key=lambda c: (c.domain, c.sort)) if any(f.may(d) and LIST[d] == c.domain for d in DOMAINS)],
            "from": str(p.date.min().date()) if len(p) else None, "to": str(p.date.max().date()) if len(p) else None}


SHOW = {"downtime": ["ref", "plant", "machine", "line", "department", "product", "production_order", "start_at", "end_at", "minutes", "planned", "reason", "reason_text", "failure", "severity", "units_lost", "recorded_cost"],
        "delivery": ["ref", "plant", "product", "customer", "quantity", "created_on", "promised_on", "dispatched_on", "delivered_on", "days_late", "reason", "reason_text", "department", "supplier", "production_order", "recorded_cost"],
        "quality": ["ref", "plant", "product", "batch", "machine", "line", "production_order", "inspected_at", "inspected", "accepted", "rejected", "reason", "reason_text", "severity", "stage", "reworked", "scrapped", "recorded_cost"]}


def records(db: Session, dom: str, f: F, *, only: str | None = None, ids: list[int] | None = None, limit: int = 100, offset: int = 0) -> dict:
    """The stored rows behind any figure, with the file and row they came from. Customers need the logistics permission, money the cost permission."""
    if not f.may(dom):
        raise ApiError(403, "not_allowed", f"Your role does not include {DOMAINS[dom][0].lower()}.")
    from ..models import UploadBatch
    d = load(db, dom, f)
    if ids:
        d = d[d.id.isin(ids)]
    if only == "problem":
        d = d[d.amount > 0]
    files = dict(db.execute(select(UploadBatch.id, UploadBatch.file_name)).all())
    d = d.sort_values(["day", "id"], ascending=False)
    cols = [c for c in SHOW[dom] if not (c in ("customer", "supplier") and "logistics" not in f.data) and not (c == "recorded_cost" and "cost" not in f.data)]

    def cell(v):
        if v is None or v is pd.NaT or isinstance(v, float) and np.isnan(v):
            return None
        return v.strftime("%Y-%m-%d %H:%M" if v.hour or v.minute else "%Y-%m-%d") if isinstance(v, pd.Timestamp) else v
    rows = [{**{c: cell(r[c]) for c in cols}, "id": int(r["id"]), "counted": float(r["amount"]), "reason": r["reason"] if r["known"] else None, "reason_state": rs.STATES[r["reason_state"]] if not (dom == "delivery" and not r["late"]) else "Not late" if not r["open"] else "Still open", "source": {"file": files.get(r["upload_id"]), "row": cell(r["source_row"])}} for r in d.iloc[offset:offset + limit].to_dict("records")]
    return an._clean({"kind": dom, "label": DOMAINS[dom][0], "unit": DOMAINS[dom][1], "total": len(d), "amount": float(d.amount.sum()), "columns": cols, "rows": rows, "offset": offset})
