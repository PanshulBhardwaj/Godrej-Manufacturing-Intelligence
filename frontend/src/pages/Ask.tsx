import { FormEvent, useEffect, useRef, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Link, useSearchParams } from 'react-router-dom'
import { Ban, Check, CircleHelp, Loader2, Lock, MessageSquare, Minus, Plus, Trash2, X } from 'lucide-react'
import { useApp } from '../ctx'
import { usePrefs, useWords } from '../prefs'
import { Listen } from '../components/simple'
import { Badge, Btn, Input, Select } from '../components/ui'
import { useMe } from '../components/session'
import { Level } from '../components/causes'
import { api, authHeaders, day, inr, PALETTE, shortPlant, useFetch } from '../lib'

type Turn = { id: number; q: string; steps: { task: string; label: string; status: string }[]; a?: any; error?: string }

async function stream(body: any, on: (e: any) => void, signal: AbortSignal) {
  const res = await fetch('/api/assistant/ask', { method: 'POST', headers: { 'Content-Type': 'application/json', ...authHeaders() }, body: JSON.stringify(body), signal })
  if (!res.ok || !res.body) { let m = `Request failed (${res.status})`; try { const e = (await res.json()).error; m = e.message; if (e.code === 'sign_in') window.dispatchEvent(new Event('gmi-sign-in')) } catch { /* keep default */ } throw new Error(m) }
  const rd = res.body.getReader(), dec = new TextDecoder(); let buf = ''
  for (;;) { const { done, value } = await rd.read(); if (value) buf += dec.decode(value, { stream: true }); const parts = buf.split('\n'); buf = parts.pop()!; parts.filter(Boolean).forEach(p => on(JSON.parse(p))); if (done) return }
}

const Icon = ({ s }: { s: string }) => s === 'running' ? <Loader2 size={14} className="animate-spin text-purple" /> : s === 'ok' ? <Check size={14} className="text-good" /> : s === 'waiting' ? <Minus size={14} className="text-dim" /> : <X size={14} className="text-bad" />

const VERDICT: Record<string, [string, 'green' | 'slate' | 'amber']> = { recommended: ['Recommended', 'green'], alternative: ['Alternative', 'slate'], not_advised: ['Not advised', 'amber'] }
const LAYERS: [string, string][] = [['AI reasoning', 'A language model read the question and the results. It cannot write figures.'], ['Calculation', 'Fixed formulas and optimisation on your data. Every figure comes from here.'], ['Check', 'Fixed rules that recalculate the figures and stop wrong ones.']]
const ms = (v: number) => v < 1000 ? `${v} ms` : `${(v / 1000).toFixed(1)} s`

const List = ({ title, items, ordered }: { title: string; items?: string[]; ordered?: boolean }) => !items?.length ? null :
  <div className="mt-5"><h3 className="text-sm font-medium text-ink">{title}</h3><ul className={`mt-1.5 space-y-1.5 text-sm text-soft max-w-4xl ${ordered ? 'list-decimal pl-5' : ''}`}>{items.map(x => <li key={x}>{x}</li>)}</ul></div>

function HowItWasDone({ a }: { a: any }) {
  const e = a.engine
  return <details className="text-xs text-muted w-full"><summary className="cursor-pointer">How this was worked out</summary>
    <p className="mt-2 max-w-3xl">{e.reasoning_agents.length ? `${e.llm_calls} AI ${e.llm_calls === 1 ? 'call' : 'calls'} to ${e.models.join(', ')}${e.local ? ', running on this computer' : ''}. ` : 'No AI model was used. '}The orchestrator is ordinary code: it chose which steps ran, ran independent ones together, and checked the results.</p>
    {e.decisions?.length > 0 && <div className="mt-3 rounded-2xl border border-line p-3"><b className="font-medium text-soft">Orchestration</b><ul className="mt-1 space-y-1">{e.decisions.map((x: string, i: number) => <li key={i}>{x}</li>)}</ul></div>}
    <div className="mt-3 grid gap-3 lg:grid-cols-3">{LAYERS.map(([l, what]) => { const rows = a.trace.filter((t: any) => t.layer === l); return <div key={l} className="rounded-2xl border border-line p-3">
      <b className="font-medium text-soft">{l}</b><p className="mt-0.5">{what}</p>
      {rows.length ? <ul className="mt-2 space-y-2">{rows.map((t: any, i: number) => <li key={i}><span className="flex items-center gap-1.5 text-soft"><Icon s={t.status} />{t.agent}<span className="ml-auto text-muted tabular-nums">{t.status === 'ok' ? ms(t.duration_ms) : t.status}</span></span>
        <span className="block pl-5">{t.label}{t.settings && Object.keys(t.settings).length > 0 && ` (${Object.values(t.settings).join(', ')})`}</span>{t.reason && <span className="block pl-5">Why: {t.reason}</span>}{t.error && <span className="block pl-5 text-bad">{t.error}</span>}</li>)}</ul> : <p className="mt-2">None in this answer.</p>}
    </div> })}</div></details>
}

