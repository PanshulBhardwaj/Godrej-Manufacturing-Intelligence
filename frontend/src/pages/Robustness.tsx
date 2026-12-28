import { useEffect, useState } from 'react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Empty, ErrorBox, FilterBar, Input, Select, Spinner, Tabs } from '../components/ui'
import { PALETTE, addDays, api, fmt, score as fmtScore } from '../lib'

const rankColors = ['#ff6a1a', '#f0a45b', '#8fa8ff', '#e57f8b', '#b79cff', '#7fd1ae']
const OUT = { Robust: 'border-good/40 bg-good/10', 'Fairly stable': 'border-warn/40 bg-warn/10', Sensitive: 'border-bad/40 bg-bad/10' } as Record<string, string>

function Result({ r }: { r: any }) {
  return (
    <div className="space-y-5" aria-live="polite">
      <div className="text-xs text-muted flex flex-wrap gap-2 items-center"><span>{r.scope}</span>·<span>{fmt(r.trials)} trials</span>·<span>weights moved up to ±{Math.round(r.delta * 100)}%</span>·<span>lead over #2: {r.lead_points.toFixed(1)} pts</span>
        {r.dataset && <Badge tone={r.dataset.data_type === 'simulated' ? 'amber' : 'green'}>{r.dataset.data_type === 'simulated' ? 'Simulated data' : 'Actual data'}</Badge>}</div>
      <section className={`rounded-3xl border p-6 ${OUT[r.verdict]}`} role="status"><div className="text-xs text-muted mb-1">{r.verdict}</div><p className="font-display text-[1.9rem] leading-snug text-ink max-w-4xl">{r.summary}</p></section>
      <Card title="How often each plant lands in each position">
        <div className="space-y-4">{r.items.map((it: any) => <div key={it.name}>
          <div className="flex justify-between text-sm mb-1.5"><span className="font-medium">{it.base_rank ? `${it.base_rank}. ` : ''}{it.name}</span><span className="text-muted text-xs">score {fmtScore(it.base_score)} · average rank {it.mean_rank?.toFixed(2) ?? '–'} · first in {(it.p_top * 100).toFixed(0)}%</span></div>
          <div className="flex h-7 rounded-full overflow-hidden bg-card2 border border-line" role="img" aria-label={`${it.name}: ` + it.p_rank.map((p: number, i: number) => `rank ${i + 1}: ${(p * 100).toFixed(0)}%`).join(', ')}>
            {it.p_rank.map((p: number, i: number) => p > 0 && <div key={i} style={{ width: `${p * 100}%`, background: rankColors[i % rankColors.length] }} className="grid place-items-center text-[11px] font-semibold text-black overflow-hidden">{p >= 0.08 ? `#${i + 1} ${(p * 100).toFixed(0)}%` : ''}</div>)}</div></div>)}</div>
      </Card>
      <div className="grid xl:grid-cols-2 gap-5">
        <Card title="How far one weight must move before the leader changes">
          <table className="w-full"><thead><tr><th>Criterion</th><th className="text-right">Weight now</th><th>Leader changes if it…</th></tr></thead><tbody>{r.flips.map((f: any) => <tr key={f.criterion}><td>{f.label}</td><td className="text-right">{f.base_share.toFixed(0)}%</td>
            <td className="text-xs">{!f.raise_to && !f.lower_to ? <span className="text-good">never changes the leader (0–100%)</span> : <>
              {f.raise_to && <div>rises to <b className="text-warn">{f.raise_to.share}%</b> → {f.raise_to.new_leader} leads</div>}{f.lower_to && <div>falls to <b className="text-warn">{f.lower_to.share}%</b> → {f.lower_to.new_leader} leads</div>}</>}</td></tr>)}</tbody></table></Card>
        <Card title="Weights tested"><table className="w-full"><tbody>{r.criteria.map((c: any, i: number) => <tr key={c.key}><td><i className="inline-block h-2.5 w-2.5 rounded-full mr-2" style={{ background: PALETTE[i % PALETTE.length] }} />{c.label}</td><td className="text-right">{c.share.toFixed(0)}%</td></tr>)}</tbody></table>
          <ul className="mt-3 text-xs text-muted space-y-1">{r.notes.map((n: string) => <li key={n}>• {n}</li>)}</ul></Card>
      </div>
    </div>)
}

