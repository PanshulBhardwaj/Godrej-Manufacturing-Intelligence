import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, ChevronDown, Loader2, Play, RotateCw, Settings } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { ErrorBox, Spinner } from '../components/ui'
import { runPath } from '../components/runs'
import { api, inr, usePoll, when } from '../lib'
import { Info } from '../components/info'
import { PageTitle } from '../components/page'

const TONE: Record<string, string> = { 'Act soon': 'border border-bad/60 text-bad', 'Hurts customers': 'border border-warn/60 text-warn', 'Got worse': 'border border-warn/60 text-warn', 'Could save money': 'border border-good/60 text-good' }

/** One button for every check. The few results that matter come first, the rest opens on request. */
export default function CheckAll() {
  const { datasetId } = useApp(), may = useMe().actions.includes('run_automations')
  const { data: d, error, reload } = usePoll<any>(datasetId ? `/api/automation-check?dataset_id=${datasetId}` : null, x => x?.state === 'running' ? 900 : 15000)
  const [open, setOpen] = useState(false), [busy, setBusy] = useState(false), [err, setErr] = useState('')
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  const run = async () => { setBusy(true); setErr(''); try { await api('/api/automation-check', { body: { dataset_id: datasetId } }); reload() } catch (e: any) { setErr(e.message) } finally { setBusy(false) } }
  const going = d.state === 'running' || busy, results = d.top.length > 0 || d.rest.some((r: any) => r.run_id)
  return <div>
    <header className="flex flex-wrap items-center gap-x-8 gap-y-5"><div className="flex-1 min-w-[16rem]"><PageTitle className="" extra={`One press runs all ${d.total} checks. They may suggest actions; only a person approves them.`} /></div>
      {may && <button type="button" onClick={run} disabled={going || !d.worker_running} className="press solid rounded-xl px-7 h-14 text-lg font-semibold inline-flex items-center gap-3 cursor-pointer disabled:cursor-default disabled:opacity-80">{going ? <Loader2 size={22} className="animate-spin" /> : d.state === 'never' ? <Play size={22} /> : <RotateCw size={22} />}{going ? 'Checking' : d.state === 'never' ? 'Run All Checks' : 'Run All Again'}</button>}</header>
    <div className="mt-6 space-y-4">{err && <ErrorBox message={err} />}{!d.worker_running && <ErrorBox message="Automatic work is switched off on this server, so no check can start (AUTOMATION_WORKER)." />}</div>

    {going && <section role="status" className="glass rounded-panel p-6 mt-2"><p className="text-xl text-ink">{d.state === 'running' ? `${d.done} of ${d.total} checks done` : 'Starting'}</p><div className="h-3 rounded-full bg-brand/10 overflow-hidden mt-4" aria-hidden><div className="h-full rounded-full bg-brand transition-[width] duration-500" style={{ width: `${d.state === 'running' ? d.done / d.total * 100 : 0}%` }} /></div>{d.now.length > 0 && <p className="text-soft mt-3">Now: {d.now.join(' and ')}</p>}</section>}

    {!going && !results && <p className="glass rounded-panel p-8 mt-2 text-xl text-soft">No check has run on these records yet.</p>}
    {!going && results && <>
      {d.failed.length > 0 && <div className="mb-4 space-y-3">{d.failed.map((f: any) => <ErrorBox key={f.run_id} message={`${f.name} could not finish: ${f.error}`} />)}</div>}
      <section><div className="flex flex-wrap items-center gap-x-2 gap-y-1 mb-4"><h2 className="font-display text-section text-ink">{d.top.length ? 'Look at These First' : 'Nothing Needs Your Attention'}</h2>{d.top.length > 0 && <Info>{d.rule}</Info>}<span className="flex-1" />{d.finished_at && <span className="text-sm text-muted">Checked {when(d.finished_at)}</span>}</div>
        <ol className="space-y-3">{d.top.map((t: any, i: number) => <li key={t.key}><Link to={runPath(t.run_id)} className="press glass rounded-panel p-5 md:p-6 flex gap-4 md:gap-6"><span className={`h-10 w-10 rounded-full grid place-items-center shrink-0 font-medium ${i ? 'lens text-ink' : 'solid'}`}>{i + 1}</span>
          <span className="flex-1 min-w-0"><span className="flex flex-wrap items-center gap-2"><span className={`rounded-full px-3 py-0.5 text-sm font-medium ${TONE[t.label] ?? 'bg-brand/15 text-ink'}`}>{t.label}</span>{t.new && <span className="rounded-full px-3 py-0.5 text-sm border border-brand/30 text-ink">New</span>}</span>
            <span className="block text-xl text-ink leading-snug mt-2.5">{t.title}</span>{t.per_month != null && <span className="block text-lg text-soft mt-1">About {inr(Math.abs(t.per_month))} a month. Estimate, not proven.</span>}{t.text && <span className="block text-soft mt-1">{t.text}</span>}{t.action && <span className="block text-ink mt-2.5"><span className="text-muted">What to do: </span>{t.action}</span>}
            <span className="inline-flex items-center gap-1.5 text-accent font-medium mt-3">{t.others > 0 ? `See this and ${t.others} more` : 'See why'}<ArrowRight size={18} aria-hidden /></span></span></Link></li>)}</ol></section></>}

    {!going && <section className="mt-8"><button type="button" aria-expanded={open} aria-controls="rest" onClick={() => setOpen(!open)} className="press glass rounded-panel w-full px-6 py-4 text-lg text-ink flex items-center justify-center gap-2 cursor-pointer">{open ? 'Hide Details' : 'View More Details'}<ChevronDown size={20} className={`transition-transform duration-200 ${open ? 'rotate-180' : ''}`} aria-hidden /></button>
      {open && <div id="rest" className="mt-4"><ul className="glass rounded-panel divide-y divide-line overflow-hidden">{d.rest.map((r: any) => <li key={r.key}><Link to={r.run_id ? runPath(r.run_id) : `/automations/${r.key}`} className="press flex items-center gap-4 px-5 md:px-6 py-4 hover:bg-brand/5"><span className="flex-1 min-w-0"><span className="text-ink text-lg">{r.name}</span>{!r.on && <span className="text-sm text-muted ml-2">switched off</span>}<span className="block text-soft leading-snug mt-0.5">{r.headline ?? (r.needs_order ? 'Runs when an order arrives.' : r.report ? 'A report. It follows its own schedule.' : 'Has not run on these records yet.')}</span></span><ArrowRight size={18} className="text-dim shrink-0" aria-hidden /></Link></li>)}</ul>
        <p className="mt-5 flex flex-wrap gap-x-6 gap-y-2 text-accent"><Link className="inline-flex items-center gap-2 py-2" to="/automations?tab=all"><Settings size={18} aria-hidden />Run or Set Up One Check</Link><Link className="py-2" to="/automations?tab=history">History</Link><Link className="py-2" to="/approvals">Approvals</Link></p></div>}</section>}
  </div>
}