// Points on a chart use the same unit as the table beside it.
const fmtU = (u: string) => (v: any) => v == null ? 'n/a' : u === 'rs' ? inr(v) : u === 'rs_unit' ? `₹${Number(v).toFixed(2)}` : u === 'pct' ? `${(v * 100).toFixed(Math.abs(v) < 0.1 ? 2 : 1)}%` : Math.abs(v) >= 1e5 ? `${(v / 1e5).toFixed(1)} L` : Number(v).toLocaleString('en-IN', { maximumFractionDigits: Math.abs(v) < 10 ? 3 : 0 })

function Chart({ c }: { c: any }) {
  const f = fmtU(c.unit), many = c.series.length > 1, short = (x: string) => shortPlant(x)
  const rows = c.labels.map((l: string, i: number) => ({ l: short(l), ...Object.fromEntries(c.series.map((s: any) => [short(s.name), s.values[i]])) }))
  const color = (i: number) => c.type === 'bar' && many ? ['#6b6b78', PALETTE[1]][i] : PALETTE[(i + 1) % PALETTE.length]
  const tip = { contentStyle: { background: '#1a1a20', border: '1px solid #2a2a32', borderRadius: 12, fontSize: 12 }, formatter: (v: any) => f(v) }
  return <figure className="mt-5 max-w-3xl"><figcaption className="text-xs text-muted mb-2">{c.title}</figcaption>
    <div style={{ height: c.type === 'line' ? 220 : 40 + rows.length * (many ? 46 : 34) }}><ResponsiveContainer>{c.type === 'line'
      ? <LineChart data={rows} margin={{ right: 16, top: 6 }}><CartesianGrid stroke="#222225" vertical={false} /><XAxis dataKey="l" tick={{ fontSize: 11, fill: '#9c9ca8' }} minTickGap={16} /><YAxis tickFormatter={f} tick={{ fontSize: 11, fill: '#9c9ca8' }} width={70} domain={['auto', 'auto']} /><Tooltip {...tip} />{many && <Legend wrapperStyle={{ fontSize: 12 }} />}
        {c.series.map((s: any, i: number) => <Line key={s.name} dataKey={short(s.name)} stroke={color(i)} strokeWidth={2} dot={{ r: 2.5 }} isAnimationActive={false} />)}</LineChart>
      : <BarChart data={rows} layout="vertical" margin={{ right: 16 }}><CartesianGrid stroke="#222225" horizontal={false} /><XAxis type="number" tickFormatter={f} tick={{ fontSize: 11, fill: '#9c9ca8' }} /><YAxis type="category" dataKey="l" width={130} tick={{ fontSize: 11, fill: '#d2d2d9' }} /><Tooltip {...tip} cursor={{ fill: '#ffffff08' }} />{many && <Legend wrapperStyle={{ fontSize: 12 }} />}
        {c.series.map((s: any, i: number) => <Bar key={s.name} dataKey={short(s.name)} fill={color(i)} radius={[0, 6, 6, 0]} barSize={many ? 14 : 18} isAnimationActive={false} />)}</BarChart>}</ResponsiveContainer></div></figure>
}

const BASIS: Record<string, string> = { calculated: 'Calculated from records', scenario: 'What-if, nothing was changed', estimate: 'Estimate', recommendation: 'Recommendation' }
const REFUSED: Record<string, any> = { blocked: Ban, restricted: Lock, out_of_scope: CircleHelp, unsupported: CircleHelp }

