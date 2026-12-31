"""Business assistant: question -> plan -> specialised agents (parallel where independent) -> validation -> answer.

Design choices
* Agents are thin, typed wrappers around the deterministic engines. No agent can produce a number the engines did not.
* The planner is a dependency graph run on a thread pool: no extra framework is needed for graphs of 2-5 tasks, and there is
  nothing new to install. Each task has a timeout, one retry for transient database errors, and a structured result.
* This file works without a language model: parse() understands the question with rules, PLANS fixes which agents run.
* If an AI provider is configured, ask() hands over to orchestrator.py, which adds LLM reasoning agents AROUND the same engines and
  comes back here whenever the model is missing, fails or is not needed.
"""
from __future__ import annotations

import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable, Iterator

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from ..database import SessionLocal
from ..models import AgentRun, Destination, Plant, Product
from . import allocation as al
from . import analytics as an
from . import bizcal
from .solver import SOLVED
from . import llm
from . import logistics as lg
from . import profit as pf
from . import recommend as rc
from . import scenarios
from . import strategy as st
from .allocation import inr
from .analytics import ApiError

TIMEOUT = 30.0


class AgentResult(BaseModel):
    task: str
    agent: str
    label: str
    status: str            # ok | failed | skipped | not_needed
    attempts: int = 0
    duration_ms: int = 0
    error: str | None = None
    sources: list[str] = []
    kind: str = "calculation"
    model: str | None = None       # set only from a provider's reply
    tokens_in: int = 0
    tokens_out: int = 0
    llm_calls: int = 0
    data: Any = None


class NotNeeded(Exception):
    """Raised by a step whose condition is not met. This is a normal outcome, not a failure."""


@dataclass
class Task:
    name: str
    agent: str
    label: str                                # what the user sees while it runs
    fn: Callable[[Any, dict, dict], Any]      # (db, entities, results of dependencies) -> data
    deps: tuple = ()
    sources: tuple = ()
    optional: bool = False                    # the answer can still be given without it
    kind: str = "calculation"                 # calculation | check | action (all deterministic) | reasoning (a language model)
    timeout: float | None = None
    after: tuple = ()                         # wait for these too, but run even if they failed or were not needed
    tool: str | None = None                   # name in access.TOOLSET; decides which data and roles it needs
    needs: tuple = ()                         # further data this particular step reads
    attempts: int = 2
    retry_on: tuple = ()                      # extra error types worth retrying; a busy database always is


# ---------------- understanding ----------------
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
SCALE = {"k": 1e3, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "million": 1e6, "crore": 1e7, "crores": 1e7}
UNSUPPORTED = [(r"\binvest|\bexpan(d|sion)|new plant|capex|\broi\b|automat", "Investment planning", "capital cost, demand and price forecasts"),
               (r"forecast|demand|season|next (month|quarter|year)", "Demand forecasting", "historical sales or customer orders over at least 12 months"),
               (r"inventor|stock ?out|raw material stock|working capital", "Inventory", "material and finished-goods stock records"),
               (r"supplier|procure|vendor|purchas", "Supplier comparison", "supplier prices, lead times and quality records"),
               (r"carbon|emission|water|co2", "Carbon and water", "measured emissions and water use per plant")]


def _words(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).split()


