# White marble and clear glass: report of 30 December 2026

Branch `feature/marble-glass-ui`. Only `frontend/` and these documents changed. No calculation, address or rule of the backend was touched.

## New
- Home: order form with Find Best Plant, savings, warnings panel, key figures, plant chart, dates, tables.
- Quick Search on every page, with questions understood and forms filled in. Ask in the corner of every page.
- Headings with ⓘ, compact warnings, one name for each page in menus, headings and search.

## Second round, after the owner's review (30 December 2026)
- Every box is clear glass, chosen from two pictures. The first build really bent and blurred the marble behind each box; he measured about 10 pictures a second, so it is now drawn with gradients. The marble no longer bends at the edge. A first version had blue and green light in the corners; he did not like it and it is gone. The menu is a white pill with reflections; the box around GMI is gone.
- All buttons are liquid glass: all white, with a navy line around the main action and what is chosen.
- The font is Montserrat, his choice.
- Home and Quick Search carry the split light of his recording.
- Plant Performance is two graphs: columns for each plant and lines for each month. Output against plan has no monthly figure, so it has columns only.

## Scrolling speed
Measured with everything drawn on the processor (2 cores, no graphics chip), 1536 x 864, the hardest case for an office laptop. Pictures a second, 60 is the most.

| Page | With real blur | Now |
|---|---|---|
| Home | 14 | 59 |
| Pending Approvals | 13 | 57 |
| Performance Dashboard | 16 | 60 |

## Not possible with the present data
- **Financial Impact of Delays**: no penalty or cost of a late order is recorded, so it is not shown.
- **Savings trend**: no result has been recorded yet, so there is no history to draw.
- **Targets**: only output (the plan) and cost (the benchmark) have one. The other figures have no Target or Status.

## Known limits
- Some text that comes from the server inside reports and approval cards keeps its former wording.
- Potential savings per month is a twelfth of the yearly estimate.
- Browser tests that described the former look were rewritten for the new one: colours, names, the place of the search and the length of Home on a phone (limit 4,800 px, before 3,000). No test was removed without a replacement.

## Tests on the finished version
| What | Result |
|---|---|
| Backend | 658 passed on the first round of this day; not run again, because no backend file changed since |
| Frontend units | 57 passed |
| Browser, desktop and phone, with the automatic accessibility rules on 45 pages in both views | 83 of 84 passed in the full run. The last one showed an older fault: on Company Setup the word "Saved" disappeared at once after a rule was changed. The rule itself was saved. This is corrected, and that group of 8 tests then passed. |
| Types, production build | no errors |
| Lint | no errors, 1 warning that was there before (a long line in `Setup.tsx`) |
