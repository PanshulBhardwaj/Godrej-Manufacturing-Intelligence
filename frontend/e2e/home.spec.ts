import { expect, network, test } from './base'

test.beforeEach(async ({ page, request }) => { const n = await network(request); await page.addInitScript(id => { if (!localStorage.getItem('gmi_dataset')) localStorage.setItem('gmi_dataset', String(id)) }, n.ds) })

test('the main question and its button are on the first screen, and every key figure opens its page', async ({ page }) => {
  await page.goto('/home'); const go = page.getByRole('button', { name: 'Find Best Plant' }); await expect(page.getByRole('heading', { level: 1, name: 'Which Plant Should Produce This Order?' })).toBeVisible(); await expect(go).toBeVisible()
  const b = (await go.boundingBox())!; expect(b.y + b.height).toBeLessThan(page.viewportSize()!.height)
  const figures = page.locator('[data-kpi]'); await expect(figures).toHaveCount(5); await expect(page.locator('[data-kpi=output]')).toContainText('%'); await expect(page.locator('[data-kpi=capacity]')).toContainText('units were free')
  await figures.first().getByRole('link').click(); await expect(page).toHaveURL(/overview/)
})
test('Home follows the agreed order: plant, savings, warnings, figures, plants, dates, more', async ({ page }) => {
  await page.goto('/home'); await expect(page.locator('[data-plant]')).toBeVisible(); await expect(page.locator('[data-part=attention] li').first()).toBeVisible(); await expect(page.locator('[data-kpi]').first()).toBeVisible(); await expect(page.locator('[data-part=plants]')).toBeVisible()
  const seen = await page.evaluate(() => [...document.querySelectorAll('[data-part], [data-kpis]')].map(e => (e as HTMLElement).dataset.part ?? 'figures-row')); expect(seen.slice(0, 7)).toEqual(['recommendation', 'savings', 'attention', 'figures-row', 'plants', 'soon', 'figures'])
})
test('six shortcuts, and all twelve tools one press away', async ({ page }) => {
  await page.goto('/home'); await expect(page.locator('[data-app]')).toHaveCount(6)
  await page.getByRole('button', { name: 'All Tools' }).click(); await expect(page.locator('[data-app]')).toHaveCount(12)
})
test('no page is wider than the screen, and Home stays short on a phone', async ({ page }) => {
  await page.goto('/home'); await expect(page.locator('[data-best] [data-plant]')).toBeVisible(); await page.waitForLoadState('networkidle')
  const [w, h] = await page.evaluate(() => [document.documentElement.scrollWidth - innerWidth, document.documentElement.scrollHeight])
  expect(w).toBeLessThanOrEqual(0); if (page.viewportSize()!.width < 500) expect(h).toBeLessThan(4800)      // was 3000 before the order form, its answer, the savings card and the two plant graphs were asked for on Home; the tables stay folded
})
test('the savings stages are kept apart', async ({ page }) => {
  await page.goto('/home')
  const part = page.locator('[data-part=savings]'); await expect(part).toBeVisible(); if (await part.getByRole('button').count()) await part.getByRole('button').click()
  await expect(part.locator('[data-stage]')).toHaveCount(5); await expect(part.locator('[data-stage=identified]')).toContainText('Estimate'); await expect(part.locator('[data-stage=realised]')).toContainText('None Recorded Yet')
})

for (const [w, h] of [[768, 1024], [1024, 768], [683, 384], [1920, 1080]]) test(`the header and the new pages fit ${w} by ${h}`, async ({ page }) => {
  await page.setViewportSize({ width: w, height: h })
  for (const p of ['/home', '/schedule', '/setup?list=shifts', '/evidence', '/what-if']) { await page.goto(p); await page.waitForLoadState('networkidle').catch(() => undefined); expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), p).toBeLessThanOrEqual(0) }
})

