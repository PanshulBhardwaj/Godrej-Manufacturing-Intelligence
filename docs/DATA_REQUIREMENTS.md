# Data requirements

Made by `backend/scripts/make_data_requirements.py` from the rules that the app checks with. Every list has an Excel and a CSV template under Set-up. A file is checked first, and nothing is saved while it has a mistake.

Units: mg, g, kg, t, ml, l, kl, pcs, dozen, thousand, mm, cm, m, km. A quantity is converted only between units of the same kind.

## What the app also needs, entered or imported elsewhere

| What | Where | Unit and format | Required | Used for |
|---|---|---|---|---|
| Plants: code, name, total units a day | Plants and products | units a day | yes | Everything. Without the daily total, the load of other products is not checked |
| Products: code, name, lowest accepted share | Plants and products | % | yes | Everything |
| Which plant may make which product, and its limit a day | Plants and products | units a day | yes | A pair that is not listed is never used |
| Production records by day, plant and product: planned, made, rejected, total cost, scheduled hours, downtime | Import and validate data | units, ₹, hours. At least 30 days, better 90 | yes | Cost, rejects, speed, plant scores |
| Freight per truck, distance and days, per plant and city | Pricing and freight | ₹ a truck, km, days | for contracted prices | Delivered cost. Without it, published or estimated prices are used and marked |
| Units per truck, selling price | Pricing and freight | units, ₹ a unit | units per truck: yes | Trucks, contribution |
| All open orders are in the app: yes or no | Orders | yes or no | recommended | With no, the load is estimated from recent plans |
| Company holidays | Settings | dates | recommended | No holiday is assumed |
| Manpower, sales, stock, purchases, energy, downtime, deliveries | Import and validate data | templates on that page | optional | The pages of the same name |

Never enter names, pay or other personal details of employees. The app needs only numbers per group.

## Set-up lists

### Production lines

Every line that makes products. Without lines, plans use the daily figures of the plant. **Used for:** Hour-by-hour plans.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Plant | Plant code or name | plant code or name on file | yes | – | PLANT-1 |
| Line code | – | text, up to 160 characters | yes | – | L1 |
| Line name | – | text, up to 160 characters | yes | – | Filling line 1 |

### Products per line

What each line may make, and how fast. A product that is not listed is never put on the line. **Used for:** Which line may make a product, and how long it takes.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Line | Plant code / line code | plant code / line code on file | yes | – | PLANT-1 / L1 |
| Product | Product code or name | product code or name on file | yes | – | SKU-1 |
| Units per hour | Units made in an hour, rejects included, at normal speed | number | yes | at least 0.001 | 1200 |
| Speed really reached (%) | Normal losses in speed. 100 if units per hour is what you really make | 0 to 100 | no | at least 1; at most 100; empty means 100.0 | 92 |
| Batch size (units) | Only whole batches are planned. Empty: any quantity | whole number | no | at least 1 | 600 |
| A batch may pause | No: a batch has to finish before the shift ends | yes or no | no | empty means True | yes |

### Shifts

Working hours, breaks and overtime, per plant or per line. **Used for:** Hours that can be worked, and hours left today.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Plant | Plant code or name | plant code or name on file | yes | – | PLANT-1 |
| Only this line | Empty: all lines of the plant | plant code / line code on file | no | – | – |
| Shift name | – | text, up to 160 characters | yes | – | Morning |
| Starts | – | 06:00 | yes | – | 06:00 |
| Ends | An end before the start is on the next day | 06:00 | yes | – | 14:00 |
| Days | – | Mon Tue Wed | no | empty means Mon Tue Wed Thu Fri Sat | Mon Tue Wed Thu Fri Sat |
| Breaks | For example 10:00-10:30; 12:00-12:15 | 10:00-10:30; 12:00-12:15 | no | – | 10:00-10:30 |
| Speed in this shift (%) | – | 0 to 100 | no | at least 1; at most 100; empty means 100.0 | 100 |
| Overtime shift | Used only when a plan is allowed to use overtime | yes or no | no | empty means False | no |
| Extra cost per hour (₹) | What an hour of this shift costs more than a normal hour, for one line | number | no | at least 0 | – |
| Valid from | – | 2027-01-31 or 31/01/2027 | no | – | 2027-01-01 |
| Valid to | – | 2027-01-31 or 31/01/2027 | no | – | 2027-12-31 |

