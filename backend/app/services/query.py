"""Question engine: turns a business question into its parts and calculates the answer.

There is no list of questions here. There is a vocabulary: about forty measures, plus plants, products, periods and seven kinds of
request. A question is any combination of them, so "Is downtime at Guwahati getting worse since June?" needs no template of its own.
A language model, when one is set up, may only produce the same parts; it never replaces the calculations or the permission checks.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel
from sqlalchemy import func, select

from ..models import Plant, Product, ProductCategory, ProductEconomics, ProductionRecord
from . import logistics as lg
from . import analytics as an
from . import profit as pf
from . import scoring as sc
from . import strategy as st
from .allocation import inr
from .analytics import ApiError


# ---------------- measures ----------------
@dataclass(frozen=True)
class Metric:
    label: str
    data: str                 # which permission the figure needs
    unit: str                 # rs | rs_unit | pct | units | hours | days | index | kwh | count
    better: int               # 1 higher is better, -1 lower is better, 0 neither
    num: str
    den: str | None = None
    words: str = ""
    note: str = ""


M: dict[str, Metric] = {
    "reject_cost": Metric("Cost of rejects", "cost", "rs", -1, "rcost", None, r"(cost|money|loss)\w* (of|from|due to|on) (the )?(reject\w*|poor quality|scrap)|reject\w* costs?"),
    "rejects": Metric("Units rejected", "quality", "units", -1, "rejq", None, r"(number|how many|total|count)( \w+){0,4} (reject\w*|defect\w*)( units)?|reject(ed|s) units|units (reject\w*|scrapped)"),
    "reject_rate": Metric("Reject rate", "quality", "pct", -1, "rejq", "made_r", r"reject\w*|defect\w*|scrap|quality|rework"),
    "acceptance": Metric("Units accepted", "quality", "pct", 1, "ok_r", "made_r", r"accept\w*|yield|first pass"),
    "spare": Metric("Spare capacity", "capacity", "units", 0, "spare", None, r"(spare|unused|idle|free|available|remaining|extra) (production )?capacity|capacity (\w+ ){0,3}(idle|unused|spare|free)|(take on|room for|handle|do) more( work| volume| production| orders)?|capacity (left|available|to spare)|headroom"),
    "utilisation": Metric("Capacity used", "capacity", "pct", 0, "made_c", "cap", r"utili[sz]\w*|capacity (used|usage)|(full|fullest|near|running at|at) capacity|how (full|busy)|busiest|busy|overload\w*|bottleneck\w*"),
    "capacity": Metric("Recorded capacity", "capacity", "units", 1, "cap", None, r"capacity|capacities"),
    "maintenance": Metric("Maintenance downtime", "operations", "hours", -1, "maint", None, r"maintenance (downtime|hours|time)|maintenance"),
    "downtime": Metric("Downtime", "operations", "hours", -1, "down", None, r"down ?time|stoppages?|breakdowns?|hours lost|lost hours"),
    "availability": Metric("Machine availability", "operations", "pct", 1, "up", "sched", r"(machine )?availability|uptime|machines? (running|available|working)"),
    "late_share": Metric("Share of orders late", "operations", "pct", -1, "late", "orders", r"(percent\w*|share|proportion|fraction|%) (of )?(the |our |all )?(orders?|deliver\w*).{0,20}(late|delayed)|late (order|delivery) (rate|percent\w*|share)"),
    "late_orders": Metric("Late orders", "operations", "count", -1, "late", None, r"late (orders|deliver\w*)|deliver\w* (\w+ )?late|orders?( (that|which|were|was|are|is|delivered|came|running))* late|delays?|delayed"),
    "on_time": Metric("Orders on time", "operations", "pct", 1, "ontime", "orders", r"on[- ]time|punctual\w*|deliver\w* (performance|reliab\w*)|reliab\w*|service level|deliver(y|ies)"),
    "lead_time": Metric("Average lead time", "operations", "days", -1, "leadw", "orders_l", r"lead[- ]times?|delivery times?|turnaround|how long .*(deliver|order)"),
    "orders": Metric("Orders completed", "operations", "count", 1, "orders", None, r"(number of |how many )?orders (completed|finished|delivered|done)|how many orders"),
    "wastage": Metric("Material wastage", "operations", "pct", -1, "wastew", "made_w", r"wastage|material (waste|loss)|waste[sd]?( (the )?(most|least))?( material)?|wasting"),
    "material_availability": Metric("Material availability", "operations", "pct", 1, "matw", "made_m", r"material availability|materials? (available|shortage)"),
    "kwh": Metric("Energy used per unit", "operations", "kwh", -1, "kwh", "made_k", r"kwh|energy (use|used|usage|consumption|intensity|efficien\w*)|power consumption"),
    "labour_cost": Metric("Labour cost", "cost", "rs", -1, "labour", None, r"(spen\w*|total|bill|how much)( \w+){0,3} (labou?r|manpower|wages?)( costs?)?|labou?r bill"),
    "energy_cost": Metric("Energy cost", "cost", "rs", -1, "energy", None, r"(spen\w*|total|bill|how much)( \w+){0,3} (energy|electricity|power)( costs?)?|(energy|electricity|power) bill"),
    "energy_unit": Metric("Energy cost per unit", "cost", "rs_unit", -1, "energy", "made_e", r"(energy|electricity|power|fuel)( (costs?|spend\w*|expens\w*))?( per unit)?"),
    "labour_unit": Metric("Labour cost per unit", "cost", "rs_unit", -1, "labour", "made_l", r"(labou?r|manpower|workforce|wages?)( (costs?|spend\w*|expens\w*))?( per unit)?"),
    "material_unit": Metric("Materials and other cost per unit", "cost", "rs_unit", -1, "other", "made_o", r"(raw[- ])?materials? (cost|price|spend)\w*|(cost|price|spend\w*) (of|on) (raw )?materials?|input cost\w*", "The data has no separate material cost. This is total cost less labour and energy."),
    "delivered_unit": Metric("Delivered cost per good unit", "logistics", "rs_unit", -1, "landed", "good_f", r"(landed|delivered|total delivered|all[- ]in) costs?"),
    "freight_share": Metric("Freight as a share of delivered cost", "logistics", "pct", -1, "freight", "landed", r"(share|percent\w*|proportion|part) .{0,20}(freight|transport\w*|logistics)|(freight|transport\w*|logistics) (share|percent\w*)"),
    "freight_unit": Metric("Freight per unit", "logistics", "rs_unit", -1, "freight", "good_f", r"(freight|transport\w*|logistics|shipping)( costs?)? (per|a|each) unit"),
    "freight": Metric("Freight", "logistics", "rs", -1, "freight", None, r"(freight|transport\w*|logistics|shipping|haulage)( (costs?|spend\w*|charges?))?"),
    "cost_index": Metric("Unit cost for the same product mix", "cost", "index", -1, "cost_x", "refcost", r"cost index|like[- ]for[- ]like cost|cost efficien\w*"),
    "total_cost": Metric("Manufacturing cost", "cost", "rs", -1, "cost", None, r"total (manufacturing |production )?costs?|total spend\w*|how much (do|did|have) we spen\w*|spend\w*|spent"),
    "unit_cost": Metric("Manufacturing cost per unit", "cost", "rs_unit", -1, "cost", "made_x", r"unit costs?|costs? (per|a|each) unit|(manufactur\w*|production|making) costs?|costs?|expens\w*|cheap\w*|costly"),
    "margin": Metric("Contribution margin, before freight", "profit", "pct", 1, "contrib", "revenue", r"margins? (before|without|excluding) freight"),
    "net_margin": Metric("Contribution margin, after freight", "profit", "pct", 1, "net", "revenue_f", r"margins?|profit ?(percent\w*|ratio|rate)|return on sales"),
    "contribution_unit": Metric("Contribution per unit, after freight", "profit", "rs_unit", 1, "net", "good_f", r"(profit|contribution|earn\w*|money)( \w+)? (per|a|each|from each) unit"),
    "contribution": Metric("Contribution, before freight", "profit", "rs", 1, "contrib", None, r"(contribution|profits?) (before|without|excluding) freight"),
    "net_contribution": Metric("Contribution, after freight", "profit", "rs", 1, "net", None, r"profit\w*|contribut\w*|earn(s|ed|ings?)?|make (the )?(most|least) money|money (do|did) .{0,12}make|mak(e|es|ing) (us )?(any |good )?money|losing money|loss[- ]making|bottom line"),
    "revenue": Metric("Revenue", "profit", "rs", 1, "revenue", None, r"revenues?|sales|turnover|income|(best|top|highest)[- ]sell\w*|sell(s|ing)? (the )?(most|best|least)"),
    "plan": Metric("Production against plan", "production", "pct", 1, "made_p", "planned", r"(against|versus|vs|meet\w*|hit\w*|miss\w*|achiev\w*|behind|ahead of|to) .{0,26}(plans?|targets?|schedule)|(plan|target) (achiev\w*|attain\w*|adherence)|planned|(above|below|behind|on|off|under|over|missed|hit) (the |its |their )?(plan|targets?|schedule)"),
    "daily_output": Metric("Units made per day", "production", "units", 1, "made", "_days", r"(per|a|each|daily) day|daily (output|production)|output (per|a) day"),
    "good_output": Metric("Good units made", "production", "units", 1, "good", None, r"good units"),
    "output": Metric("Units made", "production", "units", 1, "made", None, r"output|produc(e|es|ed|ing|tion)|volumes?|units|throughput|manufactured|how much .*(make|made)"),
}
# "score" is a method, not a sum: it comes from the scoring engine
SCORE_WORDS = r"perform\w*|score\w*|overall|efficien\w*|strongest|weakest|effective\w*"
EXTRA_DATA = {"score": "production"}


def label(k: str) -> str:
    return "Overall performance score" if k == "score" else M[k].label


def needs(k: str) -> str:
    return EXTRA_DATA[k] if k in EXTRA_DATA else M[k].data


def needs_all(k: str) -> tuple:
    """Everything a figure is made of. Contribution after freight, for example, also gives away cost and freight."""
    out = {needs(k)}
    if k != "score" and M[k].data == "profit" and k != "revenue" or k in ("freight_share", "delivered_unit"):
        out.add("cost")
    if k in ("net_margin", "net_contribution", "contribution_unit"):
        out.add("logistics")
    return tuple(sorted(out))


def show(k: str, v) -> str:
    if v is None or pd.isna(v):
        return "n/a"
    u = "score" if k == "score" else M[k].unit
    return {"rs": lambda: inr(v), "rs_unit": lambda: ("-" if v < 0 else "") + f"₹{abs(v):,.2f}", "pct": lambda: f"{v * 100:.{2 if k in ('reject_rate', 'acceptance', 'wastage') else 1}f}%", "units": lambda: f"{v:,.0f} units", "hours": lambda: f"{v:,.0f} hours",
            "days": lambda: f"{v:.1f} days", "index": lambda: f"{v:.3f}", "kwh": lambda: f"{v:.3f} kWh", "count": lambda: f"{v:,.0f}", "score": lambda: f"{v:.1f}"}[u]()


# ---------------- the parts of a question ----------------
class Change(BaseModel):
    item: Literal["freight", "labour", "energy", "materials", "cost", "price", "rejects", "output", "sales", "capacity"]
    pct: float | None = None                  # +10 means 10% more
    plants: list[int] = []
    products: list[int] = []


class Query(BaseModel):
    op: Literal["value", "rank", "compare", "trend", "why", "scenario", "overview", "invest", "unclear"] = "unclear"
    metrics: list[str] = []
    plants: list[int] = []
    products: list[int] = []
    group: Literal["plant", "product", "month", "week"] | None = None
    start: date | None = None
    end: date | None = None
    period: str | None = None
    versus: bool = False                      # against the period before
    start0: date | None = None                # the earlier period, when two are named
    end0: date | None = None
    moving: bool = False                      # rank by how much a measure changed, not by its size
    order: Literal["high", "low", "best", "worst"] | None = None
    top: int | None = None
    pick: int | None = None                   # "the second-best plant"
    months: int | None = None                 # how long a scenario or investment is looked at
    changes: list[Change] = []
    no_freight: bool = False
    amount: float | None = None
    ask: str | None = None                    # one question back to the user, if a part is missing
    options: list[str] = []
    followed: bool = False                    # used the previous question
    unknown: list[str] = []                   # words that were not understood; always told to the user


MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
MON = r"(?:(jan)(?:uary)?|(feb)(?:ruary)?|(mar)(?:ch)?|(apr)(?:il)?|(may)|(june?)|(july?)|(aug)(?:ust)?|(sep)(?:t|tember)?|(oct)(?:ober)?|(nov)(?:ember)?|(dec)(?:ember)?)"
NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
UP = r"raise\w*|raising|hike\w*|rise\w*|rising|rose|increas\w*|grow\w*|gr[eo]w|go(es)? up|went up|up|higher|more|adds?|added|adding|extra|jump\w*|climb\w*|inflat\w*|expand\w*|gain\w*|doubl\w*"
DOWN = r"fall\w*|fell|drop\w*|decreas\w*|reduc\w*|cut\w*|lower\w*|less|los(e|es|ing)|declin\w*|down|shrink\w*|sav\w*|halv\w*|slash\w*|improv\w*"
ITEMS = [("rejects", r"reject\w*|defect\w*|scrap"), ("capacity", r"capacity"), ("freight", r"freight|transport\w*|logistics|shipping|diesel|fuel"), ("labour", r"labou?r|wages?|manpower"), ("energy", r"energy|electricity|power"), ("materials", r"(raw )?materials?|inputs?|palm oil|packaging"),
         ("price", r"(selling )?prices?|mrp"), ("sales", r"demand|sales|orders"), ("output", r"output|production|volumes?|produc\w*"), ("cost", r"(unit |manufacturing |production )?costs?")]


def _n(s: str) -> int | None:
    return NUM.get(s) or (int(s) if s.isdigit() else None)


@dataclass
class Names:
    """Plants and products this person may ask about, with the words that identify each."""
    plants: dict[int, str]
    products: dict[int, str]
    categories: dict[str, list[int]]
    hidden: dict[int, str]           # plants that exist but are outside this person's access

    @staticmethod
    def load(db, scope: tuple | None = None) -> "Names":
        ps = {p.id: p.name for p in db.scalars(select(Plant).where(Plant.status != "Archived"))}
        cats: dict[str, list[int]] = {}
        for pid, c in db.execute(select(Product.id, ProductCategory.name).join(ProductCategory, ProductCategory.id == Product.category_id)):
            cats.setdefault(c.lower(), []).append(pid)
        return Names({k: v for k, v in ps.items() if scope is None or k in scope}, {p.id: p.name for p in db.scalars(select(Product))}, cats, {k: v for k, v in ps.items() if scope is not None and k not in scope})

    @staticmethod
    def keys(names: dict[int, str]) -> dict[str, set[int]]:
        out: dict[str, set[int]] = {}
        for i, n in names.items():
            for w in re.sub(r"[^a-z0-9]+", " ", n.lower()).split():
                if len(w) > 2 and w not in ("plant", "godrej", "original", "gold", "rich", "the", "and"):
                    out.setdefault(w, set()).add(i)
        return out

    def find(self, text: str) -> tuple[list[int], list[int], list[int]]:
        """(plants, products, hidden plants) in the order they are mentioned. Small spelling mistakes are accepted."""
        toks = [(m[0], m.start()) for m in re.finditer(r"[a-z0-9]+", text)]
        res = []
        for names in (self.plants, self.products, self.hidden):
            keys, hits = self.keys(names), {}
            for w, pos in toks:
                k = w if w in keys else next(iter(difflib.get_close_matches(w, [x for x in keys if len(x) > 5], 1, 0.84)), None) if len(w) > 5 else None
                for i in keys.get(k, ()):
                    hits.setdefault(i, []).append(pos)
            best = max((len(v) for v in hits.values()), default=0)
            res.append([i for i, v in sorted(hits.items(), key=lambda x: x[1][0]) if len(v) == best or len(hits) <= 1 or names is not self.products])
        if not res[1]:
            for c, ids in self.categories.items():
                if any(re.search(rf"\b{re.escape(w)}s?\b", text) for w in [c, *([c.split()[-1]] if len(c.split()[-1]) > 3 else [])]):
                    res[1] = [i for i in ids if i in self.products]
        return tuple(res)


def period(q: str, first: date, last: date) -> tuple[date | None, date | None, str | None, bool]:
    """Read a period. Relative words count back from the newest data, not from today, because that is what the data can answer."""
    year = last.year
    m = re.search(r"\b(20\d\d)\b", q)
    if m:
        year = int(m[1])
    mon = [(MONTHS[x[0][:3]], x.start()) for x in re.finditer(rf"\b{MON}\b", q) if x[0] != "may" or re.search(r"\b(in|since|from|to|and|during|until|for|between|of) may\b", q)]
    end = lambda y, k: (date(y + k // 12, k % 12 + 1, 1) - timedelta(days=1))
    vs = bool(re.search(r"(compared? (with|to)|versus|vs\.?|than|against|from) (the )?(last|previous|prior|earlier) (month|quarter|week|period|year)|(month|week|quarter)[- ](on|over)[- ](month|week|quarter)|(the|a) (month|week|quarter) (before|earlier)", q))
    m = re.search(r"\b(?:last|past|previous|latest|recent)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\s+(day|week|month|quarter)s?\b|\bover (\d+|two|three|six|nine|twelve) (month|week)s\b(?=.*\b(changed|trend|been)\b)", q)
    if m:
        n, u = _n(m[1] or m[3]), m[2] or m[4]
        d = {"day": n, "week": 7 * n, "month": round(n * 365 / 12), "quarter": round(n * 365 / 4)}[u]
        return last - timedelta(days=d - 1), last, f"the last {n} {u}{'s' if n > 1 else ''} of data", vs
    m = re.search(r"\bq([1-4])\b|\b(first|second|third|fourth) quarter\b", q)
    if m:
        k = int(m[1]) if m[1] else ["first", "second", "third", "fourth"].index(m[2]) + 1
        return date(year, 3 * k - 2, 1), end(year, 3 * k), f"Q{k} {year}", vs
    m = re.search(r"\b(first|second) half\b", q)
    if m:
        a = m[1] == "first"
        return date(year, 1 if a else 7, 1), date(year, 6 if a else 12, 30 if a else 31), f"the {m[1]} half of {year}", vs
    if mon:
        a, z = mon[0][0], mon[-1][0]
        nm = lambda k: date(year, k, 1).strftime("%B")
        if re.search(r"\b(since|after|from)\b", q) and len(mon) == 1 and not re.search(rf"\bfrom .*\bin {MON}", q):
            return date(year, a, 1), last, f"since {nm(a)} {year}", vs
        if len(mon) > 1 and re.search(r"\b(between|from|to|until|through|till)\b|-|–", q):
            return date(year, a, 1), end(year, z), f"{nm(a)} to {nm(z)} {year}", vs
        return date(year, a, 1), end(year, a), f"{nm(a)} {year}", vs
    m = re.search(r"\b(last|latest|previous|this|current|most recent) (month|week|quarter)\b", q)
    if m and not vs:
        if m[2] == "month":
            return date(last.year, last.month, 1), last, f"the latest month, {last:%B %Y}", vs
        d = 7 if m[2] == "week" else 91
        return last - timedelta(days=d - 1), last, f"the latest {m[2]} of data", vs
    if re.search(r"\b20\d\d\b", q) and re.search(r"\b(in|during|for|of) 20\d\d\b", q):
        return date(year, 1, 1), date(year, 12, 31), str(year), vs
    return None, None, None, vs


def _changes(q: str, names: Names) -> list[Change]:
    """Every 'X up or down by N%' in the question. A percentage without a direction, or a direction without a size, is kept incomplete."""
    out, open_ = [], []
    words, parts = "|".join(w for _, w in ITEMS), re.split(r",|;|\bwhile\b|\bbut\b", q)
    for w in list(parts):                 # split at "and" only when both sides name something that can change
        two = re.split(r"\band\b", w)
        if len(two) > 1 and all(re.search(rf"\b({words})\b", x) for x in two):
            parts[parts.index(w):parts.index(w) + 1] = two
    for part in parts:
        num = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)", part)
        dbl, half = re.search(r"\bdoubl\w*", part), re.search(r"\bhalv\w*|\bby half\b", part)
        up, dn = re.search(rf"\b({UP})\b", part), re.search(rf"\b({DOWN})\b", part)
        item = next((k for k, w in ITEMS if re.search(rf"\b({w})\b", part)), None)
        if not item or not (num or dbl or half or up or dn or len(parts) > 1):
            continue
        unsaid = bool(num) and not (up or dn)
        v = 100.0 if dbl else -50.0 if half else float(num[1]) if num else None
        if num:
            if dn and not (up and up.start() < dn.start() and up[0] not in ("more",)):
                v = -v
            elif not up:
                v = None if not re.search(r"\b(at|to)\b", part) else None
        ps, pr, _ = names.find(part)
        out.append(Change(item=item, pct=v, plants=ps, products=pr))
        if unsaid:
            open_.append(id(out[-1]))
    last = next((c for c in reversed(out) if c.pct is not None), None)
    if len(parts) > 1 and not last:
        out = [c for c in out if c.pct is not None] or out[-1:]
    for c in out:                      # "if labour and energy both rise by 8%"
        if c.pct is None and last and len(out) > 1 and id(c) not in open_:
            c.pct = last.pct
    return out


HYP = r"\bwhat if\b|\bif\b|\bsuppose\b|\bassum\w*\b|\bscenario\b|\bimpact of\b|\beffect of\b|\bwhat happens\b|\bsimulat\w*\b|\bhypothetical\w*\b"
REFER = r"\b(it|its|that|this|those|these|them|they|their|same|instead|again|now|there|one)\b|^\s*(and|but|so|then|what about|how about|only|just|exclude|include|show|without|with|for|in)\b"


def parse(text: str, names: Names, first: date, last: date, prev: Query | None = None, prev_list: list[int] | None = None) -> Query:
    q = " " + re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip(" ?.!") + " "
    has = lambda rx: re.search(rx, q) is not None
    out = Query()
    out.plants, out.products, _ = names.find(q)
    out.start, out.end, out.period, out.versus = period(q, first, last)
    out.no_freight = has(r"(exclud\w*|without|ignor\w*|before|remov\w*|leave out|not count\w*) (the )?(freight|transport\w*|logistics)")
    m = re.search(r"₹?\s*(\d[\d,]*(?:\.\d+)?)\s*(crores?|cr|lakhs?|lac)\b", q)
    if m:
        out.amount = float(m[1].replace(",", "")) * (1e7 if m[2].startswith("cr") else 1e5)
    m = re.search(r"\b(?:over|for|in|across|next)\s+(?:the\s+)?(?:next\s+)?(\d+|one|two|three|six|nine|twelve)\s+(month|year)s?\b", q)
    if m and not (out.period and "last" in (out.period or "")):
        out.months = min(60, (_n(m[1]) or 12) * (12 if m[2] == "year" else 1))
    # measures: take the first match of each non-overlapping stretch of text, most specific pattern first
    body, found = q.replace("on time and", "on-time and"), []
    if out.no_freight:
        body = re.sub(r"(exclud\w*|without|ignor\w*|before|remov\w*|leave out|not count\w*) (the )?(freight|transport\w*|logistics)( costs?)?", " ", body)
    for k, mt in M.items():
        for x in re.finditer(rf"\b(?:{mt.words})\b", body):
            found.append((x.start(), k)); body = body[:x.start()] + "~" * len(x[0]) + body[x.end():]
    found = [k for _, k in sorted(found)]
    if "daily_output" in found:
        found = [k for k in found if k != "output"]
    if found and found[0] == "output" and len(set(found)) > 1:      # "production cost", "the plant producing at the lowest cost"
        found = [k for k in found if k != "output"]
    out.metrics = list(dict.fromkeys(found))[:4]
    if not out.metrics and re.search(rf"\b({SCORE_WORDS})\b", q):
        out.metrics = ["score"]
    # grouping and order
    if has(r"\b(which|what|each|every|per|by|all|top|worst|best|rank|across|among|other|\d+|two|three|four|five|our|the) (\w+ ){0,2}?plants?\b|\bplants\b|\bfactor(y|ies)\b|\bsites?\b|\bwhere\b|^ ?who\b"):
        out.group = "plant"
    if has(r"\b(which|what|each|every|per|by|all|top|worst|best|rank|across|among|\d+|two|three|four|five|our|the) (\w+ ){0,2}?(products?|skus?|brands?|items?)\b|\bproducts\b") and not (out.group == "plant" and re.search(r"\b(which|what|top|best|worst) (\w+ ){0,2}?(plants?|factor)", q)):
        out.group = "product"
    out.order = "best" if has(r"\b(best|better|strongest|leading|leads?|ideal)\b") else "worst" if has(r"\b(worst|weakest|poorest|worse)\b") else \
        "low" if has(r"\b(lowest|least|smallest|minimum|cheapest|fewest|bottom|low)\b") else "high" if has(r"\b(highest|most|largest|biggest|greatest|maximum|top|busiest|closest to full|dearest|expensive|high)\b") else None
    if "plan" in out.metrics and has(r"\b(miss\w*|behind|below|fail\w*|short of)\b"):
        out.order = "worst"
    m = re.search(r"\b(?:top|best|worst|bottom|first|leading)\s+(\d+|two|three|four|five)\b|\b(\d+|two|three|four|five) (?:best|worst|top|highest|lowest)\b", q)
    if m:
        out.top = _n(m[1] or m[2])
    m = re.search(r"\b(second|third|2nd|3rd|next)[- ]?(best|highest|cheapest|ranked|option|choice|place)?\b(?! (quarter|half|month|week|year|\d))", q)
    if m and (m[2] or m[1] in ("second", "third")) and not has(r"\b(second|third) (quarter|half)\b"):
        out.pick = {"second": 2, "2nd": 2, "third": 3, "3rd": 3, "next": 2}[m[1]]
    # kind of request
    hyp, chg = has(HYP), _changes(q, names)
    if any(c.products for c in chg) and not all(c.products for c in chg):
        out.products = []                      # "raise the price of Cinthol and labour everywhere": show the whole network
    sized = any(c.pct is not None for c in chg) or bool(hyp and chg)
    howto = has(r"\bhow (can|could|do|should|might|would|to)\b.{0,12}\b(we|i|you|one)?\b.{0,12}\b(cut|reduc\w*|lower|sav\w*|increas\w*|improv\w*|rais\w*|boost|grow|fix)\b") and not has(r"\bif\b")
    named = [(MONTHS[x[0][:3]], x.start()) for x in re.finditer(rf"\b{MON}\b", q) if x[0] != "may" or has(r"\b(in|since|from|to|and|with|of|than|vs|versus) may\b")]
    two = len({m for m, _ in named}) == 2 and out.metrics and not sized and not has(r"\b(from|between|since|until|till|through)\b") and has(r"\bcompar\w*|\bversus\b|\bvs\b|\bthan\b|\bagainst\b|\bdifferen\w*|\band\b")
    unit = re.search(r"\b(which|what|best|worst|top|lowest|highest) (?:\w+ )?(month|week)\b", q)
    moved = out.group in ("plant", "product") and has(r"\b(which|rank|what|who|where|top)\b") and has(r"\b(improved|improving|getting (better|worse)|declin\w+|deteriorat\w+|worsen\w*|slipp\w+|losing (efficiency|ground|margin)|risen|rising|fallen|falling|increased|increasing|dropped|dropping|grew|grown|growing|changed)\b") and not sized
    if howto and not out.amount:
        out.op, out.changes = "unclear", []
    elif two:
        y = last.year
        lo, hi = sorted({m for m, _ in named})
        eom = lambda k: date(y + k // 12, k % 12 + 1, 1) - timedelta(days=1)
        out.op, out.versus, out.start0, out.end0, out.start, out.end = "why", True, date(y, lo, 1), eom(lo), date(y, hi, 1), eom(hi)
        out.period = f"{date(y, hi, 1):%B} against {date(y, lo, 1):%B %Y}"
    elif unit and not sized and not has(r"\bwhy\b|\b(last|previous|past|this|next) (month|week)\b"):
        out.op, out.group, out.order = "rank", unit[2], out.order or "best"
        out.metrics = [k for k in out.metrics if k != "score"] or ["net_contribution"]
    elif moved:
        out.op, out.moving = "rank", True
        out.order = "best" if has(r"\bimprov\w+|\bgetting better\b") else "worst" if has(r"\bgetting worse\b|\bdeteriorat\w+|\bworsen\w*|\bslipp\w+|\blosing\b|\bdeclin\w+") else "low" if has(rf"\b({DOWN})\b") else "high"
        out.metrics = out.metrics or ["score"]
    elif has(r"\binvest\w*|\bcapex\b|\bpay ?back\b|\broi\b|\breturn on (the |this |an )?investment\b|\bcapital (expenditure|spend\w*)\b|\b(new|another) plant\b|\bexpand\w*\b|\bexpansion\b") and not (chg and hyp and not out.amount and not has(r"\binvest|\bpay ?back|\broi")):
        out.op, out.changes = "invest", [c for c in chg if c.item == "capacity" and c.pct]
    elif chg and (hyp or any(c.pct is not None for c in chg)) and not has(r"\bwhy\b|\bhas\b|\bhave\b|\bdid\b|\bwas\b"):
        out.op, out.changes = "scenario", chg
        miss = [c for c in chg if c.pct is None]
        if miss:
            w = {"rejects": "the reject rate", "cost": "costs", "price": "the selling price", "output": "production", "sales": "sales", "materials": "material cost", "capacity": "capacity"}.get(miss[0].item, f"{miss[0].item} cost")
            out.ask, out.options = f"By how much should {w} change? Give a percentage, for example 10% up.", [f"What if {w} {'rises' if w not in ('costs', 'sales') else 'rise'} by 10%?", f"What if {w} {'falls' if w not in ('costs', 'sales') else 'fall'} by 10%?"]
    elif has(r"\bwhy\b|\breasons?\b|\bcauses?\b|\bcaus\w+\b|\bdriv(es|ing|en|ers?)\b|\bexplain\w*\b|\bbehind\b|\bdue to\b|\bwhat makes\b|\bhow come\b|\bwhat('s| is| are) .{0,12}(drag\w*|hurt\w*|pull\w* down|hold\w* back|weigh\w*|eating)"):
        out.op = "why"
        out.versus = out.versus or has(rf"\b(declin\w*|fall\w*|fell|drop\w*|ris\w*|rose|increas\w*|decreas\w*|chang\w*|wors\w*|improv\w*|gone|going|getting)\b")
    elif out.start and out.metrics and len(out.plants) < 2 and has(r"\bdid\b.*\b(fall|rise|drop|go up|go down|change|improve|increase|decrease|decline|worsen|grow)\b") and not has(r"\bsince\b"):
        out.op, out.versus = "why", True         # "did freight fall in Q3?" compares Q3 with the period before it
    elif has(r"\btrend\w*|\bover time\b|\b(month|week)(ly)?[- ](by|on|over)[- ](month|week)\b|\bmonthly\b|\bweekly\b|\bhistor\w*|\bevol\w*|\bgetting (better|worse)\b") or has(rf"\b(has|have|is|are|did|been|does|do)\b.*\b(chang\w*|declin\w*|improv\w*|deteriorat\w*|ris(en|ing)|fall(en|ing)|increas(ed|ing)|decreas(ed|ing)|drop(ped|ping)|gone (up|down)|going (up|down)|wors\w*)\b"):
        out.op = "trend"
        if out.group is None or has(r"\bmonth|\bweek|\btrend"):
            out.group = "week" if has(r"\bweek") or (out.start and out.end and (out.end - out.start).days < 70) else "month"
    elif has(r"\bcompar\w*|\bversus\b|\bvs\b|\bdifferen\w*|\bbetween\b.*\band\b|\bbetter than\b|\bworse than\b|\bagainst\b|\w+(er|ore|ess) than\b") and not (out.versus and not out.plants):
        out.op = "compare"
        out.group = "product" if len(out.products) > 1 and len(out.plants) < 2 else out.group or "plant"
    elif out.group and (out.order or out.top or has(r"\brank\w*|\bwhich\b|\bwhat\b|\bwhere\b|\blist\b|\bshow\b|\beach\b|\bby\b|\bper\b|\ball\b")):
        out.op = "rank"
    elif out.metrics:
        out.op = "value" if not has(r"\b(month|week)\b.*\bby\b") else "trend"
    elif has(r"\bhow (are|is|did|was|were)\b.*\b(doing|going|business|we|network|perform\w*)\b|\bsummar\w*|\boverview\b|\bstatus\b|\bupdate me\b|\bkey (numbers|figures)\b|\bhighlights?\b|\b(the|me|all|key) (numbers|figures|report)\b"):
        out.op = "overview"
    elif out.plants and has(r"\bhow (is|are|did|was)\b|\btell me about\b|\bshow\b"):
        out.op = "overview"
    if out.versus and out.op in ("value", "compare", "unclear") and out.metrics and len(out.plants) < 2 and len(out.products) < 2:
        out.op, out.group = "trend", "month"          # one period against the one before it
    if out.op == "value" and len(out.plants) > 1:
        out.op, out.group = "compare", "plant"
    out.unknown = leftovers(q, names, out)
    if has(r"\b(above|below|over|under|more than|less than|at least)\s+(₹\s*)?\d") and out.op in ("rank", "value", "compare"):
        out.unknown.append("a limit such as above or below a number")      # every row is shown instead, and the answer says so
    if out.unknown and out.op == "rank" and (not out.metrics or out.metrics == ["score"] and not re.search(rf"\b({SCORE_WORDS})\b", q)):
        out.op = "unclear"                     # "the happiest staff" is not a performance score
    if out.metrics == ["score"] and not out.moving and (out.op in ("trend", "value") or out.op == "rank" and out.group == "product"):
        out.metrics = ["net_contribution", "unit_cost", "reject_rate"] if out.op == "rank" else ["output", "unit_cost", "reject_rate", "on_time"]
    return follow(q, out, prev, prev_list or [], last)


COMMON = set("""a an and any are as at be been being by can could did do does doing done each every few for from get gets getting give given go goes going gone had has have having here how i if in into is it its just kind let like lot lots made
make makes making many may me might more most much my need needs no not now number of off on once one only or other our out over own please put quite rather really right same see seen should show so some still such take taken tell than that the their them
then there these they thing things this those through till to today too under until up us use used using very want wanted was way we were what when where whether which while who whom whose why will with within without would you your yes also about across
after again against all almost along among another around back because before behind below between both but else ever first second third last latest next previous past recent current total overall average per rate rates ratio level levels figure figures
value values amount amounts percent percentage points cost costs money rupees rs crore crores lakh lakhs unit units plant plants factory factories site sites facility facilities product products brand brands item items sku skus company business network
manufacture manufactured manufactures manufacturing production producing suited suitable worth position performing okay fine help question answer hello thanks thank ask india indian our
period month months week weeks day days year years quarter half time times date data dataset compare compared comparing comparison versus vs difference differences different trend trends change changed changes changing rank ranking
ranked list best better worst worse good bad high higher highest low lower lowest top bottom least largest smallest biggest greatest minimum maximum strong stronger strongest weak weaker weakest leading lead leads leader increase increased increases
increasing decrease decreased decreases decreasing rise rises risen rising rose fall falls fallen falling fell drop drops dropped dropping grow grows growing grew grown decline declines declined declining improve improves improved improving reduce reduces
reduced cut cuts add adds added adding extra additional double halve up down reason reasons cause causes caused drive drives driving driver drivers explain explained due impact effect effects affect affects happen happens happened scenario suppose assume
assuming simulate simulation expect expected currently actually exactly roughly approximately main major key overview summary status update highlights options option choice choices alternative run running ran run show display find analyse analyze analysis
calculate work works working know think look looks looking keep moving move further separate separately together combined include including included exclude gives excluding excluded ignore ignoring considering terms term respect regard regarding based
actual recorded full fuller fullest close closest near ahead target targets plan planned miss missed missing meet met hit achieve achieved spend spends spent pay paid payback invest invested investing investment investments roi return returns capex
expand expansion numbers send report board meeting conclude possible selling sell sells sold push focus usage idle sitting drag dragging hurting ground bad anything something since monthly weekly daily quarterly quarters above below build second-best cheaper cheapest expensive cheap dear costly profitable profitability earn earns earned earning lose loses losing loss losses soap soaps""".split())


def leftovers(q: str, names: Names, cur: Query) -> list[str]:
    """Content words nobody used. They may hold a condition we would otherwise silently ignore, such as 'on the night shift'."""
    t = q
    for m in M.values():
        t = re.sub(rf"\b(?:{m.words})\b", " ", t)
    for w in (SCORE_WORDS, MON, HYP, UP, DOWN, *[x for _, x in ITEMS]):
        t = re.sub(rf"\b(?:{w})\b", " ", t)
    keys = {k for g in (names.plants, names.products, names.hidden) for k in re.sub(r"[^a-z0-9]+", " ", " ".join(g.values()).lower()).split()} | {w for c in names.categories for w in c.split()}
    out = []
    for w in re.findall(r"[a-z][a-z'\-]+", t):
        w = w.strip("'-").removesuffix("'s")
        if len(w) > 2 and w not in COMMON and w not in keys and w not in NUM and not difflib.get_close_matches(w, [k for k in keys if len(k) > 5], 1, 0.84) and w not in out:
            out.append(w)
    return out[:6]


def follow(q: str, cur: Query, prev: Query | None, listed: list[int], last: date) -> Query:
    """Fill what this question leaves out from the previous one. Only the missing parts are taken over."""
    if cur.pick and listed and len(listed) >= cur.pick and not cur.plants:
        cur.plants, cur.followed = [listed[cur.pick - 1]], True
        if cur.op in ("unclear", "rank") or not cur.metrics:
            cur.op, cur.metrics = "compare", cur.metrics or (prev.metrics if prev else [])
            cur.plants = [listed[0], *cur.plants]
    refers = re.search(REFER, q) is not None
    m = re.search(r"\bover (?:the )?(?:last |past )?(\d+|two|three|four|five|six|nine|twelve) (month|week)s\b", q)
    if prev and m and not cur.changes and prev.op in ("compare", "rank", "value", "why", "trend") and (cur.op in ("compare", "unclear", "trend") or not cur.metrics):
        days = round(_n(m[1]) * (365 / 12 if m[2] == "month" else 7))
        cur.op, cur.group, cur.start, cur.end, cur.period, cur.months, cur.followed = "trend", m[2], last - timedelta(days=days - 1), last, f"the last {m[1]} {m[2]}s of data", None, True
        cur.metrics = cur.metrics or ([{"score": "net_contribution"}.get(k, k) for k in prev.metrics])
        cur.plants = cur.plants or prev.plants or (listed[: prev.top or 5] if prev.op in ("compare", "rank") and prev.group != "product" else [])
        cur.products = cur.products or prev.products
        return cur
    if prev and cur.op in ("compare", "rank") and cur.metrics in ([], ["score"]) and (cur.op == "compare" or cur.top) and cur.group != "product" and not re.search(rf"\b({SCORE_WORDS})\b", q):
        new = ["net_contribution"] if prev.op in ("scenario", "invest") else prev.metrics        # "compare the top three plants" while talking about profit
        cur.metrics, cur.followed = new, bool(new)
        cur.no_freight = cur.no_freight or prev.no_freight
    if prev and re.search(r"\b(options?|choices?|ones?|alternatives?)\b", q) and cur.metrics and (cur.order or "which" in q) and not cur.group:
        cur.op, cur.group, cur.followed = "rank", prev.group if prev.group in ("plant", "product") else "plant", True
        cur.plants = cur.plants or prev.plants or (listed[: prev.top] if prev.top else [])
        return cur
    if prev and cur.months and prev.op in ("scenario", "invest") and not cur.metrics and not cur.changes and cur.op != "why":
        return prev.model_copy(update={"months": cur.months, "followed": True})
    if prev and (cur.op == "unclear" or refers or not cur.metrics and cur.op == "why"):
        own = bool(cur.metrics) and not refers
        nothing_new = not cur.metrics and not cur.changes
        if nothing_new and cur.op not in ("overview", "invest"):
            cur.metrics = prev.metrics
        if cur.op == "unclear" and (cur.plants or cur.products or cur.start or cur.no_freight or cur.top or cur.months or cur.group or cur.metrics != prev.metrics or cur.order):
            cur.op = prev.op if prev.op != "why" or not cur.metrics else "why"
            cur.changes = cur.changes or prev.changes
        if cur.op in ("why", "scenario", "trend", "value", "compare", "rank") and not cur.plants and cur.group != "plant" and (refers or not own):
            cur.plants = prev.plants or (listed[: prev.top] if prev.top and prev.group != "product" and cur.op in ("rank", "compare", "trend") else []) or (listed[:1] if prev.op == "rank" and prev.group == "plant" and re.search(r"\b(it|its|that|this)\b|^\s*why", q) else [])
        if not cur.products and cur.group != "product":
            cur.products = prev.products
        if not cur.start and not own:
            cur.start, cur.end, cur.period = prev.start, prev.end, prev.period
        cur.group = cur.group or (prev.group if cur.op == prev.op else None)
        cur.order = cur.order or (prev.order if cur.op == "rank" else None)
        cur.months, cur.no_freight = cur.months or prev.months, cur.no_freight or prev.no_freight
        cur.followed = True
        if cur.op == "scenario":                       # "its freight": the change belongs to the plant we were talking about
            for c in cur.changes:
                if not c.plants and re.search(r"\b(its|their|that plant|there|it)\b", q):
                    c.plants = cur.plants
            cur.plants = []
    if cur.no_freight:
        cur.metrics = [{"score": "contribution", "net_contribution": "contribution", "net_margin": "margin", "delivered_unit": "unit_cost"}.get(k, k) for k in cur.metrics if k not in ("freight", "freight_unit", "freight_share")]
        if prev and not cur.metrics:
            cur.metrics = ["contribution"]
    if cur.op in ("rank", "compare", "why", "value", "trend") and not cur.metrics and cur.ask is None:
        cur.metrics = ["score"] if cur.op in ("rank", "compare") and cur.group != "product" else ["net_contribution"]
    return cur


# ---------------- data ----------------
def rows(db, f: an.Filters) -> tuple[pd.DataFrame, dict]:
    """Production records with every sum the measures need. What the person may not see was removed when the records were loaded."""
    df, ds = an.load_frame(db, f)
    info = {"freight_missing": [], "price_missing": [], "ds_id": ds.id}
    d = df.copy()
    n = lambda c: d[c]
    pr = {e.product_id: float(e.net_selling_price) for e in db.scalars(select(ProductEconomics)) if e.net_selling_price is not None} if "price" not in f.hide else {}
    ref = sc.reference_costs(df) if df.total_cost.notna().any() else {}
    made, rej, cost = n("produced_qty"), n("rejected_qty"), n("total_cost")
    d["made"], d["rejq"], d["made_r"] = made, rej, made.where(rej.notna())
    d["ok_r"] = d.made_r - rej
    d["good"] = made - rej.fillna(0)
    d["cost"], d["made_x"] = cost, made.where(cost.notna())
    d["rcost"] = cost * rej / made.where(made > 0)
    for a, b, k in (("labour", "labor_cost", "made_l"), ("energy", "energy_cost", "made_e")):
        d[a], d[k] = n(b), made.where(n(b).notna())
    d["other"] = cost - d.labour - d.energy; d["made_o"] = made.where(d.other.notna())
    d["planned"], d["made_p"] = n("planned_qty"), made.where(n("planned_qty").notna())
    d["cap"], d["made_c"] = n("capacity_available"), made.where(n("capacity_available").notna())
    d["spare"] = d.cap - d.made_c
    d["sched"], d["down"], d["maint"] = n("scheduled_hours").where(n("downtime_hours").notna()), n("downtime_hours"), n("maintenance_downtime_hours")
    d["up"] = d.sched - d.down
    d["orders"], d["ontime"] = n("orders_completed").where(n("orders_on_time").notna()), n("orders_on_time")
    d["late"] = d.orders - d.ontime
    d["leadw"], d["orders_l"] = n("lead_time_days") * n("orders_completed"), n("orders_completed").where(n("lead_time_days").notna())
    d["wastew"], d["made_w"] = n("material_wastage_pct") / 100 * made, made.where(n("material_wastage_pct").notna())
    d["matw"], d["made_m"] = n("material_availability_pct") / 100 * made, made.where(n("material_availability_pct").notna())
    d["kwh"], d["made_k"] = n("energy_kwh"), made.where(n("energy_kwh").notna())
    d["refcost"] = made * d.product_id.map(ref); d["cost_x"] = cost.where(d.refcost.notna()); d["refcost"] = d.refcost.where(cost.notna())
    d["price"] = d.product_id.map(pr)
    d["revenue"] = d.price * d.good
    d["contrib"] = d.revenue - cost
    d["freight"] = np.nan
    if "freight" not in f.hide:
        lanes = lg.all_lanes(db)
        for pid in d.product_id.dropna().unique():
            mix = pf._freight_mix(db, ds.id, int(pid), lanes)
            i = d.product_id == pid
            if mix:
                d.loc[i, "freight"] = d.plant_id[i].map(mix) * d.good[i]
            else:
                info["freight_missing"].append(d["product"][i].iloc[0])
    d["good_f"] = d.good.where(d.freight.notna())
    d["net"] = d.contrib - d.freight; d["revenue_f"] = d.revenue.where(d.net.notna()); d["landed"] = cost + d.freight
    info["price_missing"] = sorted(d["product"][d.price.isna() & d["product"].notna()].unique()) if "price" not in f.hide else []
    return d, info


def value(g: pd.DataFrame, k: str) -> float | None:
    m = M[k]
    if g.empty or g[m.num].notna().sum() == 0:
        return None
    a = float(g[m.num].sum())
    if m.den is None:
        return a
    b = float(g.date.nunique()) if m.den == "_days" else float(g[m.den].sum())
    return a / b if b else None


def cut(d: pd.DataFrame, q: Query, a: date, b: date) -> pd.DataFrame:
    x = d[(d.date >= pd.Timestamp(a)) & (d.date <= pd.Timestamp(b))]
    if q.plants and q.op != "why":
        x = x[x.plant_id.isin(q.plants)]
    return x[x.product_id.isin(q.products)] if q.products else x


# ---------------- answers ----------------
def _day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _lab(d: pd.DataFrame, by: str, i) -> str:
    return d.loc[d[f"{by}_id"] == i, by].iloc[0]


def _best(k: str, order: str | None) -> bool:
    """Sort descending?"""
    b = 1 if k == "score" else M[k].better
    return {"high": True, "low": False, "best": b >= 0, "worst": b < 0, None: b >= 0}[order]


def table(db, q: Query, d: pd.DataFrame, f: an.Filters, a: date, b: date) -> dict:
    """Groups down the side, measures across. Used by rank, compare and value."""
    x, by = cut(d, q, a, b), q.group if q.group in ("plant", "product", "month", "week") else "plant" if len(q.plants) > 1 else "product" if len(q.products) > 1 else None
    ks = list(q.metrics)
    if by in ("month", "week"):
        t = trend(q.model_copy(update={"group": by, "metrics": ks}), d, a, b)
        rs = [{"id": None, "name": f"{p['when']:%B %Y}" if by == "month" else f"Week of {_day(p['when'])}", **{k: p[k] for k in ks}} for p in t["points"] if p["full"]]
        rs.sort(key=lambda r: (r[ks[0]] is None, -(r[ks[0]] or 0) if _best(ks[0], q.order) else (r[ks[0]] or 0)))
        return {"by": by, "metrics": ks, "rows": rs, "total": {}}
    if by == "plant" and "unit_cost" in ks and len(q.products) != 1:        # plants make different products: compare them on the same mix
        ks.insert(ks.index("unit_cost"), "cost_index")
    if ks[0] in ("net_contribution", "contribution") and len(ks) == 1:
        ks.append({"net_contribution": "net_margin", "contribution": "margin"}[ks[0]])
    scores = {}
    if "score" in ks:
        r = an.rankings(db, an.Filters(**{**f.__dict__, "date_from": a, "date_to": b, "product_id": q.products[0] if len(q.products) == 1 else None}), compare_previous=False)
        scores = {p["plant_id"]: p["overall_score"] for p in r.get("plants", [])}
        ks += [k for k in ("cost_index", "acceptance", "on_time", "utilisation") if k not in ks and needs(k) and x[M[k].num].notna().any()]
    if by is None:
        return {"by": None, "metrics": ks, "rows": [{"id": None, "name": "Total", **{k: value(x, k) if k != "score" else next(iter(scores.values()), None) for k in ks}}], "total": {}}
    out = []
    for i, g in x[x[f"{by}_id"].notna()].groupby(f"{by}_id"):
        out.append({"id": int(i), "name": g[by].iloc[0], **{k: scores.get(int(i)) if k == "score" else value(g, k) for k in ks}})
    key = ks[0]
    out.sort(key=lambda r: (r[key] is None, -(r[key] or 0) if _best(key, q.order) else (r[key] or 0)))
    return {"by": by, "metrics": ks, "rows": out, "total": {k: value(x, k) for k in ks if k != "score"}}


def before(a: date, b: date) -> tuple[date, date]:
    """The period just before this one: the same number of calendar months for whole months, otherwise the same number of days."""
    if a.day == 1 and (b + timedelta(days=1)).day == 1:
        n = (b.year - a.year) * 12 + b.month - a.month + 1
        k = a.year * 12 + a.month - 1 - n
        return date(k // 12, k % 12 + 1, 1), a - timedelta(days=1)
    n = (b - a).days + 1
    return a - timedelta(days=n), a - timedelta(days=1)


def movers(db, q: Query, d: pd.DataFrame, f: an.Filters, w1: tuple, w0: tuple) -> dict:
    """Which plant or product changed most between two periods."""
    one = q.model_copy(update={"op": "value", "order": None})
    now, old = (table(db, one, d, f, *w) for w in (w1, w0))
    k, was = q.metrics[0], {r["id"]: r for r in old["rows"]}
    rs = [{"id": r["id"], "name": r["name"], "now": r[k], "before": was[r["id"]][k], "change": r[k] - was[r["id"]][k]} for r in now["rows"] if r["id"] in was and r[k] is not None and was[r["id"]][k] is not None]
    rs.sort(key=lambda r: -r["change"] if _best(k, q.order) else r["change"])
    return {"by": q.group, "metric": k, "moved": rs, "rows": rs, "metrics": [k], "when": f"{_day(w1[0])} to {_day(w1[1])} with {_day(w0[0])} to {_day(w0[1])}"}


def trend(q: Query, d: pd.DataFrame, a: date, b: date) -> dict:
    x = cut(d, q, a, b)
    wk = q.group == "week"
    x = x.assign(p=(x.date - pd.to_timedelta((x.date - pd.Timestamp(a)).dt.days % 7, unit="D")) if wk else x.date.dt.to_period("M").dt.start_time)
    ks = q.metrics if q.metrics != ["score"] else ["output", "unit_cost", "reject_rate", "on_time"]
    pts = []
    for p, g in x.groupby("p"):
        full = g.date.nunique() >= (6 if wk else 20)
        pts.append({"when": p.date(), "full": full, **{k: value(g, k) for k in ks}})
    series = {}
    if len(ks) == 1 and len(q.plants) != 1 and x.plant_id.nunique() > 1:
        series = {n: [value(g[g.p == pd.Timestamp(r["when"])], ks[0]) for r in pts] for n, g in x.groupby("plant")}
    return {"metrics": ks, "points": pts, "week": wk, "series": series}


def _split(x: pd.DataFrame, k: str) -> pd.DataFrame:
    """num and den of one ratio measure for every product at every plant."""
    m = M[k]
    return x[x.product_id.notna()].groupby(["product", "plant"])[[m.num, m.den]].sum().rename(columns={m.num: "n", m.den: "d"})


def why_change(q: Query, d: pd.DataFrame, w1: tuple, w0: tuple) -> dict:
    """Split a change between two periods into parts that add up exactly to it."""
    k = q.metrics[0] if q.metrics and q.metrics[0] != "score" else "net_contribution"
    q2 = q.model_copy(update={"op": "value"})
    n, o = cut(d, q2, *w1), cut(d, q2, *w0)
    if n.empty or o.empty:
        raise ApiError(422, "short", "There are not two periods to compare.")
    v1, v0 = value(n, k), value(o, k)
    if v1 is None or v0 is None:
        raise ApiError(422, "missing", f"{label(k)} is not in the data for both periods.")
    parts, lines, scale = [], [], 1.0
    if k in ("net_contribution", "contribution", "net_margin", "margin", "contribution_unit"):
        money, fr = "contrib" if k in ("contribution", "margin") else "net", k not in ("contribution", "margin")
        cols = ["made", "good", "revenue", "labour", "energy", "other", "cost", "freight", money]
        A, B = (y[y.product_id.notna()].groupby(["product", "plant"])[cols].sum() for y in (n, o))
        A, B = A.align(B, join="outer", fill_value=0.0)
        scale = (w1[1] - w1[0]).days / max(1, (w0[1] - w0[0]).days)
        per = lambda t, c: (t[c] / t.made.where(t.made > 0)).fillna(0)
        base = per(B, money).where(B.made > 0, per(A, money))
        vol = (A.made - B.made) * base
        eff = {"Volume and product mix": vol, "Rejects and selling price": A.made * (per(A, "revenue") - per(B, "revenue").where(B.made > 0, per(A, "revenue")))}
        split = A.labour.sum() > 0 and A.energy.sum() > 0
        for nm, c in ((("Labour cost", "labour"), ("Energy cost", "energy"), ("Materials and other cost", "other")) if split else (("Manufacturing cost", "cost"),)) + ((("Freight", "freight"),) if fr else ()):
            eff[nm] = -A.made * (per(A, c) - per(B, c).where(B.made > 0, per(A, c)))
        parts = sorted(((nm, float(e.sum())) for nm, e in eff.items()), key=lambda p: -abs(p[1]))
        tot, m1, m0 = sum(p[1] for p in parts), float(A[money].sum()), float(B[money].sum())
        by = sum(eff.values())
        lines = sorted(((f"{i[0]} at {i[1]}", float(v)) for i, v in by.items()), key=lambda p: -abs(p[1]))[:6]
        return {"metric": k, "now": v1, "before": v0, "parts": parts, "lines": lines, "money": (m0, m1), "gap": abs(tot - (m1 - m0)), "unit": "rs", "scale": scale}
    if M[k].den and M[k].den != "_days":
        A, B = _split(n, k).align(_split(o, k), join="outer", fill_value=0.0)
        s1, s0 = A.d / A.d.sum(), B.d / B.d.sum()
        r1, r0 = (A.n / A.d.where(A.d > 0)), (B.n / B.d.where(B.d > 0))
        r0f, r1f = r0.fillna(r1).fillna(0), r1.fillna(r0).fillna(0)
        within, mix = s1 * (r1f - r0f), (s1 - s0) * (r0f - v0)
        parts = [("Change at the plants themselves", float(within.sum())), ("Change in what is made where", float(mix.sum()))]
        lines = sorted(((f"{i[0]} at {i[1]}", float(v)) for i, v in (within + mix).items()), key=lambda p: -abs(p[1]))[:6]
        return {"metric": k, "now": v1, "before": v0, "parts": parts, "lines": lines, "gap": abs(sum(p[1] for p in parts) - (v1 - v0)), "unit": k}
    A, B = (y[y.product_id.notna()].groupby(["product", "plant"])[M[k].num].sum() for y in (n, o))
    A, B = A.align(B, join="outer", fill_value=0.0)
    lines = sorted(((f"{i[0]} at {i[1]}", float(v)) for i, v in (A - B).items()), key=lambda p: -abs(p[1]))
    return {"metric": k, "now": v1, "before": v0, "parts": [], "lines": lines[:6], "gap": abs(sum(v for _, v in lines) - (v1 - v0)) if not M[k].den else 0.0, "unit": k}


def why_plant(q: Query, d: pd.DataFrame, a: date, b: date) -> dict:
    """Why one plant differs from another, or from all the others together."""
    x = cut(d, q, a, b)
    k = q.metrics[0] if q.metrics and q.metrics[0] != "score" else "net_contribution"
    me = x[x.plant_id == q.plants[0]]
    them = x[x.plant_id == q.plants[1]] if len(q.plants) > 1 else x[x.plant_id != q.plants[0]]
    if me.empty or them.empty:
        raise ApiError(422, "missing", "There is no other plant to compare with in the data you may see.")
    na, nb = me.plant.iloc[0], them.plant.iloc[0] if len(q.plants) > 1 else "the other plants together"
    out = {"metric": k, "me": na, "them": nb, "now": value(me, k), "before": value(them, k), "shares": [], "facts": [], "gap": 0.0, "lines": []}
    if needs(k) == "profit":
        net = k not in ("contribution", "margin")
        def share(g):
            G = float((g.price * g.made).sum())
            if not G:
                raise ApiError(422, "missing", "Selling prices are missing, so profit cannot be explained.")
            s = {"Labour": g.labour.sum(), "Energy": g.energy.sum(), "Materials and other": g.other.sum(), "Rejected units": G - g.revenue.sum()} if g.labour.notna().any() and g.energy.notna().any() else {"Manufacturing": g.cost.sum(), "Rejected units": G - g.revenue.sum()}
            if net:
                s["Freight"] = g.freight.sum()
            s["Left as contribution"] = g.net.sum() if net else g.contrib.sum()
            return {i: float(v) / G * 100 for i, v in s.items()}
        sa, sb = share(me), share(them)
        out["shares"] = [(i, sa[i], sb[i]) for i in sa]
        out["gap"] = max(abs(sum(sa.values()) - 100), abs(sum(sb.values()) - 100)) / 100
        vol, tot = me.made.sum(), x.made.sum()
        out["facts"] = [f"{na} made {vol / tot * 100:.0f}% of all units in this period."]
    elif M[k].den and M[k].den != "_days":
        A, B = (g[g.product_id.notna()].groupby("product")[[M[k].num, M[k].den]].sum().set_axis(["n", "d"], axis=1) for g in (me, them))
        both = [i for i in A.index if i in B.index and A.d[i] > 0 and B.d[i] > 0]
        out["lines"] = sorted(((i, float(A.n[i] / A.d[i]), float(B.n[i] / B.d[i])) for i in both), key=lambda r: -abs(r[1] - r[2]))
        if not both:
            out["facts"] = ["They make no product in common, so part of the difference is simply that the products differ."]
    others = [m for m in ("reject_rate", "availability", "utilisation", "on_time") if m != k]      # shares only: rupees per unit depend on which products a plant makes
    out["also"] = [(m, va, vb) for m in others if (va := value(me, m)) is not None and (vb := value(them, m)) is not None]
    return out


def scenario(db, q: Query, f: an.Filters) -> dict:
    """What if. A copy of the figures is changed and recalculated; nothing is stored."""
    t, ds, df, wide, notes = st._prepare(db, f)
    if q.products:
        t = t[t.product_id.isin(q.products)].reset_index(drop=True)
    if "price" in f.hide:                 # what this person may not see is not used either
        t["price"] = np.nan
    if "freight" in f.hide:
        t["fr"], t["fr_known"] = 0.0, False
        notes = [*notes, "Freight is not included."]
    months = q.months or 12
    span = (df.date.max() - df.date.min()).days + 1
    k = months * 365 / 12 / span
    n, warn, extra, lost = t.copy(), [], [], 0.0
    vol = t.good.copy()
    for c in q.changes:
        i = pd.Series(True, index=t.index)
        if c.plants:
            i &= t.plant_id.isin(c.plants)
        if c.products:
            i &= t.product_id.isin(c.products)
        if not i.any():
            raise ApiError(422, "nothing", "That plant does not make that product, so nothing would change.")
        p = 1 + c.pct / 100
        if p < 0:
            raise ApiError(422, "too_much", "A fall of more than 100% is not possible.")
        if c.item == "freight":
            if not t.fr_known[i].all():
                raise ApiError(422, "no_freight", "Freight is not known for every product here, because there are no approved orders to show where they go.")
            n.loc[i, "fr"] = n.fr[i] * p
        elif c.item in ("labour", "energy"):
            if t[c.item][i].isna().any():
                raise ApiError(422, "missing", f"There is no {c.item} cost in this data.")
            n.loc[i, "unit"] = n.unit[i] + t[c.item][i] * (p - 1)
        elif c.item == "materials":
            if t.labour[i].isna().any() or t.energy[i].isna().any():
                raise ApiError(422, "missing", "Material cost cannot be separated in this data.")
            n.loc[i, "unit"] = n.unit[i] + (t.unit - t.labour - t.energy)[i] * (p - 1)
            warn.append("Material cost here means everything except labour and energy, because the data does not list materials separately.")
        elif c.item == "cost":
            n.loc[i, "unit"] = n.unit[i] * p
        elif c.item == "price":
            n.loc[i, "price"] = n.price[i] * p
            warn.append("Customers are assumed to buy the same quantity at the new price.")
        elif c.item == "rejects":
            if t.rej[i].isna().any():
                raise ApiError(422, "missing", "There is no reject data.")
            n.loc[i, "rej"] = (t.rej[i].astype(float) * p).clip(upper=0.95)
        elif c.item in ("output", "sales"):
            want = vol[i] * p
            cap = (t.max_made * (1 - t.rej.astype(float).fillna(0)))[i]
            fit = want.where(cap.isna(), np.minimum(want, np.maximum(cap, vol[i]))) if p > 1 else want
            if p > 1 and float((want - fit).sum()) > 1:
                warn.append(f"Only {fit.sum() / vol[i].sum() * 100 - 100:.1f}% more fits within the recorded capacity, so the scenario stops there.")
            if p < 1 and c.item == "output":
                lost = float((vol[i] - fit).sum())
            vol.loc[i] = fit
            warn.append("Every cost is assumed to move with volume. If wages and other fixed costs stay, a fall in volume hurts more than shown.")
        elif c.item == "capacity":
            more = (t.max_made * (1 - t.rej.astype(float).fillna(0)))[i] * (p - 1)
            gain = float((more.fillna(0) * (t.price - t.good_cost - t.fr)[i]).sum()) * k
            extra.append({"units": float(more.sum()) * k, "gain": gain, "pct": c.pct, "used": float(t.made[i].sum() / t.max_made[i].sum()) if t.max_made[i].notna().all() else None})
    n["good_cost"] = n.unit / (1 - n.rej.astype(float).fillna(0))
    tot = lambda y, v: {"revenue": float((v * y.price).sum()) * k if y.price.notna().all() else None, "making": float((v * y.good_cost).sum()) * k, "freight": float((v * y.fr).sum()) * k, "units": float(v.sum()) * k}
    b, a = tot(t, t.good), tot(n, vol)
    for z in (b, a):
        z["contribution"] = z["revenue"] - z["making"] - z["freight"] if z["revenue"] is not None else None
    plants = []
    for p, idx in t.groupby("plant").groups.items():
        y0, y1 = (float((v[idx] * (y.price - y.good_cost - y.fr)[idx]).sum()) * k for y, v in ((t, t.good), (n, vol)))
        plants.append((p, y0, y1))
    cover = None
    if lost > 0 and f.scope is None:                     # could the other plants make the lost units?
        hit = {p for c in q.changes if c.item == "output" for p in (c.plants or t.plant_id.unique())}
        o = t[t.can_gain & ~t.locked & ~t.plant_id.isin(hit)]
        need, got, value_ = (t.good - vol).groupby(t.product_id).sum(), 0.0, 0.0
        for pid, u in need.items():
            for r in o[o.product_id == pid].assign(all_in=lambda z: z.good_cost + z.fr).sort_values("all_in").itertuples():
                m = min(u, max(0.0, r.max_made * (1 - (r.rej or 0)) - r.good)); u -= m; got += m
                value_ += m * (r.price - r.all_in) if pd.notna(r.price) else 0
        cover = {"share": got / lost, "units": got * k, "contribution": value_ * k}
    size = None
    if len(q.changes) == 1 and q.changes[0].item in ("freight", "labour", "energy", "materials", "cost", "price") and b["contribution"] and a["contribution"] is not None and a["contribution"] < b["contribution"]:
        size = q.changes[0].pct * b["contribution"] / (b["contribution"] - a["contribution"])      # linear, so this is exact
    return {"months": months, "before": b, "after": a, "plants": plants, "extra": extra, "cover": cover, "break_even": size, "notes": notes + list(dict.fromkeys(warn)), "period": (df.date.min().date(), df.date.max().date()), "freight_known": bool(t.fr_known.all()), "k": k}


def invest(db, q: Query, f: an.Filters) -> dict:
    """What an investment has to earn. What a rupee buys and what customers will take are not in the data, so they are asked for, not guessed."""
    t, ds, df, wide, notes = st._prepare(db, f)
    if t.price.isna().any():
        raise ApiError(422, "no_price", "Selling prices are needed to judge an investment.")
    k = 365 / ((df.date.max() - df.date.min()).days + 1)
    t["c"] = t.price - t.good_cost - t.fr
    pct = next((c.pct for c in q.changes if c.pct and c.pct > 0), None)
    res = []
    for pid, g in t.groupby("plant_id"):
        if q.plants and pid not in q.plants:
            continue
        cap = (g.max_made * (1 - g.rej.astype(float).fillna(0)))
        per, units = float((g.c * g.good).sum() / g.good.sum()), float(g.good.sum()) * k
        r = {"plant": g.plant.iloc[0], "used": float(g.made.sum() / g.max_made.sum()) if g.max_made.notna().all() else None, "per_unit": per, "units": units, "spare": float((cap - g.good).clip(lower=0).sum()) * k}
        if q.amount and per > 0:
            r["need3"], r["need5"] = q.amount / 3 / per / units, q.amount / 5 / per / units
        if pct:
            add = float((cap * pct / 100 * g.c).sum()) * k
            r["gain"], r["add_units"] = add, float((cap * pct / 100).sum()) * k
            r["payback"] = [(s, q.amount / (add * s) if q.amount and add * s > 0 else None) for s in (1.0, 0.75, 0.5)]
        res.append(r)
    res.sort(key=lambda r: r.get("need5", -r["per_unit"]))
    s6 = next((s for s in st.compare(db, f, 12)["strategies"] if s["id"] == "S5"), None) if f.scope is None else None
    return {"rows": res, "pct": pct, "notes": notes, "without": s6["saving"] if s6 else None, "period": (df.date.min().date(), df.date.max().date())}


def verify(db, f: an.Filters, q: Query, r: dict, d: pd.DataFrame, a: date, b: date) -> list[str]:
    """Second opinion: totals straight from the database, and parts that must add up."""
    done = []
    R = ProductionRecord
    w = [R.dataset_id == an.resolve_dataset(db, f.dataset_id).id, R.date >= a, R.date <= b]
    if f.scope is not None:
        w.append(R.plant_id.in_(f.scope))
    made, cost = db.execute(select(func.sum(R.produced_qty), func.sum(R.total_cost)).where(*w)).one()
    x = d[(d.date >= pd.Timestamp(a)) & (d.date <= pd.Timestamp(b))]
    if abs(float(made or 0) - float(x.made.sum())) > max(1.0, float(made or 0) * 1e-9) or ("total_cost" not in f.hide and abs(float(cost or 0) - float(x.cost.sum())) > max(1.0, float(cost or 0) * 1e-9)):
        raise ApiError(500, "validation_failed", "Validation failed: totals do not match the database.")
    done.append("Totals match the database")
    if "gap" in r and (r.get("parts") or r.get("shares")):
        size = max(abs(r["now"] or 0), abs(r.get("before") or 0), *(abs(m) for m in r.get("money", (0,))), 1e-9)
        if r["gap"] > size * 1e-6 + 1e-9:
            raise ApiError(500, "validation_failed", "Validation failed: the parts do not add up to the change.")
        done.append("The parts add up exactly to the difference")
    if "after" in r and f.scope is None and not q.products:
        fin = pf.summary(db, f)["total"]["cost"] * r["k"]
        if abs(fin - r["before"]["making"]) > fin * 1e-6:
            raise ApiError(500, "validation_failed", "Validation failed: the baseline differs from the finance engine.")
        done.append("The baseline matches the finance engine")
    return done


# ---------------- words, tables and charts ----------------
def _lst(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""


def _mo(n: int) -> str:
    return f"{n} month{'s' if n != 1 else ''}"


def _low(s: str) -> str:
    return s[0].lower() + s[1:]


def _diff(k: str, v: float) -> str:
    """A difference in the measure's own unit; shares are given in points."""
    return f"{abs(v) * 100:.{2 if k in ('reject_rate', 'acceptance') else 1}f} points" if k != "score" and M[k].unit == "pct" else show(k, abs(v))


