import { FormEvent, ReactNode, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowRight, Bot, Building2, ChevronRight, Clock, Coins, Factory, Hand, LayoutGrid, Leaf, MapPin, PackageSearch, PowerOff, Search, SearchCheck, ShieldCheck, ShoppingCart, Trophy, Truck, UploadCloud, Users, Wrench } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { Listen } from '../components/simple'
import { ErrorBox, Input, Spinner } from '../components/ui'
import { dayIn, useWords, Word } from '../prefs'
import { addDays, api, inr, shortPlant, useFetch } from '../lib'

const AMOUNT = 50000, CITY = 'gmi_city'
const kept = () => { try { return Number(localStorage.getItem(CITY)) || null } catch { return null } }

/** One colour per service, so it is recognised again without reading. */
const HUE = { violet: '#a994ff,#6d4aff', blue: '#7cc4ff,#2f7bff', green: '#6fe3a5,#17a568', amber: '#ffd27a,#f09a1a', rose: '#ff9fb8,#ef4d7c', teal: '#7ce9e2,#12a3a8', slate: '#b9bdd3,#6f748f' }
type Hue = keyof typeof HUE
const Icon = ({ I, hue }: { I: any; hue: Hue }) => <span aria-hidden className="h-10 w-10 rounded-[.8rem] grid place-items-center shrink-0 text-[#0b0b12]" style={{ background: `linear-gradient(160deg,${HUE[hue]})`, boxShadow: 'inset 0 1px 0 rgb(255 255 255 / .55), 0 6px 14px -8px rgb(0 0 0 / .8)' }}><I size={20} strokeWidth={2.1} /></span>

const Section = ({ title, children }: { title: string; children: ReactNode }) => <section><h2 className="font-display text-[1.6rem] text-ink mb-4">{title}</h2>{children}</section>
const GRID = 'grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4', TILE = 'press glass rounded-[1.6rem] p-4 md:p-5 h-full min-h-[11.5rem] flex flex-col'

/** Every main service at a glance, like the first screen of a phone. */
const APPS: [string, any, Hue, Word][] = [['/choose', Factory, 'violet', 'choose'], ['/allocation', Truck, 'blue', 'i_orders'], ['/rankings', Trophy, 'amber', 'i_compare'], ['/root-cause', SearchCheck, 'rose', 'i_why'], ['/demand', PackageSearch, 'teal', 't_stock'], ['/profit', Coins, 'amber', 't_money'],
  ['/manpower', Users, 'blue', 't_people'], ['/sustainability', Leaf, 'green', 't_power'], ['/optimization', PowerOff, 'rose', 'i_stop'], ['/maximise', Building2, 'violet', 'i_plan'], ['/investments', ShoppingCart, 'teal', 'i_buy'], ['/automations', Bot, 'slate', 'i_auto']]
function Launcher() {
  const me = useMe(), { t } = useWords()
  return <nav data-apps aria-label={t('i_all')}><ul className="keep grid grid-cols-4 sm:grid-cols-6 lg:grid-cols-12 gap-x-2 gap-y-5">{APPS.filter(([to]) => me.pages.includes(to)).map(([to, I, hue, k]) => <li key={to}><Link to={to} className="press flex flex-col items-center gap-2 text-center"><span aria-hidden className="h-14 w-14 md:h-[3.75rem] md:w-[3.75rem] rounded-[1.1rem] grid place-items-center text-[#0b0b12]" style={{ background: `linear-gradient(160deg,${HUE[hue]})`, boxShadow: 'inset 0 1px 0 rgb(255 255 255 / .6), inset 0 -2px 4px rgb(0 0 0 / .14), 0 10px 22px -12px rgb(0 0 0 / .9)' }}><I size={26} strokeWidth={2} /></span><span className="text-sm leading-tight text-soft">{t(k)}</span></Link></li>)}</ul></nav>
}

