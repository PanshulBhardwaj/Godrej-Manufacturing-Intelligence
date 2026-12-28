# Implementation tracker

Branch `final-transformation`, from `1ccc45c`. Last update 28 December 2026.

## Milestones
| # | Milestone | State | Evidence |
|---|---|---|---|
| 0 | Baseline | Done | 545 backend tests on both databases, 26 browser, 20 screen tests before the first change |
| 1 | Data models, calendars, shifts, versions | Done | Migration 0009, `test_setup.py`, `test_planner.py` |
| 2 | Lines, stops, changeovers | Done | `test_planner.py`, `test_feasibility.py` |
| 3 | Materials, recipes, reservations | Done | same |
| 4 | People and labour | Done | same |
| 5 | One calculation, schedule and approval | Done | `test_feasibility.py`, `test_reference_detail.py`, existing approval tests |
| 6 | Background checks | Done | `test_promise.py`, `scripts/pilot_check.py` |
| 7 | Replay, verified savings | Done, on simulated records | `test_replay.py` |
| 8 | What-if comparison | Done | `test_disrupt.py` |
| 9 | Home per role, Ask, set-up centre | Done | `test_ask_plan.py`, `test_setup.py`, browser |
| 10 | Deployment and speed | Done, except the container itself | `scripts/pilot_check.py`, `scripts/benchmark.py` |
| 11 | Design and accessibility | Done by automatic rules and by looking. No test with users | `e2e/pages.spec.ts` |
| 12 | Regression and reference cases | Done | [FINAL_TEST_REPORT.md](FINAL_TEST_REPORT.md) |
| 13 | Documents and assessment | Done | [FINAL_IMPLEMENTATION_REPORT.md](FINAL_IMPLEMENTATION_REPORT.md) |

## Decisions
- New tables only. An order from before the set-up keeps working and counts in the daily totals.
- The older daily calculation stays. Where lines are set up, the lower of the two results counts. Without set-up the results are the same as before.
- One company time zone, not one per plant. All plants are in India.
- Company holidays stay under Settings. The plant calendar is only for one plant.
- Example lines and recipes are loaded only when somebody presses the button, and never on a pilot.
- No SAP or ERP connector was made or pretended.

## Existing tests that were changed, and why
| Test | Change |
|---|---|
| `test_approval_safety.py`, migration test | It checked "up to the newest". It now names 0008, because 0009 exists. 0009 has its own test |
| `test_automation.py`, number of automations | 20 → 21, because the promise check was added |

## Commands
`python -m pytest -q` · `TEST_DATABASE_URL=… python -m pytest -q` · `ruff check .` · `npm run check` · `npm run e2e` · `python scripts/pilot_check.py <db> <db2>` · `python scripts/benchmark.py`

## Next step
Company data. See class B and C in the final report. Feature work is frozen.
