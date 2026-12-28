import AxeBuilder from '@axe-core/playwright'
import { expect, network, test } from './base'

const PAGES = ['/schedule', '/schedule?tab=problems', '/schedule?tab=materials', '/setup', '/setup?list=shifts', '/setup?tab=rules', '/setup?tab=history', '/evidence', '/evidence?tab=savings', '/what-if', '/home', '/choose', '/my-plants', '/my-plants/1', '/problems', '/problems/1/delivery', '/approvals', '/ask', '/add', '/more', '/automations', '/automations?tab=all', '/rankings?details', '/overview', '/plants', '/products?details', '/root-cause?details', '/demand?details', '/profit?details', '/manpower?details', '/sustainability', '/allocation', '/selection', '/optimization', '/maximise', '/investments', '/decisions', '/investigations', '/data', '/master', '/logistics', '/backtest', '/robustness', '/settings', '/guide']

for (const view of ['simple', 'full']) test(`every page opens, fits the screen and passes the automatic accessibility rules (${view} view)`, async ({ page, request }) => {
  test.setTimeout(300_000)
  const n = await network(request); await page.addInitScript(([id, v]) => { localStorage.setItem('gmi_dataset', String(id)); localStorage.setItem('gmi_view', JSON.stringify({ view: v })) }, [n.ds, view] as const)
  const found: string[] = []
  for (const p of PAGES) {
    await page.goto(p); await page.waitForLoadState('networkidle').catch(() => undefined); await page.waitForTimeout(350)
    if (await page.getByText('This page could not be shown').count()) found.push(`${p}: broken`)
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) found.push(`${p}: wider than the screen`)
    if (!await page.locator('main h1, main h2').count()) found.push(`${p}: no heading`)
    const r = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze()
    for (const v of r.violations) found.push(`${p}: ${v.id} ${v.nodes[0].html.slice(0, 120)}`)
  }
  expect(found).toEqual([])
})
