# Progress and handoff

Status words: **Done** = built, tested in code and used in a browser. **Partial** = the stated part works. **Not started** = no code, and the app says so.

| Master-prompt section | Status | Notes |
|---|---|---|
| 2 Audit | Done | `docs/AUDIT.md` |
| 4 Plant intelligence | Partial | Overall, per-category and per-product ranking, comparison, reasons, history. No rework or yield data |
| 5 Product intelligence | Done | Selection, alternatives, reasons for exclusion |
| 6 Order allocation | Done | Landed cost, split, deadline, priority, order book, approval, Excel report |
| 7 Profit intelligence | Partial | Contribution, cost structure, costed opportunities. No supplier, inventory or overhead data |
| 8 What-if | Partial | Plant outage, moving production, new plants. Not yet: changing prices, wages, energy, freight or yield; saving and duplicating scenarios |
| 9 Plant management | Done | Draft, readiness check, activate, deactivate, archive, restore |
| 13 Logistics | Partial | Routes, freight, contracted rates. No shipment history or consolidation |
| 17 Decision tracking | Done | Approve, reject, defer, owner, due date, actual saving, success rate |
| 18-19, 26-27 Agents and assistant | Partial | Eleven question types by fixed rules, plus an optional AI layer: 5 reasoning agents, orchestrator, 10 approved tools, follow-up analysis, sentence checks. Not yet run against a paid or free provider's live service |
| 21 Ingestion | Partial | Production data. Not yet: orders, lanes, prices as files |
| 14 Sustainability | Partial | Energy cost only |
| 15 Risk | Partial | Outage only |
| 25 Reports screen | Not started | Excel exports exist on each page |
| 16 Strategy | Partial | Six network strategies over 1 to 60 months, recalculated without double counting. No demand forecast or project costs |
| 10 Demand, 11 Inventory, 12 Procurement | Not started | Need data that is not in the system |
| 28 Motion and 3D | Not started | Basic transitions only |
| 30 Logins and roles | Not started | One admin token |
| Automation milestone 1 | Done | Engine (schedule, events, manual, conditions, retries, resume, history), Plant Performance, Profit Leakage, Order Processing, Automations and Approvals screens, morning briefing. See `docs/AUTOMATION.md` |
| Automation milestones 2 and 3 | Not started | Data ingestion automation, demand and inventory; executive reports, ROI tracking, complete Automation Center |
| 33 Windows start script | Done | Tested with PowerShell 7 on Linux; not yet run on Windows |

## Verification
* 183 automated tests, passing on SQLite and on PostgreSQL 16. The AI tests use a scripted stand-in provider that speaks the real formats; they prove routing, checking and fallback, not reasoning quality.
* AI layer with a real but tiny model (SmolLM2-135M, run locally): its output was unusable, the checks rejected it, and the correct fixed-rules answer was shown.
* AI layer with a capable model: Claude answered the app's prompts by hand through a relay during development. One full run of the 12-month question, in the browser, including three follow-up analyses.
* NOT tested: a live call to Anthropic, OpenAI, Gemini or Ollama. The request formats follow their published documentation.
* The allocation optimiser is checked against brute force on small cases and with 50 plants.
* Upgrade tested on a copy of the owner's database: every existing row unchanged.
* Browser run in India time: all 16 pages and every new workflow, at desktop width; 11 pages at phone width.
* Not tested: Docker, more than one simultaneous user, real company data.

## Next steps, in order
1. **Real data kit:** request sheet, Excel template and masking script; import orders, freight rates and prices from files. *Done when a masked sample loads without editing code.*
2. **Full scenario simulator:** price, wage, energy, freight, yield and demand changes on the landed-cost engine; save and compare. *Done when a saved scenario reproduces the same numbers and no operational row changes.*
3. **Logins and roles:** viewer, planner, approver, admin, with names in the audit trail. *Done when a planner cannot approve.*
4. **Investment planner:** cash flow, payback, NPV, IRR and sensitivity from entered assumptions. *Done when results match a spreadsheet.*
5. **Demand, inventory, procurement:** after the matching data exists.
6. Reports screen and motion.

For the AI layer: run `scripts/demo_ceo.py` with a real key, then collect 20 to 30 real questions with expected routes and score each model on them. *Done when the chosen model picks the right route and passes the sentence checks on at least 9 in 10.*

## Files added
backend: `services/{allocation,logistics,profit,decisions,assistant,strategy,llm,toolbox,orchestrator}.py`, `scripts/demo_ceo.py`, `routers/enterprise.py`, `alembic/versions/0002_*.py`, `tests/{test_enterprise,test_assistant,test_strategy,test_orchestrator}.py`
frontend: `pages/{Allocation,Profit,Decisions,Ask,Logistics}.tsx`, `components/PlantAdmin.tsx`
root: `start.ps1`, `docs/`

## Ask upgrade: question engine, rules and roles
Done and tested: free-form questions, follow-ups, several questions in one message, what-ifs, roles, access keys, admin-changeable rules, security log, private conversations. See `docs/ASK.md`.
One older test changed: "Where should we invest our next ₹50 crore?" was expected to be unsupported and is now answered as a test of what the money must earn. One prompt-injection test now expects the question to be stopped before it reaches the model.
Not tested: a live AI provider, real company data, Docker, Windows.

