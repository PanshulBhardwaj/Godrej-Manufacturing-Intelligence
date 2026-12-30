import { expect, iso, network, proposal, test } from './base'

test.describe.configure({ mode: 'serial' })
test.beforeEach(async ({ page, request }) => { const n = await network(request); await page.addInitScript(id => localStorage.setItem('gmi_dataset', String(id)), n.ds) })
test.afterAll(async ({ request }) => { const n = await network(request); await request.delete(`/api/setup-example?dataset_id=${n.ds}`) })

test('without set-up the schedule says what is missing, and the example fills it', async ({ page }) => {
  await page.goto('/schedule'); await expect(page.getByText('No lines and shifts are set up yet')).toBeVisible()
  await page.goto('/setup'); await page.getByRole('button', { name: 'Load an example set-up' }).click(); await expect(page.getByRole('button', { name: 'Remove the example set-up' })).toBeVisible()
  await page.goto('/schedule'); await expect(page.getByText('Example set-up').first()).toBeVisible()
})

test('add a line and a shift by hand, with a mistake first', async ({ page }) => {
  await page.goto('/setup?list=lines'); await page.getByRole('button', { name: 'Add', exact: true }).click()
  const box = page.getByRole('dialog'); await box.getByRole('button', { name: 'Add' }).click(); await expect(box.getByText('This field is required.').first()).toBeVisible()
  await box.getByLabel('Plant (required)').selectOption({ index: 1 }); await box.getByLabel('Line code (required)').fill('E2E'); await box.getByLabel('Line name (required)').fill('Test line'); await box.getByRole('button', { name: 'Add' }).click()
  await expect(page.getByRole('cell', { name: 'Test line' })).toBeVisible()
  await page.goto('/setup?tab=history'); await expect(page.getByRole('cell', { name: 'Production lines' }).first()).toBeVisible()
})

test('import a file: errors are shown by row and nothing is saved, then the right file is saved', async ({ page }) => {
  await page.goto('/setup?list=materials'); await page.getByRole('button', { name: 'Import a file' }).click()
  const box = page.getByRole('dialog'), file = (s: string) => ({ name: 'materials.csv', mimeType: 'text/csv', buffer: Buffer.from('Material code,Material name,Unit\n' + s) })
  await box.getByLabel('File to import').setInputFiles(file('E2E-1,Test oil,bucket\n')); await expect(box.getByText('is not a known unit')).toBeVisible(); await expect(box.getByRole('button', { name: /^Import \d/ })).toHaveCount(0)
  await box.getByLabel('File to import').setInputFiles(file('E2E-1,Test oil,kg\n')); await box.getByRole('button', { name: 'Import 1 rows' }).click(); await expect(box.getByText('Imported: 1 new')).toBeVisible()
  await page.keyboard.press('Escape'); await expect(page.getByRole('cell', { name: 'Test oil' })).toBeVisible()
})

test('approve an order, find it on its line, and see a stop break it', async ({ page, request }) => {
  const o = await proposal(request, { quantity: 90_000 })
  await page.goto(`/approvals?focus=order${o.id}`); const card = page.locator('.ring-2')
  await expect(card.locator('[data-feasible]')).toContainText('verified'); await card.getByText('Why, and what could go wrong').click(); await expect(card.getByText('What approval sets aside')).toBeVisible(); await expect(card.getByText('line hours on')).toBeVisible()
  await card.getByRole('button', { name: 'Review and approve' }).click(); await card.getByRole('button', { name: 'Approve Plan', exact: true }).click(); await expect(page.getByText(`Order ${o.id} approved.`)).toBeVisible()
  const slot = (await (await request.get(`/api/orders/${o.id}`)).json()).result.plan.rows[0].schedule.find((s: any) => s.kind === 'make')
  await page.goto(`/schedule?start=${slot.start.slice(0, 10)}&days=1`); await page.getByRole('button', { name: new RegExp(`^Order ${o.id},`) }).first().click(); await expect(page.getByRole('dialog').getByText('Goes to')).toBeVisible()
  expect((await request.post('/api/setup/stops', { data: { line_id: slot.line_id, starts_at: slot.start.slice(0, 16), ends_at: slot.end.slice(0, 16) } })).status()).toBe(201)
  await page.goto('/schedule?tab=problems'); await expect(page.getByText(`Order ${o.id} (`)).toBeVisible()
  await page.goto('/home'); await expect(page.getByText('An approved order no longer fits the schedule').first()).toBeVisible()
})

