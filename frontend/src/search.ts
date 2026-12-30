import { nameOf, PLACES } from './prefs'
import { fmt, shortPlant } from './lib'

/** Quick Search finds places in the app. It never answers questions about the data; that is what Ask is for. */
export type Cat = 'Best Match' | 'Pages & Tools' | 'Simulations' | 'Plants' | 'Orders' | 'Products' | 'Automations' | 'Reports' | 'Ask'
export type Hit = { id: string; label: string; note?: string; to: string; cat: Cat; words?: string }
export type Known = { pages: string[]; plants?: { id: number; name: string }[]; products?: { id: number; name: string }[]; cities?: { id: number; name: string }[]; automations?: { key: string; name: string }[]; orders?: { id: number; product: string; destination: string; quantity: number; status: string }[] }

/** Other words people use for a page. The name of the page itself always counts. */
const ALSO: Record<string, string> = {
  '/home': 'start overview summary savings dashboard main', '/ask': 'question chat assistant ai', '/choose': 'which plant should i select best plant recommendation recommend where to make produce decide', '/allocation': 'customer order new order landed cost split', '/schedule': 'calendar line shift gantt timetable machine plan week',
  '/what-if': 'simulation scenario disruption breakdown rush order freight rise strike', '/selection': 'suitability product ranking eligible approved plants', '/optimization': 'outage shutdown closed offline split mixed integer', '/maximise': 'company profit best split capacity whole network', '/investments': 'capex buy machine payback roi npv irr worth it',
  '/overview': 'kpi analytics charts production trends cost quality', '/problems': 'issues warnings alerts attention', '/rankings': 'comparison ranking score best worst plant versus', '/plants': 'plant analytics history over time months', '/products': 'soap hair product cost margin', '/root-cause': 'why downtime rejects reasons cause analysis breakdown stoppage',
  '/demand': 'stock inventory supplier forecast sales run out reorder safety', '/manpower': 'people wages salary labour overtime staff contractor payroll workforce', '/sustainability': 'energy electricity power water waste co2 carbon emissions renewable environment', '/profit': 'contribution margin money lost leakage savings opportunity financial',
  '/approvals': 'approve reject waiting decisions proposals queue sign off', '/decisions': 'approved actions progress owner results', '/investigations': 'follow up followups open issues tasks', '/automations': 'checks run all monitoring jobs schedule bot', '/evidence': 'verified savings proof finance past orders replay realised',
  '/setup': 'lines shifts materials people recipes rules company set-up configuration', '/data': 'upload import csv excel file records', '/master': 'plants products list capability add plant', '/logistics': 'freight truck transport price selling rate route', '/backtest': 'accuracy test past advice correct', '/robustness': 'sensitivity stability weights', '/guide': 'help glossary manual words tutorial', '/settings': 'users roles access password backup weights severity alerts', '/add': 'add data upload', '/my-plants': 'plants health status traffic light',
}
/** Places inside a page that deserve a name of their own. */
const INSIDE: [string, string, string, Cat][] = [
  ['Delayed Orders', '/root-cause?tab=Late orders', 'late orders delay delivery overdue on time', 'Pages & Tools'], ['Saved Orders', '/allocation?tab=saved', 'order list approved proposed orders at risk', 'Pages & Tools'], ['Machine Downtime Causes', '/root-cause?tab=Downtime', 'downtime stops breakdown machine', 'Pages & Tools'], ['Reject Causes', '/root-cause?tab=Rejects', 'rejects quality defects scrap', 'Pages & Tools'],
  ['Energy Cost Analysis', '/sustainability', 'energy cost electricity power bill', 'Pages & Tools'], ['Water & Waste', '/sustainability', 'water waste', 'Pages & Tools'], ['Schedule Conflicts', '/schedule?tab=problems', 'conflict no longer fits order', 'Pages & Tools'], ['Material Stock & Reservations', '/schedule?tab=materials', 'material raw reserve', 'Pages & Tools'],
  ['Verified Savings', '/evidence?tab=savings', 'realised savings finance verified', 'Pages & Tools'], ['Lines and Shifts', '/setup?list=shifts', 'shift line working time', 'Pages & Tools'], ['Automation Activity', '/automations?tab=activity', 'latest runs history log results', 'Automations'], ['Automation Settings', '/automations?tab=all', 'schedule automation switch on off', 'Automations'],
]
const STOP = new Set('a an the of for to in on at is are was were be do does did i we my our me show open find go please want need see get what which how where when should can could would there it this that with and or by from'.split(' '))
export const norm = (s: string) => s.toLowerCase().normalize('NFKD').replace(/[’']/g, '').replace(/[^\p{L}\p{N}%₂]+/gu, ' ').trim()
const stem = (w: string) => w.length > 4 ? w.replace(/(ies)$/, 'y').replace(/([^s])s$/, '$1') : w
const toks = (s: string) => norm(s).split(' ').filter(Boolean).map(stem)

/** One letter wrong, missing, added or swapped. Only for words long enough that this is a slip and not another word. */
export function near(a: string, b: string): boolean {
  if (a === b) return true; if (a.length < 5 || Math.abs(a.length - b.length) > 1) return false
  let i = 0; while (i < a.length && a[i] === b[i]) i++
  let x = a.length - 1, y = b.length - 1; while (x >= i && y >= i && a[x] === b[y]) { x--; y-- }
  return (x - i <= 0 && y - i <= 0) || (x - i === 1 && y - i === 1 && a[i] === b[y] && a[x] === b[i])
}
const has = (q: string[], name: string) => { const n = toks(name); return n.length > 0 && n.every(w => q.some(x => near(x, w))) }
/** The thing with this name that the words mention. The longest name wins, so that "Kanpur Dehat" is not taken for "Kanpur". */
const mentioned = <T extends { name: string }>(q: string[], xs: T[] = [], names = (x: T) => [x.name]) => xs.flatMap(x => names(x).filter(n => has(q, n)).map(n => ({ x, l: n.length }))).sort((a, b) => b.l - a.l)[0]?.x

/** A sentence that describes a job, turned into the page that does it, with what the sentence already says filled in. */
export function intent(text: string, k: Known): Hit | null {
  const s = norm(text), q = toks(text), may = (p: string) => k.pages.includes(p), re = (r: RegExp) => r.test(s)
  const plant = mentioned(q, k.plants, p => [shortPlant(p.name)]), product = mentioned(q, k.products, p => [p.name, ...p.name.split(' ').filter(w => w.length > 4 && !/godrej|original/i.test(w))]), city = mentioned(q, k.cities), name = plant && shortPlant(plant.name)
  const num = Number((/(\d[\d,]*)(?!\s*%)\s*(lakh|k\b)?/i.exec(text.replace(/\d+\s*%/g, '')) ?? []).slice(1, 3).reduce((a, b, i) => i ? a * (/lakh/i.test(b ?? '') ? 1e5 : /k/i.test(b ?? '') ? 1e3 : 1) : Number((b ?? '').replace(/,/g, '')), 0 as any)) || 0, pc = Number(/(\d+)\s*(%|percent)/i.exec(text)?.[1]) || 0
  const stops = re(/\b(stop\w*|shut\w*|clos(e|es|ed|ing)|down|offline|breaks?|broken|fail\w*|fire|flood|strike|not work\w*|cannot work|outage)\b/)
  if (may('/what-if') && plant && stops) return { id: 'i-stop', label: `Plant Shutdown Simulation: ${name}`, note: 'What-If Simulation with this plant selected', to: `/what-if?type=plant&plant=${plant.id}`, cat: 'Best Match' }
  if (may('/what-if') && plant && (pc || re(/\b(slow\w*|less|lose|loses|half)\b/)) && re(/\b(output|speed|capacity|slow\w*|less|half|lose|loses)\b/)) return { id: 'i-slow', label: `What-If Simulation: Less Output at ${name}`, note: pc ? `${pc}% less, already filled in` : 'Enter how much is lost', to: `/what-if?type=speed&plant=${plant.id}${pc || re(/half/) ? `&percent=${pc || 50}` : ''}`, cat: 'Best Match' }
  if (may('/what-if') && re(/^what if|\bif\b.*\b(late|delay\w*|rise\w*|increase\w*|rush|urgent)\b|\bsimulat/) || (may('/what-if') && stops && re(/\bif\b/))) {
    const type = re(/freight|transport|diesel|fuel/) ? 'freight' : re(/demand/) ? 'demand' : re(/rush|urgent/) ? 'rush_order' : re(/material/) ? 'material_late' : re(/people|worker|staff|absent/) ? 'people' : ''
    return { id: 'i-if', label: 'What-If Simulation', note: 'Test a problem on a copy of your open orders', to: `/what-if${type ? `?type=${type}${plant ? `&plant=${plant.id}` : ''}${pc ? `&percent=${pc}` : ''}` : ''}`, cat: 'Best Match' }
  }
  const choose = re(/\b(which|what|best|right|where)\b.*\b(plant|factory|make|produce|manufacture|select|choose)\b/) || re(/\b(make|produce|manufacture)\b.*\b\d/)
  if (may('/choose') && ((choose && !re(/\b(highest|lowest|most|least|worst|profit\w*|reject\w*|late|cost)\b/)) || (product && city))) {
    const p = new URLSearchParams(); if (product) p.set('product', String(product.id)); if (city) p.set('city', String(city.id)); if (num >= 100) p.set('quantity', String(num))
    return { id: 'i-best', label: 'Find the Best Plant for an Order', note: [product?.name, num >= 100 && `${fmt(num)} units`, city && `to ${city.name}`].filter(Boolean).join(', ') || 'Plant recommendation', to: `/choose${p.size ? `?${p}` : ''}`, cat: 'Best Match' }
  }
  if (may('/problems') && plant) {
    const area = re(/late|deliver|on time|delay/) ? 'delivery' : re(/reject|quality|defect|scrap/) ? 'quality' : re(/machine|downtime|breakdown/) ? 'machines' : re(/cost|expens/) ? 'cost' : re(/output|target|production/) ? 'output' : ''
    if (area) return { id: 'i-area', label: `${name}: ${{ delivery: 'Late Deliveries', quality: 'Quality', machines: 'Machine Downtime', cost: 'Operating Cost', output: 'Output Against Plan' }[area]}`, note: 'Figures and reasons for this plant', to: `/problems/${plant.id}/${area}`, cat: 'Best Match' }
  }
  return null
}

/** Everything that can be opened, made from the real routes and from what the server has on file. */
export function index(k: Known): Hit[] {
  const may = (to: string) => ['/guide', '/settings'].includes(to) || k.pages.includes('/' + to.slice(1).split(/[/?]/)[0]), out: Hit[] = []
  const add = (h: Hit) => { if (may(h.to)) out.push(h) }
  add({ id: '/home', label: 'Home', to: '/home', cat: 'Pages & Tools', words: ALSO['/home'] }); add({ id: '/ask', label: 'Ask a Question', to: '/ask', cat: 'Pages & Tools', words: ALSO['/ask'] })
  PLACES.forEach(([to, , , hi]) => add({ id: to, label: nameOf(to), to, cat: ['/what-if', '/optimization', '/maximise', '/investments'].includes(to) ? 'Simulations' : 'Pages & Tools', words: `${ALSO[to] ?? ''} ${hi}` }))
  add({ id: '/my-plants', label: 'Plants', to: '/my-plants', cat: 'Pages & Tools', words: ALSO['/my-plants'] })
  INSIDE.forEach(([label, to, words, cat]) => add({ id: label, label, to, cat, words }))
  k.plants?.forEach(p => { add({ id: `plant${p.id}`, label: p.name, note: 'Plant details', to: `/my-plants/${p.id}`, cat: 'Plants', words: 'plant factory' }); add({ id: `shut${p.id}`, label: `Plant Shutdown Simulation: ${shortPlant(p.name)}`, to: `/what-if?type=plant&plant=${p.id}`, cat: 'Simulations', words: 'what if stops working closed outage' }) })
  k.products?.forEach(p => add({ id: `product${p.id}`, label: p.name, note: 'Find the best plant for it', to: `/choose?product=${p.id}`, cat: 'Products', words: 'product' }))
  k.automations?.forEach(a => add({ id: `auto${a.key}`, label: a.name, note: /^executive_/.test(a.key) ? 'Management report' : 'Automation', to: `/automations/${a.key}`, cat: /^executive_/.test(a.key) ? 'Reports' : 'Automations', words: /^executive_/.test(a.key) ? 'report briefing summary management' : 'automation check' }))
  k.orders?.forEach(o => add({ id: `order${o.id}`, label: `Order ${o.id}: ${o.product} to ${o.destination}`, note: `${fmt(o.quantity)} units, ${o.status === 'proposed' ? 'waiting for approval' : o.status}`, to: o.status === 'proposed' && k.pages.includes('/approvals') ? `/approvals?focus=order${o.id}` : '/allocation?tab=saved', cat: 'Orders', words: 'order' }))
  return out
}

/** Points for one entry: every word asked for has to be found, in the name first and then among the other words. */
function points(q: string[], phrase: string, h: Hit): number {
  const name = norm(h.label), n = toks(h.label), w = toks(`${h.words ?? ''} ${h.note ?? ''}`); let sum = name === phrase ? 60 : name.startsWith(phrase) ? 20 : phrase.length > 2 && name.includes(phrase) ? 18 : phrase.length > 2 && ` ${norm(h.words ?? '')} `.includes(` ${phrase} `) ? 14 : 0, miss = 0
  for (const x of q) { const v = n.includes(x) ? 12 : n.some(y => y.startsWith(x)) ? 9 : w.includes(x) ? 7 : x.length > 2 && w.some(y => y.startsWith(x)) ? 5 : n.some(y => near(x, y)) ? 6 : w.some(y => near(x, y)) ? 4 : 0; if (!v) miss++; sum += v }
  return miss > (q.length > 2 ? q.length / 2.5 : 0) ? 0 : sum - miss * 6 - n.length * .4 + (h.id[0] === '/' ? 5 : 0)      // a whole page before a part of one
}
const ORDER: Cat[] = ['Best Match', 'Pages & Tools', 'Simulations', 'Plants', 'Orders', 'Products', 'Automations', 'Reports', 'Ask']
/** The best places for what was typed, in groups. A question can always be handed over to Ask. */
export function search(text: string, k: Known, all = index(k), most = 9): Hit[] {
  const phrase = norm(text); if (!phrase) return []
  const q0 = toks(text), q1 = q0.filter(w => !STOP.has(w)), q = q1.length ? q1 : q0, first = intent(text, k)
  const hits = all.map(h => ({ h, p: points(q, phrase, h) })).filter(x => x.p > 0).sort((a, b) => b.p - a.p).filter((x, i, l) => l.findIndex(y => y.h.to === x.h.to) === i && x.h.to !== first?.to && x.p > l[0].p * .3).slice(0, most)
  const out: Hit[] = first ? [first, ...hits.map(x => x.h)] : hits.length ? [{ ...hits[0].h, cat: 'Best Match' as Cat }, ...hits.slice(1).map(x => x.h)] : []
  out.sort((a, b) => ORDER.indexOf(a.cat) - ORDER.indexOf(b.cat))
  if (k.pages.includes('/ask') && phrase.length > 2) out.push({ id: 'ask', label: `Ask: “${text.trim()}”`, note: 'Get an answer from your data', to: `/ask?q=${encodeURIComponent(text.trim())}`, cat: 'Ask' })
  return out
}
/** Shown before anything is typed. */
export const START = ['/choose', '/what-if', '/rankings', 'Delayed Orders', '/approvals', '/schedule']
