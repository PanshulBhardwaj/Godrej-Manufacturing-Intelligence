import { expect, network, test } from './base'

test.beforeEach(async ({ page, request }) => { const n = await network(request); await page.addInitScript(id => { if (!localStorage.getItem('gmi_dataset')) localStorage.setItem('gmi_dataset', String(id)) }, n.ds) })

test('the key figures are on the first screen, and each one opens its page', async ({ page }) => {
  await page.goto('/home')
  const figures = page.locator('[data-kpi]')
  await expect(figures).toHaveCount(5)
  for (const f of await figures.all()) { const b = (await f.boundingBox())!; expect(b.y + b.height).toBeLessThan(page.viewportSize()!.height) }
  await expect(page.locator('[data-kpi=output]')).toContainText('%')
  await figures.first().getByRole('link').click(); await expect(page).toHaveURL(/overview/)
})
test('what needs attention comes before the plant choice', async ({ page }) => {
  await page.goto('/home')
  const a = page.locator('[data-part=attention]'), b = page.locator('[data-best]')
  await expect(a.getByRole('listitem').first()).toBeVisible(); await expect(b.getByRole('listitem').first()).toContainText('₹')
  expect((await a.boundingBox())!.y).toBeLessThanOrEqual((await b.boundingBox())!.y); expect((await a.boundingBox())!.y).toBeLessThan(900)
})
test('six shortcuts, and all twelve tools one press away', async ({ page }) => {
  await page.goto('/home'); await expect(page.locator('[data-app]')).toHaveCount(6)
  await page.getByRole('button', { name: 'All tools' }).click(); await expect(page.locator('[data-app]')).toHaveCount(12)
})
test('no page is wider than the screen, and Home stays short on a phone', async ({ page }) => {
  await page.goto('/home'); await expect(page.locator('[data-best] li').first()).toContainText('₹'); await page.waitForLoadState('networkidle')
  const [w, h] = await page.evaluate(() => [document.documentElement.scrollWidth - innerWidth, document.documentElement.scrollHeight])
  expect(w).toBeLessThanOrEqual(0); if (page.viewportSize()!.width < 500) expect(h).toBeLessThan(3000)
})
test('the savings stages are kept apart', async ({ page }) => {
  await page.goto('/home')
  const part = page.locator('[data-part=savings]'); await expect(part).toBeVisible(); if (await part.getByRole('button').count()) await part.getByRole('button').click()
  await expect(part.locator('[data-stage]')).toHaveCount(4); await expect(part.locator('[data-stage=realised]')).toContainText('Not available yet')
})

for (const [w, h] of [[768, 1024], [1024, 768], [683, 384], [1920, 1080]]) test(`the header and the new pages fit ${w} by ${h}`, async ({ page }) => {
  await page.setViewportSize({ width: w, height: h })
  for (const p of ['/home', '/schedule', '/setup?list=shifts', '/evidence', '/what-if']) { await page.goto(p); await page.waitForLoadState('networkidle').catch(() => undefined); expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), p).toBeLessThanOrEqual(0) }
})

test('the age of the data stands above everything that is read from it', async ({ page }) => {
  await page.goto('/home')
  const line = page.locator('[data-line]'); await expect(line).toContainText('Demo data'); await expect(line).toContainText('Records up to 30 September 2026'); await expect(line).toContainText('days old')
  await expect(page.locator('[data-kpi]').first()).toBeVisible()
  expect((await line.boundingBox())!.y).toBeLessThan((await page.locator('[data-kpi]').first().boundingBox())!.y)
})
test('every alert can be opened from Home, not only the first ones', async ({ page }) => {
  await page.goto('/home')
  const a = page.locator('[data-part=attention]'), all = a.getByRole('button', { name: /^View all alerts/ })
  await expect(all).toBeVisible(); const n = Number((await all.innerText()).match(/\d+/)![0]); expect(n).toBeGreaterThan(5)
  await all.click(); await expect(a.getByRole('listitem').filter({ visible: true })).toHaveCount(n)
})
test('Home is for decisions and the dashboard is for analysis', async ({ page }) => {
  await page.goto('/'); await expect(page).toHaveURL(/home/)
  await page.goto('/overview'); await expect(page.getByRole('heading', { name: 'Performance dashboard' })).toBeVisible(); await expect(page.getByRole('heading', { name: 'Plant scores' })).toBeVisible()
  for (const t of ['Command Centre', 'New here?', 'What is this?']) await expect(page.getByText(t)).toHaveCount(0)
  await page.goto('/automations?tab=activity'); await expect(page.getByRole('heading', { name: 'Latest results' })).toBeVisible()
})
test('the welcome line goes away for good', async ({ page }) => {
  await page.goto('/home'); await expect(page.getByText('New here?')).toBeVisible()
  await page.getByRole('button', { name: 'Close the welcome' }).click(); await expect(page.getByText('New here?')).toHaveCount(0)
  await page.reload(); await expect(page.locator('[data-kpi]').first()).toBeVisible(); await expect(page.getByText('New here?')).toHaveCount(0)
})
test('no text on Home or the dashboard is smaller than 12 pixels', async ({ page }) => {
  for (const p of ['/home', '/overview']) { await page.goto(p); await page.waitForLoadState('networkidle')
    expect(await page.evaluate(() => [...document.querySelectorAll('body *')].filter(e => [...e.childNodes].some(n => n.nodeType === 3 && n.textContent!.trim()) && !e.closest('.sr-only') && (e as HTMLElement).offsetParent && parseFloat(getComputedStyle(e).fontSize) < 12).map(e => e.textContent!.slice(0, 30))), p).toEqual([]) }
})
test('the level of an alert can be changed in Settings', async ({ page, request }) => {
  await page.goto('/settings'); await page.getByLabel('Operating cost above benchmark').selectOption('info'); await page.getByRole('button', { name: 'Save levels' }).click(); await expect(page.getByText('Alert levels saved.')).toBeVisible()
  const e = (await (await request.get('/api/settings/severity')).json()).events.find((x: any) => x.key === 'plant_cost'); expect(e.level).toBe('info')
  await request.put('/api/settings/severity', { data: { levels: { plant_cost: 'warning' } } })
})
test('the menu bar fits before the letters have loaded', async ({ page }) => {
  await page.route('**/*.woff2', r => r.abort()); await page.setViewportSize({ width: 1024, height: 768 }); await page.goto('/home'); await expect(page.locator('header')).toBeVisible()
  expect(await page.evaluate(() => Math.max(...[...document.querySelectorAll('header *')].map(e => e.getBoundingClientRect().right)))).toBeLessThanOrEqual(1024 - 16)
})
