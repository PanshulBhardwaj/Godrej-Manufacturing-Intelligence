# How the figures are worked out

Code: `backend/app/services/planner.py` (time, people, material), `allocation.py` (cost and choice of plants), `feasible.py` (checks and the final word), `replay.py`, `roi.py`.

## Good units, made units and rejects
- Accepted share = 1 − rejected ÷ made, from the plant's last 90 days for the product.
- Units to make = good units ÷ accepted share, rounded up to whole batches where a batch size is set.
- Cost per good unit = cost per made unit ÷ accepted share.

## Daily capacity (always applied)
- Output a day = the product's daily limit × machine availability. It is never more than the plant's daily limit for all products.
- For every due date from the new order's date on: work already approved + new work ≤ what can be made until then. Products that share a plant are divided over the days with an exact linear programme, so the same day is never promised twice.

## Lines and shifts (when they are set up)
- Working time of a shift = start to end, less breaks, closed days, part-day closures and stops of the line. A night shift belongs to the day it starts. Two shifts over the same minutes count once.
- Hours that have passed today are not capacity. Example: a shift from 06:00 to 14:00 with 1,000 units an hour has 2,000 units left at 12:00. If lines are not set up, the share of today's hours that is left is applied to the daily limit. If there are no shifts at all, today counts in full and the plan says that shifts were not checked.
- Speed = units an hour × speed really reached × speed of the shift. Enter downtime in only one place: "units per hour" and "speed really reached" describe the line while it runs. The daily limit applies availability by itself, and the lower of the two results counts, so no loss is taken off twice.
- An approved order owns its time. A new order goes into the free time around it.
- **Changeover:** A to B and B to A are separate. The most exact record counts (line, from, to). What ran before is taken from the schedule. If that is not known, the longest changeover into the product applies. The next order's changeover is kept free too. If a time is missing, it is counted as zero and the plan says so.
- Approved orders without times on a line (from before the set-up) count in the daily totals, and the plan becomes conditional.

## People
- Available = people − away on average, per skill and shift. Each running line needs its crew. A line does not run while the crew is missing. Approved work on other lines uses people first.
- Labour cost is shown but not added, because the making cost in the records already contains it. Only the extra cost of overtime is added.

## Materials
- Need per made unit = recipe quantity ÷ units of the recipe ÷ (1 − loss), converted to the material's unit. Intermediate products are opened up to their own materials. If the recipe is per good unit, rejects are not added again.
- Usable on a day = released stock that has not expired, first the stock that expires first, plus confirmed deliveries from the day after they arrive, less reservations of approved orders by day, less the safety stock.
- A reservation counts until the day of the next stock count, because that count shows what was used.
- Deliveries that are not confirmed, and stock in quarantine, are shown and never used. A substitute is shown and never used.

## Cost and choice
Total delivered cost = making + rejects + freight + loading + fixed set-up per plant + changeovers + overtime.
- Freight = whole trucks × price. A part-filled truck costs the full price.
- A mixed-integer programme picks the units and trucks per plant with the lowest total. Changeover and overtime costs depend on the quantity: the app first solves with the least they can cost, which can only be too low, then adds the real costs. If the total does not rise, the plan is proven the cheapest. If it does, the best of up to four rounds is used and the plan says that it is not proven.
- Each plant's schedule runs the fastest free lines first. That schedule can always be carried out. With a tight crew limit a cleverer mix of lines could sometimes make a little more, so free capacity can be slightly understated, never overstated.
- Order of importance: hard limits first (who may make it, quality, time, people, material), then the chosen goal: lowest cost, earliest delivery or fewest rejects.

## Can it be done?
| Answer | Meaning |
|---|---|
| Verified feasible | Every check was made on data of the company |
| Conditional | It works if something named happens: a confirmed delivery, overtime, a recent count, an estimated load |
| Partially verified | Something could not be checked. It is named |
| Infeasible | A checked limit makes it impossible |
| Calculation unavailable | The calculation did not finish. It says nothing about the order |

This is separate from "proven cheapest". The rule for the least certainty needed for approval is under Set-up, Rules.

## Replay of past orders
Advice uses records up to the day before the decision, and earlier advice of the same replay takes up capacity. Both choices are then priced with what the plants really spent and rejected in the 28 days after the decision, and with the same truck prices. Not known for the past, and said on the page: old truck prices, approvals, lines, material and people. A figure for a year is shown only for 90 days or more. No season is applied.

## Verified savings
Benefit = cost without the change − real cost + corrections. Net = benefit − cost of the change. Return = net ÷ cost of the change. Finance enters the figures and the evidence. Estimates, reported results and the replay are never added in.

## Assumptions
One company time zone. Units are made evenly while a line runs. Changeovers need no extra crew. Material is used evenly with the work.

## Rules shared by the other tools (since 31 December 2026)

- **Free capacity:** Select a Production Plant, the split tool and Orders use one calculation (`allocation.free_units`): approved orders of every product come first, and all products of a plant share its daily limit. Days in the past and closed days are not capacity.
- **Lines, shifts, people, materials and the time for changeovers** count in all these tools where they are set up. What changeovers and freight cost counts only in Orders and What-If, and only an approved order reserves time. The other tools say so next to the result.
- **An outage** takes the plant's own working days: a Sunday counts where Sunday is worked, a closed day never does.
- **Select a Production Plant** counts units made. It shows the cost of a good unit too, and names the plant that is cheapest when rejects count. Its score still uses the cost of a unit made. Freight is counted only in Orders.
- **Fastest split:** the smallest number of working days that is enough, then the cheapest plan that keeps it.
- **Savings from moving volume, spare capacity and capacity used** stay within what the whole plant has left, not only the line of one product.
- **Approved savings** are added, but moving a product away from a plant and making it cheaper at that plant overlap: only the larger one counts.
- **Realised savings** use the figure of finance once it exists. Until then the amount is called reported, not verified. The cost of the change is not deducted there; Evidence shows it.
- **Downtime:** units not made × (price × share of good units − cost).
- **Stock:** every open purchase helps only for as long as its quantity lasts.
- **Investment budget:** pays for the equipment and the working capital.

Open business questions: what an order's saving is compared with (today: choosing on manufacturing cost alone), whether Trial plants count in network plans, whether the cost of a unit stays the same when volume moves, and whether half of the gap to the best plant is a fair target.