/** A service with its live figure. */
function Tile({ k, I, hue, name, page }: { k: string; I: any; hue: Hue; name: Word; page: string }) {
  const { datasetId } = useApp(), me = useMe(), { lang, t } = useWords(), may = me.pages.includes(page)
  const { data: d, error } = useFetch<any>(may && datasetId ? `/api/simple/tile/${k}?dataset_id=${datasetId}&lang=${lang}` : null)
  if (!may) return null
  return <li data-tile={k}><Link to={d?.to ?? page} className={TILE}><span className="flex items-center gap-3"><Icon I={I} hue={hue} /><span className="text-soft leading-tight">{t(name)}</span></span>
    <span className="pt-5 font-display text-[1.45rem] md:text-[1.75rem] leading-[1.1] text-ink">{error ? t('t_error') : !d ? '…' : d.big ?? t('t_empty')}</span>
    {d?.text && <span className="text-soft leading-snug mt-1.5">{d.text}</span>}{d?.more && <span className="text-sm text-muted leading-snug mt-1.5">{d.more}</span>}</Link></li>
}

/** A service that answers a question. It has no figure until someone asks. */
function Tool({ to, page = to, I, hue, name, text }: { to: string; page?: string; I: any; hue: Hue; name: string; text: string }) {
  if (!useMe().pages.includes(page)) return null
  return <li><Link to={to} className={TILE}><Icon I={I} hue={hue} /><span className="mt-auto pt-5 text-lg leading-tight text-ink font-medium">{name}</span><span className="text-soft leading-snug mt-1.5">{text}</span></Link></li>
}

/** The main question of the company, answered as soon as the app opens. */
function BestPlants() {
  const { datasetId, products } = useApp(), { lang, t } = useWords()
  const opt = useFetch<any>(datasetId ? `/api/allocation/options?dataset_id=${datasetId}` : null), cities: any[] = opt.data?.destinations ?? []
  const [chosen, setChosen] = useState<number | null>(kept), [got, setGot] = useState<{ key: string; rows: Record<number, any> } | null>(null), turn = useRef(0)
  const city = cities.find(c => c.id === chosen) ?? cities.find(c => c.name === 'Delhi') ?? cities[0], key = `${datasetId}-${city?.id}`, list = products.slice(0, 6)
  useEffect(() => {
    if (!city || !datasetId || !list.length) return
    const id = ++turn.current
    Promise.all(list.map((p: any) => api('/api/allocation/evaluate', { body: { dataset_id: datasetId, product_id: p.id, destination_id: city.id, quantity: AMOUNT, start_date: addDays(null, 1), due_date: addDays(null, 30) } }).catch(e => ({ error: e.message })).then(r => [p.id, r] as const)))
      .then(x => { if (id === turn.current) setGot({ key, rows: Object.fromEntries(x) }) })
  }, [key, list.length])
  const pick = (id: number) => { setChosen(id); try { localStorage.setItem(CITY, String(id)) } catch { /* this visit only */ } }
  const plant = (r: any) => r?.plan ? r.plan.rows.map((x: any) => shortPlant(x.plant)).join(' + ') : null
  const fresh = got?.key === key, day = (d: string) => new Date(d + 'T00:00:00').toLocaleDateString(lang === 'hi' ? 'hi-IN' : 'en-GB', { day: 'numeric', month: 'short' })
  return <section data-best className="glass rounded-[2rem] p-5 md:p-7 h-full flex flex-col"><div className="flex flex-wrap items-start gap-4"><div className="flex-1 min-w-[14rem]"><h2 className="font-display text-[1.9rem] md:text-[2.4rem] leading-[1.08] text-ink">{t('h_title')}</h2><p className="text-soft mt-2">{t('h_sub')}</p></div>
      {fresh && <Listen text={[t('h_title'), city.name, ...list.map((p: any) => `${p.name}: ${plant(got!.rows[p.id]) ?? t('c_no1')}`)]} />}</div>
    {opt.error ? <div className="mt-5"><ErrorBox message={opt.error} /></div> : <><div className="flex flex-wrap items-center gap-2 mt-5" role="group" aria-label={t('c_where')}><MapPin size={18} className="text-muted mr-1" aria-hidden />{cities.map(c => <button key={c.id} type="button" aria-pressed={c.id === city?.id} onClick={() => pick(c.id)} className={`press rounded-full px-4 py-2 cursor-pointer border ${c.id === city?.id ? 'solid border-transparent font-medium' : 'glass text-soft'}`}>{c.name}</button>)}</div>
      <ul className="mt-4 grid lg:grid-cols-2 lg:gap-x-10" aria-busy={!fresh}>{list.map((p: any) => { const r = got?.rows[p.id], name = plant(r); return <li key={p.id} className="border-b border-white/10"><Link to={`/choose?product=${p.id}&city=${city?.id ?? ''}`} className={`press flex items-center gap-3 py-3 -mx-2 px-2 rounded-xl hover:bg-white/5 transition-opacity duration-200 ${fresh ? '' : 'opacity-40'}`}>
        <span className="flex-1 min-w-[5.5rem] text-soft leading-snug">{p.name}</span><span className="text-right"><span className="block text-xl leading-tight text-ink font-medium">{!r ? '…' : name ?? (r.error ? t('h_missing') : t('c_no1'))}</span>{r?.plan && <span className="block text-sm text-muted mt-0.5">{inr(r.plan.landed)}, {t('h_by', { d: day(r.plan.delivery_date) })}</span>}</span><ChevronRight size={18} className="text-dim shrink-0" aria-hidden /></Link></li> })}</ul></>}
    <div className="mt-auto pt-5 flex flex-wrap items-center gap-x-5 gap-y-3"><Link to="/choose" className="press solid rounded-full px-6 py-3 font-medium inline-flex items-center gap-2">{t('h_own')}<ArrowRight size={18} /></Link><p className="text-sm text-muted flex-1 min-w-[14rem]">{t('h_note')}</p></div></section>
}

