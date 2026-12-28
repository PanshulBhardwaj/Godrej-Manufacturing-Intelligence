import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, Loader2 } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from './session'
import { api, day, inr, usePoll, when } from '../lib'
import { RunList } from './runs'
import { Badge, Btn, ErrorBox } from './ui'

const ALL = ['plant_performance', 'profit_leakage', 'stock_watch', 'sustainability', 'manpower_cost', 'data_quality', 'decision_tracking']

/** The newest result of every check, under Automation centre. Everything here comes from finished runs; with none, it says so. */
export default function Briefing() {
  const { datasetId } = useApp(), me = useMe()
  const [started, setStarted] = useState<{ ds: number; ids: number[] } | null>(null), [shown, setShown] = useState<{ ds: number; ids: number[] } | null>(null), [err, setErr] = useState('')
  const { data: b, error } = usePoll<any>(datasetId ? `/api/briefing?dataset_id=${datasetId}` : null, () => started ? 1500 : 60000)
  if (error || !b) return null
  const left = started && started.ds === datasetId ? started.ids.filter(i => Math.max(b.plants?.run_id ?? 0, 0) !== i && b.profit?.run_id !== i && !b.watch.some((w: any) => w.run_id === i)).length : 0
  if (started && !left) setTimeout(() => setStarted(null), 0)
  const start = async () => { setErr(''); try { const rs = await Promise.all(ALL.filter(k => k !== 'manpower_cost' || me.data.includes('workforce')).map(k => api(`/api/automations/${k}/run`, { body: { dataset_id: datasetId } }))); const x = { ds: datasetId!, ids: rs.map((r: any) => r.id) }; setStarted(x); setShown(x); setTimeout(() => setStarted(null), 60000) } catch (e: any) { setErr(e.message) } }
  const may = me.actions.includes('run_automations'), none = !b.plants && !b.profit && !b.watch.length, w = b.work
  const Part = ({ t, r }: { t: string; r: any }) => r && <div>
    <div className="flex items-center gap-2 text-xs text-muted">{t}<span>{when(r.finished_at)}</span></div><p className="mt-1 text-ink">{r.headline}</p>{r.period && <p className="mt-1 text-xs text-muted">From records up to {day(r.period[1])}</p>}
    {r.new.length > 0 && <ul className="mt-2 space-y-1 text-sm text-soft">{r.new.map((x: string) => <li key={x} className="flex gap-2"><span className="mt-0.5"><Badge tone="amber">New</Badge></span>{x}</li>)}</ul>}
    {r.comments.map((x: string) => <p key={x} className="mt-2 text-sm text-soft"><Badge>AI</Badge> {x}</p>)}
    <Link className="inline-block mt-2 text-sm text-accent underline" to={`/automations/runs/${r.run_id}`}>Read the full report</Link></div>
  const Fig = ({ to, v, l, warn }: any) => <Link to={to} className="group block"><span className={`font-display text-[1.7rem] leading-none ${warn ? 'text-warn' : 'text-ink'}`}>{v}</span><span className="block text-xs text-muted mt-1.5 group-hover:text-ink">{l}</span></Link>
  return <section aria-label="Latest results" className="rounded-3xl glass p-6 mb-5">
    <div className="flex items-center justify-between gap-3 flex-wrap"><h2 className="font-display text-[1.8rem] leading-tight text-ink">Latest results</h2>
      <span className="flex items-center gap-3 text-xs text-muted">{b.next_run_at && <>Next automatic check {when(b.next_run_at)}</>}{!none && may && <Btn kind="ghost" onClick={start} disabled={left > 0}>{left > 0 && <Loader2 size={14} className="animate-spin" />}{left > 0 ? `Checking, ${left} left` : 'Check again'}</Btn>}</span></div>
    {err && <div className="mt-3"><ErrorBox message={err} /></div>}
    {shown?.ds === datasetId && <div className="mt-4 -mb-3"><RunList ids={shown!.ids} title={left > 0 ? 'Checking now' : 'These checks just finished'} /></div>}
    {none ? <div className="mt-3 flex items-center gap-4 flex-wrap"><p className="text-sm text-soft max-w-2xl">No report has been made for this dataset yet. Reports are written automatically{b.next_run_at ? `, next at ${when(b.next_run_at)},` : ''} for your newest dataset, and whenever data is imported.{may && ' You can also make one now.'}</p>
      {may && <Btn onClick={start} disabled={left > 0}>{left > 0 && <Loader2 size={14} className="animate-spin" />}{left > 0 ? 'Working on it' : 'Make the briefing now'}</Btn>}</div> : <>
      <div className="mt-5 grid grid-cols-2 md:grid-cols-4 gap-x-6 gap-y-5 border-y border-line py-5"><Fig to="/approvals" v={b.waiting} l={`waiting for your approval${w.waiting_value ? `, worth ${inr(w.waiting_value)}` : ''}`} warn={b.waiting > 0} /><Fig to="/decisions" v={w.count} l={`being carried out${w.expected ? `, ${inr(w.expected)} expected` : ''}${w.overdue ? `, ${w.overdue} overdue` : ''}`} warn={w.overdue > 0} /><Fig to="/decisions" v={inr(w.achieved)} l={w.achieved == null ? 'no result recorded yet' : 'recorded as achieved'} /><Fig to="/automations" v={b.last_day.runs} l={`automatic checks in the last day${b.last_day.failed ? `, ${b.last_day.failed} failed` : ''}`} warn={b.last_day.failed > 0} /></div>
      <div className="mt-5 grid gap-6 lg:grid-cols-2 xl:grid-cols-3">
        <Part t="Plants" r={b.plants} /><Part t="Profit" r={b.profit} />
        <div className="lg:col-span-2 xl:col-span-1"><div className="text-xs text-muted">What to do next</div>
          {b.todo.length ? <ol className="mt-1 space-y-2">{b.todo.map((t: any, i: number) => <li key={i}><Link to={t.to} className="group flex gap-2 text-sm text-soft hover:text-ink"><span className="text-muted">{i + 1}.</span><span className="flex-1">{t.text}</span><ArrowRight size={15} className="mt-0.5 shrink-0 text-muted group-hover:text-ink" /></Link></li>)}</ol> : <p className="mt-1 text-sm text-soft">Nothing needs a decision.</p>}</div>
      </div>
      {b.watch.length > 0 && <ul className="mt-6 pt-2 border-t border-line divide-y divide-line">{b.watch.map((x: any) => <li key={x.key} className="py-3 grid md:grid-cols-[10rem_1fr_auto] gap-x-4 gap-y-1 text-sm items-baseline"><Link to={x.to} className="text-ink hover:underline">{x.label}</Link><span className="text-soft">{x.headline}</span><Link to={`/automations/runs/${x.run_id}`} className="text-xs text-accent underline">Report</Link></li>)}</ul>}</>}
    {b.plants?.period && <p className="mt-1 text-xs text-muted">Period studied: {day(b.plants.period[0])} to {day(b.plants.period[1])}.{b.data_type === 'simulated' && ' Simulated data.'}</p>}
  </section>
}
