"""Automation engine: decides WHEN a workflow runs, runs it once, and records what really happened.

What a workflow does lives in workflows.py. Steps run on the same runner as the Ask agents (assistant.execute), so there is one
execution engine, not two. Everything the engine must remember is in the database:

* events are stored before they are handled, and handled once;
* a schedule slot, an event or a click has a unique key, so it can start only one run, even with several server processes;
* each finished step is saved. If the app stops half way, the run continues after the last saved step;
* a workflow never overlaps with itself (order processing takes one order at a time for the same reason: they compete for capacity).
"""
from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time as clock, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, aliased

from ..database import SessionLocal
from ..models import AuditLog, Automation, AutomationEvent, AutomationRun, AutomationStep, Dataset
from . import analytics as an
from . import backup
from . import bizcal
from . import assistant as A
from .analytics import ApiError

log = logging.getLogger("godrej_mi.automation")
POLL_SECONDS, STALE_SECONDS, MAX_RESUMES, WORKERS = 5.0, 45, 3, 2
FINISHED = ("succeeded", "partial", "failed", "cancelled")


@dataclass
class Ctx:
    """What a step may use. `out` holds the results of the steps it waits for."""
    db: Session
    run_id: int
    dataset_id: int | None
    config: dict
    input: dict
    out: dict = field(default_factory=dict)


@dataclass
class Step:
    key: str
    label: str
    actor: str                       # who does the work, in words a manager understands
    fn: Callable[[Ctx], dict]        # returns {"summary": "...", ...}; must be JSON
    deps: tuple = ()
    after: tuple = ()
    kind: str = "calculation"        # calculation | check | action | reasoning
    optional: bool = False           # the run still counts as finished without it
    timeout: float = 120.0
    attempts: int = 3


@dataclass
class Option:
    """One setting a user may change. The same definition validates the API and draws the form."""
    key: str
    label: str
    default: Any
    help: str = ""
    kind: str = "number"             # number | choice | flag
    lo: float | None = None
    hi: float | None = None
    choices: tuple = ()              # (value, label)


@dataclass
class Workflow:
    key: str
    name: str
    purpose: str
    description: str
    steps: list[Step]
    schedule: dict
    events: dict                     # event type -> words for the screen
    options: list[Option]
    reads: list[str]
    produces: list[str]
    approval: str                    # what a person still has to approve
    on_failure: str
    manual: bool = True              # can be started without an input
    scheduled: bool = True
    listed: bool = True              # shown as an automation of its own
    needs: tuple = ()                # data a person must be allowed to see to open its reports

    def defaults(self) -> dict:
        return {o.key: o.default for o in self.options}


def workflows() -> dict[str, Workflow]:
    from .workflows import WORKFLOWS       # imported late: workflows.py uses this module's classes
    return WORKFLOWS


# ---------------- time ----------------
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def utc(d: datetime | None) -> datetime | None:
    """SQLite returns times without a zone; everything stored here is UTC."""
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


zone = bizcal.zone


def next_slot(s: dict | None, after: datetime) -> datetime | None:
    """First planned time strictly after `after`."""
    if not s or s.get("frequency", "off") == "off":
        return None
    z = zone()
    t, day = clock.fromisoformat(s["time"]), after.astimezone(z).date()
    for i in range(0, 63):
        d = day + timedelta(days=i)
        if s["frequency"] == "weekly" and d.weekday() != s.get("weekday", 0):
            continue
        if s["frequency"] == "monthly" and d.day != s.get("day", 1):
            continue
        at = datetime.combine(d, t, z).astimezone(timezone.utc)
        if at > after:
            return at
    return None


def check_schedule(s: dict) -> dict:
    f = s.get("frequency")
    if f not in ("off", "daily", "weekly", "monthly"):
        raise ApiError(422, "bad_schedule", "Choose off, daily, weekly or monthly.")
    try:
        t = clock.fromisoformat(str(s.get("time") or "06:00")).strftime("%H:%M")
        wd, dm = int(s.get("weekday") or 0), int(s.get("day") or 1)
    except ValueError:
        raise ApiError(422, "bad_schedule", "Give the time as HH:MM.") from None
    if not (0 <= wd <= 6 and 1 <= dm <= 28):
        raise ApiError(422, "bad_schedule", "Choose a weekday, or a day of the month from 1 to 28.")
    return {"frequency": f, "time": t, "weekday": wd, "day": dm}


