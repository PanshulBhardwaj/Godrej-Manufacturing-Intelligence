# Root Cause Intelligence

Why do machines stop, why are orders late, why are units rejected? This part of the app answers from records, says how sure it is, and follows a problem until its result is known.

## Where the figures come from
| Source | Gives | Used by the plant score? |
|---|---|---|
| Production records (as before) | Totals: downtime hours, orders and late orders, units made and rejected | Yes |
| Stoppage, order and inspection records (new) | One line per event, with its reason | **No.** They explain a score and never change it |

What the detailed records do not explain is shown as *no recorded reason*. It is never spread over the known reasons, and the parts always add up to the total of the production records. An automation step checks that.

## Import (Data, tab "Stoppages, orders, quality")
Same importer as sales, stock and manpower: upload, kind recognised, columns matched, checked, corrected, agreed, imported as a version that can be undone.

| File | Required columns | Useful extra columns |
|---|---|---|
| Machine downtime | Downtime event ID, Plant, Start, and End or Duration | Machine ID, Line, Department, Product, Production order, Planned, Primary and Secondary reason, Maintenance, Failure category, Severity, Units not made, Recorded cost, Recorded by, Recorded at, Remarks |
| Order deliveries | Order ID, Plant, Product, Order date, Promised delivery date | Dispatch and delivery date, Customer, Quantity, Delay reasons, Department, Supplier, Planned and actual lead time, Delay, Production order, Recorded cost |
| Quality inspections | Quality event ID, Plant, Product, Inspected at, Units rejected | Units inspected and accepted, Batch, Machine, Line, Defect category and severity, Stage, Rework and Scrap quantity, Production order, Recorded cost |

* **Production order** is the most valuable optional column. It is the only thing that links a stoppage, a batch and a customer order for certain.
* The Excel template holds the empty sheet, a description of every column, an example, the allowed reasons and the rules.
* A refused row is listed with row, field, problem and advice, and can be corrected on the screen. The file stays as it is; the original value is kept with the name of the person.
* A missing reason stays missing. The app keeps apart: left empty, written down as unknown, not applicable, no such column in the file, and not on the list.
* An import is one transaction: if anything fails, nothing is stored. Column choices are remembered only for files with exactly the same headings.

## Calculations
| Figure | How |
|---|---|
| Lost hours | End minus start. Two stops of one machine at the same time are counted once |
| Machine availability of a plant | 1 − downtime ÷ planned hours, from production records |
| Machine availability of one machine | Only if an administrator entered its planned hours (Root Cause, Lists) |
| Time between failures (MTBF), time to repair (MTTR) | From three failures on. With planned hours: running time ÷ failures. Without: average calendar time from the end of one failure to the start of the next, and it says so |
| Late | Delivery (or, if missing, dispatch) after the promised date. Open orders are neither late nor on time |
| Rejection rate | Rejected ÷ inspected. Several defects of one inspection (same batch, stage and time) count the inspected units once. A re-inspection is not counted again |
| First-pass yield | Share passed at the first inspection. Needs 20 inspections with the units inspected on 80% of lines |
| Trend | Latest 28 days against the 28 before. "Better" or "worse" only beyond the usual weekly ups and downs |

## Evidence levels (`services/causes.py`, fixed rules)
| Level | When |
|---|---|
| Confirmed by records | A plain count, **or** the record names the cause, a second record with the same production order agrees, such a match is not common anyway (at most half of all orders), and such orders are late at least 25% more often |
| Strongly supported | Reasons cover at least 70% of the total, or records are linked by number and the difference is larger than chance |
| Possible contributing factor | Place and time fit but no number links them, or reasons cover too little |
| Correlation only | Two weekly figures move together (at least 12 weeks, \|r\| ≥ 0.3, less than 1% by chance), compared within each plant |
| Insufficient evidence | Too few records, or no clear difference |
| Unknown | No reason recorded |

No language model sets or raises a level. Only a person can confirm a root cause, and must say how it was checked.

**Priority** (0 to 100): share of the problem 30, gap to other plants 15, how often 15, severity 15, evidence 15, money 10. Each finding shows its parts.

## Money (`services/impact.py`)
Four kinds, never mixed: *recorded* by the company, *calculated estimate*, *could be avoided*, *what-if*. Each shows formula, inputs, source, assumptions and confidence. Without prices, costs or an entered assumption the answer is "cannot be calculated". Scrap and rework share one line. Assumptions are entered by management with their source and keep their history. **Not calculated:** extra overtime and avoidable freight, because no record links them to a disruption.

## Investigations
New → Awaiting review → Under investigation → Evidence collected → Action proposed → Approved → In progress → Monitoring → Resolved → Closed.

* A corrective action becomes a proposal in the existing **Approvals**. Nobody can skip that step.
* The baseline (up to 91 days) is frozen when the action is proposed. If the action was done earlier, the baseline ends the day before it.
* After 28 days of records the app compares before and after: same product mix, other plants at the same time, volume, other actions, completeness of the records. It says "was followed by", never "was caused by".
* Better figures never resolve or close anything. "Improvement verified" needs a measured improvement **and** a person.

## Automations
Repeated Machine Downtime, Unexplained Downtime, Late Order Causes, Quality Defect Detection, Connected Problems. Weekly, after an import of their data, or by hand. They write a report and open investigations (never twice for one problem). They change nothing else.

## Who sees what
Downtime and late orders need *operations*, rejects need *quality*, money needs *cost* and *profit*, customers and suppliers need *logistics*. A Plant Manager sees only assigned plants. "Recorded by" and remarks are stored but not shown or analysed.

## Files that only try things out
`sample_data/simulated_downtime.csv`, `simulated_order_deliveries.csv`, `simulated_quality_inspections.csv` (July to September 2026, matching the simulated five-plant dataset) and `simulated_downtime_with_errors.csv`. Invented, with problems planted on purpose (see the head of `backend/scripts/make_root_cause_samples.py`). They are never loaded automatically.

## Limits
* Not tested with real company data.
* Purchases name no plant, so supplier delays and stoppages can only be compared by time.
* A stop over midnight counts for the day it began.
* Corrections change an import before it is stored. To change a stored record, undo its version and import again.
* Priority weights, evidence limits and score scales are the app's own choices, not a company standard.
