# Simple view

For people who do not work with computers every day. It is the start view. **Everything else is still there**, under *More*, or all at once under **Aa → Everything**.

| Page | Answers |
|---|---|
| Home | Every main service as an icon, the best plant for each product for a chosen city, what is open for me today, how the plants are doing, stock and money, planning ahead |
| **Best plant** | Which plant should make it, for a product, amount, city and date. Lowest cost, fastest or best quality. *All cities* shows the best plant for each city |
| Plants | Five lights per plant: on time, quality, machines, cost, output |
| Problems (under More) | What is wrong (as dots to count), why, what to do. *Start working on it* opens a normal investigation |
| Ask | A short answer first, the rest on request |
| Add data | Pick a kind of file; the columns are matched and the check starts by itself |
| More | Every other page, by a plain name |

**Aa** (top right): simple or everything, English or Hindi, text size, which records. Kept in this browser only.

## Rules
* No figure is calculated differently. `services/plain.py` reads the plant scores and turns them into fixed sentences. No AI writes them.
* Lights: 75 and above good, below 55 needs help, as in the detailed pages. In addition: two areas that need help make the whole plant need help; a plant is never green while one area needs help; cost is only called a problem when the plant spends more than normal.
* Problems are ordered by the points they cost the plant in its score.
* "Other plants" is the plain average of the other plants. Root Cause compares the same products only, so its figures can differ.
* A missing reason is shown as "Nobody wrote it down", never spread over the others.
* What a role may not see stays out (`test_governance.py`).
* Shapes and words go with every colour.

## Home
The icons at the top open the main services. Each tile below shows one live figure from the detailed page of that service (`plain.tile`, `/api/simple/tile/{key}`), and says *No records yet* when there is nothing to show. A person who may not open a service sees neither its icon nor its figure, and the request itself is refused. *For you today* lists only things that are really open: approvals, stock about to run out, and the first problem from the Problems page.

## Best plant
Uses Order Allocation (`services/allocation.py`) unchanged: making, rejects, freight, loading and set-up, within free capacity and the delivery date. Production starts tomorrow, priority is normal. Nothing is stored until someone presses *Use this plan*; it then waits under Approvals. Freight uses published market prices where a route is listed (`public_rates.py`), otherwise an estimate from distance. An entered rate always counts first.

## Glass look
`.glass`, `.sheet`, `.bar` and `.lens` in `index.css`. Real blur is used only for the menu, pop-ups and side panels, because blurring every card slows older computers. If Windows is set to less transparency or more contrast, the panels become solid.

## Limits
* Hindi covers the simple pages only. The translation needs a check by someone who works in a plant.
* Questions must be typed in English.
* *Listen* uses the voice of the browser. Without a Hindi voice on the computer, Hindi is read badly or not at all.
* Not yet tried by a real first-time user.