def check_config(wf: Workflow, cfg: dict) -> dict:
    known, out = {o.key: o for o in wf.options}, {}
    for k, v in cfg.items():
        o = known.get(k)
        if not o:
            raise ApiError(422, "bad_setting", f"'{k}' is not a setting of {wf.name}.")
        if o.kind == "flag" and not isinstance(v, bool):
            raise ApiError(422, "bad_setting", f"{o.label}: choose on or off.")
        if o.kind == "choice" and v not in [c[0] for c in o.choices]:
            raise ApiError(422, "bad_setting", f"{o.label}: choose one of the options.")
        if o.kind == "number" and (isinstance(v, bool) or not isinstance(v, (int, float)) or not o.lo <= v <= o.hi):
            raise ApiError(422, "bad_setting", f"{o.label} must be between {o.lo:g} and {o.hi:g}.")
        out[k] = v
    return out


# ---------------- setup and requests ----------------
def sync(db: Session, now: datetime | None = None) -> None:
    """Make sure every workflow has a settings row. Existing settings are never changed."""
    known = set(db.scalars(select(Automation.key)))
    for wf in workflows().values():
        if wf.key not in known:
            db.add(Automation(key=wf.key, enabled=True, schedule=wf.schedule, on_events=True, config={}, next_run_at=next_slot(wf.schedule, now or now_utc()) if wf.scheduled else None))
            try:
                db.commit()
            except IntegrityError:           # another process did it first
                db.rollback()


def emit(db: Session, type_: str, dedupe: str, dataset_id: int | None, payload: dict | None, actor: str | None) -> bool:
    """Record that something happened. False if this exact event was already recorded."""
    try:
        with db.begin_nested():
            db.add(AutomationEvent(type=type_, dedupe_key=dedupe[:160], dataset_id=dataset_id, payload=payload, actor=actor))
    except IntegrityError:
        return False
    return True


def changed(db: Session, what: str, actor: str) -> None:
    """Prices, freight or capacity changed. Reports that use them run again, and orders that could not be made before are tried again."""
    from ..models import OrderInbox
    ds = an.resolve_dataset(db, None)
    emit(db, f"{what}.changed", f"{what}:{uuid.uuid4().hex}", ds.id, {}, actor)
    if what in ("capacity", "freight"):
        for o in db.scalars(select(OrderInbox).where(OrderInbox.status == "cannot_fulfil", OrderInbox.order_id.is_(None)).limit(50)):
            o.status, o.issues = "received", []
            emit(db, "order.received", f"order:{o.id}:{uuid.uuid4().hex[:8]}", o.dataset_id, {"inbox_id": o.id}, actor)
    db.commit(); ENGINE.wake.set()


def ask_analysis(db: Session, kind: str, id_: int, dataset_id: int | None, question: str, actor: str) -> None:
    emit(db, "analysis.requested", f"analysis:{kind}:{id_}:{uuid.uuid4().hex[:12]}", dataset_id, {"kind": kind, "id": id_, "question": question[:1000]}, actor)


def enqueue(db: Session, key: str, trigger: str, note: str, dedupe: str, dataset_id: int | None, input_: dict | None = None, actor: str | None = None) -> AutomationRun | None:
    """Queue one run, or return None if this trigger already has one."""
    wf, a = workflows()[key], db.get(Automation, key)
    r = AutomationRun(automation=key, trigger=trigger, trigger_note=note[:300], dedupe_key=dedupe[:160], dataset_id=dataset_id, input=input_ or {}, config={**wf.defaults(), **(a.config or {})}, created_by=actor, queued_at=now_utc())
    for i, st in enumerate(wf.steps):
        r.steps.append(AutomationStep(seq=i, key=st.key, label=st.label, actor=st.actor, kind=st.kind, depends_on=[*st.deps, *st.after]))
    try:
        with db.begin_nested():
            db.add(r)
    except IntegrityError:
        return None
    return r


