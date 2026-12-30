# The first tour

A new person sees a welcome once Home has loaded, and then up to five short steps. It can be left at any moment (*Skip*, Escape), and taken again under *profile, Take Tour Again*.

| What | Where |
|---|---|
| Texts and order, English and Hindi | `frontend/src/tour.ts` |
| Overlay, light, card, keyboard | `frontend/src/components/tour.tsx` |
| Placing the card, scrolling, the line | `frontend/src/tourplace.ts` (arithmetic only) |
| Marks in the pages | `data-tour="recommended-plant"`, `why-plant`, `order-form`, `add-data`, `estimated-savings`, `savings-overview`, `needs-attention`, `no-attention`, `review-plan`, `main-navigation`, `global-search` |
| Saved state | `PUT /api/me/tour`, read as `onboarding` in `GET /api/me`; `services/access.py` |

## What is saved
One row for each account in the table `settings` (`tour:user:<id>`): `status` (`not_started`, `in_progress`, `skipped`, `completed`), `completed_at`, `skipped_at`, `version`. No new table, nothing in the browser. The state only moves forward, so taking the tour again never takes back *completed*. A tour that was begun and cut off by a reload is offered once more.
While access control is off there are no accounts; the one local person has the row `tour:local`.

## Rules
- A step whose part is not on the page is explained in another way or left out, and the count follows. A Plant Manager has no order planner, so sees two steps.
- While it is open the page behind is `inert`: nothing can be pressed, no plan is made, approved or changed. The only request is the saved state.
- The card never covers the lit part. In a very small window, or with very large text, a high part is lit from its top and the card scrolls inside.
- To add a step: put a `data-tour` mark on the element, and the texts in `tour.ts`.

Tests: `backend/tests/test_tour.py`, `frontend/tests/tour.test.ts`, `frontend/e2e/tour.spec.ts`.
