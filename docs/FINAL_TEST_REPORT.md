# Test report

28 December 2026. Linux, 2 processors, Python 3.14.6, SQLite 3 and PostgreSQL 16, Node 22, Chromium. Simulated records only.

## Results
| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| Backend on SQLite | 631 | 0 | 0 |
| Backend on PostgreSQL 16 | 631 | 0 | 0 |
| Screen parts (vitest) | 28 | 0 | 0 |
| Browser journeys, pages and accessibility (Playwright) | 42 | 0 | 0 |
| Pilot rehearsal on PostgreSQL | 24 | 0 | 0 |
| ruff, tsc, production build, npm audit | pass | | |
| eslint | no error, 1 warning about a long line | | |

545 backend tests existed before this work, all of them still run.

## Against a separate calculation
| What | Cases | Result |
|---|---|---|
| Orders by day: cost, plants, dates, quality | 520 | all match |
| Orders by line and minute: free units, cheapest split, impossible orders | 600 | all match, free units within 1 unit |
| Random plants, schedule replayed minute by minute for shifts, stops, people, material | 300 | no rule broken |
| 90 demo orders, old version against new without set-up | 90 | identical |

To see whether these tests can fail, four faults were put into the planner on purpose: breaks ignored, losses ignored, deliveries usable a day too early, people counted twice. Each one was found.

## Approvals at the same moment
Three server processes, one database (SQLite, with the example set-up): 20 of 20 rounds of six approvals of one order booked it once. 20 of 20 rounds of two orders that do not both fit approved one. On PostgreSQL in the rehearsal: six orders at once, no hour or kilogram promised twice.

## Pilot rehearsal
`scripts/pilot_check.py` starts the real server with `ENVIRONMENT=pilot` on an empty PostgreSQL database: nothing without sign-in, no demo data, set-up by files, the maker cannot approve, a plant manager sees one plant and no order costs, restart keeps everything, automations run without a browser, dump and restore into a second database with the same rows in all 70 tables.

## Speed
One server process. The answer memory was off except in the last row. Each size was added to the same database, so the larger ones include the smaller.

| Median / 95% within | 5 plants, 3,600 records | 25 plants, 18,000 | 50 plants, 36,000 |
|---|---|---|---|
| Home | 0.51 s / 0.61 s | 2.07 s / 2.52 s | 3.68 s / 4.41 s |
| Performance dashboard | 0.15 s / 0.16 s | 0.67 s / 1.01 s | 1.41 s / 1.82 s |
| Plan one order, hour by hour | 0.23 s / 0.43 s | 0.97 s / 1.11 s | 2.32 s / 2.77 s |
| Schedule for a week | 0.07 s / 0.26 s | 0.24 s / 0.58 s | 0.67 s / 0.92 s |
| Materials | 0.02 s / 0.03 s | 0.06 s / 0.26 s | 0.15 s / 0.26 s |
| Set-up progress | 0.03 s / 0.04 s | 0.05 s / 0.08 s | 0.16 s / 0.29 s |
| Check approved orders | 0.03 s / 0.03 s | 0.04 s / 0.17 s | 0.08 s / 0.29 s |
| 10 people at once, 30 page requests, answer memory on | 0.40 s / 1.29 s | 1.37 s / 4.18 s | 3.21 s / 10.28 s |

No errors. Most memory used: 652 MB. What-if with 25 moved orders and two situations: about 6 s. Replay of 60 orders: about 9 to 20 s. This is a small local test and no proof for a busy company server.

## Changes on a copy of the installed database
The update adds tables and one automation. All earlier rows are unchanged, and the integrity check is ok.

## Not verified
- The container image: the image registry cannot be reached from here. The GitHub checks build and start it after the next push.
- Any run with real company data, with real users, or with a screen reader user.
- Live answers of a language model, e-mail sending, and any ERP connection.
- Heavy use by many people over a long time.

## After the review of the first page (29 December 2026)

What changed: exact wording on Home; the savings card is called an estimate; an order has one of six delivery states and "due soon" no longer counts as at risk; the level of every alert follows from its consequence and can be set under Settings; the age of the data stands at the top; Home and the performance dashboard no longer repeat each other; larger secondary text.

| Check | Result |
|---|---|
| Backend on SQLite | 655 passed, 0 failed (631 before, 24 new) |
| Backend on PostgreSQL 16 | 113 passed: the first page, statements, feasibility, approval safety and plain wording. The whole suite was not repeated on PostgreSQL |
| Frontend units | 28 passed |
| Browser (desktop and phone) | 54 tests. 51 passed in the full run; the 3 that failed (a plant chart that could not be reached with the keyboard) were fixed and passed when repeated |

One existing test changed: the allowed alert levels are now critical, high, warning and information.

Limits: the app records plans and bookings, not progress on the shop floor, so "on track" always means by the plan. The coloured lamps under Plants show the plant score and are not alert levels.

**First run on GitHub (29 December 2026).** The container was built and started for the first time, and its backup and restore worked. The whole backend suite passed on SQLite and on PostgreSQL (655 each). Two things failed and were fixed: the pilot rehearsal took "today" from a computer on UTC while the app counts days in India, and at a width of 1,024 pixels the menu bar was 2 pixels too wide until the font had loaded. The restore in the rehearsal also needs backup tools of the same version as the server (PostgreSQL 16); with newer tools it stops.
