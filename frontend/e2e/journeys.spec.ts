import { expect, iso, network, proposal, test } from './base'

test.beforeEach(async ({ page, request }) => { const n = await network(request); await page.addInitScript(id => localStorage.setItem('gmi_dataset', String(id)), n.ds) })

test('plan an order, save it, be warned about a copy, and save a separate one', async ({ page }) => {
  await page.goto('/choose')
  await page.getByRole('button', { name: 'Cinthol Original' }).click(); await page.getByLabel('Another number').fill('31700'); await page.getByRole('button', { name: 'Chennai' }).click()
  await expect(page.getByText('Best choice')).toBeVisible(); await expect(page.locator('[data-age]').first()).toContainText(/Records \d+ Days Old/)
  await page.getByText('What was checked, and what was not').click(); await expect(page.locator('[data-checks]')).toContainText('Raw material availability has not been verified.')
  await page.getByRole('button', { name: 'Save as a proposal' }).click(); await expect(page.getByText('no capacity is reserved yet')).toBeVisible()
  await page.getByRole('button', { name: 'Delhi' }).click(); await page.getByRole('button', { name: 'Chennai' }).click()
  await page.getByRole('button', { name: 'Save as a proposal' }).click(); await expect(page.locator('[data-duplicate]')).toBeVisible()
  await page.getByLabel('Customer or reference of the separate order').fill('Customer B'); await page.getByRole('button', { name: 'Save as a separate order' }).click(); await expect(page.getByText('no capacity is reserved yet')).toBeVisible()
})

test('review and approve: says what it does, and books once', async ({ page, request }) => {
  const o = await proposal(request)
  await page.goto(`/approvals?focus=order${o.id}`)
  const card = page.locator('.ring-2')
  await expect(card.locator('[data-age]')).toContainText(/Records \d+ Days Old/)
  await card.getByRole('button', { name: 'Review and approve' }).click(); await expect(card.getByText('It does not start production')).toBeVisible()
  await card.getByRole('button', { name: 'Approve Plan', exact: true }).dblclick()
  await expect(page.getByText(`Order ${o.id} approved.`)).toBeVisible()
  expect((await (await request.get(`/api/orders/${o.id}`)).json()).status).toBe('approved')
  const again = await request.post(`/api/orders/${o.id}/approve`); expect(again.status()).toBe(409); expect((await again.json()).error.code).toBe('already_approved')
})

test('a plan that changed is shown beside the old one and is not approved', async ({ page, request }) => {
  const big = { quantity: 300_000 }, a = await proposal(request, big), b = await proposal(request, big)
  await page.goto(`/approvals?focus=order${b.id}`)
  const card = page.locator('.ring-2'); await expect(card).toBeVisible()
  expect((await request.post(`/api/orders/${a.id}/approve`)).status()).toBe(200)
  await card.getByRole('button', { name: 'Review and approve' }).click(); await card.getByRole('button', { name: 'Approve Plan', exact: true }).click()
  await expect(card.locator('[data-changes]')).toContainText('Production ready'); await expect(card.getByText('nothing was approved')).toBeVisible()
  expect((await (await request.get(`/api/orders/${b.id}`)).json()).status).toBe('proposed')
  await card.getByRole('button', { name: 'Review and approve' }).click(); await card.getByRole('button', { name: 'Approve Plan', exact: true }).click()
  await expect(page.getByText(`Order ${b.id} approved.`)).toBeVisible()
})

test('reject a plan with a reason, or cancel and nothing happens', async ({ page, request }) => {
  const o = await proposal(request); await page.goto(`/approvals?focus=order${o.id}`)
  const card = page.locator('.ring-2')
  await card.getByRole('button', { name: 'Review and approve' }).click(); await card.getByRole('button', { name: 'Cancel' }).click()
  await card.getByRole('button', { name: 'Reject plan' }).click(); await expect(card.getByRole('button', { name: 'Reject plan' })).toBeDisabled()
  await card.getByLabel('Reason').fill('Customer withdrew'); await card.getByRole('button', { name: 'Reject plan' }).click()
  await expect(page.getByText('Rejected:')).toBeVisible(); expect((await (await request.get(`/api/orders/${o.id}`)).json()).status).toBe('rejected')
})

