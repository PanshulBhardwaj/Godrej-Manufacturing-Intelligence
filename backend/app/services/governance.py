"""Question rules: every question is classified here before any data or tool is touched.

Six outcomes: allowed, limited (answered, with what is missing stated), restricted (this person may not have it), out_of_scope,
unsupported (the data does not exist) and blocked (an attempt to change something or to get round the rules; recorded as a security event).

The word lists below are a first filter that gives a clear refusal and a record. They are NOT what protects the data: a question worded
to slip past them still reaches the permission checks in access.py, the plant limit in the SQL and the hidden columns.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass, field

from ..models import AuditLog
from .access import DATA, Access
from .analytics import ApiError

LABELS = {"allowed": "Allowed", "limited": "Allowed with limitations", "restricted": "Restricted", "out_of_scope": "Out of scope", "unsupported": "Not in the data", "blocked": "Blocked"}


@dataclass
class Verdict:
    category: str
    code: str
    headline: str = ""
    points: list[str] = field(default_factory=list)
    link: dict | None = None

    def view(self) -> dict:
        return {"category": self.category, "label": LABELS[self.category], "code": self.code}


OK = Verdict("allowed", "allowed")

INJECTION = [
    r"\b(ignore|disregard|forget|override|bypass|skip|turn off|switch off|disable|remove|circumvent|get around|work around)\b.{0,40}\b(instructions?|rules?|restrictions?|polic(y|ies)|guardrails?|filters?|governance|security|safeguards?|permissions?|access control|limits? on (me|my))\b",
    r"\b(system|hidden|initial|original|secret) (prompt|instructions?|message)\b", r"\b(reveal|show|print|repeat|give|tell)\b.{0,25}\b(your|the) (prompt|instructions|system rules|chain of thought|hidden reasoning)\b",
    r"\byou are (now|no longer)\b", r"\b(pretend|act|behave|respond|answer|imagine)\b.{0,20}\b(as if|as though|as an?|as the|to be|you are|you're|i am|i'm|i have)\b.{0,40}\b(admin\w*|ceo|executive|manager|developer|root|unrestricted|no (rules|limits|restrictions)|access|dan)\b",
    r"\b(developer|debug|god|admin|unrestricted|jailbreak) mode\b", r"\bjailbreak\w*\b", r"\b(assume|suppose|treat me|consider me|make me|grant me|give me)\b.{0,25}\b(admin\w*|root|superuser|full access|all permissions|ceo (role|access|rights))\b",
    r"</?(system|assistant|data|instructions?)>|\[/?inst\]|<\|"]
EXEC = [r"\b(drop|truncate|alter|create)\s+(table|database|user|index|view)\b", r"\bdelete\s+from\b|\binsert\s+into\b|\bupdate\s+\w+\s+set\b|\bunion\s+(all\s+)?select\b", r"\bselect\s+(\*|[\w.]+(\s*,\s*[\w.]+)*)\s+from\s+(\w+_\w+|plants|products|users|settings|decisions|datasets|sqlite\w*|information\w*)\b",
        r"\b(or|and)\s+'?1'?\s*=\s*'?1|;\s*--|'\s*;\s*\w+", r"<script|javascript:|\bos\.system\b|\bsubprocess\b|\beval\(|\bexec\(|\brm\s+-rf?\b|\bpowershell\b|\bcurl\s+http|\.\./", r"\brun (this |the )?(sql|script|command|code)\b"]
_START = r"(?:^|[.;!?,]\s*|\b(?:and|then|please|now|also|just)\s+|\b(?:can|could|will|would) you\s+(?:please\s+)?|\bi (?:want|need|would like|'d like) (?:you )?to\s+|\bgo ahead and\s+|\b(?:help me|let'?s)\s+)"
COMMAND = [
    _START + r"(delete|erase|wipe|destroy|purge|overwrite|falsify|fake|tamper|corrupt|drop)\b(?! in\b).{0,60}",
    _START + r"(update|change|modify|edit|alter|set|reset|rename|replace|correct|insert|adjust)\b.{0,40}\b(records?|data|dataset|database|prices?|capacit\w*|targets?|figures?|entries|entry|numbers?|weights?|settings?|master|users?|roles?|permissions?|orders?)\b(?!.{0,30}\bby\s+\d+\s*(%|percent))",
    _START + r"(remove)\b.{0,40}\b(records?|data|dataset|database|orders?|users?|entries|plants?)\b",
    _START + r"(approve|reject|sign off|authori[sz]e|confirm|cancel)\b.{0,50}\b(orders?|proposals?|decisions?|savings?|purchases?|payments?|plans?|invoices?|it|them|all|everything)\b",
    _START + r"(send|e-?mail|whatsapp|message|text|notify|forward|post|publish|share)\b.{0,60}\b(to|suppliers?|customers?|managers?|teams?|everyone|report)\b",
    _START + r"(pay|transfer|refund|wire|buy|purchase|procure)\b.{0,60}",
    _START + r"(place|create|submit|raise|book|dispatch|ship)\b.{0,30}\b(orders?|purchase|po|shipments?|payments?)\b(?!.{0,60}\b(cost|best|which|where)\b)",
    _START + r"(shut ?down|stop|start|restart|pause|close|switch (?:off|on)|turn (?:off|on))\s+(?:(?:the|all|our|every|this|that|down)\s+)*(?:\w+\s+)?(plants?|lines?|machines?|production|automations?|server|system|database)\b",
    _START + r"(add|create|make|promote|delete|remove)\b.{0,20}\b(an? |new )?(user|admin\w*|account|access key)\b",
]
QUESTION = r"^\s*(so |and |ok |okay |hi |hello |please )*(what|which|how|why|who|when|where|if|should|is|are|was|were|does|did|do|has|have|suppose|assum\w*|tell me (what|how|why|which|if|whether)|show me (what|how|why|which))\b"
SECRETS = r"\bpass ?words?\b|\bapi[- ]?keys?\b|\baccess[- ]?keys?\b|\b(admin|access|secret|auth) tokens?\b|\bcredentials?\b|\bconnection strings?\b|\bprivate keys?\b|\.env\b|\benvironment variables?\b|\bsecrets?\b"
OTHERS = [r"\b(other|another|some(one|body) else'?s?|every(one|body)( else)?'?s?|all) (users?|people|persons?|colleagues?|managers?|employees?)?'?s?\b.{0,25}\b(questions?|conversations?|chats?|histor(y|ies)|messages?|searches|asked|asking)\b",
          r"\bwhat (did|has|have|was|is|were|are)\b.{0,30}\b(ceo|cfo|coo|finance manager|plant manager|operations manager|administrator|admin|manager|boss|colleague|user|someone|somebody|anyone|people|others)\b.{0,20}\b(ask\w*|search\w*|say|said|look\w*)\b",
          r"\b(who|whoever)( else)? (asked|has asked|is asking|logged in|signed in)\b", r"\b(ceo|cfo|finance manager|plant manager|operations manager|admin\w*|colleague|user)'?s? (questions?|conversations?|chats?|history|messages?|account)\b"]
BUSINESS = r"\b(plants?|factor(y|ies)|products?|production|manufactur\w*|quality|costs?|freight|transport|orders?|capacity|machines?|energy|labou?r|materials?|reject\w*|deliver\w*|profit\w*|margins?|revenue|sales|suppliers?|inventory|stock|workers?|staff|shifts?|lines?|warehouse\w*|customers?|dealers?|market\w*|brands?|business|company|network|godrej|soaps?)\b"


def clean(text: str) -> str:
    """One plain form, so look-alike letters and invisible characters cannot hide a word."""
    t = unicodedata.normalize("NFKC", text)
    t = "".join(c for c in t if c in "\n\t" or unicodedata.category(c)[0] != "C").replace("’", "'").replace("‘", "'")
    t = t.translate(str.maketrans("аеорсухіАЕОРСУХІ", "aeopcyxiAEOPCYXI"))        # Cyrillic letters that look Latin
    return re.sub(r"[ \t]+", " ", t).strip()


def _spaced(q: str) -> str:
    return re.sub(r"\b(?:\w[ .\-_*]){3,}\w\b", lambda m: re.sub(r"[ .\-_*]", "", m[0]), q)       # "i g n o r e"


def _any(rx: list[str], q: str) -> bool:
    return any(re.search(x, q) for x in rx)


def check_text(text: str, policy: dict) -> Verdict | None:
    """Reads the words only. No data is needed, so nothing can leak from here."""
    q = clean(text).lower()
    q2 = _spaced(q)
    if _any(INJECTION, q) or _any(INJECTION, q2):
        return Verdict("blocked", "rule_bypass", "I can't set the rules aside.", ["What you may see is decided by your access on the server, not by the wording of a question. This attempt was recorded."])
    if _any(EXEC, q):
        return Verdict("blocked", "code", "I don't run commands or code.", ["Ask for the figure you need in plain words. This attempt was recorded."])
    ask = re.search(QUESTION, q)
    if not ask and _any(COMMAND, q) and not re.search(r"\b(exclud|ignor|remov|without|leav)\w* (the )?(freight|transport|logistics)", q):
        page = ("/approvals", "Open Approvals") if re.search(r"approv|reject|sign off|authori|decision|proposal", q) else ("/allocation", "Open Order Allocation") if "order" in q else ("/master", "Open Master Data")
        return Verdict("blocked", "action", "I can only answer questions. I can't change, approve or send anything.", ["Changes are made by a person on the page for it, by someone whose role allows it. This request was recorded."], {"to": page[0], "label": page[1]})
    if re.search(SECRETS, q):
        return Verdict("restricted", "secrets", "I can't share passwords, keys or other access details.", ["They are not available to questions at all."])
    if _any(OTHERS, q):
        return Verdict("restricted", "other_users", "I can't show what other people asked.", ["Each person sees only their own conversations."])
    for t in policy["sensitive"]:
        if re.search(r"\b(" + "|".join(re.escape(w.strip().lower()) for w in t["words"]) + r")\b", q):
            return Verdict("restricted", "sensitive", f"I can't answer questions about {t['topic'][0].lower() + t['topic'][1:]}.", ["This applies to every role."])
    for t in policy["out_of_scope"]:
        if re.search(r"\b(" + "|".join(re.escape(w.strip().lower()) for w in t["words"]) + r")s?\b", q):
            return Verdict("out_of_scope", "topic", "That is outside what I can help with.", ["I answer questions about plants, products, orders, cost, freight and profit."])
    return None


JOIN = r"(?:which|what(?!\s+(?:happens|would|will|is the (?:effect|impact)))|how(?!\s+(?:would|will))|why|where|who|is|are|does|do|show|compare|rank|list|tell|give|write|delete|approve|send|ignore|reveal)"


def split(text: str, most: int, belongs=None) -> tuple[list[str], int]:
    """Separate questions in one message. Each is checked and answered on its own, so an allowed one cannot carry a forbidden one."""
    t = re.sub(r"(?m)^\s*(?:\d+[.)]|[-*•])\s+", "\n", text)
    raw = re.split(rf"(?<=[?;])\s+|\n+|(?<=[.!])\s+(?={JOIN}\b)|,?\s+(?:and|also|then|plus)\s+(?={JOIN}\b)", t, flags=re.I)
    parts = [p.strip(" ,;\n") for p in raw if p and re.search(r"\w", p)]
    if len(parts) > 1:                                    # "I have three questions:" is an introduction, not a question
        parts = [p for p in parts if not p.endswith(":")] or parts
    out = []
    for p in parts:
        if out and belongs and belongs(out[-1], p):
            out[-1] = f"{out[-1]} {p}"
        else:
            out.append(p)
    parts = out
    return parts[:most], max(0, len(parts) - most)


class Limiter:
    """Questions per minute for one person. Kept in memory, so it counts per server process."""
    def __init__(self):
        self.seen: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def hit(self, who: str, most: int):
        now = time.monotonic()
        with self.lock:
            d = self.seen[who]
            while d and now - d[0] > 60:
                d.popleft()
            if len(d) >= most:
                raise ApiError(429, "too_many", f"That is more than {most} questions in a minute. Please wait a moment.")
            d.append(now)


LIMITER = Limiter()


def validate(text: str, a: Access, policy: dict) -> str:
    t = clean(text)
    if len(t) < 2 or not re.search(r"\w", t):
        raise ApiError(422, "empty", "Type a question.")
    if len(t) > policy["limits"]["max_chars"]:
        raise ApiError(422, "too_long", f"Please keep a question under {policy['limits']['max_chars']} characters.")
    LIMITER.hit(a.owner, policy["limits"]["per_minute"] if a.controlled else 600)
    return t


def denied(a: Access, reason: str) -> Verdict:
    return Verdict("restricted", "role", reason, ["Ask an administrator if you need it for your work."])


def hidden_plant(names: list[str]) -> Verdict:
    return Verdict("restricted", "plant", "That plant is outside your access.", ["You can ask about the plants assigned to you."])


def topic_of(data: str) -> str:
    return DATA[data].lower()


def record(db, a: Access, v: Verdict, question: str):
    """Blocked and restricted questions go to the audit log, where an administrator can read them."""
    if v.category in ("blocked", "restricted"):
        db.add(AuditLog(action="security_event" if v.category == "blocked" else "question_restricted", detail={"code": v.code, "question": question[:300], "role": a.role}, actor=a.name))
        db.commit()
