import { FormEvent, ReactNode, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowDownRight, ArrowRight, ArrowUpRight, CalendarClock, ChevronDown, ChevronRight, Clock, Leaf, MapPin, PackageSearch, Search, ShieldCheck, UploadCloud, Users, Wrench } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { TONE } from '../components/decision'
import { Shortcuts, Hue, HUE } from '../components/tools'
import { Welcome } from '../components/help'
import { RunBadge } from '../components/automation'
import { Input } from '../components/ui'
import { nameOf, useWords, Word } from '../prefs'
import { addDays, api, day, inr, shortPlant, useFetch, when } from '../lib'

const AMOUNT = 50000, CITY = 'gmi_city'
const kept = () => { try { return Number(localStorage.getItem(CITY)) || null } catch { return null } }

const phone = () => matchMedia('(max-width: 767px)').matches
/** `fold`: closed at first on a phone, so that the page stays short. Nothing is left out; one press opens it. */
const Panel = ({ title, link, to, id, fold, children }: { title: string; link?: string; to?: string; id?: string; fold?: boolean; children: ReactNode }) => {
  const [open, setOpen] = useState(() => !fold || !phone())
  if (!open) return <section data-part={id} className="glass rounded-[1.3rem]"><h2><button type="button" aria-expanded={false} onClick={() => setOpen(true)} className="press w-full px-5 py-4 flex items-center gap-3 text-left font-display text-[1.25rem] text-ink cursor-pointer"><span className="flex-1">{title}</span><ChevronDown size={18} aria-hidden /></button></h2></section>
  return <section data-part={id} className="glass rounded-[1.6rem] p-5 h-full"><div className="flex items-baseline gap-3 mb-3"><h2 className="font-display text-[1.45rem] leading-tight text-ink flex-1">{title}</h2>{to && <Link to={to} className="text-sm text-accent underline underline-offset-4 whitespace-nowrap py-1">{link}</Link>}</div>{children}</section>
}
const Wait = ({ rows = 3 }: { rows?: number }) => <div role="status" aria-label="Loading" className="space-y-3 animate-pulse">{Array.from({ length: rows }, (_, i) => <div key={i} className="h-10 rounded-xl bg-white/[.07]" />)}</div>
const Failed = ({ text, again }: { text: string; again: () => void }) => { const { t } = useWords(); return <div role="alert" className="text-sm text-soft"><p>{text}</p><button type="button" onClick={again} className="press glass rounded-full px-4 py-2 mt-3 text-ink cursor-pointer">{t('retry')}</button></div> }

/** At most five figures. Each one says what it covers and opens its own page. */
function Figures({ h }: { h: any }) {
  const { t } = useWords()
  return <ul data-kpis aria-label={t('figures')} className="keep grid grid-cols-2 lg:grid-cols-5 gap-3">{h.kpis.map((k: any, i: number) => { const c = TONE[k.tone] ?? TONE.none, Dir = k.change_dir > 0 ? ArrowUpRight : ArrowDownRight; return <li key={k.key} data-kpi={k.key} className={i === 4 && h.kpis.length === 5 ? 'col-span-2 lg:col-span-1' : ''}><Link to={k.to} className="press glass rounded-[1.3rem] p-3.5 md:p-4 h-full flex flex-col"><span className="flex items-center gap-2 text-sm text-soft"><span className={`h-2.5 w-2.5 rounded-full shrink-0 ${c.dot}`} aria-hidden />{k.label}<span className="sr-only">: {t(c.word)}</span></span>
    <span className="font-display text-[1.5rem] md:text-[1.65rem] leading-tight text-ink mt-2">{k.value}</span>{k.change && <span className="text-sm text-soft flex items-start gap-1 mt-0.5">{k.change_dir !== 0 && <Dir size={15} className="mt-0.5 shrink-0" aria-hidden />}{k.change}</span>}<span className="text-[13px] md:text-sm text-soft leading-snug mt-1.5 md:mt-2">{k.text}</span></Link></li> })}</ul>
}

