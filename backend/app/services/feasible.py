"""Can this plan really be carried out? Lines, changeovers, people and materials, and one clear answer.

  VERIFIED FEASIBLE        everything was checked against data of the company
  CONDITIONAL              it works if something named happens, for example a confirmed delivery arrives
  PARTIALLY VERIFIED       some things could not be checked, because the data is not there. They are named
  INFEASIBLE               a checked limit makes it impossible
  CALCULATION UNAVAILABLE  the calculation did not finish, or a figure it needs is missing

This is about whether the work can be done. Whether the plan is the cheapest one is said separately, by the solver status."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from ..models import Setting
from . import planner as pl

LABEL = {"verified": "Verified feasible", "conditional": "Conditional", "partial": "Partially verified", "infeasible": "Infeasible", "unavailable": "Calculation unavailable"}
ORDER = ("infeasible", "unavailable", "partial", "conditional", "verified")
COUNTS = ("eligible", "capacity", "plant_limit", "quality", "lines", "changeover", "people", "materials", "age")      # a freight price says nothing about feasibility
STALE_DAYS = 7                      # a stock count older than this is a condition, not a fact
KEY = "approval_minimum"


def minimum(db: Session) -> str:
    row = db.get(Setting, KEY)
    return (row.value or {}).get("level", "partial") if row else "partial"


def c(key, label, status, text):
    return {"key": key, "label": label, "status": status, "text": text}


def names(xs) -> str:
    xs = sorted(set(xs))
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1] if xs else ""


def say_qty(q: float, unit: str) -> str:
    return f"{q:,.0f} {unit}" if q >= 100 or float(q).is_integer() else f"{q:,.2f} {unit}"


def day(d) -> str:
    return f"{d.day} {d:%B %Y}"


def checks(R: pl.Resources, used: list[dict], rows: list[dict]) -> list[dict]:
    """used: the plants of the plan. rows: the plan's lines, with their schedules. Four checks that need the company's own set-up data."""
    out, row = [], {r["plant_id"]: r for r in rows}
    det = [p for p in used if p.get("pp") and p["pp"].detailed]
    no = [p["plant"] for p in used if p not in det]
    late = [p["plant"] for p in det if p.get("unscheduled")]
    if no:
        out.append(c("lines", "Production lines and shifts", "not_verified", f"No lines and shifts are set up for {names(no)}, so the plan uses the plant's daily figures."))
    elif late:
        out.append(c("lines", "Production lines and shifts", "conditional", f"The order has its own times on the lines. But earlier orders at {names(late)} were approved before the lines were set up. They count in the daily totals and have no times yet."))
    else:
        ot = sum(r.get("overtime_hours") or 0 for r in rows)
        out.append(c("lines", "Production lines and shifts", "conditional" if ot else "verified", f"Needs {ot:,.1f} hours of overtime." if ot else "Every hour of the order has a place on a line, outside breaks, closed days and maintenance, and around approved orders."))
    gaps = [p["plant"] for p in det if any(not pl.change(R, l.id, s.product_id, p["pp"].product)[2] or not pl.change(R, l.id, p["pp"].product, s.product_id)[2] for l in p["pp"].lines for s in R.slots.get(l.id, ()))
            or any(len(R.makes[l.id]) > 1 and not R.changes and R.change_default is None for l in p["pp"].lines)]
    out.append(c("changeover", "Changeover times", "not_verified", f"Lines and shifts are not set up for {names(no)}." if no else f"Some changeover times at {names(gaps)} are missing. They were counted as zero, so the order may take longer.") if no or gaps else
               c("changeover", "Changeover times", "verified", "Changing over from the product before, and to the product after, is included."))
    blind = [p["plant"] for p in used if not (p.get("pp") and p["pp"].detailed and p["pp"].staff_known())]
    other = [p["plant"] for p in det if p["plant"] not in blind and any(s.kind == "make" and not p["pp"]._needs(s.product_id, s.line_id) for l in p["pp"].R.lines.values() if l.plant_id == p["plant_id"] for s in R.slots.get(l.id, ()))]
    out.append(c("people", "People per shift", "not_verified", f"The people per shift, or the crew this product needs, are not on file for {names(blind)}.") if blind else
               c("people", "People per shift", "conditional", f"There are enough people for this order. The crew of some approved orders at {names(other)} is not on file, so it could not be counted.") if other else
               c("people", "People per shift", "verified", "Every shift of the plan has enough people with the right skill."))
    out.append(_materials(R, used, row))
    return out


def _materials(R, used, row) -> dict:
    k = ("materials", "Raw materials")
    bad = [f"{p['plant']}: {p['pp'].recipe_error}" for p in used if p.get("pp") and p["pp"].recipe_error]
    none = [p["plant"] for p in used if not (p.get("pp") and p["pp"].need)]
    if bad:
        return c(*k, "not_verified", " ".join(bad))
    if none:
        return c(*k, "not_verified", f"Raw material availability has not been verified. No approved recipe is on file for this product at {names(none)}.")
    cond, today = [], R.now.date()
    for p in used:
        r = row.get(p["plant_id"]) or {}
        if r.get("uses_incoming"):
            cond.append(f"{p['plant']} needs confirmed deliveries to arrive on time.")
        old = {m: R.counted.get((p["plant_id"], m)) for m in p["pp"].need}
        stale = [d for d in old.values() if d and (today - d).days > STALE_DAYS]
        if stale:
            cond.append(f"Some stock at {p['plant']} was last counted on {day(min(stale))}.")
    return c(*k, "conditional", "Enough material, on conditions. " + " ".join(cond)) if cond else c(*k, "verified", "All materials of the approved recipe are there on the day they are needed, after other orders and the safety stock.")


def verdict(out: dict) -> dict:
    """The one answer for a finished calculation."""
    st, ch = out["status"], [x for x in out.get("checks", []) if x["key"] in COUNTS]
    miss, cond = [x for x in ch if x["status"] == "not_verified"], [x for x in ch if x["status"] in ("conditional", "estimated")]
    if st == "infeasible":
        s, text = "infeasible", out.get("message") or "A limit makes this order impossible."
    elif st == "not_solved":
        s, text = "unavailable", out.get("message") or "The calculation did not finish."
    elif miss:
        s, text = "partial", f"The checks that could be made are passed. Not checked: {', '.join(x['label'].lower() for x in miss)}."
    elif cond:
        s, text = "conditional", "The plan works on these conditions: " + " ".join(x["text"] for x in cond)
    else:
        s, text = "verified", "Every check was made against your own data, and passed."
    return {"status": s, "label": LABEL[s], "text": text, "not_checked": [x["label"] for x in miss], "conditions": [x["text"] for x in cond]}


def allowed(db: Session, f: dict) -> str | None:
    """Why this plan may not be approved under the company's own rule, or None."""
    need = minimum(db)
    return None if ORDER.index(f["status"]) >= ORDER.index(need) else f"Your company only approves plans that are at least “{LABEL[need].lower()}”. This one is “{LABEL[f['status']].lower()}”. {f['text']}"


