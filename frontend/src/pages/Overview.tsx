import { Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis, Cell } from 'recharts'
import { Link } from 'react-router-dom'
import { useApp } from '../ctx'
import { Badge, Card, Empty, ErrorBox, FilterBar, ScoreCell, Spinner, Stat, Unavailable, pillGhost, pillPrimary } from '../components/ui'
import { PALETTE, fmt, inr, monthLabel, pct, score, scoreTone, useFetch } from '../lib'

function pivot(rows: any[], key: string) {
  const by: Record<string, any> = {}
  rows.forEach(r => { (by[r.period] ||= { period: r.period, label: monthLabel(r.period) })[r.plant] = r[key] })
  return Object.values(by).sort((a: any, b: any) => a.period.localeCompare(b.period))
}

const ChartCard = ({ title, note, children }: any) => <Card title={title}><div className="h-64">{children}</div>{note && <p className="text-xs text-muted mt-2">{note}</p>}</Card>

export default function Overview() {
  const { query, datasetId } = useApp()
  const { data: d, loading, error } = useFetch<any>(datasetId ? `/api/overview?${query()}` : null)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  if (d.empty) return <><FilterBar /><Empty title="No records match these filters" hint={d.message} /></>
  const n = d.network, plants: any[] = d.plants
  const names = plants.map(p => p.plant)
  const netSeries = (d.monthly_network || []).map((m: any) => ({ ...m, label: monthLabel(m.period) }))
  const bar = (key: string, fmtr: (v: any) => string, colorFn?: (v: number) => string) => (
    <ResponsiveContainer><BarChart data={plants.filter(p => p[key] != null)} layout="vertical" margin={{ left: 40, right: 24 }}>
      <CartesianGrid horizontal={false} stroke="#222225" /><XAxis type="number" tickFormatter={fmtr} /><YAxis type="category" dataKey="plant" width={130} tick={{ fontSize: 12 }} />
      <Tooltip formatter={(v: any) => fmtr(v)} /><Bar dataKey={key} radius={[0, 3, 3, 0]}>{plants.map((p, i) => <Cell key={i} fill={colorFn ? colorFn(p[key]) : '#c6e86b'} />)}</Bar></BarChart></ResponsiveContainer>)
  const line = (rows: any[], fmtr: (v: any) => string, domain?: any) => (
    <ResponsiveContainer><LineChart data={rows} margin={{ right: 16 }}><CartesianGrid stroke="#222225" /><XAxis dataKey="label" tick={{ fontSize: 12 }} />
      <YAxis tickFormatter={fmtr} domain={domain} tick={{ fontSize: 12 }} width={56} /><Tooltip formatter={(v: any) => fmtr(v)} /><Legend />
      {names.map((nm, i) => <Line key={nm} type="monotone" dataKey={nm} stroke={PALETTE[i % PALETTE.length]} strokeWidth={2} dot={false} connectNulls />)}</LineChart></ResponsiveContainer>)
  return (
    <div>
      <h1 className="font-display text-[2.6rem] leading-tight text-ink mb-4">Overview</h1>
      <FilterBar />
      <div className="grid xl:grid-cols-[1fr_22rem] gap-5 mb-5">
        <section className="rounded-3xl border border-line bg-gradient-to-b from-[#13150c] to-card p-6 md:p-7">
          <div className="flex items-start justify-between gap-3">
            <div><div className="text-xs text-muted">Average plant performance score</div>
              <div className={`font-display text-[4.5rem] leading-none mt-2 ${scoreTone(d.avg_score)}`}>{score(d.avg_score)}<span className="text-2xl text-dim"> / 100</span></div>
              <div className="text-sm text-muted mt-2">{d.plant_count} plants · {fmt(n.total_production)} units produced</div></div>
            <span className="rounded-full bg-card2/80 border border-line text-xs text-soft px-3 py-1.5">{d.dataset.date_min} – {d.dataset.date_max}</span>
          </div>
          <div className="h-52 mt-4"><ResponsiveContainer><AreaChart data={netSeries} margin={{ right: 8, left: 0 }}>
            <defs><linearGradient id="g1" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#c6e86b" stopOpacity={0.35} /><stop offset="100%" stopColor="#c6e86b" stopOpacity={0} /></linearGradient></defs>
            <CartesianGrid stroke="#222225" /><XAxis dataKey="label" /><YAxis tickFormatter={v => fmt(v / 1e6, 1) + 'M'} width={48} domain={['auto', 'auto']} /><Tooltip formatter={(v: any) => fmt(v) + ' units'} />
            <Area type="monotone" dataKey="production" stroke="#c6e86b" strokeWidth={2.5} fill="url(#g1)" name="Monthly production" /></AreaChart></ResponsiveContainer></div>
          <div className="flex flex-wrap items-end justify-between gap-4 mt-3">
            <div className="flex gap-8 text-sm">
              <div><div className="text-xs text-muted">Quality acceptance</div><div className="font-display text-2xl">{n.acceptance_rate != null ? pct(n.acceptance_rate, 2) : <Unavailable />}</div></div>
              <div><div className="text-xs text-muted">Capacity utilisation</div><div className="font-display text-2xl">{n.capacity_utilization != null ? pct(n.capacity_utilization, 0) : <Unavailable />}</div></div>
              <div><div className="text-xs text-muted">Total cost</div><div className="font-display text-2xl">{n.total_cost != null ? inr(n.total_cost) : <Unavailable />}</div></div>
              <div><div className="text-xs text-muted">Downtime</div><div className="font-display text-2xl">{n.downtime_hours != null ? fmt(n.downtime_hours) + ' h' : <Unavailable />}</div></div>
            </div>
            <div className="flex gap-2"><Link to="/selection" className={pillPrimary}>Plan a product</Link><Link to="/optimization" className={pillGhost}>Optimise an order</Link></div>
          </div>
        </section>
        <div className="space-y-5">
          <Card title="Production mix"><div className="relative h-44"><ResponsiveContainer><PieChart><Pie isAnimationActive={false} data={plants} dataKey="total_production" nameKey="plant" innerRadius="68%" outerRadius="92%" paddingAngle={3} stroke="none" cornerRadius={8}>
            {plants.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}</Pie><Tooltip formatter={(v: any) => fmt(v) + ' units'} /></PieChart></ResponsiveContainer>
            <div className="absolute inset-0 grid place-items-center pointer-events-none text-center"><div><div className="font-display text-3xl">{fmt(n.total_production / 1e6, 1)}M</div><div className="text-xs text-muted">units</div></div></div></div>
            <ul className="mt-2 space-y-1.5 text-sm">{plants.map((p, i) => <li key={p.plant_id} className="flex items-center justify-between"><span className="flex items-center gap-2 text-soft"><i className="h-2.5 w-2.5 rounded-full inline-block" style={{ background: PALETTE[i % PALETTE.length] }} />{p.plant}</span><b className="font-medium">{pct(p.total_production / n.total_production, 0)}</b></li>)}</ul></Card>
          <Card title="Ranking"><ul className="space-y-3">{plants.map(p => <li key={p.plant_id} className="flex items-center justify-between gap-3"><div><div className="text-sm font-medium">{p.rank ? `${p.rank}. ` : ''}{p.plant}</div>
            <div className="text-xs text-muted">{p.rank === 1 ? 'Best performing' : p.rank === d.plant_count ? 'Needs most attention' : 'In range'}</div></div><ScoreCell v={p.score} /></li>)}</ul>
            <Link to="/rankings" className="block text-center text-sm text-accent mt-4 hover:underline">See how scores are built</Link></Card>
        </div>
      </div>
      <div className="grid lg:grid-cols-2 gap-5">
        <ChartCard title="Plant performance score" note={<>Weighted score out of 100. <Link className="text-accent underline" to="/rankings">See how each score is built</Link></>}>{bar('score', v => Number(v).toFixed(1), v => v >= 75 ? '#7ddc9b' : v >= 55 ? '#f2b94b' : '#ff8f87')}</ChartCard>
        <ChartCard title="Production quantity by plant">{bar('total_production', v => fmt(v / 1e6, 2) + 'M')}</ChartCard>
        <ChartCard title="Manufacturing cost index" note="Actual cost ÷ reference cost for the same product mix. 1.00 = reference; lower is cheaper.">{plants.some(p => p.cost_index != null) ? bar('cost_index', v => Number(v).toFixed(3)) : <Empty title="No cost data in this dataset" />}</ChartCard>
        <ChartCard title="Quality acceptance rate">{plants.some(p => p.acceptance_rate != null) ? bar('acceptance_rate', v => pct(v, 2)) : <Empty title="No rejection data in this dataset" />}</ChartCard>
        <ChartCard title="Capacity utilization" note="Scoring treats 70–90% as the healthy band; above that flexibility and resilience fall.">{plants.some(p => p.capacity_utilization != null) ? bar('capacity_utilization', v => pct(v, 0)) : <Empty title="No capacity data in this dataset" />}</ChartCard>
        <ChartCard title="Monthly production (units)">{line(pivot(d.monthly, 'production'), v => fmt(v / 1e6, 1) + 'M')}</ChartCard>
        <ChartCard title="Plant performance trend (monthly score)">{line(pivot(d.monthly, 'score'), v => Number(v).toFixed(0), [0, 100])}</ChartCard>
      </div>
    </div>)
}
