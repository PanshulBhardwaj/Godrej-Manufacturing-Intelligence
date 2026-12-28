import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { CalendarClock, ChevronLeft, ChevronRight, TriangleAlert } from 'lucide-react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { Badge, Btn, Card, Drawer, Empty, ErrorBox, Select, Spinner, Stat, Tabs } from '../components/ui'
import { clock } from '../components/plan'
import { addDays, day, fmt, inr, pct, useFetch } from '../lib'

const TABS = ['Schedule', 'Problems', 'Materials'], DAY = 864e5
const at = (s: string) => +new Date(s.length > 10 ? s : s + 'T00:00:00')
const KIND: Record<string, string> = { time: 'Working time changed', people: 'Too few people', material: 'Material runs short', late: 'Overdue' }
const tint = (id: number) => ['#8b6cff', '#4dc3ff', '#1fa463', '#ff8a4a', '#e5527a', '#f5b342'][id % 6]

/** One line over the days: open hours in light, stops hatched, orders in colour. Every order can be opened. */
function Lane({ l, from, to, shift, open }: { l: any; from: number; to: number; shift: string; open: (w: any) => void }) {
  const pos = (a: string, b: string) => ({ left: `${Math.max(0, (at(a) - from) / (to - from) * 100)}%`, width: `${Math.max(.25, (Math.min(to, at(b)) - Math.max(from, at(a))) / (to - from) * 100)}%` })
  return <div className="relative h-14 rounded-xl bg-black/30 overflow-hidden">
    {l.open.filter((w: any) => !shift || w.shift === shift).map((w: any) => <span key={w.start} aria-hidden title={`${w.shift}, ${clock(w.start)} to ${clock(w.end)}`} className="absolute inset-y-1 rounded-md bg-white/10" style={pos(w.start, w.end)} />)}
    {l.stops.map((s: any) => <span key={s.start} title={`Planned stop, ${clock(s.start)} to ${clock(s.end)}`} role="img" aria-label={`Planned stop from ${day(s.start.slice(0, 10))} ${clock(s.start)} to ${clock(s.end)}`} className="absolute inset-y-1 rounded-md border border-warn/50" style={{ ...pos(s.start, s.end), backgroundImage: 'repeating-linear-gradient(45deg, rgb(245 179 66 / .35) 0 6px, transparent 6px 12px)' }} />)}
    {l.work.map((w: any) => w.kind === 'changeover' ? <span key={w.start} aria-hidden title={`Change over, ${clock(w.start)} to ${clock(w.end)}`} className="absolute inset-y-3 rounded-sm bg-white/60" style={pos(w.start, w.end)} />
      : <button key={w.start} type="button" onClick={() => open({ ...w, line: l.line })} title={`Order ${w.order_id}: ${w.product}`} aria-label={`Order ${w.order_id}, ${w.product}, ${fmt(w.units)} units, ${day(w.start.slice(0, 10))} ${clock(w.start)} to ${clock(w.end)}`} className="absolute inset-y-1.5 rounded-md px-1.5 text-left text-xs font-medium text-black overflow-hidden whitespace-nowrap cursor-pointer hover:brightness-110" style={{ ...pos(w.start, w.end), background: tint(w.order_id) }}>{(at(w.end) - at(w.start)) / (to - from) > .03 && w.order_id}</button>)}
  </div>
}

