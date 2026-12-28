import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { ForecastChart, Notes, Title } from '../components/charts'
import { Badge, Card, Empty, ErrorBox, Select, Spinner, Stat, Tabs } from '../components/ui'
import { day, fmt, inr, pct, useFetch } from '../lib'

const REL: Record<string, [string, any]> = { good: ['Reliable', 'green'], usable: ['Usable', 'amber'], weak: ['Weak', 'red'] }
const ST: Record<string, [string, any]> = { urgent: ['Will run out', 'red'], order: ['Order now', 'amber'], excess: ['Too much', 'navy'], ok: ['Fine', 'green'], unknown: ['Not known', 'slate'] }
const change = (x: any) => { if (!x.past_total) return '–'; const c = Math.round((x.next_total / x.past_total - 1) * 100); return c ? `${c > 0 ? '+' : '−'}${Math.abs(c)}%` : 'same' }
const NoData = ({ t, why }: { t: string; why: string }) => <Empty title={t} hint={<>{why} <Link className="text-accent underline" to="/data">Open Import and validate data</Link></>} />

function Demand() {
  const { datasetId } = useApp()
  const { data: d, error } = useFetch<any>(datasetId ? `/api/demand?dataset_id=${datasetId}` : null)
  const [pick, setPick] = useState<number | null>(null)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner label="Testing forecasts on past weeks…" />
  if (!d.enough) return <NoData t="No forecast yet" why={d.why} />
  const ok = d.products.filter((p: any) => p.enough), p = ok.find((x: any) => x.product_id === pick) ?? ok[0]
  return <div className="space-y-5">
    <Card title="Next 13 weeks" action={<span className="text-xs text-muted">sales up to {day(d.last_sale)}</span>}><table className="w-full"><thead><tr><th>Product</th><th className="text-right">Forecast</th><th className="text-right">Last 13 weeks</th><th className="text-right">Change</th><th className="text-right">Average miss in tests</th><th>Forecast is</th></tr></thead>
      <tbody>{d.products.map((x: any) => <tr key={x.product_id} className={x === p ? 'bg-white/[.03]' : ''}><td><button className="text-left font-medium cursor-pointer hover:underline" onClick={() => setPick(x.product_id)}>{x.product}</button></td>{x.enough ? <><td className="text-right">{fmt(x.next_total)}</td><td className="text-right">{fmt(x.past_total)}</td><td className="text-right">{change(x)}</td><td className="text-right">{pct(x.error, 0)}</td><td><Badge tone={REL[x.reliability][1]}>{REL[x.reliability][0]}</Badge></td></> : <td colSpan={5} className="text-muted">{x.why}</td>}</tr>)}</tbody></table></Card>
    <Card title={p.product} action={<Select aria-label="Product" value={p.product_id} onChange={e => setPick(Number(e.target.value))}>{ok.map((x: any) => <option key={x.product_id} value={x.product_id}>{x.product}</option>)}</Select>}>
      <ForecastChart p={p} />
      <p className="text-sm text-soft mt-4 max-w-3xl">{p.method} did best in {p.tests} tests on past weeks. It missed by {pct(p.error, 0)} on average{p.error_last_week != null && <>; assuming the same as last week would have missed by {pct(p.error_last_week, 0)}</>}. The likely range held in {pct(p.inside_range, 0)} of the tested weeks.</p>
      {p.methods.length > 1 && <p className="text-xs text-muted mt-2">Methods tried: {p.methods.map((m: any) => `${m.name.toLowerCase()} ${pct(m.error, 0)}`).join(', ')}.</p>}</Card>
    <Notes items={d.notes} title="What a forecast cannot know" /></div>
}

