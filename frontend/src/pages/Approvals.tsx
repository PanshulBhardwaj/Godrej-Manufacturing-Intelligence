import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Loader2 } from 'lucide-react'
import { useApp } from '../ctx'
import { usePrefs } from '../prefs'
import { Feasible } from '../components/plan'
import { Changes, Checks, DataAge, Effect } from '../components/decision'
import { Badge, Btn, Card, ErrorBox, Field, Input, Spinner } from '../components/ui'
import { Lines } from '../components/automation'
import { RunList } from '../components/runs'
import { api, day, inr, usePoll, when } from '../lib'

const ACTS: Record<string, [string, string]> = { approved: ['Approve plan', 'Who is responsible (optional)'], rejected: ['Reject plan', 'Reason'], deferred: ['Decide later', 'Reason'], needs_analysis: ['Request changes or analysis', 'What do you want to know?'], closed: ['Close', 'Reason'], superseded: ['Replaced by another', 'Which proposal replaces it?'] }

function Analysis({ a }: { a: any }) {
  return <div className="mt-4 rounded-2xl border border-line bg-black/20 p-4"><h3 className="text-sm font-medium text-ink">Further analysis</h3><p className="text-xs text-muted mt-0.5">You asked: {a.question}</p>
    {a.points.length > 0 && <ul className="mt-2 space-y-1 text-sm text-soft">{a.points.map((p: string) => <li key={p}>{p}</li>)}</ul>}
    <div className="grid gap-4 lg:grid-cols-2 mt-3">{a.tables.map((t: any) => <div key={t.title} className="overflow-x-auto"><p className="text-xs text-muted mb-1">{t.title}</p><table className="w-full"><thead><tr>{t.columns.map((c: string, i: number) => <th key={c} className={i ? 'text-right' : ''}>{c}</th>)}</tr></thead><tbody>{t.rows.map((r: string[], i: number) => <tr key={i}>{r.map((c, j) => <td key={j} className={j ? 'text-right text-soft' : ''}>{c}</td>)}</tr>)}</tbody></table></div>)}</div>
    <p className="text-xs text-muted mt-3">{a.ai !== 'used' && a.ai_reason ? `${a.ai_reason} ` : ''}<Link className="underline" to={`/automations/runs/${a.run_id}`}>See how it was worked out</Link></p></div>
}