test('the age of the data is read before the figures and is on the first screen', async ({ page }) => {
  await page.goto('/home')
  const line = page.locator('[data-line]'); await expect(line).toContainText('Demo data'); await expect(line).toContainText('Records up to 30 September 2026'); await expect(line).toContainText('days old')
  await line.getByRole('button').click(); await expect(page.locator('[data-hint-text]')).toContainText('Everything shown describes that time, not today.'); await page.keyboard.press('Escape'); await expect(page.locator('[data-hint-text]')).toHaveCount(0)
  await expect(page.locator('[data-kpi]').first()).toBeVisible()
  expect(await page.evaluate(() => !!(document.querySelector('[data-line]')!.compareDocumentPosition(document.querySelector('[data-kpi]')!) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true)
  const b = (await line.boundingBox())!; expect(b.y + b.height).toBeLessThan(page.viewportSize()!.height / 2)
})
test('the warnings card shows two headings; everything else opens in a panel over the page', async ({ page }) => {
  await page.goto('/home'); const a = page.locator('[data-part=attention]'), all = a.getByRole('button', { name: 'View All Warnings' }); await expect(all).toBeVisible(); await expect(a.getByRole('listitem')).toHaveCount(2)
  const ds = await page.evaluate(() => localStorage.getItem('gmi_dataset')), h = await (await page.request.get(`/api/simple/home?dataset_id=${ds}&lang=en`)).json(), every = [...h.attention, ...h.rest]; expect(every.length).toBeGreaterThan(5)
  await expect(a.locator('section').first()).toContainText(String(every.length)); await expect(a).not.toContainText(every[0].why)
  const tall = () => page.evaluate(() => document.documentElement.scrollHeight), was = await tall(), box = page.getByRole('dialog', { name: 'Needs Attention' })
  await a.getByRole('listitem').first().click(); await expect(box.locator('[data-alert]')).toHaveCount(every.length); for (const x of every) { const row = box.locator(`[data-alert="${x.key}"]`); await expect(row).toContainText(x.why); if (x.impact) await expect(row).toContainText(x.impact); await expect(row.getByRole('link')).toHaveAttribute('href', x.to) }
  expect(await tall()).toBe(was); await page.keyboard.press('Escape'); await expect(box).toHaveCount(0); await expect(all).toBeFocused()
  await page.keyboard.press('Enter'); await expect(box.getByRole('button', { name: 'Show Fewer' })).toBeFocused(); await page.mouse.click(3, 300); await expect(box).toHaveCount(0)
})
test('a bar of the plant chart shows the figure of the server and opens the plant', async ({ page, request }) => {
  await page.goto('/home'); const c = page.locator('[data-part=plants]'), d = await (await request.get(`/api/simple?dataset_id=${await page.evaluate(() => localStorage.getItem('gmi_dataset'))}`)).json(), top = [...d.plants].sort((x: any, y: any) => y.score - x.score)[0]
  await expect(c.locator('ol li')).toHaveCount(d.plants.length); await expect(c.locator('ol li').first()).toContainText(`${Math.round(top.score)} / 100`); await c.getByRole('button', { name: 'Output Against Plan' }).click(); await expect(c).toContainText('Target: 100%')
  await expect(c.locator('[data-trend]')).toHaveCount(0); await c.getByRole('button', { name: 'Overall Score' }).click(); await expect(c.locator('[data-trend] .recharts-line')).toHaveCount(d.plants.length); await c.locator('ol a').first().click(); await expect(page).toHaveURL(new RegExp(`my-plants/${top.id}$`))
})
test('the choice of records is only in the menu of the person', async ({ page }) => {
  for (const p of ['/home', '/overview']) { await page.goto(p); await expect(page.locator('[data-line]')).toBeVisible(); await expect(page.getByLabel('Records Shown')).toHaveCount(0) }
  await page.getByRole('button', { name: 'Display' }).click(); await expect(page.getByLabel('Records Shown')).toBeVisible()
})
test('Home is for decisions and the dashboard is for analysis', async ({ page }) => {
  await page.goto('/login'); await page.getByRole('button', { name: 'Open the Dashboard' }).click(); await expect(page).toHaveURL(/home/)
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

test('the look: no side bar, white marble, liquid glass on every box, button and tile, a mirrored menu', async ({ page }) => {
  await page.goto('/home'); await expect(page.locator('[data-best] [data-plant]')).toBeVisible()
  const c = await page.evaluate(() => { const s = (e: Element, p?: string) => getComputedStyle(e, p); return { page: s(document.documentElement).backgroundColor, marble: s(document.body, '::before').backgroundImage, font: s(document.body).fontFamily, tall: [...document.querySelectorAll('nav, aside')].filter(n => { const r = n.getBoundingClientRect(); return r.height > r.width }).length, blurred: [...document.querySelectorAll('body *')].filter(e => (s(e) as any).backdropFilter !== 'none').length, glass: [...document.querySelectorAll('main .glass')].filter(e => !e.parentElement!.closest('.glass') && !(!/inset/.test(s(e).boxShadow) && s(e, '::before').backgroundImage.includes('gradient') && [...s(e).backgroundImage.slice(s(e).backgroundImage.lastIndexOf('linear-gradient')).matchAll(/rgba?\((\d+), (\d+), (\d+)(?:, ([\d.]+))?/g)].every(m => m[1] === '255' && m[2] === '255' && m[3] === '255' && Number(m[4]) < .5))).length, bar: s(document.querySelector('header .topbar, .topbar')!, '::after').backgroundImage, box: s(document.querySelector('header > div')!).backgroundImage + s(document.querySelector('header > div')!).boxShadow } })
  expect(c.page).toBe('rgb(228, 231, 234)'); expect(c.marble).toContain('marble'); expect(c.font).toMatch(/^Montserrat/); expect(c.tall).toBe(0); expect(c.blurred, 'nothing blurs its background, for computers without a graphics chip').toBe(0); expect(c.glass, 'boxes that are not clear, colourless glass with a lit edge').toBe(0); expect(c.bar, 'the bar mirrors a window').toContain('112deg'); expect(c.box, 'no box around GMI').toBe('nonenone')
  await expect(page.locator('main .glass.key')).toHaveCount(1)
  // The owner's rule: buttons, tiles and badges are lit glass too, and no button is a flat or dark block.
  expect(await page.evaluate(() => [...document.querySelectorAll('.solid, .outline-btn, .drop')].filter(e => { const s = getComputedStyle(e); return e.getClientRects().length && !(s.backgroundImage.includes('gradient') && /inset/.test(s.boxShadow) && s.color !== 'rgb(255, 255, 255)') }).map(e => e.textContent!.slice(0, 30)))).toEqual([]); await expect(page.locator('[data-part=plants]')).toHaveClass(/quiet/)
})
test('the recommendation is the answer of the planner, with its example named', async ({ page, request }) => {
  await page.goto('/home'); const box = page.locator('[data-best]'); await expect(box.getByText('Recommended Plant')).toBeVisible(); await expect(box.getByText('Example Order')).toBeVisible()
  await box.getByLabel('Destination').selectOption({ label: 'Mumbai' }); await box.getByLabel('Quantity').fill('80000'); await expect(box.getByText('Find the best plant again')).toBeVisible()
  const sent = page.waitForRequest(r => r.url().includes('/api/allocation/evaluate')); await box.getByRole('button', { name: 'Find Best Plant' }).click(); const body = (await sent).postDataJSON(); expect(body.quantity).toBe(80000)
  const r = await (await request.post('/api/allocation/evaluate', { data: body })).json(), rows: any[] = r.plan.rows, names = rows.map(x => x.plant.replace(/ Plant$/, '').replace(/ \(.*\)/, '')).join(' + '), sum = (...k: string[]) => rows.reduce((a, x) => a + k.reduce((b, y) => b + x[y], 0), 0), shown = (v: number) => v >= 1e5 ? (v / 1e5).toFixed(2) : Math.round(v).toLocaleString('en-IN')
  await expect(box.locator('[data-plant]')).toHaveText(names); await expect(box.getByText('Example Order')).toHaveCount(0); await expect(box).toContainText(shown(r.plan.landed))
  await expect(box.locator('[data-fact=make]')).toContainText(shown(sum('manufacturing', 'quality_loss', 'setup', 'changeover', 'overtime'))); await expect(box.locator('[data-fact=move]')).toContainText(shown(sum('freight', 'handling')))
  const next = r.options.filter((o: any) => o.plan && !rows.some(x => x.plant_id === o.plant_id))[0]; if (next && next.plan.landed > r.plan.landed) await expect(box.locator('[data-fact=save]')).toContainText(shown(next.plan.landed - r.plan.landed))
  await box.getByRole('link', { name: 'Review Plan' }).click(); await expect(page).toHaveURL(new RegExp(`city=${body.destination_id}&quantity=80000`)); await expect(page.getByText('Best Choice')).toBeVisible(); await expect(page.getByText(shown(r.plan.landed)).first()).toBeVisible()
})
test('one main action at a time: find the plant while the order is written, review the plan once there is an answer', async ({ page }) => {
  await page.goto('/home'); const box = page.locator('[data-best]'), find = box.getByRole('button', { name: 'Find Best Plant' }), go = box.getByRole('link', { name: 'Review Plan' })
  await expect(go).toHaveClass(/solid/); await expect(find).not.toHaveClass(/solid/)
  await box.getByLabel('Quantity').fill('60000'); await expect(find).toHaveClass(/solid/); await expect(go).not.toHaveClass(/solid/)
  await find.click(); await expect(go).toHaveClass(/solid/); await expect(find).not.toHaveClass(/solid/); await expect(box.locator('.solid')).toHaveCount(1)
  const seen = await box.evaluate(e => [...e.querySelectorAll('[data-plant], [data-fact]')].map(x => (x as HTMLElement).dataset.fact ?? 'plant')); expect(seen.filter(x => x !== 'save')).toEqual(['plant', 'total', 'free', 'when', 'make', 'move', 'feasible']); if (seen.includes('save')) expect(seen[1]).toBe('save')
})
test('a plant chosen in the legend comes forward, the others step back, and a second press ends it', async ({ page }) => {
  await page.goto('/home'); const c = page.locator('[data-part=plants]'), key = c.locator('[data-legend]').nth(1), look = () => c.locator('.recharts-line-curve').evaluateAll(x => x.map(e => [e.getAttribute('stroke-width'), e.getAttribute('stroke-opacity')].join()))
  await expect(c.locator('.recharts-line-curve').first()).toBeVisible(); const even = await look(); expect(new Set(even).size).toBe(1); await key.click(); await expect(key).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(async () => (await look()).filter(x => x === '2.8,1').length).toBe(1); expect((await look()).filter(x => x === '1.7,0.45').length).toBe(even.length - 1); await expect(c.locator('.column.back')).toHaveCount(even.length - 1)
  await key.click(); await page.mouse.move(2, 2); await expect.poll(async () => new Set(await look()).size).toBe(1)
})
test('the sign of a warning follows the level the server gave it', async ({ page }) => {
  await page.goto('/home'); const a = page.locator('[data-part=attention]'); await a.getByRole('button', { name: 'View All Warnings' }).click()
  const ds = await page.evaluate(() => localStorage.getItem('gmi_dataset')), h = await (await page.request.get(`/api/simple/home?dataset_id=${ds}&lang=en`)).json(), of: Record<string, string> = { critical: 'critical', high: 'warning', warning: 'warning', good: 'good' }
  for (const x of [...h.attention, ...h.rest]) await expect(page.locator(`[data-alert="${x.key}"] [data-level]`)).toHaveAttribute('data-level', of[x.tone] ?? 'info')
})
test('approvals are opened from Home, never decided there', async ({ page }) => {
  await page.goto('/home'); const box = page.locator('[data-kpi=approvals]'); await expect(box).toBeVisible()
  await expect(page.getByRole('button', { name: /approve/i })).toHaveCount(0); await box.getByRole('link').click(); await expect(page).toHaveURL(/approvals/)
})
test('scrolling is smooth without a graphics chip', async ({ page, isMobile }) => {      // the test browser draws everything on the processor; blurred glass once made this 14 pictures a second
  test.skip(isMobile, 'measured on the desktop size'); await page.setViewportSize({ width: 1536, height: 864 })
  for (const p of ['/home', '/approvals', '/overview']) {
    await page.goto(p); await expect(page.locator('main .glass').first()).toBeVisible(); await page.waitForLoadState('networkidle').catch(() => undefined); await page.waitForTimeout(1500)
    const fps = await page.evaluate(() => new Promise<number>(done => { const t0 = performance.now(), end = document.documentElement.scrollHeight - innerHeight; let n = 0, y = 0; const f = (t: number) => { n++; y += 14; scrollTo(0, Math.abs(y % (2 * end) - end)); if (t - t0 < 2500) requestAnimationFrame(f); else done(1000 * n / (t - t0)) }; requestAnimationFrame(f) }))
    expect(fps, `${p}: pictures a second`).toBeGreaterThan(30)
  }
})
