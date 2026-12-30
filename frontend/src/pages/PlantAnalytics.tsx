import { usePlantLook } from '../components/plantfocus'
import { useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Download } from 'lucide-react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Empty, ErrorBox, FilterBar, ScoreCell, Select, Spinner, Tabs } from '../components/ui'
import { DatasetFreshness, Freshness, Missing, Score } from '../components/reliability'
import ScoreExplain from '../components/ScoreExplain'
import { download, fmt, inr, monthLabel, pct, useFetch } from '../lib'
import { C } from '../theme'
import { PageTitle } from '../components/page'

const GR = ['day', 'week', 'month', 'quarter', 'year']

function PlantView({ id }: { id: number }) {
  const { query } = useApp()
  const [gran, setGran] = useState('month')
  const [err, setErr] = useState('')
  const d = useFetch<any>(`/api/plants/${id}/analytics?${query()}`)
  const t = useFetch<any>(`/api/trends?${query({ plant_ids: id, granularity: gran })}`)
  if (d.error) return <ErrorBox message={d.error} />
  if (!d.data) return <Spinner />
  const p = d.data.plant, r = d.data.result
  const rows = (t.data?.rows || []).map((x: any) => ({ ...x, label: gran === 'day' || gran === 'week' ? x.period.slice(5) : gran === 'year' ? x.period.slice(0, 4) : monthLabel(x.period) }))
  const ch = (key: string, name: string, f: (v: any) => string, domain?: any) => (
    <Card title={name}><div className="h-52">{rows.some((x: any) => x[key] != null) ? <ResponsiveContainer><LineChart data={rows} margin={{ right: 12 }}><CartesianGrid stroke={C.grid} />
      <XAxis dataKey="label" tick={{ fontSize: 13 }} minTickGap={20} /><YAxis tickFormatter={f} domain={domain} tick={{ fontSize: 13 }} width={64} /><Tooltip formatter={(v: any) => f(v)} />
      <Line type="monotone" dataKey={key} stroke={C.brand} strokeWidth={2} dot={rows.length < 30} connectNulls /></LineChart></ResponsiveContainer> : <Empty title="Not available" hint="Needs data not present in this dataset, or a longer period." />}</div></Card>)
  const k = r?.kpis || {}
  return (
    <div className="space-y-4">
      {d.data.freshness?.to !== d.data.dataset?.freshness?.to && <Freshness f={{ ...d.data.freshness, title: `${p.name}: ${d.data.freshness.title.toLowerCase()}` }} />}
      <Card title={<>{p.name} <span className="text-muted font-normal">· {p.location}, {p.state} · {p.region}</span></>} action={<div className="flex items-center gap-3">
        <Badge tone={p.status === 'Operational' ? 'green' : 'amber'}>{p.status}</Badge>
        <Btn kind="ghost" onClick={() => download(`/api/export/plant/${id}?${query({ format: 'xlsx' })}`).catch(e => setErr(e.message))}><Download size={14} />Plant report</Btn></div>}>
        {err && <ErrorBox message={err} />}
        <div className="grid sm:grid-cols-4 gap-4 text-sm">
          <div><div className="text-xs text-muted">Overall score</div><div className="mt-1">{r ? <Score p={r} big /> : <span className="font-display text-3xl">–</span>}</div></div>
          <div><div className="text-xs text-muted">Rank</div><div className="font-display text-3xl text-ink">{r?.rank ?? '–'}<span className="text-sm text-dim"> of {d.data.network_size}</span></div></div>
          <div><div className="text-xs text-muted">Registered capacity</div><div className="font-medium">{p.registered_capacity_units_per_day ? fmt(p.registered_capacity_units_per_day) + ' units/day' : '–'}</div></div>
          <div><div className="text-xs text-muted">Capabilities</div><div>{(p.capabilities || []).join(', ') || '–'}</div></div>
        </div>
        {r?.reliability && r.reliability.level !== 'full' && <div className="mt-4 rounded-xl border border-warn/40 bg-warn/10 p-3 text-sm"><p className="text-warn font-medium">{r.reliability.label}</p><p className="text-soft mt-0.5">{r.reliability.text}</p><Missing r={r.reliability} /></div>}
        {p.is_demo && <p className="text-xs text-muted mt-3">{p.notes}</p>}
      </Card>
      {!r ? <Empty title="No data for this plant in the selected period" /> : <>
        <div className="glass rounded-panel px-5 py-5 grid grid-cols-2 md:grid-cols-4 gap-x-6 gap-y-5">
          {[['Production', fmt(k.total_production) + ' units'], ['Avg daily output', fmt(k.avg_daily_output)], ['Cost index', k.cost_index?.toFixed(3) ?? 'n/a'], ['Total cost', k.total_cost != null ? inr(k.total_cost) : 'n/a'],
            ['Rejection rate', k.rejection_rate != null ? pct(k.rejection_rate, 2) : 'n/a'], ['Capacity utilization', k.capacity_utilization != null ? pct(k.capacity_utilization) : 'n/a'],
            ['Machine availability', k.machine_availability != null ? pct(k.machine_availability) : 'n/a'], ['On-time delivery', k.on_time_delivery != null ? pct(k.on_time_delivery) : 'n/a'],
            ['Downtime (h)', k.downtime_hours != null ? fmt(k.downtime_hours) : 'n/a'], ['Plan achievement', k.target_achievement != null ? pct(k.target_achievement) : 'n/a'],
            ['Lead time (days)', k.lead_time_days?.toFixed(1) ?? 'n/a'], ['Remaining capacity', k.remaining_capacity != null ? fmt(k.remaining_capacity) : 'n/a']].map(([a, b]) =>
            <div key={a} className="px-1"><div className="text-xs text-muted">{a}</div><div className="font-semibold text-[1.08rem] mt-0.5">{b}</div></div>)}
        </div>
        <div className="flex items-center gap-2 text-sm"><span className="text-muted">Trend interval</span><Select aria-label="Trend interval" value={gran} onChange={e => setGran(e.target.value)}>{GR.map(g => <option key={g}>{g}</option>)}</Select>
          {t.data?.note && <span className="text-xs text-warn">{t.data.note}</span>}{gran === 'day' && <span className="text-xs text-muted">Scores are calculated for week and longer intervals.</span>}</div>
        <div className="grid lg:grid-cols-3 gap-4">
          {ch('production', 'Production (units)', v => fmt(v / 1000, 0) + 'k')}{ch('score', 'Performance score', v => Number(v).toFixed(0), [0, 100])}{ch('cost_index', 'Cost index', v => Number(v).toFixed(3))}
          {ch('rejection_rate', 'Rejection rate', v => pct(v, 2))}{ch('utilization', 'Capacity utilization', v => pct(v, 0))}{ch('availability', 'Machine availability', v => pct(v, 1))}
        </div>
        <Card title="Historical ranking (monthly, within the selected period)"><table className="w-full"><thead><tr><th>Month</th><th>Score</th><th>Rank</th></tr></thead>
          <tbody>{d.data.history.map((h: any) => <tr key={h.period}><td>{monthLabel(h.period)}</td><td><ScoreCell v={h.score} /></td><td>{h.rank ? `${h.rank} of ${h.of}` : '–'}</td></tr>)}</tbody></table></Card>
        <Card title="How the score is built"><ScoreExplain r={r} /></Card></>}
      <Card title="Compatible products (master data)"><table className="w-full"><thead><tr><th>Product</th><th>Category</th><th>Compatible</th><th>Approval</th><th>Capacity (units/day)</th></tr></thead>
        <tbody>{d.data.compatibility.map((c: any) => <tr key={c.product_id}><td>{c.product}</td><td>{c.category}</td><td>{c.is_compatible ? 'Yes' : 'No'}</td><td>{c.approval_status}</td><td>{fmt(c.daily_capacity_units)}</td></tr>)}</tbody></table></Card>
    </div>)
}

