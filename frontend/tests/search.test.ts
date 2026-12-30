import { describe, expect, it } from 'vitest'
import { index, intent, near, search, Known } from '../src/search'
import { PLACES } from '../src/prefs'

const k: Known = {
  pages: ['/home', '/ask', '/my-plants', ...PLACES.map(p => p[0])], plants: [{ id: 1, name: 'Chengalpattu Plant' }, { id: 2, name: 'Malanpur Plant' }, { id: 3, name: 'Baddi (Katha) Plant' }],
  products: [{ id: 1, name: 'Cinthol Original' }, { id: 2, name: 'Godrej No.1 Sandal' }], cities: [{ id: 2, name: 'Delhi' }, { id: 6, name: 'Hyderabad' }], automations: [{ key: 'rc_orders', name: 'Late Order Causes' }, { key: 'executive_daily', name: 'Daily Management Report' }, { key: 'stock_watch', name: 'Demand and Stock Monitoring' }],
  orders: [{ id: 123, product: 'Cinthol Original', destination: 'Chennai', quantity: 50000, status: 'proposed' }],
}
const first = (q: string, x = k) => search(q, x)[0]?.to
describe('Quick Search', () => {
  it.each([['What if', '/what-if'], ['What if Malanpur stops working?', '/what-if?type=plant&plant=2'], ['Compare plants', '/rankings'], ['Which plant should I select?', '/choose'], ['Late orders', '/root-cause?tab=Late orders'], ['Energy cost', '/sustainability'], ['Pending approvals', '/approvals'], ['Production schedule', '/schedule']])('the examples of the brief: %s', (q, to) => expect(first(q)).toBe(to))
  it.each([['malanpur is closed', '/what-if?type=plant&plant=2'], ['40% less output at Chengalpattu', '/what-if?type=speed&plant=1&percent=40'], ['malnapur', '/my-plants/2'], ['baddi late deliveries', '/problems/3/delivery'], ['where to make 50,000 Cinthol for Delhi', '/choose?product=1&city=2&quantity=50000'], ['upload excel', '/data'], ['overtime', '/manpower'], ['aproval', '/approvals'], ['daily report', '/automations/executive_daily'], ['order 123', '/approvals?focus=order123'], ['simulation', '/what-if'], ['inventory', '/demand'], ['help', '/guide'], ['schedule', '/schedule'], ['orders', '/allocation']])('how people ask: %s', (q, to) => expect(first(q)).toBe(to))
  it('finds nothing a person may not open', () => { const x = { ...k, pages: ['/home', '/schedule'] }; expect(index(x).every(h => ['/home', '/schedule', '/guide', '/settings'].some(p => h.to.startsWith(p)))).toBe(true); expect(search('what if malanpur stops', x).some(h => h.to.startsWith('/what-if'))).toBe(false); expect(search('salary', x)).toEqual([]) })
  it('hands questions about the data over to Ask', () => { const r = search('Which plant has the highest reject rate?', k); expect(r[r.length - 1].to).toMatch(/^\/ask\?q=Which/); expect(intent('Which plant has the highest reject rate?', k)).toBeNull() })
  it('every entry opens a page that exists', () => { for (const h of index(k)) expect(k.pages, h.to).toContain('/' + h.to.slice(1).split(/[/?]/)[0]) })
  it('forgives one slip, and only in longer words', () => { expect(near('malnapur', 'malanpur')).toBe(true); expect(near('energi', 'energy')).toBe(true); expect(near('cost', 'lost')).toBe(false); expect(near('plant', 'plane')).toBe(true); expect(near('approval', 'arrival')).toBe(false) })
})
