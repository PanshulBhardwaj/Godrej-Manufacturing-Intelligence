import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { Btn, Card, Empty, ErrorBox, Select, Spinner, Stat, Tabs } from '../components/ui'
import { RunBadge, active, byWhom } from '../components/automation'
import { RunButton, runPath, useStart } from '../components/runs'
import { api, inr, took, usePoll, when } from '../lib'
import Briefing from '../components/Briefing'
import CheckAll from './CheckAll'
import { PageTitle } from '../components/page'

const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
export const scheduleText = (a: any) => { const s = a.schedule
  if (!a.can_schedule || !s || s.frequency === 'off') return null
  return s.frequency === 'daily' ? `Every day at ${s.time}` : s.frequency === 'weekly' ? `Every ${DAYS[s.weekday]} at ${s.time}` : `Day ${s.day} of every month at ${s.time}` }

export function Switch({ on, onChange, label, disabled }: { on: boolean; onChange: () => void; label: string; disabled?: boolean }) {
  return <button role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={onChange} className={`h-6 w-11 shrink-0 rounded-full p-0.5 transition-colors duration-200 cursor-pointer disabled:cursor-not-allowed ${on ? 'bg-brand' : 'bg-brand/20'}`}><span className={`block h-5 w-5 rounded-full transition-transform duration-200 ${on ? 'translate-x-5 bg-onbrand' : 'bg-brand'}`} /></button>
}

export function RunTable({ runs, name }: { runs: any[]; name?: boolean }) {
  return <table className="w-full"><thead><tr><th>{name ? 'Automation' : 'Result'}</th><th>Started By</th><th>When</th><th className="text-right">Took</th><th className="text-right">Status</th></tr></thead>
    <tbody>{runs.map(r => <tr key={r.id}><td className="max-w-xl min-w-[15rem]"><Link className="hover:underline" to={runPath(r.id)}>{name && <span className="block text-ink">{r.name} <span className="text-xs text-muted">run {r.id}</span></span>}<span className={name ? 'text-xs text-muted' : 'text-ink'}>{r.headline || r.error || (active(r.status) ? 'In progress' : 'No result')}</span></Link></td>
      <td className="text-soft">{r.trigger === 'event' ? r.trigger_note : byWhom(r)}</td><td className="whitespace-nowrap text-soft">{when(r.started_at || r.queued_at)}</td><td className="text-right whitespace-nowrap text-soft">{took(r.duration_ms)}</td><td className="text-right whitespace-nowrap"><RunBadge s={r.status} /></td></tr>)}</tbody></table>
}

const GROUPS: [string, string[]][] = [['Plants and cost', ['plant_performance', 'profit_leakage', 'data_quality', 'connections']], ['Orders and stock', ['order_processing', 'stock_watch']], ['People', ['manpower_cost', 'manpower_efficiency', 'manpower_anomalies', 'manpower_savings']], ['Sustainability and results', ['sustainability', 'decision_tracking']], ['Management reports', ['executive_daily', 'executive_weekly', 'executive_monthly']]]

function All({ d, act, busy }: { d: any; act: any; busy: string }) {
  const s = useStart(), may = useMe().actions.includes('run_automations')
  const known = new Set(GROUPS.flatMap(g => g[1])), groups: [string, any[]][] = [...GROUPS.map(([g, keys]) => [g, keys.map(k => d.items.find((a: any) => a.key === k)).filter(Boolean)] as [string, any[]]), ['Other checks', d.items.filter((a: any) => !known.has(a.key))]]
  return <>{s.err && <div className="mb-4"><ErrorBox message={s.err} /></div>}{groups.map(([g, items]) => items.length > 0 && <section key={g} className="glass rounded-panel mb-5"><h2 className="font-display text-section px-5 xl:px-6 pt-5 pb-1">{g}</h2><ul className="divide-y divide-line">{items.map((a: any) => { const now = a.last_run && active(a.last_run.status); return <li key={a.key} className="px-5 xl:px-6 py-4 grid gap-x-8 gap-y-3 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1.3fr)_auto] items-start">
    <div><h3 className="font-semibold text-ink"><Link className="hover:underline underline-offset-4" to={`/automations/${a.key}`}>{a.name}</Link></h3><p className="text-sm text-soft mt-1 leading-snug">{a.purpose}</p></div>
    <dl className="text-sm text-muted space-y-1"><div><dt className="inline">Runs: </dt><dd className="inline text-soft">{!a.enabled ? 'Paused' : [scheduleText(a), a.on_events && a.events.length > 0 && (a.key === 'order_processing' ? 'When an order arrives' : 'When its data changes')].filter(Boolean).join('. ') || 'Only when you start it'}</dd></div>
      <div><dt className="inline">Last: </dt><dd className="inline text-soft">{a.last_run ? <>{when(a.last_run.started_at || a.last_run.queued_at)} <RunBadge s={a.last_run.status} /></> : 'Has not run yet'}</dd></div>
      {a.last_run?.headline && <div><dt className="sr-only">Result: </dt><dd className="text-ink leading-snug">{a.last_run.headline}</dd></div>}</dl>
    <div className="flex gap-2 flex-wrap lg:justify-end items-center lg:w-[25rem]">{now ? <Link to={runPath(a.last_run.id)} className="text-sm px-4 py-2 rounded-full font-semibold solid">See progress</Link> : a.manual ? <RunButton k={a.key} s={s} kind="ghost" /> : <Link to={`/automations/${a.key}`} className="text-sm px-4 py-2 rounded-full font-medium outline-btn">Add an order</Link>}
      {!now && a.last_run && <Link to={runPath(a.last_run.id)} className="text-sm px-4 py-2 rounded-full font-medium outline-btn">Last result</Link>}<Link to={`/automations/${a.key}`} className="link text-sm px-1">Settings</Link><Switch on={a.enabled} label={`${a.name}: ${a.enabled ? 'on' : 'off'}`} disabled={busy === a.key || !may} onChange={() => act(a.key, () => api(`/api/automations/${a.key}`, { method: 'PUT', body: { enabled: !a.enabled } }))} /></div></li> })}</ul></section>)}</>
}

