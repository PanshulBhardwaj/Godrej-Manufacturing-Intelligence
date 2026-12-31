# Setting up a pilot

The pilot runs beside your present planning. Nothing in this app starts production, buys material or writes to another system.

## 1. Install
**One server with Docker:** copy `.env.example` to `.env`, set `POSTGRES_PASSWORD`, `FIRST_ADMIN_NAME`, `FIRST_ADMIN_PASSWORD`, `DOMAIN` and `ENVIRONMENT=pilot`, then `docker compose --profile https up -d --build`. **Without Docker:** PostgreSQL 16 and Python 3.12, then in `backend`: `pip install -r requirements.lock`, `alembic upgrade head`, `uvicorn app.main:app`. More in [DEPLOY.md](DEPLOY.md).

`ENVIRONMENT` is development, demo, pilot or production. Any other value stops the start. Pilot and production always need sign-in and never load demo data, whatever other settings say.

## 2. Rehearse first
`python backend/scripts/pilot_check.py <empty database> <second empty database>` starts the real server as a pilot and goes through sign-in, set-up, planning, approval by a second person, six approvals at once, restart, automations, replay, backup and restore. All lines must say `ok`. Use empty databases only.

## 3. People and rights
Settings, People: add each person with a role. Plant managers see only their plants. Switch on **the two-person rule**: whoever made a proposal cannot approve it. Set approval limits per role. Use one account per person.

## 4. Enter the company
Follow Set-up, Progress, from top to bottom. [DATA_REQUIREMENTS.md](DATA_REQUIREMENTS.md) lists every field.
1. Plants, products, and which plant may make what.
2. Production records of at least 90 days.
3. Freight, units per truck, prices.
4. Lines, products per line, shifts, plant calendar, planned stops, changeovers.
5. Materials, recipes (draft, then lines, then approve), stock count, deliveries.
6. People per shift and crew per product.
7. Holidays, and "all open orders are in the app".
8. Past orders, for the replay.

## 5. First check
Plan three real orders that are already decided. A production manager checks by hand: free hours on the line, material needed, finishing day, freight. Write down each difference before going on.

## 6. Worker
The automations run inside the server process. Run **one** process. No browser has to be open. `/api/health/ready` answers 503 if the database or the scheduler is down: point your monitoring at it.

## 7. Backup and recovery
Compose makes a dump every day in `./backups` and keeps 7. Copy them to another machine.
Restore into an empty database: `pg_restore --no-owner -d <database> <file>.dump`, then start the app against it. Practise this once before the pilot starts. Checked backups and a rehearsal script: [BACKUP_RECOVERY_REPORT.md](BACKUP_RECOVERY_REPORT.md).

## 8. If something is wrong
| What you see | What to do |
|---|---|
| "No production line here is set up for …" | Add the product under Products per line |
| Partially verified | The plan names what is missing. Fill it in under Set-up |
| "Another approval is still being worked on" | Wait a moment and try again. Nothing was changed |
| The plan changed | Something was booked or changed after the proposal. Compare and decide again |
| Automations do not run | Automation centre, last run; then `/api/health/ready` and the server log. Each log line has a request number |

## Other systems
There is **no** SAP or ERP connector. The boundary is the set of import files in DATA_REQUIREMENTS.md, and a read-only data connection that has to be tested with your system. Stock, deliveries and shifts can be exported from the ERP to these files.
