"""Backup, restore and recovery. Real child processes are killed in the middle of their work, on databases of their own, never on the one the other tests use."""
import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import delete, func, select, update

from app import models as m
from app.database import SessionLocal
from app.services import analytics as an
from app.services import assistant as A
from app.services import automation as au
from app.services import backup, integrations
from app.services import workflows_ops as W
from scripts import recovery_drill as drill

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ["DATABASE_URL"]
LITE = URL.startswith("sqlite")


@pytest.fixture(scope="module", autouse=True)
def tools():
    """pg_dump and pg_restore. On Windows they are installed, but not in PATH."""
    old = os.environ["PATH"]
    if not LITE and not shutil.which("pg_dump"):
        os.environ["PATH"] = os.pathsep.join([old, *map(str, sorted(Path("C:/Program Files/PostgreSQL").glob("*/bin")))])
    if not LITE and not shutil.which("pg_dump"):
        pytest.skip("pg_dump is not installed here")
    yield
    os.environ["PATH"] = old


class Place:
    def __init__(self, folder):
        self.folder, self.made, self.base = folder, [], None

    def admin(self, sql):
        e = sa.create_engine(URL, isolation_level="AUTOCOMMIT", poolclass=sa.pool.NullPool)
        with e.connect() as c:
            c.execute(sa.text(sql))

    def new(self, like=None) -> str:
        """The address of a new database: empty, or a copy of another one."""
        name = f"{sa.make_url(URL).database if not LITE else 'x'}_r{len(self.made)}"
        self.made.append(name)
        if LITE:
            f = self.folder / f"{name}.db"
            if like:
                shutil.copyfile(sa.make_url(like).database, f)
            return f"sqlite:///{f.as_posix()}"
        self.admin(f'drop database if exists "{name}" with (force)')
        self.admin(f'create database "{name}"' + (f' template "{sa.make_url(like).database}"' if like else ""))
        return sa.make_url(URL).set(database=name).render_as_string(hide_password=False)

    def full(self) -> str:
        if self.base is None:
            self.base = self.new(); drill.child(self.base, self.folder, "--build", "0")
        return self.new(self.base)

    def drop(self):
        with ThreadPoolExecutor(8) as ex:              # together: each one alone waits for a checkpoint of the whole server
            list(ex.map(lambda n: self.admin(f'drop database if exists "{n}" with (force)'), [] if LITE else self.made))


@pytest.fixture(scope="module")
def place(tmp_path_factory):
    p = Place(tmp_path_factory.mktemp("recovery"))
    yield p
    p.drop()


def facts(url):
    with backup._open(url).connect() as c:
        return backup.facts(c)


def empty(url):
    return not Path(sa.make_url(url).database).exists() if LITE else not facts(url)["tables"]


# ---------------- the late end of a step that was given up ----------------
@pytest.fixture
def given_up(client, datasets):
    """A run that the app gave up while one of its steps was still busy."""
    with SessionLocal() as db:
        r = m.AutomationRun(automation="connections", trigger="manual", dedupe_key="late-end", status="running", dataset_id=min(datasets.values())); db.add(r)
        i = m.Integration(name="Late", system="erp", kind="sales", adapter="folder", address=".", dataset_id=r.dataset_id, enabled=True); db.add(i); db.commit()
        rid, iid, ds, up = r.id, i.id, r.dataset_id, db.scalar(select(func.max(m.UploadBatch.id))) or 0

    def give_up():
        with SessionLocal() as db:
            db.execute(update(m.AutomationRun).where(m.AutomationRun.id == rid).values(status="failed")); db.commit()
    yield rid, ds, give_up
    with SessionLocal() as db:
        db.execute(delete(m.IntegrationRun).where(m.IntegrationRun.integration_id == iid)); db.execute(delete(m.Integration).where(m.Integration.id == iid))
        for t in (m.SalesRecord, m.DatasetVersion, m.DataCorrection, m.UploadBatch):
            db.execute(delete(t).where((t.id if t is m.UploadBatch else t.upload_id) > up))
        db.execute(delete(m.AuditLog).where(m.AuditLog.action == "report_mail")); db.execute(delete(m.AutomationRun).where(m.AutomationRun.id == rid)); db.commit()


