import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge, Btn, Card, Empty, ErrorBox, Field, Input, Select, Spinner, Stat } from '../components/ui'
import { Term } from '../components/help'
import { api, day, fmt, inr, pct, useFetch } from '../lib'

const TONE: Record<string, any> = { proposed: 'amber', deferred: 'slate', needs_analysis: 'navy', approved: 'navy', in_progress: 'navy', completed: 'green', rejected: 'red', cancelled: 'slate', closed: 'slate', superseded: 'slate' }
const VERB: Record<string, string> = { approved: 'Approve', rejected: 'Reject', deferred: 'Defer', needs_analysis: 'Ask for more analysis', in_progress: 'Start work', completed: 'Record outcome', cancelled: 'Cancel', closed: 'Close', superseded: 'Replaced by another' }
const BASIS: Record<string, string> = { finance: 'Confirmed by finance', calculated: 'Calculated from records', estimate: 'Estimate' }
const label = (s: string) => s.replace('_', ' ')
const Item = ({ l, children }: any) => <div><dt className="text-xs text-muted">{l}</dt><dd className="text-soft">{children ?? '–'}</dd></div>

function Result({ d, onDone }: { d: any; onDone: () => void }) {
  const o = d.outcome, [f, setF] = useState({ started_on: o.started_on ?? '', actual_co2_kg: o.actual_co2_kg ?? '', expected_co2_kg: o.expected_co2_kg ?? '', basis: o.basis ?? '', difference_reason: o.difference_reason ?? '' })
  const [open, setOpen] = useState(false), [m, setM] = useState<any>(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const done = d.status === 'completed', go = async (x: () => Promise<any>) => { setBusy(true); setErr(''); try { await x() } catch (e: any) { setErr(e.message) } finally { setBusy(false) } }
  const save = () => go(async () => { const b: any = { started_on: f.started_on || null, expected_co2_kg: f.expected_co2_kg === '' ? null : Number(f.expected_co2_kg) }; if (done) Object.assign(b, { actual_co2_kg: f.actual_co2_kg === '' ? null : Number(f.actual_co2_kg), basis: f.basis || null, difference_reason: f.difference_reason || null }); await api(`/api/decisions/${d.id}/outcome`, { body: b }); onDone() })
  const I = (k: keyof typeof f, l: string, type = 'text') => <Field id={`r${d.id}-${k}`} label={l}><Input id={`r${d.id}-${k}`} type={type} step="any" value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} /></Field>
  const x = m ?? o.evaluation
  return <div className="rounded-2xl border border-line p-4 space-y-3"><div className="flex flex-wrap items-center gap-2"><h3 className="text-sm font-medium text-ink flex-1">Result</h3><Btn kind="ghost" disabled={busy} onClick={() => go(async () => setM(await api(`/api/decisions/${d.id}/measure`)))}>Compare before and after</Btn><Btn kind="ghost" expanded={open} onClick={() => setOpen(!open)}>{done ? 'Add details' : 'Set the start date'}</Btn></div>
    {err && <ErrorBox message={err} />}
    {x && <p className="text-sm text-soft">{x.text ?? x.why}{x.caution && <span className="block text-xs text-muted mt-1">{x.caution}</span>}</p>}
    {open && <div className="flex flex-wrap items-end gap-3">{I('started_on', 'Change took effect on', 'date')}{I('expected_co2_kg', 'Expected CO₂ saved (kg)', 'number')}{done && <>{I('actual_co2_kg', 'Actual CO₂ saved (kg)', 'number')}<Field id={`r${d.id}-basis`} label="How sure is the figure?"><Select id={`r${d.id}-basis`} value={f.basis} onChange={e => setF({ ...f, basis: e.target.value })}><option value="">Not stated</option>{Object.entries(BASIS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>{I('difference_reason', 'Why it differs from the plan')}</>}<Btn onClick={save} disabled={busy}>Save</Btn></div>}
  </div>
}

function Row({ d, onDone }: { d: any; onDone: () => void }) {
  const [act, setAct] = useState(''); const [f, setF] = useState({ reason: '', owner: d.owner ?? '', due: d.due_date ?? '', actual: '' }); const [err, setErr] = useState(''); const [busy, setBusy] = useState(false)
  const go = async () => { setBusy(true); setErr(''); try { await api(`/api/decisions/${d.id}/move`, { body: { status: act, reason: f.reason || null, owner: f.owner || null, due_date: f.due || null, actual_saving: act === 'completed' && f.actual !== '' ? Number(f.actual) : null } }); setAct(''); onDone() } catch (e: any) { setErr(e.message) } finally { setBusy(false) } }
  const I = (k: 'reason' | 'owner' | 'due' | 'actual', l: string, type = 'text') => <Field id={`d${d.id}-${k}`} label={l}><Input id={`d${d.id}-${k}`} type={type} step="any" value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} /></Field>
  const o = d.outcome, ev = d.evidence || {}, lines = Array.isArray(ev.evidence) ? ev.evidence : []
  return <details className="py-3"><summary className="cursor-pointer grid md:grid-cols-[4.5rem_1fr_8rem_8rem_8rem] gap-x-3 gap-y-1 items-center"><span className="text-xs text-muted">{d.reference}</span><span className="text-sm font-medium">{d.title}{d.data_class === 'simulated' && <span className="ml-2"><Badge tone="amber">simulated</Badge></span>}{d.overdue && <span className="ml-2"><Badge tone="red">overdue</Badge></span>}</span>
    <span className="text-sm md:text-right"><span className="text-xs text-muted">expected </span>{inr(d.saving?.per_year ?? d.expected_saving)}{d.saving?.per_year != null && ' a year'}{d.saving?.basis && <span className="block text-xs text-muted">{d.saving.basis}</span>}</span><span className="text-sm md:text-right"><span className="text-xs text-muted">actual </span>{inr(d.actual_saving)}</span><span className="md:text-right"><Badge tone={d.condition?.status === 'cleared' ? 'green' : TONE[d.status]}>{d.life ?? label(d.status)}</Badge></span></summary>
    <div className="mt-3 text-sm text-soft space-y-4">
      {(ev.problem || lines.length > 0) && <p>{ev.problem} {lines.join(' ')}</p>}{ev.action && <p>{ev.action}{ev.period ? ` (${String(ev.period).split(' to ').map(x => x.length === 7 ? x : day(x)).join(' to ')})` : ''}</p>}{d.condition?.why && <p className="rounded-xl border border-line p-3">{d.condition.why} <Link className="text-accent underline" to={`/automations/runs/${d.condition.run}`}>Run {d.condition.run}</Link></p>}{typeof ev.baseline === 'string' && <p className="text-xs text-muted">{ev.baseline}</p>}
      <dl className="grid grid-cols-2 md:grid-cols-4 gap-x-6 gap-y-3"><Item l="Comes from">{d.automation_run ? <Link className="text-accent underline" to={`/automations/runs/${d.automation_run}`}>{d.source}</Link> : d.source}</Item><Item l="Confidence">{d.confidence}</Item><Item l="Owner">{d.owner}</Item><Item l="Finish by">{day(d.due_date)}</Item>
        <Item l="Work">{d.implementation}</Item><Item l="Started">{day(o.started_on)}</Item><Item l="CO₂ saved, expected">{o.expected_co2_kg != null ? `${fmt(o.expected_co2_kg)} kg` : null}</Item><Item l="CO₂ saved, actual">{o.actual_co2_kg != null ? `${fmt(o.actual_co2_kg)} kg` : null}</Item>
        {d.variance != null && <Item l="Against the plan"><span className={d.variance < 0 ? 'text-orange' : 'text-good'}>{d.variance >= 0 ? '+' : ''}{inr(d.variance)}</span></Item>}{o.basis && <Item l="The figure is">{BASIS[o.basis]}</Item>}{o.difference_reason && <Item l="Why it differs">{o.difference_reason}</Item>}</dl>
      {['approved', 'in_progress', 'completed'].includes(d.status) && <Result d={d} onDone={onDone} />}
      <ol className="text-xs text-muted space-y-1">{d.history.map((h: any, i: number) => <li key={i}>{day(h.at)}: {label(h.status)}{h.by ? ` by ${h.by}` : ''}{h.reason ? `. ${h.reason}` : ''}</li>)}</ol>
      {err && <ErrorBox message={err} />}
      <div className="flex flex-wrap gap-2">{d.next.map((n: string) => <Btn key={n} kind={act === n ? 'primary' : 'ghost'} onClick={() => setAct(act === n ? '' : n)}>{VERB[n]}</Btn>)}</div>
      {act && <div className="flex flex-wrap items-end gap-3">{act === 'completed' && I('actual', 'Actual saving in ₹ (can be zero or negative)', 'number')}{['approved', 'in_progress'].includes(act) && <>{I('owner', 'Who is responsible')}{I('due', 'Finish by', 'date')}</>}{I('reason', act === 'needs_analysis' ? 'What do you want to know?' : ['rejected', 'deferred', 'cancelled', 'closed', 'superseded'].includes(act) ? 'Reason' : 'Note (optional)')}<Btn onClick={go} disabled={busy}>Confirm: {VERB[act].toLowerCase()}</Btn></div>}
    </div></details>
}

const VIEW: Record<string, (d: any) => boolean> = { Open: d => !['completed', 'rejected', 'cancelled', 'closed', 'superseded'].includes(d.status), 'Waiting for a decision': d => ['proposed', 'needs_analysis', 'deferred'].includes(d.status), 'Being carried out': d => ['approved', 'in_progress'].includes(d.status), 'Condition cleared': d => d.condition?.status === 'cleared' && !['completed', 'rejected', 'cancelled', 'closed', 'superseded'].includes(d.status), Finished: d => d.status === 'completed', All: () => true }

export default function Decisions() {
  const { data: d, error, reload } = useFetch<any>('/api/decisions'), [view, setView] = useState('Open')
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  const s = d.stats, items = d.items.filter(VIEW[view])
  return <div><h1 className="font-display text-[2.6rem] leading-tight text-ink">Approved plans</h1><p className="text-sm text-muted mt-1 mb-5 max-w-3xl">Every recommendation you take forward, who approved it, and whether it delivered what was expected.</p>
    {!d.items.length ? <Empty title="Nothing is being tracked yet" hint={<>Open <Link className="text-accent underline" to="/profit">Profit and cost leakage</Link> and track an opportunity, or approve an <Link className="text-accent underline" to="/allocation">order allocation</Link>.</>} /> : <div className="space-y-5">
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-3"><Stat label="Waiting for a decision" value={s.awaiting} /><Stat label={<Term k="estimate">Approved, expected a year</Term>} value={inr(s.expected_open)} sub={`${s.implementing} being carried out${s.overdue ? `, ${s.overdue} overdue` : ''}`} /><Stat label={<Term k="realised">Realised so far</Term>} value={inr(s.realised)} sub={s.expected_of_completed != null ? `against ${inr(s.expected_of_completed)} expected${s.co2_realised_kg ? `, ${fmt(s.co2_realised_kg)} kg CO₂` : ''}` : 'no outcomes recorded yet'} /><Stat label="Success rate" value={pct(s.success_rate, 0)} sub="reached 80% of the expected saving" /></div>
      <Card action={<Select aria-label="Show" value={view} onChange={e => setView(e.target.value)}>{Object.keys(VIEW).map(v => <option key={v}>{v}</option>)}</Select>} title={`${items.length} ${items.length === 1 ? 'recommendation' : 'recommendations'}`}>{items.length ? <div className="divide-y divide-line">{items.map((x: any) => <Row key={`${x.id}-${x.status}`} d={x} onDone={reload} />)}</div> : <p className="text-sm text-muted">Nothing here.</p>}</Card></div>}
  </div>
}