def _bar(rows_: list[dict], k: str, title: str) -> dict:
    return {"type": "bar", "title": title, "unit": "score" if k == "score" else M[k].unit, "labels": [r["name"] for r in rows_ if r[k] is not None], "series": [{"name": label(k), "values": [r[k] for r in rows_ if r[k] is not None]}]}


def say(q: Query, r: dict, names: Names, a: date, b: date, d: pd.DataFrame, info: dict) -> dict:
    """The answer in words. Every figure is taken from the calculated result."""
    out = {"headline": "", "points": [], "table": None, "chart": None, "missing": [], "assumptions": [], "next_steps": [], "suggestions": [], "basis": "calculated", "method": None}
    who = _lst([names.plants[i] for i in q.plants if i in names.plants]) if q.plants else ""
    what = _lst([names.products[i] for i in q.products if i in names.products]) if 0 < len(q.products) < len(names.products) else ""
    when = q.period or f"{_day(a)} to {_day(b)}"
    scope = "".join([f" at {who}" if who and q.op not in ("compare", "why") else "", f" for {what}" if what else ""])
    ks = r.get("metrics") or q.metrics
    for k in ks:
        if k != "score" and M[k].note:
            out["assumptions"].append(M[k].note)
    if q.op == "overview":
        x, g = r["rows"][0], r["leaders"]
        out["headline"] = f"{who or (_lst(list(names.plants.values())) if names.hidden else 'The network')} made {show('output', x['output'])} {'in ' + when if q.period else 'from ' + when}" + (f" and earned {show('net_contribution', x['net_contribution'])} after freight, a margin of {show('net_margin', x['net_margin'])}." if x.get("net_contribution") is not None else ".")
        out["points"] = [f"{label(j)}: {show(j, x[j])}" + (f", best at {g[j][0]} ({show(j, g[j][1])}), weakest at {g[j][2]} ({show(j, g[j][3])})." if j in g else ".") for j in ks if j not in ("output", "net_contribution", "net_margin") and x.get(j) is not None]
        out["suggestions"] = ["Which plant is most profitable?", "Why did contribution change?", "What if freight rises by 10%?"]
        return out
    if "moved" in r:
        k, rs = r["metric"], r["moved"]
        if not rs:
            out.update(headline=f"{label(k)} is not in the data for both periods.", basis="missing"); return out
        t, good = rs[0], (1 if k == "score" else M[k].better)
        sg = lambda v: ("+" if v >= 0 else "-") + _diff(k, v)
        want = {"best": 1, "worst": -1}.get(q.order, 0) * good or {"high": 1, "low": -1}.get(q.order, 0)
        out["headline"] = f"{t['name']} changed most: {_low(label(k))} went from {show(k, t['before'])} to {show(k, t['now'])} ({sg(t['change'])})." if t["change"] * want > 0 else f"No {r['by']} did. {label(k)} did not {'improve' if q.order == 'best' else 'get worse' if q.order == 'worst' else 'rise' if q.order == 'high' else 'fall'} anywhere between these periods."
        out["points"] = [f"{x['name']}: {show(k, x['before'])} to {show(k, x['now'])} ({sg(x['change'])})." for x in rs[1:4]]
        out["table"] = {"columns": [r["by"].capitalize(), "Before", "Now", "Change"], "rows": [[x["name"], show(k, x["before"]), show(k, x["now"]), sg(x["change"])] for x in rs]}
        out["method"] = f"Compares {r['when']}."
        return out
    if q.op in ("rank", "compare", "value"):
        by, rs, k = r["by"], r["rows"], ks[0]
        ok = [x for x in rs if x[k] is not None]
        if not ok:
            out.update(headline=f"{label(k)} is not in the data{scope} for {when}.", basis="missing"); return out
        if by is None:
            x = ok[0]
            out["headline"] = f"{label(k)}{scope} {'were' if k in ("late_orders", "output", "good_output", "orders", "rejects") else 'was'} {(show(k, x[k]).replace(' units', '') if 'nits' in label(k) else show(k, x[k]))} {when if when.startswith('since') else 'in ' + when if q.period else 'from ' + when}."
            out["points"] = [f"{label(j)}: {show(j, x[j])}." for j in ks[1:] if x[j] is not None]
        else:
            ok = ok[: q.top] if q.top else ok
            top = ok
            first, last_ = ok[0], ok[-1]
            fw = "leads on" if q.order in (None, "best") and k != "score" and M[k].better else None
            if q.op == "compare" and len(ok) == 2:
                bet = 1 if k == "score" else M[k].better
                hi, lo = (first, last_) if (first[k] or 0) >= (last_[k] or 0) else (last_, first)
                out["headline"] = f"{label(k)}{f' for {what}' if what and by != 'product' else ''}: {hi['name']} {show(k, hi[k])}, {lo['name']} {show(k, lo[k])}." + (f" {(hi if bet > 0 else lo)['name']} is better by {_diff(k, hi[k] - lo[k])}." if bet and hi[k] != lo[k] else "")
            else:
                word = {"high": "has the highest", "low": "has the lowest", "best": "is best on", "worst": "is weakest on", None: "is best on" if fw or k == "score" else "has the highest"}[q.order]
                out["headline"] = f"{first['name']} {word} {_low(label(k))}{f' for {what}' if what and by != 'product' else ''}{f' at {who}' if who and by == 'product' else ''}: {show(k, first[k])}."
                if q.top and len(ok) > 1:
                    out["points"].append(f"Next: {_lst([x['name'] + ' (' + show(k, x[k]) + ')' for x in ok[1:]])}.")
                elif len(ok) > 1:
                    out["points"].append(f"{last_['name']} is at the other end with {show(k, last_[k])}.")
            for j in ks[1:]:
                z = [x for x in ok if x[j] is not None]
                if len(z) > 1 and j != "cost_index" and (q.op == "compare" or j in ("net_margin", "margin")):
                    bst = max(z, key=lambda x: x[j]) if _best(j, "best") else min(z, key=lambda x: x[j])
                    if j in ("net_margin", "margin") and bst["name"] != first["name"]:
                        out["points"].append(f"By margin the leader is different: {bst['name']}, {show(j, bst[j])}, against {show(j, first[j])} for {first['name']}. A larger plant or product can earn more in total on a thinner margin.")
                    elif M[j].better:
                        out["points"].append(f"Best on {_low(label(j))}: {bst['name']}, {show(j, bst[j])}.")
            if k == "utilisation" and first[k] > 0.9 and q.order != "low":
                out["points"].append(f"Above 90% there is little room for a breakdown or a rush order at {first['name']}.")
            if q.op == "value" and r["total"].get(k) is not None:
                out["points"].insert(0, f"Together: {show(k, r['total'][k])}.")
            rs_ = (ok[: q.top] if q.top else ok) + ([] if q.top else [x for x in rs if x[k] is None])
            out["table"] = {"columns": [by.capitalize(), *[label(j) for j in ks]], "rows": [[x["name"], *[show(j, x[j]) for j in ks]] for x in rs_]}
            out["chart"] = _bar(top, k, f"{label(k)} by {by}") if len(top) > 1 else None
            if "cost_index" in ks:
                out["assumptions"].append("Plants make different products, so they are compared on the same product mix. 1.000 is the reference; lower is cheaper.")
    elif q.op == "trend":
        pts, k = r["points"], ks[0]
        good = [p for p in pts if p["full"] and p[k] is not None]
        nm = (lambda p: f"week of {_day(p['when'])}") if r["week"] else (lambda p: f"{p['when']:%B}")
        if len(good) < 2:
            out.update(headline=f"There is not enough history for a trend of {_low(label(k))}{scope} in {when}.", basis="missing"); return out
        x, y = good[0], good[-1]
        v = [p[k] for p in good]
        ch, sd = y[k] - x[k], float(np.std(np.diff(v))) if len(v) > 2 else 0.0
        slope = np.polyfit(range(len(v)), v, 1)[0] * (len(v) - 1)
        steady = abs(slope) < max(sd, abs(np.mean(v)) * 0.01)
        bet = 0 if k == "score" else M[k].better
        verdict = "has been steady" if steady else ("has risen" if slope > 0 else "has fallen") + (", which is " + ("an improvement" if (slope > 0) == (bet > 0) else "a deterioration") if bet else "")
        out["headline"] = f"{label(k)}{scope} {verdict}: {show(k, x[k])} in {nm(x)}, {show(k, y[k])} in {nm(y)}."
        hi, lo = max(good, key=lambda p: p[k]), min(good, key=lambda p: p[k])
        out["points"] = [f"Highest in {nm(hi)} ({show(k, hi[k])}), lowest in {nm(lo)} ({show(k, lo[k])})."]
        two = {n: [s[i] for i, p in enumerate(pts) if p["full"]] for n, s in r["series"].items()}
        two = {n: s for n, s in two.items() if len(s) > 1 and s[0] is not None and s[-1] is not None}
        if len(two) > 1 and len(q.plants) > 1:                  # several plants: say what each did, not only the total
            out["headline"] = f"{label(k)} from {nm(x)} to {nm(y)}: " + "; ".join(f"{n} {show(k, s[0])} to {show(k, s[-1])}" for n, s in two.items()) + "."
            out["points"] = []
            if len(two) == 2:
                (n1, s1), (n2, s2) = two.items()
                g0, g1 = s1[0] - s2[0], s1[-1] - s2[-1]
                out["points"] = [f"The gap between them went from {_diff(k, g0)} to {_diff(k, g1)}" + (f", with {n1 if g1 > 0 else n2} ahead at the end." if g1 else ".")]
        if steady and abs(ch) > 0:
            out["points"].append("The movement is within the normal ups and downs of this measure.")
        for j in ks[1:]:
            if x[j] is not None and y[j] is not None:
                out["points"].append(f"{label(j)}: {show(j, x[j])} then, {show(j, y[j])} at the end.")
        if any(not p["full"] for p in pts):
            out["assumptions"].append("Incomplete periods are shown in the table but not used for the conclusion.")
        out["table"] = {"columns": ["Week starting" if r["week"] else "Month", *[label(j) for j in ks]], "rows": [[(_day(p["when"]) if r["week"] else f"{p['when']:%b %Y}") + ("" if p["full"] else " (part)"), *[show(j, p[j]) for j in ks]] for p in pts]}
        lab = [_day(p["when"])[:-5] if r["week"] else f"{p['when']:%b}" for p in pts]
        out["chart"] = {"type": "line", "title": f"{label(k)} by {'week' if r['week'] else 'month'}", "unit": M[k].unit, "labels": lab, "series": [{"name": n, "values": s} for n, s in r["series"].items()] or [{"name": label(k), "values": [p[k] for p in pts]}]}
        out["suggestions"] = ["Why?"] if not steady else []
    elif q.op == "why" and "parts" in r:
        k, dv = r["metric"], r["now"] - r["before"]
        out["headline"] = f"{label(k)}{f' at {who}' if who else ''}{f' for {what}' if what else ''} {'rose' if dv > 0 else 'fell'} from {show(k, r['before'])} to {show(k, r['now'])}." if show(k, r["before"]) != show(k, r["now"]) else f"{label(k)}{scope} hardly changed: {show(k, r['now'])} in both periods."
        f = (lambda v: ("+" if v >= 0 else "-") + inr(abs(v))) if r["unit"] == "rs" else (lambda v: ("+" if v >= 0 else "-") + _diff(k, v))
        if r["parts"]:
            big = r["parts"][0] if r["unit"] == "rs" else max(r["parts"], key=lambda p: abs(p[1]))
            out["points"].append(f"Largest reason: {_low(big[0])}, {f(big[1])}" + (f", out of a change of {f(r['money'][1] - r['money'][0])} in contribution." if r.get("money") else "."))
        if r["lines"]:
            same = [x for x in r["lines"] if (x[1] > 0) == (sum(p[1] for p in r["parts"]) > 0 if r["parts"] else dv > 0)]
            if same:
                out["points"].append(f"Most of it came from {_lst([f'{n} ({f(v)})' for n, v in same[:2]])}.")
        out["table"] = {"columns": ["Reason", "Effect"], "rows": [[n, f(v)] for n, v in [*r["parts"], *r["lines"]]]}
        out["method"] = f"Compares {r['when']}. The reasons in the first {len(r['parts'])} rows add up exactly to the change; the rows below show the same change by product and plant." if r["parts"] else f"Compares {r['when']}."
        out["assumptions"].append("This shows where the change came from in the recorded figures. Why a plant's cost moved, for example a new wage rate, is not in the data.")
        out["points"] += [f"{label(j)}: {show(j, x)} before, {show(j, y)} now." for j, x, y in r.get("others", []) if x is not None and y is not None]
        if r["days"][0] != r["days"][1] and k in M and not M[k].den:
            out["points"].append(f"The later period has {r['days'][0]} days and the earlier one {r['days'][1]}, which alone moves a total by {abs(r['days'][0] / r['days'][1] - 1) * 100:.0f}%.")
        out["next_steps"] = [f"Ask the plant behind {r['lines'][0][0]} what changed."] if r["lines"] else []
    elif q.op == "why":
        k = r["metric"]
        out["headline"] = f"{r['me']}: {_low(label(k))} {show(k, r['now'])}, against {show(k, r['before'])} for {r['them']}."
        out["points"] = list(r["facts"])
        if r["shares"]:
            sh = sorted([s for s in r["shares"] if s[0] != "Left as contribution"], key=lambda s: s[1] - s[2])
            lo, hi, left = sh[0], sh[-1], r["shares"][-1]
            out["points"].append(f"Out of every ₹100 of output, {r['me']} keeps ₹{left[1]:.1f} as contribution; {r['them']} keep{'s' if len(q.plants) > 1 else ''} ₹{left[2]:.1f}.")
            worse = left[1] < left[2]
            pros = []
            if lo[1] < lo[2] - 0.05:
                pros.append(f"Its biggest advantage is {_low(lo[0])}: ₹{lo[1]:.1f} against ₹{lo[2]:.1f}.")
            if hi[1] > hi[2] + 0.05:
                pros.append(f"Its biggest disadvantage is {_low(hi[0])}: ₹{hi[1]:.1f} against ₹{hi[2]:.1f}.")
            out["points"] += pros[::-1] if worse else pros        # for a weak plant, the disadvantage is the answer
            out["table"] = {"columns": ["Out of every ₹100 of output", r["me"], r["them"].capitalize() if r["them"].startswith("the") else r["them"]], "rows": [[n, f"₹{x:.1f}", f"₹{y:.1f}"] for n, x, y in r["shares"]]}
            out["method"] = "Output is valued at the selling price of every unit made. The rows add up to ₹100."
        elif r["lines"]:
            n, x, y = r["lines"][0]
            out["points"].append(f"The largest gap on a product both make is {n}: {show(k, x)} against {show(k, y)}.")
            out["table"] = {"columns": ["Product", r["me"], r["them"]], "rows": [[n, show(k, x), show(k, y)] for n, x, y in r["lines"]]}
        for m, x, y in [z for z in r["also"] if M[z[0]].better][:4]:
            if abs(x - y) > max(abs(y) * 0.02, 1e-9):
                out["points"].append(f"{label(m)}: {show(m, x)} against {show(m, y)}, {'better' if (x > y) == (M[m].better > 0) else 'worse'}.")
    elif q.op == "scenario":
        y, z, mo = r["before"], r["after"], r["months"]
        nm = {"rejects": "the reject rate", "cost": "manufacturing cost", "price": "the selling price", "output": "production", "sales": "sales", "materials": "material cost", "capacity": "capacity"}
        ch = _lst([f"{nm.get(c.item, c.item + ' cost')}{f' at {_lst([names.plants[i] for i in c.plants])}' if c.plants else ''} {'up' if c.pct > 0 else 'down'} {abs(c.pct):g}%" for c in q.changes])
        ch = ch.replace("production at ", "").replace(" down 100%", " stopped") if any(c.item == "output" and c.pct == -100 for c in q.changes) else ch
        ch = ch[0].upper() + ch[1:]
        out["basis"] = "scenario"
        if y["contribution"] is None:
            dm = z["making"] + z["freight"] - y["making"] - y["freight"]
            out["headline"] = f"{ch}: total cost would {'rise' if dm > 0 else 'fall'} by about {inr(abs(dm))} over {_mo(mo)}."
        else:
            dc = z["contribution"] - y["contribution"]
            only = [c for c in q.changes if c.item == "capacity"]
            if len(only) == len(q.changes) and r["extra"]:
                e = r["extra"][0]
                out["headline"] = f"{ch}: worth up to {inr(e['gain'])} a year more contribution, but only if customers buy all the extra units." if mo == 12 else f"{ch}: worth up to {inr(e['gain'])} more contribution over {_mo(mo)}, but only if customers buy all the extra units."
                out["points"] = [f"That is room for {e['units']:,.0f} more good units over {_mo(mo)}."] + ([f"The plant uses {e['used'] * 100:.0f}% of its capacity today, so extra capacity adds nothing until demand grows." if e["used"] < 0.9 else f"The plant already uses {e['used'] * 100:.0f}% of its capacity, so it has little room today."] if e["used"] is not None else [])
                out["missing"] = ["Demand and the cost of the extra capacity are not in the data."]
            else:
                out["headline"] = f"{ch}: contribution would {'rise' if dc > 0 else 'fall'} by about {inr(abs(dc))} over {_mo(mo)}, from {inr(y['contribution'])} to {inr(z['contribution'])}" + (f" ({dc / y['contribution'] * 100:+.1f}%)." if y["contribution"] > 0 else ".")
            if y["revenue"] and z["revenue"] and len(only) != len(q.changes) and f"{y['contribution'] / y['revenue'] * 100:.1f}" != f"{z['contribution'] / z['revenue'] * 100:.1f}":
                out["points"].append(f"Margin after freight would move from {y['contribution'] / y['revenue'] * 100:.1f}% to {z['contribution'] / z['revenue'] * 100:.1f}%.")
            hit = sorted(r["plants"], key=lambda p: p[2] - p[1])
            if len(hit) > 1 and hit[0][2] - hit[0][1] < -1:
                h = hit[0]
                out["points"].append(f"At {h[0]} itself, contribution would go from {inr(h[1])} to {inr(h[2])}." if sum(abs(p[2] - p[1]) > 1 for p in hit) == 1 else f"Hardest hit: {h[0]}, {inr(h[2] - h[1])}.")
        if r["cover"]:
            c = r["cover"]
            out["points"].append(f"Other plants have room to make {c['share'] * 100:.0f}% of the lost units, which would win back about {inr(c['contribution'])}." if c["units"] > 0 else "No other plant has room for the lost units.")
        if r["break_even"] and abs(r["break_even"]) <= 500:
            out["points"].append(f"It would take {abs(r['break_even']):,.0f}% {'more' if r['break_even'] > 0 else 'less'} to wipe out the contribution completely.")
        rows_ = [["Revenue", y["revenue"], z["revenue"]], ["Manufacturing cost", y["making"], z["making"]], ["Freight", y["freight"], z["freight"]], ["Contribution after freight", y["contribution"], z["contribution"]]]
        out["table"] = {"columns": [f"Over {_mo(mo)}", "Today", "What if", "Difference"], "rows": [[n, inr(u) if u is not None else "n/a", inr(v) if v is not None else "n/a", (("+" if v - u >= 0 else "") + inr(v - u)) if u is not None and v is not None else "n/a"] for n, u, v in rows_]}
        if len(r["plants"]) > 1 and y["contribution"] is not None and any(abs(p[2] - p[1]) > 1 for p in r["plants"]):
            out["chart"] = {"type": "bar", "title": "Contribution by plant, today and what if", "unit": "rs", "labels": [p[0] for p in r["plants"]], "series": [{"name": "Today", "values": [p[1] for p in r["plants"]]}, {"name": "What if", "values": [p[2] for p in r["plants"]]}]}
        out["assumptions"] = [f"The next {_mo(mo)} repeat the volumes, prices and costs of {_day(r['period'][0])} to {_day(r['period'][1])}.", *r["notes"]]
        out["method"] = "A simulation on a copy of the figures. No record is changed."
    elif q.op == "invest":
        rs, amt = r["rows"], q.amount
        out["basis"] = "estimate"
        f1 = rs[0]
        if r["pct"] and amt and f1.get("payback"):
            full = f1["payback"][0][1]
            out["headline"] = f"{inr(amt)} for {r['pct']:g}% more capacity at {f1['plant']} would pay back in about {full:.1f} years, if every extra unit is sold." if full else f"More capacity at {f1['plant']} would not pay back at today's margins."
            out["points"] = [f"It would add up to {inr(f1['gain'])} of contribution a year from {f1['add_units']:,.0f} extra units."] + [f"If only {s * 100:.0f}% of them are sold: {p:.1f} years." for s, p in f1["payback"][1:] if p] + ([f"The plant uses {f1['used'] * 100:.0f}% of its capacity today and could already make {f1['spare']:,.0f} more units a year without investing."] if f1["used"] is not None else [])
            out["table"] = {"columns": ["Extra units sold", "Contribution a year", "Payback"], "rows": [[f"{s * 100:.0f}%", inr(f1["gain"] * s), f"{p:.1f} years" if p else "n/a"] for s, p in f1["payback"]]}
        elif amt:
            out["headline"] = f"To pay back {inr(amt)} in five years, an investment must add about {inr(amt / 5)} of contribution a year. {f1['plant']} would need the least extra volume for that: {f1['need5'] * 100:.0f}% more than today." if f1.get("need5") else "No plant earns enough per unit to judge this."
            out["points"] = [f"{x['plant']}: earns ₹{x['per_unit']:.2f} a unit, uses {x['used'] * 100:.0f}% of the capacity left after downtime." for x in rs if x["used"] is not None][:5]
            if all((x["used"] or 0) < 0.95 for x in rs):
                out["points"].insert(0, "No plant is full today, so new capacity earns nothing until demand is higher than now.")
            if r["without"]:
                out["points"].append(f"For comparison, bringing the weaker plants closer to the best one is worth about {inr(r['without'])} a year, before the cost of doing it.")
            out["table"] = {"columns": ["Plant", "Contribution a unit", "Capacity used", "Extra volume for 5-year payback", "For 3-year payback"], "rows": [[x["plant"], f"₹{x['per_unit']:.2f}", f"{x['used'] * 100:.0f}%" if x["used"] is not None else "n/a", f"{x['need5'] * 100:.0f}%" if x.get("need5") else "n/a", f"{x['need3'] * 100:.0f}%" if x.get("need3") else "n/a"] for x in rs]}
        else:
            out["headline"] = "How much would be invested? With an amount I can work out what it must earn."
            out["suggestions"] = ["Where should we invest ₹50 crore?", "What is the payback on ₹50 crore for 20% more capacity at Baddi?"]
            out["basis"] = "missing"
        out["missing"] = ["Not in the data: what the money would buy, future demand and future prices. This is a test of what must be true, not a recommendation to invest."]
        out["assumptions"] = [f"Contribution per unit stays as in {_day(r['period'][0])} to {_day(r['period'][1])}, after freight and before overheads, tax and interest.", "Payback is simple: the amount divided by yearly contribution, without discounting."]
        out["next_steps"] = ["Get a quote for the capacity the money would buy.", "Get a sales forecast for the products that plant makes."]
    if info["freight_missing"] and any(k in ks for k in ("freight", "freight_unit", "freight_share", "delivered_unit", "net_contribution", "net_margin", "contribution_unit")):
        out["missing"].append(f"Freight is not known for {_lst(sorted(set(info['freight_missing'])))}, because no approved orders show where it goes. Those products are left out of figures after freight.")
    if info["price_missing"] and any(needs(k) == "profit" for k in ks):
        out["missing"].append(f"No selling price for {_lst(info['price_missing'])}.")
    return out