const STATUS = [['', 'Any status'], ['succeeded', 'Completed'], ['partial', 'Completed with warnings'], ['failed', 'Failed'], ['cancelled', 'Stopped'], ['running', 'Running'], ['queued', 'Waiting to start']], TRIG = [['', 'Started by anyone'], ['manual', 'A person'], ['schedule', 'Schedule'], ['event', 'An event']]

function History({ items }: { items: any[] }) {
  const { datasetId } = useApp()
  const [f, setF] = useState({ automation: '', status: '', trigger: '', here: false }), [rows, setRows] = useState<any[] | null>(null), [info, setInfo] = useState({ total: 0, more: false }), [err, setErr] = useState('')
  const load = async (before?: number) => { setErr(''); const p = new URLSearchParams(); if (f.automation) p.set('automation', f.automation); if (f.status) p.set('status', f.status); if (f.trigger) p.set('trigger', f.trigger); if (f.here && datasetId) p.set('dataset_id', String(datasetId)); if (before) p.set('before', String(before))
    try { const r = await api(`/api/automation-runs?${p}`); setRows(o => before && o ? [...o, ...r.items] : r.items); setInfo({ total: r.total, more: r.more }) } catch (e: any) { setErr(e.message) } }
  useEffect(() => { load() }, [f, datasetId])
  return <Card title="All history" action={rows && <span className="text-xs text-muted">{info.total} {info.total === 1 ? 'run' : 'runs'}</span>}><div className="flex flex-wrap gap-3 items-center mb-4"><Select aria-label="Automation" value={f.automation} onChange={e => setF({ ...f, automation: e.target.value })}><option value="">Every automation</option>{items.map(a => <option key={a.key} value={a.key}>{a.name}</option>)}</Select><Select aria-label="Status" value={f.status} onChange={e => setF({ ...f, status: e.target.value })}>{STATUS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select><Select aria-label="Started by" value={f.trigger} onChange={e => setF({ ...f, trigger: e.target.value })}>{TRIG.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select><label className="text-sm text-soft flex items-center gap-2 cursor-pointer"><input type="checkbox" checked={f.here} onChange={e => setF({ ...f, here: e.target.checked })} />Only this dataset</label></div>
    {err && <ErrorBox message={err} />}{!rows ? <Spinner /> : !rows.length ? <Empty title="No run matches" hint="Change the filters above." /> : <div className="overflow-x-auto"><RunTable runs={rows} name /></div>}{info.more && rows && <div className="mt-4"><Btn kind="ghost" onClick={() => load(rows[rows.length - 1].id)}>Show older runs</Btn></div>}</Card>
}

function Activity({ d }: { d: any }) {
  const me = useMe(), s = useStart(), next = d.items.filter((a: any) => a.enabled && a.next_run_at).sort((a: any, b: any) => a.next_run_at.localeCompare(b.next_run_at))
  return <div className="space-y-5">{me.pages.includes('/approvals') && <Briefing />}{s.err && <ErrorBox message={s.err} />}
    <Card title="Running now">{d.active.length ? <ul className="divide-y divide-line">{d.active.map((r: any) => <li key={r.id} className="py-3 flex items-center gap-3 flex-wrap text-sm"><span className="flex-1 min-w-[14rem]"><Link className="text-ink hover:underline" to={runPath(r.id)}>{r.name}</Link><span className="block text-xs text-muted">{r.now.join(' and ') || 'Waiting to start'}. {r.done} of {r.steps} steps done.</span></span><RunBadge s={r.status} /><Link className="link" to={runPath(r.id)}>See progress</Link></li>)}</ul> : <p className="text-sm text-muted">Nothing is running. Start one under All automations; you are taken straight to its result.</p>}</Card>
    {d.failed.length > 0 && <Card title="Failed, and not repaired yet"><ul className="divide-y divide-line">{d.failed.map((r: any) => <li key={r.id} className="py-3 flex items-start gap-3 flex-wrap text-sm"><span className="flex-1 min-w-[14rem]"><Link className="text-ink hover:underline" to={runPath(r.id)}>{r.name}</Link> <span className="text-xs text-muted">{when(r.finished_at)}, {r.dataset}</span><span className="block text-bad text-xs mt-1">{r.error}</span><span className="block text-soft mt-1">{r.help}</span></span>{r.again ? <RunButton k={r.automation} s={s} label="Run again" kind="ghost" /> : <Link className="text-sm px-4 py-2 rounded-full font-medium bg-card2 border border-line" to="/automations/order_processing">Open the order inbox</Link>}</li>)}</ul></Card>}
    <div className="grid gap-5 xl:grid-cols-2"><Card title="Waiting for your decision" action={d.stats.approvals > 0 && <Link className="text-sm link" to="/approvals">Open all {d.stats.approvals}</Link>}>{d.waiting.length ? <ul className="divide-y divide-line">{d.waiting.slice(0, 5).map((i: any) => <li key={i.type + i.id} className="py-3 text-sm flex items-center gap-3"><span className="flex-1"><Link className="text-ink hover:underline" to={`/approvals?focus=${i.type}${i.id}`}>{i.title}</Link><span className="block text-xs text-muted">{i.from}{i.value != null && `, ${inr(i.value)} ${i.value_label}`}</span></span></li>)}</ul> : <p className="text-sm text-muted">Nothing needs a decision for this dataset.</p>}</Card>
      <Card title="Planned next">{next.length ? <ul className="divide-y divide-line text-sm">{next.slice(0, 6).map((a: any) => <li key={a.key} className="py-2.5 flex justify-between gap-3"><Link className="hover:underline" to={`/automations/${a.key}`}>{a.name}</Link><span className="text-muted whitespace-nowrap">{when(a.next_run_at)}</span></li>)}</ul> : <p className="text-sm text-muted">No automation is on a schedule.</p>}</Card></div>
    <Card title="Latest runs">{d.runs.length ? <div className="overflow-x-auto"><RunTable runs={d.runs.slice(0, 10)} name /></div> : <Empty title="Nothing has run yet" hint="Open All automations and press Run now." />}</Card></div>
}

/** The page opens with one button for everything. The older view with every automation, its settings and the history stays one press away. */
export default function Automations() { return useSearchParams()[0].get('tab') ? <Detailed /> : <CheckAll /> }

function Detailed() {
  const { datasetId } = useApp(), [q, setQ] = useSearchParams()
  const { data: d, error, reload } = usePoll<any>(datasetId ? `/api/automations?dataset_id=${datasetId}` : null, x => x && (x.stats.running || x.stats.queued) ? 1500 : 10000)
  const [err, setErr] = useState(''), [busy, setBusy] = useState('')
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  const TAB: Record<string, string> = { activity: 'Activity', all: 'All automations', history: 'History' }, tab = TAB[q.get('tab') ?? ''] ?? 'Activity'
  const act = async (key: string, f: () => Promise<any>) => { setBusy(key); setErr(''); try { await f(); reload() } catch (e: any) { setErr(e.message) } finally { setBusy('') } }
  const s = d.stats
  return <div><Link to="/automations" className="text-accent inline-block py-1 mb-1">‹ Automation Centre</Link><PageTitle className="mb-5" extra="Work the app does by itself: it watches your plants, looks for lost money and plans incoming orders. It never approves anything. Decisions stay with you.">Checks & Schedules</PageTitle>
    {!d.worker_running && <div className="mb-4"><ErrorBox message="Automatic work is switched off on this server, so nothing will start until it is switched on (AUTOMATION_WORKER)." /></div>}
    {err && <div className="mb-4"><ErrorBox message={err} /></div>}
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-5"><Stat label="Running now" value={s.running} sub={s.queued ? `${s.queued} waiting to start` : 'nothing waiting to start'} /><Link to="/approvals" className="rounded-3xl hover:ring-1 hover:ring-brand/30"><Stat label="Waiting for your decision" value={s.approvals} tone={s.approvals ? 'text-warn' : undefined} sub="Open approvals" /></Link><Stat label="Failed, not repaired" value={d.failed.length} tone={d.failed.length ? 'text-bad' : undefined} sub={`${s.succeeded} completed so far`} /><Stat label="Switched on" value={`${s.active} of ${s.configured}`} /></div>
    <Tabs tabs={Object.values(TAB)} value={tab} onChange={t => setQ({ tab: Object.keys(TAB).find(k => TAB[k] === t)! }, { replace: true })} />
    {tab === 'Activity' ? <Activity d={d} /> : tab === 'All automations' ? <All d={d} act={act} busy={busy} /> : <History items={d.items} />}
  </div>
}
