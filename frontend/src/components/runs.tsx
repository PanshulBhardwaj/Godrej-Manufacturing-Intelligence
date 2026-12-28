import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ExternalLink, Loader2 } from 'lucide-react'
import { useApp } from '../ctx'
import { api, usePoll } from '../lib'
import { useMe } from './session'
import { Btn } from './ui'
import { RunBadge, active, stateOf } from './automation'

export const runPath = (id: number) => `/automations/runs/${id}`

/** Starts an automation and opens the page of that exact run, which shows progress and then the results. */
export function useStart() {
  const { datasetId } = useApp(), nav = useNavigate()
  const [busy, setBusy] = useState(''), [err, setErr] = useState('')
  const start = async (key: string, tab = false) => {
    setBusy(key); setErr('')
    const w = tab ? window.open('', '_blank') : null            // opened at the click, or the browser would block it
    try { const r = await api(`/api/automations/${key}/run`, { body: { dataset_id: datasetId } }); if (w) w.location.href = runPath(r.id); else nav(runPath(r.id), { state: { started: true, already: r.already_running } }) }
    catch (e: any) { w?.close(); setErr(e.message) } finally { setBusy('') }
  }
  return { start, busy, err }
}

export function RunButton({ k, s, label = 'Run now', kind = 'primary' }: { k: string; s: ReturnType<typeof useStart>; label?: string; kind?: 'primary' | 'ghost' }) {
  if (!useMe().actions.includes('run_automations')) return null
  return <span className="inline-flex items-center gap-1"><Btn kind={kind} disabled={!!s.busy} onClick={() => s.start(k)}>{s.busy === k && <Loader2 size={14} className="animate-spin" />}{s.busy === k ? 'Starting' : label}</Btn>
    <button type="button" aria-label="Run and open in a new tab" title="Run and open in a new tab" disabled={!!s.busy} onClick={() => s.start(k, true)} className="h-9 w-9 grid place-items-center rounded-full border border-line bg-card2 text-soft hover:border-accent/50 cursor-pointer disabled:text-dim"><ExternalLink size={14} /></button></span>
}

function One({ id }: { id: number }) {
  const { data: r } = usePoll<any>(`/api/automation-runs/${id}`, x => !x || active(x.status) ? 900 : null)
  if (!r) return <li className="py-2.5 text-sm text-muted">Starting</li>
  const now = r.steps.filter((s: any) => s.status === 'running').map((s: any) => s.label), done = r.steps.filter((s: any) => ['ok', 'not_needed'].includes(s.status)).length
  return <li className="py-3 flex items-start gap-3 flex-wrap text-sm"><span className="flex-1 min-w-[14rem]"><Link className="text-ink hover:underline" to={runPath(id)}>{r.name}</Link><span className="block text-xs text-muted mt-0.5">{active(r.status) ? `${now.join(' and ') || stateOf(r)[0]}. ${done} of ${r.steps.length} steps done.` : r.headline || r.error}</span></span><RunBadge s={r.status} r={r} />{!active(r.status) && <Link className="text-accent underline" to={runPath(id)}>Open results</Link>}</li>
}

/** Follows several runs that were started together. Every line links to its own results. */
export const RunList = ({ ids, title = 'Started just now' }: { ids: number[]; title?: string }) => !ids.length ? null :
  <section aria-label={title} aria-live="polite" className="rounded-3xl border border-purple/50 bg-purple/[.07] px-5 py-4 mb-5"><h2 className="font-display text-xl text-ink">{title}</h2><ul className="divide-y divide-line mt-1">{ids.map(i => <One key={i} id={i} />)}</ul><Link to="/automations" className="inline-block text-accent underline mt-2 text-sm">Run all checks at once</Link></section>