def answer(db, q: Query, f: an.Filters, names: Names) -> tuple[dict, dict, pd.DataFrame, date, date]:
    """Load the permitted data and calculate. Returns (result, info, data, from, to)."""
    d, info = rows(db, f)
    if d.empty:
        raise ApiError(422, "no_data", "There is no data you may see for this question.")
    first, last = d.date.min().date(), d.date.max().date()
    a, b = max(q.start or first, first), min(q.end or last, last)
    if (q.start and q.start > last) or (q.end and q.end < first):
        raise ApiError(422, "outside", f"There is no data for {q.period}. The data covers {_day(first)} to {_day(last)}.")
    if q.op == "rank" and q.moving:
        w1 = (a, b) if q.start else (last - timedelta(days=90), last)
        w0 = before(*w1)
        if w0[0] < first:
            raise ApiError(422, "short", f"There is no earlier period of the same length to compare with. The data starts on {_day(first)}.")
        return movers(db, q, d, f, w1, w0), info, d, a, b
    if q.op == "overview":
        ks = [k for k in ("output", "net_contribution", "net_margin", "unit_cost", "reject_rate", "utilisation", "on_time", "availability") if k in (q.metrics or M)]
        r = table(db, q.model_copy(update={"op": "value", "group": None, "metrics": ks, "plants": q.plants[:1] if len(q.plants) == 1 else []}), d, f, a, b)
        lead = {}
        if len(q.plants) != 1 and d.plant_id.nunique() > 1:
            for k in ("reject_rate", "utilisation", "on_time", "availability"):
                t = [x for x in table(db, q.model_copy(update={"op": "rank", "group": "plant", "metrics": [k], "plants": [], "order": "best"}), d, f, a, b)["rows"] if x[k] is not None] if k in ks and M[k].better else []
                if len(t) > 1:
                    lead[k] = (t[0]["name"], t[0][k], t[-1]["name"], t[-1][k])
        r["leaders"] = lead
    elif q.op in ("rank", "compare", "value"):
        r = table(db, q, d, f, a, b)
    elif q.op == "trend":
        if q.versus and q.start:
            a = max(first, a - (b - a) - timedelta(days=1))
        if q.versus and not q.start:             # "compared with last month": the last two months side by side
            a = max(first, (b.replace(day=1) - timedelta(days=1)).replace(day=1))
        r = trend(q, d, a, b)
    elif q.op == "why" and (q.versus or not q.plants):
        n = (b - a).days + 1 if q.start else 91
        w1 = (b - timedelta(days=n - 1), b)
        w0 = (q.start0, q.end0) if q.start0 else before(*w1)
        if w0[0] < first:
            raise ApiError(422, "short", f"There is no earlier period of the same length to compare with. The data starts on {_day(first)}.")
        r = {**why_change(q, d, w1, w0), "when": f"{_day(w1[0])} to {_day(w1[1])} with {_day(w0[0])} to {_day(w0[1])}", "days": ((w1[1] - w1[0]).days + 1, (w0[1] - w0[0]).days + 1),
             "others": [(k, value(cut(d, q.model_copy(update={"op": "value"}), *w0), k), value(cut(d, q.model_copy(update={"op": "value"}), *w1), k)) for k in q.metrics[1:] if k != "score"]}
    elif q.op == "why":
        r = why_plant(q, d, a, b)
    else:
        g = an.Filters(**{**f.__dict__, "date_from": a, "date_to": b})
        r = scenario(db, q, g) if q.op == "scenario" else invest(db, q, g)
    return r, info, d, a, b
