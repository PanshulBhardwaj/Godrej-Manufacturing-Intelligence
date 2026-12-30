"""The one way in for questions: check -> understand -> check permission -> choose tools -> calculate -> check the figures -> answer.

Order matters. Nothing below `governance.check_text` runs for a blocked question, and no calculation starts before the permission check.
The calculations themselves check again (assistant.execute, Filters), so this file being wrong would still not open the data.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Iterator

from sqlalchemy import func, select

from ..database import SessionLocal
from ..models import AgentRun, Conversation, ConversationTurn, ProductionRecord
from . import analytics as an
from . import bizcal
from . import automation
from . import freshness as fr
from . import whyscore
from . import assistant as A
from . import governance as G
from . import llm
from . import askcauses
from . import asktopics as T
from . import query as Q
from .access import Access, get_policy
from .analytics import ApiError

LEGACY_FOLLOW = ("allocate", "transport", "shift", "outage", "product_plant")
KIND = {"value": "Look up", "rank": "Rank", "compare": "Compare", "trend": "Show the trend of", "why": "Explain", "scenario": "Test a change in", "overview": "Summarise", "invest": "Test an investment"}
STEP = {"value": ("look_up_measures", "Looking up the figures"), "rank": ("look_up_measures", "Ranking on the measures you asked for"), "compare": ("look_up_measures", "Comparing on the measures you asked for"), "overview": ("look_up_measures", "Summarising the main figures"),
        "trend": ("trend", "Working out the trend"), "why": ("explain_change", "Finding where the difference comes from"), "scenario": ("what_if", "Recalculating a copy of the figures"), "invest": ("investment_test", "Working out what the investment must earn")}
AGENT_BY_DATA = {"profit": "Profitability intelligence", "logistics": "Logistics intelligence", "cost": "Cost intelligence", "quality": "Quality intelligence", "capacity": "Capacity intelligence", "operations": "Operations intelligence", "production": "Production intelligence"}


EXAMPLES = [("Which plant is most profitable, and why?", ("profit", "cost", "logistics")), ("Why did cost per unit change since June?", ("cost",)), ("What if freight rises by 15%?", ("cost", "profit", "logistics")), ("Which plant has the highest reject rate?", ("quality",)),
            ("Is downtime getting worse?", ("operations",)), ("Allocate 50,000 units of Cinthol for Mumbai in 45 days", ("cost", "logistics", "profit")), ("Where should we invest ₹50 crore?", ("cost", "profit", "logistics")), ("How can we increase the overall profitability of our manufacturing network over the next 12 months?", ("cost", "profit", "logistics")),
            ("How close are we to full capacity?", ("capacity",)), ("Which month had the lowest output?", ("production",)), ("What percentage of orders are late?", ("operations",)), ("How has the reject rate changed over time?", ("quality",))]


@dataclass
class State:
    """What a follow-up may build on. Stored on the server with the conversation."""
    kind: str | None = None                # legacy | query
    legacy: dict = field(default_factory=dict)
    query: dict | None = None
    listed: list[int] = field(default_factory=list)
    refused: dict | None = None            # the last question was refused; "why?" must not get round that

    def dump(self) -> dict:
        return an._clean({"kind": self.kind, "legacy": self.legacy, "query": self.query, "listed": self.listed, "refused": self.refused})


@dataclass
class Plan:
    kind: str                              # refuse | clarify | legacy | query | ai
    verdict: G.Verdict = field(default_factory=lambda: G.OK)
    e: dict = field(default_factory=dict)
    q: Q.Query | None = None
    notes: list[str] = field(default_factory=list)
    ask: str | None = None
    options: list[str] = field(default_factory=list)
    info: dict = field(default_factory=dict)


class Gate:
    def __init__(self, db, access: Access, ds_id: int, info: dict, policy: dict):
        self.a, self.ds_id, self.info, self.policy = access, ds_id, info, policy
        self.names = Q.Names.load(db, access.plants)
        w = [ProductionRecord.dataset_id == ds_id] + ([ProductionRecord.plant_id.in_(access.plants)] if access.plants is not None else [])
        self.first, self.last = db.execute(select(func.min(ProductionRecord.date), func.max(ProductionRecord.date)).where(*w)).one()
        self.f = an.Filters(dataset_id=ds_id, scope=access.plants, hide=access.hide)

    # ---------------- understanding and permission ----------------
    def plan(self, db, text: str, st: State, context: dict | None = None) -> Plan:
        v = G.check_text(text, self.policy)
        if v:
            return Plan("refuse", v, e={"intent": "unknown" if v.category == "out_of_scope" else v.category})
        if self.first is None:
            return Plan("refuse", G.Verdict("unsupported", "no_data", "There are no records here that you may see.", ["Choose another dataset, or ask an administrator to check your plants."]))
        low = text.lower()
        prev = Q.Query(**st.query) if st.query else None
        q = Q.parse(text, self.names, self.first, self.last, prev, st.listed)
        ctx = context if context is not None else st.legacy if st.kind == "legacy" and st.legacy.get("intent") in LEGACY_FOLLOW else None
        e = A.parse(db, text, ctx)
        has = lambda rx: Q.re.search(rx, low) is not None
        hid = self.names.find(low)[2]
        if hid and not (e.get("destination") and not e.get("plant_ids")):
            return Plan("refuse", G.hidden_plant([]))
        if st.refused and (q.followed or q.op == "unclear" or not (q.metrics or q.plants or q.products or q.changes)) and e["intent"] in ("unknown", (ctx or {}).get("intent")):
            return Plan("refuse", G.Verdict(**st.refused))
        who = Q.re.search(r"\b(?:does|do|did|is|are|was) (\w+)(?: \w+)? (?:earn\w*|paid|get paid|make)\b", low)
        if who and who[1] in q.unknown and not (q.plants or q.products):
            return Plan("refuse", G.Verdict("restricted", "sensitive", "I can't answer questions about what a person earns.", ["This applies to every role."]))
        if q.pick and st.kind == "legacy" and st.legacy.get("intent") in ("allocate", "transport") or st.kind == "legacy" and st.legacy.get("intent") in ("allocate", "transport") and has(r"\boptions?\b") and set(q.metrics) & {"net_margin", "net_contribution", "margin"}:
            e = {**{k: v for k, v in st.legacy.items() if k not in ("pick", "by_margin")}, "intent": "allocate", **({"pick": q.pick} if q.pick else {"by_margin": True})}
            return self._legacy(e)
        named = any(Q.re.search(rf"\b(?:{m.words})\b", low) for m in Q.M.values())
        said = self._about_the_data(low, q, named)
        if said:
            return said
        cats = whyscore.asked(low)
        if cats and len(q.plants) < 2 and not q.products and q.op != "scenario":
            last = st.legacy if st.kind == "legacy" and st.legacy.get("intent") == "score_why" else {}
            when = {"start": q.start.isoformat(), "end": q.end.isoformat()} if q.start and q.end else {}
            return self._legacy({"intent": "score_why", "dataset_id": self.ds_id, "asked": low, "cats": cats, "plant_ids": q.plants or ([] if Q.re.search(whyscore.NUM, low) else last.get("plant_ids", [])), **when})
        why = askcauses.asked(low, askcauses.loaded(db, self.ds_id), q.plants)
        if why:
            when = {"start": q.start.isoformat(), "end": q.end.isoformat()} if q.start and q.end and why != "improved" else {}
            return self._legacy({"intent": "root_cause", "dataset_id": self.ds_id, "asked": low, "ask": why, "plant_ids": q.plants, "product_ids": q.products if len(q.products) == 1 else [], **when})
        topic = T.find(db, self.ds_id, low)
        if topic and (q.op in ("scenario", "invest") or q.changes) and not (topic == "manpower" and "overtime" in low):
            topic = None                                      # a what-if about other costs belongs to the scenario engine
        if topic:
            when = {"start": q.start.isoformat(), "end": q.end.isoformat()} if topic == "manpower" and q.start and q.end else {}
            return self._legacy({**{k: v for k, v in e.items() if k not in ("topic", "needs")}, "intent": topic, "asked": low, **when})
        if e["intent"] not in ("allocate", "transport", "outage") and e.get("product_id") and e.get("quantity") and e.get("destination_id"):
            e["intent"] = "allocate"                          # "is 5 lakh Cinthol for Delhi possible?"
        due = Q.re.search(rf"\bby (?:the )?(?:end of )?{Q.MON}\b", low)
        if e["intent"] == "allocate" and due and not e.get("due_date"):
            mth, now = Q.MONTHS[Q.re.search(rf"\b{Q.MON}\b", due[0])[0][:3]], bizcal.today()
            y = now.year + (mth < now.month)
            e["due_date"] = (date(y + mth // 12, mth % 12 + 1, 1) - Q.timedelta(days=1)).isoformat()
        if q.op == "unclear" and e["intent"] in ("unknown", "contribution", "opportunities") and has(r"\b(biggest|main|top|worst) (problem|issue|concern|priorit)|\bfocus on\b|\bprioriti|\bhow (can|could|do|should|might|to)\b.{0,24}\b(cut|reduc|lower|sav|improv|increas|rais|boost|fix)"):
            return self._legacy({"intent": "opportunities"})
        if q.op == "scenario" and q.ask and len(q.plants) == 2 and has(r"\bmatch|\bas (good|low) as|\breach|\bequal"):
            q = self._match(db, q) or q
        if prev and prev.metrics == ["score"] and q.op == "why" and q.followed and q.plants and not named:
            return self._legacy({"intent": "compare", "plant_ids": q.plants[:2], "plants": [self.names.plants[i] for i in q.plants[:2]]})      # the scoring engine explains its own score
        if e["intent"] == "compare" and q.op in ("why", "compare") and not named and len(q.plants) in (1, 2) and not (q.period or q.products or q.followed):
            return self._legacy(e)
        if self._fixed(e, q, has):
            return self._legacy(e)
        if e["intent"] == "outage" and e.get("plant_ids") and q.op != "why":
            q = q.model_copy(update={"op": "scenario", "metrics": [], "plants": [], "changes": [Q.Change(item="output", pct=-100, plants=e["plant_ids"][:1], products=q.products)], "months": q.months or max(1, round((e.get("days") or 365) / 30)), "unknown": []})
            return self._query(q, ["This treats the plant as stopped for the whole period shown, rounded to whole months."])
        if e["intent"] == "unsupported" and q.op not in ("invest", "scenario"):
            return Plan("ai", G.Verdict("unsupported", "no_data", f"{e['topic']} is not available yet.", [f"It needs {e['needs']}, which are not in this system. I won't guess the numbers."]), e=e, q=None, options=A.EXAMPLES[:4])
        if q.ask:
            return Plan("clarify", ask=q.ask, options=q.options, q=q)
        if q.op != "unclear":
            return self._query(q)
        return self._unclear(q, e, low)

    def _fixed(self, e: dict, q: Q.Query, has) -> bool:
        """Is this one of the jobs with its own engine (orders, moves between plants, network strategy, scores)? Otherwise the question engine answers."""
        i, extra = e["intent"], bool(q.period or q.versus or q.changes or q.followed or q.top or q.pick or q.no_freight or q.unknown)
        sized = any(c.pct is not None for c in q.changes)
        if i in ("allocate", "transport"):
            if sized:
                return False
            return bool(e.get("quantity") and e.get("product_id")) or has(r"\ballocat|\bfulfil") or i == "allocate" and bool(e.get("destination_id")) and has(r"\bmake|\bmanufactur|\bproduce|\bwhich plant|\border\b|\bdeliver")
        if i == "shift":
            return "share" in e or q.op not in ("trend", "why", "compare", "rank")
        if i == "outage":
            return bool(e.get("quantity") and e.get("product_id") and e.get("plant_ids")) or not (e.get("plant_ids") or q.metrics)
        if i == "strategy":
            return not (sized or q.op in ("invest", "why", "trend"))
        if i == "energy" and has(r"sustainab|\bgreen"):
            return True
        if extra:
            return False
        only = lambda *ks: set(q.metrics) <= set(ks)
        if i == "product_plant":
            return only("score") and q.op in ("rank", "value", "unclear", "compare") and not has(r"\b(worst|not)\b")
        if i == "ranking":
            return only("score") and not (q.plants or q.products) and q.group != "product" and q.op in ("rank", "value", "compare", "unclear") and q.order in (None, "best", "high")
        if i == "compare":
            return only("score") and not q.products and q.op in ("compare", "why") and len(q.plants) in (1, 2)
        if i == "contribution":
            return q.op == "rank" and q.group == "product" and q.metrics == ["net_contribution"] and not (q.plants or q.products) and q.order in ("high", "best")
        if i == "energy":
            return not (q.metrics or q.plants or q.products)
        if i == "opportunities":
            return not (q.plants or q.products) and q.op not in ("why", "trend", "scenario", "invest") and not has(r"\bwhich (plant|product|brand)")
        return False

    def _legacy(self, e: dict) -> Plan:
        ts = A.PLANS[e["intent"]]
        for t in ts:
            no = None if t.optional else self.a.refuse(t.tool, t.needs)
            if no:
                return Plan("refuse", G.denied(self.a, no))
        notes = [no for t in ts if t.optional and (no := self.a.refuse(t.tool, t.needs))]
        return Plan("legacy", G.Verdict("limited", "role") if notes or not self.a.full else G.OK, e=e, notes=[*self._scope_note(e["intent"] in ("ranking", "compare")), *([] if e["intent"] not in ("ranking", "compare") or "cost" in self.a.data else ["The score leaves out cost, which your role does not include."])])

    def _scope_note(self, applies=True) -> list[str]:
        return [f"Covers only the plants you are assigned: {Q._lst(list(self.names.plants.values()))}."] if applies and self.a.plants is not None else []

    def _query(self, q: Q.Query, notes: list[str] | None = None) -> Plan:
        notes, need = list(notes or []), {n for k in q.metrics for n in Q.needs_all(k)}
        if q.op == "scenario":
            need = {"logistics"} if any(c.item == "freight" for c in q.changes) else {"cost"}
            need |= {"profit"} if any(c.item in ("price", "capacity") for c in q.changes) else set()
            need |= {"cost"}
        elif q.op == "invest":
            need = {"cost", "profit", "logistics"}
        elif q.op == "overview":
            q = q.model_copy(update={"metrics": [k for k in ("output", "net_contribution", "net_margin", "unit_cost", "reject_rate", "utilisation", "on_time", "availability") if not self.a.refuse(None, Q.needs_all(k))]})
            need = {n for k in q.metrics for n in Q.needs_all(k)}
        else:
            ok = [k for k in q.metrics if not self.a.refuse(STEP[q.op][0], Q.needs_all(k))]
            if q.metrics and (not ok or ok[0] != q.metrics[0] and len(q.metrics) == 1):
                k = q.metrics[0]
                return Plan("refuse", G.denied(self.a, self.a.refuse(STEP[q.op][0], (Q.needs(k),)) or self.a.refuse(STEP[q.op][0], Q.needs_all(k))))
            gone = [k for k in q.metrics if k not in ok]
            if gone:
                notes.append(f"Left out: {Q._lst([Q._low(Q.label(k)) for k in gone])}. Your role ({self.a.role}) does not include it.")
                q, need = q.model_copy(update={"metrics": ok}), {n for k in ok for n in Q.needs_all(k)}
        no = self.a.refuse(STEP[q.op][0], tuple(sorted(need)))
        if no:
            return Plan("refuse", G.denied(self.a, no))
        if q.start and (q.start > self.last or q.end < self.first):
            return Plan("refuse", G.Verdict("unsupported", "period", f"There is no data for {q.period}.", [f"The records you may see run from {Q._day(self.first)} to {Q._day(self.last)}."]), q=q)
        if q.start and (q.start < self.first or q.end > self.last):
            notes.append(f"The data does not cover all of {q.period}. It runs from {Q._day(self.first)} to {Q._day(self.last)}.")
        if q.unknown:
            notes.append(f"I did not use these words, because nothing in the data matches them: {', '.join(q.unknown)}.")
        notes += self._scope_note()
        return Plan("query", G.Verdict("limited", "partial") if notes else G.OK, q=q, notes=notes)

    def _match(self, db, q: Q.Query) -> Q.Query | None:
        """'If Guwahati matched Malanpur on rejects': work out the size of the change from the two plants' own figures."""
        if len(q.changes) != 1 or q.changes[0].item != "rejects":
            return None                                       # cost per unit differs between plants because they make different products
        d, _ = Q.rows(db, self.f)
        x, y = (Q.value(d[d.plant_id == p], "reject_rate") for p in q.plants)
        return q.model_copy(update={"ask": None, "options": [], "unknown": [], "plants": [], "changes": [Q.Change(item="rejects", pct=round((y / x - 1) * 100, 1), plants=q.plants[:1])]}) if x and y else None

    def _about_the_data(self, low: str, q: Q.Query, named: bool) -> Plan | None:
        """Questions about what is on file rather than about performance."""
        has = lambda rx: Q.re.search(rx, low) is not None
        say = lambda h, pts=(), rows=None, col="", link=None: Plan("info", G.OK, e={"intent": "about_data"}, ask=h, info={"points": list(pts), "link": link, "table": {"columns": [col], "rows": [[r] for r in rows]} if rows else None})
        if has(r"\bdata\b.{0,30}\b(up to date|current|fresh|recent|old|cover\w*|from|until|period)\b|\bhow (old|recent|fresh|current) .{0,12}data\b|\bwhat (period|dates?) .{0,20}\bcover") and not named:
            return say(f"The records run from {Q._day(self.first)} to {Q._day(self.last)}. The newest is {(bizcal.today() - self.last).days} days old.", ["Anything that happened after that date is not in the answers."])
        if has(r"\bhow many (plants|factories|sites)\b|\blist (all |the |our )*(plants|factories|sites)\b|\bwhat plants\b") and not named:
            return say(f"{'You can see' if self.a.plants is not None else 'There are'} {len(self.names.plants)} plant{'s' if len(self.names.plants) != 1 else ''}.", rows=sorted(self.names.plants.values()), col="Plant")
        if has(r"\b(list|what|which|how many|show)\b.{0,20}\b(products|skus|brands)\b") and (has(r"\b(made|make|makes|produced?|produces|manufactured) (at|in|by)\b|\b(does|do) \w+ (make|produce)\b") or has(r"\bhow many|\blist")) and not (q.order or q.top or q.period) and not has(r"\b(cost|profit|margin|revenue|reject|sales)"):
            with SessionLocal() as db:
                R = ProductionRecord
                ids = set(db.scalars(select(R.product_id).where(R.dataset_id == self.ds_id, *([R.plant_id.in_(self.a.plants)] if self.a.plants is not None else []), *([R.plant_id.in_(q.plants)] if q.plants else [])).distinct()))
            ns = sorted(self.names.products[i] for i in ids if i in self.names.products)
            at = f" at {Q._lst([self.names.plants[i] for i in q.plants])}" if q.plants else ""
            return say(f"{len(ns)} product{'s have' if len(ns) != 1 else ' has'} production records{at}.", rows=ns, col="Product")
        if has(r"\b(orders?|proposals?|decisions?|savings?)\b.{0,25}\b(waiting|pending|need\w*|awaiting)\b|\b(waiting|pending|awaiting)\b.{0,20}\b(approval|orders?|decisions?)"):
            return say("Everything waiting for a decision is on the Approvals page.", link={"to": "/approvals", "label": "Open Approvals"})
        return None

    def _unclear(self, q: Q.Query, e: dict, low: str) -> Plan:
        if Q.re.search(r"[\u0900-\u0dff\u0600-\u06ff\u4e00-\u9fff]", low):
            return Plan("ai", G.Verdict("unsupported", "language", "Please ask in English for now.", ["Other languages work only when an AI provider is set up."]), e={"intent": "unsupported"})
        plant, prod = next((self.names.plants[i] for i in q.plants), None), next((self.names.products[i] for i in q.products), None)
        if q.unknown and Q.re.search(G.BUSINESS, low):
            return Plan("ai", G.Verdict("unsupported", "no_measure", f"There is nothing in the data about: {', '.join(q.unknown)}.", ["I can use production, quality, capacity, downtime, delivery, cost, freight and profit figures."]), e={"intent": "unsupported"}, q=q, options=A.EXAMPLES[:4])
        if plant or prod or q.group or q.start or Q.re.search(G.BUSINESS, low):
            it = plant or prod
            return Plan("ai", G.OK, e={"intent": "unknown"}, q=q, ask=f"What would you like to know{f' about {it}' if it else ''}?", options=[f"What is the reject rate{f' at {plant}' if plant else f' of {prod}' if prod else ' by plant'}?", f"Why did cost per unit change{f' at {plant}' if plant else f' for {prod}' if prod else ''}?", f"How has contribution changed over time{f' at {plant}' if plant else f' for {prod}' if prod else ''}?"])
        return Plan("ai", G.Verdict("out_of_scope", "not_business", "That is outside what I can help with.", ["I answer questions about plants, products, orders, cost, freight and profit. For example:"]), e={"intent": "unknown"}, options=A.EXAMPLES)

    # ---------------- running ----------------
    def rules(self, text: str, p: Plan, note: str | None = None, prior: list | None = None, t0: float | None = None) -> Iterator[dict]:
        """Answer without a language model."""
        t0, prior = t0 or time.perf_counter(), prior or []
        if p.kind == "legacy":
            yield from A.ask_rules(text, self.ds_id, self.info, None, note, p.e, prior, t0, self.a)
            return
        if p.kind == "query":
            yield from self.calculate(text, p, note, prior, t0)
            return
        if p.kind == "info":
            ans, e = {"headline": p.ask, "period": {"from": self.first.isoformat(), "to": self.last.isoformat()}, **p.info}, dict(p.e)
        elif p.ask and p.verdict.category == "allowed":
            ans, e = {"headline": p.ask, "suggestions": p.options, "needs_input": ["clarification"]}, {"intent": "clarify"}
        else:
            ans, e = {"headline": p.verdict.headline, "points": p.verdict.points, "link": p.verdict.link, **({"suggestions": p.options} if p.options else {})}, {"intent": p.e.get("intent", p.verdict.category)}
        if note:
            ans["missing"] = [f"AI reasoning was not used: {note}"]
        yield A.finish(text, e, ans, prior, t0, self.info, self._engine(prior, note))

    def _engine(self, prior, note, decisions=()) -> dict:
        ran = [x for x in prior if x.kind == "reasoning" and x.status == "ok"]
        return {"mode": "rules", "decisions": list(decisions), "models": sorted({x.model for x in ran}), "reasoning_agents": [x.agent for x in ran], "llm_calls": sum(x.llm_calls for x in prior), "note": note}

    def read_as(self, q: Q.Query) -> str:
        what = Q._lst([Q._low(Q.label(k)) for k in q.metrics]) if q.op not in ("scenario", "invest", "overview") else Q._lst([f"{c.item}{f' at {Q._lst([self.names.plants[i] for i in c.plants])}' if c.plants else ''} by {c.pct:+g}%" for c in q.changes]) if q.op == "scenario" else ""
        s = f"{KIND[q.op]} {what}".strip()
        s += f" by {q.group}" if q.group and q.op in ("rank", "compare", "trend") else ""
        s += f", for {Q._lst([self.names.plants[i] for i in q.plants])}" if q.plants else ""
        s += f", {Q._lst([self.names.products[i] for i in q.products])} only" if 0 < len(q.products) < len(self.names.products) else ""
        return s + (f", {q.period}" if q.period else "") + (". Used your previous question to fill the gaps." if q.followed else ".")

    def tasks(self, q: Q.Query) -> list[A.Task]:
        tool, label = STEP[q.op]
        need = tuple(sorted({n for k in q.metrics for n in Q.needs_all(k)})) if q.op not in ("scenario", "invest") else ()
        agent = {"trend": "Trend analysis", "why": "Root cause analysis", "scenario": "Scenario simulation", "invest": "Investment analysis"}.get(q.op) or (AGENT_BY_DATA[Q.needs(q.metrics[0])] if q.metrics else "Business measures")
        f = self.f
        if q.op in ("scenario", "invest"):      # downtime and rejects only size the capacity here and are not shown, so every role gets the same result
            f = an.Filters(**{**f.__dict__, "hide": tuple(c for c in f.hide if c in ("price", "freight"))})

        def run(db, e, r):
            res, info, d, a, b = Q.answer(db, q, f, self.names)
            return {"r": res, "info": info, "d": d, "a": a, "b": b}
        src = [A.REC] + (["Selling prices"] if "profit" in need or q.op in ("scenario", "invest") else []) + ([A.LANE, "Order book"] if {"logistics", "profit"} & set(need) or q.op in ("scenario", "invest") else []) + (["Scoring weights"] if "score" in q.metrics else [])
        return [A.Task("query", agent, label, run, sources=tuple(src), tool=tool, needs=need),
                A.Task("validate", "Validation", "Re-checking the numbers", lambda db, e, r: {"checks": Q.verify(db, f, q, r["query"]["r"], r["query"]["d"], r["query"]["a"], r["query"]["b"])}, ("query",), kind="check")]

    def calculate(self, text: str, p: Plan, note: str | None, prior: list, t0: float) -> Iterator[dict]:
        q, done = p.q, {}
        ts = self.tasks(q)
        yield {"type": "plan", "steps": [{"task": t.name, "label": t.label} for t in ts]}
        for ev in A.execute(ts, {}, access=self.a):
            if isinstance(ev, tuple):
                yield {"type": "step", "task": ev[1].name, "status": "running"}
            else:
                done[ev.task] = ev
                yield {"type": "step", "task": ev.task, "status": ev.status, "error": ev.error}
        bad = next((x for x in done.values() if x.status != "ok"), None)
        if bad:
            ans = {"headline": bad.error or "This could not be completed.", "failed": True}
        else:
            z = done["query"].data
            ans = Q.say(q, z["r"], self.names, z["a"], z["b"], z["d"], z["info"])
            ans["missing"] = ans["missing"] + self.gaps(q, z)
            n = int(((z["d"].date >= Q.pd.Timestamp(z["a"])) & (z["d"].date <= Q.pd.Timestamp(z["b"]))).sum())
            basis = ans["basis"]
            ans["period"] = {"from": z["a"].isoformat(), "to": z["b"].isoformat()}
            ans["checks"] = done["validate"].data["checks"]
            ans["confidence"] = {"calculated": {"level": "high", "reason": f"Added up directly from {n:,} records."}, "scenario": {"level": "medium", "reason": "The arithmetic is exact, but it assumes nothing else changes."},
                                 "estimate": {"level": "low", "reason": "It depends on demand and prices that are not in the data."}, "missing": {"level": "low", "reason": "The data does not hold enough to answer."}}[basis]
            if basis != "missing" and ans["missing"] and basis == "calculated":
                ans["confidence"] = {"level": "medium", "reason": f"Added up from {n:,} records, with the gaps listed above."}
            ans["link"] = ans.get("link") or {"rank": {"to": "/rankings", "label": "Open Compare plants"}}.get(q.op if "score" in q.metrics else "")
        if ans.get("suggestions"):                 # never offer a question this person would be refused
            with SessionLocal() as db:
                now = State("query", query=q.model_dump(mode="json"))
                ans["suggestions"] = [s for s in ans["suggestions"] if self.plan(db, s, now).kind != "refuse"]
        ans["understood"] = self.read_as(q)
        if note:
            ans["missing"] = [f"AI reasoning was not used: {note}"] + ans.get("missing", [])
        e = {"intent": q.op, "dataset_id": self.ds_id, "query": q.model_dump(mode="json", exclude={"ask", "options"}), "listed": [x["id"] for x in done["query"].data["r"]["rows"]] if not bad and done["query"].data["r"].get("by") == "plant" else []}
        yield A.finish(text, e, ans, prior + list(done.values()), t0, self.info, self._engine(prior, note, [f"Read as: {ans['understood']}"]))

    def gaps(self, q: Q.Query, z: dict) -> list[str]:
        """Incomplete columns behind the measures used."""
        out, d = [], z["d"][(z["d"].date >= Q.pd.Timestamp(z["a"])) & (z["d"].date <= Q.pd.Timestamp(z["b"]))]
        col = {"quality": "rejected_qty", "cost": "total_cost", "capacity": "capacity_available"}
        own = {"labour_unit": "labor_cost", "labour_cost": "labor_cost", "energy_unit": "energy_cost", "energy_cost": "energy_cost", "on_time": "orders_on_time", "late_orders": "orders_on_time", "downtime": "downtime_hours", "availability": "downtime_hours", "wastage": "material_wastage_pct", "lead_time": "lead_time_days", "kwh": "energy_kwh"}
        for k in q.metrics:
            c = own.get(k) or (col.get(Q.needs(k)) if k != "score" else None)
            if c and len(d) and c not in self.a.hide and (share := float(d[c].isna().mean())) > 0.05:
                out.append(f"{share * 100:.0f}% of the records have no figure for {Q._low(Q.label(k))}. They are left out, not counted as zero.")
        return out