function Refusal({ a, ask }: { a: any; ask: (q: string) => void }) {
  const g = a.governance, I = REFUSED[g.category]
  return <div className="flex gap-4"><I size={22} className={`shrink-0 mt-1 ${g.category === 'blocked' ? 'text-bad' : g.category === 'restricted' ? 'text-warn' : 'text-muted'}`} aria-hidden />
    <div><p className="font-display text-[1.35rem] leading-snug text-ink">{a.headline}</p>{a.points.map((p: string) => <p key={p} className="text-sm text-soft mt-1.5 max-w-3xl">{p}</p>)}
      {a.missing.map((p: string) => <p key={p} className="text-xs text-muted mt-1.5">{p}</p>)}
      {a.link && <Link to={a.link.to} className="inline-block text-sm text-accent underline mt-2">{a.link.label}</Link>}
      {a.suggestions && <Chips items={a.suggestions} ask={ask} />}
      <p className="text-xs text-muted mt-3">{g.label}</p></div></div>
}

const Chips = ({ items, ask }: { items: string[]; ask: (q: string) => void }) => <div className="flex flex-wrap gap-2 mt-3">{items.map(s => <button key={s} onClick={() => ask(s)} className="rounded-full border border-line bg-card2 text-sm text-soft px-4 py-2 hover:border-white/40 text-left cursor-pointer">{s}</button>)}</div>

/** Answers about causes always have the same parts, in the same order. */
function Brief({ a }: { a: any }) {
  const b = a.brief, P = ({ t, xs }: { t: string; xs: string[] }) => !xs?.length ? null : <div><h3 className="text-xs text-muted">{t}</h3><ul className="mt-1 space-y-1.5 text-sm text-soft">{xs.map((x: string) => <li key={x}>{x}</li>)}</ul></div>
  return <div className="mt-4 grid md:grid-cols-2 gap-x-10 gap-y-5 max-w-5xl"><P t="Evidence" xs={b.evidence} />{b.level && <div><h3 className="text-xs text-muted mb-1.5">How sure is this?</h3><Level k={b.level.key} label={b.level.label} /><p className="text-sm text-soft mt-1.5">{b.level.why}</p></div>}<P t="Compared with other plants" xs={b.comparison} /><P t="Calculation" xs={b.calculations} />{b.next && <div className="md:col-span-2 rounded-2xl border border-white/20 px-4 py-3"><h3 className="text-xs text-muted">Next step</h3><p className="text-sm text-ink mt-0.5">{b.next}</p></div>}</div>
}

