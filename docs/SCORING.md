# Plant scores, data coverage and change detection
Method version 1.1, 27 December 2026. All figures in the demo datasets are simulated.

## The score (unchanged since version 1.0)
Each measure is turned into 0 to 100 on a straight line between fixed points. A category score is the weighted mean of its measures, the plant score is the weighted mean of its categories. Scales are fixed, so one plant's score does not move because another plant changed.

| Category (weight) | Measure (share) | 0 points | 100 points |
|---|---|---|---|
| Production (25) | Output against plan (60%) | 80% | 100% |
| | Steadiness of daily output (40%) | 0.65 | 0.95 |
| Cost (20) | Cost index: cost against the reference cost of the same products | 1.15 | 0.90 |
| Quality (20) | Units accepted | 95% | 99.5% |
| Capacity (15) | Capacity used | 30% or 110% | 70% to 90% (50 points at 100%) |
| Machines (10) | Availability | 80% | 97% |
| Delivery (10) | Orders on time (70%) | 80% | 98% |
| | Lead time (30%) | 6 days | 2 days |
| Resources (0) | Material availability, wastage | 80%, 6% | 98%, 1% |

Reference cost = target cost, weighted by units. Without a target: the median cost of the plants that make the product, at least two.

## Data coverage (new in 1.1)
Coverage = the share of the scoring weight that has data, counted record by record. A measure filled in for half of the records counts half.

| Coverage | What happens |
|---|---|
| 95% or more | Normal score |
| 70% to 95% | Score and rank, marked "compare with care", with what is missing |
| Below 70% | **No score and no rank.** "Low coverage — not reliably comparable", with the missing measures and the reason |

Why 70%: a plant may lack the largest category (25%) and one minor measure, but not two main categories. Before, the limit was 40% and the number was still shown, so a plant with only output data looked like the best one (81.1 instead of 60.3). An administrator can set 50% to 100% in Settings.
What the available data alone would give is kept as `partial_score` and shown only when opened, for explanation.

## Age of the data
Counted from the newest record with a produced quantity. One function (`freshness.py`) serves every page, report and answer in Ask.

| State | Default | Setting |
|---|---|---|
| Current | up to 3 days | |
| Aging | 4 to 7 days | `aging_after` |
| Stale | more than 7 days, as before | `stale_after` |
| Insufficient data | less than 56 days of history; can also be stale | fixed: two windows of 28 days |
| No data available | no usable record | |

## What changed since the last run
Each run stores SHA-256 fingerprints and compares them with the run before. Four answers are kept apart: **production data** (every recorded value, by plant and month), **scoring rules** (weights, scales, minimum coverage, method version), **reference data** (target costs; selling prices and approved orders for Profit Leakage) and the **settings** of the automation. Row order and record numbers do not matter.
If the rules changed, the latest period is also scored with the old rules. The difference is the effect of the rules, not of the plants.

## Rules kept with each run
`result.scoring`: weights, scales, minimum coverage, reference costs, limits for reporting a change, method version, dataset version and fingerprint, time. `result.plants`: every measure with its value and points. A test works the score out again from these alone after the settings were changed.

## Changes that are reported
Every scored measure is checked. A change must be at least the size below AND more than 2.5 times the plant's normal weekly movement, adjusted for the length of the period.

Unit cost 1.5%; units accepted 0.3 points; orders on time 3 points; machine availability 2 points; output per day 5%; output against plan 5 points; steadiness 5 points; lead time 10%; capacity used 5 points and at least 5 score points toward or away from the healthy range.

A score that moves 3 points or more is explained: got worse, improved, normal ups and downs, or data is missing. A moved score alone never creates a proposal.

## Life of a proposal
Pending review, Approved, Rejected, Condition cleared — awaiting review, Superseded, Implemented, Closed.
For plant problems, each run compares the latest period with what was normal **before** the problem. If the gap is smaller than what would be reported, the condition is "cleared": the run is linked, the reason written, and the reviewer sees it in Approvals, on the Overview and on the run page. The decision itself never changes without a person. A problem that has lasted so long that it looks normal is not "cleared". If it returns, the same proposal is marked; a second one is made only after the first was closed.

## Why is a score what it is?
Plant Rankings > click a plant > **Why?** beside a category, or ask in words ("Why is delivery at Guwahati only 24.8?"). It shows which measure costs the most points, the raw counts, each product next to other plants making the same product, how many months it was worse, and what the records do not hold. It uses the same data, dates and weights as the ranking.
Not in the records, so never guessed: why an order was late, what caused a stoppage other than maintenance, and the kind of defect.