def test_a_report_of_a_run_that_was_given_up_is_not_mailed(given_up, monkeypatch):
    rid, ds, give_up = given_up; sent = []
    monkeypatch.setattr(integrations, "mail_settings", lambda db: {"enabled": True, "ready": True, "to": ["a@example.com"]})
    monkeypatch.setattr(integrations, "send", lambda *a: sent.append(a) or 1)
    give_up()
    with SessionLocal() as db, pytest.raises(an.ApiError):
        W.ex_mail(au.Ctx(db=db, run_id=rid, dataset_id=ds, config={}, input={}, out={"report": {"report": {"headline": "h", "numbers": [], "findings": [], "dataset": "d", "data_type": "actual"}}, "collect": {"name": "Daily"}}))
    assert not sent


def test_records_that_arrive_after_the_run_was_given_up_are_not_imported(given_up, monkeypatch):
    rid, ds, give_up = given_up
    monkeypatch.setattr(integrations, "check", lambda db, v: v)
    monkeypatch.setattr(integrations, "_fetch", lambda i: give_up() or (b"Date,Product,Units sold\n2026-09-01,CINTHOL-ORG,777\n", "late.csv"))       # the other system answers when nobody waits any more
    with SessionLocal() as db:
        n = lambda: db.scalar(select(func.count(m.SalesRecord.id)))
        was = n()
        out = W._pull(au.Ctx(db=db, run_id=rid, dataset_id=ds, config={}, input={}))
        assert n() == was and out["rows"][0]["status"] == "failed" and "given up" in out["rows"][0]["detail"]


# ---------------- backup and restore ----------------
@pytest.fixture(scope="module")
def saved(place):
    """One database with orders, decisions, schedule and materials, and one backup of it."""
    url, f = place.full(), place.folder / "copies" / ("a.db" if LITE else "a.dump")
    return url, f, backup.save(url, f)


def test_a_backup_is_restored_with_everything_in_it(place, saved):
    url, f, listed = saved
    to = place.new()
    assert backup.differences(listed, backup.restore(f, to)) == [] and backup.differences(facts(url), facts(to)) == []
    assert listed["broken_links"] == 0 and listed["foreign_keys"] > 80 and all(listed["sums"][k] > 0 for k in backup.SUMS)          # nothing is equal only because it is empty
    at = "2026-12-31T09:00"
    a, b = (drill.child(u, place.folder, "--answers", at) for u in (url, to))
    assert drill.gaps(a, b) == [] and len(a) > 30
    assert drill.child(to, place.folder, "--carry-on") == {"approved": 200, "again": 409}          # new rows get new numbers, and nothing is booked twice


def test_a_restore_never_touches_a_database_that_is_in_use(place, saved):
    _, f, _ = saved
    to = place.full(); was = facts(to)
    with pytest.raises(backup.BackupError, match="already exists|not empty"):
        backup.restore(f, to)
    assert facts(to) == was