# ---------------- conversations ----------------
def own_conversation(db, a: Access, cid: int) -> Conversation:
    c = db.scalar(select(Conversation).where(Conversation.id == cid, Conversation.owner == a.owner))
    if not c:
        raise ApiError(404, "conversation_not_found", "That conversation does not exist.")     # the same answer whether it is missing or someone else's
    return c


def next_state(st: State, p: Plan, ans: dict) -> State:
    if ans["governance"]["category"] in ("restricted", "blocked"):
        v = p.verdict
        return State(st.kind, st.legacy, st.query, st.listed, {"category": v.category, "code": v.code, "headline": v.headline, "points": v.points, "link": v.link})
    c = ans["context"]
    if c.get("query"):
        q = Q.Query(**c["query"])
        listed = c.get("listed") or st.listed
        return State("query", {}, q.model_dump(mode="json"), listed)
    i = c.get("intent")
    if ans.get("failed") or i in (None, "unknown", "unsupported", "clarify", "out_of_scope"):
        return State(st.kind, st.legacy, st.query, st.listed)
    q = {"ranking": Q.Query(op="rank", metrics=["score"], group="plant", order="best"), "compare": Q.Query(op="compare", metrics=["score"], group="plant", plants=c.get("plant_ids") or []),
         "contribution": Q.Query(op="rank", metrics=["net_contribution"], group="product", order="high"), "product_plant": Q.Query(op="compare", metrics=["unit_cost"], group="plant", products=[c["product_id"]] if c.get("product_id") else [])}.get(i)
    return State("legacy", {k: v for k, v in c.items()}, q.model_dump(mode="json") if q else None, ans.pop("_listed", []) or st.listed)


