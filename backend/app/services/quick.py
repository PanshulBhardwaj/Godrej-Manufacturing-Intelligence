"""Remembers finished answers of the read-only pages until something they are made of changes.

* An answer is stored under the data version, today's date, the address with all its filters and what the person may see. Two people with
  different rights never share one.
* Every answer knows the tables that were read for it: the statements themselves say so. Any write, through any code of this app, throws away the
  answers made of that table, also those still being worked out. An answer made of other tables stays. Writes to QUIET tables (logs, chats, automation runs) do not count, because no stored answer is made of them.
* The same question asked twice at the same moment is worked out once.
* After a change, the answers people used last are worked out again in the background, one at a time.
* The memory belongs to one server process. With several (WEB_CONCURRENCY above 1) it is switched off, because one could not see the other's changes.
"""
from __future__ import annotations

import contextvars
import copy
import functools
import inspect
import logging
import os
import re
import sys
import threading
import time
from collections import OrderedDict

from fastapi import Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import event
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import Base, SessionLocal, engine

log = logging.getLogger("godrej_mi.quick")
QUIET = {"audit_log", "automations", "automation_events", "automation_runs", "automation_steps", "agent_runs", "conversations", "conversation_turns", "app_sessions", "app_users", "user_credentials", "integration_runs", "capacity_locks"}
KEEP, MAX_BYTES, MAX_AGE, HOT = 600, 64_000_000, 1800, 40       # answers, their size, seconds, how many are prepared again after a change
_WRITE = re.compile(r'\s*(?:insert\s+(?:or\s+\w+\s+)?into|update|delete\s+from|replace\s+into|(?:alter|drop|create|truncate)\s+table(?:\s+if\s+(?:not\s+)?exists)?)\s+["`]?(\w+)', re.I)


ALWAYS = frozenset({"settings", "datasets"})                      # rules and holidays can also reach an answer without a statement of its own
_reads: contextvars.ContextVar[set | None] = contextvars.ContextVar("reads", default=None)

_WITH = re.compile(r"\s*with\b.*\b(?:insert\s+into|update|delete\s+from)\b", re.I | re.S)


def _processes() -> int:
    """How many server processes there are, from the environment or from the command (a child process of uvicorn has the same command)."""
    said = re.search(r"--workers[ =](\d+)", " ".join(sys.argv))
    return max(int(os.environ.get("WEB_CONCURRENCY") or 1), int(said[1]) if said else 1)


@functools.lru_cache(4096)
def tables(sql: str) -> frozenset:
    """The tables a statement may read. A name that is only a column or an alias counts too: better one answer less than an old one."""
    return frozenset(re.findall(r"\w+", sql)) & frozenset(Base.metadata.tables)


def note(names) -> None:
    """What is being worked out now is also made of these tables."""
    r = _reads.get()
    if r is not None:
        r.update(names)


class _Answer:
    def __init__(self, body: bytes, version: int, reads: frozenset | None):
        self.body, self.version, self.reads = body, version, reads


class _Memory:
    def __init__(self):
        self.last: dict[str, int] = {}                    # table -> the version in which it changed last
        self.last_all = 0
        self.lock, self.version, self.size = threading.Lock(), 0, 0
        self.answers: OrderedDict = OrderedDict()
        self.busy: dict = {}
        self.shared: OrderedDict = OrderedDict()          # parts that several pages need: key -> (version, tables, result)
        self.hot: OrderedDict = OrderedDict()             # what people asked last, so it can be prepared again
        self.wake, self.warmer = threading.Event(), None
        self.fresh = time.monotonic()                     # when everything was last read anew

    def on(self) -> bool:
        return get_settings().answer_memory and _processes() <= 1

    def renew(self):
        """Another program may have written to the database, which nobody sees here. So nothing that is kept, of any kind, gets older than MAX_AGE."""
        if time.monotonic() - self.fresh > MAX_AGE:
            self.fresh = time.monotonic(); self.changed()

    def changed(self, names=None):
        """These tables changed; without names: anything may have."""
        with self.lock:
            self.version += 1
            if names is None:
                self.last_all = self.version
            else:
                self.last.update(dict.fromkeys(names, self.version))
            for k in [k for k, x in self.answers.items() if not self.unchanged(x.reads, x.version)]:
                self.size -= len(self.answers.pop(k).body)
        self.wake.set()

    def unchanged(self, reads, version: int) -> bool:
        """Is what was read in this version still what is stored?"""
        return version == self.version if reads is None else version >= self.last_all and all(self.last.get(t, 0) <= version for t in reads)

    def get(self, key):
        with self.lock:
            x = self.answers.get(key[1:])
            if x and self.unchanged(x.reads, x.version):
                self.answers.move_to_end(key[1:])
                return x.body
        return None

    def put(self, key, body: bytes, reads: frozenset | None = None):
        """key[0] is the version in which the work began."""
        with self.lock:
            if not self.unchanged(reads, key[0]):         # the data changed while this was being worked out
                return
            old = self.answers.pop(key[1:], None)
            self.answers[key[1:]] = _Answer(body, key[0], reads)
            self.size += len(body) - (len(old.body) if old else 0)
            while len(self.answers) > KEEP or self.size > MAX_BYTES:
                self.size -= len(self.answers.popitem(last=False)[1].body)


M = _Memory()


# ---------------- noticing a change ----------------
@event.listens_for(engine, "before_cursor_execute")
def _seen(conn, _cur, sql, *_):
    w = _WRITE.match(sql)
    names = {w[1].lower()} if w else tables(sql) if _WITH.match(sql) else set()
    if names - QUIET:
        conn.info.setdefault("changed_data", set()).update(names - QUIET)
    if _reads.get() is not None:
        note(tables(sql))