## Operations release: finalise, complete, test, prepare deployment
Done: see `docs/STATUS.md`. New backend: `services/{bizdata,demand,green,maximise,invest,asktopics,workflows_ops,integrations,backup,logs,seed_business}.py`, `routers/{ops,system}.py`, migration `0005`. New screens: `DemandStock`, `Sustainability`, `Maximise`, `Investments`, `components/{BusinessData,System,charts}.tsx`.
**Exact next step:** choose a host, push the code to the private repository, and follow `docs/DEPLOY.md`. Then load one masked real file per kind of data.

## Manpower and run pages (27 December 2026)
* Database: one new table `workforce_records` (migration 0006). Nothing existing changed.
* Backend: `manpower.py`, `workflows_people.py`, `seed_people.py`; run detail, history, stop and recovery in `automations.py`.
* Screens: `Manpower.tsx`, `AutomationRun.tsx`, `Automations.tsx` (activity, all, history), `Guide.tsx`, `help.ts` (all explanations in one file), `help.tsx`.
* Tests: 322 kept, 32 added. SQLite, PostgreSQL 16 and Python 3.14.

## Audit fixes (27 December 2026)
* No database migration. New rows in `settings` (`rules`) and new fields inside existing JSON columns.
* New: `freshness.py`, `provenance.py`, `reliability.tsx`, `SCORING.md`, `test_audit_fixes.py`.
* Older expectations changed: one, the headline for old data (asked for in the remediation).

## Root cause intelligence (28 December 2026)
* Database: nine new tables (migration 0007). No earlier table changed. The migration can be undone.
* Backend: `reasons.py`, `eventdata.py`, `rootcause.py`, `causes.py`, `impact.py`, `investigate.py`, `dashboard_causes.py`, `askcauses.py`, `workflows_causes.py`, `routers/rootcause.py`. The importer, approvals, decisions, Ask, access and automation engine were extended, not copied.
* Screens: `RootCause.tsx`, `Investigations.tsx`, `causes.tsx`; import, Plant Rankings and Ask extended.
* Details: `docs/ROOT_CAUSE.md`. Tests: `test_root_cause.py`.
* Older expectation changed: the number of automations, 15 to 20.
* Small older faults fixed on the way: material availability was shown as 8597%, and a day could be shown as the day before in India.

## Untidy data (28 December 2026)
* New: `filefix.py`, `cleaning.py`, `test_messy_data.py` (37 tests), two practice files. No database change.
* Changed: `ingestion.py`, `bizdata.py`, `eventdata.py`, `quality.py`, `routers/data.py`, `routers/ops.py`, the import screens and the quality report.
* Fixed: an infinite value crashed the upload; cost in lakh was read as rupees; shifts were dropped as duplicates; dated totals were counted; month-first dates were misread; the health score ignored lost rows.

## Simple view and glass look (28 December 2026)
* New: `plain.py`, `test_plain.py`, `prefs.ts`, `components/simple.tsx`, pages Home, MyPlants, Problems, More, Add. No database change.
* Changed: menu, styles of all pages, file upload, approvals and Ask. A fault in one page no longer blanks the app.

## Best plant and sliding menu (28 December 2026)
* New page `Choose.tsx` in the menu. Home answers the same question for every product at once; the line about plants needing help is gone. Problems moved under More.
* Fixed: 'fastest' in Order Allocation ignored Sundays and could pick a plan that arrives a day later.
* The marker of the menu slides to the chosen page and pages slide in from that side. Switched off when the computer asks for less motion.

## Home with every service (28 December 2026)
* Home now shows 12 service icons, the best-plant answers, what is open today, seven live figures and four planning tools. New request `/api/simple/tile/{key}`. No database change.
* Fixed: the one-line summaries of stock and savings did not repeat the full permission check of their detailed pages, so a person limited to one plant could request company-wide lines directly.

## Speed (28 December 2026)
* New: `services/quick.py` (finished answers are kept until the data changes), `warm.py` (main pages prepared at the start), `test_speed.py` (10 tests). No database change.
* One query per row removed from savings, energy, transport, root cause, automations and freight. Scores, manpower, energy and root cause work on plain arrays. 322 saved answers of all three demo datasets are the same as before.
* The browser shows a page it has seen at once and checks it again in the background; the same question at the same moment is sent once.
* Full page load on the test computer: Home 4.6 s before, 0.3 s now; Find causes 3.6 s before, 0.15 s now.
* Limits: with several server processes (`WEB_CONCURRENCY` or `--workers` above 1) the memory switches itself off. If another program writes to the database file directly, an answer can be up to 30 minutes old. `ANSWER_MEMORY=false` switches it off.

## One button for all automations (28 December 2026)
* New: `services/checkall.py`, `/api/automation-check`, page `CheckAll.tsx`, `test_checkall.py` (4 tests). No database change.
* One press starts every check that is switched on, as normal runs. The page then shows at most five results, one per check and two per plant, in the fixed order written in `WEIGHT`. All other checks open under *View more details*.
* Left out of the press: the three management reports, because they repeat the others, and order processing, because it needs an order. Both keep running as before.
* The older page with every automation, its settings and the history is at `/automations?tab=all`.

## Published truck prices (28 December 2026)
* New: `services/public_rates.py` (45 routes with source, read from raaho.in, fr8.in, trukky.com, truckguru.co.in), a switch on Logistics & Prices, `test_public_rates.py`. No database change. Order: entered rate, then published price, then estimate from distance.
* 15 routes are published for the market city nearest to the plant, 30 are worked out from published ones. They are asking prices without GST, not contracts.
* The best plant changes in 2 of 45 combinations of product and city (Cinthol and Godrej No.1 to Lucknow). In this simulated data the making cost decides, not the freight.