function Board({ d, start, days, plant, set }: any) {
  const [shift, setShift] = useState(''), [w, setW] = useState<any>(null), from = at(d.start), to = from + days * DAY, now = at(d.now)
  const shifts: string[] = [...new Set<string>(d.plants.flatMap((p: any) => p.lines.flatMap((l: any) => l.open.map((o: any) => o.shift as string))))]
  const heads = Array.from({ length: days }, (_, i) => addDays(d.start, i))
  return <>
    <div className="flex flex-wrap items-end gap-3 mb-5">
      <label className="flex flex-col gap-1 text-xs text-muted">Plant<Select value={plant} onChange={e => set({ plant: e.target.value })}><option value="">All plants</option>{d.plant_list.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></label>
      <label className="flex flex-col gap-1 text-xs text-muted">Shift<Select value={shift} onChange={e => setShift(e.target.value)}><option value="">All shifts</option>{shifts.map(s => <option key={s}>{s}</option>)}</Select></label>
      <div role="group" aria-label="Period" className="flex gap-1.5">{([[1, 'Day'], [7, 'Week'], [14, '2 weeks']] as [number, string][]).map(([n, t]) => <button key={n} type="button" aria-pressed={days === n} onClick={() => set({ days: String(n) })} className={`rounded-full px-4 py-2 text-sm cursor-pointer ${days === n ? 'bg-white text-black font-medium' : 'bg-card2 text-soft'}`}>{t}</button>)}</div>
      <div className="flex gap-1.5"><Btn kind="ghost" title="Earlier" onClick={() => set({ start: addDays(start, -days) })}><ChevronLeft size={16} aria-hidden /><span className="sr-only">Earlier</span></Btn><Btn kind="ghost" onClick={() => set({ start: '' })}>Today</Btn><Btn kind="ghost" title="Later" onClick={() => set({ start: addDays(start, days) })}><ChevronRight size={16} aria-hidden /><span className="sr-only">Later</span></Btn></div>
    </div>
    {d.without_times > 0 && <p className="text-sm text-warn mb-4 flex gap-2"><TriangleAlert size={16} className="shrink-0 mt-0.5" aria-hidden />{d.without_times} approved {d.without_times === 1 ? 'order has' : 'orders have'} no times on a line, because {d.without_times === 1 ? 'it was' : 'they were'} approved before the lines were set up. {d.without_times === 1 ? 'It counts' : 'They count'} in the daily totals of the plant.</p>}
    <div className="space-y-5">{d.plants.map((p: any) => <Card key={p.plant_id} title={p.plant} action={<span className="text-sm text-soft">{p.load == null ? 'No open hours in this period' : `${pct(p.load, 0)} of the open hours are booked`}{p.example && <> <Badge tone="amber">Example set-up</Badge></>}</span>}>
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- the wide timeline has to scroll with the keyboard too */}
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={`Timeline of ${p.plant}, can be scrolled sideways`}><div className="min-w-[640px]"><div className="grid grid-cols-[9rem_1fr] gap-x-3 text-xs text-muted"><span />
        <div className="flex">{heads.map(h => <span key={h} className="flex-1 border-l border-white/10 pl-1.5 pb-1">{days > 7 ? h.slice(8) : new Date(h + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })}</span>)}</div></div>
        <ul className="space-y-2">{p.lines.map((l: any) => <li key={l.line_id} className="grid grid-cols-[9rem_1fr] gap-x-3 items-center"><div className="min-w-0"><p className="text-sm text-ink truncate" title={l.line}>{l.line}</p><p className="text-xs text-muted">{l.load == null ? 'closed' : `${fmt((l.minutes_open - l.minutes_used) / 60)} h free`}</p></div>
          <div className="relative"><Lane l={l} from={from} to={to} shift={shift} open={setW} />{now > from && now < to && <span aria-hidden className="absolute -inset-y-1 w-0.5 bg-accent" style={{ left: `${(now - from) / (to - from) * 100}%` }} />}</div></li>)}</ul></div></div>
      {p.people.length > 0 && <p className="text-xs text-muted mt-4">People per shift: {p.people.map((x: any) => `${x.shift} ${x.people} ${x.skill.toLowerCase()}`).join(', ')}.</p>}</Card>)}</div>
    <ul className="flex flex-wrap gap-x-5 gap-y-2 text-xs text-muted mt-4"><li className="flex items-center gap-2"><i className="h-3 w-5 rounded-sm bg-[#8b6cff]" />Approved order</li><li className="flex items-center gap-2"><i className="h-3 w-5 rounded-sm bg-white/60" />Change over</li><li className="flex items-center gap-2"><i className="h-3 w-5 rounded-sm border border-warn/50 bg-warn/20" />Planned stop</li><li className="flex items-center gap-2"><i className="h-3 w-5 rounded-sm bg-white/10" />Open hours</li><li className="flex items-center gap-2"><i className="h-3 w-0.5 bg-accent" />Now</li></ul>
    <Drawer open={!!w} onClose={() => setW(null)} title={w ? `Order ${w.order_id}` : ''}>{w && <dl className="grid grid-cols-2 gap-4 text-sm">{[['Product', w.product], ['Goes to', w.to], ['Line', w.line], ['Units made in this block', fmt(w.units)], ['Starts', `${day(w.start.slice(0, 10))}, ${clock(w.start)}`], ['Ends', `${day(w.end.slice(0, 10))}, ${clock(w.end)}`], ['Status', w.status]].map(([a, b]) => <div key={a}><dt className="text-muted">{a}</dt><dd className="text-ink mt-0.5">{b}</dd></div>)}<div className="col-span-2 pt-2"><Link className="text-accent underline underline-offset-4" to="/allocation?tab=saved">Open Orders</Link></div></dl>}</Drawer>
  </>
}

function Problems({ q }: { q: string }) {
  const r = useFetch<any>(`/api/schedule/conflicts${q}`)
  if (r.error) return <ErrorBox message={r.error} />
  if (!r.data) return <Spinner />
  const c = r.data.conflicts
  return <Card title={c.length ? `${c.length} ${c.length === 1 ? 'thing does' : 'things do'} not fit any more` : 'Every approved order still fits'}><p className="text-sm text-soft">Approved orders are compared with the shifts, stops, people and material that are on file now. {r.data.note}</p>
    {c.length > 0 && <ul className="divide-y divide-white/10 mt-4">{c.map((x: any, i: number) => <li key={i} className="py-4 flex flex-wrap gap-x-4 gap-y-2 items-start"><Badge tone={x.kind === 'late' ? 'amber' : 'red'}>{KIND[x.kind]}</Badge><p className="flex-1 min-w-[16rem] text-sm text-ink">{x.text}</p><span className="text-sm text-muted">{x.plant}</span></li>)}</ul>}</Card>
}