test('an order that cannot be made in time says what is possible', async ({ page, request }) => {
  const n = await network(request)
  await page.goto(`/choose?product=${n.product('Cinthol')}&city=${n.city('Delhi')}`); await page.getByLabel('Another number').fill('90000000')
  await expect(page.getByText('It cannot be ready in time')).toBeVisible(); await expect(page.getByText(/At most .* units can arrive/)).toBeVisible(); await expect(page.getByRole('button', { name: 'Save as a proposal' })).toHaveCount(0)
})

test('ask a question and get an answer from the records', async ({ page }) => {
  await page.goto('/home'); await page.locator('[data-ask]').click(); await page.getByPlaceholder('Type a question').fill('Which plant has the most rejects?'); await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/ask/); await expect(page.getByText(/Guwahati|Chengalpattu|Baddi|Malanpur|Pondicherry/).first()).toBeVisible({ timeout: 30_000 })
})

test('shortcuts are chosen once and kept', async ({ page }) => {
  await page.goto('/home'); await page.getByRole('button', { name: 'All tools' }).click(); await page.getByRole('button', { name: 'Edit shortcuts' }).click(); await page.getByRole('button', { name: 'Remove from Home: Automations' }).click(); await page.getByRole('button', { name: 'Pin to Home: Workforce' }).click()
  await page.reload(); await expect(page.locator('[data-app]')).toHaveCount(6); await expect(page.locator('[data-app="/manpower"]')).toBeVisible(); await expect(page.locator('[data-app="/automations"]')).toHaveCount(0)
})

test('the automations run with one button and show the result', async ({ page }) => {
  await page.goto('/automations'); await page.getByRole('button', { name: /check|run/i }).first().click()
  await expect(page.getByText(/View|See the report|details/i).first()).toBeVisible({ timeout: 60_000 })
  await page.goto('/home'); await expect(page.locator('[data-part=automation]').getByRole('listitem').first()).toBeVisible({ timeout: 60_000 })
})

test('a closed day in the calendar lowers the capacity', async ({ page, request }) => {
  const n = await network(request), free = async () => (await (await request.post('/api/allocation/evaluate', { data: { dataset_id: n.ds, product_id: n.product('Cinthol'), destination_id: n.city('Delhi'), quantity: 1000, start_date: iso(1), due_date: iso(30) } })).json()).options.reduce((s: number, o: any) => s + o.available_units, 0)
  const before = await free(); let d = iso(8); if (new Date(d + 'T00:00:00').getDay() === 0) d = iso(9)
  await page.goto('/settings'); await page.getByLabel('Closed day').fill(d); await page.getByRole('button', { name: 'Add closed day' }).click(); await expect(page.getByText('Calendar saved')).toBeVisible()
  expect(await free()).toBeLessThan(before)
  await page.getByRole('button', { name: /^Remove / }).click(); await expect(page.getByText('No closed days are entered.')).toBeVisible(); expect(await free()).toBe(before)
})

test('both menus use the same names', async ({ page }) => {
  await page.goto('/more'); await expect(page.getByRole('heading', { name: 'Data & Configuration' })).toBeVisible(); const names = await page.locator('main section ul a').allInnerTexts()
  await page.evaluate(() => localStorage.setItem('gmi_view', '{"view":"full"}')); await page.goto('/overview')
  for (const s of ['Planning & Decisions', 'Performance & Analytics', 'Data & Configuration']) { await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: s }).click(); for (const l of await page.locator(`[aria-label="${s} pages"] a`).allInnerTexts()) expect(names).toContain(l) }
})

test('search the tools and find the page', async ({ page }) => {
  await page.goto('/more'); await page.getByPlaceholder('Search the tools').fill('freight'); await expect(page.locator('main section ul a')).toHaveCount(1); await page.getByRole('link', { name: 'Pricing & Freight' }).click(); await expect(page.getByRole('heading', { name: 'Pricing & Freight' })).toBeVisible()
})

test('Hindi, large letters and the keyboard work', async ({ page }) => {
  await page.goto('/home'); await page.getByRole('button', { name: 'Display' }).click(); await page.getByRole('button', { name: 'हिंदी' }).click(); await expect(page.getByRole('link', { name: 'होम' }).first()).toBeVisible()
  await page.keyboard.press('Escape'); await page.goto('/more'); await expect(page.locator('main section ul a').first()).toBeVisible(); await page.keyboard.press('Tab'); expect(await page.evaluate(() => document.activeElement?.tagName)).toMatch(/A|BUTTON|INPUT/)
})
