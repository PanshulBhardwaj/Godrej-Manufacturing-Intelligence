"""Query + aggregation layer used by the API routes (business logic lives here, not in routes)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from ..models import Dataset, Plant, Product, ProductCategory, ProductionRecord, Setting
from . import freshness as fr
from . import scoring as sc


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details=None):
        self.status, self.code, self.message, self.details = status, code, message, details


@dataclass
class Filters:
    dataset_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    plant_ids: list[int] = field(default_factory=list)
    product_id: int | None = None
    category_id: int | None = None
    upload_id: int | None = None
    scope: tuple | None = None       # plants this person may see; None = all. Set by the server, never by the client
    hide: tuple = ()                 # columns this person may not see

    def describe(self) -> dict:
        return {"date_from": str(self.date_from) if self.date_from else None,
                "date_to": str(self.date_to) if self.date_to else None,
                "plant_ids": self.plant_ids, "product_id": self.product_id,
                "category_id": self.category_id, "upload_id": self.upload_id}


# ---------- settings ----------
def get_min_coverage(db: Session) -> float:
    row = db.get(Setting, "rules")
    return float((row.value if row else {}).get("min_coverage", sc.MIN_COVERAGE))


def set_rules(db: Session, min_coverage: float | None, aging_after: int | None, stale_after: int | None) -> dict:
    """Limits for judging data. The scoring formula itself is not a setting."""
    row = db.get(Setting, "rules")
    v = dict(row.value if row else {})
    v |= {k: x for k, x in (("min_coverage", min_coverage), ("aging_after", aging_after), ("stale_after", stale_after)) if x is not None}
    lim = {**fr.DEFAULT, **{k: v[k] for k in fr.DEFAULT if k in v}}
    if lim["aging_after"] >= lim["stale_after"]:
        raise ApiError(422, "bad_limits", "Data must count as aging before it counts as stale.")
    db.merge(Setting(key="rules", value=v)); db.commit()
    return get_rules(db)


def get_rules(db: Session) -> dict:
    return {"min_coverage": get_min_coverage(db), **fr.limits(db)}


def get_weights(db: Session) -> dict:
    row = db.get(Setting, "weights")
    w = dict(sc.DEFAULT_WEIGHTS)
    if row:
        w.update({k: float(v) for k, v in row.value.items() if k in w})
    return w


def set_weights(db: Session, weights: dict) -> dict:
    clean = {}
    for k in sc.DEFAULT_WEIGHTS:
        v = float(weights.get(k, 0))
        if v < 0 or v > 100:
            raise ApiError(422, "invalid_weight", f"Weight for '{k}' must be between 0 and 100.")
        clean[k] = v
    if sum(clean.values()) <= 0:
        raise ApiError(422, "invalid_weight", "At least one category weight must be greater than 0.")
    row = db.get(Setting, "weights")
    if row:
        row.value = clean
    else:
        db.add(Setting(key="weights", value=clean))
    db.commit()
    return clean


# ---------- data loading ----------
def resolve_dataset(db: Session, dataset_id: int | None) -> Dataset:
    if dataset_id is not None:
        ds = db.get(Dataset, dataset_id)
        if not ds:
            raise ApiError(404, "dataset_not_found", f"Dataset {dataset_id} does not exist.")
        return ds
    ds = db.scalars(select(Dataset).order_by(Dataset.created_at.desc(), Dataset.id.desc())).first()
    if not ds:
        raise ApiError(404, "no_datasets", "No datasets exist yet. Upload one in Import and validate data or seed the demo data.")
    return ds


def load_frame(db: Session, f: Filters) -> tuple[pd.DataFrame, Dataset]:
    """Load records for a dataset with every filter EXCEPT the date range (dates are sliced in memory
    so that reference costs and previous-period comparisons use the same base data)."""
    ds = resolve_dataset(db, f.dataset_id)
    R = ProductionRecord
    stmt = (select(R.date, R.plant_id, Plant.name.label("plant"), R.product_id, Product.name.label("product"),
                   ProductCategory.name.label("category"), ProductCategory.id.label("category_id"), *[getattr(R, c) for c in sc.NUM_COLS])
            .join(Plant, Plant.id == R.plant_id)
            .outerjoin(Product, Product.id == R.product_id)
            .outerjoin(ProductCategory, ProductCategory.id == Product.category_id)
            .where(R.dataset_id == ds.id))
    if f.plant_ids:
        stmt = stmt.where(R.plant_id.in_(f.plant_ids))
    if f.product_id:
        stmt = stmt.where(R.product_id == f.product_id)
    if f.category_id:
        stmt = stmt.where(Product.category_id == f.category_id)
    if f.upload_id:
        stmt = stmt.where(R.upload_id == f.upload_id)
    if f.scope is not None:
        stmt = stmt.where(R.plant_id.in_(f.scope))
    df = pd.read_sql(stmt, db.connection())
    df["date"] = pd.to_datetime(df["date"])
    for c in sc.NUM_COLS + ["product_id", "category_id"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    for c in f.hide:                 # removed here, so nothing calculated later can contain them
        if c in df:
            df[c] = np.nan
    return df, ds


def slice_dates(df: pd.DataFrame, a: date | None, b: date | None) -> pd.DataFrame:
    if a:
        df = df[df.date >= pd.Timestamp(a)]
    if b:
        df = df[df.date <= pd.Timestamp(b)]
    return df


def _previous_window(f: Filters, df: pd.DataFrame):
    if not (f.date_from and f.date_to) or df.empty:
        return None
    span = (f.date_to - f.date_from).days + 1
    pe = f.date_from - timedelta(days=1)
    return pe - timedelta(days=span - 1), pe


def _plant_kpis(df: pd.DataFrame, ref: dict) -> dict:
    return {int(pid): (g.plant.iloc[0], sc.compute_kpis(g, ref)) for pid, g in df.groupby("plant_id")}


def _clean(o):
    """Make nested kpi / score structures JSON-safe (NaN -> None, numpy -> python)."""
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if (np.isnan(o) or np.isinf(o)) else float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (pd.Timestamp, date)):
        return str(o)[:10]
    return o


def freshness(db: Session, dataset_id: int, records: int | None = None, plant_id: int | None = None) -> dict:
    """Age of the newest usable production record of a dataset, or of one plant in it."""
    from .automation import today
    w = [ProductionRecord.dataset_id == dataset_id, *([ProductionRecord.plant_id == plant_id] if plant_id else [])]
    if records is None:
        records = db.scalar(select(func.count(ProductionRecord.id)).where(*w))
    u, a, b = db.execute(select(func.count(ProductionRecord.id), func.min(ProductionRecord.date), func.max(ProductionRecord.date)).where(*w, ProductionRecord.produced_qty.is_not(None))).one()
    return fr.describe(a, b, records, u, today(), fr.limits(db))


def dataset_summary(db: Session, ds: Dataset) -> dict:
    n, mn, mx = db.execute(select(func.count(ProductionRecord.id), func.min(ProductionRecord.date),
                                  func.max(ProductionRecord.date)).where(ProductionRecord.dataset_id == ds.id)).one()
    fresh = freshness(db, ds.id, n)
    plants = db.scalar(select(func.count(func.distinct(ProductionRecord.plant_id))).where(ProductionRecord.dataset_id == ds.id))
    return {"id": ds.id, "name": ds.name, "source": ds.source, "data_type": ds.data_type, "is_demo": ds.is_demo,
            "description": ds.description, "created_at": ds.created_at.isoformat() if ds.created_at else None,
            "freshness": fresh, "record_count": n, "date_min": str(mn) if mn else None, "date_max": str(mx) if mx else None, "plant_count": plants}


# ---------- rankings ----------
def rankings(db: Session, f: Filters, compare_previous: bool = True) -> dict:
    full, ds = load_frame(db, f)
    weights = get_weights(db)
    out = {"dataset": dataset_summary(db, ds), "filters": f.describe(), "weights": weights}
    if full.empty:
        return {**out, "empty": True, "plants": [], "message": "No records match the selected filters."}
    ref = sc.reference_costs(full)
    cur = slice_dates(full, f.date_from, f.date_to)
    if cur.empty:
        return {**out, "empty": True, "plants": [], "message": "No records in the selected period."}
    least = get_min_coverage(db)
    ranked = sc.rank_plants(_plant_kpis(cur, ref), weights, least)
    prev_info = None
    if compare_previous:
        w = _previous_window(f, full)
        if w:
            pdf = slice_dates(full, *w)
            if not pdf.empty:
                prev = {r["plant_id"]: r for r in sc.rank_plants(_plant_kpis(pdf, ref), weights, least)}
                prev_info = {"date_from": str(w[0]), "date_to": str(w[1])}
                for r in ranked:
                    p = prev.get(r["plant_id"])
                    r["previous"] = None if not p else {"overall_score": p["overall_score"], "rank": p["rank"]}
                    if p and p["overall_score"] is not None and r["overall_score"] is not None:
                        r["score_change"] = r["overall_score"] - p["overall_score"]
                        r["rank_change"] = (p["rank"] - r["rank"]) if (p["rank"] and r["rank"]) else None
    if not (f.plant_ids or f.product_id or f.category_id or f.upload_id):      # registered but without records: listed, never scored
        have = {r["plant_id"] for r in ranked}
        out["unscored"] = [{"plant_id": p.id, "plant": p.name, "status": p.status, "reason": "Insufficient data"}
                           for p in db.scalars(select(Plant).where(Plant.status != "Archived").order_by(Plant.name)) if p.id not in have and (f.scope is None or p.id in f.scope)]
    period = {"date_from": str(cur.date.min().date()), "date_to": str(cur.date.max().date())}
    return _clean({**out, "empty": False, "min_coverage": least, "plants": ranked, "period": period, "previous_period": prev_info,
                   "reference_costs": {str(int(k)): v for k, v in ref.items()}})


# ---------- trends ----------
FREQ = {"day": "D", "week": "W", "month": "M", "quarter": "Q", "year": "Y"}


def trends(db: Session, f: Filters, granularity: str = "month") -> dict:
    if granularity not in FREQ:
        raise ApiError(422, "bad_granularity", f"granularity must be one of {list(FREQ)}")
    full, ds = load_frame(db, f)
    weights = get_weights(db)
    df = slice_dates(full, f.date_from, f.date_to)
    if df.empty:
        return {"empty": True, "granularity": granularity, "periods": [], "series": []}
    ref = sc.reference_costs(full)
    df = df.copy()
    per = df.date.dt.to_period(FREQ[granularity])
    df["period"] = per.dt.start_time.dt.strftime("%Y-%m-%d")
    rows, network, least = [], [], get_min_coverage(db)
    for period, g in df.groupby("period"):
        pk = _plant_kpis(g, ref)
        ranked = sc.rank_plants(pk, weights, least) if granularity != "day" else []
        rk = {r["plant_id"]: r for r in ranked}
        for pid, (name, k) in pk.items():
            r = rk.get(pid)
            rows.append({"period": period, "plant_id": pid, "plant": name, "production": k.get("total_production"),
                         "cost_index": k.get("cost_index"), "total_cost": k.get("total_cost"),
                         "rejection_rate": k.get("rejection_rate"), "utilization": k.get("capacity_utilization"),
                         "availability": k.get("machine_availability"), "on_time_delivery": k.get("on_time_delivery"),
                         "score": r["overall_score"] if r else None, "rank": r["rank"] if r else None})
        nk = sc.compute_kpis(g, ref)
        network.append({"period": period, "production": nk.get("total_production"), "total_cost": nk.get("total_cost"),
                        "rejection_rate": nk.get("rejection_rate"), "utilization": nk.get("capacity_utilization")})
    periods = sorted({r["period"] for r in rows})
    note = None
    if len(periods) < 2:
        note = f"Only {len(periods)} {granularity} period(s) in the selected range - a trend needs at least 2."
    return _clean({"empty": False, "granularity": granularity, "periods": periods, "rows": rows,
                   "network": network, "note": note})


# ---------- overview ----------
def overview(db: Session, f: Filters) -> dict:
    full, ds = load_frame(db, f)
    base = {"dataset": dataset_summary(db, ds), "filters": f.describe()}
    df = slice_dates(full, f.date_from, f.date_to)
    if df.empty:
        return {**base, "empty": True, "message": "No records match the selected filters."}
    weights = get_weights(db)
    ref = sc.reference_costs(full)
    net = sc.compute_kpis(df, ref)
    ranked = sc.rank_plants(_plant_kpis(df, ref), weights, get_min_coverage(db))
    scored = [r for r in ranked if r["rank"]]
    plants = [{"plant_id": r["plant_id"], "plant": r["plant"], "score": r["overall_score"], "rank": r["rank"],
               "coverage": r["coverage"], "status": r["status"], "partial_score": r["partial_score"], "reliability": r["reliability"], **{k: r["kpis"].get(k) for k in (
                   "total_production", "total_cost", "cost_index", "cost_per_unit", "acceptance_rate", "rejection_rate",
                   "capacity_utilization", "machine_availability", "downtime_hours", "on_time_delivery")}} for r in ranked]
    t = trends(db, f, "month")
    avg_score = float(np.mean([r["overall_score"] for r in scored])) if scored else None
    return _clean({**base, "empty": False, "network": net, "avg_score": avg_score, "plant_count": len(ranked), "scored_count": len(scored), "min_coverage": get_min_coverage(db),
                   "best": ({"plant": scored[0]["plant"], "score": scored[0]["overall_score"]} if scored else None),
                   "lowest": ({"plant": scored[-1]["plant"], "score": scored[-1]["overall_score"]} if len(scored) > 1 else None),
                   "plants": plants, "monthly": t.get("rows", []), "monthly_network": t.get("network", [])})


# ---------- single plant ----------
def plant_detail(db: Session, plant_id: int, f: Filters) -> dict:
    plant = db.get(Plant, plant_id)
    if not plant:
        raise ApiError(404, "plant_not_found", f"Plant {plant_id} does not exist.")
    f2 = Filters(**{**f.__dict__, "plant_ids": []})  # network context needed for relative scoring
    full, ds = load_frame(db, f2)
    weights = get_weights(db)
    ref = sc.reference_costs(full)
    cur = slice_dates(full, f.date_from, f.date_to)
    least = get_min_coverage(db)
    ranked = sc.rank_plants(_plant_kpis(cur, ref), weights, least) if not cur.empty else []
    me = next((r for r in ranked if r["plant_id"] == plant_id), None)
    hist = []
    if not cur.empty:
        cur = cur.copy()
        cur["period"] = cur.date.dt.to_period("M").dt.start_time.dt.strftime("%Y-%m-%d")
        for period, g in cur.groupby("period"):
            rk = sc.rank_plants(_plant_kpis(g, ref), weights, least)
            mine = next((r for r in rk if r["plant_id"] == plant_id), None)
            if mine:
                hist.append({"period": period, "score": mine["overall_score"], "rank": mine["rank"], "of": sum(1 for r in rk if r["rank"])})
    comp = [{"product_id": c.product_id, "product": c.product.name, "category": c.product.category.name if c.product.category else None,
             "is_compatible": c.is_compatible, "approval_status": c.approval_status,
             "daily_capacity_units": c.daily_capacity_units, "constraints": c.constraints} for c in plant.compatibilities]
    return _clean({"plant": {"id": plant.id, "code": plant.code, "name": plant.name, "location": plant.location, "state": plant.state,
                             "region": plant.region, "capabilities": plant.capabilities, "status": plant.status,
                             "registered_capacity_units_per_day": plant.registered_capacity_units_per_day, "notes": plant.notes,
                             "is_demo": plant.is_demo},
                   "dataset": dataset_summary(db, ds), "freshness": freshness(db, ds.id, plant_id=plant_id), "compatibility": comp, "result": me, "history": hist,
                   "network_size": len(ranked),
                   "trends": trends(db, Filters(**{**f.__dict__, "plant_ids": [plant_id]}), "month")})


def compare(db: Session, plant_ids: list[int], f: Filters) -> dict:
    if len(plant_ids) < 2:
        raise ApiError(422, "need_two_plants", "Select at least two plants to compare.")
    r = rankings(db, Filters(**{**f.__dict__, "plant_ids": []}), compare_previous=False)
    if r.get("empty"):
        return r
    chosen = [p for p in r["plants"] if p["plant_id"] in plant_ids]
    return {**r, "plants": chosen}


# ---------- products ----------
def product_analysis(db: Session, f: Filters) -> dict:
    full, ds = load_frame(db, f)
    df = slice_dates(full, f.date_from, f.date_to)
    if df.empty:
        return {"empty": True, "rows": [], "message": "No records match the selected filters."}
    ref = sc.reference_costs(full)
    rows = []
    d = df[df.product_id.notna()]
    for (pid, plid), g in d.groupby(["product_id", "plant_id"]):
        k = sc.compute_kpis(g, ref)
        rows.append({"product_id": int(pid), "product": g["product"].iloc[0], "category": g["category"].iloc[0],
                     "plant_id": int(plid), "plant": g["plant"].iloc[0],
                     **{x: k.get(x) for x in ("total_production", "cost_per_unit", "cost_index", "acceptance_rate",
                                              "rejection_rate", "capacity_utilization", "target_achievement", "on_time_delivery")}})
    rows.sort(key=lambda r: (r["product"], r["cost_per_unit"] if r["cost_per_unit"] is not None else 1e18))
    unassigned = int(df.product_id.isna().sum())
    return _clean({"empty": False, "rows": rows, "records_without_product": unassigned,
                   "note": "Compares KPIs per product and plant. Use Plant Selection for a product-specific ranking of a specific order."})
