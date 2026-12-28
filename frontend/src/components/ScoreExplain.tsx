import { useState } from 'react'
import { Badge, ErrorBox, ScoreCell, Spinner } from './ui'
import { useApp } from '../ctx'
import { fmt, pct, useFetch } from '../lib'
import { Missing, Score } from './reliability'
import { Link } from 'react-router-dom'
import { Finding, Look, Reasons, Records, SUBJECT, Trend } from './causes'

const VALUE = (m: any) => /^material_/.test(m.key) ? `${m.value.toFixed(1)}%` : m.unit === '%' ? pct(m.value, 2) : m.unit === 'days' ? `${m.value.toFixed(2)} days` : m.unit === 'index' ? m.value.toFixed(3) : m.value.toFixed(3)

/** What is behind one category: the records, the products, the other plants, and what is not known. */
function Why({ plant, cat }: { plant: number; cat: string }) {
  const { query } = useApp(), { data: d, error } = useFetch<any>(`/api/score-why?${query()}&plant_id=${plant}&category=${cat}`)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  const c = d.categories[0]
  if (!c) return <p className="p-3 text-soft">{d.why}</p>
  const s = c.split, n = cat === 'quality' ? 2 : 1
  return <div className="border-t border-line p-3 space-y-3"><p className="text-ink">{c.headline}</p><ul className="list-disc ml-4 space-y-1 text-soft">{c.points.map((p: string) => <li key={p}>{p}</li>)}</ul>
    {s?.rows.length > 1 && <table className="w-full"><thead><tr><th>Product</th><th className="text-right">{s.title}</th><th className="text-right">Other plants, same product</th></tr></thead><tbody>{s.rows.map((r: any) => <tr key={r.product}><td>{r.product}</td><td className="text-right">{pct(r.rate, n)}</td><td className="text-right text-soft">{r.others == null ? 'not made there' : pct(r.others, n)}</td></tr>)}</tbody></table>}
    {c.unknown.length > 0 && <p className="text-xs text-warn">Not in the records: {c.unknown.join(' ')}</p>}<p className="text-xs text-muted">{fmt(d.records)} records, {d.from} to {d.to}.</p></div>
}

/** The detailed records behind delivery, operational and quality. They explain the score and never change it. */
function Behind({ plant, cat }: { plant: number; cat: string }) {
  const { query } = useApp(), q = `${query()}&category=${cat}`, { data: d, error } = useFetch<any>(`/api/root-cause/plant/${plant}?${q}`), [look, setLook] = useState<Look | null>(null)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner label="Reading the detailed records…" />
  const k = d.domain, open = (title: string, more: any) => setLook({ kind: k, title, q: { ...Object.fromEntries(new URLSearchParams(query())), dataset_id: undefined, category_id: undefined, plant_ids: plant, only: 'problem', ...more } }), n = SUBJECT[k].dig
  return <section className="border-t border-line p-3 space-y-4" aria-label="Reasons on record"><div className="flex items-baseline justify-between gap-3 flex-wrap"><h4 className="text-ink font-medium">Reasons on record</h4><Trend t={d.trend} none="" /></div>
    {!d.loaded ? <p className="text-soft">No detailed records are loaded for this plant, so only the total is known. <Link className="text-accent underline" to={`/data?tab=reasons&kind=${k === 'delivery' ? 'deliveries' : k === 'quality' ? 'inspections' : 'downtime'}`}>Import them</Link> to see the reasons.</p> : <><p className="text-soft">{d.missing_share == null ? '' : `${pct(d.missing_share, 0)} of the ${fmt(d.total)} ${d.unit} have no recorded reason.`} Detailed records cover {d.from} to {d.to}.</p><Reasons rows={d.reasons} few={6} pick={r => open(r.reason, r.reason_id ? { reason_id: r.reason_id } : { missing: true })} />{d.conflict && <p className="text-xs text-warn">{d.conflict}</p>}
      {d.machines.length > 0 && <div><h5 className="text-xs text-muted mb-1">Machines that lose the most hours</h5><table className="w-full"><tbody>{d.machines.slice(0, 4).map((m: any) => <tr key={m.machine_id} className="cursor-pointer hover:bg-card2" onClick={() => open(`Stoppages of ${m.machine}`, { machine_id: m.machine_id })}><td className="text-accent underline underline-offset-4">{m.machine}</td><td className="text-right">{fmt(m.hours)} hours</td><td className="text-right text-soft">{pct(m.share, 0)}</td><td className="text-soft">{m.repeat ? `${m.repeat.reason}, ${m.repeat.times} times` : 'no repeated reason'}</td></tr>)}</tbody></table></div>}
      {k === 'delivery' && d.lead_months?.length > 1 && <div><h5 className="text-xs text-muted mb-1">Lead time and late orders</h5><table className="w-full"><tbody>{d.lead_months.map((m: any) => <tr key={m.month}><td>{m.month}</td><td className="text-right">{fmt(m.lead, 1)} days</td><td className="text-right">{pct(m.late)} late</td></tr>)}</tbody></table></div>}
      {k === 'quality' && d.batches.length > 0 && <div><h5 className="text-xs text-muted mb-1">Batches with the most rejects</h5><table className="w-full"><tbody>{d.batches.slice(0, 4).map((b: any) => <tr key={b.name}><td>{b.name}</td><td className="text-right">{fmt(b.amount)} units</td><td className="text-soft">{b.main_reason ?? 'no reason recorded'}</td></tr>)}</tbody></table></div>}</>}
    {d.monthly.length > 1 && <div><h5 className="text-xs text-muted mb-1">Month by month</h5><ol className="flex items-end gap-1" aria-label="Share by month">{d.monthly.map((m: any) => <li key={m.month} className="flex-1" title={`${m.month}: ${pct(m.rate, n)}`}><span className="block rounded-t bg-purple/60" style={{ height: `${m.rate / Math.max(...d.monthly.map((x: any) => x.rate)) * 56}px` }} /><span className="block text-xs text-muted text-center mt-1">{m.month.slice(5)}</span></li>)}</ol><p className="text-xs text-muted mt-1">From {pct(Math.min(...d.monthly.map((m: any) => m.rate)), n)} to {pct(Math.max(...d.monthly.map((m: any) => m.rate)), n)}.</p></div>}
    {d.findings.length > 0 && <div><h4 className="text-ink font-medium">What should management investigate first?</h4><ol className="divide-y divide-line">{d.findings.slice(0, 3).map((x: any) => <Finding key={x.key} x={x} see={setLook} q={query({ plant_ids: plant })} />)}</ol></div>}
    <Link className="text-accent underline" to={`/root-cause?plant=${plant}`}>Open Root cause analysis for this plant</Link><p className="text-xs text-muted">These records explain the score. They never change it.</p><Records look={look} onClose={() => setLook(null)} /></section>
}