/** What needs this person now. Only things that are really open. */
function Today({ first }: { first: any }) {
  const { datasetId } = useApp(), me = useMe(), { lang, t } = useWords(), can = (p: string) => !!datasetId && me.pages.includes(p)
  const wait = useFetch<any>(can('/approvals') ? `/api/approvals/count?dataset_id=${datasetId}` : null), stock = useFetch<any>(can('/demand') ? `/api/simple/tile/stock?dataset_id=${datasetId}&lang=${lang}` : null)
  const n = wait.data?.count ?? 0, rows: [any, Hue, Word, string, string][] = []
  if (n) rows.push([Hand, 'amber', 'n_yes', n === 1 ? t('waiting1') : t('waiting', { n }), '/approvals'])
  if (stock.data?.alert) rows.push([PackageSearch, 'teal', 'n_stock', stock.data.text, stock.data.to])
  if (first) rows.push([Search, 'blue', 'n_look', `${shortPlant(first.plant)}: ${first.text}`, `/problems/${first.plant_id}/${first.area}`])
  return <section data-today className="glass rounded-[2rem] p-5 md:p-6 h-full"><h2 className="font-display text-[1.6rem] text-ink">{t('n_title')}</h2>
    {!rows.length ? <p className="text-soft mt-3">{t('n_none')}</p> : <ul className="mt-3 divide-y divide-white/10">{rows.map(([I, hue, k, text, to]) => <li key={k}><Link to={to} className="press flex items-center gap-4 py-4 -mx-2 px-2 rounded-xl hover:bg-white/5"><Icon I={I} hue={hue} /><span className="flex-1 min-w-0"><span className="block text-sm text-muted">{t(k)}</span><span className="block text-ink leading-snug mt-0.5">{text}</span></span><ChevronRight size={18} className="text-dim shrink-0" aria-hidden /></Link></li>)}</ul>}</section>
}

function Ask() {
  const { t } = useWords(), nav = useNavigate(), [q, setQ] = useState('')
  return <form className="bar rounded-full p-2 flex gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); nav(q.trim() ? '/ask?q=' + encodeURIComponent(q.trim()) : '/ask') }}><label htmlFor="hq" className="sr-only">{t('ask_hint')}</label><Search size={20} className="self-center ml-4 text-muted shrink-0" /><Input id="hq" className="flex-1 min-w-0 !bg-transparent !border-0 !text-lg !rounded-full" placeholder={t('ask_hint')} value={q} onChange={e => setQ(e.target.value)} /><button className="press rounded-full bg-white text-black font-medium px-6 py-3 cursor-pointer">{t('ask_btn')}</button></form>
}

