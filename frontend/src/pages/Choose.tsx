import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Check, ChevronDown, Factory, Loader2, MapPin, TriangleAlert, Truck } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { Listen } from '../components/simple'
import { Feasible } from '../components/plan'
import { Checks, DataAge, Duplicate } from '../components/decision'
import { ErrorBox, Input } from '../components/ui'
import { dayIn, usePrefs, useWords, Word } from '../prefs'
import { Money } from '../components/ui'
import { addDays, api, fmt, inr, shortPlant, useFetch } from '../lib'
import { AllocationResult } from './Allocation'
import { PageTitle } from '../components/page'

const AMOUNTS = [10000, 50000, 100000], WHEN: [number, Word][] = [[14, 'c_2w'], [30, 'c_1m'], [60, 'c_2m']], GOALS: [string, Word][] = [['landed', 'c_cheap'], ['fastest', 'c_fast'], ['quality', 'c_best']]
const pick = (on: boolean) => `press rounded-2xl px-4 py-3 text-left cursor-pointer ${on ? 'chosen font-semibold' : 'outline-btn'}`
const Ask = ({ n, t, children }: { n: number; t: string; children: any }) => <fieldset><legend className="flex items-center gap-2.5 text-lg text-ink mb-3"><span className="lens h-8 w-8 rounded-full grid place-items-center text-base" aria-hidden>{n}</span>{t}</legend>{children}</fieldset>

/** The way from the plant to the customer, so that transport is something you can see. */
const Way = ({ from, to, km, days, t }: any) => <div className="flex items-center gap-3 mt-6" role="img" aria-label={`${from} → ${to}, ${km} km`}><span className="text-center shrink-0"><Factory size={26} className="mx-auto text-ink" /><span className="block text-sm text-soft mt-1">{from}</span></span>
  <span className="flex-1 relative h-12"><span className="absolute inset-x-0 top-5 border-t-2 border-dashed border-brand/30" /><span key={from + to} className="truck absolute top-1.5 rounded-full solid h-8 w-8 grid place-items-center"><Truck size={17} /></span><span className="absolute inset-x-0 top-9 text-center text-xs text-muted">{fmt(km)} km, {days === 1 ? t('c_day') : t('c_days', { n: days })}</span></span>
  <span className="text-center shrink-0"><MapPin size={26} className="mx-auto text-ink" /><span className="block text-sm text-soft mt-1">{to}</span></span></div>

