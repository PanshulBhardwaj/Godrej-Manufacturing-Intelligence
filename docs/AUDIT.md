# Repository audit and plan - 27 December 2026

## What existed (all kept)
React 18 + TypeScript + Tailwind + Recharts; FastAPI + Pydantic + Pandas; SQLAlchemy (SQLite locally, PostgreSQL optional); OR-Tools. 71 tests passed before any change.

| Area | State before | Decision |
|---|---|---|
| Ranking, comparison, trends, product view | Working | Reused unchanged |
| Upload, mapping, validation, quality report | Working | Reused, defects fixed |
| Plant selection, optimiser, outage, backtest, robustness | Working | Reused; allocation calls the same eligibility gates |
| Transport, landed cost, prices, contribution | Missing | Built |
| Order book, approvals, decision tracking | Missing | Built |
| Assistant and agents | Missing | Built |
| Add / activate / archive plants | Add only | Built |
| Logins and roles | One shared admin token | Not built |

## Architecture decisions
1. **Same stack.** No requirement justified changing it, and no package was added.
2. **New tables only.** `create_all` never alters old tables, so an existing database upgrades in place. Alembic 0002 does the same for managed databases.
3. **One definition of "eligible plant"** (`recommend.recommend`) used by selection, optimisation, allocation and the assistant.
4. **Agents wrap engines.** `services/assistant.py` holds a planner, a parallel task runner (timeouts, one retry, partial failure) and a validator. LangGraph, Redis and Celery were not added: the graphs have 1-4 tasks and finish in under a second.
5. **No language model.** Questions are read by rules. `assistant.parse()` is the single place to add one; numbers would still come only from the engines.
6. **Visual style.** The brief suggests navy and green. The current black interface was chosen by the owner from a reference image, so it was kept.

## Defects found and fixed
| # | Defect | Effect |
|---|---|---|
| 1 | Capacity of 0 treated as "not set" | A plant with no capacity still got orders |
| 2 | Only the exact text "Not approved" blocked a plant | A "Rejected" plant still got orders |
| 3 | Outage days rounded separately | A plan could finish a day after its deadline |
| 4 | Overlapping outages counted twice; earliest date ignored outages | Wrong capacity and advice |
| 5 | Plant-wide capacity never enforced | Products could together exceed the plant limit |
| 6 | Existing load divided by all days, not planned days | Free capacity overstated |
| 7 | Fractional quantities cut or crashed | Order short by a unit, or an error |
| 8 | Demo reset failed once any result was saved | Error 500 |
| 9 | Importing similar new names crashed | Import failed |
| 10 | Two simultaneous imports of one file both succeeded | Duplicate data |
| 11 | Uploaded text could become a live formula in exports | Security |
| 12 | Upload preview readable without the admin token | Security |
| 13 | `alembic upgrade` failed on an app-created database | Could not migrate |
| 14 | Dates one day early in India (UTC conversion) | Wrong filters and outage dates |
| 15 | A bad date range hid the filter bar | User stuck until reload |
| 16 | Results from the previous dataset stayed on screen | Misleading |
| 17 | Robustness check used hidden filters from other pages | Misleading |
| 18 | Costs below 1 crore shown as "L Cr"; negative rupees misformatted | Wrong labels |
| 19 | "Open" in history failed silently; demo banner shown on real data; fonts link broken | Usability |

## Known limits, not fixed
* Production Optimization and the outage tab count units produced (before rejects) and leave out transport. The screen says so; Order Allocation handles both.
* Free capacity without a complete order book is an estimate.
* `frontend/frontend/` in the owner's folder is a stray duplicate from an earlier unzip. Nothing uses it; it is safe to delete.
* The Godrej website lists two Baddi sites, Thana and Katha, and describes a soap plant at Katha. The demo treats Baddi as one plant without soap. Correct this in Master Data when real information is available.
