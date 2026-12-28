"""Puts the calculations together for the screens. No figure is worked out here."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
from sqlalchemy.orm import Session

from . import analytics as an
from . import causes, freshness as fr, impact
from . import investigate as iv
from . import reasons as rs
from . import rootcause as rc
from . import scoring as sc
from .analytics import ApiError

CAT = {"operational": "downtime", "delivery": "delivery", "quality": "quality"}


def _all(db: Session, f: rc.F):
    p, ds = rc.production(db, f)
    es = {d: rc.load(db, d, f) for d in rc.DOMAINS if f.may(d)}
    return p, ds, es


def options(db: Session, f: rc.F) -> dict:
    o = rc.options(db, f)
    g = rc.F(dataset_id=f.dataset_id, scope=f.scope, data=f.data)
    span = {d: [str(e.day.min().date()), str(e.day.max().date())] if len(e := rc.load(db, d, g)) else None for d in rc.DOMAINS if f.may(d)}
    x = [s for s in span.values() if s]
    return an._clean({**o, "detail": span, "detail_from": max(min(s[0] for s in x), o["from"] or "") if x else None, "detail_to": min(max(s[1] for s in x), o["to"] or "9999") if x else None, "states": rs.STATES})


def overview(db: Session, f: rc.F) -> dict:
    p, ds, es = _all(db, f)
    if not es:
        raise ApiError(403, "not_allowed", "Your role does not include downtime, delivery or quality.")
    wide = replace(f, plant_ids=())
    wp = rc.production(db, wide)[0] if f.plant_ids else p
    doms = {d: rc.domain(db, d, p, e, f) for d, e in es.items()}
    an_ = causes.analyse(db, f, loaded=(p, ds, es))
    items = [x for x in an_["items"] if not f.narrow or _fits(x, f)]
    inv = iv.listing(db, f)
    by = {i["finding_key"]: i for i in reversed(inv["items"]) if i["status"] != "closed"}
    for x in items:
        x["investigation"] = {k: by[x["key"]][k] for k in ("id", "status", "status_label")} if x["key"] in by else None
    all_es = {d: rc.load(db, d, wide) for d in es} if f.plant_ids else es
    ps = rc.plants(wp, all_es, f)
    if f.plant_ids:
        for q in ps:
            q["selected"] = q["plant_id"] in f.plant_ids
    lim = fr.limits(db)
    from .automation import today
    age = (today() - p.date.max().date()).days if len(p) else None
    return an._clean({"dataset": {"id": ds.id, "name": ds.name, "data_type": ds.data_type}, "from": p.date.min() if len(p) else None, "to": p.date.max() if len(p) else None, "age_days": age, "stale": bool(age is not None and age > lim["stale_after"]), "narrow": f.narrow, "subjects": doms, "plants": ps, "findings": items[:40], "finding_count": len(items),
                      "recurring": sum(x["kind"] == "repeat" for x in items), "links": an_["links"], "money": impact.estimate(db, f, p, es) if not f.narrow else None, "investigations": {k: inv[k] for k in ("open", "to_review", "overdue")}, "levels": an_["levels"], "priority_rule": an_["priority_rule"], "hidden": [rc.DOMAINS[d][0] for d in rc.DOMAINS if d not in es],
                      "loaded": {d: len(e) for d, e in es.items()}})


def _fits(x: dict, f: rc.F) -> bool:
    s = x["subject"]
    return all([not f.machine_id or s.get("machine_id") == f.machine_id, not f.reason_id or (x["query"] or {}).get("reason_id") == f.reason_id, not f.line or s.get("line") == f.line, not f.missing or x["status"] == "unknown", not f.department, not f.severity or f.severity in ("High", "Critical") and (x["severe"] or 0) >= .5])


def subject(db: Session, dom: str, f: rc.F) -> dict:
    if not f.may(dom):
        raise ApiError(403, "not_allowed", f"Your role does not include {rc.DOMAINS[dom][0].lower()}.")
    p, _ = rc.production(db, f)
    return an._clean(rc.domain(db, dom, p, rc.load(db, dom, f), f))


def behind_score(db: Session, plant_id: int, cat: str, f: rc.F) -> dict:
    """Detailed records behind a category score of Compare plants. The score itself is not touched."""
    dom = CAT[cat]
    if not f.may(dom):
        raise ApiError(403, "not_allowed", f"Your role does not include {rc.DOMAINS[dom][0].lower()}.")
    g = replace(f, plant_ids=(plant_id,), machine_id=None, line=None, department=None, reason_id=None, missing=False, severity=None)
    p, _ = rc.production(db, g)
    d = rc.domain(db, dom, p, rc.load(db, dom, g), g)
    items = [x for x in causes.analyse(db, g)["items"] if x["domain"] == dom or x["kind"] == "cross" and dom in ("delivery", "downtime")]
    return an._clean({"domain": dom, "unit": d["unit"], "label": d["label"], "loaded": d["loaded"], "total": d["total"], "with_reason": d["explained"], "missing": d["unexplained"], "missing_share": d["unexplained_share"], "from": d["from"], "to": d["to"], "conflict": d["conflict"], "reasons": d["reasons"], "monthly": d["monthly"], "trend": d["trend"], "machines": (d["detail"].get("machines") or [])[:5], "products": d["by_product"][:6], "batches": (d["detail"].get("batches") or [])[:5],
                      "lead_months": d["detail"].get("lead_months"), "days_late": d["detail"].get("days_late_mean"), "findings": items[:4], "levels": causes.STATUS})


def underperforming(db: Session, f: rc.F, plant_id: int) -> dict:
    """Weakest score categories of a plant together with what the records say about them."""
    hide = tuple(c for k, cols in rc._columns().items() if k not in f.data for c in cols)
    df, _ = an.load_frame(db, an.Filters(dataset_id=f.dataset_id, scope=f.scope, hide=hide))
    cur = an.slice_dates(df, f.date_from, f.date_to)
    ranked = sc.rank_plants(an._plant_kpis(cur, sc.reference_costs(df)), an.get_weights(db), an.get_min_coverage(db))
    me = next((r for r in ranked if r["plant_id"] == plant_id), None)
    if not me:
        return {"plant": None}
    cats = sorted(((c["score"], k, c["label"], c["weight_normalised"] * (100 - c["score"])) for k, c in me["categories"].items() if c["score"] is not None and c["weight"] > 0), key=lambda t: -t[3])
    return an._clean({"plant": me["plant"], "score": me["overall_score"], "rank": me["rank"], "of": sum(1 for r in ranked if r["rank"]), "categories": [{"key": k, "label": l, "score": s, "lost": lost} for s, k, l, lost in cats], "average": float(np.mean([r["overall_score"] for r in ranked if r["overall_score"] is not None])) if any(r["overall_score"] is not None for r in ranked) else None})
