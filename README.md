# Godrej Manufacturing Intelligence

Decides which plant should make an order, and shows what needs attention in the plants. It compares making cost, rejects, freight, capacity and dates, explains the answer, and lets a person approve or reject it.

> **All figures that come with it are simulated.** Only the plant locations are public knowledge. This is a student project, not a Godrej product, and it has not been used with company data.

## What it does
| Section | Pages |
|---|---|
| Planning and decisions | Plan production, Orders, Production schedule, What if for open orders, Plant selection, Disruption simulation, Network optimisation, Investment analysis |
| Performance and analytics | Performance dashboard, Plant issues, Compare plants, Plant performance trends, Product performance, Root cause analysis, Inventory forecast, Workforce cost, Energy and environment, Profit and cost leakage |
| Approvals and automation | Approvals, Approved plans, Issues in progress, Automation centre, Proof of savings |
| Data and configuration | Set-up (lines, shifts, materials, people), Import and validate data, Plants and products, Pricing and freight, Recommendation accuracy, Ranking sensitivity, Help and glossary, Settings |

Home shows five key figures, six shortcuts (your own choice), what needs attention, the best plant for each product, plant scores, savings and automation activity. The same names are used in every menu. There is a simple view (English or Hindi) and a detailed view.

**Nothing approves itself.** Approving an order reserves capacity inside this app. It does not start production, buy anything, or write to another system.