def _spoil(kind, f, tmp_path):
    p, l = tmp_path / f.name, tmp_path / (f.name + ".json")
    shutil.copyfile(f, p); shutil.copyfile(backup._list(f), l)
    b = p.read_bytes()
    if kind == "half":
        p.write_bytes(b[:len(b) // 2])
    elif kind == "one byte changed":
        p.write_bytes(b[:len(b) // 2] + bytes([b[len(b) // 2] ^ 255]) + b[len(b) // 2 + 1:])
    elif kind == "empty":
        p.write_bytes(b"")
    elif kind == "no list":
        l.unlink()
    elif kind == "half a list":
        l.write_text(l.read_text()[:300])
    elif kind == "other database":
        l.write_text(json.dumps({**json.loads(l.read_text()), "database": "PostgreSQL" if LITE else "SQLite"}))
    elif kind == "another list":
        x = json.loads(l.read_text()); x["tables"]["customer_orders"] += 1; l.write_text(json.dumps(x))
    return p


@pytest.mark.parametrize("kind", ["half", "one byte changed", "empty", "no list", "half a list", "other database"])
def test_a_bad_backup_file_is_refused_and_nothing_is_created(place, saved, tmp_path, kind):
    to = place.new()
    with pytest.raises(backup.BackupError):
        backup.restore(_spoil(kind, saved[1], tmp_path), to)
    assert empty(to) and (not LITE or not list(place.folder.glob("*.part")))


def test_without_a_list_only_a_complete_file_of_this_app_is_accepted(place, saved, tmp_path):
    good = _spoil("no list", saved[1], tmp_path); to = place.new()
    assert backup.differences(saved[2], backup.restore(good, to, unlisted=True)) == []
    half = tmp_path / "half"; half.write_bytes(good.read_bytes()[:-5000]); to = place.new()
    with pytest.raises(backup.BackupError):
        backup.restore(half, to, unlisted=True)
    assert empty(to)


def test_a_copy_that_differs_from_its_list_is_reported(place, saved, tmp_path):
    with pytest.raises(backup.BackupError, match="rows in customer_orders"):
        backup.restore(_spoil("another list", saved[1], tmp_path), place.new())


def test_a_failed_backup_leaves_nothing_and_keeps_the_older_one(place, saved, tmp_path, monkeypatch):
    out = tmp_path / saved[1].name
    first = backup.save(saved[0], out)
    if LITE:
        broken = tmp_path / "broken.db"; b = Path(sa.make_url(saved[0]).database).read_bytes(); broken.write_bytes(b[:8192] + b"\xff" * 400_000 + b[408_192:]); url = f"sqlite:///{broken.as_posix()}"
    else:
        real, url = backup._tool, saved[0]

        def full_disk(name, u, *a):
            real(name, u, *a); p = Path(a[-1]); p.write_bytes(p.read_bytes()[:1000]); raise backup.BackupError("No space left")
        monkeypatch.setattr(backup, "_tool", full_disk)
    for f in (out, tmp_path / "second"):
        with pytest.raises((backup.BackupError, sa.exc.DatabaseError, __import__("sqlite3").DatabaseError)):
            backup.save(url, f)
    assert sorted(x.name for x in tmp_path.iterdir() if x.name != "broken.db") == sorted([out.name, out.name + ".json"])
    monkeypatch.undo()
    assert backup.differences(first, backup.restore(out, place.new())) == []


@pytest.mark.skipif(LITE, reason="SQLite: the list is made from the finished copy itself")
def test_the_list_and_the_dump_show_the_same_moment(place, tmp_path, monkeypatch):
    url, real = place.full(), backup._tool

    def busy(name, u, *a):                                 # someone saves a record between counting and copying
        with backup._open(url).begin() as c:
            c.execute(sa.text("insert into settings (key, value, updated_at) values ('late', '1', now())"))
        real(name, u, *a)
    monkeypatch.setattr(backup, "_tool", busy)
    listed = backup.save(url, tmp_path / "x.dump"); monkeypatch.undo()
    assert facts(url)["tables"]["settings"] == listed["tables"]["settings"] + 1
    backup.restore(tmp_path / "x.dump", place.new())


def test_the_password_is_not_on_the_command_line(monkeypatch):
    seen = {}
    monkeypatch.setattr(backup.shutil, "which", lambda n: n)
    monkeypatch.setattr(backup.subprocess, "run", lambda a, env, **k: seen.update(a=a, env=env) or subprocess.CompletedProcess(a, 1, "", "refused"))
    with pytest.raises(backup.BackupError) as e:
        backup._tool("pg_dump", "postgresql+psycopg2://me:s3cr%40t@host:5433/works?sslmode=require", "-Fc")
    assert "s3cr" not in " ".join(seen["a"]) + str(e.value) and seen["env"]["PGPASSWORD"] == "s3cr@t" and all(x in seen["a"][3] for x in ("host=host", "port=5433", "dbname=works", "sslmode=require"))


def test_the_command_line(place, saved):
    def run(*a, **e):
        return subprocess.run([sys.executable, "scripts/backup_restore.py", *a], cwd=ROOT, env={**drill.env(saved[0], place.folder), **e}, capture_output=True, text=True)
    r = run("backup", str(place.folder / "cli")); assert r.returncode == 0, r.stderr
    f, to = next(x for x in (place.folder / "cli").iterdir() if x.suffix != ".json"), place.new()
    assert run("restore", str(f)).returncode == 1 and run().returncode == 2
    r = run("restore", str(f), RESTORE_DATABASE_URL=to); assert r.returncode == 0 and "are the same as in the backup" in r.stdout, r.stderr
    r = run("restore", str(f), RESTORE_DATABASE_URL=to); assert r.returncode == 1 and "Traceback" not in r.stderr


# ---------------- killed in the middle ----------------
START = """
import json, sys, time
from datetime import timedelta
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, update
from sqlalchemy.orm import Session
from app import models as m
from app.database import SessionLocal
from app.main import app
from app.services import automation as au, backup
from scripts import recovery_drill as rd

def stop_when(found, how=None):
    def look(s):
        with s.no_autoflush:
            hit = found(s)
        if hit:
            s.flush()                     # the rows are written, the transaction is still open
            if how: raise how
            print("READY", flush=True); time.sleep(120)
    event.listen(Session, "before_commit", look)

c = TestClient(app, raise_server_exceptions=False); c.__enter__()
ds = rd.network(c)
"""


def run(place, url, code, kill=False, **more):
    p = subprocess.Popen([sys.executable, "-c", START + code], cwd=ROOT, env={**drill.env(url, place.folder), **more}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    guard = threading.Timer(90, p.kill); guard.start()
    try:
        if not kill:
            out, err = p.communicate(); assert p.returncode == 0, err[-3000:]
            return json.loads(out.strip().splitlines()[-1])
        line = p.stdout.readline()
        p.kill(); err = p.communicate()[1]
        assert line.strip() == "READY", err[-3000:]
    finally:
        guard.cancel(); p.kill()


def same(a, b, but=("audit_log",)):
    """Differences between two databases, apart from the tables that record what happened."""
    a, b = facts(a), facts(b)
    for x in (a, b):
        for t in but:
            x["tables"].pop(t)
    return backup.differences(a, b)


WAITING = "oid = max(o['id'] for o in rd._ok(c.get(f'/api/orders?dataset_id={ds}')) if o['status'] == 'proposed')\n"
APPROVE = WAITING + "print(json.dumps([c.post(f'/api/orders/{oid}/approve').status_code for _ in range(2)]))"
IN_APPROVAL = "any(isinstance(x, m.OrderApproval) for x in s.new)"


@pytest.fixture(scope="module")
def approved(place):
    """The same approval without any trouble, to compare with."""
    url = place.full(); assert run(place, url, APPROVE) == [200, 409]
    return url


def test_killed_while_approving_an_order(place, approved):
    url = place.full(); was = facts(url)
    run(place, url, WAITING + f"stop_when(lambda s: {IN_APPROVAL}); c.post(f'/api/orders/{{oid}}/approve')", kill=True)
    assert facts(url) == was                                  # no half approval: no hours, no material, no decision
    assert run(place, url, APPROVE) == [200, 409] and same(url, approved) == []


def test_a_transaction_that_fails_at_the_end_leaves_nothing(place, approved):
    url = place.full(); was = facts(url)
    code = WAITING + f"stop_when(lambda s: {IN_APPROVAL}, RuntimeError('disk full')); print(json.dumps(c.post(f'/api/orders/{{oid}}/approve').status_code))"
    assert run(place, url, code) == 500 and facts(url) == was
    assert run(place, url, APPROVE) == [200, 409] and same(url, approved) == []


UPLOAD = """
rows = "Date,Plant,Product,Planned,Produced,Total cost\\n" + "".join(f"2025-{1 + i // 28:02d}-{1 + i % 28:02d},CGP,CINTHOL-ORG,1000,{900 + i},{9000 + i}\\n" for i in range(300))
u = rd._ok(c.post("/api/uploads", files={"file": ("r.csv", rows.encode(), "text/csv")}))["upload_id"]
"""
IMPORT = "[c.post(f'/api/uploads/{u}/import', json={'mapping': {'date': 'Date', 'plant': 'Plant', 'product': 'Product', 'planned_qty': 'Planned', 'produced_qty': 'Produced', 'total_cost': 'Total cost'}, 'dataset_name': 'Killed import', 'source': 'test', 'data_type': 'simulated'}).status_code for _ in range(2)]"


def test_killed_while_importing_a_file(place):
    url, calm = place.full(), place.full()
    assert run(place, calm, UPLOAD + f"print(json.dumps({IMPORT}))") == [200, 409]
    was = facts(url)
    run(place, url, UPLOAD + f"stop_when(lambda s: s.scalar(select(m.UploadBatch.status).where(m.UploadBatch.id == u)) == 'imported'); {IMPORT}", kill=True)
    now = facts(url)
    assert now["tables"]["upload_batches"] == was["tables"]["upload_batches"] + 1 and now["sums"] == was["sums"] and now["tables"]["production_records"] == was["tables"]["production_records"] and now["tables"]["datasets"] == was["tables"]["datasets"]
    assert run(place, url, f"u = c.get('/api/uploads').json()[0]['id']; print(json.dumps({IMPORT}))") == [200, 409]          # the uploaded file is still there: import it again
    assert same(url, calm) == []


SEND = "c.post('/api/order-inbox', json={'dataset_id': ds, 'product': 'Cinthol Original', 'destination': rd._ok(c.get(f'/api/allocation/options?dataset_id={ds}'))['destinations'][0]['name'], 'quantity': 8000, 'due_date': str(au.today() + timedelta(days=60)), 'reference': 'PO-1', 'source': 'api'})\n"
PRESS = "c.post('/api/automations/{key}/run', json={{'dataset_id': ds}})\n"
LATER = "au.Engine().tick(au.now_utc() + timedelta(seconds=au.STALE_SECONDS + 5), inline=True)\n"


WORSE = {"plant_performance": "update production_records set total_cost = total_cost * 1.6, produced_qty = produced_qty * 0.6 where date > '2026-09-10' and plant_id = (select min(id) from plants)"}


@pytest.mark.parametrize("key, step", [("order_processing", "submit"), ("plant_performance", "propose"), ("profit_leakage", "propose"), ("stock_watch", "propose"), ("sustainability", "propose")])
def test_killed_after_a_step_saved_its_work_but_before_it_was_ticked_off(place, key, step):
    """The worst moment: the work is stored, but the run does not know it. After the restart the step runs again and must not do it twice."""
    start, what = SEND if key == "order_processing" else PRESS.format(key=key), "customer_orders" if key == "order_processing" else "decisions"
    calm, url = place.full(), place.full()
    for u in (calm, url):
        with backup._open(u).begin() as c:
            c.execute(sa.text(WORSE.get(key, "select 1")))
    count = f"with SessionLocal() as db: n.append(backup.facts(db.connection())['tables']['{what}'])\n"
    before, once, _ = run(place, calm, "n = []\n" + count + (start + "au.Engine().tick(inline=True)\n" + count) * 2 + "print(json.dumps(n))")
    assert once > before                                      # there is something that could be done twice
    run(place, url, start + f"stop_when(lambda s: any(isinstance(x, m.AutomationStep) and x.key == '{step}' and x.status == 'ok' for x in s.dirty)); au.Engine().tick(inline=True)", kill=True)
    assert facts(url)["tables"][what] == once
    seen = run(place, url, "au.Engine().tick(inline=True)\nout = []\ndef note():\n    with SessionLocal() as db: out.append([[r.status, r.resumes] for r in db.scalars(select(m.AutomationRun).where(m.AutomationRun.automation == '" + key + "').order_by(m.AutomationRun.id))])\nnote()\n" + LATER + "note()\n" + start + LATER + "note()\nprint(json.dumps(out))")
    assert seen[0] == [["running", 0]] and seen[1] == [["succeeded", 1]] and seen[2][0] == ["succeeded", 1]          # first it could still be alive somewhere; then it is finished; then the same is asked once more
    assert same(url, calm, ("audit_log", "automation_runs", "automation_steps", "automation_events")) == []


def test_the_app_itself_finishes_a_run_that_was_cut_off(place):
    """No test engine here: the real start, with its own scheduler."""
    url = place.full()
    run(place, url, SEND + "stop_when(lambda s: any(isinstance(x, m.AutomationStep) and x.key == 'allocate' and x.status == 'ok' for x in s.dirty)); au.Engine().tick(inline=True)", kill=True)
    with backup._open(url).begin() as c:                      # the computer was off for a while
        c.execute(update(m.AutomationRun).where(m.AutomationRun.status == "running").values(heartbeat_at=au.now_utc() - au.timedelta(minutes=5)))
    got = run(place, url, "end = time.time() + 60\nwhile time.time() < end:\n    r = c.get('/api/automation-runs?automation=order_processing').json()['items'][0]\n    if r['status'] in au.FINISHED: break\n    time.sleep(.5)\nprint(json.dumps([r['status'], r['resumes'], [o['status'] for o in c.get(f'/api/order-inbox?dataset_id={ds}').json()]]))\nc.__exit__(None, None, None)", AUTOMATION_WORKER="true", BACKUP_KEEP="0")
    assert got == ["succeeded", 1, ["recommended"]] and facts(url)["tables"]["customer_orders"] == facts(place.base)["tables"]["customer_orders"] + 1


def test_killed_during_a_backup(place, saved, tmp_path):
    out = tmp_path / saved[1].name
    run(place, saved[0], f"from pathlib import Path\nbackup._sha = lambda p: print('READY', flush=True) or time.sleep(120)\nbackup.save({saved[0]!r}, Path({str(out)!r}))", kill=True)
    assert not out.exists()                                   # only a .part file, which nobody can mistake for a backup
    assert backup.differences(backup.save(saved[0], out), backup.restore(out, place.new())) == [] and sorted(x.name for x in tmp_path.iterdir()) == [out.name, out.name + ".json"]
