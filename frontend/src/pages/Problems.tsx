import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ArrowRight, ClipboardCheck } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { AREA, areaWord, Back, Bar, Dots, Lamp, Listen } from '../components/simple'
import { ErrorBox, Spinner } from '../components/ui'
import { dayIn, useWords } from '../prefs'
import { api, shortPlant, useFetch } from '../lib'

const PAGE: Record<string, string> = { delivery: '/root-cause?tab=Late orders', quality: '/root-cause?tab=Rejects', machines: '/root-cause?tab=Downtime', cost: '/profit?details=1', output: '/rankings?details=1' }
const KIND: Record<string, string> = { delivery: 'deliveries', quality: 'inspections', machines: 'downtime' }
const Step = ({ n, title, children }: { n: number; title: string; children: any }) => <section className="glass rounded-[1.75rem] p-6 md:p-8"><h2 className="flex items-center gap-3 text-lg text-soft mb-5"><span className="lens h-9 w-9 rounded-full grid place-items-center text-ink font-medium" aria-hidden>{n}</span>{title}</h2>{children}</section>

function Why({ plant, area }: { plant: string; area: string }) {
  const { datasetId } = useApp(), me = useMe(), nav = useNavigate(), { lang, t } = useWords(), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const { data: w, error } = useFetch<any>(datasetId ? `/api/simple/why/${plant}?area=${area}&dataset_id=${datasetId}&lang=${lang}` : null)
  if (error) return <><Back to="/problems">{t('problems')}</Back><ErrorBox message={error} /></>
  if (!w) return <Spinner />
  const good = w.light === 'good', cost = area === 'cost', bad = area === 'output' ? 100 - w.value : w.value, rest = 100 - w.reasons.reduce((s: number, r: any) => s + r.of100, 0) - (w.missing?.of100 ?? 0)
  const start = async () => { setBusy(true); setErr(''); try { const i = await api(`/api/investigations?dataset_id=${datasetId}&plant_ids=${plant}`, { body: { finding: w.finding } }); nav(`/investigations/${i.id}`) } catch (e: any) { setErr(e.message); setBusy(false) } }
  const max = Math.max(w.value, 100)
  return <div className="max-w-3xl mx-auto space-y-5"><Back to="/problems">{t('problems')}</Back>
    <header className="flex flex-wrap items-center gap-4 !mt-0"><Lamp l={w.light} big /><div className="flex-1 min-w-[13rem]"><p className="text-lg text-soft">{shortPlant(w.plant)}</p><h1 className="font-display text-[2.1rem] md:text-[2.7rem] leading-tight text-ink">{good ? `${t(areaWord(area))}: ${t('good')}` : w.title}</h1></div>
      <Listen text={[shortPlant(w.plant), good ? t('good') : w.title, w.text, w.others_text, ...w.reasons.map((r: any) => `${r.name}: ${Math.round(r.of100)} / 100`), w.missing?.text, ...w.facts, `${t('s_do')}: ${w.do}`]} /></header>
    <Step n={1} title={t('s_what')}><p className="font-display text-[1.7rem] md:text-[2rem] leading-snug text-ink">{w.text}</p>
      <div className="mt-6">{cost ? <div className="space-y-5"><Bar label={t('normal')} share={100 / max * 100} strong="bg-white/40" right="100%" /><Bar label={t('here')} share={w.value / max * 100} strong={good ? 'bg-good' : 'bg-bad'} right={`${Math.round(w.value)}%`} /></div>
        : <div className={w.others == null ? 'max-w-xs' : `grid gap-6 md:gap-10 max-w-xl ${w.per === 1000 ? 'sm:grid-cols-2' : 'grid-cols-2 keep'}`}><figure><Dots n={bad} per={w.per} label={w.text} color={good ? '#34c77b' : w.light === 'watch' ? '#f5b342' : '#ff7a70'} /><figcaption className="text-soft mt-2">{t('here')}</figcaption></figure>{w.others != null && <figure><Dots n={w.others} per={w.per} color="#c9c9d6" label={w.others_text} /><figcaption className="text-soft mt-2">{w.others_text}</figcaption></figure>}</div>}</div></Step>
    <Step n={2} title={t('s_why')}>{w.reasons.length > 0 && <div className="space-y-4 mb-5">{w.reasons.map((r: any) => <Bar key={r.name} label={r.name} share={r.of100} right={`${Math.round(r.of100)} / 100`} />)}{rest >= 1 && <Bar label={t('other')} share={rest} strong="bg-white/35" right={`${Math.round(rest)} / 100`} />}{w.missing && <Bar label={t('nobody')} share={w.missing.of100} strong="hatch bg-white/15" right={`${Math.round(w.missing.of100)} / 100`} />}</div>}
      <ul className="space-y-1.5 text-lg text-soft">{w.facts.map((f: string) => <li key={f}>{f}</li>)}</ul>{w.from && <p className="text-sm text-muted mt-4">{t('from', { a: dayIn(w.from, lang), b: dayIn(w.to, lang) })}</p>}</Step>
    <Step n={3} title={t('s_do')}><p className="font-display text-[1.5rem] md:text-[1.8rem] leading-snug text-ink">{w.do}</p>{err && <div className="mt-4"><ErrorBox message={err} /></div>}
      <div className="mt-6 flex flex-wrap items-center gap-3">
        {!w.loaded && KIND[area] && me.pages.includes('/data') && <Link to={`/data?tab=reasons&kind=${KIND[area]}`} className="press rounded-full bg-white text-black font-medium px-6 py-3.5">{t('add_reasons')}</Link>}
        {w.investigation ? <Link to={`/investigations/${w.investigation}`} className="press rounded-full bg-white text-black font-medium px-6 py-3.5 inline-flex items-center gap-2"><ClipboardCheck size={18} />{t('running')}</Link>
          : w.finding && w.loaded && !good && me.actions.includes('investigate') && <button type="button" disabled={busy} onClick={start} className="press rounded-full bg-white text-black font-medium px-6 py-3.5 inline-flex items-center gap-2 cursor-pointer disabled:opacity-60"><ClipboardCheck size={18} />{t('start')}</button>}
        <Link to={PAGE[area]} className="press glass rounded-full px-6 py-3.5 text-soft">{t('details')}</Link></div>
      {w.finding && w.loaded && !good && !w.investigation && <p className="text-sm text-muted mt-4">{t('start_note')}</p>}</Step></div>
}

