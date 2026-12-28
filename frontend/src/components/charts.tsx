import { Area, Bar, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { day, fmt, inr, monthLabel } from '../lib'

const short = (v: number) => Math.abs(v) >= 1e6 ? `${fmt(v / 1e6, 1)}M` : Math.abs(v) >= 1e3 ? `${fmt(v / 1e3, 0)}k` : fmt(v, v % 1 ? 2 : 0)

/** Past weeks as a solid line, the forecast dashed, and the range that held in 8 of 10 past tests as a band. */
export function ForecastChart({ p }: { p: any }) {
  const past = p.history.map((h: any) => ({ week: h.week, sold: h.units }))
  const next = p.next_weeks.map((w: string, i: number) => ({ week: w, forecast: p.forecast[i], range: [p.low[i], p.high[i]] }))
  if (past.length) past[past.length - 1] = { ...past[past.length - 1], forecast: past[past.length - 1].sold }
  return <div><div className="h-64" role="img" aria-label={`Weekly sales of ${p.product} and the forecast for ${next.length} weeks`}><ResponsiveContainer><ComposedChart data={[...past, ...next]} margin={{ right: 12, left: 0 }}>
    <CartesianGrid stroke="#222228" vertical={false} /><XAxis dataKey="week" tickFormatter={w => day(w).replace(/ \d{4}$/, '')} minTickGap={36} /><YAxis tickFormatter={short} width={48} axisLine={false} tickLine={false} />
    <Tooltip labelFormatter={(w: any) => `Week ending ${day(w)}`} formatter={(v: any, n: any) => [Array.isArray(v) ? `${fmt(v[0])} to ${fmt(v[1])}` : fmt(v), n]} />
    <Area dataKey="range" name="Likely range" fill="#8b6cff" fillOpacity={0.18} stroke="none" isAnimationActive={false} />
    <Line dataKey="sold" name="Sold" stroke="#f7f7f9" strokeWidth={2} dot={false} isAnimationActive={false} /><Line dataKey="forecast" name="Forecast" stroke="#8b6cff" strokeWidth={2.5} strokeDasharray="5 4" dot={false} isAnimationActive={false} />
  </ComposedChart></ResponsiveContainer></div>
    <div className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted mt-2"><span className="flex items-center gap-1.5"><i className="w-4 h-0.5 bg-ink inline-block" />Sold</span><span className="flex items-center gap-1.5"><i className="w-4 border-t-2 border-dashed border-purple inline-block" />Forecast</span><span className="flex items-center gap-1.5"><i className="w-4 h-2.5 rounded-sm bg-purple/30 inline-block" />Likely range</span></div></div>
}

export function MonthLine({ rows, k, unit, digits }: { rows: any[]; k: string; unit: string; digits: number }) {
  return <div className="h-56"><ResponsiveContainer><ComposedChart data={rows.filter(r => r[k] != null)} margin={{ right: 12 }}><CartesianGrid stroke="#222228" vertical={false} /><XAxis dataKey="month" tickFormatter={(m: string) => new Date(m + '-01T00:00:00').toLocaleDateString('en-GB', { month: 'short' })} />
    <YAxis width={56} domain={['auto', 'auto']} axisLine={false} tickLine={false} tickFormatter={v => fmt(v, digits)} /><Tooltip formatter={(v: any) => [`${fmt(v, digits)} ${unit}`, 'All plants']} /><Line dataKey={k} stroke="#8b6cff" strokeWidth={2.5} dot={{ r: 3 }} isAnimationActive={false} /></ComposedChart></ResponsiveContainer></div>
}

/** One bar per row on a shared scale. Negative values point left of zero. */
export function Bars({ rows, show }: { rows: { name: string; v: number; hot?: boolean; note?: string }[]; show: (v: number) => string }) {
  const lo = Math.min(0, ...rows.map(r => r.v)), hi = Math.max(0, ...rows.map(r => r.v)), span = hi - lo || 1
  return <ul className="space-y-2.5">{rows.map(r => <li key={r.name} className="grid grid-cols-[1fr_auto] sm:grid-cols-[13rem_1fr_7rem] gap-x-3 gap-y-1 items-center text-sm"><span className={r.hot ? 'text-ink font-medium' : 'text-soft'}>{r.name}{r.note && <span className="block text-xs text-muted">{r.note}</span>}</span>
    <span className="relative h-3 rounded bg-white/[.04] order-last sm:order-none col-span-2 sm:col-span-1"><span className="absolute inset-y-0 rounded" style={{ left: `${(Math.min(0, r.v) - lo) / span * 100}%`, width: `${Math.abs(r.v) / span * 100}%`, background: r.v < 0 ? '#ff6a1a' : r.hot ? '#8b6cff' : '#5a5a68' }} /></span><span className={`text-right ${r.v < 0 ? 'text-orange' : 'text-ink'}`}>{show(r.v)}</span></li>)}</ul>
}

export const Notes = ({ items, title = 'How this is worked out' }: { items: string[]; title?: string }) => items?.length ? <details className="text-xs text-muted"><summary className="cursor-pointer text-accent">{title}</summary><ul className="list-disc ml-5 mt-2 space-y-1 max-w-3xl">{items.map(x => <li key={x}>{x}</li>)}</ul></details> : null
export const Lead = ({ children, sub }: any) => <section className="rounded-3xl glass p-6"><p className="font-display text-[1.7rem] md:text-[1.9rem] leading-snug text-ink max-w-4xl">{children}</p>{sub && <p className="text-sm text-muted mt-2 max-w-3xl">{sub}</p>}</section>
export const Title = ({ t, d }: { t: string; d: string }) => <><h1 className="font-display text-[2.2rem] md:text-[2.6rem] leading-tight text-ink">{t}</h1><p className="text-sm text-muted mt-1 mb-5 max-w-3xl">{d}</p></>

const LINES = ['#ff6a1a', '#8b6cff', '#34c77b', '#f5b342', '#4dc3ff', '#e5527a', '#d2d2d9', '#2f9e9e', '#b0703a', '#7a7a88']
/** One line per series over months. Each line is also named at its end, so colour is not the only way to tell them apart. */
export function MultiLine({ rows, names, show, zero }: { rows: any[]; names: string[]; show: (v: number) => string; zero?: boolean }) {
  return <div><div className="h-64"><ResponsiveContainer><ComposedChart data={rows} margin={{ right: 14 }}><CartesianGrid stroke="#222228" vertical={false} /><XAxis dataKey="month" tickFormatter={(m: string) => new Date(m + '-01T00:00:00').toLocaleDateString('en-GB', { month: 'short' })} /><YAxis width={84} axisLine={false} tickLine={false} tickFormatter={show} domain={[zero ? 0 : 'auto', 'auto']} />
    <Tooltip labelFormatter={(m: any) => new Date(m + '-01T00:00:00').toLocaleDateString('en-GB', { month: 'long', year: 'numeric' })} formatter={(v: any, n: any) => [show(v), n]} />{names.map((n, i) => <Line key={n} dataKey={n} stroke={LINES[i % LINES.length]} strokeWidth={2.5} dot={false} connectNulls isAnimationActive={false} />)}</ComposedChart></ResponsiveContainer></div>
    <ul className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted mt-2">{names.map((n, i) => <li key={n} className="flex items-center gap-1.5"><i className="w-4 h-0.5 inline-block" style={{ background: LINES[i % LINES.length] }} />{n}</li>)}</ul></div>
}

/** A whole split into parts, with every part written out. */
export function Split({ parts, show }: { parts: { name: string; v: number }[]; show: (v: number) => string }) {
  const p = parts.filter(x => x.v > 0), sum = p.reduce((a, x) => a + x.v, 0) || 1
  return <div><div className="flex h-4 gap-0.5 rounded-md overflow-hidden" aria-hidden>{p.map((x, i) => <span key={x.name} style={{ width: `${x.v / sum * 100}%`, background: LINES[i % LINES.length] }} />)}</div><ul className="mt-3 text-sm">{p.map((x, i) => <li key={x.name} className="flex items-center gap-2 py-1.5 border-b border-line last:border-0"><i className="h-2.5 w-2.5 rounded-sm shrink-0" style={{ background: LINES[i % LINES.length] }} /><span className="flex-1 text-soft">{x.name}</span><span>{show(x.v)}</span><span className="w-12 text-right text-muted">{(x.v / sum * 100).toFixed(0)}%</span></li>)}</ul></div>
}

/** Money per month, above or below zero. */
export function MonthBars({ rows, label }: { rows: { month: string; saving: number }[]; label: string }) {
  return <div className="h-60" role="img" aria-label={`${label}, by month: ${rows.map(m => `${monthLabel(m.month + '-01')} ${inr(m.saving)}`).join(', ')}`}><ResponsiveContainer><ComposedChart data={rows}><CartesianGrid stroke="#222228" vertical={false} /><XAxis dataKey="month" tickFormatter={(m: string) => monthLabel(m + '-01')} /><YAxis width={72} axisLine={false} tickLine={false} tickFormatter={inr} /><ReferenceLine y={0} stroke="rgba(255,255,255,.4)" />
    <Tooltip labelFormatter={(m: any) => monthLabel(m + '-01')} formatter={(v: any) => [inr(v), label]} /><Bar dataKey="saving" fill="#8b6cff" radius={4} maxBarSize={48} isAnimationActive={false} /></ComposedChart></ResponsiveContainer></div>
}
