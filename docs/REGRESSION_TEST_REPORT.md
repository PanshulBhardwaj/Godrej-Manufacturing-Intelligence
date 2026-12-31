# Regression test report

31 December 2026, final application code. Every test file ran in its own process with its own database.

| Tests | Passed | Failed | Skipped | Blocked |
|---|---|---|---|---|
| Backend, SQLite | 925 | 0 | 1 | 0 |
| Backend, PostgreSQL 16 | 926 | 0 | 0 | 0 |
| Frontend unit tests | 67 | 0 | 0 | 0 |
| Browser, desktop | 81 | 0 | 0 | 0 |
| Browser, planning | 8 | 0 | 0 | 0 |
| Browser, phone size | 45 | 0 | 6 | 0 |
| The same 6, forced to run at phone size | 6 | 0 | 0 | 0 |

`ruff` passes on `app` and `tests`. `eslint`: no error, one warning (a line of 411 characters). The production build of the frontend works.

At the start of this work there were 728 backend tests. 198 were added. The frontend and its tests were not changed.

## Every skipped test
| Test | Reason |
|---|---|
| `test_backup_recovery.py:219`, SQLite only | It checks something that exists only on PostgreSQL. It passes there. |
| Phone: scrolling, opening and tour light move smoothly (3 tests) | Marked "measured on the desktop size". They pass at phone size too. |
| Phone: back and keyboard in the tour | Marked "a keyboard". Passes. |
| Phone: light follows the window | Marked "a window that changes". Passes. |
| Phone: two people in one browser | Marked "the same on every size". Passes. |

The six were run in a scratch copy with the skip taken out. The marks in the project were left as they are, because their reasons are sound. "Phone size" is a browser that behaves like a phone, not a real phone.

## Changes to existing tests
* `test_operations.py` gained one test. No line of an existing test was changed or removed on this branch.
* New tests of this branch were corrected while they were written. The cache test accepts a difference of one part in 1,000,000,000, because PostgreSQL may return rows in another order and a sum then differs in its last digit.
* In an earlier change one quantity went from 10,000 to 4,000. The auditor judged it on its own: legitimate, because the plant's lines can make at most 4,800 by that date.

## Failures on the way
| What | Cause | Now |
|---|---|---|
| Cache test failed now and then on PostgreSQL | Last digit of a sum | Compared as above; repeated on both databases |
| Three cache tests failed after one of the changes | A real fault: old profit opportunities | Fixed |
| Three tests of the auditor failed | Real faults, see `PERFORMANCE_REPORT.md` | Fixed |
| Four statement tests failed after the first solver correction | The correction | Corrected |
| The last full run was stopped halfway | Too little free memory on the computer | Run again completely, results above |

## Not covered
A real phone, Safari and Firefox, Docker, a hosted database, e-mail to a real server, real company data.

## Run it again
```
cd backend && python -m pytest -q                                    # SQLite
TEST_DATABASE_URL=postgresql+psycopg2://USER@HOST/EMPTY_DB python -m pytest -q
cd frontend && npx vitest run && npm run lint && npm run build && npx playwright test
```
