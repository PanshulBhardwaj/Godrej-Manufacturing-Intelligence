import { describe, expect, test } from 'vitest'
import { addDays, day, fmt, inr, monthsBack, pct } from '../src/lib'
import { nameOf, PLACES, word } from '../src/prefs'

describe('money and numbers', () => {
  test('rupees are written in lakh and crore', () => { expect(inr(10445037.57)).toBe('₹1.04 Cr'); expect(inr(562000)).toBe('₹5.62 L'); expect(inr(950)).toBe('₹950'); expect(inr(-562000)).toBe('−₹5.62 L') })
  test('a missing figure is a dash and never zero', () => { expect(inr(null)).toBe('–'); expect(fmt(undefined)).toBe('–'); expect(pct(null)).toBe('–') })
  test('Indian grouping', () => expect(fmt(3242255)).toBe('32,42,255'))
})

describe('dates', () => {
  test('days are added across a month and a year', () => { expect(addDays('2026-12-28', 5)).toBe('2027-01-02'); expect(addDays('2028-02-28', 1)).toBe('2028-02-29') })
  test('a window of months ends on the given day', () => expect(monthsBack('2026-09-30', 1)).toBe('2026-09-01'))
  test('a plain day is not moved by the time zone', () => expect(day('2026-10-03')).toBe('3 Oct 2026'))
})

describe('one name for every page', () => {
  test('no page is listed twice and every name is used once', () => { expect(new Set(PLACES.map(p => p[0])).size).toBe(PLACES.length); expect(new Set(PLACES.map(p => p[2])).size).toBe(PLACES.length) })
  test('names exist in both languages', () => { for (const p of PLACES) { expect(p[2]).toBeTruthy(); expect(p[3]).toBeTruthy() } })
  test('names are looked up by address', () => { expect(nameOf('/optimization')).toBe('Plant Shutdown Simulation'); expect(nameOf('/decisions')).toBe('Approved Plans') })
  test('old wording is gone', () => { const all = PLACES.map(p => p[2]).join(' ') + word('en', 'n_yes') + word('en', 'waiting', { n: 2 }); expect(all).not.toMatch(/your yes|Worth buying|goes wrong|Yes, do it/i) })
})
