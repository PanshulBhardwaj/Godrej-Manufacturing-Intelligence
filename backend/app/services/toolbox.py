"""Approved, read-only tools the AI agents may ask for, and the facts each one yields.

A tool is a calculation agent plus a fixed list of settings. The model can only name a tool and fill in settings; code resolves every name
to a database record, checks every value, and runs the engine. A FACT is one engine figure with a label. Models refer to facts by id and
never see or write anything the engines did not calculate.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel
from sqlalchemy import select

from ..models import Destination, Plant, Product
from . import assistant as A
from .allocation import inr
from .solver import SOLVED


class ToolArgs(BaseModel):
    """One flat shape for every tool. Unused settings are null."""
    plant: str | None = None
    to_plant: str | None = None
    product: str | None = None
    destination: str | None = None
    quantity: int | None = None
    days: int | None = None
    share_pct: float | None = None
    request: str | None = None


@dataclass
class Fact:
    label: str
    value: str
    about: tuple = ()        # plant and product names the figure belongs to
    id: str = ""
    source: str = ""
    step: str = ""


@dataclass
class Tool:
    name: str
    agent: str
    label: str
    use: str                                  # what the planner is told
    fn: Callable
    facts: Callable[[dict], list[Fact]]
    needs: tuple = ()
    takes: tuple = ()
    sources: tuple = ()
    check: Callable | None = None             # (db, entities, data) -> list of checks, raises if a figure does not hold


pc, F = A._pc, Fact


def f_rank(d):
    out = []
    for p in d.get("plants", []):
        if not p["rank"]:
            continue
        k, n = p["kpis"], p["plant"]
        out.append(F(f"{n}: overall performance score out of 100, rank {p['rank']}", f"{p['overall_score']:.1f}", (n,)))
        if k.get("cost_index") is not None:
            v = (k["cost_index"] - 1) * 100
            out.append(F(f"{n}: unit cost compared with the network average for the same products", f"{abs(v):.1f}% {'above' if v > 0 else 'below'} average", (n,)))
        for key, lab in (("acceptance_rate", "share of units accepted"), ("on_time_delivery", "orders delivered on time"), ("capacity_utilization", "share of capacity used"), ("machine_availability", "machine availability")):
            if k.get(key) is not None:
                out.append(F(f"{n}: {lab}", pc(k[key]), (n,)))
    return out


def f_finance(d):
    if d.get("empty"):
        return []
    t, out = d["total"], [F("Whole network: manufacturing cost in the data period", inr(d["total"]["cost"]))]
    if t["contribution"] is not None:
        out += [F("Whole network: contribution before freight in the data period", inr(t["contribution"])), F("Whole network: contribution as a share of revenue", pc(t["contribution_pct"]))]
    if t["rejects_cost"] is not None:
        out.append(F("Whole network: cost of rejected units in the data period", inr(t["rejects_cost"])))
    for key, rows in (("product", d["products"]), ("plant", d["plants"])):
        for x in rows:
            if x["contribution"] is not None:
                out += [F(f"{x[key]}: contribution before freight in the data period", inr(x["contribution"]), (x[key],)), F(f"{x[key]}: contribution as a share of its revenue", pc(x["contribution_pct"]), (x[key],))]
    return out


def f_opps(d):
    return [F(f"{o['title']}: modelled saving in the data period (overlaps with others)", inr(o["saving"])) for o in d["items"][:12]]


def f_strategies(d):
    b, n = d["baseline"], d["months"]
    out = [F(f"Today's network scaled to {n} months: making cost", inr(b["making_cost"])), F(f"Today's network scaled to {n} months: freight", inr(b["freight"]))]
    if b["contribution"] is not None:
        out.append(F(f"Today's network scaled to {n} months: contribution after freight", inr(b["contribution"])))
    for s in d["strategies"]:
        h = f"{s['id']} {s['name']}"
        out += [F(f"{h}: gain over {n} months once fully in place", inr(s["saving"])), F(f"{h}: gain in the first {n} months if it starts after 3 months", inr(s["first_period_saving"]))]
        if s["contribution_change_pct"] is not None:
            out.append(F(f"{h}: rise in contribution", pc(s["contribution_change_pct"])))
        if s["sensitivity"]:
            out.append(F(f"{h}: low to high case", f"{inr(s['sensitivity'][0]['saving'])} to {inr(s['sensitivity'][1]['saving'])}"))
        if s["units_moved"]:
            out.append(F(f"{h}: units moved between plants", f"{s['units_moved']:,.0f}"))
            out.append(F(f"{h}: {'extra' if s['freight_saving'] < 0 else 'lower'} freight, already counted in the gain", inr(abs(s["freight_saving"]))))
            if s["busiest"]:
                z = s["busiest"]
                out.append(F(f"{h}: capacity used on the fullest line afterwards, {z['product']} at {z['plant']}", pc(z["used"], 0), (z["plant"], z["product"])))
        if s["id"] == "S1":
            out += [F(f"{h}: {m['product']} at {m['plant']}, {'increase' if m['change'] > 0 else 'decrease'} in units", f"{abs(m['change']):,.0f}", (m["plant"], m["product"])) for m in s["moves"]]
        if s["id"] == "S5":
            out += [F(f"{h}: part of the gain that comes from {p['plant']}", inr(p["saving"]), (p["plant"],)) for p in s["by_plant"]]
    return out


def f_growth(d):
    out = [F(f"Selling 1% more of every product: extra contribution over {d['months']} months, only if customers want it", inr(d["value_of_1pct_all"]))] if d["value_of_1pct_all"] else []
    for r in d["rows"]:
        out += [F(f"{r['product']}: spare capacity compared with today's volume", pc(r["spare_pct"]), (r["product"],)), F(f"{r['product']}: contribution from one extra unit, made at {r['plant']}", f"₹{r['per_unit']:.2f}", (r["product"], r["plant"]))]
    return out


def f_freight(d):
    out = [F(f"Whole network: estimated freight over {d['months']} months", inr(d["total"]))]
    for p in d["products"]:
        out += [F(f"{p['product']}: freight as a share of making plus freight cost", pc(p["share_of_cost"]), (p["product"],)),
                F(f"{p['product']}: freight per unit from {p['cheapest_plant']}, the cheapest", f"₹{p['cheapest']:.2f}", (p["product"], p["cheapest_plant"])),
                F(f"{p['product']}: freight per unit from {p['dearest_plant']}, the dearest", f"₹{p['dearest']:.2f}", (p["product"], p["dearest_plant"]))]
    return out + [F(f"{p['plant']}: estimated freight over {d['months']} months", inr(p["cost"]), (p["plant"],)) for p in d["by_plant"]]


def f_shift(d):
    if d["total_change"] is None:
        return []
    w, up = (lambda v: inr(abs(v))), (lambda v: "extra" if v > 0 else "saving in")
    h = f"Move {d['share'] * 100:g}% from {d['from']} to {d['to']}"
    out = [F(f"{h}: {up(d['total_change'])} total cost in the data period" + ("" if d["freight_included"] else ", freight NOT included"), w(d["total_change"]), (d["from"], d["to"]))]
    if d["freight_change"] is not None:
        out.append(F(f"{h}: {up(d['freight_change'])} freight", w(d["freight_change"]), (d["from"], d["to"])))
    for r in d["rows"]:
        out.append(F(f"{h}, {r['product']}: units that fit" + (" (limited by capacity)" if r["limited_by_capacity"] else ""), f"{r['moved']:,.0f} of {r['requested']:,.0f}", (r["product"], d["from"], d["to"])))
        out.append(F(f"{h}, {r['product']}: {up(r['making_change'])} making cost", w(r["making_change"]), (r["product"], d["from"], d["to"])))
    return out


def f_select(d):
    p, out = d["product"]["name"], []
    for x in d["ranking"]:
        out.append(F(f"{p} at {x['plant']}: suitability score out of 100", f"{x['suitability']['score']:.1f}", (p, x["plant"])))
        if x["est_unit_cost"] is not None:
            out.append(F(f"{p} at {x['plant']}: making cost per unit, before freight", f"₹{x['est_unit_cost']:.2f}", (p, x["plant"])))
        if x["acceptance_rate"] is not None:
            out.append(F(f"{p} at {x['plant']}: share of units accepted", pc(x["acceptance_rate"]), (p, x["plant"])))
    return out


def f_alloc(d):
    if d["status"] not in SOLVED:
        return []
    p, pr, de = d["plan"], d["product"]["name"], d["destination"]["name"]
    who = tuple(x["plant"] for x in p["rows"])
    out = [F(f"{pr} to {de}: lowest delivered cost, made at {' and '.join(who)}", inr(p["landed"]), (pr, *who)), F(f"{pr} to {de}: delivered cost per unit", f"₹{p['landed_per_unit']:.2f}", (pr, *who)), F(f"{pr} to {de}: freight and handling", inr(p["logistics"]), (pr, *who))]
    return out + [F(f"{pr} to {de}: delivered cost if made only at {o['plant']}", inr(o["plan"]["landed"]), (pr, o["plant"])) for o in d["options"] if o["plan"]]


def f_outage(d):
    b, s, c, p, off = d["baseline"], d["scenario"], d["comparison"], d["product"]["name"], d["outages"][0]["plant"]
    q = f"{p}, test order of {d['request']['quantity']:,.0f} units"
    if "not_solved" in (b["status"], s["status"]):
        return [F(f"{q}: result", "not calculated, because the solver did not finish", (p,))]
    if b["status"] not in SOLVED:                     # the order itself is too big: say nothing about the stoppage
        return [F(f"{q}: result even with every plant running", "too large to make before the deadline", (p,))]
    out = [F(f"{q}: making cost with every plant running", inr(b["total_cost"]), (p,))]
    if s["status"] in SOLVED:
        return out + [F(f"{q}: extra making cost with {off} stopped", inr(c["cost_delta"]), (p, off)), F(f"{q}: extra working days needed with {off} stopped", f"{c['days_delta']:g}", (p, off))]
    return out + [F(f"{q}: result with {off} stopped", "cannot be made before the deadline", (p, off))]


def f_figures(d):
    """Every cell of a question-engine table, named by its row, its column and what was asked."""
    t, out = d["table"], []
    if not t:
        return [F(d["read_as"], d["headline"].rstrip("."), tuple(d["about"]))] if d["headline"] else []
    for r in t["rows"][:12]:
        for c, v in zip(t["columns"][1:], r[1:]):
            if v not in ("n/a", "-"):
                out.append(F(f"{r[0]}: {c[0].lower() + c[1:]} ({d['read_as']})", v, tuple(n for n in d["known"] if n == r[0]) or tuple(d["about"])))
    return out[:40]


def a_figures(db, e, r):
    return e["figures"](db)


def c_figures(db, e, d):
    return d["checks"]


def c_finance(db, e, d):
    return A.v_money(db, e, {"finance": d})["checks"]


def c_strategies(db, e, d):
    return A.v_strategies(db, e, {"strategies": d})["checks"]


def c_alloc(db, e, d):
    return A.v_allocation(db, e, {"allocate": d, "eligibility": A.a_selection(db, e, {}), "lanes": A.a_lanes(db, e, {})})["checks"]


R, M, L, O, P = A.REC, A.MD, A.LANE, "Order book", "Selling prices"
TOOLS = {t.name: t for t in (
    Tool("look_up_measures", "Business measures", "Looking up the figures it asked for", "Any measure by plant, product or month, a trend, the reasons for a change, or a what-if. Setting: request, one plain question such as 'reject rate by plant in August', 'trend of energy cost per unit at Baddi' or 'what if freight rises by 10%'.", a_figures, f_figures, ("request",), sources=(R,), check=c_figures),
    Tool("plant_performance", "Plant intelligence", "Comparing plant performance", "Scores every plant on cost, quality, delivery, capacity and reliability.", A.a_rank, f_rank, sources=(R, "Scoring weights")),
    Tool("profit_by_product_and_plant", "Profitability intelligence", "Calculating contribution", "Revenue, manufacturing cost and contribution for every product and plant.", A.a_summary, f_finance, sources=(R, P), check=c_finance),
    Tool("savings_opportunities", "Cost intelligence", "Looking for avoidable cost", "Lists individual cost gaps between plants (rejects, labour, energy, volume). They overlap.", A.a_opps, f_opps, sources=(R, M, L, O)),
    Tool("compare_strategies", "Network strategy", "Recalculating the whole network for each strategy", "Values six network strategies (S1 to S6) over the horizon without double counting. Needed for any profit or cost strategy question.", A.a_strategies, f_strategies, sources=(R, M, L, O, P), check=c_strategies),
    Tool("freight_across_network", "Logistics intelligence", "Working out freight across the network", "Freight per unit and per plant, based on where approved orders go.", A.a_freight, f_freight, sources=(L, O)),
    Tool("spare_capacity", "Capacity intelligence", "Measuring spare capacity", "Spare capacity per product and what extra sales would be worth.", A.a_growth, f_growth, sources=(R, M, P)),
    Tool("move_production", "Production optimisation", "Recalculating a production move", "Effect of moving a share of one plant's volume to another. Settings: plant (from), to_plant, share_pct 1-100, optional product.", A.a_shift, f_shift, ("plant", "to_plant", "share_pct"), ("product",), (R, M, O)),
    Tool("best_plant_for_product", "Product intelligence", "Checking which plants suit a product", "Ranks the plants that can make one product. Setting: product.", A.a_selection, f_select, ("product",), (), (R, M)),
    Tool("allocate_order", "Order allocation", "Finding the lowest delivered cost", "Lowest delivered cost for one order. Settings: product, destination, quantity, optional days.", A.a_allocate, f_alloc, ("product", "destination", "quantity"), ("days",), (R, M, L, O), c_alloc),
    Tool("plant_outage", "Risk intelligence", "Re-planning without a plant", "What happens to a test order if a plant stops. Settings: plant, product, quantity, optional days (length of the stop).", A.a_outage, f_outage, ("plant", "product", "quantity"), ("days",), (R, M)),
)}


def catalogue(access=None, ask: bool = False) -> str:
    """The tools this person may use. The model never hears about the others."""
    return "\n".join(f"- {t.name}: {t.use}" for t in TOOLS.values() if (ask or t.name != "look_up_measures") and not (access and access.refuse(t.name)))


def names(db, scope: tuple | None = None) -> dict[str, list[tuple[int, str]]]:
    return {"plant": [(p.id, p.name) for p in db.scalars(select(Plant).where(Plant.status != "Archived")) if scope is None or p.id in scope], "product": [(p.id, p.name) for p in db.scalars(select(Product))], "destination": [(d.id, d.name) for d in db.scalars(select(Destination))]}


def _find(kind: str, text: str, known: dict) -> tuple[int, str]:
    rows, w = known["plant" if kind == "to_plant" else kind], set(A._words(text)) - {"plant", "godrej", "the"}
    exact = [r for r in rows if r[1].lower() == text.strip().lower()]
    hit = exact or [r for r in rows if w and w <= set(A._words(r[1]))]
    if len(hit) != 1:
        raise ValueError(f"{kind.replace('_', ' ')} '{text[:40]}' " + ("matches more than one record" if hit else "is not in the data"))
    return hit[0]


def prepare(tool: str, args: ToolArgs, known: dict, base: dict) -> tuple[dict, dict]:
    """Check a requested step. Returns (entities for the engine, settings to show). Raises ValueError with a reason the model can act on."""
    t = TOOLS.get(tool)
    if not t:
        raise ValueError(f"'{tool[:40]}' is not an approved tool")
    e, shown, ids = dict(base), {}, {}
    for k in (*t.needs, *t.takes):
        v = getattr(args, k)
        if v in (None, ""):
            if k in t.needs:
                raise ValueError(f"{tool} needs {k}")
            continue
        if k in ("plant", "to_plant", "product", "destination"):
            ids[k], shown[k] = _find(k, v, known)
        elif k == "request":
            shown[k] = str(v)[:200]
        else:
            lo, hi = {"quantity": (1, 100_000_000), "days": (1, 365), "share_pct": (0.1, 100)}[k]
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be between {lo:g} and {hi:g}")
            shown[k] = v
    if "plant" in ids:
        e["plant_ids"] = [ids["plant"]] + ([ids["to_plant"]] if "to_plant" in ids else [])
        if len(set(e["plant_ids"])) < len(e["plant_ids"]):
            raise ValueError("plant and to_plant must be different")
    if "product" in ids:
        e["product_id"], e["product"] = ids["product"], shown["product"]
    if "destination" in ids:
        e["destination_id"], e["destination"] = ids["destination"], shown["destination"]
    e.update({k: shown[k] for k in ("quantity", "days") if k in shown})
    if "share_pct" in shown:
        e["share"] = shown["share_pct"] / 100
    return e, shown
