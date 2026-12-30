# The first page and the login

| Address | What | File |
|---|---|---|
| `/` | public first page | `frontend/src/pages/Landing.tsx` |
| `/login` | login, then the page that was asked for or `/home` | `frontend/src/pages/Login.tsx` |
| everything else | the app, as before; without a login it shows the login page in its place | `frontend/src/site.tsx`, `components/session.tsx` |

The first page asks the server for nothing. The login uses the same `/api/auth/login` as before; accounts are still added under Settings, and access control is switched on there. While it is off, the login page offers *Open the Dashboard*, also when accounts exist, and *Log Out* leads back to the login page but locks nothing. It never pretends to check a password.

## The hands
`components/hands.tsx`. A number from 0 to 1 decides which of 36 pictures is shown and how far the hands are apart. On the first page that number is the scroll position: they rest when the page rests and go back when it goes back. They touch at 78 of 100. Then a light runs along the grey lines of the marble; `veins.webp` was taken from `marble.webp` and lies exactly over it. On the login page they touch when the server has accepted the person.
How the pictures were made: `tools/hands/README.md`.

## Figures on the page
All are from the simulated five-plant demo data and are marked so. Plants have neutral names. The routes (`landing-data.json`) are answers of the planner with a changeover of ₹5,000 entered under Settings (the fresh demo has none, so there each total is ₹5,000 lower); a browser test compares three cities with the planner again. The what-if (24 orders, 11 late, ₹1.33 crore) and the past orders (23, 12, 20) are results of the app on the same data. There are no customers, quotes, prices or savings claims on the page, because there are none to show.

## Settings
`VITE_CONTACT_EMAIL` (at build time) adds *Talk to Us* at the end. Without it there is no contact button.

## Not possible yet
A form for people who want a demonstration: it would need a mailbox or a system that receives it.