function Answer({ a, ask }: { a: any; ask: (q: string) => void }) {
  const simple = usePrefs().view === 'simple', { t } = useWords(), [all, setAll] = useState(false)
  if (a.parts) return <div className="space-y-7">{a.missing.map((m: string) => <p key={m} className="text-xs text-muted">{m}</p>)}{a.parts.map((p: any, i: number) => <section key={i} className={i ? 'pt-6 border-t border-line' : ''}><h3 className="text-sm text-muted mb-2">{p.question}</h3><Answer a={p} ask={ask} /></section>)}</div>
  if (REFUSED[a.governance?.category]) return <Refusal a={a} ask={ask} />
  if (simple && !all) return <div><p className="font-display text-[1.6rem] md:text-[1.9rem] leading-snug text-ink max-w-4xl">{a.headline}</p>{(a.brief?.evidence ?? a.points).slice(0, 2).map((p: string) => <p key={p} className="text-lg text-soft mt-3 max-w-3xl">{p}</p>)}{a.freshness?.text && <p className="mt-4 text-warn">{a.freshness.text}</p>}
    <div className="mt-5 flex flex-wrap gap-3"><button type="button" onClick={() => setAll(true)} className="press rounded-full bg-white text-black font-medium px-6 py-3 cursor-pointer">{t('details')}</button><Listen text={[a.headline, ...(a.brief?.evidence ?? a.points).slice(0, 2)]} /></div></div>
  return <div>
    <p className="font-display text-[1.6rem] leading-snug text-ink max-w-4xl">{a.headline}</p>
    {a.basis && BASIS[a.basis] && <p className="text-xs text-muted mt-1.5">{BASIS[a.basis]}{a.period && `, ${day(a.period.from)} to ${day(a.period.to)}`}</p>}
    {a.brief ? <Brief a={a} /> : a.points.length > 0 && <ul className="mt-3 space-y-1.5 text-sm text-soft max-w-4xl">{a.points.map((p: string) => <li key={p}>{p}</li>)}</ul>}
    {a.options?.length > 0 && <div className="mt-5 grid gap-3 md:grid-cols-2 lg:grid-cols-3">{a.options.map((o: any) => <div key={o.id} className={`rounded-2xl border p-4 ${o.verdict === 'recommended' ? 'border-white/40' : 'border-line'}`}>
      <Badge tone={VERDICT[o.verdict][1]}>{VERDICT[o.verdict][0]}</Badge><p className="mt-2 font-medium text-ink">{o.name}</p><p className="text-sm text-soft">{o.gain} {a.context.months && `over ${a.context.months} months`}</p><p className="mt-2 text-sm text-soft">{o.reason}</p>{o.risk && <p className="mt-2 text-xs text-muted">Risk: {o.risk}</p>}</div>)}</div>}
    <List title="Next steps" items={a.next_steps} ordered />
    <List title="Also found" items={a.findings} />
    <List title="What would change this advice" items={a.change_mind} />
    {a.chart && <Chart c={a.chart} />}
    {a.table && <div className="overflow-x-auto mt-4 border border-line rounded-2xl"><table className="w-full"><thead><tr>{a.table.columns.map((c: string, i: number) => <th key={c} className={i ? 'text-right' : ''}>{c}</th>)}</tr></thead><tbody>{a.table.rows.map((r: string[], i: number) => <tr key={i}>{r.map((c, j) => <td key={j} className={j ? 'text-right' : 'font-medium'}>{c}</td>)}</tr>)}</tbody></table></div>}
    {a.suggestions?.length > 0 && <Chips items={a.suggestions} ask={ask} />}
    {a.freshness?.text && <p className="mt-4 text-xs text-warn">{a.freshness.text}</p>}
    {a.missing.length > 0 && <div className="mt-4 text-xs text-muted"><b className="font-medium text-soft">Left out or missing</b><ul className="mt-1 space-y-1">{a.missing.map((m: string) => <li key={m}>{m}</li>)}</ul></div>}
    {a.confidence && <p className="mt-4 text-xs text-muted"><b className="font-medium text-soft">Confidence: {a.confidence.level}.</b> {a.confidence.capped && `Held at ${a.confidence.level} because ${a.dataset.data_type === 'simulated' ? 'the data is simulated' : 'these are modelled savings'}. `}{a.confidence.reason}</p>}
    <div className="mt-4 flex flex-wrap items-center gap-3">{a.link && <Link to={a.link.to} className="text-sm text-accent underline">{a.link.label}</Link>}
      {(a.sources.length > 0 || a.checks.length > 0) && <details className="text-xs text-muted"><summary className="cursor-pointer">Sources and checks</summary><div className="mt-2 space-y-1">{a.sources.length > 0 && <p>Used: {a.sources.join(', ')}. Dataset: {a.dataset.name}.</p>}{a.understood && <p>Question read as: {a.understood}</p>}{a.method && <p>Method: {a.method}</p>}{a.checks.map((c: string) => <p key={c}>Checked: {c}</p>)}{(a.assumptions || []).map((c: string) => <p key={c}>Assumes: {c}</p>)}{a.evidence?.length > 0 && <div className="pt-2"><p>Figures cited:</p><ul className="mt-1 space-y-1">{a.evidence.map((x: any) => <li key={x.id}>{x.label}: <span className="text-soft">{x.value}</span> ({x.source})</li>)}</ul></div>}</div></details>}
      {a.dataset?.data_type === 'simulated' && a.sources.length > 0 && <Badge tone="amber">Simulated data</Badge>}
      {a.written_by === 'ai' && <Badge>AI-written, calculated figures</Badge>}
      {a.trace?.length > 0 && <HowItWasDone a={a} />}</div>
  </div>
}

