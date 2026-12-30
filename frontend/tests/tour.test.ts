import { expect, test } from 'vitest'
import { stepsFor, WELCOME, SAY, waysOf } from '../src/tour'
import { Box, crosses, GAP, line, overlap, place, scrollFor, sheet, strip, tidy } from '../src/tourplace'

const card = { w: 368, h: 330 }, laptop = { w: 1366, h: 768 }, phone = { w: 390, h: 844 }, b = (x: number, y: number, w: number, h: number): Box => ({ x, y, w, h })
const all = ['recommended-plant', 'why-plant', 'order-form', 'estimated-savings', 'savings-overview', 'needs-attention', 'review-plan', 'main-navigation', 'global-search'], can = { actions: ['approve_orders'] }, keys = (marks: string[], me: any = can) => stepsFor(me, m => marks.includes(m)).map(s => s.key)

test('five steps in the agreed order', () => expect(keys(all)).toEqual(['plant', 'savings', 'attention', 'review', 'menu']))
test('what is not on the page is left out or explained in another way', () => {
  expect(keys(['order-form', 'no-attention', 'main-navigation'])).toEqual(['plant', 'attention', 'menu'])
  const s = stepsFor(can, m => ['order-form', 'savings-overview', 'no-attention', 'main-navigation'].includes(m)); expect(s[0].hint[0]).toMatch(/no recommendation to show yet/i); expect(s[1].marks).toEqual(['savings-overview']); expect(s[2].text[0]).toMatch(/Nothing needs your attention right now/)
  expect(keys([])).toEqual([])
})
test('somebody who may not approve is not told that they can', () => { const hint = (a: string[]) => stepsFor({ actions: a }, m => all.includes(m))[3].hint[0]; expect(hint(['approve_orders'])).not.toBe(hint(['ask'])); expect(hint(['ask'])).toMatch(/Approval stays with authorised people/) })
test('every sentence exists in both languages', () => { for (const x of [...Object.values(WELCOME), ...Object.values(SAY), ...waysOf(can).flatMap(s => s.ways.flatMap(w => [w.title, w.text, w.hint]))]) { expect(x).toHaveLength(2); expect(x[1]).toMatch(/[\u0900-\u097F]/) } })

test('the card stands beside its part, never on it and never outside the window', () => {
  for (const v of [laptop, phone, { w: 1920, h: 1080 }, { w: 820, h: 1180 }]) for (let x = 20; x < v.w - 220; x += 90) for (let y = 20; y < v.h - 100; y += 70) {
    const c = { w: Math.min(card.w, v.w - 28), h: card.h }, h = b(x, y, 200, 70), p = place(c, [h], v); if (!p.clear) continue
    expect(overlap(p, h)).toBe(0); expect(p.x).toBeGreaterThanOrEqual(13); expect(p.x + p.w).toBeLessThanOrEqual(v.w - 13); expect(p.y).toBeGreaterThanOrEqual(13); expect(p.y + p.h).toBeLessThanOrEqual(v.h - 13)
  }
  expect(place(card, [b(100, 300, 300, 80)], laptop).x).toBe(400 + GAP)
})
test('the page stays where it is when the part can be seen, and moves when it cannot', () => {
  expect(scrollFor(0, 3000, card, [b(60, 300, 300, 80)], laptop, 70, 0)).toEqual({ y: 0, good: true })
  const far = b(900, 1400, 420, 260), r = scrollFor(0, 3000, card, [far], laptop, 70, 0), y = far.y - r.y; expect(r.good).toBe(true); expect(y).toBeGreaterThanOrEqual(70); expect(y + far.h).toBeLessThanOrEqual(768)
  const up = scrollFor(900, 3000, card, [b(60, -500, 300, 80)], laptop, 70, 0); expect(up.y).toBeLessThan(400); expect(scrollFor(0, 100, card, [far], laptop, 70, 0).y).toBeLessThanOrEqual(100)
})
test('in a very small window the card takes the free strip between the lit parts', () => { const v = { w: 360, h: 640 }, s = strip([b(3, 560, 354, 77), b(270, 3, 80, 80)], v); expect(s).toEqual({ y: 101, h: 441 }); const low = strip([b(3, 8, 300, 150)], v); expect(low.y).toBe(176); expect(low.y + low.h).toBe(626) })
test('lit parts stay in the window and do not run into each other', () => {
  const [p, q] = tidy([b(100, -8, 300, 80), b(398, -4, 60, 60)], laptop); expect(overlap(p, q)).toBe(0); expect(p.y).toBeGreaterThanOrEqual(-1); expect(tidy([b(-5, 100, 2000, 500)], laptop, 120)[0]).toEqual({ x: 3, y: 100, w: 1360, h: 120 })
})
test('the line joins the card and the part, straight or with one bend', () => {
  expect(line(b(430, 200, 368, 330), b(100, 300, 300, 80))).toBe('M430 340L400 340'); expect(line(b(400, 120, 368, 330), b(300, 10, 700, 60))).toBe('M650 120V70'); expect(line(b(400, 120, 368, 330), b(1100, 10, 60, 60))).toBe('M768 160H1116Q1130 160 1130 146V70')
  expect(crosses('M584 120V20', b(300, 60, 700, 30))).toBe(true); expect(crosses('M584 120V100', b(300, 60, 700, 30))).toBe(false)
})
test('the dark sheet has one opening for each lit part', () => { expect(sheet(laptop, []).match(/M/g)).toHaveLength(1); expect(sheet(laptop, [{ ...b(1, 1, 50, 50), r: 9 }, { ...b(100, 1, 50, 50), r: 9 }]).match(/M/g)).toHaveLength(3); expect(sheet(laptop, [{ ...b(1, 1, 0, 0), r: 9 }]).match(/M/g)).toHaveLength(1) })
