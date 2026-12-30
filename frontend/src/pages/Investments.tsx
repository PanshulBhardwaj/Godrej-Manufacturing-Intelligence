import { useState } from 'react'
import { useApp } from '../ctx'
import { useMe } from '../components/session'
import { Bars, Lead, Notes, Title } from '../components/charts'
import { Badge, Btn, Card, ErrorBox, Field, Input, Select, Spinner } from '../components/ui'
import { Term } from '../components/help'
import { api, fmt, inr, pct, useFetch, when } from '../lib'

const TYPES = [['capacity', 'Add capacity at a plant'], ['new_plant', 'Build a new plant'], ['automation', 'Automate'], ['outsource', 'Outsource'], ['energy', 'Energy or renewable project'], ['other', 'Other']]
const blank = () => ({ name: '', type: 'capacity', capex: '', units: '', per_unit: '', saving: '', running: '', working_capital: '', resale: '', ramp: '50, 100', co2: '' })
const num = (v: string) => v.trim() === '' ? 0 : Number(v)

function Option({ o, i, set, drop }: any) {
  const N = (k: string, l: string, help?: string) => <Field id={`o${i}-${k}`} label={l} help={help}><Input id={`o${i}-${k}`} type="number" step="any" className="w-full" value={o[k]} onChange={e => set({ [k]: e.target.value })} /></Field>
  return <fieldset className="rounded-2xl border border-line p-4"><legend className="sr-only">Investment {i + 1}</legend><div className="flex flex-wrap items-end gap-3 mb-3"><Field id={`o${i}-name`} label="Name"><Input id={`o${i}-name`} value={o.name} className="w-64 max-w-full" onChange={e => set({ name: e.target.value })} /></Field><Field id={`o${i}-type`} label="Kind"><Select id={`o${i}-type`} value={o.type} onChange={e => set({ type: e.target.value })}>{TYPES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>{drop && <button type="button" className="text-xs text-muted hover:text-bad cursor-pointer pb-2.5" onClick={drop}>Remove</button>}</div>
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">{N('capex', 'Cost today (₹)')}{N('units', 'Extra units sold a year')}{N('per_unit', 'Earned on each extra unit (₹)')}{N('saving', 'Yearly saving (₹)')}</div>
    <details className="mt-3"><summary className="text-xs text-accent cursor-pointer">More Inputs</summary><div className="grid grid-cols-2 lg:grid-cols-5 gap-3 mt-3">{N('running', 'New yearly running cost (₹)')}{N('working_capital', 'Money tied up in stock (₹)')}{N('resale', 'Worth at the end (₹)')}{N('co2', 'CO₂ change a year (kg)', 'Minus means less')}<Field id={`o${i}-ramp`} label="Share reached each year (%)" help="50, 100 means half in year 1"><Input id={`o${i}-ramp`} className="w-full" value={o.ramp} onChange={e => set({ ramp: e.target.value })} /></Field></div></details></fieldset>
}

function Result({ r }: { r: any }) {
  const [open, setOpen] = useState(r.options[0].name); const o = r.options.find((x: any) => x.name === open) ?? r.options[0]
  return <div className="space-y-5" aria-live="polite"><Lead sub="Based on the figures you entered. An estimate, not a promise.">{r.headline}</Lead>
    <Card title="Compared"><table className="w-full"><thead><tr><th>Investment</th><th className="text-right">Cost</th><th className="text-right"><Term k="npv">Value created (NPV)</Term></th><th className="text-right">Low Case</th><th className="text-right">High Case</th><th className="text-right">Weighed Together</th><th className="text-right"><Term k="irr">Yearly return (IRR)</Term></th><th className="text-right">Paid Back In</th><th>Verdict</th></tr></thead><tbody>{r.options.map((x: any) => <tr key={x.name} className={x === o ? 'bg-brand/[.03]' : ''}><td><button className="text-left font-medium cursor-pointer hover:underline" onClick={() => setOpen(x.name)}>{x.name}</button><span className="block text-xs text-muted">{x.type_label}</span></td><td className="text-right">{inr(x.capex)}</td><td className={`text-right ${x.npv < 0 ? 'text-bad' : 'text-good'}`}>{inr(x.npv)}</td><td className="text-right">{inr(x.low)}</td><td className="text-right">{inr(x.high)}</td><td className={`text-right ${x.expected < 0 ? 'text-bad' : 'text-good'}`}>{inr(x.expected)}</td><td className="text-right">{x.irr != null ? pct(x.irr) : 'none'}</td><td className="text-right">{x.payback != null ? `${x.payback.toFixed(1)} years` : 'never'}</td><td className="min-w-[12rem]"><Badge tone={x.low > 0 ? 'green' : x.npv > 0 ? 'amber' : 'red'}>{x.verdict}</Badge></td></tr>)}</tbody></table></Card>
    {r.portfolio && <Card title="Best set within the budget"><p className="text-sm text-soft">{r.portfolio.names.length ? <>{r.portfolio.names.join(' and ')}: {inr(r.portfolio.spent)} spent, {inr(r.portfolio.left)} left, {inr(r.portfolio.expected)} expected value.</> : 'None of these fits the budget and creates value.'}</p></Card>}
    <div className="grid xl:grid-cols-2 gap-5"><Card title={`Cash each year: ${o.name}`}><Bars rows={o.flows.map((v: number, i: number) => ({ name: i ? `Year ${i}` : 'Today', v }))} show={inr} /></Card>
      <Card title="What changes the answer most"><table className="w-full"><thead><tr><th>If</th><th className="text-right">Worse</th><th className="text-right">Better</th></tr></thead><tbody>{o.sensitivity.map((s: any) => <tr key={s.what}><td className="whitespace-normal">{s.what}</td><td className="text-right text-bad">{inr(s.worse)}</td><td className="text-right text-good">{Math.abs(s.better) > 1 ? `+${inr(s.better)}` : '–'}</td></tr>)}</tbody></table>{o.break_even != null && <p className="text-sm text-soft mt-4">It breaks even at {pct(o.break_even, 0)} of the benefit you entered.</p>}{o.co2_kg_year != null && <p className="text-sm text-soft mt-2">CO₂: {fmt(o.co2_kg_year / 1000, 1)} t a year, as entered.</p>}</Card></div>
    <Notes items={r.assumptions} title="Assumptions behind these numbers" /><p className="text-xs text-muted">Get these before deciding: {r.gaps.map((g: string) => g[0].toLowerCase() + g.slice(1)).join('; ')}.</p></div>
}

export default function Investments() {
  const { datasetId } = useApp(), me = useMe()
  const s = useFetch<any>(datasetId ? `/api/investments-start?dataset_id=${datasetId}` : null), old = useFetch<any[]>('/api/investments')
  const [os, setOs] = useState([blank()]), [c, setC] = useState({ title: '', years: '10', rate: '12', tax: '25', growth: '0', inflation: '5', budget: '' }), [r, setR] = useState<any>(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true); setErr('')
    try {
      const options = os.map(o => ({ name: o.name.trim(), type: o.type, capex: num(o.capex), units: num(o.units), per_unit: num(o.per_unit), saving: num(o.saving), running: num(o.running), working_capital: num(o.working_capital), resale: num(o.resale), co2_kg_year: o.co2.trim() === '' ? null : Number(o.co2), ramp: o.ramp.split(',').map(x => Number(x) / 100).filter(x => !isNaN(x)) }))
      setR(await api(`/api/investments?dataset_id=${datasetId}`, { body: { title: c.title || 'Comparison', options, years: Number(c.years), rate: Number(c.rate) / 100, tax: Number(c.tax) / 100, growth: Number(c.growth) / 100, inflation: Number(c.inflation) / 100, budget: c.budget ? Number(c.budget) : null } })); old.reload()
    } catch (e: any) { setErr(e.message); setR(null) } finally { setBusy(false) }
  }
  const C = (k: keyof typeof c, l: string, help?: string) => <Field id={'c-' + k} label={l} help={help}><Input id={'c-' + k} type={k === 'title' ? 'text' : 'number'} className="w-full" value={c[k]} onChange={e => setC({ ...c, [k]: e.target.value })} /></Field>
  const ready = os.every(o => o.name.trim().length > 1 && num(o.capex) > 0 && (num(o.saving) > 0 || num(o.units) * num(o.per_unit) !== 0))
  const use = (p: any) => { const i = os.length - 1, o = { ...os[i], per_unit: p.per_unit?.toFixed(2) ?? '', name: os[i].name || `Expand ${p.plant}` }; setOs(os.map((x, j) => j === i ? o : x)) }
  return <div><Title d="Compare new capacity, automation, energy projects or a new plant. You enter the costs; the app works out whether they pay." />
    <div className="space-y-5">
      <Card title="What the records already say">{s.error ? <ErrorBox message={s.error} /> : !s.data ? <Spinner /> : <><table className="w-full"><thead><tr><th>Plant</th><th className="text-right">Capacity Used</th><th className="text-right">Earns per Unit</th><th className="text-right">Labour a Year</th><th className="text-right">Energy a Year</th><th /></tr></thead><tbody>{s.data.plants.map((p: any) => <tr key={p.plant_id}><td className="font-medium">{p.plant}</td><td className="text-right">{pct(p.used, 0)}</td><td className="text-right">{p.per_unit != null ? `₹${p.per_unit.toFixed(2)}` : 'no price'}</td><td className="text-right">{inr(p.labour_year)}</td><td className="text-right">{inr(p.energy_year)}</td><td className="text-right">{p.per_unit != null && <button className="text-xs link cursor-pointer whitespace-nowrap" onClick={() => use(p)}>Use in the form</button>}</td></tr>)}</tbody></table>
        <h3 className="text-sm font-medium text-ink mt-6">Products</h3><table className="w-full mt-1"><thead><tr><th>Product</th><th className="text-right">Margin</th><th className="text-right">Capacity Used</th><th>Suggests</th></tr></thead><tbody>{s.data.products.map((p: any) => <tr key={p.product_id}><td>{p.product}</td><td className="text-right">{pct(p.margin)}</td><td className="text-right">{pct(p.used, 0)}</td><td>{p.role ?? '–'}</td></tr>)}</tbody></table></>}</Card>
      <Card title="Your options"><div className="space-y-3">{os.map((o, i) => <Option key={i} o={o} i={i} set={(p: any) => setOs(os.map((x, j) => j === i ? { ...x, ...p } : x))} drop={os.length > 1 ? () => setOs(os.filter((_, j) => j !== i)) : null} />)}</div>
        {os.length < 10 && <div className="mt-3"><Btn kind="ghost" onClick={() => setOs([...os, blank()])}>Add another option</Btn></div>}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mt-6 pt-5 border-t border-line">{C('years', 'Years to look ahead')}{C('rate', 'Return you require (% a year)')}{C('budget', 'Budget for all (₹)', 'Optional')}{C('title', 'Name of this comparison')}{C('tax', 'Tax (%)')}{C('growth', 'Growth of benefits (% a year)')}{C('inflation', 'Growth of running cost (% a year)')}</div>
        <div className="mt-5 flex items-center gap-3 flex-wrap"><Btn onClick={run} disabled={busy || !ready || !me.actions.includes('run_analysis')}>{busy ? 'Calculating…' : 'Compare'}</Btn>{!ready && <span className="text-xs text-muted">Each option needs a name, a cost, and either extra units or a yearly saving.</span>}</div></Card>
      {err && <ErrorBox message={err} />}{r && <Result key={r.id} r={r} />}
      {!!old.data?.length && <Card title="Earlier comparisons"><ul className="divide-y divide-line text-sm">{old.data.map(x => <li key={x.id} className="py-2.5"><button className="text-left cursor-pointer hover:underline" onClick={() => api(`/api/investments/${x.id}`).then(setR).catch(e => setErr(e.message))}><span className="text-ink">{x.title}</span> <span className="text-muted">{when(x.created_at)}. {x.headline}</span></button></li>)}</ul></Card>}
    </div></div>
}
