# Calculation validation report

31 December 2026. All data was simulated or made by a random generator. No company data was used, so this shows that the app follows its written rules, not that the rules or the input fit a real plant.

## Result
- Six groups of defects were found and fixed. Each has a test that failed before the fix. None of them came from the performance work.
- The performance work changed no answer: 2,064 answers of the code before and after it were compared on 12 messy datasets, with two seeds. The only difference was the time of the check in one answer.
- One rare limit remains, only above about 200 million units in one order (see "Known limits").
- Rules that the documents do not settle are listed as questions. They were not changed.

## How it was checked
`backend/tests/test_calculation_references.py` works out each figure a second time from `MANUFACTURING_CALCULATIONS.md` and `SCORING.md`: with plain loops, exact decimals, or by trying every possible answer. It does not use the app's calculation code for the expected answer. Seeds are fixed, so every run checks the same cases.

| Area | Second calculation | Cases (seed) | Allowed difference |
|---|---|---|---|
| Allocation of small orders, 1 to 3 plants, cheapest and fewest rejects | Every possible split is tried | 250 orders x 2 goals (11) | ₹0.0001 |
| Orders from records to rupees: making, rejects, freight in whole trucks, loading, set-up, capacity, stops, priority days, ready and delivery dates | Every number of units at the first plant is tried; each line in exact decimals | 40 orders (12) | ₹0.05 for a plan, ₹0.02 for a line, freight exact |
| Changeovers, line stops and approved work on one line | Walk through every minute | 14 schedules (13) | none for units and dates |
| Material need, loss, rejects, safety stock, confirmed and unconfirmed deliveries | Day by day | 12 recipes (14) | none for units, 0.01% for kilograms |
| Split tool: cost, quality, risk, balance, time | Every possible split is tried | 120 orders x 5 goals (15) | 0.001% |
| Plant outages, also overlapping | Count of working days | 25 (16) | none |
| Plant scores, coverage, ranking | Scales of SCORING.md, record by record, with gaps and zeros | 70 datasets (17) | 0.0000001 points |
| Comparison with other plants, monthly rates, weekly figures (made faster) | Plain sums | 45 datasets x 3 subjects (18) | rounding of the computer |
| Material use per day and delivery time (made faster) | Count by count | 12 histories (19) | rounding of the computer |
| Making, labour, energy and reject cost, revenue, contribution | Sums over records | 1 company, 200 records (20) | rounding of the computer |
| Best network plan and cheapest network split | Every plan in whole units is tried | 25 networks (21) | ₹0.000001 |
| Estimated, approved, reported and verified savings | Each kind added by itself | 120 proposals in every state (22) | rounding of the computer |
| What-If: freight, cost, rejects, and all three together | By hand | 6 rounds x 4 (23) | ₹0.05 |

Each area agreed after the fixes below.

**Larger runs, not part of the test file.** After the fixes: 4,800 allocation cases and 500 split cases x 5 goals, up to more than a billion units (seeds 21 to 24), and 1,500 cases of shared plant days with the old and new solver setting (seed 1, no difference).

**Old code against new code.** All reading pages, strategy, growth, freight, recommendations and the split tool ran on both versions, on three demo datasets and nine difficult ones: gaps, zeros, repeated rows, records without a product, ties, one row, one plant, all empty, all zero. Numbers had to agree to 1 part in 1,000,000,000. The changed files were also read line by line.

After the fixes the same comparison was run again. 67 of 1,032 answers differ for each seed, all in the places that were fixed: whole units instead of broken ones (in seed 2 an alternative split moved by one unit), totals of Decisions, and pages that open instead of failing.

## Defects found and fixed
| Defect | Effect | Example |
|---|---|---|
| Units made were worked out from whole good units and came out just below the true number | A plant that could just make an order was refused | "Cannot finish 4,000 units: about 4,000 units of free capacity (short by 0)" |
| The split tool added half units of several plants | An order that was one unit too large got a message about batch sizes, without the shortfall | 1,643.7 units at each of two plants: 3,287 asked, 3,286 possible |
| The solver's tolerance grows with the quantity | From about 1 million units (split tool) and 5 million (orders): up to a few units above a plant's capacity, a total that was off by a few units, or "impossible" for an order that fits | 513,303,460 units over three plants |
| Investment start page: no product capacity in the records, but a daily limit for the plant | Server error | |
| Plant comparison: records without output or plan, and an incomplete order book | Server error. It now says that capacity cannot be determined | |
| Measuring a decision whose dataset has no records | Server error, which also stopped the automatic tracking of all decisions | |
| Decisions page: totals used the newest 500 decisions only | Money saved too low, and different from Evidence, above 500 decisions | 520 decisions of ₹100: ₹50,000 instead of ₹52,000 |

