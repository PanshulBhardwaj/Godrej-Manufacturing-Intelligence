# Automation engine

## Audit (before building)
| Area | Found | Decision |
|---|---|---|
| Agent runner `assistant.execute` | Parallel steps, dependencies, timeouts | Reused; added retry rules, conditions, "wait for but do not require", and resume |
| AI orchestrator | Investigation with checked sentences | Reused through `orchestrator.brief` |
| Orders, decisions, landed cost, strategies, validators, Excel, file reading, audit log | Working | Reused, unchanged |
| Scheduler, events, job queue, run history | Missing | Built |
| Redis, Celery, LangGraph, n8n | Not installed | Not added: a few runs a day do not justify extra services. `Engine._claim` is the place to swap in a queue |
| Roles | One admin token | Partial. Changing, starting and approving need the token. Separate roles come with logins |
| ERP, email, messaging | None | Needs outside systems. `POST /api/order-inbox` is ready for one |

## Design
* `services/automation.py`: when things run. `services/workflows.py`: what they do. `routers/automations.py`: the API.
* Tables (migration 0003, additive): `automations`, `automation_events`, `automation_runs`, `automation_steps`, `order_inbox`.
* **Once only:** each schedule slot, event and order has a unique key in the database. Tested with four engines at the same moment.
* **Restart safe:** finished steps are saved. A run whose worker is silent for 45 seconds is taken over and continues after its last finished step, at most three times. Steps that write are safe to repeat.
* **Conditions:** a step can report "not needed", for example no AI call when nothing is new.
* **AI is one optional step.** If it fails, the run finishes as "one part missing" and the report is still complete.
* **A change is raised only if** it is large enough to matter and larger than 2.5 standard errors of that plant's own weekly movement.
* **To add a workflow:** write its steps as functions, add a `Workflow(...)` to `WORKFLOWS`. The settings form, history, monitor and API need no change.

## Verification
* 35 automation tests: schedule, catch-up, event, manual, order of steps, true parallel running, retry, permanent failure, optional and conditional steps, restart, duplicate triggers, pause, permissions, short data, order questions, impossible and duplicate orders, failed checks, file upload, approvals, briefing, export, live worker.
* Three planted problems in the sample file: all found, no false alarm. The rupee effect matches a direct calculation from the file.
* Live server: a schedule fired by the real clock; the server process killed in the middle of two runs and both continued after restart; orders through to approval in a browser.
* Not tested: Windows, Docker, real company data, a live AI provider, running for many days.

## What becomes an approval request
| Source | Becomes a request when | Otherwise |
|---|---|---|
| Plant Performance | A plant got worse and it costs at least 2 lakh rupees a month, or, without a rupee value, the change is at least twice the size that counts | Stays in the report |
| Profit Leakage | A saving is worth at least 2 lakh rupees a month and is not already open or recently rejected; three per run | Stays in the report |
| Order Processing | Every order with a checked plan | The order asks for information, or says why it is not possible |

Both limits are settings. Every run records why it did or did not propose anything, and an empty Approvals page shows that text.
"Ask for more analysis" sets the status to `needs_analysis`, runs the Further Analysis workflow, attaches the result and returns the item to `proposed`. It cannot be approved in between, and it returns even if the analysis fails.

## Limits
* Detection compares recorded data. It cannot explain a cause that is not in the data, and it is only as fresh as the last import.
* Old runs are kept; there is no clean-up yet.
* Profit Leakage adds at most three proposals per run, so a long list arrives over several days.
* Reports are not sent anywhere. There are no notifications.

## Next: milestone 2
1. **Data ingestion automation:** detect the dataset type, ask only about unclear columns, keep versions. *Done when an unseen file with renamed columns is imported after at most one question.*
2. **Demand and inventory:** import formats first, then risk and forecast. No forecast with less than 12 months of history. *Done when a forecast is tested against held-back months.*
Then milestone 3: executive reports, ROI tracking, complete Automation Center.
