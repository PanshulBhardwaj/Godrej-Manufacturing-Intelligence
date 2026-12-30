import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, iso, network, test } from './base'

/** How far each hand is from the middle, in pixels, and which picture it shows (as a short number made of its points). */
const hands = (page: Page) => page.evaluate(() => [...document.querySelectorAll<HTMLCanvasElement>('[data-hands] canvas')].map(c => { const d = c.width ? c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data : []; let n = 0; for (let i = 3; i < d.length; i += 4 * 997) n = (n * 31 + d[i]) % 1e9; return { x: Math.round(new DOMMatrix(getComputedStyle(c).transform).m41), n } }))
const to = async (page: Page, part: number) => { await page.evaluate(p => { const e = document.getElementById('top')!; scrollTo({ top: (e.offsetHeight - innerHeight) * p, behavior: 'instant' }) }, part); await page.waitForTimeout(700) }
const loaded = (page: Page) => page.waitForFunction(() => performance.getEntriesByType('resource').filter(r => /\/home\/(small|large)\//.test(r.name)).length === 72, null, { timeout: 40_000 })

test('the first page is public, asks the server for nothing, and leads through the login to the dashboard', async ({ page }) => {
  const asked: string[] = []; page.on('request', r => { if (r.url().includes('/api/')) asked.push(r.url()) })
  await page.goto('/'); await expect(page.getByRole('heading', { level: 1, name: /Human Judgement/ })).toBeVisible(); await page.waitForLoadState('networkidle'); expect(asked).toEqual([])
  await page.getByRole('link', { name: 'Log In' }).first().click(); await expect(page).toHaveURL(/\/login$/); await expect(page.getByRole('heading', { name: 'Welcome Back' })).toBeVisible()
  await page.getByRole('button', { name: 'Open the Dashboard' }).click(); await expect(page).toHaveURL(/\/home$/); await expect(page.locator('[data-best] [data-plant]')).toBeVisible()
})
test('Log Out is in the menu of everybody and leads to the login page', async ({ page }) => {
  await page.goto('/home'); await page.locator('[data-account]').click(); const out = page.locator('[data-profile]').getByRole('button', { name: 'Log Out' }); await expect(out).toBeInViewport(); await expect(page.locator('[data-profile]')).not.toContainText('not switched on'); await out.click()
  await expect(page).toHaveURL(/\/login$/); await expect(page.getByRole('heading', { name: 'Welcome Back' })).toBeVisible(); await expect(page.getByRole('button', { name: 'Open the Dashboard' })).toBeVisible(); await expect(page.locator('body')).not.toContainText('not switched on')
})
test('the menu of the person is short, shows their initials, and Settings keeps how the app looks', async ({ page }) => {
  await page.goto('/home'); const me = page.locator('[data-account]'), menu = page.locator('[data-profile]'); await expect(me).toHaveText('LU'); await me.click(); for (const w of ['How Much to Show', 'Text Size']) await expect(menu).not.toContainText(w); await expect(menu.getByLabel('Records Shown')).toBeVisible()
  await menu.getByRole('link', { name: 'Settings' }).click(); await page.getByRole('group', { name: 'Text Size' }).getByRole('button', { name: 'Very Large' }).click(); expect(await page.evaluate(() => document.documentElement.dataset.size)).toBe('huge'); await page.getByRole('group', { name: 'How Much to Show' }).getByRole('button', { name: 'Everything' }).click(); await expect(page.getByRole('link', { name: 'Planning & Decisions' })).toBeVisible()
  for (const [name, short] of [['Panshul Bhardwaj', 'PB'], ['', 'LU']]) { await page.route('**/api/me', async r => r.fulfill({ json: { ...await (await r.fetch()).json(), name } })); await page.goto('/home'); await expect(me).toHaveText(short); await page.unroute('**/api/me') }
})
test('the hands follow the scroll position: they rest when it rests, touch, and go back', async ({ page }) => {
  await page.goto('/'); await loaded(page); await page.waitForTimeout(500); const start = await hands(page); expect(start[0].x).toBeLessThan(-50); expect(start[1].x).toBeGreaterThan(50); expect(Math.abs(start[0].x + start[1].x)).toBeLessThanOrEqual(1)
  await page.waitForTimeout(1500); expect(await hands(page), 'nothing moves by itself').toEqual(start)
  await to(page, .4); const mid = await hands(page); expect(mid[0].x).toBeGreaterThan(start[0].x); expect(mid[0].x).toBeLessThan(0); expect(mid[0].n, 'the fingers move too').not.toBe(start[0].n); await page.waitForTimeout(600); expect(await hands(page), 'stopping stops them').toEqual(mid)
  await to(page, .8); const touch = await hands(page); expect(Math.abs(touch[0].x)).toBe(0); expect(Math.abs(touch[1].x)).toBe(0)
  await to(page, .4); expect(await hands(page), 'the same place gives the same picture on the way back').toEqual(mid); await to(page, 0); expect(await hands(page)).toEqual(start)
})
test('a login appears once the fingers have touched, and leaves again on the way back', async ({ page }) => {
  await page.goto('/'); const go = page.locator('#top').getByRole('link', { name: 'Log In' }); await expect(go).toHaveCount(0); await to(page, .6); await expect(go).toHaveCount(0)
  await to(page, .9); await expect(go).toBeInViewport(); await to(page, .5); await expect(go).toHaveCount(0)
  await to(page, .9); await go.click(); await expect(page).toHaveURL(/\/login$/); await expect(page.getByRole('heading', { name: 'Welcome Back' })).toBeVisible()
})
test('the example orders on the first page are the answers of the planner', async ({ page, request }) => {
  const n = await network(request), names: Record<string, RegExp> = { South: /Chengalpattu/, Central: /Malanpur/, Coast: /Pondicherry/ }; await page.goto('/'); const box = page.locator('#choice'); await box.scrollIntoViewIfNeeded()
  for (const [city, best] of [['Delhi', 'Central'], ['Chennai', 'South'], ['Mumbai', 'South']] as const) {
    await box.getByRole('button', { name: city }).click(); const row = box.locator('li').filter({ hasText: 'Recommended' }); await expect(row).toHaveCount(1); await expect(row).toContainText(best)
    const r = await (await request.post('/api/allocation/evaluate', { data: { dataset_id: n.ds, product_id: n.product('Cinthol'), destination_id: n.city(city), quantity: 50000, start_date: iso(1), due_date: iso(60) } })).json()
    // the figures of the page were taken with a changeover of ₹5,000 entered under Settings; the fresh demo of these tests has none, and says 0
    expect(r.plan.changeover).toBe(0); expect(r.plan.rows[0].plant).toMatch(names[best]); await expect(row).toContainText(`₹${((r.plan.landed + 5000) / 1e5).toFixed(2)} lakh`)
  }
  await box.getByRole('button', { name: 'Delhi' }).click(); await expect(box).toContainText('Transport changes the answer: Central, not South.')
})
test('stopping the plant shows what the simulation found, and starting it again takes it back', async ({ page }) => {
  await page.goto('/'); const b = page.locator('#what-if'); await b.scrollIntoViewIfNeeded(); await b.getByRole('button', { name: 'Stop South Plant' }).click(); await expect(b.locator('dl')).toContainText('24'); await expect(b.locator('dl')).toContainText('11'); await expect(b.locator('dl')).toContainText('₹1.33 crore')
  await b.getByRole('button', { name: 'Start South Plant Again' }).click(); await expect(b.locator('dl')).not.toContainText('crore')
})
test('a person logs in: a wrong password is refused by the server, the right one opens the page that was asked for', async ({ page }) => {
  let inside = false; const no = { status: 401, json: { error: { code: 'sign_in', message: 'Please sign in.' } } }
  await page.route('**/api/me', r => inside ? r.continue() : r.fulfill(no))
  await page.route('**/api/auth/login', r => { inside = r.request().postDataJSON().password === 'right'; return inside ? r.fulfill({ json: { name: 'Asha', role: 'Planner' } }) : r.fulfill({ status: 401, json: { error: { code: 'login', message: 'The name or the password is wrong.' } } }) })
  await page.goto('/approvals'); await expect(page.getByRole('heading', { name: 'Welcome Back' })).toBeVisible(); await expect(page.locator('[data-open]')).toHaveCount(0); const go = page.getByRole('button', { name: 'Log In' }); await expect(go).toBeDisabled()
  await page.getByLabel('Your name').fill('Asha'); await page.getByLabel('Password').fill('wrong'); await go.click(); await expect(page.getByRole('alert')).toContainText('wrong'); await expect(page.getByRole('heading', { name: 'Welcome Back' })).toBeVisible()
  await page.getByLabel('Password').fill('right'); await page.keyboard.press('Enter'); await expect(page.getByRole('heading', { name: 'Pending Approvals' })).toBeVisible(); await expect(page).toHaveURL(/approvals/)
})
test('the login never leads to another site', async ({ page }) => {
  for (const n of ['//evil.example', 'https://evil.example', '/\\evil.example']) { await page.goto(`/login?next=${encodeURIComponent(n)}`); await page.getByRole('button', { name: 'Open the Dashboard' }).click(); await expect(page).toHaveURL(/^http:\/\/127\.0\.0\.1:\d+\/home$/) }
  await page.goto('/login?next=/schedule'); await page.getByRole('button', { name: 'Open the Dashboard' }).click(); await expect(page).toHaveURL(/\/schedule$/)
})
test('with less motion everything is there at once and nothing is pinned', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' }); await page.goto('/'); await expect(page.getByRole('heading', { level: 1 })).toBeVisible(); await page.waitForTimeout(1200)
  expect((await hands(page)).map(h => Math.abs(h.x))).toEqual([0, 0]); expect(await page.evaluate(() => document.getElementById('top')!.offsetHeight <= innerHeight + 2)).toBe(true); await expect(page.locator('#checks dl')).toContainText('61')
  await page.goto('/login'); await page.getByRole('button', { name: 'Open the Dashboard' }).click(); await expect(page).toHaveURL(/\/home$/)
})
test('both pages can be read by everyone and fit every screen', async ({ page, isMobile }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  for (const p of ['/', '/login']) {
    for (const [w, h] of isMobile ? [[390, 844], [360, 640]] : [[1366, 768], [1920, 1080], [2560, 1440], [1024, 768], [768, 1024], [683, 384]]) { await page.setViewportSize({ width: w, height: h }); await page.goto(p); await page.waitForTimeout(400); expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), `${p} ${w}`).toBeLessThanOrEqual(0) }
    await page.setViewportSize(isMobile ? { width: 390, height: 844 } : { width: 1366, height: 768 }); await page.goto(p); await page.waitForTimeout(800); const r = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze(); expect(r.violations.map(v => `${v.id}: ${v.nodes.slice(0, 3).map(n => n.target).join(' | ')}`), p).toEqual([])
  }
})
test('the opening moves smoothly without a graphics chip', async ({ page, isMobile }) => {
  test.skip(isMobile, 'measured on the desktop size'); await page.setViewportSize({ width: 1536, height: 864 }); await page.goto('/'); await loaded(page); await page.waitForTimeout(1500)
  const fps = await page.evaluate(() => new Promise<number>(done => { const t0 = performance.now(), end = document.getElementById('top')!.offsetHeight; let n = 0, y = 0; const f = (t: number) => { n++; y += 16; scrollTo(0, Math.abs(y % (2 * end) - end)); if (t - t0 < 4000) requestAnimationFrame(f); else done(1000 * n / (t - t0)) }; requestAnimationFrame(f) }))
  expect(fps).toBeGreaterThan(30)
})