function Item({ i, isNew, focus, done, refresh }: { i: any; isNew: boolean; focus: boolean; done: (msg: string) => void; refresh: () => void }) {
  const [act, setAct] = useState(''), [text, setText] = useState(''), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => { if (focus) box.current?.scrollIntoView({ block: 'center' }) }, [focus])
  const simple = usePrefs().view === 'simple'
  const gone = i.condition?.status === 'cleared', order = i.type === 'order', wait = i.status === 'needs_analysis', id = `${i.type}${i.id}`
  const go = async (what: string) => { setBusy(true); setErr('')
    try {
      if (order) await api(what === 'approved' ? `/api/orders/${i.id}/approve` : `/api/orders/${i.id}/status`, { body: what === 'approved' ? { plan_key: i.plan_key ?? null } : { status: what, reason: text || null } })
      else await api(`/api/decisions/${i.id}/move`, { body: { status: what, reason: what === 'approved' ? null : text || null, owner: what === 'approved' ? text || null : null } })
      setAct(''); setText('')
      done(what === 'approved' ? order ? `Order ${i.id} approved. Its capacity is reserved. Production has not been started.` : `Approved: ${i.title}. Record progress and the actual result under Approved plans.` : what === 'needs_analysis' ? `Analysis started: ${i.title}. It comes back here when it is done.` : `${({ rejected: 'Rejected', closed: 'Closed', superseded: 'Marked as replaced' } as any)[what] ?? 'Set aside'}: ${i.title}.`)
    } catch (e: any) { setErr(e.message); setAct(''); refresh() } finally { setBusy(false) } }      // the plan may have changed: show the new one
  const pick = (k: string) => { setText(''); setAct(k) }
  return <div ref={box} className={focus ? 'rounded-3xl ring-2 ring-purple' : ''}><Card><div className="flex items-start gap-4 flex-wrap"><div className="flex-1 min-w-[16rem]"><p className="text-xs text-muted flex items-center gap-2 flex-wrap">{order ? 'Customer order' : i.kind} · {i.from}{i.data_type === 'simulated' && <Badge tone="amber">Simulated data</Badge>}{i.life && <Badge tone={i.condition?.status === 'cleared' ? 'green' : 'slate'}>{i.life}</Badge>}{isNew && <Badge tone="green">Just arrived</Badge>}</p><h2 className="font-display text-[1.5rem] leading-tight mt-1">{i.title}</h2><p className="text-sm text-soft mt-1">{i.action}</p>{(i.due || i.note) && <p className="text-xs text-muted mt-1">{[i.start && `Production from ${day(i.start)}`, i.delivery && `Planned delivery ${day(i.delivery)}`, i.due && `Needed by ${day(i.due)}`, i.note].filter(Boolean).join('. ')}</p>}</div>
    {i.value != null && <div className="text-right"><p className="font-display text-[1.7rem] leading-none">{inr(i.saving?.per_year ?? i.value)}</p><p className="text-xs text-muted mt-1">{i.saving?.per_year != null ? 'estimated saving a year' : i.value_label}</p>{i.contribution != null && <p className={`text-xs mt-1 ${i.contribution < 0 ? 'text-bad' : 'text-soft'}`}>{inr(i.contribution)} contribution</p>}{i.saving?.basis && <p className="text-xs text-muted max-w-[15rem] ml-auto">{i.saving.basis}</p>}{!i.saving?.basis && i.period_text && <p className="text-xs text-muted">{i.period_text}</p>}</div>}</div>
    {i.condition?.why && <div className={`mt-4 rounded-2xl border p-4 text-sm ${gone ? 'border-good/40 bg-good/10' : 'border-warn/40 bg-warn/10'}`}><p className={`font-medium ${gone ? 'text-good' : 'text-warn'}`}>{gone ? 'Condition cleared' : i.condition.status === 'returned' ? 'The problem is back' : 'Part of the problem has cleared'}</p><p className="text-soft mt-1">{i.condition.why}</p><p className="text-xs text-muted mt-1.5">Found by <Link className="underline" to={`/automations/runs/${i.condition.run}`}>run {i.condition.run}</Link> on {day(i.condition.at)}. {gone && 'Nothing was closed or approved for you. The evidence below is the original.'}</p></div>}
    <Feasible f={i.status === 'proposed' ? i.feasibility : null} className="mt-4" /><DataAge short={!order} f={i.freshness} className="mt-3" />{i.expired && <p role="status" className="mt-3 rounded-2xl border border-bad/45 bg-bad/10 p-3 text-sm text-soft"><span className="text-bad font-medium">The delivery date has passed.</span> This plan can no longer be approved. Reject it and plan the order again with a new date.</p>}{order && <div className="mt-3 empty:hidden"><Changes items={i.changes} /></div>}
    <details open={!simple} className={simple ? 'mt-4' : '[&>summary]:hidden'}><summary className="cursor-pointer text-accent py-1">Why, and what could go wrong</summary><div className="grid gap-4 md:grid-cols-2 mt-4"><Lines title="Evidence" items={i.evidence} /><Lines title="Risks" items={i.risks} />{i.reserves?.length > 0 && <Lines title="What approval sets aside" items={i.reserves} />}{i.made_by && <Lines title="Proposed by" items={[i.made_by === 'anonymous' ? 'Local user' : i.made_by]} />}{i.updates?.length > 0 && <Lines title="Linked later" items={i.updates.map((u: any) => <>{u.text} <Link className="underline" to={`/automations/runs/${u.run}`}>Run {u.run}</Link></>)} />}</div>
    {i.checks?.length > 0 && <div className="mt-4"><h3 className="text-sm font-medium text-ink mb-2">What was checked, and what was not</h3><Checks items={i.checks} /></div>}{i.analysis && !wait && <Analysis a={i.analysis} />}</details>
    <p className="text-xs text-muted mt-3">{!simple && i.confidence && `Confidence: ${i.confidence}. `}{order ? 'Approving reserves plant capacity. It does not send anything to the customer.' : 'Approving records your decision. It does not change production, and it is not a result until you record one.'} {order ? <Link className="underline" to="/allocation">Open Orders</Link> : i.run_id && <Link className="underline" to={`/automations/runs/${i.run_id}`}>See the report</Link>}</p>
    {err && <div className="mt-3"><ErrorBox message={err} /></div>}
    {wait ? <div className="mt-4 flex items-center gap-4 flex-wrap"><span role="status" className="flex items-center gap-2 text-sm text-soft"><Loader2 size={14} className="animate-spin" />Being analysed</span>{act ? null : <Btn kind="ghost" onClick={() => pick('rejected')}>Reject anyway</Btn>}</div> : null}
    {act === 'approved' && <div className="mt-4 rounded-2xl border border-line bg-black/20 p-4">{order ? <Effect plan={i.action} title={i.title} /> : <p className="text-sm text-soft"><span className="text-ink">Approving this records your decision and moves it to Approved plans.</span> It does not change production, buy anything or start work by itself, and the saving stays an estimate until someone enters the real result.</p>}</div>}
    {act ? <div className="mt-4 flex flex-wrap gap-2 items-end">{!(order && act === 'approved') && <Field id={`t-${id}`} label={ACTS[act][1]}><Input id={`t-${id}`} className="w-80 max-w-full" value={text} onChange={e => setText(e.target.value)} /></Field>}<Btn disabled={busy || (act !== 'approved' && !text.trim())} onClick={() => go(act)}>{ACTS[act][0]}</Btn><Btn kind="ghost" onClick={() => setAct('')}>Cancel</Btn></div>
      : !wait && <div className="mt-4 flex flex-wrap gap-2">{gone && <Btn disabled={busy} onClick={() => { setText('The problem no longer shows in the data.'); setAct('closed') }}>Close</Btn>}{!i.expired && <Btn kind={gone ? 'ghost' : 'primary'} disabled={busy} onClick={() => pick('approved')}>{gone ? 'Review anyway' : 'Review and approve'}</Btn>}{(simple ? ['rejected', 'needs_analysis'] : ['rejected', 'needs_analysis', ...(order ? [] : ['deferred', 'superseded'])]).map(k => <Btn key={k} kind="ghost" disabled={busy} onClick={() => pick(k)}>{ACTS[k][0]}</Btn>)}</div>}</Card></div>
}

