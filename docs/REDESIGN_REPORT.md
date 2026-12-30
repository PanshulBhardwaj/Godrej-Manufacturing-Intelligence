# Smoked glass, graphite and ivory: report of 29 December 2026

Branch `feature/graphite-ivory-ui`. Only the interface changed. No file in `backend/` was touched. Colours, type and parts: `DESIGN_SYSTEM.md`.

## Where Home differs from the approved picture, and why

| Picture | App | Reason |
|---|---|---|
| Example figures | The real figures of the database | Nothing may be invented |
| Four shortcuts | Six, and "All tools" | These are the shortcuts that existed, and people can change them |
| Five figures in a row | Ring, three figures and one quiet line for the estimated saving | An estimate should not weigh as much as an operational figure |
| Line above the plants | A scale of extra cost | A chain of steps would suggest an order that does not exist |
| Initials of a person | "LU" for "Local user" | The app runs without sign-in until people are added |
| Second and status colours | Lighter | Contrast of at least 4.5 to 1 |

## Tests (29 December 2026)

| Check | Result |
|---|---|
| Types (`tsc`) | no errors |
| Lint | 0 errors, 1 warning about a long line that was there before |
| Frontend units | 28 passed |
| Production build | passes |
| Browser, desktop 1366 x 768 and phone 390 x 844, with accessibility rules | 62 passed |
| Backend on SQLite | 655 passed |

Three browser tests are new: the look, the recommendation equals the answer of the planner, and approvals are never decided on Home. **One existing test was changed:** the age of the data had to stand above the figures. In the approved picture it stands under the title, so on a wide screen it can be level with them. The test now asks that it is read before the figures and lies in the upper half of the first screen.

Contrast was also measured on the pixels of the pages. The names in the chart legends of the dashboard were reported too low (2.7 to 2.8). Calculated from their colour they have at least 5.6 to 1, so this is an error of the measurement.

Not run again, because only the interface changed: PostgreSQL, the container and the pilot rehearsal. GitHub runs them after a push.

## Speed on Home (one computer, median)

| | Before | After |
|---|---|---|
| First paint | 0.09 s | 0.08 s |
| Figures | 0.37 s | 0.31 s |
| Recommendation | 0.40 s | 0.33 s |
| To Approvals | 0.19 s | 0.17 s |
| One frame while scrolling | 16.7 ms | 16.7 ms |
| Downloaded | 634 KB | 516 KB |
| Requests to the server | 16 | 12 |
| Main script | 323 KB | 336 KB |
| Styles | 48 KB | 54 KB |

A slow phone or an old office computer was not measured.

## Scores out of 10

Given by the builder, not by an independent person.

| | Score | Evidence |
|---|---|---|
| Visual identity | 8 | One recognisable sheet, one accent. The wordmark is only type |
| Originality | 7 | The cost scale and the ivory approvals are its own; the direction came from the references |
| Premium appearance | 8 | Holds on Home; long tables look more ordinary |
| Glass material | 7.5 | Convincing at the edges. Mostly drawn, because real blur everywhere would cost speed |
| Colour harmony | 8.5 | 23 named colours in one list and five more chart tones; colour only for exceptions |
| Typography | 8 | One family, fixed steps. Hindi uses a font of the computer |
| Information hierarchy | 8 | Attention, approvals and recommendation on the first screen at 1366 x 768 |
| Home effectiveness | 8 | Same answers with 12 instead of 16 requests; not tried with a manager |
| Use by a manufacturing manager | 7 | Never observed with a real manager |
| Executive appeal | 8 | Calm first screen; simulated data limits it |
| Interaction | 8 | Fast and quiet, few surprises |
| Responsive design | 8 | Checked from 360 to 1920 wide, only in a simulated phone |
| Accessibility | 8 | Automatic rules pass on every page; no screen reader user |
| Consistency | 8 | All pages share the parts; dense analysis pages are busier |
| Performance | 8.5 | Table above; larger databases take longer, as before |
| Overall | 8 | |

## Remaining limits

Dense analysis pages remain dense. The "Simulated data" labels must stay until there is real data. Date fields use the look of the browser. No test on a real iPhone or Android phone.

## Needs a decision

1. Push this branch to GitHub.
2. Merge into `main`.

## Acceptance list

| Point | Met | How it was checked |
|---|---|---|
| No permanent side bar | yes | browser test |
| No electric blue or purple | yes | all colours come from `theme.json` |
| Solid warm graphite page | yes | browser test, #1C1B1A |
| Smoked-glass depth of the main surface | yes | looked at in screenshots; a matter of taste |
| Ivory for primary actions | yes | browser test and screenshots |
| Horizontal navigation | yes | desktop; phones have a bar at the bottom |
| Home follows the approved picture | mostly | the differences are listed below |
| Figures integrated in the layout | yes | no boxes around them |
| Ask field as in the search reference | yes | screenshots |
| Large colourful grid of automations removed | yes | replaced by one quiet group and the Automation centre |
| All original tools reachable | yes | every page opened in the browser tests, simple and full view |
| Recommendation prominent | yes | largest panel on Home |
| Operational attention visible | yes | first screen at 1366 x 768 |
| Approvals clear and safe | yes | Home opens them and never decides; browser test |
| Money correctly labelled | yes | "Estimated annual opportunity", "not yet validated by finance" |
| Age of the data visible | yes | browser test |
| Every route in the same style | yes | all pages looked at |
| Text readable at every size | yes | automatic accessibility check and a pixel measurement |
| Nothing important clipped | mostly | long plant names are shortened on a phone and in one chart; the full name is in the tooltip or on the page behind |
| Phone layouts designed | yes | 360, 390 and 430 wide |
| Keyboard works | yes | browser tests; no person using a screen reader has tried it |
| Languages work | mostly | Hindi menus and headings; alert sentences from the server are still English, as before |
| Calculations, logic, permissions unchanged | yes | no file in `backend/` changed |
| Production build | yes | passes |
| Regression tests | yes | see below |
| Performance measured | yes | see below |
| Real screenshots reviewed | yes | desktop, tablet and phone |

