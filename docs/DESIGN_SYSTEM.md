# Design system: white marble and liquid glass

Since 30 December 2026; refined the same day (hierarchy, colours, three heights). It replaces the graphite and ivory design (see `REDESIGN_REPORT.md` for its history).

## Rules
1. **The answer first.** A page shows icons, headings, figures, status and actions. Explanations are one hover, focus or tap away.
2. **Liquid glass on everything. This is fixed.** The owner decided it and said it more than once: boxes, menu, buttons, icon tiles, badges, fields and graph columns are clear liquid glass over white marble. A later brief changes order, size and colours inside this look, it does not replace the look. `.glass` box, `.glass.key` the one that matters most, `.glass.quiet` supporting figures, `.drop` small pieces with a `--tint`. No `backdrop-filter` and no inset shadows on boxes: they brought scrolling down to 14 pictures a second on a computer without a graphics chip. A browser test keeps it above 30.
3. **White buttons.** Every button is white liquid glass. `.solid`, the next step, is brighter, mirrored and has a navy line; there is one in a section: Find Best Plant while an order is written, Review Plan once there is an answer. What is chosen looks the same way (`.outline-btn.on`, `.chosen`). Home and Quick Search carry the split light.
4. **Navy acts, green saves, amber warns, red is critical, blue informs.** Colour goes on figures, icons and small surfaces, never on a whole card. A warning has a shape as well as a colour (octagon, triangle, circle), and its level comes from the server.
5. **Titles in Title Case, sentences as sentences.** `tc()` in `lib.ts` does it, also for names from the server.

## Colours (`frontend/src/theme.json`, the only list)
| Name | Value | For |
|---|---|---|
| `page`, `marble` | #E4E7EA | background; `public/marble.webp` lies still behind every page |
| `ink`, `soft`, `muted` | #152236, #33435A, #435269 | text |
| `brand` | #183B63 | main action, open page, recommended plant, first chart series |
| `accent` | #1F5793 | links, focus, information |
| `good`, `warn`, `bad` | #06664A, #7C4905, #A61E15 | savings and success, warnings, critical |

Text and status colours are darker than in the brief, because they stand on clear glass and still need a contrast of 4.5 to 1. White text on every chart series reaches 4.5 to 1.

## Type
Montserrat, chosen by the owner and stored with the app (SIL Open Font License), a little closer spaced than usual because it is a wide font. With it IBM Plex Sans Devanagari for Hindi. Page 26 to 30 px, section 19 to 22, card 18, main figures 28 to 38, menu 15, text 16, tables 14 to 15. Figures are tabular.

## Parts
| Part | File |
|---|---|
| `.glass` (`.key`, `.quiet`), `.drop` (`.flat`, `.wide`, a tint), `.topbar`, `.bar`, `.sheet`, `.solid`, `.outline-btn` (`.on`), `.chosen` | `index.css` |
| One colour and one stroke for each plant in every graph, the plant that comes forward, and the legend | `components/plantfocus.tsx` |
| `PageTitle`: heading with its ⓘ (What It Does, How to Use It; texts in `help.ts`) | `components/page.tsx` |
| `Info` ⓘ, `Warn` compact warning, `Tip` for tools. Hover or focus shows, a press keeps it, Escape or a press elsewhere closes | `components/info.tsx` |
| Quick Search (Ctrl or ⌘ K) and the Ask button | `components/quick.tsx`, rules in `search.ts` |

Quick Search opens places, Ask answers questions. A new page appears in Quick Search as soon as it is in `PLACES` (`prefs.ts`); other words for it go into `ALSO` in `search.ts`.

## Movement
Cards rise 2 px in 150 ms, buttons answer in 140 ms, panels open in 200 to 240 ms, a line comes forward in 160 ms. With "reduce motion" nothing moves; with "reduce transparency" glass is solid.

## The first tour
`.tourcard` is the one milky glass: it lies over a dark sheet, so text must not mix with the page behind it. Edge, mirrored light and buttons are those of all other glass. The split rainbow light stays on Home and Quick Search only; the tour does not use it.
