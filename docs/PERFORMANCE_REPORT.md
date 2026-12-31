# Performance report

31 December 2026, compared with the version just before the performance work. One Windows 11 computer (32 threads, 16 GB), Python 3.14, PostgreSQL 16 and SQLite on the same machine, other desktop programs open. All data is made up. No figure is estimated.

## Result
| | Goal | Measured | |
|---|---|---|---|
| Home page complete in a real browser, first load, p95 | 3 s or less | **3.70 s** (20 loads; median 3.20 s) | **Missed** |
| Less time than before | 85% or more | 89% at the median, 88% at p95 | Reached |
| Stretch goal | 2 s | not reached for the first load | Missed |
| Home page opened again, p95 | | 0.27 s (before: 0.42 s) | |
| No material regression elsewhere | | One found, see below | Not fully reached |

"Complete" means: every request has ended and no placeholder is left on the page. "First load" means a server that has just started and remembers nothing.

## Why it was slow
1. Every figure read all production records again, 24 columns with joins, about six times for one home page.
2. Any change to any table threw away every remembered answer.
3. With many orders: every order and decision was loaded as a full object, and `order_allocations.order_id` had no index, so the table was read from start to end hundreds of times.

## What changed
* Records are read once and shared; figures made only of them are kept with them. Every kept result knows which tables it was made of and is dropped when one of them changes, and after 30 minutes at the latest.
* Requests of one page that need the same figure wait for one calculation instead of each doing it.
* Sums over orders and decisions are made by the database or from a few columns.
* Three indexes (migration 0010, no data changed). The auditor's EXPLAIN on 100,000 orders: finding the plan lines of an order and the decisions of an order went from reading the whole table to the index; counting decisions by status uses the index alone; **finding completed decisions of a dataset does not use the new index**.

## Before and after
Dataset: 391,500 production records. Seconds, median. Before: 3 runs (browser: 5). After: 5 runs (home on PostgreSQL and browser: 20). "First" = nothing remembered. "After a change" = something unrelated was saved. One request each, without a browser.

| Operation (PostgreSQL) | Before, first | After, first | Improvement | Before, after a change | After, after a change | Status |
|---|---|---|---|---|---|---|
| Home page in a browser | 29.08 | 3.20 | 89% | | | faster, p95 goal missed |
| Home | 14.50 | 1.40 | 90% | 14.40 | 0.21 | faster |
| Simple first page | 2.30 | 1.06 | 54% | 2.28 | 0.01 | faster |
| Overview | 5.63 | 1.77 | 69% | 5.54 | 0.18 | faster |
| Rankings | 2.61 | 1.05 | 60% | 2.38 | 0.01 | faster |
| Trends | 3.17 | 1.56 | 51% | 3.11 | 0.08 | faster |
| Products | 2.40 | 1.01 | 58% | 2.43 | 0.24 | faster |
| Root cause | 9.68 | 2.79 | 71% | 10.28 | 2.11 | faster |
| Profit | 2.61 | 0.98 | 62% | 2.48 | 0.03 | faster |
| Profit opportunities | 2.53 | 1.16 | 54% | 2.63 | 0.16 | faster |
| Money tile | 5.30 | 1.24 | 77% | 5.00 | 0.21 | faster |
| Savings | 2.87 | 1.21 | 58% | 2.56 | 0.17 | faster |
| One plant | 3.45 | 1.84 | 47% | 3.34 | 0.85 | faster |
| Data quality | 5.09 | 2.15 | 58% | 5.20 | 1.20 | faster |
| Plant comparison | 2.54 | 0.99 | 61% | 2.45 | 0.14 | faster |
| Split of an order | 2.33 | 1.05 | 55% | 2.56 | 0.19 | faster |
| **Overview of one product** | 1.03 | 1.45 | **41% slower** | 1.09 | 0.11 | regression, first load only |

SQLite, first load: home 14.13 → 2.62, overview 5.37 → 3.00, root cause 8.94 → 4.19, trends 2.82 → 2.77, data quality 5.01 → 3.38. Most other pages stay between 2.1 and 2.6 s, because reading the records takes about 2 s there. After an unrelated change they need 0.01 to 0.85 s instead of 2 to 5 s (root cause 2.12, data quality 1.18). Overview of one product: 1.21 → **2.81**.

**The regression.** Before, a page filtered to one product read only that product. Now the first request reads all records, which every later page uses. It shows only when such a page is the very first after a start or after new records.

| Other work | Dataset | Before | After |
|---|---|---|---|
| Automatic tracking of decisions | 1,000 orders, 612 decisions | 153 s | 2.8 s |
| Totals of Decisions, counting every decision | 62,000 decisions | 13.9 s (first correct version) | 0.4 s |
| Set-up of lines and materials, read for each plan | 100,000 orders | 0.59 s | 0.37 s |
| All 80 reading pages, one after the other | 100,000 orders | 113.9 s | 40.1 s (one run, before the last changes) |

Peak memory of the PostgreSQL run: 785 MB after. It was not recorded for the old version, because that run was cut off; the auditor measured 1,364 MB before and 595 MB after in a shorter run.

## Are the answers the same?
* 19 answers on 391,500 records, both databases: equal to one part in 1,000,000,000, apart from 18 values of the split tool. All 18 come from the corrected capacity (144,656 whole units instead of 144,656.2).
* The calculation check compared 2,064 answers and the auditor 1,610 on untidy data. See `CALCULATION_VALIDATION_REPORT.md`.

## Mistakes made on the way
All found by tests before the end, and fixed on this branch:
* Figures read before somebody else's change could be kept as new.
* Shared profit opportunities stayed old after a change.
* A decision with a measurable title but the category of an order lost its measured result.
* Changes made by another program were never noticed (found by the auditor).

## Still slow
* First load with many records: reading takes about 0.9 s on PostgreSQL, 2 s on SQLite.
* Root cause: 2 to 3 s even when the records are in memory.
* A what-if with 100,000 orders: about 5 s, and it holds up everybody else. See `LOAD_TEST_REPORT.md`.
* The return-on-investment page sends every decision: 25.8 MB with 96,000 of them.

## Run it again
From `backend`, with an empty PostgreSQL database:
```
python scripts/perf_bench.py build postgresql+psycopg2://USER@127.0.0.1:5432/bench
python scripts/perf_bench.py time  postgresql+psycopg2://USER@127.0.0.1:5432/bench 20 home
python scripts/perf_bench.py time  postgresql+psycopg2://USER@127.0.0.1:5432/bench 5
python scripts/perf_bench.py save  postgresql+psycopg2://USER@127.0.0.1:5432/bench new.json      # the same with the old code, then:
python scripts/perf_bench.py diff  old.json new.json
```
For an older version: check it out into another folder and copy `scripts/perf_bench.py` into it. The browser script was temporary and is not in the repository.
