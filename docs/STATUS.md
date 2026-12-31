# Completion matrix and test report
27 December 2026. Every figure in the demo datasets is simulated. Nothing here is Godrej performance.

## 1. Fully implemented and tested (on simulated data)
| Area | What works | Tested by |
|---|---|---|
| Plant monitoring, profit leakage, order processing | Schedules, events, reports, approvals | `test_automation.py` |
| Data quality, demand and stock, sustainability, results tracking | Same engine; the same problem is not reported as new twice | `test_operations.py` |
| Daily, weekly, monthly management reports | Built from finished runs, Excel export | `test_operations.py` |
| Data management | Column matching, checks, tidy-ups with originals kept, agreement for unit changes and odd values, versions, undo with a reason | `test_operations.py` |
| Demand forecast | Four methods compete on past weeks; refuses below 26 weeks | known pattern recovered |
| Stock and suppliers | Safety stock, order point, deliveries on their way, price after rejects | worked out by hand |
| Company profit | Best split for the whole company, closing a plant, share limits, CO₂ | compared with trying every split on a small case |
| Investments | NPV, IRR, payback, low and high case, sensitivity, best set in a budget | textbook values |
| Sustainability | Energy, CO₂, water, waste; factors with sources; profit-first or sustainability-aware mode for orders and plans | worked out by hand |
| Recommendations | One record from evidence to measured result, with owner, date, CO₂ and reason for a difference | a planted 20% saving was measured back |
| Ask | Free questions, follow-ups, what-ifs, roles, and now demand, stock, suppliers, sustainability | `test_query.py`, `test_governance.py`, `test_operations.py` |
| Security | Passwords (scrypt), sessions, lock after 5 tries, roles, plant and dataset limits, forged-request protection, file checks, headers, security log | `test_signin.py`, `test_governance.py` |
| Reliability | Restart resumes work, health checks, daily SQLite copy, clean stop | `test_signin.py`, `test_automation.py`, production rehearsal |
| Manpower cost | States, plants, departments, categories, fair comparison, savings, irregular entries, four automations, protection of small groups | `test_manpower.py`; see `MANPOWER.md` |
| Runs and results | Run now opens the run's own page with real stages, result, next steps, stop, history and failed runs | `test_manpower.py`, browser |
| Help for newcomers | Explanation on every page, guide, 38 words explained, first-visit welcome | browser only |
| Root causes | Reasons behind downtime, late orders and rejects; six levels of evidence; money estimates; investigations with approval and before/after; five automations | `test_root_cause.py`, browser; see `ROOT_CAUSE.md` |
| Reliability of plant results | Age of data on every page, no score below 70% coverage, change detection by fingerprint, rules kept with each run, proposals whose problem cleared | `test_audit_fixes.py`; see `SCORING.md` |

## 2. Implemented, awaiting real data
Everything above has run only on simulated data. Forecast errors, savings and CO₂ will differ on real data. Emission factors for diesel, gas, coal and trucks are typical values; the grid factor is from the Central Electricity Authority, version 20.0, and newer versions exist.

## 3. Implemented, awaiting external credentials
| Part | Tested with | Needs |
|---|---|---|
| Connections to ERP, MES and others (read only) | A local web server and a local folder | Address and key from the company |
| E-mail of management reports | A local mail server | SMTP account |
| AI reasoning | A scripted stand-in | An API key, or Ollama on the computer |

## 4. Partially implemented
* **Connections** read CSV and JSON for sales, stock, purchases and readings. There is no ready-made SAP or Oracle connector. Production data is still uploaded by hand.
* **Measuring results** works for cost, rejects, moved volume and sustainability. Other kinds need the result typed in. It shows what changed, not proof of why.
* **Outsourcing and new plants** are compared on figures you enter. The app does not look for sites or partners.
* **Company profit** assumes unit cost stays the same when volume changes.
* **Dataset versions** can be undone, newest first. The only production import of a dataset cannot be.

* **Newcomer help:** the written request was cut off, so this part follows its stated goal only. No real newcomer has tried it yet.

* **Condition cleared** is checked for plant problems only. Savings, water, energy and manpower proposals can be calculated again with "Ask for more analysis".
* **The Profit Leakage headline** keeps its wording. On the Overview it shows the date of its data, and its run page has the age warning.

