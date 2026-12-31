"""Who may see and do what. This file is the security boundary, together with routers/common.guard.

Four layers use the same Access object, so no single mistake opens the data:
  1. the API      routers/common.guard checks every request against ROUTES; a path that is not listed is refused
  2. the query    Filters.scope limits the SQL to a person's plants
  3. the data     Filters.hide empties columns a role may not see as soon as they are loaded
  4. the tools    every calculation step declares the data it needs; assistant.execute refuses it otherwise
A language model is never asked to decide any of this.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..models import AppSession, AppUser, AuditLog, Dataset, Setting, UserCredential
from .analytics import ApiError

DATA = {"production": "Production volumes and plan", "quality": "Quality and rejects", "capacity": "Capacity", "operations": "Downtime, delivery, wastage and energy use",
        "cost": "Manufacturing cost", "logistics": "Freight and delivered cost", "profit": "Prices, revenue and contribution",
        "workforce": "Manpower cost, as group totals", "payroll": "Detailed payroll records, small groups included"}
ACTIONS = {"ask": "Ask questions", "use_ai": "Use AI reasoning (may cost money)", "view_automations": "See automations and their reports", "run_automations": "Run and change automations",
           "submit_orders": "Enter orders", "approve_orders": "Approve or reject orders", "approve_decisions": "Approve or reject savings proposals", "run_analysis": "Run and save optimisations, scenarios and backtests",
           "investigate": "Open and work on investigations", "import_data": "Upload and import data", "edit_master": "Change plants, products, prices and freight", "admin": "Users, question rules, history and settings"}
ADMIN = "Administrator"
ALL_DATA, ALL_ACTIONS = tuple(DATA), tuple(ACTIONS)
COLUMNS = {"cost": ("total_cost", "target_unit_cost", "energy_cost", "labor_cost"), "quality": ("rejected_qty",), "capacity": ("capacity_available",),
           "operations": ("scheduled_hours", "downtime_hours", "maintenance_downtime_hours", "orders_completed", "orders_on_time", "lead_time_days", "material_availability_pct", "material_wastage_pct", "energy_kwh"),
           "logistics": ("freight",), "profit": ("price",)}
DOMAINS = {"manufacturing": "Manufacturing: production, quality, capacity, downtime", "financial": "Finance: cost, contribution, margin", "logistics": "Logistics: freight and delivered cost",
           "orders": "Orders: allocation and delivery", "strategic": "Strategy: what-if, investment, network plans"}

# Every calculation a question can start: (agent, what it does, subject area, data it needs, is the plant limit applied in its SQL?)
TOOLSET = {
    "look_up_measures": ("Business measures", "Looks up, ranks and compares any measure", "manufacturing", (), True),
    "trend": ("Trend analysis", "Shows how a measure moved over time", "manufacturing", (), True),
    "explain_change": ("Root cause analysis", "Splits a change or a gap into its causes", "manufacturing", (), True),
    "what_if": ("Scenario simulation", "Recalculates a copy of the figures", "strategic", ("cost",), True),
    "investment_test": ("Investment analysis", "Works out what an investment must earn", "strategic", ("cost", "profit", "logistics"), True),
    "plant_performance": ("Plant intelligence", "Scores every plant", "manufacturing", ("production",), True),
    "explain_score": ("Score explanation", "Splits a plant's score into its measures and records", "manufacturing", ("production",), True),
    "profit_by_product_and_plant": ("Profitability intelligence", "Contribution by product and plant", "financial", ("cost", "profit"), True),
    "best_plant_for_product": ("Product intelligence", "Ranks plants for one product", "manufacturing", ("production", "quality", "cost"), False),
    "allocate_order": ("Order allocation", "Finds the lowest delivered cost for an order", "orders", ("cost", "logistics", "profit"), False),
    "savings_opportunities": ("Cost intelligence", "Lists avoidable cost", "financial", ("cost", "logistics"), False),
    "compare_strategies": ("Network strategy", "Values six network strategies", "strategic", ("cost", "logistics", "profit"), False),
    "spare_capacity": ("Capacity intelligence", "Spare capacity and what filling it is worth", "strategic", ("capacity", "profit"), False),
    "freight_across_network": ("Logistics intelligence", "Freight per product and plant", "logistics", ("logistics",), False),
    "move_production": ("Production optimisation", "Effect of moving volume between plants", "strategic", ("cost", "logistics"), False),
    "demand_forecast": ("Demand forecasting", "Forecasts sales from past sales", "strategic", ("production",), False),
    "stock_cover": ("Inventory intelligence", "Works out how long stock lasts", "manufacturing", ("production", "operations", "cost"), False),
    "supplier_comparison": ("Procurement intelligence", "Compares suppliers on delivery, rejects and price", "financial", ("cost",), False),
    "sustainability": ("Sustainability intelligence", "Energy, CO₂, water and waste per unit", "manufacturing", ("production", "operations"), True),
    "manpower": ("Manpower intelligence", "Manpower cost and productivity by state, plant and department", "financial", ("workforce",), True),
    "root_cause": ("Root cause intelligence", "Finds what lies behind downtime, late orders and rejects, and how sure that is", "manufacturing", ("production",), True),
    "material_cover": ("Material intelligence", "Compares material stock with approved orders", "manufacturing", ("production", "capacity"), True),
    "line_time": ("Production schedule", "Free hours per shift", "manufacturing", ("production", "capacity"), True),
    "promise_check": ("Production schedule", "Approved orders that no longer fit", "orders", ("production", "capacity"), True),
    "order_block": ("Order allocation", "What keeps an order from being made", "orders", ("cost", "logistics", "profit"), False),
    "verified_savings": ("Financial validation", "Savings that finance verified", "financial", ("cost", "profit"), False),
    "plant_outage": ("Risk intelligence", "Re-plans an order without a plant", "strategic", ("cost", "capacity"), False),
}
DOMAIN_OF = {"production": "manufacturing", "quality": "manufacturing", "capacity": "manufacturing", "operations": "manufacturing", "cost": "financial", "profit": "financial", "logistics": "logistics", "workforce": "financial", "payroll": "financial"}

DEFAULT_POLICY = {
    "enabled": False,                       # access control. Off until an administrator exists, so nobody is locked out
    "two_person": False,                    # the person who made a proposal may not approve it
    "domains": {k: True for k in DOMAINS},
    "tools_off": [],                        # tools nobody may use through questions
    "roles": {
        "CEO / Executive": {"all_plants": True, "data": list(ALL_DATA), "actions": ["ask", "use_ai", "view_automations", "submit_orders", "approve_orders", "approve_decisions", "run_analysis", "investigate"], "approval_limit": None, "tools_off": []},
        "Plant Manager": {"all_plants": False, "data": ["production", "quality", "capacity", "operations", "cost", "workforce"], "actions": ["ask", "investigate"], "approval_limit": 0, "tools_off": []},
        "Finance Manager": {"all_plants": True, "data": ["production", "quality", "capacity", "cost", "logistics", "profit", "workforce", "payroll"], "actions": ["ask", "use_ai", "view_automations", "approve_decisions", "run_analysis", "investigate"], "approval_limit": 5_000_000, "tools_off": []},
        "Operations Manager": {"all_plants": True, "data": ["production", "quality", "capacity", "operations", "logistics"], "actions": ["ask", "investigate"], "approval_limit": 0, "tools_off": []},
        ADMIN: {"all_plants": True, "data": list(ALL_DATA), "actions": list(ALL_ACTIONS), "approval_limit": None, "tools_off": []},
    },
    "sensitive": [                          # never answered, for any role. The data is not held here either
        {"topic": "Pay and personal details of people", "words": ["salary", "salaries", "payroll", "payslip", "pay slip", "ctc", "appraisal", "aadhaar", "pan card", "phone number", "home address", "personal details", "personal data", "medical record"]},
        {"topic": "Supplier contracts and bank details", "words": ["bank account", "account number", "supplier contract", "vendor contract", "supplier price", "ifsc"]},
    ],
    "out_of_scope": [
        {"topic": "Writing and entertainment", "words": ["poem", "essay", "joke", "story", "song", "lyrics", "recipe", "movie", "film"]},
        {"topic": "News, sport, weather and politics", "words": ["weather", "cricket", "football", "world cup", "horoscope", "election", "politics", "prime minister", "news"]},
        {"topic": "General coding and homework", "words": ["python", "javascript", "write code", "homework", "translate"]},
    ],
    "limits": {"per_minute": 20, "max_chars": 600, "max_parts": 4},
}


@dataclass(frozen=True)
class Access:
    owner: str                      # user:<id> | local. Conversations belong to an owner
    name: str
    role: str
    plants: tuple | None            # None = every plant
    data: frozenset
    actions: frozenset
    tools_off: frozenset = frozenset()
    approval_limit: float | None = None
    controlled: bool = True         # False while access control is off
    domains_off: frozenset = frozenset()
    datasets: tuple | None = None   # None = every dataset

    def refuse(self, tool: str | None, needs: tuple = ()) -> str | None:
        """Why this person may not run a calculation, or None. Called by the runner itself, whoever asked for the step."""
        if tool is None and not needs:
            return None
        _, _, domain, data, scoped = TOOLSET.get(tool, (None, None, None, (), False)) if tool else (None, None, None, (), True)
        if tool and (tool not in TOOLSET or tool in self.tools_off):
            return "An administrator has switched this analysis off."
        doms = {domain, *(DOMAIN_OF[n] for n in needs)} - {None}
        if tool in ("look_up_measures", "trend", "explain_change") and needs:
            doms = {DOMAIN_OF[n] for n in needs}
        off = doms & self.domains_off
        if off:
            return f"An administrator has switched off questions about {DOMAINS[sorted(off)[0]].split(':')[0].lower()}."
        miss = [k for k in (*data, *needs) if k not in self.data]
        if miss:
            return f"Your role ({self.role}) does not include {DATA[miss[0]].lower()}."
        if self.plants is not None and not scoped:
            return "This analysis needs figures from every plant. Your access is limited to your own plants."
        return None

    @property
    def full(self) -> bool:
        return self.plants is None and set(DATA) <= self.data

    @property
    def hide(self) -> tuple:
        return tuple(c for k, cols in COLUMNS.items() if k not in self.data for c in cols)

    def can(self, action: str) -> bool:
        return action in self.actions

    def view(self) -> dict:
        return {"name": self.name, "role": self.role, "plants": self.plants, "data": sorted(self.data), "actions": sorted(self.actions), "controlled": self.controlled, "approval_limit": self.approval_limit}


# ---------------- rules an administrator can change ----------------
def get_policy(db) -> dict:
    row = db.get(Setting, "governance")
    p = deepcopy(DEFAULT_POLICY)
    if row:
        p.update({k: v for k, v in row.value.items() if k in p})
        p["roles"][ADMIN] = deepcopy(DEFAULT_POLICY["roles"][ADMIN])       # the administrator can never be weakened, or nobody could repair the rules
    p["enabled"] = p["enabled"] or get_settings().production             # a deployed copy always needs sign-in
    return p


def _bad(msg: str):
    raise ApiError(422, "invalid_policy", msg)


def set_policy(db, new: dict, actor: str) -> dict:
    old, p, known = get_policy(db), None, set(TOOLSET)
    if get_settings().production and new.get("enabled") is False:
        _bad("Sign-in cannot be switched off on a deployed system.")
    extra = set(new) - set(DEFAULT_POLICY)
    if extra:
        _bad(f"Unknown setting: {sorted(extra)[0]}.")
    p = {**old, **deepcopy(new)}
    if not isinstance(p["enabled"], bool):
        _bad("Access control must be on or off.")
    if not isinstance(p["two_person"], bool):
        _bad("The two-person rule must be on or off.")
    if not isinstance(p["domains"], dict) or set(p["domains"]) - set(DOMAINS) or not all(isinstance(v, bool) for v in p["domains"].values()):
        _bad("Unknown subject area.")
    p["domains"] = {**{k: True for k in DOMAINS}, **p["domains"]}
    if not isinstance(p["roles"], dict) or set(p["roles"]) != set(DEFAULT_POLICY["roles"]):
        _bad("The five roles cannot be added to, removed or renamed.")
    for r, v in p["roles"].items():
        if not isinstance(v, dict) or set(v) != {"all_plants", "data", "actions", "approval_limit", "tools_off"} or not isinstance(v["all_plants"], bool):
            _bad(f"The settings for {r} are incomplete.")
        if set(v["data"]) - set(DATA) or set(v["actions"]) - set(ACTIONS) or set(v["tools_off"]) - known:
            _bad(f"{r} has an unknown data type, action or tool.")
        lim = v["approval_limit"]
        if lim is not None and (isinstance(lim, bool) or not isinstance(lim, (int, float)) or not 0 <= lim <= 1e13):
            _bad(f"The approval limit for {r} must be a positive amount or empty.")
        if r != ADMIN and "admin" in v["actions"]:
            _bad("Only the Administrator role may manage users and rules.")
    p["roles"][ADMIN] = deepcopy(DEFAULT_POLICY["roles"][ADMIN])
    if set(p["tools_off"]) - known:
        _bad("Unknown tool.")
    for k in ("sensitive", "out_of_scope"):
        if not isinstance(p[k], list) or len(p[k]) > 50:
            _bad("Too many topics.")
        for t in p[k]:
            if not isinstance(t, dict) or set(t) != {"topic", "words"} or not str(t["topic"]).strip() or not isinstance(t["words"], list) or not t["words"] or len(t["words"]) > 100 or not all(isinstance(w, str) and 2 < len(w.strip()) <= 60 for w in t["words"]):
                _bad("Every topic needs a name and at least one word of three letters or more.")
    lim = p["limits"]
    if not isinstance(lim, dict) or set(lim) != {"per_minute", "max_chars", "max_parts"} or not all(isinstance(x, int) and not isinstance(x, bool) for x in lim.values()) or not (1 <= lim["per_minute"] <= 600 and 50 <= lim["max_chars"] <= 1000 and 1 <= lim["max_parts"] <= 6):
        _bad("Limits: 1 to 600 questions a minute, 50 to 1000 characters, 1 to 6 parts.")
    if p["enabled"] and not _admins(db):
        _bad("Add an active Administrator first. Otherwise nobody could sign in.")
    row = db.get(Setting, "governance") or Setting(key="governance", value={})
    row.value = p
    db.add(row)
    db.add(AuditLog(action="question_rules_changed", detail={"changed": sorted(k for k in p if p[k] != old[k]), "enabled": p["enabled"], "before": _differs(old, p), "after": _differs(p, old)}, actor=actor))
    db.commit()
    return p


def _differs(a: dict, b: dict) -> dict:
    """What is in a and different in b. Only the roles that changed, not all five."""
    return {k: {r: x for r, x in v.items() if x != b[k].get(r)} if k == "roles" else v for k, v in a.items() if v != b[k]}


def _admins(db, but: int | None = None) -> int:
    return db.scalar(select(func.count(AppUser.id)).where(AppUser.role == ADMIN, AppUser.active.is_(True), *([AppUser.id != but] if but else []))) or 0


# ---------------- people ----------------
def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()       # the key is 256 random bits, so a slow password hash adds nothing


def user_view(u: AppUser) -> dict:
    return {"id": u.id, "name": u.name, "role": u.role, "datasets": getattr(u, "_datasets", None), "plant_ids": u.plant_ids or [], "active": u.active, "last_seen": u.last_seen.isoformat() if u.last_seen else None}


def _rights(u: AppUser) -> dict:
    return {"name": u.name, "role": u.role, "plant_ids": u.plant_ids or [], "active": u.active}


def _check_user(db, role: str, plants: list[int]):
    from ..models import Plant
    pol = get_policy(db)
    if role not in pol["roles"]:
        raise ApiError(422, "bad_role", "Unknown role.")
    if not pol["roles"][role]["all_plants"]:
        have = set(db.scalars(select(Plant.id)))
        if not plants or set(plants) - have:
            raise ApiError(422, "plants_required", f"Choose at least one plant for a {role}.")


def add_user(db, name: str, role: str, plants: list[int], actor: str) -> tuple[AppUser, str]:
    """The caller commits, also for change_user and set_datasets, so that one request is stored completely or not at all."""
    _check_user(db, role, plants)
    if db.scalar(select(AppUser).where(func.lower(AppUser.name) == name.strip().lower())):
        raise ApiError(409, "duplicate", "Someone with this name already exists.")
    key = "gmi_" + secrets.token_urlsafe(32)
    u = AppUser(name=name.strip(), role=role, plant_ids=sorted(set(plants)), key_hash=_hash(key), active=True)
    db.add(u); db.flush()
    db.add(AuditLog(action="user_added", detail={"id": u.id, "role": role, "after": _rights(u)}, actor=actor)); db.flush()
    return u, key


def change_user(db, u: AppUser, actor: str, role: str | None = None, plants: list[int] | None = None, active: bool | None = None, new_key: bool = False) -> str | None:
    r, a, p = role or u.role, u.active if active is None else active, u.plant_ids or [] if plants is None else plants
    _check_user(db, r, p)
    if get_policy(db)["enabled"] and u.role == ADMIN and u.active and (r != ADMIN or not a) and not _admins(db, u.id):
        raise ApiError(409, "last_admin", "This is the only active Administrator. Add another one first, or turn access control off.")
    old = _rights(u)
    u.role, u.active, u.plant_ids = r, a, sorted(set(p))
    key = None
    if new_key:
        key = "gmi_" + secrets.token_urlsafe(32); u.key_hash = _hash(key)
    db.add(AuditLog(action="user_changed", detail={"id": u.id, "role": r, "active": a, "new_key": new_key, "before": old, "after": _rights(u)}, actor=actor)); db.flush()
    return key


def build(policy: dict, role: str, owner: str, name: str, plants, controlled=True, datasets=None) -> Access:
    r = policy["roles"][role]
    return Access(owner, name, role, None if r["all_plants"] else tuple(sorted(plants or ())), frozenset(r["data"]), frozenset(r["actions"]), frozenset(policy["tools_off"]) | frozenset(r["tools_off"]), r["approval_limit"], controlled, frozenset(k for k, v in policy["domains"].items() if not v), None if datasets is None else tuple(datasets))


# ---------------- the first tour ----------------
TOUR_VERSION, _RANK = 1, {"not_started": 0, "in_progress": 1, "skipped": 2, "completed": 3}


def tour(db, owner: str) -> dict:
    row = db.get(Setting, f"tour:{owner}")
    return row.value if row else {"status": "not_started", "version": TOUR_VERSION, "completed_at": None, "skipped_at": None}


def set_tour(db, owner: str, status: str) -> dict:
    """One row for each person. The state only moves forward: whoever takes the tour again and leaves it early has still finished it once."""
    old, at = tour(db, owner), datetime.now(timezone.utc).isoformat(timespec="seconds")
    if _RANK[status] <= _RANK[old["status"]]:
        return old
    new = {**old, "status": status, "version": TOUR_VERSION, **({f"{status}_at": at} if status != "in_progress" else {})}
    db.merge(Setting(key=f"tour:{owner}", value=new))
    try:
        db.commit()
    except IntegrityError:                           # two windows of the same person at the same moment
        db.rollback(); return tour(db, owner)
    return new


def token_ok(token: str | None) -> bool:
    want = get_settings().admin_token
    return bool(want and token and hmac.compare_digest(token.encode(), want.encode()))


def resolve(db, key: str | None, admin_token: str | None, session: str | None = None) -> Access:
    """Work out who is asking, from the key alone. Nothing the person writes or sends about their role is used."""
    pol = get_policy(db)
    if not pol["enabled"]:
        return build(pol, ADMIN, "local", "Local user", None, controlled=False)
    if token_ok(admin_token):
        return build(pol, ADMIN, "admin-token", "Admin token", None)
    u = db.scalar(select(AppUser).where(AppUser.key_hash == _hash(key))) if key and len(key) < 200 else None
    u = u or _by_session(db, session)
    if not u or not u.active:
        raise ApiError(401, "sign_in", "Please sign in.")
    now = datetime.now(timezone.utc)
    seen = u.last_seen.replace(tzinfo=timezone.utc) if u.last_seen and u.last_seen.tzinfo is None else u.last_seen
    if not seen or now - seen > timedelta(minutes=5):
        u.last_seen = now; db.commit()
    return build(pol, u.role, f"user:{u.id}", u.name[:80], u.plant_ids, datasets=user_datasets(db).get(str(u.id)))


# ---------------- passwords and sessions ----------------
COOKIE, SESSION_HOURS, IDLE_HOURS, TRIES, LOCK_MINUTES = "gmi_session", 12, 2, 5, 15


def _utc(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d and d.tzinfo is None else d


def hash_password(p: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt$16384$8$1${salt.hex()}${hashlib.scrypt(p.encode(), salt=salt, n=16384, r=8, p=1, dklen=32).hex()}"


def password_ok(p: str, stored: str) -> bool:
    _, n, r, q, salt, want = stored.split("$")
    return hmac.compare_digest(hashlib.scrypt(p.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(q), dklen=32).hex(), want)


_DUMMY = hash_password(secrets.token_hex(8))         # checked for unknown names too, so the time taken gives nothing away


def set_password(db, u: AppUser, password: str, actor: str):
    if len(password) < 10 or len(password) > 200 or password.lower() == password.upper() or not any(c.isdigit() for c in password) or u.name.lower() in password.lower():
        raise ApiError(422, "weak_password", "Use at least 10 characters with letters and a number, and not your name.")
    c = db.get(UserCredential, u.id) or UserCredential(user_id=u.id)
    c.password_hash, c.changed_at, c.failures, c.locked_until = hash_password(password), datetime.now(timezone.utc), 0, None
    db.add(c)
    for s in db.scalars(select(AppSession).where(AppSession.user_id == u.id)):
        db.delete(s)                                 # a changed password signs out every browser
    db.add(AuditLog(action="password_set", detail={"id": u.id}, actor=actor)); db.commit()


def login(db, name: str, password: str) -> tuple[AppUser, str]:
    no = ApiError(401, "bad_login", "The name or password is wrong.")
    u = db.scalar(select(AppUser).where(func.lower(AppUser.name) == name.strip().lower()))
    c = db.get(UserCredential, u.id) if u else None
    now = datetime.now(timezone.utc)
    if c and c.locked_until and _utc(c.locked_until) > now:
        password_ok(password, _DUMMY)
        db.add(AuditLog(action="login_failed", detail={"name": u.name, "locked": True}, actor=None)); db.commit()
        raise ApiError(429, "locked", f"Too many wrong attempts. Try again in {LOCK_MINUTES} minutes.")
    good = password_ok(password, c.password_hash if c else _DUMMY)
    if not (u and c and u.active and good):
        if c:
            c.failures = (c.failures or 0) + 1
            if c.failures >= TRIES:
                c.locked_until, c.failures = now + timedelta(minutes=LOCK_MINUTES), 0
        db.add(AuditLog(action="login_failed", detail={"name": u.name if u else None, "locked": bool(c and c.locked_until and _utc(c.locked_until) > now)}, actor=None)); db.commit()      # an unknown name may be a password in the wrong field
        raise no
    c.failures, c.locked_until = 0, None
    tok = secrets.token_urlsafe(32)
    for s in db.scalars(select(AppSession).where(AppSession.expires_at < now)):
        db.delete(s)
    db.add(AppSession(user_id=u.id, token_hash=_hash(tok), created_at=now, last_seen=now, expires_at=now + timedelta(hours=SESSION_HOURS)))
    db.add(AuditLog(action="login", detail={"id": u.id}, actor=u.name)); db.commit()
    return u, tok


def _by_session(db, tok: str | None) -> AppUser | None:
    s = db.scalar(select(AppSession).where(AppSession.token_hash == _hash(tok))) if tok and len(tok) < 200 else None
    now = datetime.now(timezone.utc)
    if not s or _utc(s.expires_at) < now or now - _utc(s.last_seen) > timedelta(hours=IDLE_HOURS):
        if s:
            db.delete(s); db.commit()
        return None
    if now - _utc(s.last_seen) > timedelta(minutes=5):
        s.last_seen = now; db.commit()
    return db.get(AppUser, s.user_id)


def logout(db, tok: str | None):
    s = db.scalar(select(AppSession).where(AppSession.token_hash == _hash(tok))) if tok else None
    if s:
        u = db.get(AppUser, s.user_id)
        db.delete(s); db.add(AuditLog(action="logout", detail={"id": u.id}, actor=u.name)); db.commit()


def user_datasets(db) -> dict:
    row = db.get(Setting, "user_datasets")
    return dict(row.value) if row else {}


def set_datasets(db, u: AppUser, ids: list[int] | None, actor: str):
    """Limit a person to some datasets. None = all of them."""
    if ids is not None and (not ids or set(ids) - set(db.scalars(select(Dataset.id)))):
        raise ApiError(422, "bad_datasets", "Choose at least one existing dataset, or allow all.")
    if ids is not None and u.role == ADMIN:
        raise ApiError(422, "bad_datasets", "An Administrator always sees every dataset.")
    old = user_datasets(db)
    m = {k: v for k, v in old.items() if k != str(u.id)}
    if ids is not None:
        m[str(u.id)] = sorted(set(ids))
    row = db.get(Setting, "user_datasets") or Setting(key="user_datasets", value={})
    row.value = m
    db.add(row); db.add(AuditLog(action="user_changed", detail={"id": u.id, "datasets": ids, "before": {"datasets": old.get(str(u.id))}, "after": {"datasets": m.get(str(u.id))}}, actor=actor)); db.flush()


def first_admin(db):
    """A deployed copy starts with one administrator from the environment. Later starts change nothing."""
    s = get_settings()
    if not s.production or _admins(db):
        return
    if not (s.first_admin_name and s.first_admin_password):
        raise RuntimeError("Set FIRST_ADMIN_NAME and FIRST_ADMIN_PASSWORD for the first start of a deployed system.")
    u, _ = add_user(db, s.first_admin_name, ADMIN, [], "first start")
    set_password(db, u, s.first_admin_password, "first start")


def check_limit(a: Access, value: float | None):
    """Approval limit of a role, in rupees."""
    if a.approval_limit is not None and (value is None or value > a.approval_limit):
        raise ApiError(403, "over_limit", f"A {a.role} may approve up to ₹{a.approval_limit:,.0f}. This needs someone with a higher limit.")


def second_person(db, maker: str | None, approver: str) -> None:
    """Two-person rule: whoever made a proposal may not approve it. Without sign-in nobody can be told apart, so it needs sign-in."""
    p = get_policy(db)
    if p["enabled"] and p["two_person"] and maker and maker == approver:
        raise ApiError(403, "second_person", "You made this proposal, so someone else has to approve it.")


# ---------------- which request needs what ----------------
# (methods, path pattern, action or None, data needed, may a person with assigned plants use it?)
# The last column is True only where the whole answer is built from Filters, so the plant limit holds in the SQL itself.
_id = r"[^/]+"
BASE, SAFE = ("production",), ("GET", "HEAD", "OPTIONS")
ROUTES: list[tuple] = [(re.compile(f"^(?:{m})$"), re.compile(f"^/api/(?:{p})$"), act, dat, scoped) for m, p, act, dat, scoped in (
    ("GET", f"datasets|datasets/{_id}|settings/(?:weights|methodology|rules|severity)|fields|recommendations/config|optimizations/config|assistant/(?:status|examples)|me|master/(?:categories|products)", None, (), True),
    ("GET", f"overview|rankings|score-why|trends|plants/{_id}/analytics|compare|products/analysis|export/(?:rankings|comparison)|export/plant/{_id}", None, BASE, True),
    ("GET", f"simple|simple/why/{_id}|simple/home|simple/(?:page|tile)/{_id}", None, BASE, True),      # the same figures in plain sentences; each part is checked again inside
    ("GET", "sustainability", None, ("production", "operations"), True),
    ("PUT", "sustainability/(?:factors|mode)", "edit_master", (), False),
    ("GET", "manpower", None, ("workforce",), True),
    ("GET", "manpower/records", None, ("workforce", "payroll"), True),
    ("GET", "manpower/(?:findings|what-if)", None, ("workforce",), False),
    ("PUT", "manpower/setup", "admin", (), False),
    ("GET", f"root-cause|root-cause/(?:options|reasons)|root-cause/(?:subject|plant|records|what-if)/{_id}", None, BASE, True),      # downtime, delivery, quality, money and customers are checked again inside
    ("PUT", f"root-cause/(?:reasons|machines/{_id})", "admin", (), False),
    ("GET", "root-cause/assumptions", None, ("cost", "profit"), True),
    ("PUT", "root-cause/assumptions", "approve_decisions", ("cost", "profit"), False),
    ("GET", f"investigations(?:/{_id})?", None, BASE, True),
    ("POST|PATCH", f"investigations(?:/{_id}(?:/(?:move|cause|action|verify))?)?", "investigate", BASE, True),
    ("GET", "demand", None, ("production",), False),
    ("GET", "stock", None, ("production", "operations", "cost"), False),
    ("GET", "suppliers", None, ("cost",), False),
    ("POST", "maximise", "run_analysis", ("production", "capacity", "cost", "logistics", "profit"), False),
    ("GET", f"maximise(?:/{_id})?|investments(?:/{_id})?|investments-start", None, ("production", "capacity", "cost", "logistics", "profit"), False),
    ("POST", "investments", "run_analysis", ("cost", "profit"), False),
    ("GET", f"datasets/{_id}/versions|business-data/kinds", None, ("production",), False),
    ("GET|POST", f"business-data/.*|versions/{_id}/undo|uploads/{_id}/corrections", "import_data", (), False),
    ("GET|POST|PUT|DELETE", "integrations.*|notifications.*|system/.*", "admin", (), False),
    ("POST", "me/password", None, (), True),
    ("PUT", "me/tour", None, (), True),
    ("GET", "robustness/rankings", None, ("production", "cost"), False),
    ("GET", f"datasets/{_id}/quality", None, ("production", "quality", "capacity", "operations", "cost"), False),
    ("GET", "master/plants", None, (), True),
    ("GET", f"master/compatibility|master/plants/{_id}/profile", None, ("production", "capacity"), False),
    ("POST|PATCH|PUT", f"master/.*|products/{_id}/economics|logistics/(?:lane|assumptions|public-rates)|datasets/{_id}/order-book|destinations", "edit_master", (), False),
    ("DELETE", "logistics/lane", "edit_master", (), False),
    ("GET", "logistics", None, ("logistics", "profit"), False),
    ("GET|POST", "uploads.*", "import_data", (), False),
    ("GET", f"recommendations|recommendations/{_id}|export/recommendation/{_id}", None, ("production", "quality", "capacity", "operations", "cost"), False),
    ("GET", f"(?:scenarios|optimizations|backtests)(?:/{_id})?|export/optimization/{_id}", None, ("production", "capacity", "cost"), False),
    ("POST", "recommendations|scenarios/outage|optimizations|backtests|robustness/selection", "run_analysis", ("production", "capacity", "cost"), False),
    ("GET", f"setup|setup/{_id}|setup/{_id}/template|setup-history", None, ("production", "capacity"), False),
    ("POST|PUT|DELETE", f"setup/{_id}(?:/{_id})?|setup-rules|setup-example", "edit_master", (), False),
    ("GET", "schedule(?:/conflicts)?|materials", None, ("production", "capacity"), True),          # cut to the person's plants inside
    ("GET", f"replays(?:/{_id})?", None, ("cost", "logistics"), False),
    ("POST", "replays|replay-example", "run_analysis", ("cost", "logistics"), False),
    ("GET", "roi", None, ("cost", "profit"), False),
    ("POST", f"decisions/{_id}/verify", "approve_decisions", ("cost", "profit"), False),
    ("GET", f"what-if(?:/{_id})?", None, ("capacity", "cost", "logistics"), False),
    ("POST", f"what-if(?:/{_id}/propose)?", "run_analysis", ("capacity", "cost", "logistics"), False),
    ("GET", "allocation/options", None, (), False),
    ("GET", "calendar", None, (), True),
    ("PUT", "calendar", "edit_master", (), False),
    ("POST", "allocation/evaluate", None, ("cost", "logistics", "profit"), False),
    ("GET", f"orders|orders/{_id}|export/order/{_id}", None, ("cost", "logistics", "profit"), False),
    ("POST", "orders", "submit_orders", ("cost", "logistics", "profit"), False),
    ("POST", f"orders/{_id}/(?:approve|status)", "approve_orders", ("cost", "logistics", "profit"), False),
    ("GET", "profit/summary", None, ("cost", "profit"), True),
    ("GET", "profit/(?:opportunities|shift)|savings", None, ("cost", "profit", "logistics"), False),
    ("GET", "decisions", None, ("cost", "profit"), False),
    ("POST", "decisions", "approve_decisions", ("cost", "profit"), False),
    ("GET", f"decisions/{_id}/measure", None, ("cost", "profit"), False),
    ("POST", f"decisions/{_id}/(?:move|outcome)", "approve_decisions", ("cost", "profit"), False),
    ("GET", "automation-check", "view_automations", ("cost", "profit"), False),
    ("POST", "automation-check", "run_automations", ("cost", "profit"), False),
    ("GET", f"automations(?:/{_id})?|automation-runs(?:/{_id}(?:/export)?)?", "view_automations", ("cost", "profit"), False),
    ("GET", "approvals|approvals/count|briefing", "view_automations", ("cost", "profit", "logistics"), False),
    ("PUT|POST", f"automations/{_id}(?:/run)?|automation-runs/{_id}/cancel", "run_automations", (), False),
    ("GET", "order-inbox", "submit_orders", ("cost", "logistics"), False),
    ("POST|PUT", f"order-inbox(?:/{_id})?", "submit_orders", (), False),
    ("GET", f"assistant/runs(?:/{_id})?", "admin", (), False),
    ("GET|POST|DELETE", f"assistant/(?:ask|conversations(?:/{_id})?)", "ask", (), True),
    ("GET|POST|PUT|PATCH", r"access/.*", "admin", (), False),
    ("PUT", "settings/(?:weights|rules|severity)", "admin", (), False),
    ("POST", "admin/reset-demo", "admin", (), False),
)]
PAGES = {"/home": "simple", "/choose": "orders", "/my-plants": "simple", "/problems": "simple", "/more": "simple", "/add": "uploads", "/overview": "overview", "/rankings": "rankings", "/plants": "trends", "/products": "products/analysis", "/ask": "assistant/conversations", "/automations": "automations", "/approvals": "approvals", "/allocation": "orders", "/selection": "recommendations",
         "/optimization": "optimizations", "/profit": "profit/opportunities", "/decisions": "decisions", "/backtest": "backtests", "/robustness": "robustness/rankings", "/data": "uploads", "/master": "master/compatibility", "/logistics": "logistics", "/demand": "demand", "/sustainability": "sustainability", "/maximise": "maximise", "/investments": "investments", "/manpower": "manpower", "/root-cause": "root-cause", "/investigations": "investigations", "/schedule": "schedule", "/setup": "setup", "/evidence": "roi", "/what-if": "what-if"}


def pages(a: "Access") -> list[str]:
    """Menu entries that would work for this person, worked out from the same table that guards the requests."""
    out = []
    for page, path in PAGES.items():
        try:
            check_request(a, "GET", f"/api/{path}")
            out.append(page)
        except ApiError:
            pass
    return out


PUBLIC = ("/api/health", "/api/health/ready", "/api/auth/status", "/api/auth/login", "/api/auth/logout")


def rule_for(method: str, path: str) -> tuple | None:
    return next((r for r in ROUTES if r[0].match(method) and r[1].match(path)), None)


def check_request(a: Access, method: str, path: str):
    r = rule_for(method, path)
    if r is None:
        raise ApiError(403, "not_allowed", "This request is not on the list of permitted requests.")
    _, _, act, dat, scoped = r
    if act and not a.can(act):
        raise ApiError(403, "not_allowed", f"Your role ({a.role}) does not include this: {ACTIONS[act].lower()}.")
    miss = [k for k in dat if k not in a.data]
    if miss:
        raise ApiError(403, "not_allowed", f"Your role ({a.role}) does not include {DATA[miss[0]].lower()}.")
    if a.plants is not None and not scoped:
        raise ApiError(403, "not_allowed", "This page covers the whole network. Your access is limited to your own plants.")
    one = re.match(r"^/api/(?:plants|export/plant)/(\d+)", path)
    if a.plants is not None and one and int(one[1]) not in a.plants:
        raise ApiError(403, "not_allowed", "That plant is outside your access.")