The first two rows are one group and one commit. The Decisions list itself still shows the newest 500.

## Problems of the past, tested again
| Problem | Result | Where |
|---|---|---|
| 4,001 units where 4,000 can be made | Refused with a deadline, short by 1. 4,000 is accepted | `test_line_limits.py`, new file |
| Rounding without a deadline | See question 1 | `test_line_limits.py` |
| Planned line stops, output lost to outages | Correct | `test_line_limits.py`, new file |
| Splits that cannot be carried out, staff and material limits | Correct | `test_feasibility.py`, `test_line_limits.py`, `test_reference_detail.py` |
| Several automations at once, paused and waiting orders | Correct | `test_automation.py`, `test_orchestrator.py` |
| Orders approved in the same moment | Capacity was never used twice | `test_feasibility.py`, new file |

Edge cases in the new file: no capacity, no material, no time, no price (left open, never zero), zero, negative and broken quantities, a repeated order, damaged and useless Excel files, batches that contradict the quantity, and very large orders.

## Savings are kept apart
Estimated savings show the largest single idea and are never added. Approved savings are added, and where moving a product and improving it overlap, only the larger counts. Verified savings hold finance figures only. **Realised** is a mix by design: the finance figure where it exists, the reported one where it does not. The page Evidence shows the two separately.

## Questions for the company
1. **One unit when there are rejects.** Orders count good units, Select a Production Plant counts units made. Without a deadline, the number of days is right to within one good unit, so 4,001 made can be given the days of 4,000. Is that acceptable?
2. Should "realised" include reported amounts that finance has not checked?
3. Still open from `MANUFACTURING_CALCULATIONS.md`: what an order's saving is compared with, whether Trial plants count in network plans, whether the cost of a unit stays the same when volume moves, and whether half of the gap to the best plant is a fair target.

## Known limits
- Select a Production Plant can understate free capacity by about one unit where the reject share does not divide evenly. It does not overstate it by a whole unit.
- In 3,000 cases with very large quantities, one order of 213,000,005 units (fewest rejects) was still called impossible although it fits. No error was seen in the runs with small quantities.
- In one of 500 split cases, with 1.2 billion units, the solver alone went up to 0.7 units above a broken capacity. The app now rounds capacities down before it calls the solver.

## Not verified
- Any real company data: costs, capacities, prices, recipes, shifts, distances and reject rates.
- Whether forecasts, risk scores and target levels suit the business. Only the arithmetic was compared.
- Manpower, green, root cause and forecast pages as a whole have no complete second calculation. Their results before and after the performance work were compared, and labour and energy cost were added up again.
- Time zones other than the company's, and years of data at full size.

## Tests
All on one Windows computer, four files at a time, on the final code.

| Tests | SQLite | PostgreSQL 16 |
|---|---|---|
| New file, 23 tests | 23 passed, 52 s | 23 passed, 61 s |
| 12 older files on the same rules, 194 tests | 194 passed | 194 passed |
| Whole backend suite, 903 tests | 902 passed, 1 skipped (it is for PostgreSQL only) | 903 passed |

A first run on SQLite had four failures in `test_statements.py`. They came from the first version of the solver fix, which was then corrected. No existing test was changed.

## Run it again
```
cd backend
python -m pytest -q tests/test_calculation_references.py

# PostgreSQL: use an empty test database
TEST_DATABASE_URL=postgresql+psycopg2://USER@HOST:PORT/EMPTY_TEST_DATABASE python -m pytest -q tests/test_calculation_references.py

# files that check the same rules
python -m pytest -q tests/test_reference.py tests/test_reference_detail.py tests/test_line_limits.py tests/test_planner.py tests/test_feasibility.py tests/test_optimize.py tests/test_scoring.py tests/test_strategy.py tests/test_disrupt.py tests/test_automation.py tests/test_orchestrator.py tests/test_statements.py
```
The scripts for the larger runs and for the comparison with the old code were temporary and are not in the repository.