export default function Robustness() {
  const { filters, datasetId, products } = useApp()
  const [tab, setTab] = useState('Plant ranking')
  const [delta, setDelta] = useState(25)
  const [sel, setSel] = useState({ product_id: '', quantity: '', start: addDays(null, 0), deadline: '' })
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  useEffect(() => { setRes(null); setErr('') }, [datasetId])
  const run = async () => {
    setBusy(true); setErr('')
    try {
      if (tab === 'Plant ranking') setRes(await api(`/api/robustness/rankings?${new URLSearchParams(Object.entries({ dataset_id: datasetId, date_from: filters.date_from, date_to: filters.date_to, delta: delta / 100, trials: 1000 }).filter(([, v]) => v).map(([k, v]) => [k, String(v)]))}`))
      else {
        if (!sel.product_id || !(Number(sel.quantity) > 0)) throw new Error('Choose a product and enter a quantity above zero.')
        setRes(await api('/api/robustness/selection', { body: { dataset_id: datasetId, product_id: Number(sel.product_id), quantity: Number(sel.quantity), start_date: sel.start, deadline: sel.deadline || null, delta: delta / 100, trials: 1000 } }))
      }
    } catch (e: any) { setErr(e.message); setRes(null) } finally { setBusy(false) }
  }
  return (
    <div>
      <div className="mb-5"><h1 className="font-display text-[2.6rem] leading-tight text-ink">Ranking sensitivity</h1>
        <p className="text-sm text-muted mt-1 max-w-3xl">If a manager changes the weights a little, does the ranking change? This tries a thousand slightly different weightings and shows how stable the answer is.</p></div>
      <Tabs tabs={['Plant ranking', 'Plant selection']} value={tab} onChange={t => { setTab(t); setRes(null); setErr('') }} />
      {tab === 'Plant ranking' && <FilterBar showProduct={false} showPlants={false} />}
      <div className="glass rounded-3xl p-5 flex flex-wrap items-end gap-4 mb-5">
        {tab === 'Plant selection' && <>
          <label className="text-xs text-muted flex flex-col gap-1.5">Product<Select value={sel.product_id} onChange={e => setSel({ ...sel, product_id: e.target.value })}><option value="">Select…</option>{products.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></label>
          <label className="text-xs text-muted flex flex-col gap-1.5">Quantity<Input type="number" min={1} value={sel.quantity} onChange={e => setSel({ ...sel, quantity: e.target.value })} /></label>
          <label className="text-xs text-muted flex flex-col gap-1.5">Start<Input type="date" value={sel.start} onChange={e => setSel({ ...sel, start: e.target.value })} /></label>
          <label className="text-xs text-muted flex flex-col gap-1.5">Deadline<Input type="date" value={sel.deadline} onChange={e => setSel({ ...sel, deadline: e.target.value })} /></label></>}
        <label className="text-xs text-muted flex flex-col gap-1.5 w-56">Weights may move by ±{delta}%<input type="range" min={10} max={50} step={5} value={delta} onChange={e => setDelta(Number(e.target.value))} aria-label="Weight change" /></label>
        <Btn onClick={run} disabled={busy || !datasetId}>{busy ? 'Testing…' : 'Run robustness check'}</Btn>
      </div>
      {err && <ErrorBox message={err} />}
      {busy ? <Spinner label="Trying a thousand weightings…" /> : res ? <Result r={res} /> : <Empty title="How stable is the ranking?" hint="Run the check to see whether the leader holds when priorities shift, and exactly how far a weight must move to change it." />}
    </div>)
}
