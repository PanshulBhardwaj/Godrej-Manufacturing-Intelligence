"""Daily copy of an SQLite database, taken with SQLite's own online backup so it is consistent while the app runs. PostgreSQL is backed up with pg_dump (see docs/DEPLOY.md)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from ..config import get_settings

log = logging.getLogger("godrej_mi.backup")


def _db() -> Path | None:
    u = get_settings().database_url
    return Path(u.split("///", 1)[1]) if u.startswith("sqlite:///") and ":memory:" not in u else None


def copies() -> list[dict]:
    d = Path(get_settings().backup_dir)
    return [{"file": p.name, "bytes": p.stat().st_size, "at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="minutes")} for p in sorted(d.glob("godrej_mi-*.db"), reverse=True)] if d.is_dir() else []


def make(tag: str | None = None) -> Path | None:
    src, s = _db(), get_settings()
    if src is None or not src.exists():
        return None
    d = Path(s.backup_dir); d.mkdir(parents=True, exist_ok=True)
    out, tmp = d / f"godrej_mi-{tag or datetime.now():%Y-%m-%d}.db" if tag is None else d / f"godrej_mi-{tag}.db", d / ".part"
    a, b = sqlite3.connect(src, timeout=30), sqlite3.connect(tmp)
    try:
        a.backup(b)
        if b.execute("pragma quick_check").fetchone()[0] != "ok":
            raise RuntimeError("the copy is damaged")
    finally:
        a.close(); b.close()
    tmp.replace(out)
    for old in sorted(d.glob("godrej_mi-20*.db"), reverse=True)[max(1, s.backup_keep):]:
        old.unlink(missing_ok=True)
    return out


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