def parse(db, question: str, context: dict | None = None) -> dict:
    q = " " + question.lower().strip() + " "
    toks = set(_words(q))
    ctx = context or {}
    stop = {"plant", "godrej", "the", "and", "original", "gold", "rich"}
    e: dict = {}
    plants = []
    for p in db.scalars(select(Plant).where(Plant.status != "Archived")):
        names = {w for w in _words(p.name) + [p.code.lower()] if len(w) > 2} - stop
        hit = [q.find(w) for w in names & toks]
        if hit:
            plants.append((min(hit), p.id, p.name))
    dests = []
    for d in db.scalars(select(Destination)):
        m = re.search(rf"\b{re.escape(d.name.lower())}\b", q)
        if m:
            dests.append((d, bool(re.search(rf"\b(for|to|in|into|at|about) {re.escape(d.name.lower())}\b", q)), m.start()))
    plants.sort()
    is_shift = bool(re.search(r"\b(shift|move|transfer)\w*\b", q))
    for d, prep, pos in dests:
        clash = next((x for x in plants if x[0] == pos), None)     # a name that is both a plant and a city, e.g. Guwahati
        if is_shift or (clash and not prep):
            continue
        if clash:
            plants.remove(clash)
        e["destination_id"], e["destination"] = d.id, d.name
    if plants:
        e["plant_ids"], e["plants"] = [p[1] for p in plants], [p[2] for p in plants]
    best = (0, None)
    for p in db.scalars(select(Product)):
        w = {x for x in _words(p.name) + _words(p.brand or "") if len(x) > 2 or x.isdigit()} - stop
        score = len(w & toks)
        if score > best[0]:
            best = (score, p)
    if best[1]:
        e["product_id"], e["product"] = best[1].id, best[1].name
    m = re.search(r"(\d+(?:\.\d+)?)\s*(%|percent)", q)
    if m:
        e["share"] = float(m[1]) / 100
    for m in re.finditer(r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|lakhs?|lac|million|crores?)?\b(?!\s*(%|percent|days?|weeks?|months?))", q):
        v = float(m[1].replace(",", "")) * SCALE.get(m[2] or "", 1)
        if v >= 100 and not (m[2] is None and "," not in m[1] and 2020 <= v <= 2100) and "₹" not in q[max(0, m.start() - 2):m.start()]:
            e["quantity"] = int(v)
            break
    today = bizcal.today()
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", q)
    n = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+(\d{4}))?", q)
    r = re.search(r"\b(\d{1,3})\s*(day|week|month)s?\b", q)
    try:
        if m:
            e["due_date"] = date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        elif n:
            d = date(int(n[3] or today.year), MONTHS[n[2]], int(n[1]))
            e["due_date"] = (d if n[3] or d >= today else d.replace(year=today.year + 1)).isoformat()
        elif r:
            e["days"] = int(r[1]) * {"day": 1, "week": 7, "month": 30}[r[2]]
    except ValueError:
        pass
    has = lambda rx: re.search(rx, q) is not None
    intent = None
    m = re.search(r"\b(\d{1,2})\s*months?\b", q)
    wide = has(r"network|overall|strateg|roadmap|company|whole business|manufacturing operation|all (our |the )?plants") or m or has(r"next year|coming year")
    if is_shift and (len(plants) >= 2 or "share" in e):
        intent = "shift"
    elif has(r"unavailab|shut|stops?\b|goes? down|breakdown|outage|offline|closed"):
        intent = "outage"
    elif has(r"allocat|fulfil|deliver") or (has(r"\b(make|manufactur\w*|produce|which plant|where|order|send|ship)\b") and "quantity" in e):
        intent = "allocate"
    elif has(r"transport|freight|logistic|shipping"):
        intent = "transport"
    elif wide and has(r"\b(increase|improve|raise|grow|boost|maximi[sz]e|strateg\w*|roadmap)\b") and has(r"profit|margin|contribution|cost|saving"):
        intent = "strategy"
        e["months"] = min(60, max(1, int(m[1]))) if m else 12
    elif has(r"losing|lose money|wast|save money|saving|reduce cost|cut cost|opportunit|increase (our )?profit|more profitable|improve profit"):
        intent = "opportunities"
    elif has(r"contribution|margin|most profitable|profit"):
        intent = "contribution"
    elif has(r"sustainab|energy|electricity|green"):
        intent = "energy"
    elif has(r"\bwhy\b|compare|versus|\bvs\b|better than|difference between") and plants:
        intent = "compare"
    else:
        for rx, name, needs in UNSUPPORTED:
            if has(rx):
                intent, e["topic"], e["needs"] = "unsupported", name, needs
                break
        if not intent and "product_id" in e and has(r"which|best|should|where|cheapest|who"):
            intent = "product_plant"
        elif not intent and has(r"best|worst|rank|perform|top plant|overall"):
            intent = "ranking"
    for rx, name, needs in UNSUPPORTED:                 # an investment question must not be answered as a profit question
        if has(rx) and intent in ("contribution", "ranking", "energy", "opportunities") and name != "Demand forecasting":
            intent, e["topic"], e["needs"] = "unsupported", name, needs
    if intent == "product_plant" and "destination_id" in e:      # a city was named, so delivered cost is what matters
        intent = "allocate"
    follow = False
    if not intent and ctx.get("intent") and e:          # "what about Delhi?"
        intent, follow = ctx["intent"], True
    if intent in ("allocate", "transport", "product_plant", "shift", "outage", "compare") and (follow or has(r"\b(it|this|that|same|instead)\b")):
        for k in ("product_id", "product", "destination_id", "destination", "quantity", "due_date", "days", "plant_ids", "plants", "share"):
            if k in ctx and k not in e:
                e[k] = ctx[k]
    return {"intent": intent or "unknown", **e}


# ---------------- agents ----------------
def _flt(e):
    a = e.get("access")
    return an.Filters(dataset_id=e.get("dataset_id"), scope=a.plants if a else None, hide=a.hide if a and e.get("intent") in ("ranking", "compare") else ())     # other engines run only for roles that may see everything they show


def _due(e):
    return date.fromisoformat(e["due_date"]) if e.get("due_date") else bizcal.today() + timedelta(days=e["days"]) if e.get("days") else None


def a_rank(db, e, r):
    return an.rankings(db, _flt(e), compare_previous=False)


def a_selection(db, e, r):
    return rc.recommend(db, {"dataset_id": e.get("dataset_id"), "product_id": e["product_id"], "quantity": e.get("quantity") or 1, "objective": "balanced",
                             "_allow_partial": True, "_ignore_commitments": True}, persist=False)


def a_lanes(db, e, r):
    d = db.get(Destination, e["destination_id"])
    return {str(k): {**v, "freight_per_truck": float(v["freight_per_truck"]), "loading_per_truck": float(v["loading_per_truck"])} for k, v in lg.lanes_to(db, d).items()}


def a_allocate(db, e, r):
    return al.allocate(db, {"dataset_id": e.get("dataset_id"), "product_id": e["product_id"], "destination_id": e["destination_id"], "quantity": e["quantity"], "due_date": _due(e)})


def a_summary(db, e, r):
    return pf.summary(db, _flt(e))


def a_opps(db, e, r):
    return pf.opportunities(db, _flt(e))


def a_strategies(db, e, r):
    return st.compare(db, _flt(e), e.get("months") or 12)


def a_growth(db, e, r):
    return st.growth(db, _flt(e), e.get("months") or 12)


