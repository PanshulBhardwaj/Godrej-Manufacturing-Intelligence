import { ReactNode } from 'react'
import { Check, CircleDashed, Loader2, Minus, X } from 'lucide-react'
import { Badge } from './ui'
import { inr, took } from '../lib'

export const RUN: Record<string, [string, 'slate' | 'green' | 'amber' | 'red' | 'navy']> = {
  queued: ['Waiting to start', 'slate'], starting: ['Starting', 'navy'], running: ['Running', 'navy'], succeeded: ['Completed', 'green'], partial: ['Completed with warnings', 'amber'], failed: ['Failed', 'red'], cancelled: ['Stopped', 'slate'],
}
/** The state in words. "Starting" is a run that has been picked up but whose first step has not begun. */
export const stateOf = (r: any) => RUN[r.status === 'running' && r.steps && r.steps.every((s: any) => s.status === 'waiting') ? 'starting' : r.status]
export const RunBadge = ({ s, r }: { s: string; r?: any }) => { const [t, tone] = r ? stateOf(r) : RUN[s]; return <Badge tone={tone}>{t}</Badge> }
export const active = (s?: string) => s === 'queued' || s === 'running'

const STEP: Record<string, string> = { waiting: 'Waiting', running: 'Running', ok: 'Done', failed: 'Failed', skipped: 'Not reached', not_needed: 'Not needed' }
const Icon = ({ s }: { s: string }) => s === 'running' ? <Loader2 size={16} className="animate-spin text-purple" /> : s === 'ok' ? <Check size={16} className="text-good" /> : s === 'failed' ? <X size={16} className="text-bad" /> : s === 'waiting' ? <CircleDashed size={16} className="text-dim" /> : <Minus size={16} className="text-dim" />
const KIND: Record<string, string> = { calculation: 'Calculation', check: 'Check', reasoning: 'AI', action: 'Action' }

/** Steps grouped by what they wait for: one row per stage, and steps in the same row can run at the same time. */
export function stages(steps: any[]): any[][] {
  const depth: Record<string, number> = {}
  steps.forEach(s => { depth[s.key] = Math.max(-1, ...(s.depends_on || []).map((d: string) => depth[d] ?? -1)) + 1 })
  const out: any[][] = []
  steps.forEach(s => (out[depth[s.key]] ||= []).push(s))
  return out
}

/** `live` shows recorded results; without it, this is a plain picture of the workflow. */
export function Flow({ steps, live }: { steps: any[]; live?: boolean }) {
  return <ol className="space-y-2">{stages(steps).map((row, i) => <li key={i} className="grid grid-cols-[1.75rem_1fr] gap-3">
    <div className="flex flex-col items-center"><span className="h-7 w-7 rounded-full border border-line bg-card2 grid place-items-center text-xs text-soft">{i + 1}</span><span className="flex-1 w-px bg-line mt-1" /></div>
    <div className={`grid gap-2 pb-2 ${row.length > 1 ? 'sm:grid-cols-2 xl:grid-cols-3' : ''}`}>
      {row.map(s => <div key={s.key} className={`rounded-2xl border p-3 transition-colors duration-300 ${live && s.status === 'running' ? 'border-purple/70 bg-purple/10' : live && s.status === 'failed' ? 'border-bad/50' : 'border-line bg-black/20'}`}>
        <div className="flex items-start gap-2">{live && <span className="mt-0.5" title={STEP[s.status]}><Icon s={s.status} /><span className="sr-only">{STEP[s.status]}</span></span>}<span className="text-sm text-ink flex-1">{s.label}</span>{live && s.duration_ms != null && s.status === 'ok' && <span className="text-xs text-muted">{took(s.duration_ms)}</span>}</div>
        <p className="text-xs text-muted mt-1">{s.actor}{s.kind !== 'calculation' && ` · ${KIND[s.kind]}`}{!live && s.optional && ' · optional'}{live && s.attempts > 1 && ` · ${s.attempts} tries`}</p>
        {live && s.summary && s.status === 'ok' && <p className="text-xs text-soft mt-1.5">{s.summary}</p>}
        {live && s.error && <p className={`text-xs mt-1.5 ${s.status === 'failed' ? 'text-bad' : 'text-muted'}`}>{s.error}</p>}
      </div>)}</div></li>)}</ol>
}

export const byWhom = (r: any) => r.trigger === 'manual' ? 'A person' : r.trigger === 'schedule' ? 'Schedule' : 'An event'
export const Money = ({ v }: { v: number | null | undefined }) => v == null || Math.round(v) === 0 ? null : <span className={v < 0 ? 'text-orange' : 'text-good'}>{inr(Math.abs(v))} a month</span>
export const Lines = ({ title, items }: { title: string; items?: ReactNode[] }) => !items?.length ? null : <div><h3 className="text-sm font-medium text-ink">{title}</h3><ul className="mt-1.5 space-y-1 text-sm text-soft">{items.map((x, i) => <li key={i}>{x}</li>)}</ul></div>