def freshness(last: date | None, data_type: str, lim: dict | None = None) -> dict | None:
    if not last:
        return None
    age, lim = max(0, (automation.today() - last).days), lim or fr.DEFAULT
    old = age > lim["stale_after"]                                   # the same limit as on every page
    return {"to": last.isoformat(), "days_old": age, "stale": old, "text": f"The newest record is from {Q._day(last)}, {age} days ago. Recent changes are not in this answer." if old else None}


# ---------------- the entry point ----------------
def ask(question: str, dataset_id: int | None, access: Access, *, conversation_id: int | None = None, context: dict | None = None, ai: bool = True, why_not: str | None = None, keep: bool = True) -> Iterator[dict]:
    """Yields {'type': 'plan'|'plan_add'|'step'|'answer'} events. `question` was already validated and counted by the route."""
    with SessionLocal() as db:
        if access.datasets is not None:
            db.info["datasets"] = access.datasets
        policy = get_policy(db)
        ds = an.resolve_dataset(db, dataset_id)
        ds_id, info = ds.id, {"name": ds.name, "data_type": ds.data_type}
        gate = Gate(db, access, ds_id, info, policy)
        conv = own_conversation(db, access, conversation_id) if conversation_id else None
        st = State(**conv.state) if conv and conv.state and conv.dataset_id == ds_id else State()
        cid = conv.id if conv else None
    s = llm.status(info["data_type"])
    on = ai and s["available"] and access.can("use_ai")
    note = why_not if why_not or on else s["reason"] if ai and s["provider"] else None
    if ai and s["available"] and not access.can("use_ai"):
        note = f"your role ({access.role}) does not include it."
    # the whole message is checked first: hiding a forbidden sentence between two good ones must not help
    whole = G.check_text(question, policy)
    parts, over = G.split(question, policy["limits"]["max_parts"], whyscore.belongs) if not (whole and whole.category == "blocked") else ([question], 0)
    answers, first = [], True
    for n, text in enumerate(parts):
        with SessionLocal() as db:
            p = Plan("refuse", whole, e={"intent": "blocked"}) if whole and whole.category == "blocked" else gate.plan(db, text, st, context if context and not conversation_id and n == 0 else None)
            if p.verdict.category in ("blocked", "restricted"):
                G.record(db, access, p.verdict, text)
        ans, final = None, p
        for ev in _run(gate, text, p, st, on, note):
            if ev["type"] == "answer":
                ans, final = ev["answer"], ev.get("plan", p)
                break
            if n:
                ev = {**ev, **({"task": f"{n}.{ev['task']}"} if "task" in ev else {}), **({"steps": [{**x, "task": f"{n}.{x['task']}"} for x in ev["steps"]]} if "steps" in ev else {})}
            yield {**ev, "type": "plan_add"} if ev["type"] == "plan" and not first else ev
            first = first and ev["type"] != "plan"
        _govern(gate, ans, final)
        if ans["context"].get("intent") in ("ranking", "compare") and ans["table"]:
            by = {v: k for k, v in gate.names.plants.items()}
            ans["_listed"] = [by[r[0]] for r in ans["table"]["rows"] if r[0] in by]
        st = next_state(st, final, ans)
        ans.pop("_listed", None)
        ans["question"] = text
        with SessionLocal() as db:            # the stored copy is the governed answer
            run = db.get(AgentRun, ans["run_id"])
            run.answer = an._clean(ans); db.commit()
        answers.append(ans)
    out = answers[0] if len(answers) == 1 else _together(answers, over)
    if over and len(answers) == 1:
        out["missing"].append("Only the first question was answered. Ask the others separately.")
    if keep:
        out["conversation_id"] = _save(access, cid, ds_id, question, out, st)
    yield {"type": "answer", "answer": an._clean(out)}