function Stock() {
  const { datasetId } = useApp(); const [service, setService] = useState('0.95'); const [days, setDays] = useState('14')
  const { data: d, error } = useFetch<any>(datasetId ? `/api/stock?dataset_id=${datasetId}&service=${service}&review_days=${days}` : null)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner label="Working out how long stock lasts…" />
  if (!d.items.length) return <NoData t="No stock counts" why={d.why} />
  const act = d.items.filter((i: any) => ['urgent', 'order'].includes(i.status))
  return <div className="space-y-5">
    <div className="grid grid-cols-2 xl:grid-cols-4 gap-3"><Stat label="Needs restocking" value={act.length} sub={act.length ? act.map((i: any) => i.item).slice(0, 3).join(', ') : 'nothing right now'} tone={act.length ? 'text-warn' : ''} /><Stat label="Money in stock" value={inr(d.value)} sub={d.unvalued ? `${d.unvalued} items have no value on file` : 'all items valued'} /><Stat label="In excess stock" value={inr(d.excess_value)} sub="more than 90 days of sales" /><Stat label="Last counted" value={<span className="text-[1.5rem]">{day(d.counted)}</span>} sub={`${d.count_age_days} days ago`} tone={d.count_state === 'stale' ? 'text-warn' : ''} /></div>
    {d.count_state === 'stale' && <p role="status" className="rounded-2xl border border-warn/40 bg-warn/10 p-4 text-sm text-soft"><span className="text-warn font-medium">Stock today is not known.</span> The last count was on {day(d.counted)}, {d.count_age_days} days ago. The table shows that count and what it predicted. Load a new count before you order.</p>}
    <div className="flex flex-wrap gap-4 items-end"><label className="text-xs text-muted flex flex-col gap-1">Avoid shortages in<Select value={service} onChange={e => setService(e.target.value)}>{[['0.9', '90% of order cycles'], ['0.95', '95% of order cycles'], ['0.98', '98% of order cycles'], ['0.99', '99% of order cycles']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></label>
      <label className="text-xs text-muted flex flex-col gap-1">Orders are placed every<Select value={days} onChange={e => setDays(e.target.value)}>{[['7', 'week'], ['14', 'two weeks'], ['30', 'month']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></label></div>
    <Card><table className="w-full"><thead><tr><th>Item</th><th>Status</th><th className="text-right">Counted on {day(d.counted)}</th><th>Expected to run out</th><th className="text-right">Days to restock</th><th>On order</th><th className="text-right">Order when below</th><th className="text-right">Order now</th><th className="text-right">Excess</th></tr></thead>
      <tbody>{d.items.map((i: any) => <tr key={i.item}><td><span className="font-medium">{i.item}</span><span className="block text-xs text-muted">{i.type}</span></td><td><Badge tone={ST[i.status][1]}>{ST[i.status][0]}</Badge></td><td className="text-right">{fmt(i.units)}</td>
        {i.status === 'unknown' ? <td colSpan={6} className="text-xs text-muted min-w-[18rem]">{i.why}</td> : <><td>{i.runs_out ? <>{day(i.runs_out)}{i.forecast === 'past' && <span className="block text-xs text-warn">that day has passed</span>}</> : '–'}</td><td className="text-right">{fmt(i.lead_days)}</td><td className="text-xs text-soft">{i.on_order ? <>{fmt(i.on_order)}{i.next_delivery && <span className="block text-muted">due {day(i.next_delivery)}</span>}</> : '–'}</td><td className="text-right">{fmt(i.order_point)}</td><td className="text-right font-medium">{i.order_now ? fmt(i.order_now) : '–'}</td><td className="text-right">{i.excess_units && i.status === 'excess' ? inr(i.excess_value) : '–'}</td></>}</tr>)}</tbody></table></Card>
    <p className="text-xs text-muted">These are suggestions. The app never places an order.</p><Notes items={d.notes} /></div>
}

function Suppliers() {
  const { datasetId } = useApp()
  const { data: d, error } = useFetch<any>(datasetId ? `/api/suppliers?dataset_id=${datasetId}` : null)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner label="Comparing suppliers…" />
  if (!d.enough) return <NoData t="No purchases" why={d.why} />
  const late = (v: number | null) => v == null ? '' : v < 0.8 ? 'text-bad' : ''
  return <div className="space-y-5">
    {d.opportunities.length > 0 && <Card title="Possible savings"><ul className="divide-y divide-line">{d.opportunities.map((o: any) => <li key={o.title} className="py-3 grid md:grid-cols-[1fr_9rem] gap-x-4"><span className="text-sm font-medium">{o.title}</span><span className="font-display text-xl md:text-right">{inr(o.saving_year)}<span className="text-xs text-muted font-sans"> a year</span></span><span className="text-sm text-soft md:col-span-2 mt-1">{o.why} <span className="text-muted">{o.assumption}</span></span></li>)}</ul></Card>}
    <Card title="Suppliers" action={<span className="text-xs text-muted">{day(d.from)} to {day(d.to)}</span>}><table className="w-full"><thead><tr><th>Supplier</th><th>Supplies</th><th className="text-right">Orders</th><th className="text-right">On time</th><th className="text-right">Rejected</th><th className="text-right">Days to deliver</th><th className="text-right">Spend</th></tr></thead>
      <tbody>{d.suppliers.map((s: any) => <tr key={s.supplier}><td className="font-medium">{s.supplier}{s.few && <span className="ml-2"><Badge>too few orders</Badge></span>}</td><td className="text-soft">{s.materials.join(', ')}</td><td className="text-right">{s.orders}</td><td className={`text-right ${late(s.on_time)}`}>{pct(s.on_time, 0)}</td><td className="text-right">{pct(s.rejects)}</td><td className="text-right">{fmt(s.lead_days)}</td><td className="text-right">{inr(s.spend)}</td></tr>)}</tbody></table></Card>
    <Card title="Price by material"><div className="grid md:grid-cols-2 xl:grid-cols-3 gap-x-8 gap-y-6">{d.materials.map((m: any) => <div key={m.material}><h3 className="text-sm font-medium text-ink">{m.material}</h3>{m.price_change != null && <p className={`text-xs ${m.price_change > 0.03 ? 'text-warn' : 'text-muted'}`}>{m.price_change >= 0 ? 'Up' : 'Down'} {pct(Math.abs(m.price_change))} in three months{m.extra_cost > 0 && `, ${inr(m.extra_cost)} more spent`}</p>}
      <ul className="mt-2 text-sm text-soft space-y-1">{m.suppliers.map((s: any) => <li key={s.supplier} className="flex justify-between gap-3"><span>{s.supplier}</span><span title={s.price ? `Price on the order: ₹${s.price.toFixed(2)}` : undefined}>{s.real_price ? `₹${fmt(s.real_price, 2)}` : 'no price'}</span></li>)}</ul>{m.risks.map((r: string) => <p key={r} className="text-xs text-warn mt-1.5">{r}</p>)}</div>)}</div><p className="text-xs text-muted mt-4">Price for one good unit, after rejects.</p></Card>
    <Notes items={d.notes} /></div>
}

export default function DemandStock() {
  const see = useMe().data, all: [string, any, string[]][] = [['Demand', Demand, ['production']], ['Stock', Stock, ['production', 'operations', 'cost']], ['Suppliers', Suppliers, ['cost']]]
  const tabs = all.filter(t => t[2].every(k => see.includes(k)))
  const [tab, setTab] = useState(tabs[0]?.[0] ?? ''); const T = tabs.find(t => t[0] === tab)?.[1]
  return <div><Title t="Demand and Stock" d="What customers are likely to buy, what will run out, and which suppliers deliver." /><Tabs tabs={tabs.map(t => t[0])} value={tab} onChange={setTab} />{T && <T />}</div>
}
