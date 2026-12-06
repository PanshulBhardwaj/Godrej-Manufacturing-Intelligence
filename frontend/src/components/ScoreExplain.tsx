import { Badge, ScoreCell } from './ui'
import { fmt, pct, score } from '../lib'

const VALUE = (m: any) => m.unit === '%' ? pct(m.value, 2) : m.unit === 'days' ? `${m.value.toFixed(2)} days` : m.unit === 'index' ? m.value.toFixed(3) : m.value.toFixed(3)

export default function ScoreExplain({ r }: { r: any }) {
  const cats = Object.entries(r.categories) as [string, any][]
  return (
    <div className="space-y-5 text-sm">
      <div className="flex items-center gap-4">
        <div><div className="text-xs text-muted">Overall score</div><div className="font-display text-4xl text-ink">{score(r.overall_score)}<span className="text-base text-dim"> / 100</span></div></div>
        <div><div className="text-xs text-muted">Rank</div><div className="font-display text-4xl text-ink">{r.rank ?? '–'}</div></div>
        <div><div className="text-xs text-muted">Score coverage</div><div className="text-xl font-semibold">{pct(r.coverage, 0)}</div>
          <div className="text-xs text-muted">share of configured weight that had data</div></div>
        {r.status !== 'ranked' && <Badge tone="amber">{r.status === 'low_coverage' ? 'Not ranked: coverage below 40%' : 'Not ranked: insufficient data'}</Badge>}
      </div>
      <p className="text-soft">Overall = Σ(category weight × category score) ÷ Σ(weights of categories that have data). Each metric is mapped to 0–100 with the band shown; a category score is the weighted mean of its available metrics.</p>
      {cats.map(([key, c]) => (
        <div key={key} className="border border-line rounded-xl">
          <div className="flex items-center justify-between bg-card2 px-3 py-2 rounded-t-md">
            <div className="font-medium">{c.label} <span className="text-xs text-muted font-normal">weight {c.weight}%{c.score != null && c.weight > 0 ? ` → effective ${(c.weight_normalised * 100).toFixed(1)}%` : ''}</span></div>
            <ScoreCell v={c.score} /></div>
          <table className="w-full"><tbody>
            {c.metrics.map((m: any) => <tr key={m.key}><td>{m.label}</td><td className="text-right">{VALUE(m)}</td><td className="text-right w-20"><ScoreCell v={m.score} /></td>
              <td className="text-xs text-dim w-48">{m.band.x.map((x: number, i: number) => `${x}→${m.band.score[i]}`).join('  ')}</td></tr>)}
            {c.missing.map((m: any) => <tr key={m.key} className="bg-card2/60"><td className="text-muted">{m.label}</td><td colSpan={3} className="text-xs text-muted">Not calculated — needs: {m.requires.join(', ')}</td></tr>)}
          </tbody></table>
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