function Answer({ r, goal, t, lang, children }: { r: any; goal: string; t: any; lang: string; children: any }) {
  const s = shortPlant, p = r.plan
  if (!p) return <section className="glass rounded-panel p-6 md:p-8" aria-live="polite"><p className="font-display text-section text-ink">{t(r.status === 'not_solved' ? 'c_unsolved' : 'c_no')}</p><p className="text-soft mt-2">{r.max_deliverable != null ? t('c_most', { n: fmt(r.max_deliverable) }) : r.message}</p>{children}<Not r={r} t={t} /></section>
  const one = p.rows.length === 1, w = p.rows[0], opt = (id: number) => r.options.find((o: any) => o.plant_id === id), o = opt(w.plant_id), next = one ? r.options.find((x: any) => x.plan && x.plant_id !== w.plant_id) : null
  const gap = next ? next.plan.landed - p.landed : 0, cheap = r.comparisons.find((c: any) => c.key === 'landed'), more = cheap?.feasible ? p.landed - cheap.landed : 0, fx = r.transport_effect
  const head = one ? t('c_make', { p: s(w.plant) }) : t('c_share', { p: p.rows.map((x: any) => s(x.plant)).join(' + ') })
  const why = [
    goal === 'landed' && next && gap > 0 && t('c_less', { v: inr(gap), p: s(next.plant) }),
    goal === 'landed' && !one && t('c_split'),
    goal === 'fastest' && t('c_quick'), goal === 'quality' && t('c_few'),
    goal !== 'landed' && more > 1 && t('c_more', { v: inr(more) }),
    goal !== 'landed' && more <= 1 && t('c_also'),
    fx?.changes_plan && t('c_road', { v: inr(fx.extra_cost_if_ignored) }),
    one && o?.acceptance != null && t('c_rej', { n: fmt((1 - o.acceptance) * 1000) }),
  ].filter(Boolean) as string[]
  const late = p.rows.map((x: any) => opt(x.plant_id)).filter((x: any) => x?.on_time != null && x.on_time < .9)
  const max = Math.max(...r.options.map((x: any) => x.plan?.landed ?? 0), p.landed)
  return <section className="glass rounded-panel p-6 md:p-8" aria-live="polite">
    <p className="text-good flex items-center gap-2"><Check size={18} strokeWidth={3} />{t('c_ans')}</p>
    <h2 className="font-display text-title text-ink mt-1">{head}</h2>
    {!one && <ul className="mt-3 text-lg text-soft">{p.rows.map((x: any) => <li key={x.plant_id}>{s(x.plant)}: {fmt(x.units)}</li>)}</ul>}
    {one && <Way from={s(w.plant)} to={r.destination.name} km={Math.round(o.distance_km)} days={w.transit_days} t={t} />}
    <dl className="grid grid-cols-2 gap-4 mt-7"><div><dt className="text-muted">{t('c_cost')}</dt><dd className="font-display text-figure text-ink"><Money v={p.landed} /></dd></div><div><dt className="text-muted">{t('c_there')}</dt><dd className="font-display text-section text-ink">{new Date(p.delivery_date + 'T00:00:00').toLocaleDateString(lang === 'hi' ? 'hi-IN' : 'en-GB', { day: 'numeric', month: 'long' })}</dd></div></dl>
    <Feasible f={r.feasibility} className="mt-6" /><DataAge f={r.freshness} className="mt-4" />{r.status === 'feasible' && <p className="text-sm text-warn mt-3">{r.solver.text}</p>}
    <h3 className="text-muted mt-6 mb-2">{t('s_why')}</h3><ul className="space-y-2 text-[1.0625rem] text-soft">{why.map(x => <li key={x} className="flex gap-2.5"><Check size={18} className="text-good mt-1 shrink-0" />{x}</li>)}{late.map((x: any) => <li key={x.plant_id} className="flex gap-2.5"><TriangleAlert size={18} className="text-warn mt-1 shrink-0" />{t('c_late', { p: s(x.plant), n: fmt((1 - x.on_time) * 100) })}</li>)}</ul>
    {r.options.length > 1 && <><h3 className="text-muted mt-7 mb-3">{t('c_all')}</h3><ul className="space-y-4">{r.options.map((x: any) => { const on = p.rows.some((y: any) => y.plant_id === x.plant_id), road = x.plan ? x.plan.freight + x.plan.handling : 0; return <li key={x.plant_id}><div className="flex justify-between gap-4"><span className={on ? 'text-ink font-medium' : 'text-soft'}>{s(x.plant)}</span><span className="text-soft tabular-nums">{x.plan ? inr(x.plan.landed) : t('c_full')}</span></div>
      {x.plan && <div className="mt-1.5 h-3.5 rounded-full bg-brand/10 overflow-hidden flex" style={{ opacity: on ? 1 : .6 }}><div className="h-full bg-brand transition-[width] duration-500" style={{ width: `${(x.plan.landed - road) / max * 100}%` }} /><div className="h-full bg-copper transition-[width] duration-500" style={{ width: `${road / max * 100}%` }} /></div>}</li> })}</ul>
      <p className="flex gap-5 text-sm text-muted mt-3"><span className="flex items-center gap-2"><i className="h-3 w-3 rounded-full bg-brand" />{t('c_making')}</span><span className="flex items-center gap-2"><i className="h-3 w-3 rounded-full bg-copper" />{t('c_transport')}</span></p></>}
    <Not r={r} t={t} />
    <details className="mt-5"><summary className="cursor-pointer text-accent py-1">What Was Checked, and What Was Not</summary><div className="mt-3"><Checks items={r.checks} /></div></details>
    <div className="mt-7 flex flex-wrap gap-3 items-center">{children}<Listen text={[head, `${t('c_cost')}: ${inr(p.landed)}`, `${t('c_there')}: ${dayIn(p.delivery_date, lang)}`, ...why]} /></div></section>
}
const Not = ({ r, t }: any) => { const no = r.excluded.filter((e: any) => e.stage === 'eligibility'), else_ = r.excluded.filter((e: any) => e.stage !== 'eligibility'); return <div className="text-sm text-muted mt-5 space-y-1">{no.length > 0 && <p>{t('c_not', { p: no.map((e: any) => shortPlant(e.plant)).join(', ') })}</p>}{else_.map((e: any) => <p key={e.plant_id}>{shortPlant(e.plant)}: {e.reasons[0]}</p>)}</div> }