# ---------------- the parts of a plan line that come from the detailed schedule ----------------
def detail(R: pl.Resources, p: dict, run: pl.Result | None) -> dict:
    if run is None:
        return {}
    line = lambda i: R.lines[i].name
    out = {"schedule": [{"line_id": s.line, "line": line(s.line), "shift_id": s.shift, "start": s.start.isoformat(), "end": s.end.isoformat(), "kind": s.kind, "units": round(s.units, 3), "overtime": s.overtime} for s in run.slots],
           "changeover_minutes": round(sum((s.end - s.start) / pl.MIN for s in run.slots if s.kind == "changeover"), 1), "overtime_hours": round(run.overtime_hours, 2), "overtime_priced": run.overtime_cost is not None,
           "uses_incoming": run.incoming, "gross_units": round(run.units, 2)}
    if run.slots:
        out["starts_at"], out["ends_at"] = run.slots[0].start.isoformat(), run.end.isoformat()
    if run.need:
        last = (run.end - timedelta(milliseconds=1)).date() if run.end else R.now.date()
        out["recipe"] = {"id": run.recipe.id, "version": run.recipe.version}
        out["materials"] = [{**x, "arrives_enough_on": x["arrives_enough_on"] and x["arrives_enough_on"].isoformat()} for x in pl.shortages(R, p["plant_id"], run.need, run.units, last)]
        out["material_use"] = [[m, d.isoformat(), q] for (m, d), q in sorted(run.used.items())]
    if p["pp"].staff_known():
        crew: dict = {}
        for s in run.slots:
            if s.kind == "make":
                for sk, n in p["pp"]._needs(p["pp"].product, s.line).items():
                    crew[sk] = crew.get(sk, 0) + n * (s.end - s.start) / timedelta(hours=1)
        rate = {g.skill: g.cost_hour for g in R.staff.get(p["plant_id"], ()) if g.cost_hour is not None}
        out["labour"] = [{"skill": k, "hours": round(v, 1), "cost": round(v * rate[k], 2) if k in rate else None} for k, v in sorted(crew.items())]
    return out


def holding(p: dict, last: date, qty: int, plants: dict | None = None) -> dict | None:
    """What keeps a plant from doing more: line time, people, material, or the daily limit."""
    if not (p.get("pp") and p["pp"].active) or p["cap"] >= qty:
        return None
    n = p["pp"].limits(last)
    what = "daily" if n["all"] > p["cap"] else "material" if n["material"] < min(n["time"], n["people"]) else "people" if n["people"] < n["time"] else "time"
    text = {"daily": "The plant's daily limit and its approved orders set the limit.", "time": "There is no more free time on its lines.", "people": "There are not enough people per shift.", "material": "There is not enough material in time."}[what]
    lack = []
    if what == "material":
        gross = p["pp"].gross(min(qty, max(n["time"], 1)))
        lack = [x for x in pl.shortages(p["pp"].R, p["plant_id"], p["pp"].need, gross, last) if x["short"] > 1e-9][:5]
        R = p["pp"].R
        for x in lack:                                     # ideas for a person. Nothing is moved, bought or replaced here
            spare = [(n_, sum(l[2] for l in pl.Store(R, i, {x["material_id"]: 1}).lots[x["material_id"]] if l[1] <= R.now.date() < l[0])) for i, n_ in (plants or {}).items() if i != p["plant_id"]]
            x["elsewhere"] = [{"plant": a, "free": q} for a, q in sorted(spare, key=lambda s: -s[1]) if q > 0][:3]
            x["substitutes"] = sorted({R.materials[i.substitute_id].name for i in R.items.get(p["pp"].recipe.id, ()) if i.material_id == x["material_id"] and i.substitute_id in R.materials})
        if lack:
            text += " Short of " + ", ".join(f"{x['material']} ({say_qty(math.ceil(x['short']), x['unit'])})" for x in lack[:3]) + "."
    return {"what": what, "text": text, "without_people_limit": n["material"], "without_material_limit": n["people"], "line_time_only": n["time"],
            "short": [{**x, "arrives_enough_on": x["arrives_enough_on"] and x["arrives_enough_on"].isoformat()} for x in lack]}


def when(s: str) -> datetime:
    return datetime.fromisoformat(s)