### Plant calendar

Closed days of one plant, part-day closures and extra working days. Company-wide closed days are under Settings. **Used for:** Closed and extra days.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Plant | Plant code or name | plant code or name on file | yes | – | PLANT-1 |
| From | – | 2027-01-31 or 31/01/2027 | yes | – | 2027-01-26 |
| To | Empty: one day | 2027-01-31 or 31/01/2027 | no | – | 2027-01-26 |
| Closed or open | – | one of: closed, open | no | empty means closed | closed |
| From time | Only for a part of the day | 06:00 | no | – | – |
| To time | – | 06:00 | no | – | – |
| Reason | – | text, up to 160 characters | no | – | Republic Day |

### Planned stops

Maintenance and other planned stops of a line. **Used for:** Maintenance in the plan.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Line | Plant code / line code | plant code / line code on file | yes | – | PLANT-1 / L1 |
| Starts | – | 2027-01-31 08:00 | yes | – | 2027-01-10 08:00 |
| Ends | – | 2027-01-31 08:00 | yes | – | 2027-01-10 14:00 |
| Kind | – | one of: maintenance, cleaning, trial, other | no | empty means maintenance | maintenance |
| Reason | – | text, up to 160 characters | no | – | Yearly service |

### Changeover times

Minutes from one product to the next. A to B and B to A are separate. Empty means any. **Used for:** Time and cost between products.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Line | Empty: every line | plant code / line code on file | no | – | – |
| From product | Empty: any | product code or name on file | no | – | SKU-1 |
| To product | Empty: any | product code or name on file | no | – | SKU-2 |
| Minutes | – | number | yes | at least 0; at most 10000 | 45 |
| Cost (₹) | Cleaning, lost material and set-up | number | no | at least 0; empty means 0.0 | 2500 |
| Note | – | text, up to 160 characters | no | – | – |

### Materials

Raw materials, packaging, consumables and intermediate products. **Used for:** Everything about materials.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Material code | – | text, up to 160 characters | yes | – | RM-1 |
| Material name | – | text, up to 160 characters | yes | – | Perfume oil |
| Kind | – | one of: raw, packaging, consumable, intermediate | no | empty means raw | raw |
| Unit | One of mg, g, kg, t, ml, l, kl, pcs, dozen, thousand, mm, cm, m, km | a unit from the list above | yes | – | kg |
| Cost per unit (₹) | – | number | no | at least 0 | 850 |
| Supplier | – | text, up to 160 characters | no | – | – |
| Days from order to delivery | – | whole number | no | at least 0; at most 1000 | 14 |

### Safety stock

The quantity of a material that plans must leave untouched at a plant. **Used for:** Free stock, and when to order again.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Plant | Plant code or name | plant code or name on file | yes | – | PLANT-1 |
| Material | Material code or name | material code or name on file | yes | – | RM-1 |
| Safety stock | – | number | no | at least 0; empty means 0.0 | 200 |
| Order again at | – | number | no | at least 0 | 500 |

### Material stock

The last count of each material, per plant and batch. **Used for:** Is there enough material?.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Plant | Plant code or name | plant code or name on file | yes | – | PLANT-1 |
| Material | Material code or name | material code or name on file | yes | – | RM-1 |
| Batch | – | text, up to 160 characters | no | – | B-1042 |
| Quantity | In the unit of the material | number | yes | at least 0 | 1500 |
| Counted on | – | 2027-01-31 or 31/01/2027 | yes | – | 2027-01-04 |
| Expires on | – | 2027-01-31 or 31/01/2027 | no | – | – |
| Status | Only released stock is used | one of: released, quarantine, blocked | no | empty means released | released |
| Location | – | text, up to 160 characters | no | – | – |

### Deliveries on their way

Material that was ordered. Only confirmed deliveries are planned with, from the day after they arrive. **Used for:** Material that arrives in time.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Plant | Plant code or name | plant code or name on file | yes | – | PLANT-1 |
| Material | Material code or name | material code or name on file | yes | – | RM-1 |
| Quantity | – | number | yes | at least 1e-06 | 800 |
| Arrives on | – | 2027-01-31 or 31/01/2027 | yes | – | 2027-01-12 |
| Confirmed by the supplier | – | yes or no | no | empty means False | yes |
| Purchase order | – | text, up to 160 characters | no | – | PO-7781 |