def _run(gate: Gate, text: str, p: Plan, st: State, on: bool, note: str | None) -> Iterator[dict]:
    if on and p.kind in ("legacy", "ai"):                    # a language model helps only where the rules are unsure or the question is open
        from . import orchestrator
        yield from orchestrator.run(text, gate.ds_id, gate.info, st.legacy, access=gate.a, gate=gate, plan=p, state=st)
        return
    yield from gate.rules(text, p, note)


def _govern(gate: Gate, ans: dict, p: Plan):
    v = p.verdict
    if v.category == "allowed" and (ans["missing"] or ans.get("failed")):
        v = G.Verdict("limited", "partial")
    if p.kind == "ai" and p.verdict.category in ("unsupported", "out_of_scope") and ans["intent"] not in ("unknown", "unsupported"):
        v = G.OK if not ans["missing"] else G.Verdict("limited", "partial")       # the language model found a way to answer it
    ans["governance"] = {**v.view(), "role": gate.a.role}
    ans["missing"] = list(dict.fromkeys([*p.notes, *ans["missing"]]))
    if ans["sources"]:
        with SessionLocal() as fdb:
            ans["freshness"] = freshness(gate.last, gate.info["data_type"], fr.limits(fdb))
        ans.setdefault("period", {"from": gate.first.isoformat(), "to": gate.last.isoformat()})
        ans.setdefault("basis", {"shift": "scenario", "outage": "scenario", "strategy": "estimate", "opportunities": "estimate", "allocate": "recommendation", "transport": "calculated", "product_plant": "recommendation"}.get(ans["intent"], "calculated"))


