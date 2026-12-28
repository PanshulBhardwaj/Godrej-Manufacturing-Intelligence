import { ReactNode, useEffect, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { ArrowRight, Check, ExternalLink, Minus, X } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { Badge, Btn, Card, ErrorBox, Spinner, Stat } from '../components/ui'
import { Flow, Lines, Money, RunBadge, active, byWhom, stateOf } from '../components/automation'
import { RunButton, useStart } from '../components/runs'
import { Freshness, LowCoverage } from '../components/reliability'
import { api, day, download, fmt, inr, pct, took, usePoll, when } from '../lib'

const go = 'text-sm px-4 py-2 rounded-full font-medium inline-flex items-center gap-1.5'
const cap = (t: string) => t ? t[0].toUpperCase() + t.slice(1) : t
const STATE: Record<string, [string, any]> = { proposed: ['Waiting for your decision', 'amber'], approved: ['Approved', 'green'], rejected: ['Rejected', 'red'], deferred: ['Decide later', 'slate'], needs_analysis: ['Being analysed', 'navy'], in_progress: ['Being carried out', 'navy'], completed: ['Completed', 'green'], cancelled: ['Cancelled', 'slate'], closed: ['Closed', 'slate'], superseded: ['Replaced', 'slate'] }
const TITLES: Record<string, [string, string]> = {          // [what got worse, what is good]
  profit_leakage: ['Costs that are rising', 'Costs that fell'], stock_watch: ['Needs attention', 'Good news'], sustainability: ['Unusual readings', 'Possible improvements'], data_quality: ['Data to correct', 'Good news'], decision_tracking: ['Needs a follow-up', 'What the records show so far'],
  manpower_efficiency: ['Differences to look into', 'Better, or possible to improve'], manpower_anomalies: ['Entries to check', ''], executive_daily: ['Open problems', ''], executive_weekly: ['Open problems', ''], executive_monthly: ['Open problems', ''] }

const Finding = ({ f }: { f: any }) => <details className="py-3"><summary className="cursor-pointer flex items-start gap-3 flex-wrap"><span className="flex-1 min-w-[14rem] text-sm text-ink">{f.title}</span>{f.state === 'new' && <Badge tone="amber">New</Badge>}<span className="text-sm"><Money v={f.impact_per_month} /></span></summary>
  <div className="mt-2 text-sm text-soft space-y-1">{f.evidence.map((e: string) => <p key={e}>{e}</p>)}{f.action && <p className="text-ink">Suggested: {f.action}</p>}{f.risk && <p className="text-muted">Risk: {f.risk}</p>}</div></details>
const List = ({ title, note, items, wide }: { title: string; note?: string; items: any[]; wide?: boolean }) => !items.length ? null : <Card title={title} className={wide ? 'lg:col-span-2' : ''}>{note && <p className="text-xs text-muted mb-1">{note}</p>}<div className="divide-y divide-line">{items.slice(0, 8).map(f => <Finding key={f.key} f={f} />)}</div>
  {items.length > 8 && <details><summary className="text-sm text-accent cursor-pointer pt-3">Show {items.length - 8} more</summary><div className="divide-y divide-line">{items.slice(8).map(f => <Finding key={f.key} f={f} />)}</div></details>}</Card>
const Table = ({ t }: { t: any }) => <Card title={t.title}><div className="overflow-x-auto"><table className="w-full"><thead><tr>{t.columns.map((c: string, i: number) => <th key={c} className={i ? 'text-right' : ''}>{c}</th>)}</tr></thead><tbody>{t.rows.map((row: string[], i: number) => <tr key={i}>{row.map((c, j) => <td key={j} className={j ? 'text-right text-soft' : 'text-ink'}>{c}</td>)}</tr>)}</tbody></table></div></Card>

/** The order, its cost, whether it fits and whether it is in time. */
function Order({ o }: { o: any }) {
  const [tone, word] = o.status === 'proposed' ? ['amber', 'Not approved yet. No capacity is reserved.'] : o.status === 'approved' ? ['green', 'Approved. Capacity is reserved.'] : ['slate', cap(o.status.replace('_', ' '))]
  return <Card title="The order" action={<Badge tone={tone as any}>{word}</Badge>}><dl className="grid grid-cols-2 lg:grid-cols-4 gap-4 text-sm"><div><dt className="text-xs text-muted">Wanted</dt><dd>{fmt(o.quantity)} {o.product}</dd></div><div><dt className="text-xs text-muted">Delivered to</dt><dd>{o.destination}</dd></div><div><dt className="text-xs text-muted">Can it arrive in time?</dt><dd className={o.in_time ? 'text-good' : 'text-bad'}>{o.in_time ? 'Yes' : 'No'}, {day(o.delivered)}{o.due && <span className="text-muted"> (wanted by {day(o.due)})</span>}</dd></div><div><dt className="text-xs text-muted">Contribution</dt><dd className={o.contribution < 0 ? 'text-bad' : ''}>{o.contribution != null ? inr(o.contribution) : 'No selling price on file'}</dd></div></dl>
    <div className="grid lg:grid-cols-2 gap-x-8 gap-y-5 mt-5"><div><h3 className="text-sm font-medium text-ink">Where the cost comes from</h3><dl className="mt-2 text-sm">{o.costs.filter((c: any) => c.value).map((c: any) => <div key={c.label} className="flex justify-between py-1.5 border-b border-line"><dt className="text-soft">{c.label}</dt><dd>{inr(c.value)}</dd></div>)}<div className="flex justify-between py-1.5 font-medium"><dt>Total delivered cost</dt><dd>{inr(o.landed)}</dd></div></dl></div>
      <div><h3 className="text-sm font-medium text-ink">Does it fit?</h3><ul className="mt-2 text-sm text-soft space-y-2">{o.rows.map((r: any) => <li key={r.plant_id}><Link className="text-ink hover:underline" to={`/plants/${r.plant_id}`}>{r.plant}</Link>: {fmt(r.units)} units{r.capacity_share != null && `, ${pct(r.capacity_share, 0)} of the capacity that is free before the date`}. Ready {day(r.ready_date)}.</li>)}</ul></div></div></Card>
}

/** What this run sent for a decision, with the state it is in now. */
function Proposals({ items, money, ds }: { items: any[]; money: boolean; ds: number }) {
  return <Card title="Sent for your decision">{money && <p className="text-xs text-muted mb-2">These amounts are estimates. A saving counts as achieved only after someone records the real result in Decisions. Savings can overlap, so do not add them together.</p>}
    <ul className="divide-y divide-line">{items.map(p => { const [t, tone] = STATE[p.status] ?? [p.status, 'slate']; const gone = p.condition?.status === 'cleared'; return <li key={p.type + p.id} className="py-3 flex items-center gap-x-4 gap-y-2 flex-wrap text-sm"><span className="flex-1 min-w-[14rem]"><span className="text-ink">{p.title}</span>{p.action && <span className="block text-xs text-muted mt-0.5">{p.action}</span>}</span>{p.value != null && <span className="text-soft">{inr(p.value)}<span className="text-xs text-muted">{p.type === 'order' ? ' delivered cost' : ' estimate'}</span></span>}<Badge tone={gone ? 'green' : tone}>{gone ? p.life : t}</Badge>
      {p.status === 'proposed' ? <Link className={`${go} bg-white text-black`} to={`/approvals?focus=${p.type}${p.id}&ds=${ds}`}>Review</Link> : <Link className="text-accent underline" to={p.type === 'order' ? '/allocation' : '/decisions'}>Open</Link>}</li> })}</ul></Card>
}

function Findings({ r, x }: { r: any; x: any }) {
  const savings = x.findings.filter((f: any) => f.key.startsWith('saving:')), worse = x.findings.filter((f: any) => !f.good && !f.key.startsWith('saving:')), better = x.findings.filter((f: any) => f.good), [bad, good] = TITLES[r.automation] ?? ['What got worse', 'What improved']
  const plants = x.attention?.length > 0 && r.automation === 'plant_performance'
  return <>
    {x.numbers.length > 0 && !r.order && <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">{x.numbers.map((n: any) => <Stat key={n.label} label={n.label} value={<span className={String(n.value).length > 14 ? 'text-[1.4rem]' : ''}>{n.value}</span>} sub={n.sub} />)}</div>}
    {r.order && <Order o={r.order} />}
    {x.questions?.length > 0 && <Card title="Questions to answer"><ul className="space-y-1 text-sm text-warn">{x.questions.map((q: string) => <li key={q}>{q}</li>)}</ul></Card>}
    {!x.findings.length && !r.order && !x.questions?.length && r.automation !== 'proposal_analysis' && <Card title="What it found"><p className="text-sm text-soft">Nothing unusual. That is a result too: everything it checked was within its normal range.</p></Card>}
    <div className="grid gap-5 lg:grid-cols-2">
      {plants && <Card title="Plants needing attention"><ul className="divide-y divide-line">{x.attention.map((a: any) => <li key={a.plant} className="py-3"><div className="flex justify-between gap-3 text-sm"><Link className="text-ink hover:underline" to={`/plants/${a.plant_id}`}>{a.plant}</Link><Money v={a.impact_per_month} /></div><ul className="text-sm text-soft mt-1">{a.reasons.map((t: string) => <li key={t}>{cap(t)}</li>)}</ul></li>)}</ul></Card>}
      <List title={bad} items={worse} wide={!plants && !better.length} />
      <List title="Savings that are possible" note="Estimates, not results. They overlap, so do not add them together." items={savings.map((f: any) => ({ ...f, state: '', impact_per_month: f.impact_per_month && Math.abs(f.impact_per_month) }))} wide />
      <List title={good || 'What improved'} items={better} wide={!worse.length} />
    </div>
    {r.proposed.length > 0 && !r.order && <Proposals ds={r.dataset_id} items={r.proposed} money={r.proposed.some((p: any) => p.value != null)} />}
    {(x.reasons?.length > 0 || x.risks?.length > 0) && <Card><div className="grid gap-5 md:grid-cols-2"><Lines title={r.order ? 'Why this plan' : 'What came out'} items={x.reasons} /><Lines title="Risks" items={x.risks} /></div></Card>}
    {x.tables.map((t: any) => <Table key={t.title} t={t} />)}
  </>
}

/** In words a new colleague understands: what it read, what it did, what it touched and which checks passed. */
function Did({ r }: { r: any }) {
  const did = r.steps.filter((s: any) => s.status === 'ok' && s.summary && s.key !== 'report'), left = r.steps.filter((s: any) => s.status === 'not_needed')
  return <Card title="What it did"><p className="text-sm text-soft max-w-3xl">{r.description}</p>
    <div className="grid gap-x-8 gap-y-5 md:grid-cols-2 mt-4"><div><h3 className="text-sm font-medium text-ink">Step by step</h3><ol className="mt-2 space-y-2 text-sm">{did.map((s: any) => <li key={s.key}><span className="text-ink">{s.label}.</span> <span className="text-soft">{s.summary}</span></li>)}</ol>{left.length > 0 && <p className="text-xs text-muted mt-3">Not needed this time: {left.map((s: any) => s.label.toLowerCase()).join(', ')}.</p>}</div>
      <div className="space-y-5">{r.checks.length > 0 && <div><h3 className="text-sm font-medium text-ink">Checks</h3><ul className="mt-2 space-y-1.5 text-sm text-soft">{r.checks.map((c: any) => <li key={c.text} className="flex gap-2">{c.ok ? <Check size={15} className="text-good mt-0.5 shrink-0" aria-label="Passed" /> : <X size={15} className="text-bad mt-0.5 shrink-0" aria-label="Failed" />}{c.text}</li>)}</ul></div>}
        <Lines title="Information it read" items={[r.reads.join(', ')]} />
        {(r.involved.plants.length > 0 || r.involved.products.length > 0) && <Lines title="Plants and products in the result" items={[r.involved.plants.join(', '), r.involved.products.join(', ')].filter(Boolean)} />}
        {r.approval && <Lines title="What still needs a person" items={[r.approval]} />}</div></div></Card>
}

function Technical({ r, x }: { r: any; x: any }) {
  const log = [{ at: r.queued_at, t: `Run ${r.id} was asked for. ${r.trigger_note}.` }, ...(r.started_at ? [{ at: r.started_at, t: 'Started.' }] : []), ...r.steps.flatMap((s: any) => [...(s.started_at ? [{ at: s.started_at, t: `${s.label}: began.` }] : []), ...(s.finished_at ? [{ at: s.finished_at, t: `${s.label}: ${s.status === 'ok' ? `done${s.duration_ms != null ? ` in ${took(s.duration_ms)}` : ''}${s.attempts > 1 ? `, try ${s.attempts}` : ''}` : s.error || s.status}.` }] : [])]), ...(r.finished_at ? [{ at: r.finished_at, t: `${stateOf(r)[0]}.` }] : [])].sort((a, b) => String(a.at).localeCompare(String(b.at)))
  return <details className="rounded-3xl border border-line p-5"><summary className="cursor-pointer text-sm text-soft">Technical details: steps, log, settings and where the figures come from</summary><div className="mt-5 grid gap-8 xl:grid-cols-2"><div><h3 className="text-sm font-medium text-ink mb-3">Steps as they ran</h3><Flow steps={r.steps} live /></div>
    <div className="space-y-6 text-sm"><div><h3 className="font-medium text-ink">Log</h3><ol className="mt-2 text-xs text-muted space-y-1 max-h-80 overflow-y-auto">{log.map((l, i) => <li key={i}><span className="text-soft">{new Date(l.at).toLocaleTimeString('en-GB')}</span> {l.t}</li>)}</ol></div>
      <div><h3 className="font-medium text-ink">Data used</h3><p className="text-soft mt-1">{r.dataset}{r.dataset_version && `, version ${r.dataset_version}`}. {x?.period && `${day(x.period[0])} to ${day(x.period[1])}`}{x?.compared_with && `, compared with ${day(x.compared_with[0])} to ${day(x.compared_with[1])}`}.</p></div>
      {Object.keys(r.config || {}).length > 0 && <div><h3 className="font-medium text-ink">Settings at the time</h3><ul className="text-xs text-muted mt-1">{Object.entries<any>(r.config).map(([k, v]) => <li key={k}>{cap(k.replace(/_/g, ' '))}: {String(v)}</li>)}</ul></div>}
      {x && <Lines title="How it was calculated" items={x.assumptions} />}
      {x?.ai && r.automation !== 'order_processing' && <div><h3 className="font-medium text-ink">AI</h3><p className="text-soft mt-1">{x.ai.comments?.length ? `Comments by ${x.ai.models.join(', ')}. Every figure was filled in from the calculations.${x.ai.removed > 0 ? ` ${x.ai.removed} unsupported ${x.ai.removed === 1 ? 'sentence was' : 'sentences were'} removed.` : ''}` : x.ai.status === 'used' ? 'The AI added nothing that passed the checks.' : x.ai.reason}</p></div>}</div></div></details>
}

const KINDS: Record<string, [string, any]> = { deterioration: ['Got worse', 'red'], improvement: ['Improved', 'green'], normal_variation: ['Normal ups and downs', 'slate'], normal: ['Hardly moved', 'slate'], data_quality: ['Data is missing', 'amber'] }

/** The six things a reader wants to know, each in one line. */
function InShort({ r, x }: { r: any; x: any }) {
  const bad = x.findings.filter((f: any) => !f.good), good = x.findings.filter((f: any) => f.good), low = (x.plants ?? []).filter((p: any) => !p.reliability?.comparable), part = (x.plants ?? []).filter((p: any) => p.reliability?.level === 'partial'), moved = (x.movements ?? []).filter((m: any) => m.material), gone = (r.conditions ?? []).filter((c: any) => c.kind === 'cleared'), names = (xs: any[]) => [...new Set(xs.map(f => f.plant))].join(', ')
  const rows: [string, ReactNode][] = [
    ['How fresh is the data?', r.freshness?.at_run != null ? `Up to ${day(r.freshness.to)}, ${r.freshness.at_run} days old when this ran.` : r.freshness?.text],
    ['Can I rely on it?', r.freshness?.state === 'stale' ? `The calculations are complete, but they describe the past${low.length ? `. ${names(low)}: too little data for a score` : ''}.` : low.length ? `Not for ${names(low)}: too little data.` : part.length ? `Mostly. ${names(part)}: some data is missing.` : 'Yes. All scored measures have data.'],
    ['Better or worse?', !x.compared_with ? 'Not enough history to say.' : !bad.length && !good.length ? 'No clear change at any plant.' : <>{bad.length > 0 && <span className="text-orange">Worse: {names(bad)}. </span>}{good.length > 0 && <span className="text-good">Better: {names(good)}.</span>}</>],
    ['Why did scores change?', moved.length ? moved.map((m: any) => m.text).join(' ') : 'No score changed by 3 points or more.'],
    ['Earlier proposals', gone.length ? `${gone.length === 1 ? 'One problem no longer shows' : `${gone.length} problems no longer show`} in the data: ${gone.map((c: any) => c.title).join('; ')}. ${gone.some((c: any) => c.open) ? 'Please review.' : 'Already reviewed.'}` : 'No open proposal has cleared.']]
  return <Card title="In short"><dl className="grid gap-y-3 text-sm">{rows.map(([q, a]) => <div key={q} className="grid md:grid-cols-[13rem_1fr] gap-x-4 gap-y-0.5"><dt className="text-muted">{q}</dt><dd className="text-soft">{a}</dd></div>)}</dl></Card>
}

/** Four separate answers, so a change of rules is never mistaken for a change at a plant. */
function Changes({ c, score }: { c: any; score: boolean }) {
  const T: [string, string][] = [['production', 'Production data'], ...(score ? [['scoring', 'Scoring rules'] as [string, string]] : []), ['reference', 'Reference data'], ['settings', 'Settings of this automation']]
  return <Card title="What changed since the last run">{!c.known ? <p className="text-sm text-soft">{c.summary}</p> : <><ul className="divide-y divide-line">{T.map(([k, l]) => <li key={k} className="py-2.5 grid md:grid-cols-[13rem_6rem_1fr] gap-x-4 gap-y-1 text-sm items-baseline"><span className="text-ink">{l}</span><span><Badge tone={c[k].changed ? 'amber' : 'slate'}>{c[k].changed ? 'Changed' : 'Same'}</Badge></span><span className="text-soft">{c[k].text}</span></li>)}</ul><p className="text-xs text-muted mt-2">Compared with <Link className="underline" to={`/automations/runs/${c.previous_run}`}>run {c.previous_run}</Link>.</p></>}</Card>
}

function Movements({ x }: { x: any }) {
  const xs = (x.movements ?? []).filter((m: any) => m.material), e = x.rule_effect ?? []
  return !xs.length && !e.length ? null : <Card title="Why scores moved">{xs.length > 0 && <><p className="text-xs text-muted">Latest period against the earlier one, both under the same rules. A moved score never creates a proposal by itself.</p><ul className="divide-y divide-line">{xs.map((m: any) => <li key={m.plant_id} className="py-3 text-sm flex gap-3 flex-wrap items-baseline"><Badge tone={KINDS[m.kind][1]}>{KINDS[m.kind][0]}</Badge><span className="flex-1 min-w-[16rem] text-soft">{m.text}</span></li>)}</ul></>}
    {e.length > 0 && <div className="mt-3"><h3 className="text-sm font-medium text-ink flex items-center gap-2">Effect of the new scoring rules <Badge tone="navy">Rules, not performance</Badge></h3><table className="w-full mt-1"><thead><tr><th>Plant</th><th className="text-right">Same data, old rules</th><th className="text-right">New rules</th><th className="text-right">Difference</th></tr></thead><tbody>{e.map((p: any) => <tr key={p.plant_id}><td>{p.plant}</td><td className="text-right">{p.old_rules.toFixed(1)}</td><td className="text-right">{p.new_rules.toFixed(1)}</td><td className="text-right">{p.effect >= 0 ? '+' : ''}{p.effect.toFixed(1)}</td></tr>)}</tbody></table></div>}</Card>
}

function Conditions({ items }: { items: any[] }) {
  const T: Record<string, [string, any]> = { cleared: ['Condition cleared', 'green'], partly: ['Partly cleared', 'amber'], returned: ['Problem is back', 'red'] }
  return !items.length ? null : <Card title="Earlier proposals"><p className="text-xs text-muted">Nothing was closed, approved or carried out. A person decides.</p><ul className="divide-y divide-line">{items.map((c: any) => <li key={c.id} className="py-3 text-sm flex gap-x-4 gap-y-2 flex-wrap items-start"><span className="flex-1 min-w-[16rem]"><span className="text-ink">{c.title}</span> <Badge tone={T[c.kind][1]}>{T[c.kind][0]}</Badge><span className="block text-soft mt-1">{c.why}</span><span className="block text-xs text-muted mt-1">Now: {c.life}</span></span>{c.open ? <Link className={`${go} bg-white text-black`} to={`/approvals?focus=decision${c.id}`}>Review</Link> : <Link className="text-accent underline" to="/decisions">Open</Link>}</li>)}</ul></Card>
}

/** The rules stored with this run, not today's settings. */
function Rules({ s, plants }: { s: any; plants: any[] }) {
  const cats = [...new Map(s.metrics.map((m: any) => [m.category, m.category_label])).entries()] as [string, string][], n = (v: number) => Number(v.toFixed(4)).toString()
  return <details className="rounded-3xl border border-line p-5"><summary className="cursor-pointer text-sm text-soft">How the scores were worked out in this run: weights, limits and reference values</summary><div className="mt-5 space-y-6 text-sm"><p className="text-soft max-w-3xl">{s.formula} A plant needs data for at least {pct(s.min_coverage, 0)} of the weight to get a score.</p><p className="text-xs text-muted">These are the rules as they were on {when(s.executed_at)}. Changing the settings later does not change this page. Method version {s.version}. Data fingerprint {s.dataset_fingerprint}, {fmt(s.records)} records{s.dataset_version && `, dataset version ${s.dataset_version}`}.</p>
    <div><h3 className="font-medium text-ink">Weights and scales</h3><table className="w-full mt-1"><thead><tr><th>Category</th><th className="text-right">Weight</th><th>Measure</th><th className="text-right">Share of category</th><th>Scale: value gives points</th></tr></thead><tbody>{cats.filter(([k]) => s.weights[k] > 0).flatMap(([k, l]) => s.metrics.filter((m: any) => m.category === k).map((m: any, i: number) => <tr key={m.key}><td>{i ? '' : l}</td><td className="text-right">{i ? '' : s.weights[k]}</td><td className="text-soft">{m.label}</td><td className="text-right">{pct(m.share_of_category, 0)}</td><td className="text-soft">{m.band.map((b: number, j: number) => `${n(b)} gives ${m.points[j]}`).join(', ')}</td></tr>))}</tbody></table></div>
    <div><h3 className="font-medium text-ink">Points of each plant</h3><table className="w-full mt-1"><thead><tr><th>Measure</th>{plants.map(p => <th key={p.plant_id} className="text-right">{p.plant}</th>)}</tr></thead><tbody>{s.metrics.filter((m: any) => s.weights[m.category] > 0).map((m: any) => <tr key={m.key}><td className="text-soft">{m.label}</td>{plants.map(p => { const v = p.metrics[m.key]; return <td key={p.plant_id} className="text-right">{v ? <>{v.points.toFixed(1)}<span className="block text-xs text-muted">{n(v.value)} scores {v.score.toFixed(0)}</span></> : 'no data'}</td> })}</tr>)}<tr><td className="font-medium">Score</td>{plants.map(p => <td key={p.plant_id} className="text-right font-medium">{p.score != null ? p.score.toFixed(1) : 'Not scored'}</td>)}</tr></tbody></table></div>
    <div className="grid md:grid-cols-2 gap-6"><div><h3 className="font-medium text-ink">Smallest change that is reported</h3><ul className="mt-1 text-soft space-y-1">{s.detection.map((d: any) => <li key={d.metric}>{d.label}: {d.smallest_change}</li>)}</ul><p className="text-xs text-muted mt-1">And always {s.detection[0]?.and}.</p></div>
      <div><h3 className="font-medium text-ink">Reference cost of a unit</h3><ul className="mt-1 text-soft space-y-1">{Object.entries<number>(s.reference_costs).map(([k, v]) => <li key={k}>{k}: ₹{v.toFixed(2)}</li>)}</ul></div></div></div></details>
}

export default function AutomationRun() {
  const { id } = useParams(), loc = useLocation(), s = useStart(), may = useMe().actions.includes('run_automations')
  const { data: r, error, reload } = usePoll<any>(`/api/automation-runs/${id}`, x => active(x?.status) ? 700 : null)
  const { datasetId, setDatasetId, datasets } = useApp()
  const [err, setErr] = useState(''), [ask, setAsk] = useState(false)
  useEffect(() => { setAsk(false); setErr('') }, [id])
  if (error) return <ErrorBox message={error} />
  if (!r || String(r.id) !== id) return <Spinner label="Opening the run…" />
  const live = active(r.status), x = r.result, n = r.steps.filter((q: any) => ['ok', 'not_needed'].includes(q.status)).length, now = r.steps.filter((q: any) => q.status === 'running'), started = (loc.state as any)?.started
  const Info = ({ l, children }: { l: string; children: ReactNode }) => <div><dt className="text-xs text-muted">{l}</dt><dd className="text-sm text-soft">{children}</dd></div>
  return <div className="space-y-5"><div><nav aria-label="Where you are" className="text-sm text-muted"><Link to="/automations" className="hover:text-ink">Automations</Link> / <Link to={`/automations/${r.automation}`} className="hover:text-ink">{r.name}</Link> / Run {r.id}</nav><div className="mt-3 -mb-2"><Freshness f={r.freshness} /></div>
    <h1 className="font-display text-[2rem] md:text-[2.4rem] leading-tight text-ink mt-1 max-w-5xl" aria-live="polite">{live ? (now.length ? `${now.map((q: any) => q.label).join(' and ')}…` : r.status === 'queued' ? 'Waiting to start' : 'Starting…') : r.headline || r.error}</h1>
    <div className="flex items-center gap-3 flex-wrap mt-3"><RunBadge s={r.status} r={r} />{r.data_type === 'simulated' && <Badge tone="amber">Simulated data</Badge>}{r.resumes > 0 && <Badge tone="amber">Continued after an interruption</Badge>}
      <span className="ml-auto flex items-center gap-2 flex-wrap">{live && r.can_cancel && may && (ask ? <><span className="text-sm text-soft">Stop this run?</span><Btn kind="danger" onClick={() => api(`/api/automation-runs/${r.id}/cancel`, { body: {} }).then(reload).catch(e => { setErr(e.message); reload() })}>Stop it</Btn><Btn kind="ghost" onClick={() => setAsk(false)}>Keep going</Btn></> : <Btn kind="ghost" onClick={() => setAsk(true)}>Stop</Btn>)}
        {!live && r.manual && <RunButton k={r.automation} s={s} label="Run again" kind="ghost" />}{x && <Btn kind="ghost" onClick={() => { setErr(''); download(`/api/automation-runs/${r.id}/export`).catch(e => setErr(e.message)) }}>Download Excel</Btn>}<a href={`/automations/runs/${r.id}`} target="_blank" rel="noopener" className={`${go} bg-card2 border border-line hover:border-accent/50`}>Open in new tab<ExternalLink size={14} /></a></span></div></div>
    {r.dataset_id !== datasetId && datasets.some(q => q.id === r.dataset_id) && <p className="text-sm text-soft rounded-xl border border-line px-4 py-2.5">This run used {r.dataset}. The rest of the app is showing another dataset. <button className="text-accent underline cursor-pointer" onClick={() => setDatasetId(r.dataset_id)}>Switch to it</button></p>}
    {(err || s.err) && <ErrorBox message={err || s.err} />}
    {live && <Card title="Progress" action={<span className="text-sm text-soft">{n} of {r.steps.length} steps done</span>}><p className="text-sm text-soft mb-5 max-w-3xl">{(loc.state as any)?.already ? 'This automation was already running, so you are following that run. ' : started ? 'It has started. ' : ''}{r.purpose} The results open here by themselves when it is done. You can also leave this page; it keeps going and stays listed under Automations.</p><Flow steps={r.steps} live /></Card>}
    {!live && <>
      {r.status === 'failed' ? <ErrorBox message={r.error} /> : r.status === 'partial' && r.error && <p className="text-sm text-warn">One optional part did not finish, and the rest is complete. {r.error}</p>}
      <section aria-label="What to do now" className="rounded-3xl border border-white/25 bg-gradient-to-br from-[#1d1638] via-[#15151a] to-[#0f0f13] p-6"><h2 className="font-display text-[1.5rem] text-ink">What to do now</h2>
        <ul className="mt-3 space-y-3">{r.next_steps.map((q: any, i: number) => <li key={i} className="flex items-center gap-x-5 gap-y-2 flex-wrap text-sm"><span className="flex-1 min-w-[15rem] text-soft flex gap-2">{q.kind === 'none' && <Minus size={16} className="mt-0.5 text-good shrink-0" />}{q.text}</span>{q.to && <Link to={q.to} className={`${go} ${i === 0 ? 'bg-white text-black' : 'bg-card2 border border-line hover:border-accent/50'}`}>{q.label}<ArrowRight size={14} /></Link>}{q.kind === 'retry' && r.manual && <RunButton k={r.automation} s={s} label="Run again" />}</li>)}</ul></section>
      {x?.plants && <InShort r={r} x={x} />}
      <Card title="This run"><dl className="grid grid-cols-2 md:grid-cols-4 gap-x-6 gap-y-4"><Info l="Run number">{r.id}</Info><Info l="Started by">{byWhom(r)}{r.trigger !== 'manual' && <span className="block text-xs text-muted">{r.trigger_note}</span>}</Info><Info l="Started">{when(r.started_at)}</Info><Info l="Finished">{when(r.finished_at)}, took {took(r.duration_ms)}</Info><div className="col-span-2"><Info l="Data">{r.dataset}{r.dataset_version && `, version ${r.dataset_version}`}</Info></div>{x?.period && <div className="col-span-2"><Info l="Period studied">{day(x.period[0])} to {day(x.period[1])}{x.compared_with && <span className="block text-xs text-muted">compared with {day(x.compared_with[0])} to {day(x.compared_with[1])}</span>}</Info></div>}</dl></Card>
      <Conditions items={r.conditions ?? []} />
      {x && <Movements x={x} />}
      {x?.plants && <LowCoverage plants={x.plants} />}
      {x && <Findings r={r} x={x} />}
      {x?.changes && <Changes c={x.changes} score={r.automation === 'plant_performance'} />}
      {x?.ai?.comments?.length > 0 && r.automation !== 'order_processing' && <Card title="AI comments"><ul className="space-y-1 text-sm text-soft">{x.ai.comments.map((c: string) => <li key={c}>{c}</li>)}</ul></Card>}
      {(x?.limits?.length > 0 || x?.cleared?.length > 0) && <Card><div className="grid gap-5 md:grid-cols-2"><Lines title="Limits of this report" items={r.freshness?.at_run != null ? x.limits.filter((l: string) => !l.startsWith('The newest data is from')) : x.limits} /><Lines title="No longer a problem" items={x.cleared} /></div></Card>}
      {x?.scoring?.metrics ? <Rules s={x.scoring} plants={x.plants} /> : r.automation === 'plant_performance' && x && <p className="text-sm text-muted rounded-2xl border border-line px-5 py-4">This run was made by an older version that did not keep its scoring rules, so they cannot be shown. New runs keep them.</p>}
      <Did r={r} /><Technical r={r} x={x} /></>}
  </div>
}
