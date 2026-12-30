"""Remembers finished answers of the read-only pages until something they are made of changes.

* An answer is stored under the data version, today's date, the address with all its filters and what the person may see. Two people with
  different rights never share one.
* Any write to the database, through any code of this app, raises the data version, so an answer made before the change is never given after it.
  Writes to QUIET tables (logs, chats, automation runs) do not count, because no stored answer is made of them.
* The same question asked twice at the same moment is worked out once.
* After a change, the answers people used last are worked out again in the background, one at a time.
* The memory belongs to one server process. With several (WEB_CONCURRENCY above 1) it is switched off, because one could not see the other's changes.
"""
from __future__ import annotations

import functools
import inspect
import logging
import os
import re
import threading
import time
from collections import OrderedDict

from fastapi import Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import event

from ..config import get_settings
from ..database import SessionLocal, engine

log = logging.getLogger("godrej_mi.quick")
QUIET = {"audit_log", "automations", "automation_events", "automation_runs", "automation_steps", "agent_runs", "conversations", "conversation_turns", "app_sessions", "app_users", "user_credentials", "integration_runs", "capacity_locks"}
KEEP, MAX_BYTES, MAX_AGE, HOT = 600, 64_000_000, 1800, 40       # answers, their size, seconds, how many are prepared again after a change
_WRITE = re.compile(r'\s*(?:insert\s+(?:or\s+\w+\s+)?into|update|delete\s+from|replace\s+into|(?:alter|drop|create|truncate)\s+table(?:\s+if\s+(?:not\s+)?exists)?)\s+["`]?(\w+)', re.I)


class _Memory:
    def __init__(self):
        self.lock, self.version, self.size = threading.Lock(), 0, 0
        self.answers: OrderedDict = OrderedDict()
        self.busy: dict = {}
        self.hot: OrderedDict = OrderedDict()             # what people asked last, so it can be prepared again
        self.wake, self.warmer = threading.Event(), None

    def on(self) -> bool:
        return get_settings().answer_memory and int(os.environ.get("WEB_CONCURRENCY") or 1) <= 1

    def changed(self):
        with self.lock:
            self.version += 1
            self.answers.clear(); self.size = 0
        self.wake.set()

    def get(self, key):
        with self.lock:
            x = self.answers.get(key)
            if x and time.monotonic() - x[0] < MAX_AGE:
                self.answers.move_to_end(key)
                return x[1]
        return None

    def put(self, key, body: bytes):
        with self.lock:
            if key[0] != self.version:                    # the data changed while this was being worked out
                return
            old = self.answers.pop(key, None)
            self.answers[key] = (time.monotonic(), body)
            self.size += len(body) - (len(old[1]) if old else 0)
            while len(self.answers) > KEEP or self.size > MAX_BYTES:
                self.size -= len(self.answers.popitem(last=False)[1][1])


M = _Memory()


# ---------------- noticing a change ----------------
@event.listens_for(engine, "before_cursor_execute")
def _seen(conn, _cur, sql, *_):
    w = _WRITE.match(sql)
    if w and w[1].lower() not in QUIET:
        conn.info["changed_data"] = True


@event.listens_for(engine, "commit")
def _commit(conn):
    if conn.info.get("changed_data"):
        M.changed()


@event.listens_for(engine, "checkin")
def _done(_dbapi, record):          # just after the commit: whatever was read in between may still be the old data
    if record.info.pop("changed_data", None):
        M.changed()


# ---------------- using it ----------------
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
        body = JSONResponse(jsonable_encoder(fn(**call))).body
        M.put(key, body)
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