/** The main question of the company: where should this be made? */
export default function Choose() {
  const { datasetId, products } = useApp(), me = useMe(), { lang, t } = useWords(), simple = usePrefs().view === 'simple', nav = useNavigate(), [params] = useSearchParams()
  const opt = useFetch<any>(datasetId ? `/api/allocation/options?dataset_id=${datasetId}` : null), cities: any[] = opt.data?.destinations ?? []
  const [prod, setProd] = useState<number | null>(Number(params.get('product')) || null), [qty, setQty] = useState(() => /^\d{1,9}$/.test(params.get('quantity') ?? '') ? params.get('quantity')! : '50000'), [city, setCity] = useState<number | 'all' | null>(Number(params.get('city')) || null), [within, setWithin] = useState(() => { const d = Math.round((+new Date((params.get('due') ?? '') + 'T00:00:00') - +new Date(addDays(null, 0) + 'T00:00:00')) / 864e5); return d >= 2 && d <= 730 ? d : 30 }), [goal, setGoal] = useState('landed')
  const [res, setRes] = useState<any>(null), [all, setAll] = useState<any[] | null>(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false), [more, setMore] = useState(false), [twin, setTwin] = useState<any>(null), [note, setNote] = useState(''), [sent, setSent] = useState<number | null>(null), turn = useRef(0), box = useRef<HTMLDivElement>(null), first = useRef(true)
  const n = Number(qty), ok = !!prod && city != null && Number.isInteger(n) && n > 0 && !!datasetId
  const body = (d: number) => ({ dataset_id: datasetId, product_id: prod, destination_id: d, quantity: n, start_date: addDays(null, 1), due_date: addDays(null, within), objective: goal })
  useEffect(() => {
    const id = ++turn.current; setSent(null); setTwin(null); setErr(''); setMore(false)
    if (!ok) { setRes(null); setAll(null); setBusy(false); return }
    setBusy(true)
    const go = setTimeout(async () => { try {
      if (city === 'all') { const x = await Promise.all(cities.map(async c => ({ c, r: await api('/api/allocation/evaluate', { body: body(c.id) }) }))); if (id === turn.current) { setAll(x); setRes(null) } }
      else { const x = await api('/api/allocation/evaluate', { body: body(city as number) }); if (id === turn.current) { setRes(x); setAll(null) } }
      if (id === turn.current && first.current && innerWidth < 1024) { first.current = false; setTimeout(() => box.current?.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' }), 60) }
    } catch (e: any) { if (id === turn.current) { setErr(e.message); setRes(null); setAll(null) } } finally { if (id === turn.current) setBusy(false) } }, 250)
    return () => clearTimeout(go)
  }, [prod, qty, city, within, goal, datasetId, ok, cities.length])
  const send = async (separate = false) => { setBusy(true); setErr(''); try { const o = await api('/api/orders', { body: { ...body(city as number), separate, note: separate ? note.trim() : null } }); setSent(o.id); setTwin(null) } catch (e: any) { if (e.code === 'duplicate_proposal') setTwin(e.details); else setErr(e.message) } finally { setBusy(false) } }
  const best = (r: any) => r.plan ? r.plan.rows.map((x: any) => shortPlant(x.plant)).join(' + ') : null
  return <div><PageTitle extra={t('c_sub')} className="mb-6">{t('c_title')}</PageTitle>
    {opt.error && <ErrorBox message={opt.error} />}
    <div className="grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)] gap-8 items-start"><div className="space-y-8">
      <Ask n={1} t={t('c_what')}><div className="grid sm:grid-cols-2 gap-2.5">{products.map((p: any) => <button key={p.id} type="button" aria-pressed={prod === p.id} className={pick(prod === p.id)} onClick={() => setProd(p.id)}>{p.name}</button>)}</div></Ask>
      <Ask n={2} t={t('c_many')}><div className="flex flex-wrap gap-2.5">{AMOUNTS.map(a => <button key={a} type="button" aria-pressed={n === a} className={pick(n === a)} onClick={() => setQty(String(a))}>{fmt(a)}</button>)}<label className="sr-only" htmlFor="cq">{t('c_other')}</label><Input id="cq" type="number" min={1} inputMode="numeric" className="w-36 !rounded-2xl !text-base !py-3" value={qty} onChange={e => setQty(e.target.value)} /></div>{!(Number.isInteger(n) && n > 0) && <p className="text-bad mt-2">{t('c_whole')}</p>}</Ask>
      <Ask n={3} t={t('c_where')}><div className="flex flex-wrap gap-2.5">{cities.map(c => <button key={c.id} type="button" aria-pressed={city === c.id} className={pick(city === c.id)} onClick={() => setCity(c.id)}>{c.name}</button>)}{cities.length > 1 && <button type="button" aria-pressed={city === 'all'} className={pick(city === 'all')} onClick={() => setCity('all')}>{t('c_every')}</button>}</div></Ask>
      <Ask n={4} t={t('c_when')}><div className="flex flex-wrap gap-2.5">{WHEN.map(([d, k]) => <button key={d} type="button" aria-pressed={within === d} className={pick(within === d)} onClick={() => setWithin(d)}>{t(k)}</button>)}{!WHEN.some(([d]) => d === within) && <span className={pick(true)}>{dayIn(addDays(null, within), lang)}</span>}</div></Ask>
      <Ask n={5} t={t('c_goal')}><div className="flex flex-wrap gap-2.5">{GOALS.map(([k, l]) => <button key={k} type="button" aria-pressed={goal === k} className={pick(goal === k)} onClick={() => setGoal(k)}>{t(l)}</button>)}</div></Ask></div>
      <div ref={box} className="lg:sticky lg:top-28 scroll-mt-24" aria-busy={busy}>{err && <div className="mb-4"><ErrorBox message={err} /></div>}
        <div className={`transition-opacity duration-200 ${busy && (res || all) ? 'opacity-50' : ''}`}>
        {res ? <Answer r={res} goal={goal} t={t} lang={lang}>{res.plan ? twin ? <Duplicate found={twin} reference={note} setReference={setNote} separate={() => send(true)} close={() => setTwin(null)} busy={busy} /> : sent ? <p role="status" className="text-good text-lg w-full">{t('c_sent')} <button type="button" className="underline cursor-pointer" onClick={() => nav('/approvals')}>{t('open')}</button></p> : me.actions.includes('submit_orders') && <button type="button" disabled={busy} onClick={() => send()} className="press rounded-full solid font-semibold px-6 py-3.5 cursor-pointer disabled:opacity-60">{t('c_use')}</button>
            : res.earliest_full_delivery && <button type="button" className="press rounded-full solid font-semibold px-6 py-3.5 mt-5 cursor-pointer" onClick={() => setWithin(Math.ceil((+new Date(res.earliest_full_delivery + 'T00:00:00') - +new Date(addDays(null, 0) + 'T00:00:00')) / 864e5))}>{t('c_later', { d: dayIn(res.earliest_full_delivery, lang) })}</button>}</Answer>
          : all ? <section className="glass rounded-panel p-6 md:p-8" aria-live="polite"><h2 className="font-display text-figure text-ink mb-4">{t('c_bycity')}</h2><ul className="divide-y divide-line">{all.map(({ c, r }) => <li key={c.id}><button type="button" onClick={() => setCity(c.id)} className="press w-full flex items-center gap-4 py-3.5 text-left cursor-pointer"><MapPin size={20} className="text-muted shrink-0" /><span className="flex-1 text-soft">{c.name}</span><span className="text-right"><span className="block text-lg text-ink">{best(r) ?? t('c_no1')}</span>{r.plan && <span className="block text-sm text-muted">{inr(r.plan.landed)}</span>}</span></button></li>)}</ul></section>
          : <section className="glass rounded-panel p-8 md:p-12 text-center text-soft"><span className="lens h-16 w-16 rounded-full grid place-items-center mx-auto text-ink">{busy ? <Loader2 size={28} className="animate-spin" /> : <Factory size={28} />}</span><p className="text-lg mt-5">{t(busy ? 'c_wait' : 'c_hint')}</p></section>}</div>
        {res && <div className="mt-4"><button type="button" aria-expanded={more} onClick={() => setMore(!more)} className="text-accent text-lg py-2 inline-flex items-center gap-1.5 cursor-pointer">{t(more ? 'hide' : 'c_calc')}<ChevronDown size={18} className={`transition-transform ${more ? 'rotate-180' : ''}`} /></button></div>}</div></div>
    {res && more && <div className="mt-8">{lang === 'hi' && simple && <p className="text-muted mb-4">{t('en_only')}</p>}<AllocationResult r={res} /></div>}
  </div>
}
