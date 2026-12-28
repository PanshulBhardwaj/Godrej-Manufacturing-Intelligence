import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Link } from 'react-router-dom'
import { Calendar, Coins, Gauge, ListOrdered, ShieldCheck } from 'lucide-react'
import { useApp } from '../ctx'
import { Term } from '../components/help'
import { DatasetFreshness, Freshness, LowCoverage, Score } from '../components/reliability'
import { Card, Empty, ErrorBox, FilterBar, Spinner, Unavailable } from '../components/ui'
import { PALETTE, fmt, inr, monthLabel, pct, score, scoreTone, shortPlant as short, useFetch } from '../lib'

function pivot(rows: any[], key: string) {
  const by: Record<string, any> = {}
  rows.forEach(r => { (by[r.period] ||= { period: r.period, label: monthLabel(r.period) })[r.plant] = r[key] })
  return Object.values(by).sort((a: any, b: any) => a.period.localeCompare(b.period))
}

const Tri = ({ good, title }: { good: boolean | null; title: string }) => good == null ? null : (
  <svg width="14" height="12" viewBox="0 0 14 12" aria-label={title} role="img" className="mb-3"><title>{title}</title>
    <path d={good ? 'M7 1 13 11H1z' : 'M7 11 1 1h12z'} fill={good ? '#1fa463' : '#ff6a1a'} /></svg>)

function Capsule({ value, label, name, grad, top }: { value: number | null; label: string; name: string; grad: string; top?: string }) {
  const v = value == null ? 0 : Math.max(0, Math.min(1, value))
  return (
    <div className="flex flex-col items-center gap-2 flex-1 min-w-[3.2rem]">
      <div className="text-xs text-soft h-4">{top}</div>
      <div className="relative h-52 w-10 rounded-full hatch overflow-hidden border border-line bg-white/[.02]" role="img" aria-label={`${name}: ${label}`}>
        <div className="absolute bottom-0 inset-x-0 rounded-full" style={{ height: `${v * 100}%`, background: grad }} /></div>
      <span className="rounded-full bg-card2 border border-line text-xs text-soft px-1.5 py-1 max-w-full truncate" title={name}>{short(name)}</span>
    </div>)
}
const ORANGE = 'linear-gradient(to top,#e8470c,#ff7a1a)', PURPLE = 'linear-gradient(to top,#5b3fe0,#8b6cff)'

/** Five largest plants plus 'Other', so the ring stays readable with any number of plants. */
function topFive(plants: any[]) {
  if (plants.length <= 6) return plants
  const s = [...plants].sort((a, b) => (b.total_production || 0) - (a.total_production || 0))
  return [...s.slice(0, 5), { plant_id: 0, plant: `Other (${s.length - 5})`, total_production: s.slice(5).reduce((t, p) => t + (p.total_production || 0), 0) }]
}
function Donut({ plants: all, total }: { plants: any[]; total: number }) {
  const plants = topFive(all)
  const R = 118, cx = 140, cy = 140
  let cum = 0
  const labels = plants.map((p, i) => {
    const share = total ? p.total_production / total : 0
    const th = (90 - (cum + share / 2) * 360) * Math.PI / 180; cum += share
    return { i, share, x: cx + R * Math.cos(th), y: cy - R * Math.sin(th), name: p.plant }
  })
  return (
    <div className="relative mx-auto" style={{ width: 280, height: 280 }}>
      <p className="sr-only">Share of production: {plants.map(p => `${p.plant} ${fmt(p.total_production)}`).join(', ')}</p>
      <div aria-hidden="true"><PieChart width={280} height={280} accessibilityLayer={false}><Pie rootTabIndex={-1} data={plants} dataKey="total_production" nameKey="plant" innerRadius={84} outerRadius={108} paddingAngle={6} cornerRadius={14} startAngle={90} endAngle={-270} stroke="none" isAnimationActive={false}>
        {plants.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}</Pie></PieChart></div>
      <div className="absolute inset-0 grid place-items-center pointer-events-none text-center"><div><div className="font-display text-[2.6rem] leading-none">{fmt(total / 1e6, 1)}M</div><div className="text-xs text-muted mt-1">units produced</div></div></div>
      {labels.map(l => <span key={l.i} className="absolute -translate-x-1/2 -translate-y-1/2 rounded-full bg-white text-black text-xs font-semibold px-2.5 py-1 shadow" style={{ left: l.x, top: l.y }} title={l.name}>{Math.round(l.share * 100)}%</span>)}
    </div>)
}