export default function Home() {
  const { datasetId } = useApp(), me = useMe(), { lang, t } = useWords(), may = (p: string) => me.pages.includes(p)
  const { data: d, error } = useFetch<any>(datasetId ? `/api/simple?dataset_id=${datasetId}&lang=${lang}` : null)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  const h = new Date().getHours(), ranked = d.plants.filter((p: any) => p.score != null).sort((a: any, b: any) => a.rank - b.rank)
  const add = <Tool to="/add" I={UploadCloud} hue="green" name={t('add')} text={t('j_add_s')} />
  if (!d.plants.length) return <section><h1 className="font-display text-[2.4rem] leading-tight text-ink">{d.head}</h1><ul className={`${GRID} mt-6`}>{add}<Tool to="/more" I={LayoutGrid} hue="slate" name={t('j_more')} text={t('j_more_s')} /></ul></section>
  return <div className="space-y-10 md:space-y-12">
    <div className="space-y-8"><header className="flex flex-wrap items-center gap-x-10 gap-y-5"><h1 className="font-display text-[2.4rem] md:text-[3rem] leading-[1.05] text-ink">{t(h < 12 ? 'g_am' : h < 17 ? 'g_pm' : 'g_ev')}</h1>{may('/ask') && <div className="flex-1 min-w-[17rem]"><Ask /></div>}</header><Launcher /></div>
    <div className={may('/choose') ? 'grid lg:grid-cols-3 gap-4' : ''}>{may('/choose') && <div className="lg:col-span-2 lg:order-1"><BestPlants /></div>}<div className="lg:order-2"><Today first={d.problems[0]} /></div></div>
    <Section title={t('s_how')}><div className="grid lg:grid-cols-2 gap-3 md:gap-4">
      {ranked.length > 0 && <div className="glass rounded-[1.6rem] p-3 md:p-4 flex flex-col"><h3 className="text-soft px-2 pt-1 pb-2">{t('h_rank')}</h3><ol className="flex-1 flex flex-col justify-around">{ranked.slice(0, 6).map((p: any, i: number) => <li key={p.id}><Link to={`/my-plants/${p.id}`} className="press flex items-center gap-3 md:gap-4 px-2 py-2.5 rounded-xl hover:bg-white/5"><span className={`h-9 w-9 rounded-full grid place-items-center shrink-0 font-medium ${i ? 'lens text-ink' : 'solid'}`}>{i + 1}</span><span className="w-28 md:w-36 text-lg text-ink truncate">{shortPlant(p.name)}</span>
        <span className="flex-1 h-2.5 rounded-full bg-white/10 overflow-hidden" aria-hidden><span className="block h-full rounded-full bg-gradient-to-b from-[#a994ff] to-[#7c5cff]" style={{ width: `${p.score}%` }} /></span><span className="text-soft tabular-nums whitespace-nowrap">{Math.round(p.score)}<span className="text-muted text-sm"> / 100</span></span></Link></li>)}</ol></div>}
      <ul className="grid grid-cols-2 gap-3 md:gap-4"><Tile k="late" I={Clock} hue="amber" name="t_late" page="/problems" /><Tile k="rejects" I={ShieldCheck} hue="violet" name="t_rejects" page="/problems" /><Tile k="stops" I={Wrench} hue="blue" name="t_stops" page="/problems" /><Tool to="/root-cause" I={SearchCheck} hue="rose" name={t('t_why')} text={t('t_why_s')} /></ul></div></Section>
    {['/demand', '/profit', '/manpower', '/sustainability'].some(may) && <Section title={t('s_money')}><ul className={GRID}><Tile k="stock" I={PackageSearch} hue="teal" name="t_stock" page="/demand" /><Tile k="money" I={Coins} hue="amber" name="t_money" page="/profit" /><Tile k="people" I={Users} hue="blue" name="t_people" page="/manpower" /><Tile k="power" I={Leaf} hue="green" name="t_power" page="/sustainability" /></ul></Section>}
    {['/optimization', '/maximise', '/investments', '/allocation'].some(may) && <Section title={t('s_plan')}><ul className={GRID}><Tool to="/optimization" I={PowerOff} hue="rose" name={t('p_stop')} text={t('p_stop_s')} /><Tool to="/maximise" I={Building2} hue="violet" name={t('p_best')} text={t('p_best_s')} /><Tool to="/investments" I={ShoppingCart} hue="teal" name={t('p_buy')} text={t('p_buy_s')} /><Tool to="/allocation" I={Truck} hue="blue" name={t('p_orders')} text={t('p_orders_s')} /></ul></Section>}
    {(d.old || lang === 'hi') && <p className="text-muted text-center">{d.old && t('old', { d: dayIn(d.to, lang) })} {t('ask_en')}</p>}
  </div>
}
