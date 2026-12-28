import { CheckCircle2, CircleAlert, CircleHelp, CircleX, TriangleAlert } from 'lucide-react'
import { Badge, Card } from './ui'
import { day, fmt, inr } from '../lib'

const LOOK: Record<string, [any, string]> = { verified: [CheckCircle2, 'border-good/40 bg-good/10 text-good'], conditional: [CircleAlert, 'border-warn/40 bg-warn/10 text-warn'], partial: [CircleHelp, 'border-warn/40 bg-warn/10 text-warn'], infeasible: [CircleX, 'border-bad/45 bg-bad/10 text-bad'], unavailable: [TriangleAlert, 'border-bad/45 bg-bad/10 text-bad'] }
/** Can the plan be carried out? One word, and what it rests on. Separate from whether it is the cheapest. */
export function Feasible({ f, className = '' }: { f?: any; className?: string }) {
  if (!f) return null
  const [I, box] = LOOK[f.status] ?? LOOK.partial
  return <div data-feasible={f.status} className={`rounded-2xl border p-4 text-sm ${box} ${className}`}><p className="font-medium flex items-center gap-2 text-base"><I size={18} aria-hidden />{f.label}</p><p className="text-soft mt-1">{f.text}</p></div>
}

export const clock = (s: string) => s.slice(11, 16)
const span = (a: string, b: string) => a.slice(0, 10) === b.slice(0, 10) ? `${day(a.slice(0, 10))}, ${clock(a)} to ${clock(b)}` : `${day(a.slice(0, 10))} ${clock(a)} to ${day(b.slice(0, 10))} ${clock(b)}`
const qty = (v: number, u: string) => `${fmt(v, v < 100 && !Number.isInteger(v) ? 2 : 0)} ${u}`

/** The times, materials and people behind each plant of a plan. Only there when the company has set them up. */
export function PlanDetail({ rows }: { rows: any[] }) {
  const xs = rows.filter(r => r.schedule?.length || r.materials?.length)
  if (!xs.length) return null
  return <>{xs.map(r => <Card key={r.plant_id} title={`How ${r.plant} makes it`}>
    {r.schedule?.length > 0 && <><p className="text-sm text-soft">From {span(r.starts_at, r.ends_at)}. {fmt(r.gross_units)} units are made for {fmt(r.units)} good ones.{r.changeover_minutes > 0 && ` Changing over takes ${fmt(r.changeover_minutes)} minutes.`}{r.overtime_hours > 0 && ` ${fmt(r.overtime_hours, 1)} hours are overtime.`}</p>
      <details className="mt-3"><summary className="cursor-pointer text-accent py-1 text-sm">Show every shift</summary><table className="w-full mt-2"><thead><tr><th>Line</th><th>Time</th><th>Work</th><th className="text-right">Units made</th></tr></thead><tbody>{r.schedule.map((s: any) => <tr key={s.line_id + s.start + s.kind}><td>{s.line}</td><td>{span(s.start, s.end)}</td><td>{s.kind === 'make' ? s.overtime ? 'Make, overtime' : 'Make' : 'Change over'}</td><td className="text-right">{s.kind === 'make' ? fmt(s.units) : '–'}</td></tr>)}</tbody></table></details></>}
    {r.materials?.length > 0 && <><h3 className="text-sm font-medium text-ink mt-5 mb-1">Materials, recipe {r.recipe.version}</h3><table className="w-full"><thead><tr><th>Material</th><th className="text-right">Needed</th><th className="text-right">Free on the day</th><th className="text-right">Confirmed on its way</th></tr></thead><tbody>{r.materials.map((m: any) => <tr key={m.material_id}><td>{m.material}</td><td className="text-right">{qty(m.needed, m.unit)}</td><td className="text-right">{qty(m.usable, m.unit)}</td><td className="text-right">{qty(m.confirmed_incoming, m.unit)}</td></tr>)}</tbody></table></>}
    {r.labour?.length > 0 && <p className="text-sm text-soft mt-4">People: {r.labour.map((l: any) => `${fmt(l.hours)} hours ${l.skill.toLowerCase()}${l.cost != null ? ` (about ${inr(l.cost)}, already inside the making cost)` : ''}`).join(', ')}.</p>}
  </Card>)}</>
}

/** Why a plant cannot do more, in one line. */
export function Limits({ options }: { options: any[] }) {
  const xs = options.filter(o => o.holding)
  if (!xs.length) return null
  return <Card title="What holds the plants back"><ul className="space-y-3 text-sm">{xs.map(o => <li key={o.plant_id}><span className="text-ink font-medium">{o.plant}</span> <Badge tone="amber">{fmt(o.available_units)} units in time</Badge><p className="text-soft mt-1">{o.holding.text}</p>
    {o.holding.short.map((s: any) => (s.elsewhere?.length > 0 || s.substitutes?.length > 0 || s.arrives_enough_on) && <p key={s.material_id} className="text-muted mt-1">{s.material}: {[s.arrives_enough_on && `enough from ${day(s.arrives_enough_on)}`, s.elsewhere?.length > 0 && `free at ${s.elsewhere.map((e: any) => `${e.plant} (${qty(e.free, s.unit)})`).join(', ')}`, s.substitutes?.length > 0 && `approved substitute: ${s.substitutes.join(', ')}`].filter(Boolean).join('; ')}.</p>)}</li>)}</ul>
    <p className="text-xs text-muted mt-4">Moving material, buying it or using a substitute is a decision for people. The app does none of it by itself.</p></Card>
}
