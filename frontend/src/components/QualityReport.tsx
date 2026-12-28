import { Badge, Card } from './ui'
import { fmt, pct } from '../lib'

const tone = (s: string) => (s === 'reliable' || s === 'complete' ? 'green' : s === 'limited' || s === 'partial' ? 'amber' : 'red') as 'green' | 'amber' | 'red'

export default function QualityReport({ q, compact = false }: { q: any; compact?: boolean }) {
  if (!q || q.empty) return <p className="text-sm text-muted">{q?.message || 'No data to assess.'}</p>
  const gradeTone = q.grade === 'Good' ? 'text-good' : q.grade === 'Fair' ? 'text-warn' : 'text-bad'
  return (
    <div className="space-y-5">
      <div className="grid lg:grid-cols-[18rem_1fr] gap-5">
        <div className="rounded-2xl border border-line bg-card2 p-5">
          <div className="text-xs text-muted">Data quality score</div>
          <div className={`font-display text-[3.6rem] leading-none mt-1 ${gradeTone}`}>{Math.round(q.score)}<span className="text-xl text-dim"> / 100</span></div>
          <div className={`text-sm mt-1 ${gradeTone}`}>{q.grade}</div>
          <ul className="mt-4 space-y-2 text-xs">{q.score_parts.map((p: any) => <li key={p.part}><div className="flex justify-between text-muted"><span>{p.part}</span><span>{Math.round(p.score)} · {p.weight}%</span></div>
            <div className="h-1.5 rounded-full bg-card mt-1"><div className="h-full rounded-full bg-accent" style={{ width: `${p.score}%` }} /></div></li>)}</ul>
          {q.deductions?.length > 0 && <div className="mt-4 text-xs"><div className="text-muted">Points taken off</div><ul className="mt-1 space-y-1">{q.deductions.map((d: any) => <li key={d.text} className="flex justify-between gap-3 text-soft"><span>{d.text}</span><span className="text-bad whitespace-nowrap">−{d.points < 1 ? d.points.toFixed(1) : Math.round(d.points)}</span></li>)}</ul></div>}
          <p className="text-[11px] text-dim mt-3">{fmt(q.rows)} rows · {q.plants} plants · {q.products} products · {q.date_min} → {q.date_max}</p>
        </div>
        <div className="rounded-2xl border border-line bg-card2 p-5">
          <div className="text-sm font-medium mb-3">What this data still lets you conclude</div>
          <table className="w-full"><tbody>{q.conclusions.map((c: any) => <tr key={c.feature}><td className="font-medium w-60">{c.feature}</td><td className="w-28"><Badge tone={tone(c.status)}>{c.status}</Badge></td><td className="text-xs text-muted">{c.reason}</td></tr>)}</tbody></table>
        </div>
      </div>

      <Card title={`What looks wrong or odd (${q.issues.length})`}>
        {q.issues.length ? <ul className="space-y-2 text-sm">{q.issues.map((i: any, k: number) => <li key={k} className="flex gap-2"><Badge tone={i.severity === 'error' ? 'red' : i.severity === 'warning' ? 'amber' : 'slate'}>{i.severity}</Badge><span className="text-soft">{i.text}</span></li>)}</ul> : <p className="text-sm text-good">Nothing unusual found.</p>}
      </Card>

      {!compact && <>
        <div className="grid xl:grid-cols-2 gap-5">
          <Card title="What is missing">
            <div className="flex flex-wrap gap-2 mb-4">{q.kpi_groups.map((g: any) => <Badge key={g.group} tone={g.ok ? 'green' : 'red'}>{g.group}{g.ok ? '' : ` — missing ${g.missing.join(', ')}`}</Badge>)}</div>
            <table className="w-full"><thead><tr><th>Field</th><th className="w-40">Filled</th><th></th></tr></thead><tbody>{q.completeness.map((c: any) => <tr key={c.field}><td>{c.label}</td>
              <td><div className="h-1.5 rounded-full bg-card2"><div className={`h-full rounded-full ${c.share >= 0.98 ? 'bg-good' : c.share > 0 ? 'bg-warn' : 'bg-bad'}`} style={{ width: `${c.share * 100}%` }} /></div></td><td className="text-xs text-muted w-24">{c.share === 0 ? 'not provided' : pct(c.share, 0)}</td></tr>)}</tbody></table>
          </Card>
          <Card title="Coverage by plant">
            <table className="w-full"><thead><tr><th>Plant</th><th className="text-right">Rows</th><th>Period</th><th className="text-right">Missing days</th></tr></thead><tbody>{q.coverage.map((c: any) => <tr key={c.plant}><td className="font-medium">{c.plant}</td><td className="text-right">{fmt(c.rows)}</td><td className="text-xs text-muted">{c.first} → {c.last}</td>
              <td className="text-right">{c.note ? <span className="text-xs text-muted">n/a</span> : c.missing_days ? <span className="text-warn">{c.missing_days} of {c.expected_days}</span> : <span className="text-good">none</span>}</td></tr>)}</tbody></table>
            {q.coverage.some((c: any) => c.gaps?.length) && <ul className="mt-3 text-xs text-muted space-y-1">{q.coverage.flatMap((c: any) => (c.gaps || []).map((g: any) => <li key={c.plant + g.from}>• {c.plant}: no records {g.from} → {g.to} ({g.days} working days)</li>))}</ul>}
            {q.coverage.some((c: any) => c.note) && <p className="mt-3 text-xs text-muted">{q.coverage.find((c: any) => c.note).note}</p>}
          </Card>
        </div>
        <div className="grid xl:grid-cols-2 gap-5">
          <Card title={`Unusual values (${q.outliers.rows_flagged} rows, ${pct(q.outliers.share, 1)})`}>
            {q.outliers.samples.length ? <table className="w-full"><thead><tr><th>Date</th><th>Plant</th><th>Measure</th><th className="text-right">Value</th><th className="text-right">Typical</th></tr></thead><tbody>{q.outliers.samples.map((s: any, i: number) =>
              <tr key={i}><td>{s.date}</td><td>{s.plant}{s.product ? <div className="text-xs text-muted">{s.product}</div> : null}</td><td>{s.metric}</td><td className="text-right text-warn">{s.value.toFixed(3)}</td><td className="text-right text-muted">{s.typical.toFixed(3)}</td></tr>)}</tbody></table> : <p className="text-sm text-muted">No values are far from what each plant-product normally records.</p>}
          </Card>
          <Card title="Rule checks"><table className="w-full"><tbody>{q.rule_breaks.map((r: any) => <tr key={r.rule}><td>{r.rule}</td><td className="text-right">{r.count ? <Badge tone="amber">{r.count}</Badge> : <span className="text-good text-sm">0</span>}</td></tr>)}</tbody></table></Card>
        </div></>}
    </div>)
}