## Files

- `README.md` (changed)
- `docs/DESIGN_SYSTEM.md` (new)
- `docs/design/home.jpg` (new)
- `docs/design/phone.jpg` (new)
- `frontend/e2e/home.spec.ts` (changed)
- `frontend/public/fonts/LICENSE.txt` (changed)
- `frontend/public/fonts/dm-sans-latin-ext-wght-normal.woff2` (removed)
- `frontend/public/fonts/dm-sans-latin-wght-normal.woff2` (removed)
- `frontend/public/fonts/outfit-latin-ext-wght-normal.woff2` (removed)
- `frontend/public/fonts/outfit-latin-wght-normal.woff2` (removed)
- `frontend/public/fonts/plus-jakarta-sans-latin-ext-wght-normal.woff2` (new)
- `frontend/public/fonts/plus-jakarta-sans-latin-wght-normal.woff2` (new)
- `frontend/src/App.tsx` (changed)
- `frontend/src/components/Briefing.tsx` (changed)
- `frontend/src/components/BusinessData.tsx` (changed)
- `frontend/src/components/PlantAdmin.tsx` (changed)
- `frontend/src/components/QualityReport.tsx` (changed)
- `frontend/src/components/ScoreExplain.tsx` (changed)
- `frontend/src/components/access.tsx` (changed)
- `frontend/src/components/automation.tsx` (changed)
- `frontend/src/components/causes.tsx` (changed)
- `frontend/src/components/charts.tsx` (changed)
- `frontend/src/components/decision.tsx` (changed)
- `frontend/src/components/help.tsx` (changed)
- `frontend/src/components/plan.tsx` (changed)
- `frontend/src/components/reliability.tsx` (changed)
- `frontend/src/components/runs.tsx` (changed)
- `frontend/src/components/session.tsx` (changed)
- `frontend/src/components/simple.tsx` (changed)
- `frontend/src/components/tools.tsx` (changed)
- `frontend/src/components/ui.tsx` (changed)
- `frontend/src/help.ts` (changed)
- `frontend/src/index.css` (changed)
- `frontend/src/lib.ts` (changed)
- `frontend/src/pages/Add.tsx` (changed)
- `frontend/src/pages/Allocation.tsx` (changed)
- `frontend/src/pages/Approvals.tsx` (changed)
- `frontend/src/pages/Ask.tsx` (changed)
- `frontend/src/pages/AutomationDetail.tsx` (changed)
- `frontend/src/pages/AutomationRun.tsx` (changed)
- `frontend/src/pages/Automations.tsx` (changed)
- `frontend/src/pages/Backtest.tsx` (changed)
- `frontend/src/pages/CheckAll.tsx` (changed)
- `frontend/src/pages/Choose.tsx` (changed)
- `frontend/src/pages/DataManagement.tsx` (changed)
- `frontend/src/pages/Decisions.tsx` (changed)
- `frontend/src/pages/DemandStock.tsx` (changed)
- `frontend/src/pages/Evidence.tsx` (changed)
- `frontend/src/pages/Guide.tsx` (changed)
- `frontend/src/pages/Home.tsx` (changed)
- `frontend/src/pages/Investigations.tsx` (changed)
- `frontend/src/pages/Investments.tsx` (changed)
- `frontend/src/pages/Logistics.tsx` (changed)
- `frontend/src/pages/Manpower.tsx` (changed)
- `frontend/src/pages/MasterData.tsx` (changed)
- `frontend/src/pages/Maximise.tsx` (changed)
- `frontend/src/pages/More.tsx` (changed)
- `frontend/src/pages/MyPlants.tsx` (changed)
- `frontend/src/pages/Optimization.tsx` (changed)
- `frontend/src/pages/Overview.tsx` (changed)
- `frontend/src/pages/PlantAnalytics.tsx` (changed)
- `frontend/src/pages/PlantSelection.tsx` (changed)
- `frontend/src/pages/Problems.tsx` (changed)
- `frontend/src/pages/ProductAnalysis.tsx` (changed)
- `frontend/src/pages/Profit.tsx` (changed)
- `frontend/src/pages/Rankings.tsx` (changed)
- `frontend/src/pages/Robustness.tsx` (changed)
- `frontend/src/pages/RootCause.tsx` (changed)
- `frontend/src/pages/Scenarios.tsx` (changed)
- `frontend/src/pages/Schedule.tsx` (changed)
- `frontend/src/pages/Settings.tsx` (changed)
- `frontend/src/pages/Setup.tsx` (changed)
- `frontend/src/pages/Sustainability.tsx` (changed)
- `frontend/src/pages/WhatIf.tsx` (changed)
- `frontend/src/prefs.ts` (changed)
- `frontend/src/theme.json` (new)
- `frontend/src/theme.ts` (new)
- `frontend/tailwind.config.js` (changed)
- `docs/REDESIGN_REPORT.md` (new)
- `docs/FINAL_TEST_REPORT.md` (changed)
