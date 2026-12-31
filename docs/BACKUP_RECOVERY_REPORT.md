# Backup and recovery report

31 December 2026. Everything here was run with made-up records on one Windows computer (Python from the app's own environment, PostgreSQL 16.16 on the same machine, other work running at the same time). Nothing was tried on the live database or with company data.

## Short answer
* A backup can be made and restored on SQLite and on PostgreSQL. After the restore, all rows, sums, links between tables, the schema version and 45 calculated answers were the same, and the app started and worked on the copy.
* With 208,190 production records a backup takes about 0.4 s (SQLite) or 1.3 s (PostgreSQL). A restore takes about 0.5 s or 2.5 s.
* Processes were really killed during an approval, an import, automation runs and a backup. Nothing was stored half, and nothing was booked twice after the restart.
* **Work done after the last backup is lost if the database is lost.** With one backup a day that is up to 24 hours. There is no continuous backup.
* **PostgreSQL:** the app does not make these backups by itself. Docker Compose makes a plain daily dump; the checked backup below has to be scheduled.

## What a backup is
Two files: the copy (`.db` or `.dump`) and a list with the same name plus `.json`. The list holds the checksum, the time, the schema version, the rows in every table, the number of links and indexes, and eleven sums (production, cost, approved orders, reserved material, savings and so on). It describes the exact moment of the copy, even if people are working. A backup has the ending `.part` until it is complete, so a failure never looks like a backup and never replaces an older one.

**Not in it:** the uploaded files (`UPLOAD_DIR`), `.env` and its passwords. Copy the upload folder at the same time. Keep the secrets somewhere safe. Backups are **not encrypted** and contain all business data: limit who can open the folder, and keep a copy on another machine.

## Make a backup
From the `backend` folder. The address comes from `DATABASE_URL` or `.env`.
```
python scripts/backup_restore.py backup                  # into BACKUP_DIR
python scripts/backup_restore.py backup /mnt/safe/gmi    # into another folder
```
PostgreSQL needs `pg_dump` and `pg_restore` in PATH, of the same main version as the server. They are not in the app's container. The password is passed through the environment, never on the command line or in a message.

SQLite is also copied by the running app once a day, and from Settings with one click. The last `BACKUP_KEEP` (7) are kept; these now have a list too. Backups made with the command are named `gmi-<date>-<time>` and are never deleted automatically.

## Restore
1. Stop the app.
2. PostgreSQL: create a new, empty database (`createdb gmi_restored`). SQLite: choose a file name that does not exist.
3. Restore. The command compares the copy with the list by itself.
```
# Linux
RESTORE_DATABASE_URL=postgresql+psycopg2://user:password@host/gmi_restored python scripts/backup_restore.py restore /mnt/safe/gmi/gmi-2026-12-31-180000.dump
# Windows PowerShell
$env:RESTORE_DATABASE_URL = "sqlite:///./restored.db"; python scripts/backup_restore.py restore backups\gmi-2026-12-31-180000.db
```
4. It must say "Rows, sums, links and schema version are the same as in the backup." Any other message: do not use the copy.
5. For a trial, start the app on the copy with `AUTOMATION_WORKER=false` and an empty `SMTP_HOST`. Otherwise it continues the automations: it can fetch records and send reports.
6. Set `DATABASE_URL` to the restored database, start the app, and open `/api/health/ready`. Both values must be true.
7. Put the upload folder back, and enter again what was done after the backup.

The command refuses a target that already contains anything. It refuses a file that is empty, shortened, changed, without its list, or from the other kind of database. PostgreSQL restores in one transaction, SQLite under a temporary name, so a refused file leaves nothing behind.

A file without a list, such as a dump made by Compose, needs `--no-list`. It is still checked for a missing part, but a changed value inside an SQLite file cannot be noticed without the list.

**Go back:** the old database is never touched by a restore. Set `DATABASE_URL` back to the old address and start the app.

## Measured
Final run of `scripts/recovery_drill.py`: 211,996 rows in 70 tables, schema version 0009. That is the demo company plus lines, shifts, materials, four orders of which three approved, three decisions, one verified saving, and one dataset with 200,000 production records.

| | SQLite | PostgreSQL |
|---|---|---|
| Database | 26.0 MB | about 44 MB |
| Backup file | 26.0 MB | 4.5 MB (compressed) |
| Backup with its list, median of 5 | 0.40 s (0.35 to 0.44) | 1.22 s (1.17 to 1.31) |
| Restore and compare | 0.50 s, median of 5 (0.42 to 0.54) | 2.52 s, one run |
| Start the app and calculate the 45 answers, before / after | 43.2 s / 38.9 s | 25.2 s / 23.2 s |

The last row is all 45 answers one after another, not the start of the app. Times depend on the load of the computer and the disk. Larger databases, network drives and cloud databases were not measured.

| Compared before and after | Result |
|---|---|
| Rows in all 70 tables, links, indexes, schema version | the same |
| Units produced 4,037,753,541; cost 110,132,711,359.92 | the same |
| Approved orders 123 (120 of them demo), 31,319,000 units, cost 846,255.95 | the same |
| Material reserved 80,761.97; units on the schedule 68,591.09 | the same |
| Savings: expected 15,940,802.16, recorded 246,914.56, verified 150,000.30 | the same |
| 45 answers: rankings, home, overview, profit opportunities, savings, return, schedule, conflicts, materials, orders and decisions of four datasets, and the plan of a new order | SQLite: identical. PostgreSQL: 42 identical, 3 differ only after the 9th digit, because rows are added up in another order |
| A new order on the copy | saved, approved once, second approval refused |

## Recovery tests
`tests/test_backup_recovery.py`: 26 tests. PostgreSQL 26 passed in 201 s. SQLite 25 passed and 1 skipped in 145 s; the skipped one only concerns PostgreSQL. "Killed" means that a separate process was ended by force at a chosen point.

| What happened | Result |
|---|---|
| Killed inside an approval, before it was saved | Database exactly as before. Approving again works once and gives the same rows and sums as an approval without trouble |
| An error at the very end of an approval | The same |
| Killed during an import | No record, no dataset. The uploaded file is still listed; importing it again works once |
| Killed after an automation step saved its work, before it was ticked off (orders, plant performance, profit leakage, stock, sustainability) | The run continues after 45 s without a sign of life. No second order or proposal |
| The same order sent again, or an automation started again | Still one order. No proposal twice |
| Real start of the app with a run half finished | Its own scheduler finished it |
| Killed during a backup | Only a `.part` file. The next backup with that name replaces it |
| Failed backup (damaged SQLite source; pretended full disk for `pg_dump`) | Nothing left behind, the older backup still restores |
| Half, changed, empty or unlisted backup; list damaged or of another database | Refused, nothing created |
| Restore over a database in use | Refused, unchanged |
| Records saved while `pg_dump` works | List and dump show the same moment |

To check that the tests can fail, the protection against a second order was removed for a moment: the test found 126 orders instead of 125.

## Mistakes found and corrected
1. **Late steps.** When a step takes too long, the app gives up on it, but the step keeps working. Orders were already protected. A report could still be e-mailed, and records from another system could still be imported, after the run was shown as failed. Both now look first whether the run was given up. A gap remains: an e-mail already being handed to the mail server, or an import that has already begun, cannot be called back. The import is still complete and never doubled.
2. **Failed SQLite copy.** It left a file called `.part` in the backup folder. It is now removed.
3. **Daily copies** had no list, so nobody could tell a damaged one from a good one.

## Remaining limits
* Loss of up to a day of work, or as long as the last backup is old. For less, schedule the command more often, or use the point-in-time recovery of the database host. That was not set up or tested.
* Nobody is told when a daily copy fails; it is only in the server log.
* After a real restore, an automatic report sent after the backup can be sent a second time, because the restored database does not know about it.
* A run that is interrupted four times is given up and shown as failed.
* Power failure and a broken disk were not tested. Killing a process does not test them.
* Not tested here: the Docker container, a hosted PostgreSQL, another PostgreSQL version, and copying a backup to another machine.

## Run it again
From `backend`; the two PostgreSQL databases must be new and empty.
```
python scripts/recovery_drill.py 200000
python scripts/recovery_drill.py 200000 postgresql+psycopg2://user@host/empty_1 postgresql+psycopg2://user@host/empty_2
python -m pytest -q tests/test_backup_recovery.py
TEST_DATABASE_URL=postgresql+psycopg2://user@host/empty_3 python -m pytest -q tests/test_backup_recovery.py    # the user must be allowed to create databases
```
