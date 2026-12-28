# Manpower cost
27 December 2026. All manpower figures shipped with the app are simulated. No real payroll was used.

## Where it is
Dashboard > Manpower. It also appears in Ask, Automations, Approvals, Profit Analytics (support staff), Order Allocation and Company Profit (labour inside the cost).

## What to import
Data > Sales, stock and readings > Manpower cost. One row per month, plant, department and employee category, as CSV or Excel. `sample_data/simulated_manpower.csv` shows the layout.
* Needed: month, plant, department, employee category and at least one cost column.
* Useful: people, hours, overtime hours. Without the number of people, amounts are shown only to those who may see detailed payroll.
* Files with names, employee numbers, bank, tax or contact details are refused and deleted from the server.
* The state comes from Master Data. A different state in the file is reported as an error.
* New departments need no setting. New cost categories are added under Manpower > Settings.

## How it is counted
| Rule | Why |
|---|---|
| Employer cost, not take-home pay | It is what the company pays |
| A contractor's invoice covers its own wages and overtime | Otherwise they would be counted twice. Can be switched off in Settings |
| A reported payroll total only checks the parts | Same |
| Production labour is compared with the labour inside manufacturing cost, never added | They are the same people |
| Contribution is reduced only by departments outside manufacturing cost | Same |
| Plants are compared on products that at least two plants make | Different products need different work |
| Only the extra pay of an overtime hour counts as a saving | The work still has to be done |

## Protection of pay
Two rights: `workforce` (group totals) and `payroll` (monthly records and small groups). By default Administrator, CEO and Finance have both, Plant Managers have group totals of their own plants, and Operations have none.
For people without `payroll`, groups under 5 people are merged with the next smallest group of the same plant when the data is read, before any sum or filter. So no two views can be subtracted to find a small group. A test tries the filter combinations and every difference between two results.
Opening the monthly records is written to the audit log.
Limits: the first protection depends on correct headcounts. Merging is worked out again after each import, so somebody who saved figures before and after an import could still compare them.

## Automations
| Name | Runs | Sends for approval |
|---|---|---|
| Manpower Cost Monitoring | weekly, and after an import | nothing |
| Workforce Efficiency Monitoring | weekly, and after an import | nothing |
| Manpower Cost Irregularities | weekly, and after an import | large irregular entries |
| Manpower Savings Investigation | on its schedule, and after an import | possible savings |

None of them changes headcount, wages, contracts or shifts.