export default function Approvals() {
  const simple = usePrefs().view === 'simple'
  const { datasetId, setDatasetId } = useApp()
  const { data: d, error, reload } = usePoll<any>(datasetId ? `/api/approvals?dataset_id=${datasetId}` : null, () => 4000)
  const [msg, setMsg] = useState(''), [err, setErr] = useState(''), [fresh, setFresh] = useState<string[]>([])
  const [q] = useSearchParams(), focus = q.get('focus') ?? '', want = Number(q.get('ds')) || null, [ids, setIds] = useState<number[]>([])
  useEffect(() => { if (want && want !== datasetId) setDatasetId(want) }, [want])          // a link from a run opens the dataset of that run
  const seen = useRef<{ ds: string; ids: Set<string> } | null>(null)
  useEffect(() => { if (!d) return      // anything not here a moment ago has just arrived
    const ids: string[] = d.items.map((i: any) => i.type + i.id)
    if (seen.current?.ds === d.dataset) { const add = ids.filter(x => !seen.current!.ids.has(x)); if (add.length) setFresh(f => [...f, ...add]); add.forEach(x => seen.current!.ids.add(x)) } else { seen.current = { ds: d.dataset, ids: new Set(ids) }; setFresh([]) }
  }, [d])
  useEffect(() => { setMsg(''); setErr('') }, [datasetId])
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  const run = async () => { setErr(''); try { const rs = await Promise.all(['plant_performance', 'profit_leakage'].map(k => api(`/api/automations/${k}/run`, { body: { dataset_id: datasetId } }))); setIds(rs.map(r => r.id)) } catch (e: any) { setErr(e.message) } }
  return <div><h1 className="font-display text-[2.6rem] leading-tight text-ink">Pending approvals</h1><p className="text-muted mt-1 mb-5 max-w-3xl">{simple ? 'Read each one, then approve or reject it. Nothing happens before that.' : 'Recommendations that have been calculated and checked, and now need a person to decide. Nothing here has been acted on. This page updates by itself.'}</p>
    {msg && <p role="status" className="mb-4 rounded-xl border border-good/30 bg-good/10 text-good text-sm p-3">{msg}</p>}{err && <div className="mb-4"><ErrorBox message={err} /></div>}
    <RunList ids={ids} />
    {focus && want === datasetId && !d.items.some((i: any) => i.type + i.id === focus) && <p className="mb-4 rounded-xl border border-line p-3 text-sm text-soft">The proposal you followed has already been decided. See <Link className="text-accent underline" to="/decisions">Decisions</Link> or <Link className="text-accent underline" to="/allocation">Orders</Link>.</p>}
    {d.elsewhere.length > 0 && <div className="mb-4 rounded-xl border border-line p-3 text-sm text-soft flex items-center gap-3 flex-wrap">Also waiting in other datasets:{d.elsewhere.map((e: any) => <button key={e.dataset_id} className="text-accent underline cursor-pointer" onClick={() => setDatasetId(e.dataset_id)}>{e.name} ({e.count})</button>)}</div>}
    <div className="space-y-4">{d.items.map((i: any) => <Item key={i.type + i.id} i={i} isNew={fresh.includes(i.type + i.id)} focus={focus === i.type + i.id} done={m => { setMsg(m); reload() }} refresh={reload} />)}
      {!d.items.length && <div className="text-center pt-8 pb-2"><p className="font-display text-2xl text-ink">Nothing is waiting in this dataset</p><p className="text-sm text-muted mt-1">Reports that only inform you do not appear here. This is what happened last:</p></div>}
      {!d.items.length ? <Card><ul className="divide-y divide-line">{d.why.map((w: any) => <li key={w.name} className="py-3"><p className="text-sm text-ink">{w.name}{w.at && <span className="text-xs text-muted"> · {when(w.at)}</span>}</p><p className="text-sm text-soft mt-0.5">{w.text}{w.run_id && <> <Link className="text-accent underline" to={`/automations/runs/${w.run_id}`}>See the report</Link></>}</p></li>)}</ul>
        <div className="flex gap-2 flex-wrap mt-4"><Btn onClick={run}>Run both reports now</Btn><Link to="/automations/order_processing" className="text-sm px-4 py-2 rounded-full font-medium bg-card2 border border-line hover:border-accent/50">Add a customer order</Link></div></Card>
        : <details className="text-sm text-muted"><summary className="cursor-pointer underline">Why are these here, and not others?</summary><ul className="mt-2 space-y-1">{d.why.map((w: any) => <li key={w.name}>{w.name}: {w.text}</li>)}</ul></details>}</div></div>
}