/** The few things that need someone now: what, where, why, what it means, by when, and the next step. */
function Attention({ h }: { h: any }) {
  const { t } = useWords(), [all, setAll] = useState(false), list = all ? [...h.attention, ...h.rest] : h.attention, n = h.attention.length + h.rest.length
  return <Panel id="attention" title={t('n_title')}>{!h.attention.length ? <p className="text-soft">{t('n_none')}</p> :
    <ul className="divide-y divide-white/10">{list.map((a: any, i: number) => { const c = TONE[a.tone]; return <li key={a.key} className={i > 2 && !all ? 'max-md:hidden' : ''}><Link to={a.to} className="press flex items-start gap-3 py-3 -mx-2 px-2 rounded-xl hover:bg-white/5"><span className={`mt-1.5 h-2.5 w-2.5 rounded-full shrink-0 ${c.dot}`} aria-hidden /><span className="flex-1 min-w-0"><span className="block text-ink leading-snug"><span className={`text-sm font-medium mr-2 ${c.text}`}>{t(c.word)}</span>{a.what}</span><span className="block text-sm text-soft leading-snug mt-1">{a.where !== a.what.split(':')[0] && `${a.where}. `}{a.why} {a.impact}</span></span><span className="text-sm text-accent whitespace-nowrap mt-0.5 max-sm:hidden">{a.action}</span><ChevronRight size={17} className="text-dim shrink-0 mt-1" aria-hidden /></Link></li> })}</ul>}
    {(h.rest.length > 0 || n > 3) && <button type="button" aria-expanded={all} onClick={() => setAll(!all)} className={`press glass rounded-full px-5 py-2.5 mt-4 text-sm text-ink cursor-pointer ${h.rest.length ? '' : 'md:hidden'}`}>{all ? t('few_alerts') : t('all_alerts', { n })}</button>}</Panel>
}