function Compare() {
  const { color } = usePlantLook()
  const { plants, query } = useApp()
  const [ids, setIds] = useState<number[]>([])
  const [err, setErr] = useState('')
  useEffect(() => { if (!ids.length && plants.length >= 2) setIds(plants.slice(0, 2).map(p => p.id)) }, [plants])
  const c = useFetch<any>(ids.length >= 2 ? `/api/compare?${query({ plant_ids: ids.join(',') })}` : null)
  const rows: [string, (k: any) => string][] = [
    ['Total production (units)', k => fmt(k.total_production)], ['Avg daily output', k => fmt(k.avg_daily_output)], ['Plan achievement', k => k.target_achievement != null ? pct(k.target_achievement) : 'n/a'],
    ['Cost index (1.00 = ref)', k => k.cost_index?.toFixed(3) ?? 'n/a'], ['Total cost', k => k.total_cost != null ? inr(k.total_cost) : 'n/a'], ['Acceptance rate', k => k.acceptance_rate != null ? pct(k.acceptance_rate, 2) : 'n/a'],
    ['Rejection rate', k => k.rejection_rate != null ? pct(k.rejection_rate, 2) : 'n/a'], ['Capacity utilization', k => k.capacity_utilization != null ? pct(k.capacity_utilization) : 'n/a'],
    ['Machine availability', k => k.machine_availability != null ? pct(k.machine_availability) : 'n/a'], ['Downtime hours', k => k.downtime_hours != null ? fmt(k.downtime_hours) : 'n/a'],
    ['On-time delivery', k => k.on_time_delivery != null ? pct(k.on_time_delivery) : 'n/a'], ['Lead time (days)', k => k.lead_time_days?.toFixed(1) ?? 'n/a']]
  const cats = c.data && !c.data.empty ? Object.keys(c.data.plants[0].categories).filter(x => c.data.weights[x] > 0) : []
  const chart = cats.map(cat => ({ cat: cat[0].toUpperCase() + cat.slice(1), ...Object.fromEntries((c.data.plants as any[]).map(p => [p.plant, p.categories[cat].score])) }))
  return (
    <div className="space-y-4">
      <Card title="Choose plants (two or more)"><div className="flex flex-wrap gap-4">{plants.map(p => <label key={p.id} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={ids.includes(p.id)} onChange={e => setIds(e.target.checked ? [...ids, p.id] : ids.filter(x => x !== p.id))} />{p.name}</label>)}</div></Card>
      {ids.length < 2 ? <Empty title="Select at least two plants" /> : c.error ? <ErrorBox message={c.error} /> : !c.data ? <Spinner /> : c.data?.empty ? <Empty title="No data" hint={c.data.message} /> : c.data && <>
        <Card title="Side-by-side KPIs" action={<Btn kind="ghost" onClick={() => download(`/api/export/comparison?${query({ plant_ids: ids.join(','), format: 'xlsx' })}`).catch(e => setErr(e.message))}><Download size={14} />Export</Btn>}>
          {err && <ErrorBox message={err} />}
          <table className="w-full"><thead><tr><th></th>{c.data.plants.map((p: any) => <th key={p.plant_id}>{p.plant}</th>)}</tr></thead><tbody>
            <tr><td className="font-medium">Overall score</td>{c.data.plants.map((p: any) => <td key={p.plant_id}><Score p={p} /> <span className="text-xs text-muted">{p.rank ? `rank ${p.rank}` : 'not ranked'}</span></td>)}</tr>
            {rows.map(([l, f]) => <tr key={l}><td className="text-soft">{l}</td>{c.data.plants.map((p: any) => <td key={p.plant_id}>{f(p.kpis)}</td>)}</tr>)}</tbody></table></Card>
        {c.data.plants.filter((p: any) => !p.reliability?.comparable).map((p: any) => <p key={p.plant_id} className="text-sm text-warn rounded-xl border border-warn/40 p-3">{p.plant}: {p.reliability.label}. {p.reliability.text}</p>)}
        <Card title="Category scores"><div className="h-72"><ResponsiveContainer><BarChart data={chart}><CartesianGrid stroke={C.grid} vertical={false} /><XAxis dataKey="cat" /><YAxis domain={[0, 100]} /><Tooltip /><Legend />
          {c.data.plants.map((p: any) => <Bar key={p.plant} dataKey={p.plant} fill={color(p.plant_id)} radius={[3, 3, 0, 0]} />)}</BarChart></ResponsiveContainer></div></Card></>}
    </div>)
}

export default function PlantAnalytics() {
  const { plants } = useApp()
  const { id } = useParams(); const nav = useNavigate()
  const [tab, setTab] = useState('Plant detail')
  const pid = id ? Number(id) : plants[0]?.id
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4"><PageTitle className="" />
        {tab === 'Plant detail' && <Select aria-label="Plant" value={pid ?? ''} onChange={e => nav(`/plants/${e.target.value}`)}>{plants.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select>}</div>
      <DatasetFreshness />
      <FilterBar showProduct showPlants={false} />
      <Tabs tabs={['Plant detail', 'Compare plants']} value={tab} onChange={setTab} />
      {tab === 'Plant detail' ? (pid ? <PlantView id={pid} key={pid} /> : <Empty title="No plants registered" />) : <Compare />}
    </div>)
}
