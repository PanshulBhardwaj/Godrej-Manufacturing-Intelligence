import { useEffect, useRef, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Empty, ErrorBox, Select, Spinner } from '../components/ui'
import { api, fmt, inr, pct, shortPlant } from '../lib'

const Big = ({ label, value, sub, good }: { label: string; value: string; sub?: string; good?: boolean | null }) => (
  <div className="rounded-2xl glass px-5 py-4"><div className="text-xs text-muted">{label}</div>
    <div className={`font-display text-[2.3rem] leading-none mt-2 ${good == null ? 'text-ink' : good ? 'text-good' : 'text-bad'}`}>{value}</div>{sub && <div className="text-xs text-muted mt-1.5">{sub}</div>}</div>)

export default function Backtest() {
  const { datasetId, products, dataset } = useApp()
  const [windowDays, setWindowDays] = useState('28')
  const [product, setProduct] = useState('')
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const live = useRef(datasetId); live.current = datasetId
  useEffect(() => { setRes(null); setErr('') }, [datasetId])
  const run = async () => {
    setBusy(true); setErr('')
    const at = datasetId
    try { const r = await api('/api/backtests', { body: { dataset_id: datasetId, window_days: Number(windowDays), product_ids: product ? [Number(product)] : undefined } }); if (at === live.current) setRes(r) }
    catch (e: any) { setErr(e.message); setRes(null) } finally { setBusy(false) }
  }
  const s = res?.summary
  const chart = (res?.windows || []).map((w: any) => ({ label: `${w.product.split(' ')[0]} ${w.window_start.slice(5)}`, saving: Math.round(w.saving), outcome: w.outcome }))
  return (
    <div>
      <div className="mb-5"><h1 className="font-display text-[2.6rem] leading-tight text-ink">Recommendation accuracy</h1>
        <p className="text-sm text-muted mt-1 max-w-3xl">Replay past production through the recommendation engine. For each period the engine only sees the history before it, then its split is compared with what was actually done, both valued at each plant's real cost in that period.</p></div>
      <div className="glass rounded-3xl p-5 flex flex-wrap items-end gap-4 mb-5">
        <label className="text-xs text-muted flex flex-col gap-1.5">Window length<Select value={windowDays} onChange={e => setWindowDays(e.target.value)}>{[['14', '2 weeks'], ['28', '4 weeks'], ['56', '8 weeks']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></label>
        <label className="text-xs text-muted flex flex-col gap-1.5">Product<Select value={product} onChange={e => setProduct(e.target.value)}><option value="">All products</option>{products.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></label>
        <Btn onClick={run} disabled={busy || !datasetId}>{busy ? 'Replaying…' : 'Run backtest'}</Btn>
        <span className="text-xs text-dim">Dataset: {dataset?.name} · needs about 2 months of history or more</span>
      </div>
      {err && <ErrorBox message={err} />}
      {busy ? <Spinner label="Replaying past orders…" /> : !res ? <Empty title="See how the method would have done" hint="Pick a window and run. You get the estimated cost and quality difference, how often the method would have been cheaper, and what the test cannot prove." /> : <div className="space-y-5">
        {res.limits[0]?.startsWith('SIMULATED') && <div className="rounded-2xl border border-warn/40 bg-warn/10 text-warn text-sm px-5 py-3" role="note">{res.limits[0]}</div>}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <Big label="Estimated cost difference" value={`${s.saving >= 0 ? '−' : '+'}${inr(Math.abs(s.saving))}`} sub={`${s.windows} product-windows · ${fmt(s.units)} units`} good={Math.abs(s.saving_pct) < 0.0005 ? null : s.saving > 0} />
          <Big label="As a share of actual cost" value={`${s.saving_pct >= 0 ? '−' : '+'}${Math.abs(s.saving_pct * 100).toFixed(2)}%`} good={Math.abs(s.saving_pct) < 0.0005 ? null : s.saving > 0} />
          <Big label="Per million units" value={`${s.saving_per_million_units >= 0 ? '−' : '+'}${inr(Math.abs(s.saving_per_million_units))}`} />
          <Big label="Matched real split" value={pct(s.avg_overlap, 0)} sub="share of units at the same plant" />
        </div>
        <div className="grid xl:grid-cols-[1fr_22rem] gap-5">
          <Card title="Impact summary"><ul className="space-y-2.5 text-sm text-soft">{res.claims.map((c: string, i: number) => <li key={i} className="flex gap-2"><span className="text-accent mt-0.5">▸</span><span>{c}</span></li>)}</ul></Card>
          <Card title="How often it was cheaper">
            <div className="flex h-8 rounded-full overflow-hidden bg-card2 border border-line">{[['better', s.better, '#7ddc9b'], ['same', s.same, '#52525b'], ['worse', s.worse, '#ff8f87']].map(([k, n, c]: any) => n > 0 && <div key={k} style={{ width: `${n / s.windows * 100}%`, background: c }} className="grid place-items-center text-xs font-semibold text-black">{n}</div>)}</div>
            <div className="flex gap-4 mt-2 text-xs text-muted"><span><i className="inline-block h-2 w-2 rounded-full mr-1" style={{ background: '#7ddc9b' }} />cheaper</span><span><i className="inline-block h-2 w-2 rounded-full mr-1" style={{ background: '#52525b' }} />same</span><span><i className="inline-block h-2 w-2 rounded-full mr-1" style={{ background: '#ff8f87' }} />costlier</span></div>
            {s.actual_acceptance != null && <div className="mt-4 text-sm"><div className="text-xs text-muted">Expected quality (accepted)</div><div>Recommended <b>{pct(s.recommended_acceptance, 2)}</b> · actual <b>{pct(s.actual_acceptance, 2)}</b></div></div>}
          </Card>
        </div>
        <Card title="Difference by period (positive = recommendation cheaper)"><div className="h-60"><ResponsiveContainer><BarChart data={chart} margin={{ right: 8 }}><CartesianGrid stroke="#222225" vertical={false} /><XAxis dataKey="label" interval={Math.ceil(chart.length / 12)} tick={{ fontSize: 10 }} /><YAxis tickFormatter={v => inr(v)} width={70} /><Tooltip formatter={(v: any) => inr(v)} />
          <Bar dataKey="saving" radius={[4, 4, 0, 0]}>{chart.map((c: any, i: number) => <Cell key={i} fill={c.outcome === 'better' ? '#ff6a1a' : c.outcome === 'worse' ? '#ff8f87' : '#52525b'} />)}</Bar></BarChart></ResponsiveContainer></div></Card>
        <Card title="By product"><table className="w-full"><thead><tr><th>Product</th><th className="text-right">Windows</th><th className="text-right">Actual cost</th><th className="text-right">Recommended</th><th className="text-right">Difference</th><th className="text-right">Cheaper / same / costlier</th><th className="text-right">Matched</th></tr></thead>
          <tbody>{res.by_product.map((p: any) => <tr key={p.product}><td className="font-medium">{p.product}</td><td className="text-right">{p.windows}</td><td className="text-right">{inr(p.actual_cost)}</td><td className="text-right">{inr(p.recommended_cost)}</td>
            <td className={`text-right ${p.saving > 0 ? 'text-good' : p.saving < 0 ? 'text-bad' : ''}`}>{p.saving >= 0 ? '−' : '+'}{inr(Math.abs(p.saving))} ({(Math.abs(p.saving_pct) * 100).toFixed(2)}%)</td><td className="text-right">{p.better} / {p.same} / {p.worse}</td><td className="text-right">{pct(p.avg_overlap, 0)}</td></tr>)}</tbody></table></Card>
        <div className="grid xl:grid-cols-2 gap-5">
          <Card title="What this test does not prove"><ul className="space-y-2 text-sm text-soft">{res.limits.map((l: string, i: number) => <li key={i} className="flex gap-2"><span className="text-warn mt-0.5">●</span><span>{l}</span></li>)}</ul></Card>
          <Card title={`Periods not evaluated (${res.skipped.length})`}>{res.skipped.length ? <ul className="space-y-2 text-sm text-soft max-h-60 overflow-auto">{res.skipped.map((k: any, i: number) => <li key={i}><Badge>{k.product}</Badge> {k.window}: {k.reason}</li>)}</ul> : <p className="text-sm text-muted">Every window could be evaluated.</p>}</Card>
        </div>
        <details className="text-xs text-muted"><summary className="cursor-pointer text-accent">All {res.windows.length} windows</summary><div className="overflow-x-auto mt-2"><table className="w-full"><thead><tr><th>Product</th><th>Window</th><th className="text-right">Units</th><th className="text-right">Actual</th><th className="text-right">Recommended</th><th className="text-right">Diff</th><th>Recommended split</th></tr></thead>
          <tbody>{res.windows.map((w: any, i: number) => <tr key={i}><td>{w.product}</td><td>{w.window_start} → {w.window_end}</td><td className="text-right">{fmt(w.units)}</td><td className="text-right">{inr(w.actual_cost)}</td><td className="text-right">{inr(w.recommended_cost)}</td><td className={`text-right ${w.saving > 0 ? 'text-good' : w.saving < 0 ? 'text-bad' : ''}`}>{w.saving >= 0 ? '−' : '+'}{inr(Math.abs(w.saving))}</td><td>{Object.entries(w.recommended_split).map(([k, v]: any) => `${shortPlant(k)} ${fmt(v)}`).join(' · ')}</td></tr>)}</tbody></table></div></details>
      </div>}
    </div>)
}
