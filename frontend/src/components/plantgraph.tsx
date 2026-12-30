import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { C } from '../theme'
import { Key, lineLook } from './plantfocus'

export type Series = { id: number; name: string; color: string; dash?: string }
/** One line for each plant over the months. */
export default function PlantLines({ rows, plants, show, target, lang, on = null }: { on?: Key | null; rows: any[]; plants: Series[]; show: (v: number) => string; target?: number; lang: string }) {
  const month = (m: string, long?: boolean) => new Date(m + 'T00:00:00').toLocaleDateString(lang === 'hi' ? 'hi-IN' : 'en-GB', { month: long ? 'long' : 'short', ...(long ? { year: 'numeric' } : {}) })
  // An axis with round steps around the lines, so that a small change can still be seen. The columns beside it start at zero.
  const all = rows.flatMap(r => plants.map(p => r[`p${p.id}`] as number)).filter(v => v != null), lo = Math.min(...all), hi = Math.max(...all), raw = (hi - lo) / 4 || 1, ten = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].find(x => x * ten >= raw)! * ten, from = Math.max(0, Math.floor(lo / step) * step), ticks = Array.from({ length: Math.ceil((hi - from) / step - 1e-9) + 1 }, (_, i) => +(from + i * step).toPrecision(8))
  return <ResponsiveContainer><LineChart data={rows} margin={{ top: 12, right: 14, left: 0, bottom: 0 }}><CartesianGrid stroke={C.brand} strokeOpacity={.13} vertical={false} /><XAxis dataKey="period" tickFormatter={m => month(m)} tickLine={false} axisLine={{ stroke: C.stone }} dy={5} /><YAxis width={52} tickLine={false} axisLine={false} domain={[ticks[0], ticks[ticks.length - 1]]} ticks={ticks} tickFormatter={v => show(v).replace(' / 100', '')} />
    <Tooltip labelFormatter={(m: any) => month(m, true)} formatter={(v: any, n: any) => [show(v), n]} itemSorter={(x: any) => -x.value} />{target != null && <ReferenceLine y={target} stroke={C.ink} strokeDasharray="3 5" strokeWidth={1.5} strokeOpacity={.75} />}
    {plants.map(p => <Line key={p.id} type="monotone" dataKey={`p${p.id}`} name={p.name} stroke={p.color} {...lineLook(p.id, on)} strokeDasharray={p.dash} dot={{ r: p.id === on ? 3.5 : 2.5, strokeWidth: 0, fill: p.color, fillOpacity: on == null || p.id === on ? 1 : .45 }} activeDot={{ r: 5.5, stroke: '#fff', strokeWidth: 2 }} connectNulls isAnimationActive={false} />)}</LineChart></ResponsiveContainer>
}