/** The main question of the company, answered as soon as the app opens. */
function BestPlants() {
  const { datasetId, products } = useApp(), { lang, t } = useWords()
  const opt = useFetch<any>(datasetId ? `/api/allocation/options?dataset_id=${datasetId}` : null), cities: any[] = opt.data?.destinations ?? []
  const [chosen, setChosen] = useState<number | null>(kept), [got, setGot] = useState<{ key: string; rows: Record<number, any> } | null>(null), [all, setAll] = useState(false), turn = useRef(0)
  const city = cities.find(c => c.id === chosen) ?? cities.find(c => c.name === 'Delhi') ?? cities[0], key = `${datasetId}-${city?.id}`, list = products.slice(0, 6)
  useEffect(() => {
    if (!city || !datasetId || !list.length) return
    const id = ++turn.current
    Promise.all(list.map((p: any) => api('/api/allocation/evaluate', { body: { dataset_id: datasetId, product_id: p.id, destination_id: city.id, quantity: AMOUNT, start_date: addDays(null, 1), due_date: addDays(null, 30) } }).catch(e => ({ error: e.message })).then(r => [p.id, r] as const)))
      .then(x => { if (id === turn.current) setGot({ key, rows: Object.fromEntries(x) }) })
  }, [key, list.length])
  const pick = (id: number) => { setChosen(id); try { localStorage.setItem(CITY, String(id)) } catch { /* this visit only */ } }
  const plant = (r: any) => r?.plan ? r.plan.rows.map((x: any) => shortPlant(x.plant)).join(' + ') : null
  const fresh = got?.key === key, date = (d: string) => new Date(d + 'T00:00:00').toLocaleDateString(lang === 'hi' ? 'hi-IN' : 'en-GB', { day: 'numeric', month: 'short' })
  return <section data-best data-part="recommendation" className="glass rounded-[1.6rem] p-5 h-full flex flex-col"><div className="flex flex-wrap items-start gap-3"><div className="flex-1 min-w-[12rem]"><h2 className="font-display text-[1.45rem] leading-tight text-ink">{t('h_title')}</h2><p className="text-sm text-soft mt-1">{t('h_sub')}</p></div>
    <label className="text-sm text-muted flex items-center gap-2"><MapPin size={16} aria-hidden /><span className="sr-only">{t('c_where')}</span><select value={city?.id ?? ''} onChange={e => pick(Number(e.target.value))} className="rounded-full bg-black/30 border border-white/20 px-4 py-2 text-ink cursor-pointer">{cities.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label></div>
    {opt.error ? <div className="mt-4"><Failed text={opt.error} again={opt.reload} /></div> : <><ul className="mt-2" aria-busy={!fresh}>{list.map((p: any, i: number) => { const r = got?.rows[p.id], name = plant(r); return <li key={p.id} className={`border-b border-white/10 ${i > 2 && !all ? 'max-md:hidden' : ''}`}><Link to={`/choose?product=${p.id}&city=${city?.id ?? ''}`} className={`press flex items-center gap-3 py-2 -mx-2 px-2 rounded-xl hover:bg-white/5 transition-opacity duration-200 ${fresh ? '' : 'opacity-40'}`}>
      <span className="flex-1 min-w-[5rem] text-sm text-soft leading-snug">{p.name}</span><span className="text-right"><span className="block leading-tight text-ink font-medium">{!r ? '…' : name ?? (r.error ? t('h_missing') : r.status === 'not_solved' ? t('none_all') : t('c_no1'))}</span>{r?.plan && <span className="block text-sm text-muted mt-0.5">{inr(r.plan.landed)}, {t('h_by', { d: date(r.plan.delivery_date) })}</span>}</span><ChevronRight size={17} className="text-dim shrink-0" aria-hidden /></Link></li> })}</ul>
      {list.length > 3 && !all && <button type="button" onClick={() => setAll(true)} className="md:hidden text-sm text-accent underline py-2.5 self-start cursor-pointer">{t('show_all')}</button>}</>}
    <div className="mt-auto pt-4 space-y-3"><div className="flex flex-wrap items-center gap-x-4 gap-y-2"><Link to="/choose" className="press solid rounded-full px-5 py-2.5 font-medium inline-flex items-center gap-2">{t('h_own')}<ArrowRight size={17} /></Link><p className="text-sm text-muted flex-1 min-w-[12rem]">{t('h_note')}</p></div></div></section>
}

function Plants({ d }: { d: any }) {
  const { lang, t } = useWords(), ranked = d.plants.filter((p: any) => p.score != null).sort((a: any, b: any) => a.rank - b.rank)
  if (!ranked.length) return null
  return <Panel id="plants" title={t('s_how')} link={nameOf('/rankings', lang)} to="/rankings"><ol>{ranked.slice(0, 6).map((p: any) => <li key={p.id}><Link to={`/my-plants/${p.id}`} className="press flex items-center gap-3 px-2 -mx-2 py-2 rounded-xl hover:bg-white/5"><span className="w-28 text-ink truncate">{shortPlant(p.name)}</span><span className="flex-1 h-2.5 rounded-full bg-white/10 overflow-hidden" aria-hidden><span className="block h-full rounded-full bg-gradient-to-b from-[#a994ff] to-[#7c5cff]" style={{ width: `${p.score}%` }} /></span><span className="text-soft tabular-nums whitespace-nowrap">{Math.round(p.score)}<span className="text-muted text-sm"> / 100</span></span></Link></li>)}</ol></Panel>
}

/** Identified, estimated, approved and realised are four different things and are never mixed. */
function Money() {
  const { datasetId } = useApp(), { lang, t } = useWords(), s = useFetch<any>(datasetId ? `/api/savings?dataset_id=${datasetId}` : null), C = ['bg-purple', 'bg-warn', 'bg-[#4dc3ff]', 'bg-good']
  return <Panel fold id="savings" title={t('money_h')} link={nameOf('/profit', lang)} to="/profit">{s.error ? <Failed text={s.error} again={s.reload} /> : !s.data ? <Wait rows={4} /> : <><p className="text-sm text-muted mb-2">{t('money_s')}</p><ul className="divide-y divide-white/10">{s.data.stages.map((x: any, i: number) => <li key={x.key} data-stage={x.key} className="py-2.5 flex items-start gap-3"><span className={`mt-1.5 h-2.5 w-2.5 rounded-full shrink-0 ${C[i]}`} aria-hidden /><span className="flex-1 min-w-0"><span className="text-ink">{x.label}</span><span className="block text-sm text-muted leading-snug">{x.text}</span></span><span className="text-right whitespace-nowrap"><span className="text-ink font-medium">{x.value == null ? t('none_all') : inr(x.value)}</span>{x.value != null && x.key !== 'realised' && <span className="block text-xs text-muted">a year</span>}</span></li>)}</ul></>}</Panel>
}

/** Only runs that really happened. */
function Automation() {
  const { datasetId } = useApp(), { t } = useWords(), r = useFetch<any>(datasetId ? `/api/automation-runs?dataset_id=${datasetId}&limit=3` : null), rows: any[] = Array.isArray(r.data) ? r.data : r.data?.items ?? []
  return <Panel fold id="automation" title={t('auto_h')} link={t('auto_all')} to="/automations">{r.error ? <Failed text={r.error} again={r.reload} /> : !r.data ? <Wait /> : !rows.length ? <p className="text-soft">{t('auto_0')}</p> : <ul className="divide-y divide-white/10">{rows.slice(0, 3).map(x => <li key={x.id}><Link to={`/automations/runs/${x.id}`} className="press block py-2.5 -mx-2 px-2 rounded-xl hover:bg-white/5"><span className="flex items-center gap-2"><span className="flex-1 text-ink">{x.name}</span><RunBadge s={x.status} r={x} /></span><span className="block text-sm text-muted leading-snug mt-0.5 line-clamp-2">{when(x.finished_at ?? x.queued_at)}. {x.headline ?? x.error}</span></Link></li>)}</ul>}</Panel>
}

function Soon({ h }: { h: any }) {
  const { t } = useWords()
  return <Panel fold id="soon" title={t('soon')}>{!h.soon.length ? <p className="text-soft">{t('soon_0')}</p> : <ul className="space-y-2.5">{h.soon.map((x: any) => <li key={x.on + x.what}><Link to={x.to} className="press flex gap-3 text-soft hover:text-ink"><CalendarClock size={18} className="text-muted mt-0.5 shrink-0" aria-hidden /><span><span className="text-ink">{day(x.on)}</span> {x.what}</span></Link></li>)}</ul>}</Panel>
}

const Icon = ({ I, hue }: { I: any; hue: Hue }) => <span aria-hidden className="h-9 w-9 rounded-[.75rem] grid place-items-center shrink-0 text-[#0b0b12]" style={{ background: `linear-gradient(160deg,${HUE[hue]})` }}><I size={18} strokeWidth={2.1} /></span>
/** A service with its live figure. */
function Tile({ k, I, hue, name, page }: { k: string; I: any; hue: Hue; name: Word; page: string }) {
  const { datasetId } = useApp(), me = useMe(), { lang, t } = useWords(), may = me.pages.includes(page)
  const { data: d, error } = useFetch<any>(may && datasetId ? `/api/simple/tile/${k}?dataset_id=${datasetId}&lang=${lang}` : null)
  if (!may) return null
  return <li data-tile={k}><Link to={d?.to ?? page} className="press glass rounded-[1.3rem] p-4 h-full flex flex-col"><span className="flex items-center gap-3"><Icon I={I} hue={hue} /><span className="text-soft leading-tight">{t(name)}</span></span>
    <span className="pt-3 font-display text-[1.4rem] leading-[1.1] text-ink">{error ? t('t_error') : !d ? '…' : d.big ?? t('t_empty')}</span>{d?.text && <span className="text-sm text-soft leading-snug mt-1">{d.text}</span>}{d?.more && <span className="text-sm text-muted leading-snug mt-1">{d.more}</span>}</Link></li>
}
function MoreFigures() {
  const { t } = useWords(), [open, setOpen] = useState(false)
  return <section><button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="press glass w-full rounded-[1.3rem] px-5 py-4 flex items-center gap-3 text-left text-ink cursor-pointer"><span className="flex-1">{t('more_fig')}</span><ChevronDown size={18} className={`transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden /></button>
    {open && <ul className="keep grid grid-cols-2 lg:grid-cols-3 gap-3 mt-3"><Tile k="late" I={Clock} hue="amber" name="t_late" page="/problems" /><Tile k="rejects" I={ShieldCheck} hue="violet" name="t_rejects" page="/problems" /><Tile k="stops" I={Wrench} hue="blue" name="t_stops" page="/problems" /><Tile k="stock" I={PackageSearch} hue="teal" name="t_stock" page="/demand" /><Tile k="people" I={Users} hue="blue" name="t_people" page="/manpower" /><Tile k="power" I={Leaf} hue="green" name="t_power" page="/sustainability" /></ul>}</section>
}

function Ask() {
  const { t } = useWords(), nav = useNavigate(), [q, setQ] = useState('')
  return <form role="search" className="bar rounded-full p-1.5 flex gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); nav(q.trim() ? '/ask?q=' + encodeURIComponent(q.trim()) : '/ask') }}><label htmlFor="hq" className="sr-only">{t('ask_hint')}</label><Search size={19} className="self-center ml-3 text-muted shrink-0" aria-hidden /><Input id="hq" className="flex-1 min-w-0 !bg-transparent !border-0 !text-base !rounded-full" placeholder={t('ask_hint')} value={q} onChange={e => setQ(e.target.value)} /><button className="press rounded-full bg-white text-black font-medium px-5 py-2.5 cursor-pointer">{t('ask_btn')}</button></form>
}

export default function Home() {
  const { datasetId } = useApp(), me = useMe(), { lang, t } = useWords(), may = (p: string) => me.pages.includes(p), q = `dataset_id=${datasetId}&lang=${lang}`
  const h = useFetch<any>(datasetId ? `/api/simple/home?${q}` : null), d = useFetch<any>(datasetId ? `/api/simple?${q}` : null), hour = new Date().getHours()
  if (d.data && !d.data.plants.length) return <section className="max-w-xl"><h1 className="font-display text-[2.2rem] leading-tight text-ink">{d.data.head}</h1><p className="text-soft mt-2">{t('j_add_s')}</p><Link to="/add" className="press solid rounded-full px-6 py-3 font-medium inline-flex items-center gap-2 mt-5"><UploadCloud size={18} />{t('add')}</Link></section>
  const both = may('/choose')
  return <div className="space-y-4">
    <header className="flex flex-wrap items-center gap-x-8 gap-y-3"><h1 className="font-display text-[2rem] md:text-[2.4rem] leading-[1.05] text-ink">{t(hour < 12 ? 'g_am' : hour < 17 ? 'g_pm' : 'g_ev')}</h1>{may('/ask') && <div className="flex-1 min-w-[17rem]"><Ask /></div>}</header>
    {h.error ? <div className="glass rounded-[1.6rem] p-5"><Failed text={h.error} again={h.reload} /></div> : h.data ? <Figures h={h.data} /> : <div className="grid grid-cols-2 lg:grid-cols-5 gap-3" role="status" aria-label="Loading">{[0, 1, 2, 3, 4].map(i => <div key={i} className="glass rounded-[1.3rem] h-28 animate-pulse" />)}</div>}
    <Welcome />
    <div className="flex flex-col gap-4"><div className="max-md:order-2"><Shortcuts /></div>
      <div className={both ? 'grid lg:grid-cols-2 gap-4 max-md:contents' : 'max-md:contents'}><div className="max-md:order-1">{h.data ? <Attention h={h.data} /> : !h.error && <Panel title={t('n_title')}><Wait rows={4} /></Panel>}</div>{both && <div className="max-md:order-3"><BestPlants /></div>}</div></div>
    <div className="grid lg:grid-cols-2 gap-4 max-lg:items-start">{d.data && <Plants d={d.data} />}{may('/profit') && <Money />}{may('/automations') && <Automation />}{h.data && may('/approvals') && <Soon h={h.data} />}</div>
    <MoreFigures />
    {lang === 'hi' && <p className="text-muted text-center">{t('ask_en')}</p>}
  </div>
}
