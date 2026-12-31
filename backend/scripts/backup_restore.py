"""Make a checked backup, or restore one into a NEW, EMPTY database. Works for SQLite and PostgreSQL (needs pg_dump and pg_restore in PATH).

  python scripts/backup_restore.py backup [folder]              copies the database in DATABASE_URL; default folder: BACKUP_DIR
  python scripts/backup_restore.py restore <file> [--no-list]   fills the database in RESTORE_DATABASE_URL and compares it with the list next to the file

Addresses come from the environment (DATABASE_URL also from .env), never from the command line, because they can contain a password.
--no-list accepts a file without its .json list, such as a plain pg_dump file. It is still checked for damage, but not compared."""
import os
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from app.config import Settings, get_settings  # noqa: E402
from app.services import backup  # noqa: E402


def main(a: list[str]) -> int:
    loose = "--no-list" in a
    a, t = [x for x in a if x != "--no-list"], time.perf_counter()
    if a[:1] == ["backup"] and len(a) <= 2 and not loose:
        s = get_settings()
        f = Path(a[1] if len(a) > 1 else s.backup_dir) / f"gmi-{datetime.now():%Y-%m-%d-%H%M%S}.{'db' if s.database_url.startswith('sqlite') else 'dump'}"
        x = backup.save(s.database_url, f)
        print(f"Backup written: {f} ({x['bytes']:,} bytes)")
    elif a[:1] == ["restore"] and len(a) == 2:
        if not (to := os.environ.get("RESTORE_DATABASE_URL")):
            raise backup.BackupError("Set RESTORE_DATABASE_URL to the address of a new, empty database.")
        x = backup.restore(Path(a[1]), Settings(database_url=to).database_url, loose)
        print("Restored. " + ("There was no list to compare with." if loose and not Path(a[1] + ".json").exists() else "Rows, sums, links and schema version are the same as in the backup."))
    else:
        print(__doc__); return 2
    print(f"{len(x['tables'])} tables, {sum(x['tables'].values()):,} rows, schema version {x['schema_version'] or 'not recorded (tables made by the app itself)'}, {x['broken_links']} broken links, {time.perf_counter() - t:.1f} s")
    print("\n".join(f"  {k}: {v:,.2f}" for k, v in (x.get("sums") or {}).items()))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (backup.BackupError, OSError) as e:
        sys.exit(f"Stopped: {e}")
    except SQLAlchemyError as e:
        sys.exit(f"Stopped: the database could not be read. {str(getattr(e, 'orig', None) or type(e).__name__).strip()}")
