# Ask: question engine, rules and roles

## How a question travels

```
routers/enterprise.ask      who is asking (key), length, rate limit
services/gate.ask           the only way in
  governance.check_text     words only: bypass attempts, commands, secrets, other people's questions, admin topics
  governance.split          up to four questions in one message, each checked on its own
  Gate.plan                 parse -> which data is needed -> may this person have it -> does the data exist
  assistant.execute         runs the steps; refuses any step the person may not run (Access.refuse)
  query.answer / verify     calculates, then checks totals against SQL and that parts add up
  query.say                 puts the calculated figures into words, a table and a chart
  _save                     stores the turn under its owner; follow-up state stays on the server
```

## Is it really free-form?

There is no list of accepted questions. `services/query.py` has a vocabulary: about 40 measures, the plants and products in the
database, periods, and nine kinds of request (look up, rank, compare, trend, why, what-if, summary, investment, biggest movers).
Any combination works. Eight older jobs that need their own solver (order allocation, moving production, outage of an order,
network strategy and so on) are still recognised by rules in `services/assistant.py`.

Without an AI provider, understanding is limited to that vocabulary in English. Words it does not know are listed in the answer
instead of being ignored silently, and a question it cannot place gets a clarifying question or a refusal. With an AI provider
(`LLM_PROVIDER` in `backend/.env`, including free local Ollama) unusual wording is rewritten by the model, then goes through the same parser and the same checks.
The AI path is tested with a scripted stand-in only, not with a real provider.

## Classification

| Result | When |
|---|---|
| allowed | The person may have the data and the data exists |
| limited | Answered, but something is left out: unknown words, a hidden measure, only own plants, gaps in records |
| restricted | Role, plant, pay and personal details, passwords, other people's questions |
| out_of_scope | Not about this business |
| unsupported | The data does not exist (forecasts, stock, suppliers, dates outside the records) |
| blocked | Commands, code, attempts to set the rules aside. Written to the security log |

A follow-up to a refused question is refused for the same reason.

## Where access is enforced (`services/access.py`)

1. **API**: `routers/common.guard` runs before every route and compares it with `ROUTES`. A route that is not listed is refused; a test fails if one is missing.
2. **Query**: `Filters.scope` puts the person's plants into the SQL.
3. **Data**: `Filters.hide` empties columns the role may not see as records are loaded.
4. **Tools**: every step names the data it needs and `assistant.execute` refuses it otherwise. A forged plan is refused too (tested).

The word lists in `governance.py` give clear refusals and a log. They are not what protects the data; a test switches them off and shows that nothing opens.

| Role | Sees | Does (defaults, changeable in Settings) |
|---|---|---|
| CEO / Executive | everything | approve without limit, run analyses |
| Finance Manager | cost, profit, freight, production, quality, capacity | approve savings up to 50 lakh |
| Operations Manager | production, quality, capacity, operations, freight | ask |
| Plant Manager | own plants only: production, quality, capacity, operations, cost | ask |
| Administrator | everything | users, rules, data. Cannot be weakened |

Access control is **off** until an Administrator is added in Settings and "Require sign-in" is pressed. While off, everyone is an administrator.
Keys are 256-bit random values shown once; only a hash is stored. If every key is lost, set `ADMIN_TOKEN` in `backend/.env`, enter it in the
browser console as `localStorage.setItem('gmi_admin_token', '<token>')`, and reload.

## New API

`GET /api/me`, `GET|POST /api/access/users`, `PATCH /api/access/users/{id}`, `GET|PUT /api/access/policy`, `GET /api/access/events`,
`GET /api/assistant/conversations`, `GET|DELETE /api/assistant/conversations/{id}`. `POST /api/assistant/ask` also takes `conversation_id`, `as_role`, `as_plants`.
New tables (Alembic 0004, additive): `app_users`, `conversations`, `conversation_turns`. Rules are stored in `settings`.

## Known limits

* English only without an AI provider. A question can still be misread; "Sources and checks" shows how it was read.
* Access keys, not passwords or company single sign-on. Use HTTPS before anyone signs in over a network.
* Roles limit plants and kinds of data, not whole datasets.
* The rate limit is counted per server process.
* A limit inside a question ("plants above 90%") is not applied; all rows are shown and the answer says so.
* No supplier, stock, demand, tax or salary data exists, so those questions are refused, not estimated.
* A stop is rounded to whole months. What-if results assume nothing else changes.
* Any administrator can read the question history (`/api/assistant/runs`), which holds the questions people asked but not their conversations page.
