import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, network, test } from './base'

const TITLES = ['Find the Right Plant', 'Understand Your Potential Savings', 'Know What Needs Attention', 'Stay in Control', 'Everything Is Within Reach']
const card = (page: Page) => page.locator('[data-step]'), button = (page: Page, name: string) => page.locator('[data-tour-open]').getByRole('button', { name, exact: true }), gone = async (page: Page) => { await expect(page.locator('[data-tour-open]')).toHaveCount(0); expect(await page.evaluate(() => document.getElementById('root')!.hasAttribute('inert'))).toBe(false) }
/** Somebody who has not seen the tour. What the page saves is kept here, everything else is the real server. Any other saving request fails the test. */
async function newcomer(page: Page, more: (me: any) => any = me => me) {
  const saved: string[] = [], writes: string[] = []; let status = 'not_started'
  await page.route('**/api/me', async r => { const me = await (await r.fetch()).json(); await r.fulfill({ json: more({ ...me, onboarding: { ...me.onboarding, status } }) }) })
  await page.route('**/api/me/tour', r => { status = r.request().postDataJSON().status; saved.push(status); return r.fulfill({ json: { status } }) })
  page.on('request', r => { if (r.method() !== 'GET' && /\/api\//.test(r.url()) && !/me\/tour|allocation\/evaluate/.test(r.url())) writes.push(`${r.method()} ${r.url()}`) })
  return { saved, writes }
}
/** The lit parts, as the overlay draws them, and the card: nothing is covered, everything is inside the window. */
async function sound(page: Page, i: number) {
  await expect(card(page)).toContainText(TITLES[i]); await expect(card(page)).not.toHaveClass(/away/); await page.waitForTimeout(350)
  const r = await page.evaluate(() => {
    const c = document.querySelector('[data-step]')!.getBoundingClientRect(), rings = document.querySelector('[data-rim]')!.getAttribute('d')!.split('M').filter(Boolean).map(d => { const n = d.match(/-?\d+(\.\d+)?/g)!.map(Number), p = document.createElementNS('http://www.w3.org/2000/svg', 'path'), s = document.querySelector('[data-tour-open] svg')!; void n; p.setAttribute('d', 'M' + d); s.append(p); const b = p.getBBox(); p.remove(); return { x: b.x, y: b.y, w: b.width, h: b.height } })
    const parts = [...document.querySelectorAll('[data-tour]')].map(e => e.getBoundingClientRect()).filter(b => b.width)
    return { c: { x: c.x, y: c.y, w: c.width, h: c.height }, rings, parts: parts.map(b => ({ x: b.x, y: b.y, w: b.width, h: b.height })), w: innerWidth, h: innerHeight, wire: document.querySelector('[data-wire]')!.getAttribute('d') }
  })
  for (const o of r.rings) {
    const over = Math.min(o.x + o.w, r.c.x + r.c.w) > Math.max(o.x, r.c.x) && Math.min(o.y + o.h, r.c.y + r.c.h) > Math.max(o.y, r.c.y); expect(over, `card covers step ${i + 1}`).toBe(false)
    expect(o.y).toBeGreaterThan(-12); expect(o.y + o.h).toBeLessThan(r.h + 12); expect(r.parts.some(b => Math.abs(b.x + b.w / 2 - o.x - o.w / 2) < 9 && b.y - o.y <= 13 && b.y - o.y > -9), `step ${i + 1} is lit exactly`).toBe(true)
  }
  expect(r.c.x).toBeGreaterThanOrEqual(0); expect(r.c.x + r.c.w).toBeLessThanOrEqual(r.w); expect(r.c.y).toBeGreaterThanOrEqual(0); expect(r.c.y + r.c.h).toBeLessThanOrEqual(r.h); expect(r.wire).toMatch(/^M/)
  return r
}
const begin = async (page: Page) => { await page.goto('/home'); await button(page, 'Show Me Around').click() }

test.beforeEach(async ({ page, request }) => { const n = await network(request); await page.addInitScript(id => { if (!localStorage.getItem('gmi_dataset')) localStorage.setItem('gmi_dataset', String(id)); if (!localStorage.getItem('gmi_view')) localStorage.setItem('gmi_view', JSON.stringify({ view: innerWidth < 600 ? 'simple' : 'full' })) }, n.ds) })

test('a new person is welcomed once Home is complete, sees five steps, and is not asked again', async ({ page }) => {
  const { saved, writes } = await newcomer(page); let early = false; await page.route('**/api/allocation/evaluate', async r => { await new Promise(f => setTimeout(f, 1500)); early = await page.locator('[data-tour-open]').count() > 0; await r.continue() })
  await page.goto('/home'); const w = page.getByRole('dialog', { name: 'Welcome to GMI' }); await expect(w).toBeVisible(); expect(early, 'not while it is loading').toBe(false); await expect(page.locator('[data-plant]')).toHaveCount(1); await expect(w).toContainText('5 quick steps • Less than a minute'); await expect(button(page, 'Skip for Now')).toBeInViewport()
  await button(page, 'Show Me Around').click(); for (let i = 0; i < 5; i++) { await expect(card(page)).toContainText(`Step ${i + 1} of 5`); await sound(page, i); await expect(button(page, 'Back')).toHaveCount(i ? 1 : 0); await button(page, i < 4 ? 'Next' : 'Finish Tour').click() }
  await gone(page); await expect(page.getByRole('status').filter({ hasText: "You're ready to explore GMI." })).toBeVisible(); expect(await page.evaluate(() => scrollY)).toBeLessThan(5); expect(saved).toEqual(['in_progress', 'completed']); expect(writes).toEqual([])
  await expect(page.getByText("You're ready to explore GMI.")).toHaveCount(0, { timeout: 9000 }); await page.reload(); await expect(page.locator('[data-plant]')).toBeVisible(); await page.waitForTimeout(1500); await expect(page.locator('[data-tour-open]')).toHaveCount(0)
})
test('the last step lights the menu and the search together', async ({ page }) => {
  await newcomer(page); await begin(page); for (let i = 0; i < 4; i++) { await sound(page, i); await button(page, 'Next').click() }
  const r = await sound(page, 4); expect(r.rings).toHaveLength(2); const s = (await page.locator('[data-tour=global-search]').boundingBox())!; expect(r.rings.some(o => Math.abs(o.x + o.w / 2 - s.x - s.width / 2) < 3)).toBe(true); await expect(card(page)).toContainText('You can return to this tour anytime from your profile.')
})
test('it can be left from the welcome, from every step, and with Escape', async ({ page }) => {
  const { saved } = await newcomer(page); await page.goto('/home'); await button(page, 'Skip for Now').click(); await gone(page); expect(saved).toEqual(['skipped']); await page.reload(); await expect(page.locator('[data-plant]')).toBeVisible(); await page.waitForTimeout(1200); await expect(page.locator('[data-tour-open]')).toHaveCount(0)
  for (let stop = 0; stop < 6; stop++) {
    await page.locator('[data-account]').click(); await page.getByRole('button', { name: 'Take Tour Again' }).click(); await expect(page.locator('[data-profile]')).toHaveCount(0)
    for (let i = 0; i < Math.min(stop, 4); i++) { await expect(card(page)).toContainText(TITLES[i]); await expect(card(page)).not.toHaveClass(/away/); await button(page, 'Next').click() }
    await expect(card(page)).toContainText(TITLES[Math.min(stop, 4)]); await expect(card(page)).not.toHaveClass(/away/); if (stop === 5) await page.keyboard.press('Escape'); else await button(page, 'Skip Tour').click()
    await gone(page); await expect(page.locator('[data-account]')).toBeFocused()
  }
})
test('Back goes back, and the keyboard is enough', async ({ page, isMobile }) => {
  test.skip(isMobile, 'a keyboard'); await newcomer(page); await page.goto('/home'); await expect(button(page, 'Show Me Around')).toBeFocused(); await page.keyboard.press('Enter'); await sound(page, 0); await expect(button(page, 'Next')).toBeFocused(); await page.keyboard.press('Enter'); await sound(page, 1); await page.keyboard.press('Shift+Tab'); await expect(button(page, 'Back')).toBeFocused(); await page.keyboard.press('Enter'); await sound(page, 0)
  await page.keyboard.press('Control+k'); await expect(page.getByRole('combobox', { name: /Search/ })).toHaveCount(0); await page.keyboard.press('Escape'); await gone(page); await page.keyboard.press('Control+k'); await expect(page.getByRole('combobox', { name: /Search/ })).toBeVisible()
})
test('nothing behind it can be pressed, and no plan is touched', async ({ page }) => {
  const { writes } = await newcomer(page); await begin(page); for (let i = 0; i < 3; i++) { await sound(page, i); await button(page, 'Next').click() }
  await sound(page, 3); const p = (await page.locator('[data-tour=review-plan]').boundingBox())!; await page.mouse.click(p.x + p.width / 2, p.y + p.height / 2); await page.waitForTimeout(300); await expect(page).toHaveURL(/\/home$/); await expect(card(page)).toContainText('Stay in Control'); expect(writes).toEqual([])
  await button(page, 'Skip Tour').click(); await gone(page); await page.locator('[data-tour=review-plan]').click(); await expect(page).toHaveURL(/\/choose\?/)
})
test('the light stays on its part when the window and the text size change', async ({ page, isMobile }) => {
  test.skip(isMobile, 'a window that changes'); await newcomer(page); await begin(page); await sound(page, 0); await button(page, 'Next').click(); await sound(page, 1); await button(page, 'Next').click()
  for (const [w, h] of [[1024, 768], [820, 1180], [1920, 1080], [683, 384], [1366, 768]]) { await page.setViewportSize({ width: w, height: h }); await page.waitForTimeout(300); await sound(page, 2) }
  for (const s of ['big', 'huge', 'normal']) { await page.evaluate(x => { document.documentElement.dataset.size = x }, s); await page.waitForTimeout(300); await sound(page, 2) }
})
test('it can be taken again from any page and starts from the beginning', async ({ page }) => {
  for (const at of ['/approvals', '/settings', '/choose']) { await page.goto(at); await expect(page.locator('h1').first()).toBeVisible(); await page.locator('[data-account]').click(); await page.getByRole('button', { name: 'Take Tour Again' }).click(); await expect(page).toHaveURL(/\/home$/); await sound(page, 0); await expect(card(page)).toContainText('Step 1 of 5'); await page.keyboard.press('Escape'); await gone(page) }
  expect((await (await page.request.get('/api/me')).json()).onboarding.status, 'finished stays finished').toBe('completed')
})
test('without a recommendation, a saving or a warning it explains what is there', async ({ page }) => {
  await newcomer(page); await page.route('**/api/allocation/evaluate', r => r.fulfill({ json: { status: 'infeasible', message: 'No plant can make this in time.', plan: null, options: [] } })); await page.route('**/api/simple/home?*', async r => { const j = await (await r.fetch()).json(); await r.fulfill({ json: { ...j, attention: [], rest: [] } }) })
  await page.goto('/home'); await expect(page.getByRole('dialog')).toContainText('4 quick steps'); await button(page, 'Show Me Around').click(); await expect(card(page)).toContainText('There is no recommendation to show yet.'); await expect(card(page)).toContainText('Step 1 of 4'); await button(page, 'Next').click(); await expect(card(page)).toContainText('Realised savings are counted only after'); await button(page, 'Next').click(); await expect(card(page)).toContainText('Nothing needs your attention right now.'); await button(page, 'Next').click(); await expect(card(page)).toContainText(TITLES[4]); await button(page, 'Finish Tour').click(); await gone(page)
})
test('a part that disappears during the tour does not leave an empty light', async ({ page }) => {
  await newcomer(page); await begin(page); await sound(page, 0); await button(page, 'Next').click(); await sound(page, 1); await page.evaluate(() => document.querySelectorAll('[data-tour=estimated-savings], [data-tour=savings-overview]').forEach(e => e.removeAttribute('data-tour'))); await page.evaluate(() => { const e = document.createElement('i'); document.querySelector('main')!.append(e) })
  await expect(card(page)).toContainText(TITLES[2]); await expect(card(page)).toContainText('of 4')
})
test('it can be read by everyone', async ({ page }) => {
  await newcomer(page); await page.emulateMedia({ reducedMotion: 'reduce' }); await page.goto('/home'); const look = async (n: string) => { const r = await new AxeBuilder({ page }).include('[data-tour-open]').withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze(); expect(r.violations.map(v => `${v.id}: ${v.nodes.map(x => x.target).join(' | ')}`), n).toEqual([]) }
  await expect(button(page, 'Show Me Around')).toBeVisible(); await look('welcome'); await button(page, 'Show Me Around').click(); for (let i = 0; i < 5; i++) { await sound(page, i); await expect(page.locator('[data-tour-open] [aria-live]')).toContainText(`Step ${i + 1} of 5. ${TITLES[i]}`); await look(TITLES[i]); if (i < 4) await button(page, 'Next').click() }
})
test('the light moves smoothly without a graphics chip', async ({ page, isMobile }) => {
  test.skip(isMobile, 'measured on the desktop size'); await newcomer(page); await begin(page); await sound(page, 0); await button(page, 'Next').click(); await sound(page, 1)
  const fps = page.evaluate(() => new Promise<number>(done => { let n = 0; const t0 = performance.now(), f = (t: number) => { n++; if (t - t0 < 700) requestAnimationFrame(f); else done(1000 * n / (t - t0)) }; requestAnimationFrame(f) })); await button(page, 'Next').click(); expect(await fps).toBeGreaterThan(30)
})
test('two people in one browser: each has a tour, a profile and a state of their own', async ({ page, request, isMobile }) => {
  test.skip(isMobile, 'the same on every size'); const PW = 'long test phrase 42', X = { 'X-Requested-With': 'gmi' }, no = Date.now() % 1e6, root = `Root ${no}`, asha = `Asha ${no}`
  const plants = await (await request.get('/api/master/plants')).json(); for (const [name, role, plant_ids] of [[root, 'Administrator', []], [asha, 'Plant Manager', [plants[0].id]]] as const) expect((await request.post('/api/access/users', { data: { name, role, plant_ids, password: PW } })).status()).toBe(201)
  expect((await request.put('/api/access/policy', { data: { enabled: true } })).status()).toBe(200); await request.post('/api/auth/login', { data: { name: root, password: PW } })
  const enter = async (name: string) => { await page.goto('/login'); await page.getByLabel('Your name').fill(name); await page.getByLabel('Password').fill(PW); await page.keyboard.press('Enter'); await expect(page).toHaveURL(/\/home$/) }, out = async () => { await page.locator('[data-account]').click(); await page.locator('[data-profile]').getByRole('button', { name: 'Log Out' }).click(); await expect(page).toHaveURL(/\/login$/) }
  try {
    await page.goto('/login'); await page.waitForTimeout(800); await expect(page.locator('[data-tour-open]')).toHaveCount(0)
    await enter(root); await button(page, 'Skip for Now').click(); await gone(page); await page.locator('[data-account]').click(); await expect(page.locator('[data-profile]')).toContainText(root); await page.getByRole('link', { name: 'Password & Security' }).click(); await expect(page.getByLabel('Current password')).toBeVisible(); await out()
    await enter(asha); await expect(button(page, 'Show Me Around')).toBeVisible(); await button(page, 'Show Me Around').click()
    const seen: string[] = []; for (let i = 0; i < 6; i++) { await expect(card(page)).not.toHaveClass(/away/); seen.push((await card(page).getAttribute('data-step'))!); const end = await button(page, 'Finish Tour').count(); await button(page, end ? 'Finish Tour' : 'Next').click(); if (end) break; await expect(card(page)).not.toHaveAttribute('data-step', seen[i]) }
    await gone(page); expect(seen).toContain('menu'); const me = await (await page.request.get('/api/me')).json(); if (!me.pages.includes('/choose')) { expect(seen).not.toContain('plant'); expect(seen).not.toContain('review') }
    await page.locator('[data-account]').click(); const p = page.locator('[data-profile]'); await expect(p).toContainText(asha); await expect(p).toContainText('Plant Manager'); await expect(p).toContainText(plants[0].name); await expect(p).not.toContainText(root); await page.keyboard.press('Escape'); await out()
    await enter(root); await expect(page.locator('[data-plant]')).toBeVisible(); await page.waitForTimeout(1200); await expect(page.locator('[data-tour-open]')).toHaveCount(0)
  } finally { expect((await request.put('/api/access/policy', { data: { enabled: false }, headers: X })).status()).toBe(200) }
})
