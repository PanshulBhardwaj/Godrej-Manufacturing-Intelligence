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
