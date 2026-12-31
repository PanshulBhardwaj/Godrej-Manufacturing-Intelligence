# Load test report

31 December 2026. Made-up companies from `scripts/scale_data.py` (seed 1), PostgreSQL 16, one server process, load made on the same computer (32 threads, 16 GB). Each person waits about 1 s between requests. Steps of 20 to 30 s, so p95 and p99 rest on few requests and move by several seconds from run to run.

## Result
* **Correct under load:** in all runs below the 12 checks of the stored data held before and after, also with 50 people changing things at once. The new version gave no error.
* **Quick enough for** about 10 people working at the same moment with 1,000 or 10,000 orders, and about 5 with 50,000 or 100,000.
* **50 or 100 people at once were tested and are too slow.** They get correct answers after a long wait.
* **The limit is one processor core.** Python runs one calculation at a time in a process. More database connections would not help.

## Sizes
| Company | Orders | Rows in all tables | Production records | Decisions |
|---|---|---|---|---|
| 1k | 1,000 | 57,053 | 24,013 | 1,046 |
| 10k | 10,000 | 187,305 | 36,935 | 9,683 |
| 50k | 50,000 | 679,675 | 109,820 | 48,125 |
| 1m | 100,000 | 1,094,133 | 109,820 | 96,108 |

Finished orders carry short stored plans (2 kB instead of about 15 kB). A company that has really run for years has a larger database.

## Response times
Seconds. "Changes" = reading plus about 5% real work: orders made, approved and cancelled, automations started, files uploaded.

| Company | Users | Before, reading: p95 | After, reading: median / p95 / p99 | Requests a second, before → after | After, with changes: median / p95 / p99 |
|---|---|---|---|---|---|
| 1k | 5 | | | | 0.04 / 0.7 / 1.8 |
| 1k | 10 | | | | 0.08 / 1.1 / 4.2 |
| 1k | 25 | | | | 0.4 / 4.1 / 9.0 |
| 1k | 50 | | | | 2.7 / 9.8 / 13.0 |
| 10k | 1 | 5.0 | 0.05 / 2.2 / 2.2 | 0.5 → 0.7 | 0.05 / 1.2 / 2.1 |
| 10k | 5 | 7.2 | 0.02 / 0.6 / 2.1 | 1.3 → 4.1 | |
| 10k | 10 | 16.8 | 0.08 / 1.3 / 3.5 | 1.4 → 7.1 | 0.1 / 1.6 / 4.2 |
| 10k | 25 | 42.5 | 0.3 / 3.8 / 11.9 | 1.3 → 9.7 | 0.4 / 5.7 / 15.2 |
| 10k | 50 | 60.0, 6 timeouts | 2.2 / 9.8 / 21.2 | 1.4 → 8.1 | 3.7 / 17.5 / 22.4 |
| 10k | 100 | | 5.7 / 16.1 / 23.9 | → 7.5 | |
| 50k | 5 | | | | 0.2 / 2.4 / 9.0 |
| 50k | 10 | | | | 0.8 / 10.9 / 17.9 |
| 50k | 25 | | | | 1.0 / 17.9 / 31.7 |
| 50k | 50 | | | | 6.3 / 36.2 / 46.3, stopped early |
| 1m | 1 | 11.4 | 0.6 / 4.8 / 4.8 | 0.2 → 0.4 | 0.5 / 4.5 / 4.5 |
| 1m | 5 | 21.4 | 0.07 / 1.8 / 9.7 | 0.6 → 3.0 | 0.3 / 2.9 / 7.9 |
| 1m | 10 | 34.7 | 0.3 / 11.0 / 21.8 | 0.9 → 3.0 | 0.8 / 11.6 / 20.2 |
| 1m | 25 | 60.0, 6 timeouts | 0.9 / 9.3 / 34.6 | 0.6 → 4.6 | 2.0 / 14.4 / 23.9 |
| 1m | 50 | | 4.1 / 15.5 / 43.3 | → 3.8 | 6.6 / 25.4 / 35.4 |
| 1m | 100 | | 12.0 / 34.9 / 49.6 | → 3.9 | |

Empty cells were not measured. Processor: up to about one core from 10 users on. Most memory of the new server: 310 MB (1k) to 702 MB (1m); the old one reached 2,690 MB with 25 users. Database connections: at most 15, which is all the app opens. At most 5 waited for a lock.

## Races and duplicates
* Refusals by a rule (HTTP 409 or 422), such as an order whose plan had changed, are counted apart and are correct behaviour. There were at most one per step.
* The auditor approved one order 8 times at the same moment: 1 approval, 1 decision, 1 log entry. 6 orders competing for the same capacity stayed within it. 6 imports of one file gave one import. Both databases.

## Several processes do not help today
Four processes with 100,000 orders, reading: p95 8.7 s with 10 users, 11.7 s with 25, 33.2 s with 50. With one process: 11.0, 9.3 and 15.5 s. Processes cannot see each other's changes, so each forgets everything after a request. That is safe, but slow. **Run one process.** (Processor and memory shown by the tool for this run belong to the parent process only and are not quoted.)

What a next step would need: a sign of change that all processes can see, for example a counter in the database, and the long calculations (what-if, company plan) in a process of their own. This was not built.

## Runs that were thrown away
Two, because Windows went to sleep in the middle or because tests ran at the same time and memory was short. The step with 50 users and 50,000 orders stopped itself when less than 1 GB of memory was free; other programs on the computer used most of it.

## Not tested
A real server, network or proxy; signing in under load; steps longer than about a minute, so also memory growth over days; more than 100 users; more than 100,000 orders; SQLite under load; the old version with changes at the same time.

## Run it again
```
python scripts/scale_data.py --url postgresql+psycopg2://USER@127.0.0.1:5432/EMPTY --size 10k --seed 1 --today 2026-12-31
#   50,000 orders: --size 1m --orders 50000        100,000 orders: --size 1m
DATABASE_URL=... AUTOMATION_WORKER=false python -m uvicorn app.main:app --port 8000      # sign-in off, only made-up data
python scripts/load_test.py --base http://127.0.0.1:8000 --db-url postgresql+psycopg2://USER@127.0.0.1:5432/DB --users 1,5,10,25,50,100 --seconds 30 --mode read --out result
#   with changes: --mode mixed
```