def a_freight(db, e, r):
    return st.freight(db, _flt(e), e.get("months") or 12)


def v_strategies(db, e, r):
    return {"checks": st.check(db, _flt(e), r["strategies"])}


def a_shift(db, e, r):
    return pf.shift_production(db, _flt(e), e["plant_ids"][0], e["plant_ids"][1], e["share"], e.get("product_id"))


def a_outage(db, e, r):
    s = bizcal.today()
    return scenarios.outage_scenario(db, {"dataset_id": e.get("dataset_id"), "product_id": e["product_id"], "quantity": e["quantity"], "start_date": s, "deadline": _due({k: v for k, v in e.items() if k != "days"}) or s + timedelta(days=60),
                                          "objective": "cost", "outages": [{"plant_id": e["plant_ids"][0], "start_date": s, "end_date": s + timedelta(days=(e.get("days") or 14) - 1), "remaining_output_pct": 0}]}, "assistant")


def v_allocation(db, e, r):
    """Independent re-check of the allocation against the other agents' results."""
    a, sel, lanes, issues = r["allocate"], r["eligibility"], r["lanes"], []
    if a["status"] not in SOLVED:
        return {"checks": ["No plan was produced, so none was validated."]}
    ok = {x["plant_id"] for x in sel["ranking"]}
    p, upt = a["plan"], a["request"]["units_per_truck"]
    if sum(x["units"] for x in p["rows"]) != e["quantity"]:
        issues.append("units do not add up to the order")
    caps = {o["plant_id"]: o["available_units"] for o in a["options"]}
    for x in p["rows"]:
        if x["plant_id"] not in ok:
            issues.append(f"{x['plant']} is not eligible")
        if x["units"] > caps[x["plant_id"]]:
            issues.append(f"{x['plant']} is over capacity")
        if abs(x["freight"] - lanes[str(x["plant_id"])]["freight_per_truck"] * -(-x["units"] // upt)) > 0.05:
            issues.append(f"freight for {x['plant']} does not reconcile")
    if abs(sum(p[k] for k in ("manufacturing", "quality_loss", "freight", "handling", "setup", "changeover", "overtime")) - p["landed"]) > 0.05:
        issues.append("cost lines do not add up to the landed cost")
    if issues:
        raise ApiError(500, "validation_failed", "Validation failed: " + "; ".join(issues))
    return {"checks": ["Units add up to the order", "Every plant is eligible and within capacity", "Freight recalculated from the lane table", "Cost lines add up to the landed cost"]}


def v_money(db, e, r):
    s = r["finance"]
    if s.get("empty"):
        return {"checks": []}
    if abs(sum(p["cost"] for p in s["products"]) - s["total"]["cost"]) > 1 or abs(sum(p["cost"] for p in s["plants"]) - s["total"]["cost"]) > 1:
        raise ApiError(500, "validation_failed", "Validation failed: product and plant totals differ.")
    return {"checks": ["Product totals and plant totals agree"]}


REC, MD, LANE = "Production records", "Master data", "Freight lanes and assumptions"
T_RANK = Task("ranking", "Plant intelligence", "Comparing plant performance", a_rank, sources=(REC, "Scoring weights"), tool="plant_performance")
T_FIN = Task("finance", "Profitability intelligence", "Calculating contribution", a_summary, sources=(REC, "Selling prices"), tool="profit_by_product_and_plant")
T_FIN_OPT = Task("finance", "Profitability intelligence", "Calculating contribution", a_summary, sources=(REC, "Selling prices"), optional=True, tool="profit_by_product_and_plant")
T_SEL = Task("eligibility", "Product intelligence", "Checking plant compatibility and quality", a_selection, sources=(REC, MD), tool="best_plant_for_product")
T_LANE = Task("lanes", "Logistics intelligence", "Working out transport to the destination", a_lanes, sources=(LANE,), tool="allocate_order")
T_ALLOC = Task("allocate", "Order allocation", "Comparing landed cost within capacity", a_allocate, ("eligibility", "lanes"), (REC, MD, LANE, "Order book"), tool="allocate_order")
T_VAL = Task("validate", "Validation", "Re-checking the numbers", v_allocation, ("allocate", "eligibility", "lanes"), kind="check")
T_OPPS = Task("opportunities", "Cost intelligence", "Looking for avoidable cost", a_opps, sources=(REC, MD, LANE, "Order book"), tool="savings_opportunities")
T_STRAT = Task("strategies", "Network strategy", "Recalculating the whole network for each strategy", a_strategies, sources=(REC, MD, LANE, "Order book", "Selling prices"), tool="compare_strategies")
T_GROWTH = Task("growth", "Capacity intelligence", "Measuring spare capacity", a_growth, sources=(REC, MD, "Selling prices"), optional=True, tool="spare_capacity")
T_FREIGHT = Task("freight", "Logistics intelligence", "Working out freight across the network", a_freight, sources=(LANE, "Order book"), optional=True, tool="freight_across_network")
T_VSTRAT = Task("validate", "Validation", "Re-checking the numbers", v_strategies, ("strategies",), kind="check")
PLANS = {
    "ranking": [T_RANK, T_FIN_OPT], "compare": [T_RANK, T_FIN_OPT], "energy": [T_FIN, Task("validate", "Validation", "Re-checking the numbers", v_money, ("finance",), kind="check")],
    "product_plant": [T_SEL], "allocate": [T_SEL, T_LANE, T_ALLOC, T_VAL], "transport": [T_SEL, T_LANE, T_ALLOC, T_VAL],
    "opportunities": [T_OPPS],
    "strategy": [T_RANK, T_FIN_OPT, T_FREIGHT, T_STRAT, T_GROWTH, T_VSTRAT],
    "contribution": [T_FIN, Task("validate", "Validation", "Re-checking the numbers", v_money, ("finance",), kind="check")],
    "shift": [Task("shift", "Production optimisation", "Recalculating both plants", a_shift, sources=(REC, MD, "Order book"), tool="move_production")],
    "outage": [Task("outage", "Risk intelligence", "Re-planning the order without the plant", a_outage, sources=(REC, MD), tool="plant_outage")],
}
NEEDS = {"allocate": ("product_id", "quantity", "destination_id"), "transport": ("product_id", "quantity", "destination_id"), "product_plant": ("product_id",),
         "compare": ("plant_ids",), "shift": ("plant_ids", "share"), "outage": ("plant_ids", "product_id", "quantity")}
ASK = {"product_id": "which product", "quantity": "how many units", "destination_id": "the delivery city", "plant_ids": "which plant", "share": "what percentage to move"}


# ---------------- execution ----------------
def execute(tasks: list[Task], entities: dict, timeout: float = TIMEOUT, done: dict[str, AgentResult] | None = None, access=None) -> Iterator[AgentResult | tuple]:
    """Yield ('start', task) and AgentResult events as they really happen. A failure only stops tasks that depend on it.
    `done` holds steps finished earlier (a resumed automation run); they are not run again.
    `access` is the person asking. A step they may not run is refused here, before any data is read. Background work has no person."""
    results: dict[str, AgentResult] = dict(done or {})
    waiting = {t.name: t for t in tasks if t.name not in results}
    running: dict = {}

    def run(t: Task, deps: dict) -> AgentResult:
        t0, attempt = time.perf_counter(), 0
        base = lambda **k: AgentResult(task=t.name, agent=t.agent, label=t.label, attempts=attempt, duration_ms=int((time.perf_counter() - t0) * 1000), kind=t.kind, **k)
        while True:
            attempt += 1
            try:
                with SessionLocal() as db:
                    if access and access.datasets is not None:
                        db.info["datasets"] = access.datasets
                    data = t.fn(db, entities, deps)
                ai = {}
                if isinstance(data, llm.Reply):
                    ai, data = {"model": data.model, "tokens_in": data.tokens_in, "tokens_out": data.tokens_out, "llm_calls": data.calls}, data.data
                return base(status="ok", sources=list(t.sources), data=data, **ai)
            except NotNeeded as x:
                return base(status="not_needed", error=str(x))
            except Exception as x:  # noqa: BLE001 - one agent must never take down the run
                if isinstance(x, (OperationalError, *t.retry_on)) and attempt < t.attempts:      # transient: wait a little longer each time
                    time.sleep(0.2 * 2 ** (attempt - 1))
                    continue
                if isinstance(x, OperationalError):
                    err = "The database was busy. Please try again."
                elif isinstance(x, ApiError):
                    err = x.message
                elif isinstance(x, llm.LLMError):
                    err = str(x)
                else:
                    import logging
                    logging.getLogger("godrej_mi").exception("agent %s failed", t.name)
                    err = "This step failed unexpectedly. Details are in the server log."
                return base(status="failed", error=err)
    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent")
    try:
        while waiting or running:
            for t in list(waiting.values()):
                no = access.refuse(t.tool, t.needs) if access else None
                if no:
                    del waiting[t.name]
                    results[t.name] = AgentResult(task=t.name, agent=t.agent, label=t.label, kind=t.kind, status="refused", error=no)
                    yield results[t.name]
                    continue
                bad = [results[d].status for d in t.deps if d in results and results[d].status != "ok"]
                if bad:
                    del waiting[t.name]
                    calm = all(b == "not_needed" for b in bad)
                    results[t.name] = AgentResult(task=t.name, agent=t.agent, label=t.label, kind=t.kind, status="not_needed" if calm else "skipped",
                                                  error="An earlier step showed this was not needed." if calm else "A step it depends on did not finish.")
                    yield results[t.name]
                elif all(d in results for d in (*t.deps, *t.after)):
                    del waiting[t.name]
                    yield ("start", t)
                    running[pool.submit(run, t, {d: results[d].data for d in (*t.deps, *t.after) if results[d].status == "ok"})] = (t, time.monotonic() + (t.timeout or timeout))
            if not running:
                continue
            finished, _ = wait(running, timeout=max(0.0, min(x[1] for x in running.values()) - time.monotonic()), return_when=FIRST_COMPLETED)
            for f in finished:
                t, _x = running.pop(f)
                results[t.name] = f.result()
                yield results[t.name]
            for f, (t, limit) in list(running.items()):
                if time.monotonic() >= limit:
                    del running[f]
                    results[t.name] = AgentResult(task=t.name, agent=t.agent, label=t.label, status="failed", attempts=1, duration_ms=int((t.timeout or timeout) * 1000), error="This step took too long, so nobody waited for it. Look at what it did before you start it again.", kind=t.kind)
                    yield results[t.name]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


# ---------------- answers (templates over engine output only) ----------------
def _dt(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def _pc(v, n=1):
    return "n/a" if v is None else f"{v * 100:.{n}f}%"


def strategy_table(d: dict) -> dict:
    lo = lambda s: f"{inr(s['sensitivity'][0]['saving'])} to {inr(s['sensitivity'][1]['saving'])}" if s["sensitivity"] else "n/a"
    return {"columns": ["Strategy", f"Gain over {d['months']} months", "Low to high case", "Contribution change", "Units moved", "Fullest line"],
            "rows": [[s["name"], inr(s["saving"]), lo(s), _pc(s["contribution_change_pct"]), f"{s['units_moved']:,.0f}" if s["units_moved"] else "None", f"{s['busiest']['used'] * 100:.0f}%" if s["busiest"] else "n/a"] for s in d["strategies"]]}


def other_option(e: dict, d: dict) -> dict:
    """The same order made at another plant, or every option side by side. Each option was already calculated by the allocation engine."""
    ok = sorted((o for o in d["options"] if o["plan"]), key=lambda o: o["plan"]["landed"])
    who, n = f"{d['product']['name']} to {d['destination']['name']}", e.get("pick") or 1
    if len(ok) < n:
        return {"headline": f"Only {len(ok)} plant{'s' if len(ok) != 1 else ''} can make this whole order alone, so there is no option {n}.", "points": []}
    best, o = ok[0], ok[n - 1]
    money = lambda p: f"{inr(p['contribution'])} ({_pc(p['contribution_pct'])} of revenue)" if p.get("contribution") is not None else "n/a"
    tab = {"columns": ["Plant", "Making", "Transport", "Delivered cost", "Contribution", "Delivered"], "rows": [[x["plant"], inr(x["plan"]["manufacturing"] + x["plan"]["quality_loss"]), inr(x["plan"]["logistics"]), inr(x["plan"]["landed"]), money(x["plan"]), _dt(x["plan"]["delivery_date"])] for x in ok]}
    if not e.get("pick"):
        return {"headline": f"{best['plant']} gives the best margin on this order: {money(best['plan'])}." if best["plan"].get("contribution") is not None else f"{best['plant']} has the lowest delivered cost, {inr(best['plan']['landed'])}. Margin needs a selling price.", "points": ["The selling price is the same from every plant, so the lowest delivered cost always gives the best margin."], "table": tab}
    a, b = o["plan"], best["plan"]
    return {"headline": f"Making it at {o['plant']} instead of {best['plant']} would cost {inr(a['landed'] - b['landed'])} more: {inr(a['landed'])} delivered, against {inr(b['landed'])}.",
            "points": [f"Transport: {inr(a['logistics'])} against {inr(b['logistics'])}.", f"Delivered {_dt(a['delivery_date'])} against {_dt(b['delivery_date'])}.", f"Contribution: {money(a)} against {money(b)}."], "table": tab}


def compose(e: dict, r: dict) -> dict:
    i, out = e["intent"], {"points": [], "table": None, "link": None, "missing": [], "headline": ""}
    if "topic" in r:
        from . import asktopics
        return asktopics.compose(e, r)
    if i in ("ranking", "compare"):
        d = r["ranking"]
        ps = [p for p in d.get("plants", []) if p["rank"]]
        fin = {p["plant_id"]: p for p in (r.get("finance") or {}).get("plants", [])}
        out["missing"] = [f"{p['plant']}: {p['reliability']['text']}" for p in d.get("plants", []) if not p["rank"] and p.get("reliability")]
        if not ps:
            out["headline"] = "There is not enough data to rank the plants."
            return out
        if i == "compare":
            sel = [p for x in e["plant_ids"] for p in ps if p["plant_id"] == x]
            if len(sel) == 1:
                sel.append(next((p for p in ps if p["plant_id"] != sel[0]["plant_id"]), sel[0]))
            if len(sel) < 2 or sel[0] is sel[1]:
                out["headline"] = "At least one of those plants has no scored data in this dataset, so they cannot be compared."
                return out
            a, b = sorted(sel[:2], key=lambda p: p["rank"])
            gaps = sorted(((a["categories"][c]["weight_normalised"] * a["categories"][c]["score"] - b["categories"][c]["weight_normalised"] * b["categories"][c]["score"], a["categories"][c]["label"], a["categories"][c]["score"], b["categories"][c]["score"])
                           for c in a["categories"] if a["categories"][c]["score"] is not None and b["categories"][c]["score"] is not None and a["categories"][c]["weight"] > 0), reverse=True)
            up, dn = [g for g in gaps if g[0] > 0.3], [g for g in gaps[::-1] if g[0] < -0.3]
            out["headline"] = f"{a['plant']} scores {a['overall_score']:.1f} and {b['plant']} {b['overall_score']:.1f}" + (f", mainly because of {up[0][1].lower()}." if up else ".")
            out["points"] = [f"{g[1]}: {a['plant']} {g[2]:.0f}, {b['plant']} {g[3]:.0f} (adds {g[0]:.1f} points to the lead)." for g in up[:3]] + [f"{b['plant']} is stronger on {g[1].lower()}: {g[3]:.0f} against {g[2]:.0f}." for g in dn[:2]]
            ps = [a, b]
        else:
            w = ps[0]
            out["headline"] = f"{w['plant']} is the best overall performer, scoring {w['overall_score']:.1f} out of 100."
            out["points"] = ["Strongest areas: " + "; ".join(w["strengths"][:3]) + "." if w["strengths"] else "It leads without one standout area."]
            if len(ps) > 1:
                out["points"] += [f"{ps[-1]['plant']} is lowest at {ps[-1]['overall_score']:.1f}" + (f"; weakest on {ps[-1]['weaknesses'][0].split(':')[0].lower()}." if ps[-1]["weaknesses"] else "."), "The best plant overall is not always the best for a given product or order."]
        out["table"] = {"columns": ["Plant", "Score", "Cost index", "Accepted", "Capacity used", "Contribution"], "rows": [[p["plant"], f"{p['overall_score']:.1f}", f"{p['kpis']['cost_index']:.3f}" if p["kpis"].get("cost_index") else "n/a", _pc(p["kpis"].get("acceptance_rate"), 2),
                        _pc(p["kpis"].get("capacity_utilization")), inr(fin[p["plant_id"]]["contribution"]) if fin.get(p["plant_id"], {}).get("contribution") is not None else "n/a"] for p in ps]}
        out["link"] = {"to": "/rankings", "label": "Open Compare plants"}
    elif i == "product_plant":
        d = r["eligibility"]
        rk = d["ranking"]
        if not rk:
            out["headline"] = f"No plant can currently be recommended for {d['product']['name']}."
        else:
            b = rk[0]
            cost = min((x for x in rk if x["est_unit_cost"] is not None), key=lambda x: x["est_unit_cost"], default=None)
            out["headline"] = f"{b['plant']} is the best all-round plant for {d['product']['name']}" + (f", at ₹{b['est_unit_cost']:.2f} per unit." if b["est_unit_cost"] is not None else ".")
            out["points"] = b["advantages"][:3] + ([f"{cost['plant']} is the cheapest place to make it, at ₹{cost['est_unit_cost']:.2f} per unit."] if cost and cost is not b else []) + ["Transport is not included. Tell me a quantity and a city to compare delivered cost."]
            out["table"] = {"columns": ["Plant", "Suitability", "Cost per unit", "Accepted", "On time"], "rows": [[x["plant"], f"{x['suitability']['score']:.1f}", f"₹{x['est_unit_cost']:.2f}" if x["est_unit_cost"] is not None else "n/a", _pc(x["acceptance_rate"], 2), _pc(x["on_time_delivery"])] for x in rk]}
        out["missing"] = [f"{x['plant']}: {x['reasons'][0]}" for x in d["excluded"]]
        out["link"] = {"to": "/selection", "label": "Open Plant Selection"}
    elif i in ("allocate", "transport"):
        d = r["allocate"]
        out["link"] = {"to": "/allocation", "label": "Open Orders to save or approve"}
        out["missing"] = [f"{x['plant']}: {x['reasons'][0]}" for x in d["excluded"]]
        if e.get("pick") or e.get("by_margin"):
            return {**out, **other_option(e, d)}
        if d["status"] not in SOLVED:
            out["headline"] = d["message"]
            if d.get("earliest_full_delivery"):
                out["points"] = [f"The whole order could be delivered by {_dt(d['earliest_full_delivery'])}."]
            return out
        p, te = d["plan"], d["transport_effect"]
        who = " and ".join(f"{x['plant']} ({x['units']:,})" if len(p["rows"]) > 1 else x["plant"] for x in p["rows"])
        out["headline"] = f"Make it at {who}: {inr(p['landed'])} delivered to {d['destination']['name']}, ₹{p['landed_per_unit']:.2f} per unit." if i == "allocate" else \
            f"Transport is {inr(p['logistics'])}, or {p['logistics'] / p['landed'] * 100:.1f}% of the delivered cost" + (", and it changes which plant should make the order." if te and te["changes_plan"] else ", and it does not change the choice of plant.")
        out["points"] = d["reasons"] + [f"Expected delivery: {_dt(p['delivery_date'])}." + (f" Contribution: {inr(p['contribution'])} ({_pc(p['contribution_pct'])} of revenue)." if p["contribution"] is not None else "")] + d["risks"][:2]
        out["table"] = {"columns": ["Plant", "Can do alone", "Making", "Transport", "Landed cost"], "rows": [[o["plant"], "Yes" if o["plan"] else f"Up to {o['available_units']:,}"] + ([inr(o["plan"]["manufacturing"] + o["plan"]["quality_loss"]), inr(o["plan"]["logistics"]), inr(o["plan"]["landed"])] if o["plan"] else ["-", "-", "-"]) for o in d["options"]]}
        out["assumptions"] = d["assumptions"]
    elif i == "strategy":
        d = r["strategies"]
        ss, b = d["strategies"], d["baseline"]
        n, top = d["months"], ss[0]
        out["headline"] = f"{top['name']}: worth about {inr(top['saving'])} over {n} months" + (f", {_pc(top['contribution_change_pct'])} more contribution." if top["contribution_change_pct"] else ".")
        easy = next((x for x in ss if x["id"] == "S1"), None)
        one = [x for x in ss if len(x["levers"]) == 1]
        out["points"] = [f"That is once everything is in place. If savings start after {st.START_MONTHS} months, the first {n} months bring about {inr(top['first_period_saving'])}.",
                         f"Start with production moves: {inr(easy['saving'])} without improving any plant. {easy['busiest']['plant']} would then run at {_pc(easy['busiest']['used'], 0)} of its {easy['busiest']['product']} capacity." if easy and easy["busiest"] and easy["saving"] > 0 else "",
                         f"The largest single plant improvement is to {one[0]['name'][0].lower() + one[0]['name'][1:]}: {inr(one[0]['saving'])}." if one else "",
                         f"For comparison, selling 1% more of every product would add about {inr(r['growth']['value_of_1pct_all'])}, if customers want it." if (r.get("growth") or {}).get("value_of_1pct_all") else "",
                         "The rows overlap, so do not add them together. The combined rows are recalculated as a whole."]
        out["table"] = strategy_table(d)
        out["assumptions"] = d["assumptions"]
        out["missing"] = d["notes"] + ["Demand, prices ahead, improvement costs, inventory and suppliers are not in the data, so they are not assessed."]
        out["link"] = {"to": "/profit", "label": "Open Profit and cost leakage"}
    elif i == "opportunities":
        d = r["opportunities"]
        if not d["items"]:
            out["headline"] = "No clear cost reduction shows up in this data."
        else:
            t = d["items"][0]
            out["headline"] = f"The largest avoidable cost: {t['title'][0].lower() + t['title'][1:]}, worth about {inr(t['saving'])} from {" to ".join(map(_dt, d['period'].split(" to ")))}."
            out["points"] = [t["action"] + " Risk: " + t["risk"], d["note"]]
            out["table"] = {"columns": ["Opportunity", "Modelled saving", "Confidence"], "rows": [[x["title"], inr(x["saving"]), x["confidence"]] for x in d["items"][:6]]}
        out["missing"], out["link"] = d["missing"], {"to": "/profit", "label": "Open Profit and cost leakage"}
    elif i == "contribution":
        d = r["finance"]
        ps = [p for p in d.get("products", []) if p["contribution"] is not None]
        if not ps:
            out["headline"] = "Contribution cannot be calculated: no selling prices are on file for these products."
        else:
            out["headline"] = f"{ps[0]['product']} contributes the most: {inr(ps[0]['contribution'])}, {_pc(ps[0]['contribution_pct'])} of its revenue."
            out["points"] = [f"Lowest: {ps[-1]['product']} at {inr(ps[-1]['contribution'])}." if len(ps) > 1 else "", d["notes"][0]]
            out["table"] = {"columns": ["Product", "Revenue", "Manufacturing cost", "Contribution", "Share of revenue"], "rows": [[p["product"], inr(p["revenue"]), inr(p["cost"]), inr(p["contribution"]), _pc(p["contribution_pct"])] for p in ps]}
        out["link"] = {"to": "/profit", "label": "Open Profit and cost leakage"}
    elif i == "energy":
        d = r["finance"]
        ps = sorted((p for p in d.get("plants", []) if p["energy"] is not None), key=lambda p: p["energy"] / p["cost"])
        out["headline"] = "There is no energy cost in this dataset." if not ps else f"{ps[0]['plant']} spends the smallest share of its cost on energy, {_pc(ps[0]['energy'] / ps[0]['cost'])}."
        out["points"] = ["This compares energy spending only. Plants make different products, so it is not a full environmental ranking."]
        out["table"] = {"columns": ["Plant", "Energy cost", "Share of cost", "Contribution"], "rows": [[p["plant"], inr(p["energy"]), _pc(p["energy"] / p["cost"]), inr(p["contribution"]) if p["contribution"] is not None else "n/a"] for p in ps]} if ps else None
        out["missing"] = ["Carbon, water and renewable-energy measurements are not loaded, so they are not estimated."]
    elif i == "shift":
        d = r["shift"]
        if d["total_change"] is None:
            out["headline"] = f"{d['to']} does not make any of the products that could move from {d['from']}."
        else:
            c = d["total_change"]
            out["headline"] = f"Moving {d['share'] * 100:g}% of {d['from']}'s volume to {d['to']} would {'cost' if c > 0 else 'save'} about {inr(abs(c))} over the period" + (", freight included." if d["freight_included"] else ", before freight.")
            out["points"] = [f"{x['product']}: only {x['moved']:,.0f} of {x['requested']:,.0f} units fit in the receiving plant's capacity." for x in d["rows"] if x["limited_by_capacity"]] + ["Assumes each plant's cost per unit stays the same as volume moves.", "This is a simulation; no records were changed."]
            out["table"] = {"columns": ["Product", "Units moved", "Change in making cost", "Change in freight"], "rows": [[x["product"], f"{x['moved']:,.0f}", inr(x["making_change"]), inr(x["freight_change"]) if x["freight_change"] is not None else "n/a"] for x in d["rows"]]}
        out["missing"] = d["skipped"]
    elif i == "outage":
        d = r["outage"]
        out["headline"], out["points"] = d["verdict"], d["mitigations"][:4] + ["Transport is not included in this scenario."]
        out["link"] = {"to": "/optimization", "label": "Open Production Optimization"}
    out["points"] = [p for p in out["points"] if p]
    return out


EXAMPLES = ["Which plant is best overall?", "Why is Malanpur better than Baddi?", "Which plant should make Cinthol?", "Allocate 50,000 units of Cinthol for Mumbai in 45 days",
            "Where are we losing the most money?", "Which products have the highest contribution?", "What if we shift 20% of production from Malanpur to Chengalpattu?", "How can we increase the overall profitability of our manufacturing network over the next 12 months?"]


LAYERS = {"calculation": "Calculation", "check": "Check", "action": "Action", "reasoning": "AI reasoning", "orchestration": "Orchestration"}


def finish(question: str, e: dict, ans: dict, results: list[AgentResult], t0: float, dataset: dict, engine: dict, extra: dict | None = None) -> dict:
    """Shape the answer, save the run and return the final event. Shared by the rules path and the AI orchestrator."""
    extra = extra or {}
    ans = {"points": [], "missing": [], "table": None, "link": None, "checks": [], "assumptions": [], **ans, "intent": e["intent"], "dataset": dataset, "engine": engine,
           "sources": sorted({s for x in results if x.status == "ok" for s in x.sources}),
           "trace": [{"layer": LAYERS[x.kind], "agent": x.agent, "label": x.label, "status": x.status, "duration_ms": x.duration_ms, "model": x.model, "error": x.error, **extra.get(x.task, {})} for x in results],
           "context": {k: v for k, v in e.items() if k not in ("dataset_id", "topic", "needs", "access")}}
    ans = an._clean(ans)
    with SessionLocal() as db:
        run = AgentRun(question=question[:1000], intent=e["intent"], status="failed" if ans.get("failed") else "ok", duration_ms=int((time.perf_counter() - t0) * 1000),
                       tasks=[{**x.model_dump(exclude={"data"}), **extra.get(x.task, {})} for x in results], answer=ans)
        db.add(run)
        db.commit()
        ans["run_id"] = run.id
    return {"type": "answer", "answer": ans}


def ask(question: str, dataset_id: int | None, context: dict | None = None, ai: bool = True, why_not: str | None = None) -> Iterator[dict]:
    """Yields {'type': 'plan'|'step'|'answer'} events for streaming. Uses AI reasoning only when it is wanted, set up and allowed."""
    with SessionLocal() as db:
        ds = an.resolve_dataset(db, dataset_id)
        info = {"name": ds.name, "data_type": ds.data_type}
        ds_id = ds.id
    s = llm.status(info["data_type"])
    if ai and s["available"]:
        from . import orchestrator       # imported here because it builds on this module
        yield from orchestrator.run(question, ds_id, info, context)
        return
    # say why only when someone set a provider up and would expect AI to answer
    yield from ask_rules(question, ds_id, info, context, note=(why_not or s["reason"]) if ai and s["provider"] else why_not)


def ask_rules(question: str, ds_id: int, info: dict, context: dict | None = None, note: str | None = None, entities: dict | None = None, prior: list[AgentResult] | None = None, t0: float | None = None, access=None) -> Iterator[dict]:
    """Fixed rules and calculation agents only. `prior` holds AI steps that already ran, so the history stays complete."""
    t0 = t0 or time.perf_counter()
    prior = prior or []
    if entities is None:
        with SessionLocal() as db:
            entities = parse(db, question, context)
    e = {**entities, "dataset_id": ds_id, "access": access}
    i, done, checks = e["intent"], {}, []
    need = [k for k in NEEDS.get(i, ()) if not e.get(k)]
    if i == "shift" and len(e.get("plant_ids") or []) < 2 and "plant_ids" not in need:
        need.append("plant_ids")
    if i == "unknown":
        ans = {"headline": "I can't answer that one yet.", "points": ["I can answer questions like the ones below."], "suggestions": EXAMPLES}
    elif i == "unsupported":
        ans = {"headline": f"{e['topic']} is not available yet.", "points": [f"It needs {e['needs']}, which are not in this system. I won't guess the numbers."], "suggestions": EXAMPLES[:4]}
    elif need:
        ans = {"headline": "I need a little more: " + " and ".join(ASK[k] + (" it moves to" if k == "plant_ids" and i == "shift" and e.get("plant_ids") else "") for k in need) + ".", "points": [], "needs_input": need}
    else:
        plan = PLANS[i]
        yield {"type": "plan", "steps": [{"task": t.name, "label": t.label} for t in plan]}
        for ev in execute(plan, e, access=access):
            if isinstance(ev, tuple):
                yield {"type": "step", "task": ev[1].name, "status": "running"}
            else:
                done[ev.task] = ev
                yield {"type": "step", "task": ev.task, "status": ev.status, "error": ev.error}
        bad = [x for t in plan if (x := done[t.name]).status != "ok" and not t.optional]
        if bad:
            ans = {"headline": bad[0].error or "This could not be completed.", "points": [], "failed": True}
        else:
            ans = compose(e, {k: v.data for k, v in done.items() if v.status == "ok"})
            ans["missing"] = ans["missing"] + [f"{x.label} was left out. {x.error}" if x.status == "refused" else f"{x.label} did not finish: {x.error}" for x in done.values() if x.status != "ok"]
        checks = (done["validate"].data or {}).get("checks", []) if "validate" in done and done["validate"].status == "ok" else []
    if note:
        ans["missing"] = [f"AI reasoning was not used: {note}"] + ans.get("missing", [])
    ran = [x for x in prior if x.kind == "reasoning" and x.status == "ok"]
    engine = {"mode": "rules", "decisions": [], "models": sorted({x.model for x in ran}), "reasoning_agents": [x.agent for x in ran], "llm_calls": sum(x.llm_calls for x in prior), "note": note}
    yield finish(question, e, {**ans, "checks": checks}, prior + list(done.values()), t0, info, engine)