function Materials({ q }: { q: string }) {
  const r = useFetch<any>(`/api/materials${q}`), [only, setOnly] = useState(false)
  if (r.error) return <ErrorBox message={r.error} />
  if (!r.data) return <Spinner />
  const d = r.data, v = (x: any, k: string) => fmt(x[k], x[k] < 100 && !Number.isInteger(x[k]) ? 1 : 0), rows = only ? d.rows.filter((x: any) => x.short || x.below_reorder) : d.rows
  if (!d.rows.length) return <Empty title="No material stock is on file" hint={<>Add materials, recipes and a stock count under <Link to="/setup" className="text-accent underline underline-offset-4">Set-up</Link>. Then every plan checks whether the material is there.</>} />
  return <><div className="grid sm:grid-cols-3 gap-4 mb-5"><Stat label="Materials at plants" value={d.rows.length} /><Stat label="Not enough for approved orders" value={d.short} tone={d.short ? 'text-bad' : 'text-good'} /><Stat label="Below the point to order again" value={d.below_reorder} tone={d.below_reorder ? 'text-warn' : 'text-good'} /></div>
    <Card title="Material stock and reservations" action={<label className="flex items-center gap-2 text-sm text-soft cursor-pointer"><input type="checkbox" checked={only} onChange={e => setOnly(e.target.checked)} />Only what needs attention</label>}>
      <table className="w-full"><thead><tr><th>Material</th><th>Plant</th><th className="text-right">Counted</th><th className="text-right">Reserved</th><th className="text-right">Safety stock</th><th className="text-right">Free</th><th className="text-right">Confirmed on its way</th><th>Last count</th><th>State</th></tr></thead>
        <tbody>{rows.map((x: any) => <tr key={`${x.plant_id}-${x.material_id}`}><td><span className="text-ink">{x.material}</span>{x.is_demo && <> <Badge tone="amber">Example</Badge></>}{x.value != null && <span className="block text-xs text-muted">worth {inr(x.value)}</span>}</td><td>{x.plant}</td><td className="text-right">{v(x, 'on_hand')} {x.unit}</td><td className="text-right">{v(x, 'reserved')}</td><td className="text-right">{v(x, 'safety_stock')}</td><td className="text-right">{v(x, 'free')}</td><td className="text-right">{v(x, 'confirmed_incoming')}</td><td>{day(x.counted_on)}</td><td>{x.short ? <Badge tone="red">Short</Badge> : x.below_reorder ? <Badge tone="amber">Order again</Badge> : x.expired > 0 ? <Badge tone="amber">Some expired</Badge> : <Badge tone="green">Enough</Badge>}</td></tr>)}</tbody></table>
      {!rows.length && <p className="text-sm text-soft py-6 text-center">Nothing needs attention.</p>}<p className="text-xs text-muted mt-4">{d.note}</p></Card></>
}

/** What runs where and when. */
export default function Schedule() {
  const { datasetId } = useApp(), me = useMe(), [p, setP] = useSearchParams(), tab = TABS.find(t => t.toLowerCase() === p.get('tab')) ?? TABS[0], days = [1, 7, 14].includes(Number(p.get('days'))) ? Number(p.get('days')) : 7
  const set = (x: Record<string, string>) => { const n = new URLSearchParams(p); Object.entries(x).forEach(([k, v]) => v ? n.set(k, v) : n.delete(k)); setP(n, { replace: true }) }
  const start = p.get('start') ?? '', plant = p.get('plant') ?? '', q = `?dataset_id=${datasetId}`
  const r = useFetch<any>(datasetId && tab === TABS[0] ? `/api/schedule${q}&days=${days}${start ? `&start=${start}` : ''}${plant ? `&plant_id=${plant}` : ''}` : null), [d, setD] = useState<any>(null)
  useEffect(() => { if (r.data) setD(r.data) }, [r.data])
  return <div><h1 className="font-display text-[2.4rem] leading-tight mb-1">Production schedule</h1><p className="text-soft mb-6">What runs on which line, what is still free, and which approved orders no longer fit.</p>
    <Tabs tabs={TABS} value={tab} onChange={t => set({ tab: t === TABS[0] ? '' : t.toLowerCase() })} />
    {tab === 'Problems' ? <Problems q={q} /> : tab === 'Materials' ? <Materials q={q} /> : r.error ? <ErrorBox message={r.error} /> : !d ? <Spinner /> : !d.set_up ? <Empty title="No lines and shifts are set up yet" hint={<><CalendarClock size={1} className="hidden" />Plans use the daily figures of each plant until then. {me.pages.includes('/setup') && <>Add them under <Link to="/setup" className="text-accent underline underline-offset-4">Set-up</Link>, or load the example there.</>}</>} />
      : <Board d={d} start={start || d.start} days={d.days} plant={plant} set={set} />}</div>
}