export default function Overview() {
  const { query, datasetId } = useApp()
  const { data: d, error } = useFetch<any>(datasetId ? `/api/overview?${query()}` : null)
  if (error) return <><h1 className="font-display text-[2rem] md:text-[3rem] leading-none text-ink mb-5">Performance dashboard</h1><DatasetFreshness /><FilterBar /><ErrorBox message={error} /></>
  if (!d) return <Spinner />
  const n = d.network || {}, plants: any[] = d.plants || []
  const period = d.dataset ? `${d.dataset.date_min} – ${d.dataset.date_max}` : ''
  const Head = (
    <>
      <div className="flex items-center gap-4 flex-wrap mb-5">
        <h1 className="font-display text-[2.2rem] md:text-[3rem] leading-none text-ink">Performance dashboard</h1>
        <span className="inline-flex items-center gap-2 rounded-full bg-card2 border border-line text-sm text-soft px-4 py-2"><Calendar size={15} />{period}</span>
      </div>
      <p className="text-soft -mt-2 mb-5">Trends, comparisons and costs over a period you choose. For what needs a decision today, open <Link to="/home" className="text-accent underline underline-offset-4">Home</Link>.</p>
      <Freshness f={d.dataset?.freshness} />
    </>)
  if (d.empty) return <>{Head}<FilterBar /><Empty title="No records match these filters" hint={d.message} /></>

  const netSeries = (d.monthly_network || []).map((m: any) => ({ ...m, label: monthLabel(m.period).split(' ')[0] }))
  const lastLabel = netSeries[netSeries.length - 1]?.label
  const Tick = ({ x, y, payload }: any) => { const on = payload.value === lastLabel; return <g transform={`translate(${x},${y + 8})`}><rect x={-19} y={0} width={38} height={22} rx={11} fill={on ? '#fff' : 'rgba(255,255,255,.04)'} /><text y={15} textAnchor="middle" fontSize={11} fill={on ? '#000' : '#9c9ca8'}>{payload.value}</text></g> }
  const names = plants.map(p => p.plant)
  const total = n.total_production || 0
  const ranked = [...plants].sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99))
  const bar = (key: string, fmtr: (v: any) => string, colorFn?: (v: number) => string) => (
    <ResponsiveContainer><BarChart data={plants.filter(p => p[key] != null)} layout="vertical" margin={{ left: 40, right: 24 }}>
      <CartesianGrid horizontal={false} stroke="#222228" /><XAxis type="number" tickFormatter={fmtr} /><YAxis type="category" dataKey="plant" width={130} tick={{ fontSize: 12 }} />
      <Tooltip formatter={(v: any) => fmtr(v)} /><Bar dataKey={key} radius={[0, 8, 8, 0]}>{plants.map((p, i) => <Cell key={i} fill={colorFn ? colorFn(p[key]) : '#ff6a1a'} />)}</Bar></BarChart></ResponsiveContainer>)
  const line = (rows: any[], fmtr: (v: any) => string, domain?: any) => (
    <ResponsiveContainer><LineChart data={rows} margin={{ right: 16 }}><CartesianGrid stroke="#222228" /><XAxis dataKey="label" />
      <YAxis tickFormatter={fmtr} domain={domain} width={56} /><Tooltip formatter={(v: any) => fmtr(v)} /><Legend />
      {names.map((nm, i) => <Line key={nm} type="monotone" dataKey={nm} stroke={PALETTE[i % PALETTE.length]} strokeWidth={2.5} dot={false} connectNulls />)}</LineChart></ResponsiveContainer>)
  const ChartCard = ({ title, note, tall, children }: any) => <Card title={title}><div style={{ height: tall ? Math.max(256, plants.length * 46) : 256 }}>{children}</div>{note && <p className="text-xs text-muted mt-2">{note}</p>}</Card>
  const costGood = n.cost_index != null ? n.cost_index <= 1 : null
  const utilGood = n.capacity_utilization != null ? n.capacity_utilization >= 0.7 && n.capacity_utilization <= 0.9 : null

  return (
    <div className="space-y-5">
      <div>{Head}</div>
      <FilterBar />
      <div className="grid xl:grid-cols-[1fr_24rem] gap-5">
        <Card title="Production" action={<span className="inline-flex items-center gap-2 rounded-full bg-card2 border border-line text-xs text-soft px-3 py-1.5"><Calendar size={13} />{period}</span>}>
          <div className="grid sm:grid-cols-3 gap-6">
            <div><div className="text-sm text-muted">Total production</div><div className="flex items-start gap-2"><div className="font-display text-[2.7rem] leading-none whitespace-nowrap text-ink">{fmt(total / 1e6, 1)}<span className="text-2xl text-muted">M</span></div><Tri good={utilGood} title={utilGood ? 'Capacity use is in the healthy 70–90% band' : 'Capacity use is outside the 70–90% band'} /></div><div className="text-xs text-muted mt-1">units · {n.capacity_utilization != null ? `${pct(n.capacity_utilization, 0)} of capacity` : 'capacity not in data'}</div></div>
            <div><div className="text-sm text-muted"><Term k="manufacturing_cost">Manufacturing cost</Term></div><div className="flex items-start gap-2"><div className="font-display text-[2.7rem] leading-none whitespace-nowrap text-ink">{n.total_cost != null ? inr(n.total_cost).split(' ')[0] : '–'}<span className="text-2xl text-muted"> {n.total_cost != null ? inr(n.total_cost).split(' ')[1] : ''}</span></div><Tri good={costGood} title={costGood ? 'Cost is at or below the reference' : 'Cost is above the reference'} /></div><div className="text-xs text-muted mt-1">{n.cost_index != null ? `cost index ${n.cost_index.toFixed(2)} (1.00 = reference)` : 'cost not in data'}</div></div>
            <div><div className="text-sm text-muted"><Term k="score">Average plant score</Term></div><div className="flex items-start gap-2"><div className={`font-display text-[2.7rem] leading-none whitespace-nowrap ${scoreTone(d.avg_score)}`}>{score(d.avg_score)}</div><Tri good={d.avg_score == null ? null : d.avg_score >= 75} title={d.avg_score >= 75 ? 'Strong' : 'Room to improve'} /></div><div className="text-xs text-muted mt-1">out of 100 · {d.scored_count === d.plant_count ? `${d.plant_count} plants` : `${d.scored_count} of ${d.plant_count} plants have enough data`}</div></div>
          </div>
          <div className="h-60 mt-4"><ResponsiveContainer><AreaChart data={netSeries} margin={{ right: 26, left: 0, bottom: 12 }}>
            <defs><linearGradient id="g1" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#8b6cff" stopOpacity={0.45} /><stop offset="100%" stopColor="#8b6cff" stopOpacity={0.02} /></linearGradient></defs>
            <CartesianGrid stroke="#2a2a32" strokeDasharray="4 4" vertical={false} /><XAxis dataKey="label" tick={<Tick />} axisLine={false} tickLine={false} interval={0} height={36} />
            <YAxis tickFormatter={v => fmt(v / 1e6, 1) + 'M'} width={48} axisLine={false} tickLine={false} domain={['auto', 'auto']} /><Tooltip formatter={(v: any) => fmt(v) + ' units'} />
            <Area type="monotone" dataKey="production" stroke="#8b6cff" strokeWidth={2.5} fill="url(#g1)" name="Monthly production" /></AreaChart></ResponsiveContainer></div>
        </Card>
        <Card title="Capacity used">
          {/* It scrolls when there are many plants, so the keyboard must reach it. */}
          {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
          <div tabIndex={0} role="group" aria-label="One column for each plant" className="flex gap-1 items-end justify-between overflow-x-auto pb-1">{plants.map(p => <Capsule key={p.plant_id} value={p.capacity_utilization} label={p.capacity_utilization != null ? pct(p.capacity_utilization, 0) : 'n/a'} name={p.plant} grad={ORANGE} top={p.capacity_utilization != null ? pct(p.capacity_utilization, 0) : 'n/a'} />)}</div>
          <p className="text-xs text-muted mt-3">Orange = output as a share of capacity; striped = unused capacity.</p>
          <Link to="/rankings" className="mt-4 flex items-center gap-3 rounded-2xl border border-line bg-black/30 hover:border-white/40 transition-colors duration-150 px-4 py-3"><span className="h-8 w-8 rounded-full bg-orange grid place-items-center text-white"><ListOrdered size={15} /></span><span className="flex-1 text-sm text-soft">Plant ranking</span><span className="text-sm text-ink">Details</span></Link>
        </Card>
      </div>

      <div className="grid xl:grid-cols-[1fr_1fr_24rem] gap-5">
        <Card title="Plant scores" action={<span className="text-xs text-muted">out of 100</span>}>
          {/* It scrolls when there are many plants, so the keyboard must reach it. */}
          {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
          <div tabIndex={0} role="group" aria-label="One column for each plant" className="flex gap-1 items-end justify-between overflow-x-auto pb-1">{plants.map(p => <Capsule key={p.plant_id} value={p.score != null ? p.score / 100 : null} label={score(p.score)} name={p.plant} grad={PURPLE} top={p.score != null ? `${Math.round(p.score)}` : 'n/a'} />)}</div>
          <ul className="mt-3 text-xs text-muted flex flex-wrap gap-x-4 gap-y-1">{plants.map(p => <li key={p.plant_id} title={p.reliability?.text}>{short(p.plant)}: <span className={p.coverage < 0.95 ? 'text-warn' : ''}>{p.score == null ? 'not scored, ' : ''}{pct(p.coverage, 0)} of data</span></li>)}</ul>
          <p className="text-xs text-muted mt-3">Best: <b className="text-good">{d.best?.plant ?? '–'}</b>{d.lowest ? <> · Needs most attention: <b className="text-orange">{d.lowest.plant}</b></> : null}</p>
        </Card>
        <Card title="Quality, cost and uptime">
          <div className="flex gap-1.5 h-9" role="img" aria-label="Share of production by plant">{plants.map((p, i) => <div key={p.plant_id} style={{ width: `${total ? p.total_production / total * 100 : 0}%`, background: PALETTE[i % PALETTE.length] }} className="rounded-full grid place-items-center text-xs font-semibold text-black overflow-hidden">{total && p.total_production / total >= 0.12 ? `${Math.round(p.total_production / total * 100)}%` : ''}</div>)}</div>
          <div className="flex justify-between text-xs text-muted mt-2"><span>Share of production by plant</span><span>{plants.length} plants</span></div>
          <div className="border-t border-line mt-4 pt-3 space-y-3">
            {[{ i: ShieldCheck, l: 'Quality acceptance', v: n.acceptance_rate != null ? pct(n.acceptance_rate, 2) : null, c: n.rejection_rate != null ? `${pct(n.rejection_rate, 2)} rejected` : '' },
              { i: Coins, l: 'Manufacturing cost', v: n.total_cost != null ? inr(n.total_cost) : null, c: n.cost_index != null ? `${n.cost_index >= 1 ? '+' : '−'}${Math.abs((n.cost_index - 1) * 100).toFixed(1)}% vs ref` : '' },
              { i: Gauge, l: 'Machine downtime', v: n.downtime_hours != null ? `${fmt(n.downtime_hours)} h` : null, c: n.machine_availability != null ? `${pct(n.machine_availability, 1)} up` : '' }].map(r => (
              <div key={r.l} className="flex items-center gap-3"><span className="h-11 w-11 rounded-full bg-card2 border border-line grid place-items-center text-soft shrink-0"><r.i size={18} /></span>
                <div className="flex-1 min-w-0"><div className="text-xs text-muted">{r.l}</div><div className="font-display text-[1.7rem] leading-tight">{r.v ?? <Unavailable />}</div></div>
                {r.c && <span className="rounded-full bg-card2 border border-line text-xs text-soft px-3 py-1.5">{r.c}</span>}</div>))}
          </div>
        </Card>
        <Card title="Production mix">
          <Donut plants={plants} total={total} />
          <div className={`grid gap-2 mt-4`} style={{ gridTemplateColumns: `repeat(${Math.min(3, ranked.length)}, minmax(0,1fr))` }}>
            {ranked.slice(0, 3).map(p => { const i = plants.findIndex(x => x.plant_id === p.plant_id); return (
              <div key={p.plant_id} className="rounded-xl border border-line bg-black/30 p-2.5"><div className="flex items-center gap-1.5 text-xs text-muted"><i className="h-2 w-2 rounded-full inline-block" style={{ background: PALETTE[i % PALETTE.length] }} /><span className="truncate">{short(p.plant)}</span></div>
                <div className="mt-1.5"><Score p={p} /></div><div className="h-1 rounded-full bg-card2 mt-1.5"><div className="h-full rounded-full" style={{ width: `${p.score ?? 0}%`, background: PALETTE[i % PALETTE.length] }} /></div></div>) })}
          </div>
        </Card>
      </div>

      <LowCoverage plants={plants} />
      <h2 className="font-display text-[1.8rem] pt-2">More detail</h2>
      <div className="grid lg:grid-cols-2 gap-5">
        <ChartCard tall title="Plant performance score" note={<>Weighted score out of 100. Plants with too little data are left out. <Link className="text-accent underline" to="/rankings">See how each score is built</Link></>}>{bar('score', v => Number(v).toFixed(1), v => v >= 75 ? '#34c77b' : v >= 55 ? '#f5b342' : '#ff7a70')}</ChartCard>
        <ChartCard tall title="Production quantity by plant">{bar('total_production', v => fmt(v / 1e6, 2) + 'M')}</ChartCard>
        <ChartCard tall title="Manufacturing cost index" note="Actual cost ÷ reference cost for the same product mix. 1.00 = reference; lower is cheaper.">{plants.some(p => p.cost_index != null) ? bar('cost_index', v => Number(v).toFixed(3)) : <Empty title="No cost data in this dataset" />}</ChartCard>
        <ChartCard tall title="Quality acceptance rate">{plants.some(p => p.acceptance_rate != null) ? bar('acceptance_rate', v => pct(v, 2)) : <Empty title="No rejection data in this dataset" />}</ChartCard>
        <ChartCard tall title="Capacity utilization" note="Scoring treats 70–90% as the healthy band; above that flexibility and resilience fall.">{plants.some(p => p.capacity_utilization != null) ? bar('capacity_utilization', v => pct(v, 0)) : <Empty title="No capacity data in this dataset" />}</ChartCard>
        <ChartCard title="Monthly production (units)">{line(pivot(d.monthly, 'production'), v => fmt(v / 1e6, 1) + 'M')}</ChartCard>
        <ChartCard title="Plant performance trend (monthly score)">{line(pivot(d.monthly, 'score'), v => Number(v).toFixed(0), [0, 100])}</ChartCard>
      </div>
    </div>)
}