### Recipes

A version of what goes into a product, or into an intermediate product. Only an approved version is used. **Used for:** How much material a product needs.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Product | The finished product | product code or name on file | no | – | SKU-1 |
| Or intermediate | Fill in this one instead, for an intermediate product | material code or name on file | no | – | – |
| Only at this plant | Empty: every plant | plant code or name on file | no | – | – |
| Version | – | text, up to 160 characters | yes | – | v1 |
| Makes this many units | The quantities below are for this many units | number | yes | at least 1e-06 | 1000 |
| Units are | made: rejects still have to be added. good: the quantities already include rejects | one of: made, good | no | empty means made | made |
| Status | – | one of: draft, approved, ended | no | empty means draft | draft |
| Valid from | – | 2027-01-31 or 31/01/2027 | no | – | 2027-01-01 |
| Valid to | – | 2027-01-31 or 31/01/2027 | no | – | 2027-12-31 |

### Recipe lines

The materials of a recipe. **Used for:** How much material a product needs.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Recipe | Product or material code / version | code / version on file | yes | – | SKU-1 / v1 |
| Material | – | material code or name on file | yes | – | RM-1 |
| Quantity | For the number of units the recipe makes | number | yes | at least 1e-06 | 12.5 |
| Unit | Is converted to the unit of the material | a unit from the list above | yes | – | kg |
| Lost in production (%) | Spillage and trimming, not rejected units | 0 to 100 | no | at least 0; at most 90; empty means 0.0 | 1.5 |
| Approved substitute | Shown as an option. It is never used by itself | material code or name on file | no | – | – |

### People per shift

How many people with a skill work in a shift. Numbers only, no names. **Used for:** Is there a crew for the line?.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Plant | Plant code or name | plant code or name on file | yes | – | PLANT-1 |
| Shift | Plant code / shift name. Empty: the same in every shift | plant code / shift name on file | no | – | PLANT-1 / Morning |
| Skill | – | text, up to 160 characters | yes | – | Operator |
| People | – | whole number | yes | at least 0; at most 100000 | 24 |
| Away on average | Leave, illness and training | whole number | no | at least 0; empty means 0 | 2 |
| Average cost per hour (₹) | Average of the group. Shown for information: making cost already includes it | number | no | at least 0 | – |
| Valid from | – | 2027-01-31 or 31/01/2027 | no | – | 2027-01-01 |
| Valid to | – | 2027-01-31 or 31/01/2027 | no | – | 2027-12-31 |

### Crew per product

How many people one line needs while it makes a product. **Used for:** How many people a line needs.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Product | – | product code or name on file | yes | – | SKU-1 |
| Line | Empty: every line | plant code / line code on file | no | – | – |
| Skill | – | text, up to 160 characters | yes | – | Operator |
| People | – | whole number | yes | at least 1; at most 10000 | 6 |

### Past orders

Orders that were decided in the past, as they really happened. Only used to compare: what would this app have advised with what was known on that day? **Used for:** Replay of past decisions.

| Field | Meaning | Format | Required | Checks | Example |
|---|---|---|---|---|---|
| Order number | – | text, up to 160 characters | yes | – | SO-10452 |
| Decided on | The day somebody chose the plant | 2027-01-31 or 31/01/2027 | yes | – | 2026-08-03 |
| Product | – | product code or name on file | yes | – | SKU-1 |
| City | – | city on file | yes | – | Delhi |
| Plant that made it | – | plant code or name on file | yes | – | PLANT-1 |
| Good units | – | whole number | yes | at least 1 | 24000 |
| Asked for by | – | 2027-01-31 or 31/01/2027 | no | – | 2026-08-20 |
| Real making cost (₹) | For the whole order, from the books | number | no | at least 0 | 612000 |
| Real freight (₹) | – | number | no | at least 0 | 48000 |
| Ready on | – | 2027-01-31 or 31/01/2027 | no | – | 2026-08-14 |
| Delivered on | – | 2027-01-31 or 31/01/2027 | no | – | 2026-08-18 |