@event.listens_for(engine, "commit")
def _commit(conn):
    if conn.info.get("changed_data"):
        M.changed(conn.info["changed_data"])


@event.listens_for(engine, "checkin")
def _done(_dbapi, record):          # just after the commit: whatever was read in between may still be the old data
    if names := record.info.pop("changed_data", None):
        M.changed(names)


def unsaved(conn) -> set:
    """Tables this connection has written to and not yet given back."""
    return conn.info.get("changed_data") or set()


@event.listens_for(Session, "after_begin")
def _since(session, *_):
    M.renew()
    session.info.setdefault("since", M.version)          # what this session holds may be as old as this


# ---------------- using it ----------------
def shared(fn):
    """For a part that several pages need and that only reads: fn(db, *arguments). Worked out once until one of the tables it read changes. Everybody gets a copy."""
    @functools.wraps(fn)
    def run(db, *a):
        if not M.on() or unsaved(db.connection()):
            return fn(db, *a)
        from .automation import today
        k = (fn.__module__, fn.__name__, repr(a), today(), db.info.get("datasets") and tuple(db.info["datasets"]))
        with M.lock:
            mine = M.busy.setdefault(k, threading.Lock())
        try:
            with mine:
                with M.lock:
                    x = M.shared.get(k)
                    x = x if x and M.unchanged(x[1], x[0]) else None
                if x is None:
                    reads = {t for o in db.identity_map.values() if (t := getattr(o, "__tablename__", None))} | ALWAYS
                    token = _reads.set(reads)
                    try:
                        out = fn(db, *a)
                        x = (db.info["since"], frozenset(reads), out)          # only now is it known what was read
                    finally:
                        _reads.reset(token); note(reads)
                    with M.lock:
                        M.shared[k] = x
                        while len(M.shared) > 50:
                            M.shared.popitem(last=False)
                else:
                    note(x[1])
                return copy.deepcopy(x[2])
        finally:
            with M.lock:
                M.busy.pop(k, None)
    return run


def _who(a) -> tuple | None:
    return None if a is None else (a.role, a.plants, a.data, a.actions, a.datasets, a.controlled)


def remembered(fn):
    """For endpoints that only read, and whose answer depends on nothing but the stored data, the date, the arguments and the person's rights."""
    names = inspect.signature(fn).parameters

    @functools.wraps(fn)
    def run(**kw):
        db, req = kw["db"], kw.get("request")
        if not M.on():
            return fn(**kw)
        who = db.info.get("access")
        return Response(_answer(fn, {k: v for k, v in kw.items() if k not in ("db", "request")}, who, db, req), media_type="application/json")
    assert "db" in names
    return run


class _Asked:
    """Stands in for the request when an answer is prepared in the background: endpoints only ask it for the person's rights."""
    def __init__(self, access):
        self.state = type("S", (), {"access": access})()


def _answer(fn, args: dict, who, db, req, hot: bool = True) -> bytes:
    from .automation import today
    ask = (f"{fn.__module__}.{fn.__name__}", repr(sorted(args.items(), key=lambda x: x[0])), _who(who))
    M.renew()
    while True:
        key = (M.version, today(), *ask)
        if hot:
            with M.lock:
                M.hot[ask] = (fn, args, who); M.hot.move_to_end(ask)
                while len(M.hot) > HOT:
                    M.hot.popitem(last=False)
        body = M.get(key)
        if body is not None:
            return body
        with M.lock:
            other = M.busy.get(key)
            if other is None:
                mine = M.busy[key] = threading.Event()
        if other is None:
            break
        other.wait(60)                    # somebody is working on exactly this; if that failed, the next round tries itself
    try:
        call = {**args, "db": db, **({"request": req or _Asked(who)} if "request" in inspect.signature(fn).parameters else {})}
        reads = {t for o in db.identity_map.values() if (t := getattr(o, "__tablename__", None))} if db is not None else set()      # what this session already holds is not read again
        token = _reads.set(reads)
        try:
            body = JSONResponse(jsonable_encoder(fn(**call))).body
        finally:
            _reads.reset(token)
        M.put(key, body, frozenset(reads) | ALWAYS)
        return body
    finally:
        with M.lock:
            M.busy.pop(key, None)
        mine.set()


# ---------------- preparing answers in advance ----------------
def _prepare(fn, args, who):
    with SessionLocal() as db:
        db.info["access"] = who
        if who is not None and who.datasets is not None:
            db.info["datasets"] = who.datasets
        try:
            _answer(inspect.unwrap(fn), args, who, db, None, hot=False)        # the plain function: the wrapped one would wait for itself
        except Exception as e:  # noqa: BLE001 - a page that has no answer says so when it is opened
            log.debug("Not prepared: %s (%s)", fn.__name__, e)


def _loop(first):
    try:
        for x in first():
            _prepare(*x)
    except Exception:  # noqa: BLE001 - only a head start is lost
        log.exception("Preparing the first answers stopped")
    while True:
        M.wake.wait()
        M.wake.clear()
        while M.wake.wait(1.5):           # wait until the writing stops
            M.wake.clear()
        with M.lock:
            todo, v = list(reversed(M.hot.values())), M.version
        for x in todo:
            if M.version != v:
                break
            _prepare(*x)


def start(first):
    """`first` gives the answers to prepare when the app starts."""
    if M.on() and not (M.warmer and M.warmer.is_alive()):
        M.warmer = threading.Thread(target=_loop, args=(first,), name="answers", daemon=True)
        M.warmer.start()
