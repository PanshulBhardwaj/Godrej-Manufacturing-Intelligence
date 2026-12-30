/** Where the card of the tour stands, and how far the page has to move. Plain arithmetic without a page, so that it can be tested. */
export type Box = { x: number; y: number; w: number; h: number }
export type Spot = Box & { hole: number; clear: boolean }
export const GAP = 30, EDGE = 14
const mid = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
/** The shared area of two boxes. */
export const overlap = (a: Box, b: Box) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y))
const wide = (b: Box, by: number): Box => ({ x: b.x - by, y: b.y - by, w: b.w + 2 * by, h: b.h + 2 * by })

/** The best free place for the card: beside a lit part where there is room, otherwise a sheet at the lower or upper edge. `clear` says that it covers none of the lit parts. */
export function place(card: { w: number; h: number }, holes: Box[], view: { w: number; h: number }): Spot {
  const right = view.w - card.w - EDGE, low = view.h - card.h - EDGE, x0 = (view.w - card.w) / 2, sheets = [{ x: x0, y: low, hole: 0 }, { x: x0, y: EDGE, hole: 0 }]
  const beside = holes.flatMap((h, hole) => { const cx = mid(h.x + h.w / 2 - card.w / 2, EDGE, right), cy = mid(h.y + h.h / 2 - card.h / 2, EDGE, low); return [{ x: h.x + h.w + GAP, y: cy, hole }, { x: h.x - card.w - GAP, y: cy, hole }, { x: cx, y: h.y + h.h + GAP, hole }, { x: cx, y: h.y - card.h - GAP, hole }] })
  const all = [...beside, ...sheets].map(p => ({ ...p, w: card.w, h: card.h })), inside = all.filter(p => p.x >= EDGE - 1 && p.x <= right + 1 && p.y >= EDGE - 1 && p.y <= low + 1), over = (p: Box) => holes.reduce((s, h) => s + overlap(wide(h, 8), p), 0)
  const free = inside.find(p => over(p) === 0); if (free) return { ...free, clear: true }
  return { ...[...inside, ...sheets.map(p => ({ ...p, w: card.w, h: card.h }))].sort((a, b) => over(a) - over(b))[0], clear: false }
}

/** How far down the page should be. The current place is kept when it is good; otherwise the lit part goes to the middle, or up, or down, until the card has room too.
    `holes` are measured where the page is now; `head` is what the header covers, `foot` what a menu at the lower edge covers. */
export function scrollFor(now: number, max: number, card: { w: number; h: number }, holes: Box[], view: { w: number; h: number }, head: number, foot: number): { y: number; good: boolean } {
  const top = Math.min(...holes.map(h => h.y)), end = Math.max(...holes.map(h => h.y + h.h)), lo = head + 8, hi = view.h - foot - 8, tries = [now, now + (top + end) / 2 - (lo + hi) / 2, now + top - lo, now + end - hi, now + end - (view.h - card.h - EDGE - GAP)].map(y => mid(Math.round(y), 0, max))
  const at = (y: number) => holes.map(h => ({ ...h, y: h.y + now - y })), seen = (y: number) => top + now - y >= lo - 1 && end + now - y <= hi + 1
  for (const y of tries) if (seen(y) && place(card, at(y), view).clear) return { y, good: true }
  return { y: tries.find(seen) ?? tries[2], good: false }
}

/** For a very small window or very large text: the highest free strip between the lit parts, for a card that is lower and scrolls inside. */
export function strip(holes: Box[], view: { w: number; h: number }): { y: number; h: number } {
  let y = EDGE, best = { y, h: 0 }; const end = view.h - EDGE, by = 18
  for (const h of [...holes].sort((a, b) => a.y - b.y)) { if (h.y - by - y > best.h) best = { y, h: h.y - by - y }; y = Math.max(y, h.y + h.h + by) }
  return end - y > best.h ? { y, h: end - y } : best
}
/** Lit parts may touch the edge of the window or each other: they are kept inside and apart. */
export function tidy<T extends Box>(holes: T[], view: { w: number; h: number }, cap = Infinity): T[] {
  const near = holes.some((a, i) => holes.some((b, j) => j > i && overlap(wide(a, 3), wide(b, 3)) > 0)), by = near ? 7 : 0
  return holes.map(h => { const x = Math.max(3, h.x + by), y = h.y + by < 3 && h.y + h.h > 40 && h.y > -12 ? 3 : h.y + by; return { ...h, x, y, w: Math.min(view.w - 3, h.x + h.w - by) - x, h: Math.min(cap, h.y + h.h - by - y) } })
}

/** A line from the card to the lit part it explains: straight where they face each other, with one bend where they do not. */
export function line(c: Box, h: Box): string {
  const r = Math.round, x = mid(h.x + h.w / 2, c.x + 26, c.x + c.w - 26), y = mid(h.y + h.h / 2, c.y + 26, c.y + c.h - 26), hx = mid(x, h.x + 12, h.x + Math.max(12, h.w - 12)), hy = mid(y, h.y + 10, h.y + Math.max(10, h.h - 10)), above = h.y + h.h <= c.y, below = h.y >= c.y + c.h, side = h.x >= c.x + c.w ? 1 : h.x + h.w <= c.x ? -1 : 0
  if ((above || below) && side && (hx < c.x || hx > c.x + c.w)) { const e = side > 0 ? c.x + c.w : c.x, my = c.y + Math.min(40, c.h / 2), tx = r(h.x + h.w / 2), ty = r(above ? h.y + h.h : h.y), s = above ? -1 : 1, b = 14; return `M${r(e)} ${r(my)}H${tx - side * b}Q${tx} ${r(my)} ${tx} ${r(my + s * b)}V${ty}` }
  if (above || below) return `M${r(hx)} ${r(above ? c.y : c.y + c.h)}V${r(above ? h.y + h.h : h.y)}`
  if (!side) return ''
  return `M${r(side > 0 ? c.x + c.w : c.x)} ${r(y)}L${r(side > 0 ? h.x : h.x + h.w)} ${r(hy)}`
}

/** True when a straight line upwards or downwards runs through another lit part. */
export const crosses = (l: string, o: Box) => { const m = /^M(-?\d+) (-?\d+)V(-?\d+)$/.exec(l); return !!m && overlap({ x: +m[1], y: Math.min(+m[2], +m[3]), w: 1, h: Math.abs(+m[2] - +m[3]) }, o) > 0 }

/** The dark sheet with its openings, as one path (even-odd). */
export const sheet = (v: { w: number; h: number }, holes: (Box & { r: number })[]) => `M0 0H${v.w}V${v.h}H0Z` + holes.filter(h => h.w > 1 && h.h > 1).map(round).join('')
export function round({ x, y, w, h, r: q }: Box & { r: number }) { const r = Math.min(q, w / 2, h / 2), f = (n: number) => n.toFixed(1); return `M${f(x + r)} ${f(y)}H${f(x + w - r)}A${f(r)} ${f(r)} 0 0 1 ${f(x + w)} ${f(y + r)}V${f(y + h - r)}A${f(r)} ${f(r)} 0 0 1 ${f(x + w - r)} ${f(y + h)}H${f(x + r)}A${f(r)} ${f(r)} 0 0 1 ${f(x)} ${f(y + h - r)}V${f(y + r)}A${f(r)} ${f(r)} 0 0 1 ${f(x + r)} ${f(y)}Z` }