def cancel(db: Session, rid: int, actor: str) -> AutomationRun:
    """Stop a run. A waiting run never starts. A working run stops before its next step; what a step already saved stays."""
    r = db.get(AutomationRun, rid)
    if not r:
        raise ApiError(404, "not_found", "That run does not exist.")
    if r.automation == "proposal_analysis":
        raise ApiError(409, "cannot_cancel", "A further analysis cannot be stopped, because its proposal is waiting for the answer.")
    v = {"status": "cancelled", "finished_at": now_utc(), "worker": None, "error": f"Stopped by {actor if actor not in ('anonymous', 'admin') else 'a user'}."}
    if db.execute(update(AutomationRun).where(AutomationRun.id == rid, AutomationRun.status.in_(("queued", "running"))).values(**v)).rowcount != 1:
        db.rollback(); raise ApiError(409, "already_finished", "This run has already finished.")
    db.execute(update(AutomationStep).where(AutomationStep.run_id == rid, AutomationStep.status.in_(("waiting", "running"))).values(status="skipped", error="Not done, because the run was stopped."))
    if r.automation == "order_processing":        # the order stays in the inbox and can be sent again
        from ..models import OrderInbox
        db.execute(update(OrderInbox).where(OrderInbox.id == (r.input or {}).get("inbox_id"), OrderInbox.order_id.is_(None)).values(status="needs_information", issues=["Planning was stopped before it finished. Send the order again when you are ready."]))
    db.add(AuditLog(action="automation_cancelled", detail={"automation": r.automation, "run_id": rid}, actor=actor)); db.commit()
    db.refresh(r)
    return r


def run_now(db: Session, key: str, dataset_id: int | None, input_: dict | None, actor: str) -> tuple[AutomationRun, bool]:
    """A person pressed Run. A second press while the first is still working returns the first run."""
    wf = workflows().get(key)
    if not wf:
        raise ApiError(404, "not_found", "That automation does not exist.")
    if not wf.manual and not input_:
        raise ApiError(422, "input_needed", "Submit an order to start this automation.")
    ds = an.resolve_dataset(db, dataset_id)
    for r in db.scalars(select(AutomationRun).where(AutomationRun.automation == key, AutomationRun.dataset_id == ds.id, AutomationRun.status.in_(("queued", "running")))):
        if (r.input or {}) == (input_ or {}):
            return r, True
    r = enqueue(db, key, "manual", "Started by a user", f"manual:{uuid.uuid4().hex}", ds.id, input_, actor)
    db.add(AuditLog(action="automation_run", detail={"automation": key, "run_id": r.id, "dataset_id": ds.id}, actor=actor))
    db.commit()
    ENGINE.wake.set()
    return r, False


