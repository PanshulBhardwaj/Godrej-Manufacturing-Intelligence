"""Backups and restores. A backup is one file plus a list (<file>.json) of what is in it: rows per table, important sums, schema version and
checksum. The list describes exactly the moment of the backup, so a restored copy can be compared with it.

SQLite is copied with its own online backup, once a day by the app itself. PostgreSQL needs pg_dump and pg_restore, which are not part of the
app's container: see scripts/backup_restore.py and docs/BACKUP_RECOVERY_REPORT.md. A restore only ever fills a new, empty database."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import shutil
import sqlite3
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

import sqlalchemy as sa

from ..config import get_settings

log = logging.getLogger("godrej_mi.backup")
_one = threading.Lock()                  # the button and the daily copy never write the same file together
APPROVED = "(select id from customer_orders where status = 'approved')"
SUMS = {"units produced": "select sum(produced_qty) from production_records", "units rejected": "select sum(rejected_qty) from production_records", "production cost": "select sum(total_cost) from production_records",
        "approved orders": "select count(*) from customer_orders where status = 'approved'", "units in approved orders": "select sum(quantity) from customer_orders where status = 'approved'",
        "cost of approved orders": f"select sum(landed_cost) from order_allocations where order_id in {APPROVED}", "units on the schedule": "select sum(units) from schedule_slots", "material reserved": "select sum(quantity) from material_reservations",
        "expected savings": "select sum(expected_saving) from decisions", "actual savings": "select sum(actual_saving) from decisions", "verified savings": "select sum(benefit) from saving_checks"}


class BackupError(RuntimeError):
    """Something a person has to know. The text never contains a password."""


def _db() -> Path | None:
    u = get_settings().database_url
    return Path(u.split("///", 1)[1]) if u.startswith("sqlite:///") and ":memory:" not in u else None


def copies() -> list[dict]:
    d = Path(get_settings().backup_dir)
    return [{"file": p.name, "bytes": p.stat().st_size, "at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="minutes")} for p in sorted(d.glob("godrej_mi-*.db"), reverse=True)] if d.is_dir() else []


# ---------------- what is in a database ----------------
def facts(c: sa.Connection) -> dict:
    i, lite = sa.inspect(c), c.dialect.name == "sqlite"
    names = sorted(i.get_table_names())
    q = c.dialect.identifier_preparer.quote
    out = {"schema_version": c.scalar(sa.text("select version_num from alembic_version")) if "alembic_version" in names else None,
           "tables": {t: c.scalar(sa.text(f"select count(*) from {q(t)}")) for t in names},
           "foreign_keys": sum(map(len, i.get_multi_foreign_keys().values())), "indexes": sum(map(len, i.get_multi_indexes().values())),
           "broken_links": len(c.execute(sa.text("pragma foreign_key_check")).all()) if lite else c.scalar(sa.text("select count(*) from pg_constraint where contype = 'f' and not convalidated"))}
    if "customer_orders" in names:
        out["sums"] = {k: float(c.scalar(sa.text(s)) or 0) for k, s in SUMS.items() if s.split(" from ")[1].split()[0] in names}
    return out


def differences(a: dict, b: dict) -> list[str]:
    """What is not the same in two lists of facts. Sums may differ in the last digits, because the rows can be added up in another order."""
    out = [f"{k.replace('_', ' ')}: {a[k]} and {b[k]}" for k in ("schema_version", "foreign_keys", "indexes", "broken_links") if a[k] != b[k]]
    out += [f"rows in {t}: {a['tables'].get(t)} and {b['tables'].get(t)}" for t in sorted({*a["tables"], *b["tables"]}) if a["tables"].get(t) != b["tables"].get(t)]
    x, y = a.get("sums") or {}, b.get("sums") or {}
    return out + [f"{k}: {x.get(k)} and {y.get(k)}" for k in sorted({*x, *y}) if k not in x or k not in y or not math.isclose(x[k], y[k], rel_tol=1e-9, abs_tol=1e-6)]


def _open(url) -> sa.Engine:
    return sa.create_engine(url, poolclass=sa.pool.NullPool)


def _file(p: Path) -> sa.Engine:
    return _open(sa.URL.create("sqlite", database=str(p)))


def _sha(p: Path) -> str:
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _list(p: Path) -> Path:
    return p.with_name(p.name + ".json")


def _clear(p: Path):
    for x in ("", "-journal", "-wal", "-shm"):
        p.with_name(p.name + x).unlink(missing_ok=True)


def _tool(name: str, url: str, *args: str) -> None:
    """Run pg_dump or pg_restore. The password goes through the environment: a command line can be read by every user of the computer."""
    from psycopg2.extensions import make_dsn
    exe, u = shutil.which(name), sa.make_url(url)
    if not exe:
        raise BackupError(f"{name} was not found. Install the PostgreSQL client tools, of the same version as the server, and add their folder to PATH.")
    kw = u.get_dialect()().create_connect_args(u)[1]
    env = {**os.environ, "PGPASSWORD": kw.pop("password", None) or os.environ.get("PGPASSWORD", "")}
    if "sslpassword" in kw:
        raise BackupError("An address with sslpassword cannot be used here.")
    r = subprocess.run([exe, "--no-password", "-d", make_dsn(**kw), *args], env=env, capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise BackupError(f"{name} failed: {r.stderr.strip()[-600:]}")


# ---------------- backup ----------------
def save(url: str, out: Path) -> dict:
    """Write one checked backup. Until it is complete it has another name, so a failure never leaves half a backup or harms an older one."""
    part, lite = out.with_name(out.name + ".part"), url.startswith("sqlite")
    with _one:
        out.parent.mkdir(parents=True, exist_ok=True)
        _clear(part)                     # left over if the computer stopped during an earlier backup
        try:
            if lite:
                src = Path(sa.make_url(url).database or "")
                if not src.is_file():
                    raise BackupError("The database file does not exist.")
                a, b = sqlite3.connect(src, timeout=30), sqlite3.connect(part)
                try:
                    a.backup(b)
                    if b.execute("pragma quick_check").fetchone()[0] != "ok":
                        raise BackupError("the copy is damaged")
                finally:
                    a.close(); b.close()
                with _file(part).connect() as c:
                    what = facts(c)
            else:
                with _open(url).connect().execution_options(isolation_level="REPEATABLE READ") as c:      # the list and the dump see the same moment, whatever is saved meanwhile
                    snap = c.scalar(sa.text("select pg_export_snapshot()"))
                    what = facts(c)
                    _tool("pg_dump", url, "-Fc", "--snapshot", snap, "-f", str(part))
            m = {"file": out.name, "database": "SQLite" if lite else "PostgreSQL", "taken_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "bytes": part.stat().st_size, "sha256": _sha(part), **what}
            _list(out).unlink(missing_ok=True)          # a list never belongs to another file: without one, a restore asks a person
            part.replace(out)
            tmp = _list(part); tmp.write_text(json.dumps(m, indent=1), encoding="utf-8"); tmp.replace(_list(out))
        finally:
            _clear(part)
    return m


def make(tag: str | None = None) -> Path | None:
    src, s = _db(), get_settings()
    if src is None or not src.exists():
        return None
    d = Path(s.backup_dir)
    out = d / f"godrej_mi-{tag or f'{datetime.now():%Y-%m-%d}'}.db"
    save(s.database_url, out)
    for old in sorted(d.glob("godrej_mi-20*.db"), reverse=True)[max(1, s.backup_keep):]:
        old.unlink(missing_ok=True); _list(old).unlink(missing_ok=True)
    return out


# ---------------- restore ----------------
def _checked(p: Path, lite: bool, unlisted: bool) -> dict | None:
    """The list of a backup file, after making sure that the file is the one it describes."""
    if not p.is_file() or not p.stat().st_size:
        raise BackupError("The backup file does not exist or is empty.")
    if not _list(p).is_file():
        if unlisted:
            return None
        raise BackupError(f"{_list(p).name} is missing, so nobody can tell whether the backup is complete. Use --no-list to restore it with fewer checks.")
    try:
        m = json.loads(_list(p).read_text(encoding="utf-8")); size, sha, kind = m["bytes"], m["sha256"], m["database"]
    except (ValueError, KeyError, TypeError):
        raise BackupError(f"{_list(p).name} is damaged.") from None
    if (p.stat().st_size, _sha(p)) != (size, sha):
        raise BackupError("The backup file is damaged or incomplete: it is not the file that was written. Use another backup.")
    if kind != ("SQLite" if lite else "PostgreSQL"):
        raise BackupError(f"This is a {kind} backup. It cannot be restored into another kind of database.")
    return m


def _compare(m: dict | None, c: sa.Connection) -> dict:
    now = facts(c)
    if "datasets" not in now["tables"]:
        raise BackupError("This is not a backup of this application.")
    if m and (bad := differences(m, now)):
        raise BackupError("The restored copy is not the same as the backup, so do not use it. " + "; ".join(bad[:20]))
    return now


def restore(p: Path, url: str, unlisted: bool = False) -> dict:
    """Fill a NEW, EMPTY database from a backup and compare it with the list. An existing database is never changed."""
    lite = url.startswith("sqlite")
    if lite:
        out = Path(sa.make_url(url).database or "")
        if out.name in ("", ":memory:"):
            raise BackupError("Give the new database file.")
        if any(out.with_name(out.name + x).exists() for x in ("", "-journal", "-wal")):
            raise BackupError("The target already exists. A restore only creates a new database: give another file name.")
        m, part = _checked(p, lite, unlisted), out.with_name(out.name + ".part")
        out.parent.mkdir(parents=True, exist_ok=True); _clear(part)
        try:
            shutil.copyfile(p, part)
            with _file(part).connect() as c:
                if (x := c.scalar(sa.text("pragma integrity_check"))) != "ok":
                    raise BackupError(f"The backup file is damaged: {str(x)[:200]}")
                now = _compare(m, c)
            if out.exists():
                raise BackupError("The target was created by something else meanwhile. Nothing was changed.")
            part.rename(out)
        except sa.exc.DatabaseError:
            raise BackupError("The backup file is damaged: it is not a readable database.") from None
        finally:
            _clear(part)
        return now
    with _open(url).connect() as c:      # things that belong to an extension of the host do not count
        n = c.scalar(sa.text("select count(*) from pg_class r join pg_namespace n on n.oid = r.relnamespace where n.nspname !~ '^pg_' and n.nspname <> 'information_schema' and not exists (select 1 from pg_depend d where d.objid = r.oid and d.deptype = 'e')"))
    if n:
        raise BackupError("The target database is not empty. A restore only fills a new, empty database: create one and give its address.")
    m = _checked(p, lite, unlisted)
    _tool("pg_restore", url, "--single-transaction", "--exit-on-error", "--no-owner", "--no-privileges", str(p))      # all or nothing
    with _open(url).connect() as c:
        return _compare(m, c)


_done: str | None = None


def daily():
    """Called by the scheduler. One copy a day; a failure is logged and never stops the automations."""
    global _done
    s, day = get_settings(), f"{datetime.now():%Y-%m-%d}"
    if _done == day or s.backup_keep <= 0 or _db() is None:
        return
    _done = day
    try:
        if not (Path(s.backup_dir) / f"godrej_mi-{day}.db").exists():
            log.info("Database copied to %s", make())
    except Exception:  # noqa: BLE001
        log.exception("The daily database copy failed")
