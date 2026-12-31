import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useApp } from '../ctx'
import { Term } from '../components/help'
import { Badge, Btn, Card, Empty, ErrorBox, Field, FilterBar, Input, Select, Spinner, Stat, Tabs } from '../components/ui'
import { api, day, fmt, inr, pct, shortPlant, useFetch } from '../lib'
import { C } from '../theme'
import { PageTitle } from '../components/page'

const PARTS = [['labour', 'Labour', C.brand], ['energy', 'Energy', C.warn], ['other', 'Materials and other', C.stone]] as const

function Structure({ rows, name }: { rows: any[]; name: 'plant' | 'product' }) {
  return <table className="w-full"><thead><tr><th>{name === 'plant' ? 'Plant' : 'Product'}</th><th className="text-right">Revenue</th><th className="text-right">Manufacturing Cost</th><th className="min-w-[9rem]">Cost Made Up Of</th><th className="text-right">Cost of Rejects</th><th className="text-right">Contribution</th><th className="text-right">Share of Revenue</th></tr></thead>
    <tbody>{rows.map(r => <tr key={r[name]}><td className="font-medium">{r[name]}</td><td className="text-right">{inr(r.revenue)}</td><td className="text-right">{inr(r.cost)}</td>
      <td>{r.other != null ? <div className="flex h-3 rounded overflow-hidden gap-px" role="img" aria-label={PARTS.map(([k, l]) => `${l} ${pct(r[k] / r.cost, 0)}`).join(', ')}>{PARTS.map(([k, l, c]) => <div key={k} title={`${l}: ${inr(r[k])} (${pct(r[k] / r.cost, 0)})`} style={{ width: `${r[k] / r.cost * 100}%`, background: c }} />)}</div> : <span className="text-xs text-muted">Labour and energy not in data</span>}</td>
      <td className="text-right">{inr(r.rejects_cost)}</td><td className={`text-right font-medium ${r.contribution < 0 ? 'text-bad' : ''}`}>{inr(r.contribution)}</td><td className="text-right">{pct(r.contribution_pct)}</td></tr>)}</tbody></table>
}