test('compare two situations and send one for approval', async ({ page, request }) => {
  const n = await network(request)
  await page.goto('/what-if'); await page.getByRole('button', { name: 'Show what happens' }).click(); await expect(page.getByRole('alert')).toContainText('Please fill in')
  await page.getByLabel('What happens').selectOption('rush_order'); await page.getByLabel('Product').selectOption(String(n.product('Cinthol'))); await page.getByLabel('City').selectOption(String(n.city('Delhi'))); await page.getByRole('textbox', { name: 'Units' }).fill('30000'); await page.getByLabel('Needed by').fill(iso(30))
  await page.getByRole('button', { name: 'Add another to compare' }).click(); await page.getByRole('textbox', { name: 'Units' }).nth(1).fill('60000'); await page.getByRole('button', { name: 'Compare', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Side by side' })).toBeVisible({ timeout: 40_000 }); await page.getByRole('button', { name: 'Send this plan for approval' }).click(); await expect(page.getByText('Sent to')).toBeVisible()
})

test('replay example orders, and the result is called a comparison on paper', async ({ page }) => {
  test.setTimeout(120_000)
  await page.goto('/evidence'); await page.getByRole('button', { name: 'Load 60 example orders' }).click(); await page.getByRole('button', { name: /^Compare \d+ past orders/i }).click()
  await expect(page.getByRole('heading', { name: 'Order by order' })).toBeVisible({ timeout: 90_000 }); await expect(page.getByText('On paper, not saved')).toBeVisible(); await expect(page.getByText('SIMULATED DATA.')).toBeVisible()
  const [d] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Export' }).click()]); expect(d.suggestedFilename()).toBe('past-orders-compared.csv')
})

test('a finished saving counts as verified only after finance has checked it, also when it is a loss', async ({ page, request }) => {
  const n = await network(request), d = (await (await request.get(`/api/approvals?dataset_id=${n.ds}`)).json()).items.find((x: any) => x.type === 'decision')
  test.skip(!d, 'no proposal yet')
  for (const s of [{ status: 'approved' }, { status: 'completed', actual_saving: 5000 }]) expect((await request.post(`/api/decisions/${d.id}/move`, { data: s })).status()).toBe(200)
  await page.goto('/evidence?tab=savings'); await expect(page.getByText('Finance has not checked a result')).toBeVisible()
  await page.getByRole('button', { name: 'Check', exact: true }).first().click(); const box = page.getByRole('dialog')
  await box.getByLabel('Cost without the change (₹)').fill('10,000'); await box.getByLabel('Real cost (₹)').fill('9000'); await box.getByLabel('Cost of making the change (₹)').fill('3000'); await box.getByLabel('Period from').fill(iso(-40)); await box.getByLabel('Evidence').fill('Ledger of December, page 4')
  await expect(box.getByText('after the cost of the change −₹2,000')).toBeVisible(); await box.getByRole('button', { name: 'Confirm as verified' }).click(); await expect(page.getByText('1 with a loss')).toBeVisible()
})

test('rules: a company can refuse plans that are not fully checked', async ({ page, request }) => {
  await page.goto('/setup?tab=rules'); await page.getByLabel('Only verified plans').check(); await page.getByRole('button', { name: 'Save' }).click(); await expect(page.getByText('Saved.')).toBeVisible()
  const o = await proposal(request); const r = await request.post(`/api/orders/${o.id}/approve`); expect(r.status()).toBe(409); expect((await r.json()).error.code).toBe('not_sure_enough')
  expect((await request.put('/api/setup-rules', { data: { minimum: 'partial' } })).status()).toBe(200)
})