export default function ScoreExplain({ r }: { r: any }) {
  const cats = Object.entries(r.categories) as [string, any][], [open, setOpen] = useState('')
  return (
    <div className="space-y-5 text-sm">
      <div className="flex items-center gap-4">
        <div><div className="text-xs text-muted">Overall score</div><Score p={{ ...r, coverage: null }} big /></div>
        <div><div className="text-xs text-muted">Rank</div><div className="font-display text-4xl text-ink">{r.rank ?? '–'}</div></div>
        <div><div className="text-xs text-muted">Score coverage</div><div className="text-xl font-semibold">{pct(r.coverage, 0)}</div>
          <div className="text-xs text-muted">share of configured weight that had data</div></div>
        {r.status !== 'ranked' && <Badge tone="amber">{r.reliability?.label ?? 'Not ranked: insufficient data'}</Badge>}
      </div>
      {r.reliability && r.reliability.level !== 'full' && <div className="rounded-xl border border-warn/40 bg-warn/10 p-3"><p className="text-soft">{r.reliability.text}</p><Missing r={r.reliability} /></div>}
      <p className="text-soft">Overall = Σ(category weight × category score) ÷ Σ(weights of categories that have data). Each metric is mapped to 0–100 with the band shown; a category score is the weighted mean of its available metrics.</p>
      {cats.map(([key, c]) => (
        <div key={key} className="border border-line rounded-xl">
          <div className="flex items-center justify-between bg-card2 px-3 py-2 rounded-t-md">
            <div className="font-medium">{c.label} <span className="text-xs text-muted font-normal">weight {c.weight}%{c.score != null && c.weight > 0 ? ` → effective ${(c.weight_normalised * 100).toFixed(1)}%` : ''}</span></div>
            <span className="flex items-center gap-3">{key !== 'resource' && c.score != null && <button type="button" aria-expanded={open === key} className="text-accent underline cursor-pointer" onClick={() => setOpen(open === key ? '' : key)}>{open === key ? 'Close' : 'Why?'}</button>}<ScoreCell v={c.score} /></span></div>
          <table className="w-full"><tbody>
            {c.metrics.map((m: any) => <tr key={m.key}><td>{m.label}</td><td className="text-right">{VALUE(m)}</td><td className="text-right w-20"><ScoreCell v={m.score} /></td>
              <td className="text-xs text-dim w-48">{m.band.x.map((x: number, i: number) => `${x}→${m.band.score[i]}`).join('  ')}</td></tr>)}
            {c.missing.map((m: any) => <tr key={m.key} className="bg-card2"><td className="text-muted">{m.label}</td><td colSpan={3} className="text-xs text-muted">Not calculated — needs: {m.requires.join(', ')}</td></tr>)}
          </tbody></table>
          {open === key && <><Why plant={r.plant_id} cat={key} />{['delivery', 'operational', 'quality'].includes(key) && <Behind plant={r.plant_id} cat={key} />}</>}
        </div>))}
      <div className="grid sm:grid-cols-2 gap-4">
        <div><div className="font-medium mb-1 text-good">Strengths</div>{r.strengths.length ? <ul className="list-disc ml-4 text-soft">{r.strengths.map((s: string) => <li key={s}>{s}</li>)}</ul> : <div className="text-muted">None above the network average.</div>}</div>
        <div><div className="font-medium mb-1 text-bad">Weaknesses</div>{r.weaknesses.length ? <ul className="list-disc ml-4 text-soft">{r.weaknesses.map((s: string) => <li key={s}>{s}</li>)}</ul> : <div className="text-muted">No category is weak relative to the network.</div>}</div>
      </div>
      <div><div className="font-medium mb-1">Key factors (points of overall score vs the network average)</div>
        <ul className="text-soft">{r.key_factors.map((f: any) => <li key={f.category}>{f.label}: <span className={f.points_vs_network_avg >= 0 ? 'text-good' : 'text-bad'}>{f.points_vs_network_avg >= 0 ? '+' : ''}{f.points_vs_network_avg.toFixed(1)} pts</span></li>)}</ul></div>
      <div className="text-xs text-muted">Records in scope: {fmt(r.kpis.records)} · production days: {fmt(r.kpis.days)}. Historical performance does not guarantee future performance.</div>
    </div>)
}