## 5. Not implemented
Single sign-on, two-step sign-in, password reset by e-mail, purchase orders or any writing to other systems, live machine data, running several copies of the app at once.

## 6. Deployed
Nothing. See `DEPLOY.md`.

## 7. What still blocks deployment
1. A hosting account and its payment, which only the owner can set up.
2. The first real build of the container image (it happens on the host or on any computer with Docker).
3. The current code in the GitHub repository.
4. Permission from the company before real data goes in.

# Test report
| | SQLite | PostgreSQL 16 |
|---|---|---|
| Total | 485 | 485 |
| Passed | 485 | 485 |
| Failed | 0 | 0 |
| Skipped | 0 | 0 |

* **Browser:** 24 pages at 1440, 820 and 390 pixels wide: no script errors, no sideways scrolling. New workflows clicked through: forecast, stock, company profit, investments, import with agreement, undo, approve, measure.
* **Production rehearsal** (done before the manpower release, not repeated)**:** fresh PostgreSQL database, migrations, sign-in, every new page, a forged request refused, backup and restore with equal counts and totals, stop in 0.3 seconds, 254 MB of memory.
* **Upgrade:** started on a copy of the owner's database with Python 3.14 and the package versions on his computer: every existing row unchanged, 12 new tables, 382 of 382 tests passed.
* **Packages:** no known vulnerabilities in the locked Python packages or the npm packages. React Router and Vite were upgraded to get there.
* **Found by the rehearsal and fixed:** hosts' `postgresql://` addresses failed with the installed driver; the briefing broke on PostgreSQL when a proposal had no rupee value; a library was missing from the container list; the Google font was blocked by the security rules, so fonts now ship with the app.
* **Changed expectations in older tests:** the number of automations (3 to 15), "Which plant is more sustainable?" now uses measured readings, and the "no demand data" test uses a dataset without sales.

* **Found by the manpower tests and fixed:** the morning briefing failed when a run finished at the same moment; small groups could be found by subtracting two views; empty cells kept the importer from recognising columns.

* **Independent audit of Plant Performance Monitoring:** 6 of 10 checks passed, 4 failed. All four were fixed, with one test each in `test_audit_fixes.py`.

* **Audit verification (31 December 2026):** 728 backend tests pass on SQLite (Python 3.14) and PostgreSQL 16. Every finding has a test that failed first: `test_verified_findings.py`, `test_reaudit_findings.py`. The line, shift, people and material limits of the comparison and the split tool are in `test_line_limits.py`. All of it uses made-up data; no real order was compared with what a plant really did.
* **Root cause release (28 December 2026):** 382 older and 37 new tests pass on SQLite (Python 3.14) and PostgreSQL 16. Migration 0007 was applied, undone and applied again. On a copy of the owner's database every existing row was unchanged (nine new tables, five new automations), and rankings, robustness, decisions and approvals were identical before and after. All pages were opened at three widths; the way from import to before/after comparison was clicked through on the desktop width only. The only changed older expectation: the number of automations, 15 to 20.

* **Untidy data release (28 December 2026):** 419 older tests unchanged and 37 new ones pass on SQLite (Python 3.14) and PostgreSQL 16. 59 kinds of untidy production files and 24 of other kinds were loaded through the real import. On a copy of the owner's database the plant results are identical and the health scores differ by at most 0.03 points. See `MESSY_DATA.md`.

* **Simple view release (28 December 2026):** 456 older tests unchanged and 7 new ones pass on SQLite (Python 3.14) and PostgreSQL 16. 42 pages were opened in the simple view at three widths and on a phone with very large Hindi text, 31 in the detailed view at two widths. The way through home, approvals, file upload, a question and starting work was clicked on desktop and phone. See `SIMPLE_VIEW.md`.

**Not tested:** the container build, HTTPS certificate, a live AI provider, a real ERP or mail account, real company data, many people at once, and a click-through on Windows.

**Known issues:** some server-written numbers use 1,234,567 while the screens use 12,34,567. The main script file is 660 kB, so the first load on a slow phone takes a moment.
