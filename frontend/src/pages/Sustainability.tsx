import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { Bars, MonthLine, Notes, Title } from '../components/charts'
import { Badge, Btn, Card, Empty, ErrorBox, Field, Input, Select, Spinner, Stat } from '../components/ui'
import { api, day, fmt, inr, useFetch } from '../lib'

const SHOW = ['co2', 'energy', 'water', 'waste', 'renewable', 'water_recycled', 'waste_recycled', 'material']
const mon = (m: string) => day(m + '-01').replace(/^\d+ /, '')

function Mode({ d, reload }: { d: any; reload: () => void }) {
  const [m, setM] = useState(d.mode.mode), [p, setP] = useState(String(d.mode.carbon_price)), [err, setErr] = useState(''), [msg, setMsg] = useState('')
  const admin = useMe().actions.includes('admin')
  const save = async () => { setErr(''); setMsg(''); try { await api('/api/sustainability/mode', { method: 'PUT', body: { mode: m, carbon_price: Number(p) } }); setMsg('Saved. New orders and plans use it from now on.'); reload() } catch (e: any) { setErr(e.message) } }
  return <Card title="How decisions weigh CO₂">
    <fieldset disabled={!admin} className="space-y-3 text-sm">{[['profit', 'Profit first', 'Orders and plans are chosen on cost and profit. CO₂ is shown next to them.'], ['sustainable', 'Sustainability aware', 'Every tonne of CO₂ counts as a cost when plans are compared, so a cleaner plant wins when it costs only a little more.']].map(([k, t, x]) => <label key={k} className={`flex gap-3 rounded-2xl border p-4 cursor-pointer ${m === k ? 'border-purple/70 bg-purple/10' : 'border-line'}`}><input type="radio" name="mode" className="mt-1" checked={m === k} onChange={() => setM(k)} /><span><span className="block text-ink font-medium">{t}</span><span className="text-soft">{x}</span></span></label>)}
      {m === 'sustainable' && <Field id="cp" label="Value of one tonne of CO₂ (₹)" help="Your choice. The app does not know a correct figure."><Input id="cp" type="number" min={0} value={p} onChange={e => setP(e.target.value)} /></Field>}</fieldset>
    {err && <div className="mt-3"><ErrorBox message={err} /></div>}{msg && <p className="text-sm text-good mt-3" role="status">{msg}</p>}
    {admin ? <div className="mt-4"><Btn onClick={save} disabled={p === '' || (m === d.mode.mode && Number(p) === d.mode.carbon_price)}>Save</Btn></div> : <p className="text-xs text-muted mt-3">An administrator can change this.</p>}</Card>
}

function Factors({ d, reload }: { d: any; reload: () => void }) {
  const [e, setE] = useState<any>(null), [err, setErr] = useState(''); const admin = useMe().actions.includes('admin')
  const save = async () => { try { await api('/api/sustainability/factors', { method: 'PUT', body: { [e.k]: { value: Number(e.value), source: e.source } } }); setE(null); setErr(''); reload() } catch (x: any) { setErr(x.message) } }
  return <Card title="Conversion factors"><p className="text-sm text-soft mb-2 max-w-2xl">These turn readings into CO₂. Replace them with the ones your auditor uses.</p><ul className="divide-y divide-line">{Object.entries<any>(d.factors).map(([k, f]) => <li key={k} className="py-3 text-sm"><div className="flex items-baseline gap-3 flex-wrap"><span className="flex-1 text-ink">{f.label}</span><span className="font-display text-xl">{f.value}</span>{admin && <button className="text-xs text-accent underline cursor-pointer" onClick={() => { setErr(''); setE({ k, value: f.value, source: '' }) }}>Change</button>}</div><p className="text-xs text-muted mt-0.5">{f.source}</p>
    {e?.k === k && <div className="flex flex-wrap items-end gap-3 mt-3"><Field id="fv" label="New value"><Input id="fv" type="number" step="any" className="w-28" value={e.value} onChange={x => setE({ ...e, value: x.target.value })} /></Field><Field id="fs" label="Source"><Input id="fs" className="w-72 max-w-full" placeholder="Document and year" value={e.source} onChange={x => setE({ ...e, source: x.target.value })} /></Field><Btn onClick={save} disabled={!e.source.trim() || e.value === ''}>Save</Btn><Btn kind="ghost" onClick={() => setE(null)}>Cancel</Btn></div>}</li>)}</ul>{err && <ErrorBox message={err} />}</Card>
}