## Start it on Windows
You need [Python 3.11 or newer](https://www.python.org) and [Node.js 20 or newer](https://nodejs.org) (22 for the tests).
```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```
It creates the Python environment, installs the packages, fills an empty database with demo data and opens http://localhost:5173.

By hand, on any system:
```bash
cd backend && python -m venv .venv && . .venv/bin/activate      # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt && cp .env.example .env
uvicorn app.main:app --port 8000                                 # API description: http://localhost:8000/docs
cd ../frontend && npm install && npm run dev                     # second terminal
```
With one process: `npm run build` in `frontend`, then open the backend's own address.

## How it is built
```
frontend/   React, TypeScript, Tailwind, Recharts           src/pages  src/components  tests  e2e
backend/    FastAPI, SQLAlchemy, OR-Tools, pandas           app/routers  app/services  alembic  tests
```
| Part of `backend/app/services` | Job |
|---|---|
| `allocation.py` | Total delivered cost, capacity, approvals |
| `planner.py`, `feasible.py`, `timetable.py` | Lines, shifts, changeovers, people and material hour by hour; can it be done; the schedule |
| `resources.py`, `readiness.py` | Set-up lists, imports, history; what is still missing |
| `replay.py`, `roi.py`, `disrupt.py`, `worlds.py` | Past orders, verified savings, what-if on a copy |
| `solver.py` | One meaning for every solver result |
| `bizcal.py` | Company day, closed days, working days |
| `savings.py`, `freshness.py` | One yearly basis for savings; one answer to "how old is the data?" |
| `access.py` | Who may see and do what. Requests are refused unless a rule allows them |
| `homepage.py`, `plain.py` | Home and the plain sentences |
| `automation.py`, `workflows*.py` | Scheduled checks. They propose; they never act |

A question on the Ask page is answered by fixed calculations. A language model is optional, off by default, and never decides access or invents a figure.

## Settings (`backend/.env`)
| Name | Meaning |
|---|---|
| `ENVIRONMENT` | `development`, `demo`, `pilot` or `production`. The last two need sign-in, HTTPS cookies, and never contain demo data. Any other word stops the start |
| `DATABASE_URL` | SQLite by default; PostgreSQL: `postgresql+psycopg2://user:password@host:5432/godrej_mi` |
| `FIRST_ADMIN_NAME`, `FIRST_ADMIN_PASSWORD` | Create the first administrator for a pilot or production |
| `AUTO_SEED_DEMO` | Demo data for an empty development or demo database |
| `AUTOMATION_TIMEZONE` | The company's day and schedules (default `Asia/Kolkata`) |
| `LLM_*`, `INTEGRATION_*`, `SMTP_*` | Optional; empty means off. See `backend/.env.example` |

Never commit `.env`, and never paste a key into a chat.

**Database.** Tables are created at the first start. With PostgreSQL in production, `alembic upgrade head` runs at each start. Updates only add tables. SQLite is copied to `backend/backups` every day. An existing SQLite database gets new indexes only through `alembic upgrade head` (in `backend`, after a backup); without them the app gives the same answers, only slower with many orders.

**Sign-in and roles.** Development and demo start open: everyone who can reach the app is an administrator. Add people under Settings and require sign-in before anyone else uses it. Roles: CEO / Executive, Plant Manager (own plants only), Finance Manager, Operations Manager, Administrator. A person's role decides which figures reach the browser at all. Optional: approval limits, and a two-person rule.

**Demo mode.** `ENVIRONMENT=demo`, or the default. Simulated datasets are marked on every page. Keep real records in a separate installation with `ENVIRONMENT=pilot`.

**Going online.** `docs/DEPLOY.md` (one container, Docker Compose, Render). It has not been deployed yet.

## Tests
```bash
cd backend  && python -m pytest -q                 # also on PostgreSQL: set TEST_DATABASE_URL to an empty database
cd frontend && npm run lint && npm test && npm run build
cd frontend && npx playwright install chromium && npm run e2e      # the real app on a fresh database
```
GitHub runs all of this on every push (`.github/workflows/checks.yml`). Worth knowing:
* `test_approval_safety.py`: approvals at the same moment, limits shared by products, expired dates. It reads the stored records.
* `test_reference.py`: 520 varied orders against a separate calculation that tries every combination of trucks. `test_reference_detail.py`: 600 more with lines, shifts, people and material, minute by minute.
* `e2e/pages.spec.ts`: every page in both views, with the automatic WCAG 2.2 A/AA rules. That finds many problems, not all of them.

## How a plan is worked out
* **Cost** = making + rejected units + freight + loading + ₹15,000 set-up for each plant used. Part-filled trucks are paid in full.
* **Cost, speed and rejects** come from the last 90 days of the records. They are not quotes.
* **Capacity**: each product's own line, and the plant's total limit shared by all products, less every approved order. Approvals are handled one after another, and everything is checked again at that moment.
* **Days**: Monday to Saturday, except closed days entered under Settings. No holiday is assumed. Today counts as a working day; past days never do. Transit counts every day.
* **A changed plan** (plants, dates, freight, cost above ₹1, rejects) is shown beside the old one and must be reviewed again.
* **Savings** are stated for a year. Identified, waiting, approved and realised amounts are never mixed or added together.
* **Records** count as aging after 3 days and stale after 7. Both limits can be changed under Settings.
* **Truck CO₂** = route kilometres × 0.9 kg, full trucks, one way. The factor can be changed on the Energy and environment page.

Everything in detail: `docs/MANUFACTURING_CALCULATIONS.md`. What the company has to provide: `docs/DATA_REQUIREMENTS.md`. Pilot: `docs/PILOT_SETUP.md`, `docs/PILOT_EVALUATION.md`. State and test results: `docs/FINAL_IMPLEMENTATION_REPORT.md`, `docs/FINAL_TEST_REPORT.md`.

Look and design rules: `docs/DESIGN_SYSTEM.md`, `docs/REDESIGN_REPORT.md`. More: `docs/SCORING.md`, `docs/AUTOMATION.md`, `docs/ROOT_CAUSE.md`, `docs/MANPOWER.md`, `docs/MESSY_DATA.md`, `docs/ASK.md`, `docs/REMEDIATION.md`. Earlier phases: `docs/HISTORY.md`.

## Known limitations
* No real company data has been through it, and nobody outside the project has tested it.
* Materials, people, shifts and changeovers are checked only for plants where they are entered under Set-up. Every plan says what was not checked.
* Freight is a published or estimated truck price until contracted rates are entered.
* Without a complete order book, a plant's regular load is an estimate from recent plans, and the plan says so.
* Orders placed in another system are unknown here. Approving does not write to an ERP.
* Each plant is scheduled by a rule (fastest free line first). The schedule can be carried out, but a planner could sometimes fit in a little more.
* The container image has never been built here, because the image registry cannot be reached. The GitHub checks build it after a push.
* Run one server process: schedules and the memory of finished answers live inside it. Approvals themselves are safe with several.
* Many source lines are long, and answers of the server have no TypeScript types yet.