export default function Ask() {
  const { datasetId, plants } = useApp()
  const simple = usePrefs().view === 'simple', { t: w } = useWords()
  const me = useMe(), admin = me.actions.includes('admin')
  const ex = useFetch<string[]>('/api/assistant/examples')
  const past = useFetch<any[]>('/api/assistant/conversations')
  const st = useFetch<any>(datasetId ? `/api/assistant/status?dataset_id=${datasetId}` : null)
  const [ai, setAi] = useState(() => { try { return localStorage.getItem('gmi_ai') !== 'off' } catch { return true } })
  const flip = () => { const v = !ai; setAi(v); try { localStorage.setItem('gmi_ai', v ? 'on' : 'off') } catch { /* this visit only */ } }
  const [params, setParams] = useSearchParams()
  const [turns, setTurns] = useState<Turn[]>([]); const [q, setQ] = useState('')
  const [conv, setConv] = useState<number | null>(null)
  const [as, setAs] = useState(''); const [asPlant, setAsPlant] = useState<number | null>(null)
  const busy = turns.some(t => !t.a && !t.error)
  const ctl = useRef<AbortController | null>(null), n = useRef(0), end = useRef<HTMLDivElement>(null), open = useRef<number | null>(null)
  const patch = (id: number, f: (t: Turn) => Turn) => setTurns(ts => ts.map(t => t.id === id ? f(t) : t))
  const start = () => { ctl.current?.abort(); open.current = null; setConv(null); setTurns([]) }
  const show = async (id: number) => { start(); try { const c = await api(`/api/assistant/conversations/${id}`); open.current = id; setConv(id); setTurns(c.turns.map((t: any) => ({ id: ++n.current, q: t.question, steps: [], a: t.answer }))) } catch (e: any) { setTurns([{ id: ++n.current, q: 'Open conversation', steps: [], error: e.message }]) } }
  const drop = async (id: number) => { try { await api(`/api/assistant/conversations/${id}`, { method: 'DELETE' }); if (id === conv) start() } finally { past.reload() } }
  const ask = async (text: string) => {
    if (!text.trim() || !datasetId) return
    ctl.current?.abort(); const c = ctl.current = new AbortController(), id = ++n.current
    setTurns(ts => [...ts.filter(t => t.a || t.error), { id, q: text.trim(), steps: [] }]); setQ('')
    try {
      await stream({ question: text.trim(), dataset_id: datasetId, conversation_id: open.current, ai, ...(as ? { as_role: as, as_plants: asPlant ? [asPlant] : [] } : {}) }, e => {
        if (e.type === 'plan') patch(id, t => ({ ...t, steps: e.steps.map((s: any) => ({ ...s, status: 'waiting' })) }))
        else if (e.type === 'plan_add') patch(id, t => ({ ...t, steps: [...t.steps, ...e.steps.map((s: any) => ({ ...s, status: 'waiting' }))] }))
        else if (e.type === 'step') patch(id, t => ({ ...t, steps: t.steps.map(s => s.task === e.task ? { ...s, status: e.status } : s) }))
        else if (e.type === 'answer') { open.current = e.answer.conversation_id ?? null; setConv(open.current); patch(id, t => ({ ...t, a: e.answer })) }
        else patch(id, t => ({ ...t, error: e.message }))
      }, c.signal)
      patch(id, t => t.a || t.error ? t : { ...t, error: 'The answer was cut off. Please ask again.' })
      past.reload()
    } catch (e: any) { if (e.name !== 'AbortError') patch(id, t => ({ ...t, error: e.message })) }
  }
  useEffect(() => { start() }, [datasetId, as, asPlant])
  useEffect(() => { const p = params.get('q'); if (p && datasetId) { setParams({}, { replace: true }); ask(p) } }, [params, datasetId])
  useEffect(() => { if (turns.length) end.current?.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }) }, [turns])
  const list = (past.data || []).slice(0, 15)
  return <div className={simple ? 'max-w-4xl mx-auto' : 'max-w-[1320px] mx-auto lg:grid lg:grid-cols-[15rem_minmax(0,1fr)] lg:gap-8'}>
    <aside className={simple ? 'hidden' : 'mb-5 lg:mb-0'}><details open={matchMedia('(min-width: 1024px)').matches} className="lg:sticky lg:top-5"><summary className="text-sm font-medium text-ink cursor-pointer lg:list-none lg:cursor-default">Your conversations</summary>
      <button onClick={start} className="mt-3 w-full flex items-center gap-2 text-sm text-soft rounded-xl border border-line px-3 py-2 hover:border-white/40 cursor-pointer"><Plus size={14} />New conversation</button>
      {list.length ? <ul className="mt-2 space-y-0.5">{list.map(c => <li key={c.id} className={`group flex items-center rounded-xl ${c.id === conv ? 'bg-card2' : 'hover:bg-card2'}`}><button onClick={() => show(c.id)} className="flex-1 min-w-0 text-left text-[13px] text-soft px-3 py-2 truncate cursor-pointer" title={c.title}>{c.title}</button>
        <button onClick={() => drop(c.id)} aria-label={`Delete: ${c.title}`} className="p-2 text-dim hover:text-bad opacity-0 group-hover:opacity-100 focus:opacity-100 cursor-pointer"><Trash2 size={13} /></button></li>)}</ul> : <p className="text-xs text-muted mt-3">Nothing yet. Other people can't open your conversations. Administrators can review questions for safety.</p>}</details></aside>
    <div className="min-w-0">
    <h1 className="font-display text-[2.2rem] md:text-[2.8rem] leading-tight text-ink">{simple ? w('ask_hint') : 'Ask a question'}</h1>{simple && <p className="text-lg text-soft mt-1 mb-5">{w('ask_en')}</p>}
    <p className={simple ? 'hidden' : 'text-sm text-muted mt-1 max-w-3xl'}>Use your own words. Combine any measure, plant, product and period, ask why, or test a change. Every figure is calculated from your data, and nothing you ask can change it.</p>
    <div className={simple ? 'hidden' : 'text-xs text-muted mt-2 mb-5 flex flex-wrap items-center gap-x-4 gap-y-2 min-h-6'}>{!me.actions.includes('use_ai') ? <span>Answers use the built-in question engine.</span> : st.data?.available ? <><label className="flex items-center gap-2 cursor-pointer text-soft"><input type="checkbox" checked={ai} onChange={flip} disabled={busy} />Use AI reasoning</label><span>{ai ? `${st.data.model}${st.data.local ? ', on this computer' : ''}. Your question and summary figures are sent to it.` : 'Off: built-in question engine only.'}</span></>
      : st.data ? <span>AI reasoning is off. {st.data.reason} Answers use the built-in question engine.</span> : null}
      {admin && <span className="flex items-center gap-2"><label htmlFor="as">Answer as</label><Select id="as" value={as} onChange={e => { setAs(e.target.value); setAsPlant(e.target.value === 'Plant Manager' ? plants[0]?.id ?? null : null) }} className="!py-1 !text-xs"><option value="">Myself</option>{['CEO / Executive', 'Finance Manager', 'Operations Manager', 'Plant Manager'].map(r => <option key={r}>{r}</option>)}</Select>
        {as === 'Plant Manager' && <Select aria-label="Plant" value={asPlant ?? ''} onChange={e => setAsPlant(Number(e.target.value))} className="!py-1 !text-xs">{plants.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select>}</span>}</div>
    <div className="space-y-5" aria-live="polite">{turns.map(t => <section key={t.id}>
      <h2 className="text-sm text-muted mb-2 flex items-start gap-2"><MessageSquare size={14} className="mt-0.5 shrink-0" />{t.q}</h2>
      <div className="rounded-3xl glass p-5 md:p-6">
        {t.error ? <p className="text-sm text-bad" role="alert">{t.error}</p> : t.a ? <Answer a={t.a} ask={ask} /> : t.steps.length ? <ul className="space-y-2 text-sm text-soft">{t.steps.map(s => <li key={s.task} className="flex items-center gap-2"><Icon s={s.status} />{s.label}</li>)}</ul> : <p className="text-sm text-muted flex items-center gap-2"><Loader2 size={14} className="animate-spin" />Checking and reading the question</p>}
      </div></section>)}</div>
    {!turns.length && <><p className="text-xs text-muted">A few to start with</p><Chips items={(ex.data || []).slice(0, simple ? 5 : 99)} ask={ask} /></>}
    <form onSubmit={(e: FormEvent) => { e.preventDefault(); ask(q) }} className={`sticky ${simple ? 'bottom-24 md:bottom-4' : 'bottom-3'} mt-5 flex gap-2 bar rounded-full p-1.5`}><label htmlFor="ask" className="sr-only">Your question</label><Input id="ask" maxLength={1000} className="flex-1 rounded-full border-0 px-4 min-w-0" placeholder={turns.length ? 'Ask a follow-up, for example: why? or what if freight rises by 10%?' : 'Type a question'} value={q} onChange={e => setQ(e.target.value)} /><Btn type="submit" disabled={busy || !q.trim()}>Ask</Btn></form><div ref={end} />
    </div></div>
}