# ---------------- engine ----------------
class Engine:
    def __init__(self):
        self.id, self.wake, self.stop_flag = f"w-{uuid.uuid4().hex[:12]}", threading.Event(), threading.Event()
        self.active: set[int] = set()
        self.lock, self.thread, self.pool = threading.Lock(), None, None

    # --- lifecycle ---
    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_flag.clear()
        self.pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="automation")
        self.thread = threading.Thread(target=self._loop, name="automation-scheduler", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag.set(); self.wake.set()
        if self.thread:
            self.thread.join(timeout=5)
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)

    def alive(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def _loop(self):
        while not self.stop_flag.is_set():
            try:
                self.tick()
                backup.daily()
            except Exception:  # noqa: BLE001 - the scheduler must survive any single problem
                log.exception("Automation scheduler problem; it will try again")
            self.wake.wait(POLL_SECONDS)
            self.wake.clear()

    def tick(self, now: datetime | None = None, inline: bool = False) -> list[int]:
        """One round of work. `inline` runs everything in the calling thread (used by tests)."""
        now = now or now_utc()
        with SessionLocal() as db:
            self._heartbeat(db, now)
            self._recover(db, now)
            self._events(db)
            self._schedules(db, now)
        started = []
        while True:
            with self.lock:
                if not inline and len(self.active) >= WORKERS:
                    break
                rid = self._claim(now)
                if rid is None:
                    break
                self.active.add(rid)
            started.append(rid)
            if inline:
                self._work(rid)
            else:
                self.pool.submit(self._work, rid)
        return started

    # --- parts of a tick ---
    def _heartbeat(self, db, now):
        ids = list(self.active)
        if ids:
            db.execute(update(AutomationRun).where(AutomationRun.id.in_(ids), AutomationRun.worker == self.id).values(heartbeat_at=now)); db.commit()

    def _recover(self, db, now):
        """Runs whose worker has gone quiet (the app was closed or crashed) go back in the queue, keeping their finished steps."""
        old = now - timedelta(seconds=STALE_SECONDS)
        for r in db.scalars(select(AutomationRun).where(AutomationRun.status == "running", AutomationRun.heartbeat_at < old)):
            if r.id in self.active:
                continue
            again = r.resumes < MAX_RESUMES
            v = {"status": "queued", "resumes": r.resumes + 1, "worker": None} if again else {"status": "failed", "finished_at": now, "error": "The app stopped during this run several times, so it was given up."}
            db.execute(update(AutomationRun).where(AutomationRun.id == r.id, AutomationRun.status == "running", AutomationRun.worker == r.worker).values(**v))
            db.commit()
            log.warning("Automation run %s was interrupted; %s", r.id, "continuing it" if again else "giving up")

    def _events(self, db):
        paused = {t for wf in workflows().values() if not wf.manual and (a := db.get(Automation, wf.key)) and not (a.enabled and a.on_events) for t in wf.events}
        some = lambda *w: list(db.scalars(select(AutomationEvent).where(AutomationEvent.processed_at.is_(None), *w).order_by(AutomationEvent.id).limit(500)))
        for ev in some(AutomationEvent.type.not_in(paused)) + some(AutomationEvent.type.in_(paused)):          # those that have to wait never hold up the others
            keep = False
            for wf in workflows().values():
                a = db.get(Automation, wf.key)
                if ev.type not in wf.events or a is None:
                    continue
                if not (a.enabled and a.on_events):
                    keep = keep or not wf.manual          # an order is not lost while its automation is paused: it waits
                elif not self._waiting(db, wf, ev.dataset_id):
                    enqueue(db, wf.key, "event", wf.events[ev.type], f"event:{ev.id}:{wf.key}", ev.dataset_id, ev.payload if not wf.manual else {}, ev.actor)
            if keep:
                db.commit()
                continue
            ev.processed_at = now_utc()
            db.commit()

    def _schedules(self, db, now):
        for a in db.scalars(select(Automation).where(Automation.enabled.is_(True), Automation.next_run_at <= now)):
            wf, slot = workflows().get(a.key), utc(a.next_run_at)
            if not wf:
                continue
            # move the clock first and only if nobody else has: whoever wins this update owns the slot. Missed slots collapse into one run.
            won = db.execute(update(Automation).where(Automation.key == a.key, Automation.next_run_at == a.next_run_at).values(next_run_at=next_slot(a.schedule, now))).rowcount == 1
            if won:
                try:
                    ds = an.resolve_dataset(db, None)
                except ApiError:
                    db.commit(); continue
                local, late = slot.astimezone(zone()), (now - slot).total_seconds() > 600
                note = f"Planned for {local:%d %b %Y, %H:%M}" + ("; the app was not running then, so it ran when the app started" if late else "")
                if not self._waiting(db, wf, ds.id):
                    enqueue(db, a.key, "schedule", note, f"schedule:{a.key}:{slot:%Y-%m-%dT%H:%M}", ds.id, {}, "schedule")
            db.commit()

    @staticmethod
    def _waiting(db, wf, dataset_id) -> bool:
        """A run that has not started yet will already see the newest data, so another one would only repeat it."""
        if not wf.manual:
            return False
        return db.scalar(select(AutomationRun.id).where(AutomationRun.automation == wf.key, AutomationRun.dataset_id == dataset_id, AutomationRun.status == "queued").limit(1)) is not None

    def _claim(self, now) -> int | None:
        with SessionLocal() as db:
            busy = aliased(AutomationRun)
            for rid in db.scalars(select(AutomationRun.id).where(AutomationRun.status == "queued", ~exists().where(busy.automation == AutomationRun.automation, busy.status == "running")).order_by(AutomationRun.id).limit(5)).all():
                # take the automation first, so that two servers decide one after the other; then look again whether it is running
                db.execute(update(Automation).where(Automation.key == select(AutomationRun.automation).where(AutomationRun.id == rid).scalar_subquery()).values(enabled=Automation.enabled).execution_options(synchronize_session=False))
                free = ~select(busy.id).where(busy.automation == select(AutomationRun.automation).where(AutomationRun.id == rid).scalar_subquery(), busy.status == "running").exists()
                got = db.execute(update(AutomationRun).where(AutomationRun.id == rid, AutomationRun.status == "queued", free).execution_options(synchronize_session=False).values(status="running", worker=self.id, heartbeat_at=now, started_at=now_utc())).rowcount
                db.commit()
                if got == 1:
                    return rid
        return None

    # --- one run ---
    def _work(self, rid: int):
        try:
            self._execute(rid)
        except Exception:  # noqa: BLE001
            log.exception("Automation run %s stopped unexpectedly", rid)
            with SessionLocal() as db:
                db.execute(update(AutomationRun).where(AutomationRun.id == rid, AutomationRun.worker == self.id, AutomationRun.status == "running").values(
                    status="failed", finished_at=now_utc(), error="The run stopped unexpectedly. Details are in the server log."))
                db.commit()
        finally:
            self.active.discard(rid)
            self.wake.set()

    def _execute(self, rid: int):
        with SessionLocal() as db:
            r = db.get(AutomationRun, rid)
            wf, done = workflows()[r.automation], {}
            ctx = dict(run_id=rid, dataset_id=r.dataset_id, config=r.config or {}, input=r.input or {})
            for s in r.steps:
                if s.status in ("ok", "not_needed"):       # finished before an interruption
                    done[s.key] = A.AgentResult(task=s.key, agent=s.actor, label=s.label, status=s.status, attempts=s.attempts, kind=s.kind, error=s.error, model=s.model, data=s.output)
                elif s.status != "waiting":
                    s.status, s.error, s.started_at, s.finished_at = "waiting", None, None, None
            db.commit()

        def bind(st: Step):
            def fn(db, _e, out):
                d = st.fn(Ctx(db=db, out=out, **ctx))
                return an._clean(d)
            return A.Task(st.key, st.actor, st.label, fn, deps=st.deps, after=st.after, kind=st.kind, optional=st.optional, timeout=st.timeout, attempts=st.attempts, retry_on=(OperationalError, ConnectionError, TimeoutError))
        res = dict(done)
        for ev in A.execute([bind(s) for s in wf.steps], {}, done=done):
            with SessionLocal() as db:
                if db.scalar(select(AutomationRun.worker).where(AutomationRun.id == rid)) != self.id:
                    log.warning("Automation run %s now belongs to another worker; stopping here", rid)
                    return
                key = ev[1].name if isinstance(ev, tuple) else ev.task
                s = db.scalar(select(AutomationStep).where(AutomationStep.run_id == rid, AutomationStep.key == key))
                if isinstance(ev, tuple):
                    s.status, s.started_at = "running", now_utc()
                else:
                    res[key] = ev
                    s.status, s.attempts, s.duration_ms, s.error, s.finished_at = ev.status, ev.attempts, ev.duration_ms, ev.error, now_utc()
                    if ev.status == "ok":
                        s.output, s.summary, s.model = ev.data, (ev.data or {}).get("summary"), ev.model or ", ".join((ev.data or {}).get("models") or []) or None
                db.commit()
        self._finish(rid, wf, res)

    def _finish(self, rid, wf, res):
        optional = {s.key for s in wf.steps if s.optional}
        bad = [r for k, r in res.items() if r.status in ("failed", "skipped") and k not in optional]
        soft = [r for k, r in res.items() if r.status == "failed" and k in optional]
        last = res.get("report") or res.get(wf.steps[-1].key)
        report = (last.data or {}).get("report") if last and last.status == "ok" else None
        with SessionLocal() as db:
            r = db.get(AutomationRun, rid)
            if r.status != "running" or r.worker != self.id:      # stopped by a person at the last moment
                return
            r.status = "failed" if bad else "partial" if soft else "succeeded"
            r.result, r.finished_at = report, now_utc()
            cause = next((x for x in bad if x.status == "failed"), bad[0] if bad else None)
            r.headline = (report or {}).get("headline")
            r.error = f"{cause.label}: {cause.error}" if cause else (f"{soft[0].label}: {soft[0].error}" if soft else None)
            db.add(AuditLog(action="automation_finished", detail={"automation": wf.key, "run_id": rid, "status": r.status, "outcome": "success" if r.status == "succeeded" else r.status, "trigger": r.trigger}, actor=r.created_by or "system"))
            db.commit()
        log.info("Automation %s run %s: %s", wf.key, rid, "failed" if bad else "finished")


ENGINE = Engine()


# ---------------- views ----------------
def iso(d: datetime | None) -> str | None:
    return utc(d).isoformat(timespec="seconds") if d else None


def shown(r: AutomationRun) -> str | None:
    """The headline to show. Reports of plant performance made by an older version could describe old data in the present tense; the stored text stays as it was."""
    x = r.result or {}
    if r.automation != "plant_performance" or x.get("freshness") or not x.get("period") or not r.finished_at or not r.headline or "enough history" in r.headline:
        return r.headline
    from . import freshness as fr
    end = date.fromisoformat(x["period"][1])
    f = fr.describe(end, end, 1, 1, utc(r.finished_at).astimezone(zone()).date(), fr.DEFAULT)
    return fr.headline(f, None if r.headline.startswith("Plant performance is steady") else r.headline, r.headline)


def run_view(r: AutomationRun, names: dict[int, tuple] | None = None, full: bool = False) -> dict:
    wf = workflows().get(r.automation)
    ds = (names or {}).get(r.dataset_id, (None, None))
    a, b = utc(r.started_at), utc(r.finished_at)
    out = {"id": r.id, "automation": r.automation, "name": wf.name if wf else r.automation, "trigger": r.trigger, "trigger_note": r.trigger_note, "status": r.status, "headline": shown(r), "error": r.error,
           "dataset_id": r.dataset_id, "dataset": ds[0], "data_type": ds[1], "queued_at": iso(r.queued_at), "started_at": iso(a), "finished_at": iso(b), "duration_ms": int((b - a).total_seconds() * 1000) if a and b else None,
           "resumes": r.resumes, "created_by": r.created_by, "attention": len((r.result or {}).get("attention") or [])}
    if full:
        out |= {"input": r.input, "config": r.config, "result": r.result, "steps": [
            {"key": s.key, "label": s.label, "actor": s.actor, "kind": s.kind, "depends_on": s.depends_on, "status": s.status, "attempts": s.attempts, "duration_ms": s.duration_ms, "summary": s.summary, "error": s.error, "model": s.model,
             "started_at": iso(s.started_at), "finished_at": iso(s.finished_at)} for s in r.steps]}
    return out


def dataset_names(db: Session) -> dict[int, tuple]:
    return {i: (n, t) for i, n, t in db.execute(select(Dataset.id, Dataset.name, Dataset.data_type))}


def previous(db: Session, ctx: Ctx, key: str) -> AutomationRun | None:
    """The last finished run of this workflow on the same dataset."""
    return db.scalar(select(AutomationRun).where(AutomationRun.automation == key, AutomationRun.dataset_id == ctx.dataset_id, AutomationRun.id < ctx.run_id, AutomationRun.status.in_(("succeeded", "partial"))).order_by(AutomationRun.id.desc()).limit(1))


def today() -> date:
    return bizcal.today()