def _together(xs: list[dict], over: int) -> dict:
    done = sum(x["governance"]["category"] in ("allowed", "limited") for x in xs)
    cat = "allowed" if all(x["governance"]["category"] == "allowed" for x in xs) else "limited" if done else xs[0]["governance"]["category"]
    miss = [f"Only the first {len(xs)} questions were answered. Ask the other {over} separately."] if over else []
    return {**{k: xs[-1][k] for k in ("dataset", "engine", "context", "run_id")}, "intent": "several", "headline": f"{done} of {len(xs)} questions answered." if done < len(xs) else f"Here are the answers to your {len(xs)} questions.", "points": [], "table": None, "link": None, "missing": miss, "checks": [], "assumptions": [], "trace": [],
            "sources": sorted({s for x in xs for s in x["sources"]}), "parts": xs, "governance": {"category": cat, "label": G.LABELS[cat], "code": "several", "role": xs[0]["governance"]["role"]}}


def _save(a: Access, cid: int | None, ds_id: int, question: str, ans: dict, st: State) -> int:
    with SessionLocal() as db:
        c = own_conversation(db, a, cid) if cid else Conversation(owner=a.owner, title=question[:80], dataset_id=ds_id)
        c.state, c.dataset_id, c.updated_at = st.dump(), ds_id, datetime.now(timezone.utc)
        c.turns.append(ConversationTurn(question=question[:1000], answer=an._clean(ans)))
        db.add(c); db.commit()
        return c.id
