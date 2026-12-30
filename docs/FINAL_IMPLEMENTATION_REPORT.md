# Final report

28 December 2026, branch `final-transformation`. Every figure in the app is simulated. This review was made by the builder, so nothing here counts as independently validated.

## Verdict: ready for a shadow pilot after the prerequisites below
It is not ready to decide real orders. No critical software fault is known.

## In short
Before, the app planned whole days and did not know materials, people or shifts. Now it plans line by line and minute by minute, checks material and people, and says in one of five words whether a plan can be carried out. An approval reserves hours and material as well as capacity. The company can replay its past orders, compare what-ifs on open orders, and separate estimates from savings that finance checked.

## What was added
| Area | Now |
|---|---|
| Planning | Lines, products per line, shifts, breaks, night shifts, plant calendar, stops, changeovers both ways with cost, batches, overtime with permission |
| Materials | Recipes with versions and approval, intermediates, units, losses, batches with expiry, safety stock, confirmed deliveries, reservations by day |
| People | People per shift and skill, crew per product, shared between lines. Numbers only, no names |
| Answer | Verified feasible, conditional, partially verified, infeasible, calculation unavailable. The company can set the least certainty for approval |
| Pages | Production schedule, Set-up, Proof of savings, What if for open orders |
| Set-up | 15 lists with forms, templates, checked imports, history with old and new values, progress per plant |
| Automation | Promise check: approved orders that no longer fit, waiting orders that changed, low material, automations that failed |
| Home | Figures by role: line time booked, material shortages, orders without a plan, production cost, verified savings, value at risk |
| Ask | Free hours per shift, material shortages, what blocks an order, orders that need attention, money really saved, the worst result |
| Operations | Pilot rehearsal, speed test, and a container check on GitHub |

**Code:** 41 files added, 30 changed. New in `backend/app/services`: `planner`, `feasible`, `units`, `resources`, `readiness`, `timetable`, `worlds`, `replay`, `roi`, `disrupt`, `askplan`, `workflows_plan`. **Database:** migration 0009 adds 19 tables. No earlier table or record is changed, and it can be undone.

**Kept:** without set-up, 90 demo orders give exactly the same plans and costs as before. All earlier tests remain; two were adjusted, for reasons given in the tracker. Approvals still run one after another, and everything is checked again at that moment.

**Fixed on the way:** on tablets the menu was 159 pixels wider than the screen.

## Known limits
- A line is one unit. Single machines inside a line are not planned.
- Intermediate products count as made for the order. Their own production time is not planned.
- Each plant follows a rule: fastest free line first. The schedule can be carried out, but may understate free capacity a little when people are short.
- One time zone for the whole company.
- After a change in the set-up the app shows how many approved orders no longer fit. It cannot show that before saving.
- For missing material the app names other plants with stock, approved substitutes and the delivery date. It does not calculate what moving the material costs.
- No season is used in yearly figures.
- Run one server process.

## Scores
Evidence: **L** tested here, **S** simulated records only, **X** needs people or data from outside.

| # | Area | Score | Why |
|---|---|---|---|
| 1 | Manufacturing calculations | 9 | 1,120 orders and 300 plants match separate calculations. L, S |
| 2 | Choice of the cheapest plan | 9 | Every truck combination tried in the reference. L, S |
| 3 | Shift scheduling | 8 | Exact times, but by a rule, and no single machines. L, S |
| 4 | Materials | 8 | Complete checks. No real recipe has been used. L, S, X |
| 5 | People | 7.5 | Crews and overtime. No rosters. L, S, X |
| 6 | Capacity | 9 | Never promised twice, also with 3 server processes. L |
| 7 | Approvals | 9 | Two people, limits, rechecked, one transaction. L |
| 8 | Explanations | 8.5 | Names what was checked and what holds a plant back. Not tried with planners. L, X |
| 9 | Replay | 7.5 | Proven not to look ahead. Old freight and set-up are unknown. S, X |
| 10 | Financial validation | 7 | The process works. No real saving exists. S, X |
| 11 | Automation | 8.5 | Runs without a browser and after restarts. L |
| 12 | Trust in the data | 7.5 | Age, gaps and conditions shown. No real data yet. S, X |
| 13 | Home | 8 | Figures by role. Not tried with those roles. X |
| 14 | Navigation | 8 | One name per page, but 31 pages are many. X |
| 15 | Visual design | 8 | Consistent, checked from phone to 1920 pixels |
| 16 | Wording | 8 | Plain words. The new pages are in English only |
| 17 | Accessibility | 8 | Automatic rules pass on every page. No test with a screen reader user. X |
| 18 | Speed | 7 | Good with 5 plants, about 4 s for a first Home with 50 |
| 19 | Maintainability | 7.5 | Well tested. Many long lines, no types for server answers |
| 20 | Deployment | 7 | Rehearsed on PostgreSQL. The container was never built here. X |
| 21 | Enterprise readiness | 5.5 | No ERP connection, single sign-on, outside security test or support |
| 22 | Demonstration | 9 | Complete on demo data, clearly marked |
| 23 | Overall | 7.8 | The remaining points need company data and users, not code |

The target of 9.5 is not reached. Before this work the overall score was 7.5. Capability grew more than the score, because the largest gap is the missing real data.

## What each reader would say
- **Production manager:** hours and changeovers are finally there. I need to see my own shifts in it before I trust it.
- **Operations manager:** the what-if on open orders helps. Orders in the ERP are still invisible.
- **Manufacturing engineer:** fine for lines, too coarse for single machines.
- **Supply chain:** reservations and confirmed deliveries are right. Counts have to be kept up to date by hand.
- **Finance:** the separation of estimates and verified savings is right. There is nothing real to verify yet.
- **CEO:** clear, and honest that nothing is proven yet.
- **IT:** sign-in, rights, backup and health checks exist. Single sign-on, a security test and a support plan do not.
- **Quality reviewer:** strong automatic tests, all written by the same hand as the code.

## What remains
**A. Critical software defects:** none known.

**B. From the company:** production records of 90 days; lines, shifts, speeds and changeovers; recipes and stock counts; people per shift; contracted freight; holidays; 10 to 20 past orders with real costs. See [DATA_REQUIREMENTS.md](DATA_REQUIREMENTS.md).

**C. From outside:** the container build on GitHub or a server; a production manager who checks three plans by hand; a test with users; an outside security test; then the pilot in [PILOT_EVALUATION.md](PILOT_EVALUATION.md).

**D. Later, not needed for a pilot:** ERP connection, single machines, plant time zones, Hindi on the new pages, shorter code lines.

**Prerequisites for the pilot:** all of B for one product and two plants, the container build or another PostgreSQL server, the hand check of three plans, and written approval by the company.