export default function Problems() {
  const { plant, area } = useParams(), { datasetId } = useApp(), { lang, t } = useWords(), [only, setOnly] = useState<number | null>(null)
  const { data: d, error } = useFetch<any>(datasetId && !plant ? `/api/simple?dataset_id=${datasetId}&lang=${lang}` : null)
  if (plant && area) return <Why key={plant + area} plant={plant} area={area} />
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  const list = d.problems.filter((p: any) => !only || p.plant_id === only), pick = (on: boolean) => `press rounded-full px-5 py-2.5 cursor-pointer ${on ? 'lens text-ink font-medium' : 'text-soft'}`
  return <div className="max-w-4xl mx-auto"><h1 className="font-display text-[2.2rem] md:text-[3rem] leading-tight text-ink mb-5">{d.problems.length ? t('problems_t') : t('no_problems')}</h1>
    {d.problems.length > 0 && <div className="flex flex-wrap gap-1 mb-5" role="group" aria-label={t('plants')}><button className={pick(!only)} aria-pressed={!only} onClick={() => setOnly(null)}>{t('which_all')}</button>{d.plants.filter((p: any) => d.problems.some((x: any) => x.plant_id === p.id)).map((p: any) => <button key={p.id} className={pick(only === p.id)} aria-pressed={only === p.id} onClick={() => setOnly(p.id)}>{shortPlant(p.name)}</button>)}</div>}
    <ul className="space-y-3">{list.map((p: any) => { const I = AREA[p.area]; return <li key={p.plant_id + p.area}><Link to={`/problems/${p.plant_id}/${p.area}`} className="press glass rounded-[1.5rem] px-5 py-4 flex items-center gap-4"><I size={26} className="text-soft shrink-0" aria-hidden /><span className="flex-1 min-w-0"><span className="block text-muted">{shortPlant(p.plant)}</span><span className="block text-xl text-ink">{p.title}</span><span className="block text-soft">{p.text}</span></span><Lamp l={p.light} /><span className="sr-only">{t(p.light)}</span><ArrowRight size={18} className="text-dim shrink-0" /></Link></li> })}</ul></div>
}
