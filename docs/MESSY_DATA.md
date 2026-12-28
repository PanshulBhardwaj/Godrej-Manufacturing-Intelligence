# Untidy data

Three rules:
1. **Layout is tidied automatically** and every step is shown on the screen.
2. **Anything that changes what a figure means is a question** with two answers. The import waits. The answer is kept with the name of the person (Data, Versions, "values tidied").
3. **What cannot be known is left out and counted**, never guessed. It lowers the data health score.

Code: `services/filefix.py` (finding the table, all importers), `services/cleaning.py` (questions), `services/ingestion.py` (numbers, dates, production import), `services/bizdata.py` `offers()` (the other importers), `services/quality.py` (score). Tests: `tests/test_messy_data.py`.

## Done automatically
Title lines, a row of units, repeated headings, total and note lines, blank rows, a cover sheet, several sheets with the same headings, one column per day, semicolons, tabs, UTF-16, web tables saved as .xls. Dates: ISO, day first, month first when a day above 12 proves it, 5-Jul-26, 05.07.26, 20260705, Excel day numbers. Numbers: ₹, Indian commas, 1.234,56 when the column proves it, 1.2 lakh, 1200 pcs, 2.5 hrs, 2:30. `N.A.`, `?`, `TBD`, `#DIV/0!` and similar mean empty. A total that carries a date is found by adding up the other rows. Plain copies are dropped.

## Asked first (daily production)
| Question | Raised when |
|---|---|
| Fill a name down | at least 30% of the cells are empty and the first is filled (merged cells) |
| Unit in the heading | lakh, crore, thousands, dozens, minutes, MWh |
| Unit nobody wrote down | downtime above planned hours in over 20% of rows and minutes would fit; production 1,000 or 100,000 times below capacity; cost the same against target cost |
| 0.95 and 95 in one column | availability only |
| Day or month first | the column proves both; or Excel swapped them |
| Date far from the rest | more than 60 days apart and under 5% of rows |
| Misspelt plant or product | very similar to exactly one known name; numbers inside the names must be equal |
| Several rows per day | add up (shifts, lines) or use the first; or, for a few days only, later row or first row |
| Value far from usual | five times above or below the median of that plant and product (12 values or more) |
| One plant in another unit | its cost per unit is five times that of the others for every shared product |
| Unreadable optional cell | empty only that cell, or leave out the row |

In the other importers (stoppages, orders, inspections, sales, stock, purchases, readings, manpower) names, merged cells and missing event numbers are offered as a tick box.

## Data health score
The four parts are as before. New: points are taken off, each with its reason: rows left out (with their share of production), empty cells, broken rules, dates that can be read two ways, future dates, figures that never change for weeks, a plant or a cost column in another unit. A complete, consistent dataset keeps the score it had. Plant scores are calculated as before.

## Not solved
* A wrong figure of normal size (9,800 instead of 9,300) cannot be recognised.
* If a few dates are month first in a day-first file, those with both numbers up to 12 cannot be told apart.
* Columns with meaningless or non-English headings: date, plant and product are found by their contents, the figures must be chosen once by hand. The choice is remembered for the same headings.
* Scanned paper, photos and PDF files are not read. Password-protected workbooks are refused.
* Two tables side by side on one sheet are read as one.
* Files loaded before this version do not know how many rows they lost, so their score has no such deduction.
* All tests use invented mess, made from the simulated data. Real files will show something new.

## Try it
`sample_data/simulated_messy_everything.xlsx` and `simulated_messy_shifts_and_lakhs.csv` under Data, Production data.