function Summary() {
  const { query, datasetId } = useApp()
  const { data: d, error } = useFetch<any>(datasetId ? `/api/profit/summary?${query()}` : null)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  if (d.empty) return <Empty title="Contribution cannot be calculated" hint={d.message} />
  const t = d.total
  return <div className="space-y-5">
    <div className="grid grid-cols-2 xl:grid-cols-4 gap-3"><Stat label="Revenue at list price" value={inr(t.revenue)} sub={`${fmt(t.good_units / 1e6, 1)}M good units`} /><Stat label="Manufacturing cost" value={inr(t.cost)} sub={`₹${t.cost_per_good_unit.toFixed(2)} per good unit`} /><Stat label={<Term k="contribution">Contribution</Term>} value={inr(t.contribution)} sub={t.contribution != null ? `${pct(t.contribution_pct)} of revenue` : 'some products have no price'} /><Stat label="Spent on rejected units" value={inr(t.rejects_cost)} sub={t.rejects_cost != null ? `${pct(t.rejects_cost / t.cost)} of cost` : 'no reject data'} /></div>
    {d.dataset.data_type === 'actual' && d.demo_prices?.length > 0 && <p className="text-sm text-warn">Demo selling prices are used for {d.demo_prices.join(', ')}, so their revenue and contribution are not real. <Link className="underline" to="/logistics">Enter your prices</Link></p>}
    {d.unpriced_products.length > 0 && <p className="text-sm text-warn">No selling price for {d.unpriced_products.join(', ')}. <Link className="underline" to="/logistics">Add prices</Link></p>}
    <Card title="By plant"><Structure rows={d.plants} name="plant" /></Card><Card title="By product"><Structure rows={d.products} name="product" /></Card>
    {d.people && <Card title="After support staff" action={<Link className="text-sm link" to="/manpower">Open Workforce cost</Link>}>{d.people.known ? <><p className="text-sm text-soft mb-3 max-w-3xl">{d.people.text}</p><table className="w-full"><thead><tr><th>Plant</th><th className="text-right">Labour Inside Manufacturing Cost</th><th className="text-right">Contribution</th><th className="text-right">Support Staff</th><th className="text-right">Left After Support Staff</th></tr></thead><tbody>{d.people.rows.map((r: any) => <tr key={r.plant_id}><td className="font-medium">{r.plant}</td><td className="text-right text-muted">{inr(r.labour_inside)}</td><td className="text-right">{inr(r.contribution)}</td><td className="text-right">{inr(r.support)}</td><td className={`text-right font-medium ${r.after < 0 ? 'text-bad' : ''}`}>{inr(r.after)}</td></tr>)}</tbody></table></> : <p className="text-sm text-muted">{d.people.text}</p>}</Card>}
    <div className="flex flex-wrap gap-4 text-xs text-muted">{PARTS.map(([k, l, c]) => <span key={k} className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-sm inline-block" style={{ background: c }} />{l}</span>)}</div>
    <ul className="text-xs text-muted space-y-1">{d.notes.map((n: string) => <li key={n}>{n}</li>)}</ul>
  </div>
}

function Opportunities() {
  const { query, datasetId } = useApp()
  const q = query(), { data: d, error } = useFetch<any>(datasetId ? `/api/profit/opportunities?${q}` : null)
  const dec = useFetch<any>('/api/decisions')
  const [err, setErr] = useState('')
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner label="Looking for avoidable cost…" />
  if (!d.items.length) return <Empty title="No clear cost reduction in this data" hint={d.message ?? d.missing?.join(' ')} />
  const tracked = new Set((dec.data?.items || []).filter((x: any) => !['rejected', 'completed', 'cancelled'].includes(x.status)).map((x: any) => x.title)), max = d.items[0].saving
  return <div className="space-y-4">
    <p className="text-sm text-soft">{d.note} Amounts are for a year, at the pace of the {d.period_days} days of records from {d.period.split(' to ').map(day).join(' to ')}.</p>{err && <ErrorBox message={err} />}
    <Card><div className="divide-y divide-line">{d.items.slice(0, 15).map((o: any) => <details key={o.id} className="py-3 group"><summary className="cursor-pointer grid md:grid-cols-[1fr_12rem_7rem] gap-3 items-center"><span className="text-sm font-medium">{o.title}</span><span className="h-2 rounded bg-card2 hidden md:block"><span className="block h-full rounded bg-copper" style={{ width: `${o.saving / max * 100}%` }} /></span><span className="text-right font-display text-xl">{inr(o.saving_year ?? o.saving)}<span className="block font-sans text-xs text-muted">a year, estimate</span></span></summary>
      <div className="grid md:grid-cols-2 gap-x-8 gap-y-3 mt-3 text-sm text-soft">
        <div><div className="text-xs text-muted">Evidence</div>{o.evidence.map((e: string) => <div key={e}>{e}</div>)}</div><div><div className="text-xs text-muted">What to do</div>{o.action}</div>
        <div><div className="text-xs text-muted">Calculation</div>{inr(o.current_cost)} now, {inr(o.alternative_cost)} after, so {inr(o.saving)} in those {d.period_days} days. {o.calculation}.</div><div><div className="text-xs text-muted">Can it be done?</div>{o.feasibility}</div>
        <div><div className="text-xs text-muted">Risk</div>{o.risk}</div><div><div className="text-xs text-muted">Assumes</div>{o.assumptions.join(' ')}</div></div>
      <div className="mt-3 flex items-center gap-3">{tracked.has(o.title) ? <Link to="/decisions" className="text-sm link">Being tracked in Decisions</Link> : <Btn kind="ghost" onClick={() => api(`/api/decisions?${q}`, { body: { opportunity_id: o.id, title: o.title } }).then(() => { setErr(''); dec.reload() }).catch(e => setErr(e.message))}>Track as a decision</Btn>}<Badge tone={o.confidence === 'low' ? 'red' : 'amber'}>{o.confidence} confidence</Badge></div></details>)}</div></Card>
    {d.missing.length > 0 && <Card title="Not assessed"><ul className="text-sm text-soft space-y-1">{d.missing.map((m: string) => <li key={m}>{m}</li>)}</ul></Card>}
  </div>
}

function Shift() {
  const { plants, datasetId, query } = useApp()
  const [f, setF] = useState({ a: '', b: '', share: 20 }); const [r, setR] = useState<any>(null); const [err, setErr] = useState('')
  const q = query()
  useEffect(() => { setR(null); setErr('') }, [q])
  const run = () => api(`/api/profit/shift?${q}&from_plant=${f.a}&to_plant=${f.b}&share=${f.share / 100}`).then(x => { setR(x); setErr('') }).catch(e => { setErr(e.message); setR(null) })
  const P = (k: 'a' | 'b', l: string) => <Field id={'sh-' + k} label={l}><Select id={'sh-' + k} value={f[k]} onChange={e => { setF({ ...f, [k]: e.target.value }); setR(null) }}><option value="">Select…</option>{plants.filter(p => p.status !== 'Archived').map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
  const c = r?.total_change
  return <div className="space-y-5"><div className="glass rounded-3xl p-5 flex flex-wrap items-end gap-4">{P('a', 'Move volume from')}{P('b', 'To')}
    <Field id="sh-s" label="Share to move (%)"><Input id="sh-s" type="number" min={1} max={100} className="w-24" value={f.share} onChange={e => { setF({ ...f, share: Number(e.target.value) }); setR(null) }} /></Field><Btn onClick={run} disabled={!datasetId || !f.a || !f.b || f.a === f.b || !(f.share > 0 && f.share <= 100)}>Simulate</Btn></div>
    {err && <ErrorBox message={err} />}
    {!r ? <Empty title="What if production moved?" hint="Recalculates cost and freight for the period without changing any record." /> : c == null ? <Empty title="Nothing can move" hint={r.skipped.join(' ') || `${r.from} has no costed production here.`} /> : <>
      <section className="rounded-3xl border border-line glass p-6"><p className="font-display text-figure">Moving {fmt(r.share * 100)}% from {shortPlant(r.from)} to {shortPlant(r.to)} would <span className={c > 0 ? 'text-bad' : 'text-good'}>{c > 0 ? 'cost' : 'save'} about {inr(Math.abs(c))}</span> over the period.</p>
        <p className="text-sm text-muted mt-2">{r.freight_included ? `Making cost changes by ${inr(r.making_change)} and freight by ${inr(r.freight_change)}.` : 'Freight is not included: there are no approved orders showing where these products go.'}</p></section>
      <Card title="By product"><table className="w-full"><thead><tr><th>Product</th><th className="text-right">Asked to Move</th><th className="text-right">Can Move</th><th className="text-right">Making Cost</th><th className="text-right">Freight</th></tr></thead><tbody>{r.rows.map((x: any) => <tr key={x.product}><td>{x.product}</td><td className="text-right">{fmt(x.requested)}</td><td className="text-right">{fmt(x.moved)}{x.limited_by_capacity && <span className="ml-2"><Badge>capacity limit</Badge></span>}</td><td className="text-right">{inr(x.making_change)}</td><td className="text-right">{inr(x.freight_change)}</td></tr>)}</tbody></table>{r.skipped.length > 0 && <p className="text-xs text-muted mt-3">{r.skipped.join(' ')}</p>}</Card></>}
  </div>
}

export default function Profit() {
  const [tab, setTab] = useState('Contribution')
  return <div><PageTitle />
    <FilterBar /><Tabs tabs={['Contribution', 'Where money is lost', 'Move production']} value={tab} onChange={setTab} />{tab === 'Contribution' ? <Summary /> : tab === 'Move production' ? <Shift /> : <Opportunities />}</div>
}
