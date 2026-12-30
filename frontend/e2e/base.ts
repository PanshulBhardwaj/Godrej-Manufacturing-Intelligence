import { APIRequestContext, expect, test as base } from '@playwright/test'

/** Every test fails on a script error in the page. */
export const test = base.extend<{ errors: string[]; knows: void }>({
  errors: [async ({ page }, use) => { const errors: string[] = []; page.on('pageerror', e => errors.push(e.message)); await use(errors); expect(errors).toEqual([]) }, { auto: true }],
  // The person of these tests has seen the first tour. tour.spec.ts is about somebody who has not.
  knows: [async ({ request }, use) => { await request.put('/api/me/tour', { data: { status: 'completed' } }); await use() }, { auto: true }],
})
export { expect }

/** Days from today in India, as the app counts them: GitHub's computers keep UTC, where it is still yesterday for part of the day. */
export const iso = (days: number) => new Date(Date.now() + 5.5 * 3_600_000 + days * 86_400_000).toISOString().slice(0, 10)
export async function network(api: APIRequestContext) {
  const ds = (await (await api.get('/api/datasets')).json()).find((d: any) => /Five-plant/.test(d.name)), products = await (await api.get('/api/master/products')).json(), cities = (await (await api.get('/api/allocation/options')).json()).destinations
  return { ds: ds.id as number, product: (n: string) => products.find((p: any) => p.name.includes(n)).id as number, city: (n: string) => cities.find((c: any) => c.name === n).id as number }
}
let next = 40_000
/** A proposal of its own for each test, through the same address the screen uses. */
export async function proposal(api: APIRequestContext, over: Record<string, unknown> = {}) {
  const n = await network(api), body = { dataset_id: n.ds, product_id: n.product('Cinthol'), destination_id: n.city('Mumbai'), quantity: next += 100, start_date: iso(1), due_date: iso(60), ...over }, r = await api.post('/api/orders', { data: body })
  expect(r.status()).toBe(201)
  return { ...(await r.json()), body }
}
