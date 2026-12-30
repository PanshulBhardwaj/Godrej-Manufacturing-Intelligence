import type { Page } from '@playwright/test'
import { expect, network, test } from './base'

test.beforeEach(async ({ page, request }) => { const n = await network(request); await page.addInitScript(id => { if (!localStorage.getItem('gmi_dataset')) localStorage.setItem('gmi_dataset', String(id)) }, n.ds) })
const menu = (page: Page) => page.locator('nav[aria-label=Main]').filter({ visible: true })
const tab = (page: Page, name: string) => menu(page).getByRole('link', { name, exact: true })
/** The lens lies exactly behind the chosen tab. */
const there = (page: Page, name: string) => expect.poll(async () => { const a = await menu(page).locator('[data-lens]').boundingBox(), b = await tab(page, name).boundingBox(); return a && b ? Math.max(Math.abs(a.x - b.x), Math.abs(a.width - b.width), Math.abs(a.y - b.y), Math.abs(a.height - b.height)) : 99 }).toBeLessThan(1)

test('coloured light is only at the edge of Home and Quick Search, on every page', async ({ page }) => {
  for (const p of ['/home', '/choose', '/my-plants', '/approvals', '/more', '/rankings', '/overview', '/settings', '/automations', '/schedule']) {
    await page.goto(p); await expect(page.locator('main h1, h1').filter({ visible: true }).first()).toBeVisible()
    const at = await page.evaluate(() => [...document.querySelectorAll('[data-chromatic]')].filter(c => c.getClientRects().length).map(c => { const h = c.parentElement!; return h.getAttribute('aria-label') ?? h.textContent }))
    expect(at, p).toEqual(['Home', 'Quick Search'])
  }
})
test('one lens moves to the chosen tab, also when the choice changes on the way, and with back and forward', async ({ page }) => {
  await page.goto('/home'); await there(page, 'Home'); await expect(menu(page).locator('[data-lens]')).toHaveCount(1)
  for (const n of ['Plan Production', 'Plants', 'Approvals', 'More', 'Home']) { await tab(page, n).click(); await there(page, n) }
  await tab(page, 'More').click({ noWaitAfter: true }); await tab(page, 'Plants').click({ noWaitAfter: true }); await tab(page, 'Approvals').click({ noWaitAfter: true }); await tab(page, 'Plan Production').click()
  await expect(page).toHaveURL(/choose/); await there(page, 'Plan Production'); await page.goBack(); await there(page, 'Approvals'); await page.goForward(); await there(page, 'Plan Production')
  await page.setViewportSize({ width: 1100, height: 700 }); await there(page, 'Plan Production'); await page.goto('/approvals'); await there(page, 'Approvals')
  await tab(page, 'Plants').focus(); await page.keyboard.press('Enter'); await there(page, 'Plants')
})
test('a click that is not finished brings the lens back', async ({ page }) => {
  await page.goto('/home'); await there(page, 'Home'); const b = (await tab(page, 'More').boundingBox())!; await page.mouse.move(b.x + 20, b.y + 20); await page.mouse.down(); await page.waitForTimeout(150); await page.mouse.move(b.x + 20, b.y + 400); await page.mouse.up(); await there(page, 'Home'); await expect(page).toHaveURL(/home/)
})
test('with less motion the lens is there at once and nothing sweeps', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' }); await page.goto('/home'); await there(page, 'Home')
  await tab(page, 'More').click(); await expect(tab(page, 'More')).toHaveAttribute('aria-current', 'page'); expect(await page.evaluate(() => { const v = (q: string) => [...document.querySelectorAll(q)].find(x => x.getClientRects().length)!.getBoundingClientRect(); return Math.abs(v('[data-lens]').x - v('nav a[aria-current=page]').x) })).toBeLessThan(1)
  await page.getByRole('button', { name: 'Quick Search' }).hover(); const pic = () => page.evaluate(() => { const c = [...document.querySelectorAll<HTMLCanvasElement>('header [data-chromatic]')].find(x => x.getClientRects().length)!; return c.toDataURL() }), a = await pic(); await page.waitForTimeout(500); expect(await pic()).toBe(a)
})
test('the light comes to rest: no drawing goes on once nobody touches anything', async ({ page }) => {
  await page.addInitScript(() => { const r = requestAnimationFrame.bind(window); (window as any).frames_ = 0; window.requestAnimationFrame = f => { (window as any).frames_++; return r(f) } })
  await page.goto('/home'); await expect(page.locator('[data-best] [data-plant]')).toBeVisible(); await page.waitForTimeout(6500); const a = await page.evaluate(() => (window as any).frames_); await page.waitForTimeout(1000); expect(await page.evaluate(() => (window as any).frames_) - a).toBeLessThan(3)
})
test('Quick Search opens with a press or Ctrl K, is worked with the keys, and gives the focus back', async ({ page }) => {
  await page.goto('/home'); const b = page.getByRole('button', { name: 'Quick Search' }), box = page.getByRole('dialog', { name: 'Quick Search' }); await b.click(); await expect(box.getByRole('combobox')).toBeFocused(); await expect(box.getByText('Suggestions')).toBeVisible()
  await page.keyboard.press('Escape'); await expect(box).toHaveCount(0); await expect(b).toBeFocused()
  await page.keyboard.press('Control+k'); await page.keyboard.type('schedule'); await expect(box.getByRole('option').first()).toContainText('Production Schedule'); await page.keyboard.press('ArrowDown'); await expect(box.getByRole('option').nth(1)).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('ArrowUp'); await page.keyboard.press('Enter'); await expect(page).toHaveURL(/\/schedule/)
  await page.keyboard.press('Control+k'); await expect(box.getByText('Recent Searches')).toBeVisible(); await expect(box.getByRole('option').first()).toContainText('Production Schedule')
})
test('Quick Search understands a question and opens the tool with the answer filled in', async ({ page, request }) => {
  const id = (await (await request.get('/api/master/plants')).json()).find((p: any) => /Malanpur/.test(p.name)).id, find = async (q: string) => { await page.keyboard.press('Control+k'); await page.getByRole('combobox', { name: /Search for a tool/ }).fill(q); await page.keyboard.press('Enter') }
  await page.goto('/home'); await expect(page.getByRole('button', { name: 'Quick Search' })).toBeVisible(); await find('What if Malanpur stops working?'); await expect(page).toHaveURL(new RegExp(`what-if\\?type=plant&plant=${id}`)); await expect(page.locator('label', { hasText: /^Plant/ }).locator('select')).toHaveValue(String(id)); await expect(page.getByLabel('What happens')).toHaveValue('plant')
  for (const [q, u] of [['Compare plants', /rankings/], ['Late orders', /root-cause\?tab=Late/], ['Energy cost', /sustainability/], ['Pending approvals', /approvals/], ['Which plant should I select?', /choose/]] as const) { await find(q); await expect(page, q).toHaveURL(u) }
})
test('Ask is in the corner of every page except its own, and hides nothing at the end of a page', async ({ page }) => {
  for (const p of ['/home', '/schedule', '/approvals', '/settings', '/what-if']) {
    await page.goto(p); await page.waitForLoadState('networkidle').catch(() => undefined); const a = page.locator('[data-ask]'); await expect(a).toBeVisible()
    await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight)); const top = (await a.boundingBox())!.y
    expect(await page.evaluate(() => Math.max(...[...document.querySelectorAll('main :is(a, button, input, p, td)')].filter(e => e.getClientRects().length).map(e => e.getBoundingClientRect().bottom))), p).toBeLessThanOrEqual(top + 1)
  }
  await page.locator('[data-ask]').click(); await expect(page).toHaveURL(/\/ask$/); await expect(page.locator('[data-ask]')).toHaveCount(0)
})
test('without WebGL the app works and the controls keep still glass', async ({ page }) => {
  await page.addInitScript(() => { const g = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, t: string, ...a: any[]) { return t.startsWith('webgl') ? null : (g as any).call(this, t, ...a) } as any })
  await page.goto('/home'); await there(page, 'Home'); await expect(page.locator('header .chromatic.flat').filter({ visible: true })).toHaveCount(2); await tab(page, 'Plants').click(); await there(page, 'Plants')
})