export default function Sustainability() {
  const { datasetId } = useApp(); const [k, setK] = useState('co2')
  const { data: d, error, reload } = useFetch<any>(datasetId ? `/api/sustainability?dataset_id=${datasetId}` : null)
  const T = <Title t="Sustainability" d="Energy, CO₂, water and waste at every plant, from measured readings." />
  if (error) return <>{T}<ErrorBox message={error} /></>
  if (!d) return <>{T}<Spinner /></>
  if (!d.enough) return <>{T}<div className="space-y-5"><Empty title="Nothing to show yet" hint={<>{d.why} <Link className="text-accent underline" to="/data">Open Import and validate data</Link></>} /><Factors d={d} reload={reload} /></div></>
  const M = d.measures, has = SHOW.filter(x => d.rates[x] != null), m = M[has.includes(k) ? k : has[0]], kk = has.includes(k) ? k : has[0]
  const v = (x: string, n: any) => n == null ? '–' : `${fmt(n, M[x].digits)} ${M[x].unit}`
  const ranked = d.plants.filter((p: any) => p[kk] != null).sort((a: any, b: any) => (a[kk] - b[kk]) * -m.better)
  return <div>{T}<div className="space-y-5">
    <div className="grid grid-cols-2 xl:grid-cols-4 gap-3"><Stat label="CO₂" value={d.total.co2_kg != null ? `${fmt(d.total.co2_kg / 1000)} t` : '–'} sub={`${v('co2', d.rates.co2)} a unit, ${mon(d.from)} to ${mon(d.to)}`} /><Stat label="Electricity" value={d.total.electricity_kwh != null ? `${fmt(d.total.electricity_kwh / 1e6, 1)}M kWh` : '–'} sub={d.rates.renewable != null ? `${fmt(d.rates.renewable)}% renewable` : 'renewable share not loaded'} /><Stat label="Water" value={d.total.water_m3 != null ? `${fmt(d.total.water_m3)} m³` : '–'} sub={d.rates.water_recycled != null ? `${fmt(d.rates.water_recycled)}% recycled` : 'not loaded'} /><Stat label="Waste" value={d.total.waste_kg != null ? `${fmt(d.total.waste_kg / 1000)} t` : '–'} sub={d.rates.waste_recycled != null ? `${fmt(d.rates.waste_recycled)}% recycled` : 'not loaded'} /></div>
    {d.unusual.length > 0 && <Card title="Unusual in the latest month"><ul className="divide-y divide-line">{d.unusual.map((u: any) => <li key={u.title} className="py-2.5 text-sm flex flex-wrap gap-x-3 gap-y-1 items-center"><Badge tone={u.good ? 'green' : 'red'}>{u.good ? 'Better' : 'Worse'}</Badge><span className="text-ink">{u.title}</span><span className="text-muted">{u.text}</span></li>)}</ul></Card>}
    <Card title="Compare plants" action={<Select aria-label="Measure" value={kk} onChange={e => setK(e.target.value)}>{has.map(x => <option key={x} value={x}>{M[x].label}</option>)}</Select>}>
      <div className="grid xl:grid-cols-2 gap-8"><div><p className="text-xs text-muted mb-3">{m.label} in {m.unit}, best first. All plants: {v(kk, d.rates[kk])}.</p><Bars rows={ranked.map((p: any, i: number) => ({ name: p.plant, v: p[kk], hot: i === 0 }))} show={x => v(kk, x)} /></div><div><p className="text-xs text-muted mb-3">All plants by month</p><MonthLine rows={d.months} k={kk} unit={m.unit} digits={m.digits} /></div></div>
      <p className="text-xs text-muted mt-4">{d.notes[0]}</p></Card>
    <Card title="Every measure"><table className="w-full"><thead><tr><th>Plant</th>{has.map(x => <th key={x} className="text-right">{M[x].label} ({M[x].unit})</th>)}</tr></thead><tbody>{d.plants.map((p: any) => <tr key={p.plant_id}><td className="font-medium">{p.plant}</td>{has.map(x => <td key={x} className="text-right">{fmt(p[x], M[x].digits)}</td>)}</tr>)}</tbody></table></Card>
    {d.openings.length > 0 && <Card title="Possible improvements"><ul className="divide-y divide-line">{d.openings.map((o: any) => <li key={o.key} className="py-3"><div className="grid md:grid-cols-[1fr_auto] gap-x-4 text-sm"><span className="font-medium text-ink">{o.title}</span><span className="md:text-right text-soft">{o.saves}{o.co2_kg ? `, ${fmt(o.co2_kg / 1000)} t CO₂` : ''}{o.rupees ? `, ${inr(o.rupees)}` : ''}</span></div><p className="text-xs text-muted mt-1">{o.why} {o.assumption}</p></li>)}</ul></Card>}
    {d.transport && <Card title="Trucks to customers"><p className="text-sm text-soft">Approved orders need {fmt(d.transport.km)} km of truck trips, about {fmt(d.transport.kg / 1000, 1)} t CO₂. {d.transport.by_plant.map((p: any) => `${p.plant}: ${fmt(p.kg / 1000, 1)} t`).join(', ')}.</p></Card>}
    <div className="grid xl:grid-cols-2 gap-5 items-start"><Mode d={d} reload={reload} /><Factors d={d} reload={reload} /></div>
    {d.missing.map((x: string) => <p key={x} className="text-sm text-warn">{x}</p>)}<Notes items={d.notes} title="What is counted" />
  </div></div>
}
