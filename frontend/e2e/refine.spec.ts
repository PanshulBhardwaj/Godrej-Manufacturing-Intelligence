import type { Page } from '@playwright/test'
import { expect, network, test } from './base'

test.beforeEach(async ({ page, request }) => { const n = await network(request); await page.addInitScript(id => { if (!localStorage.getItem('gmi_dataset')) localStorage.setItem('gmi_dataset', String(id)) }, n.ds) })
/** Where every part of Home stands on the page. */
const boxes = (page: Page) => page.evaluate(() => Object.fromEntries([...document.querySelectorAll('[data-part]')].map(e => { const r = e.getBoundingClientRect(); return [(e as HTMLElement).dataset.part!, { y: Math.round(r.y + scrollY), h: Math.round(r.height) }] })))
const home = async (page: Page) => { await page.goto('/home'); await expect(page.locator('[data-best] [data-plant]')).toBeVisible(); await expect(page.locator('[data-part=automation]')).toBeVisible(); await page.waitForLoadState('networkidle') }

for (const [w, h] of [[1024, 768], [1280, 720], [1366, 768], [1440, 900], [1536, 864], [1920, 1080]]) test(`opening parts of Home stretches no other panel at ${w} by ${h}`, async ({ page }) => {
  await page.setViewportSize({ width: w, height: h }); await home(page)
  const a = page.locator('[data-part=attention]'), all = a.getByRole('button', { name: 'View All Warnings' }), shut = await boxes(page)
  await all.click(); await expect(a.getByRole('button', { name: 'Show Fewer' })).toBeFocused()
  expect(await boxes(page), 'warnings open').toEqual(shut)
  await expect.poll(() => page.evaluate(() => { const r = document.querySelector('[data-alerts]')!.getBoundingClientRect(); return Math.max(r.bottom - innerHeight, r.right - innerWidth, -r.left) }), 'the whole panel is on the screen').toBeLessThanOrEqual(0)
  await page.keyboard.press('Escape'); await expect(page.locator('[data-alerts]')).toHaveCount(0); await expect(all).toBeFocused()
  const why = page.getByRole('button', { name: 'Why This Plant?' }); await why.click(); await expect(page.locator('[data-part=why]')).toBeVisible(); const open = await boxes(page)
  for (const k of ['attention', 'savings', 'plants', 'automation', 'soon']) expect(open[k].h, k + ' height').toBe(shut[k].h)
  await why.click(); expect(await boxes(page), 'all shut again').toEqual(shut)
})
test('the comparison of the plants is there at once, with the figures of the server', async ({ page, request }) => {
  const ds = (await network(request)).ds, d = await (await request.get(`/api/rankings?dataset_id=${ds}`)).json()
  await page.goto('/rankings'); const box = page.locator('[data-compare]'); await expect(box).toBeVisible(); await expect(page.getByRole('button', { name: 'Show all details' })).toHaveAttribute('aria-expanded', 'false')
  for (const p of d.plants) {
    const cell = (k: string) => box.locator(`[data-m="${k}"][data-plant="${p.plant_id}"]`).filter({ visible: true })
    await expect(cell('score')).toContainText(p.overall_score.toFixed(1)); await expect(cell('on_time_delivery')).toContainText((p.kpis.on_time_delivery * 100).toFixed(1) + '%')
    await expect(cell('rejection_rate')).toContainText((p.kpis.rejection_rate * 100).toFixed(1) + '%'); await expect(cell('cost_deviation_pct')).toContainText(Math.abs(p.kpis.cost_deviation_pct * 100).toFixed(1) + '%')
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0)
})
test('a missing figure is called missing, and a plant with too little data wins nothing', async ({ page }) => {
  await page.route('**/api/rankings?*', async r => { const x = await r.fetch(), d = await x.json(); d.plants[0].kpis.on_time_delivery = null; const l = d.plants[1]; l.status = 'insufficient'; l.rank = null; l.overall_score = null; l.kpis.rejection_rate = 0; await r.fulfill({ json: d }) })
  await page.goto('/rankings'); const box = page.locator('[data-compare]'); await expect(box).toBeVisible()
  await expect(box.locator('[data-m=on_time_delivery]').filter({ hasText: 'No data' }).filter({ visible: true })).toHaveCount(1); await expect(box.getByText('Not ranked').filter({ visible: true }).first()).toBeVisible()
  await expect(box.locator('[data-m=rejection_rate]').filter({ hasText: '0.0%' }).filter({ visible: true })).not.toContainText('Best')
})
test('no text is smaller than 13 pixels', async ({ page }) => {
  for (const p of ['/home', '/rankings?details', '/overview', '/approvals', '/schedule', '/plants', '/allocation', '/settings']) {
    await page.goto(p); await page.waitForLoadState('networkidle')
    const small = await page.evaluate(() => [...document.querySelectorAll('body *')].filter(e => [...e.childNodes].some(n => n.nodeType === 3 && n.textContent!.trim()) && e.getClientRects().length && !e.closest('.sr-only, option, script, style') && parseFloat(getComputedStyle(e).fontSize) < 13).map(e => `${e.textContent!.trim().slice(0, 30)} ${getComputedStyle(e).fontSize}`))
    expect(small, p).toEqual([])
  }
})
