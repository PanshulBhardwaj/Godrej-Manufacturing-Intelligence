import { usePlantLook } from '../components/plantfocus'
import { FormEvent, useEffect, useRef, useState } from 'react'
import { ArrowRight, PowerOff } from 'lucide-react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Empty, ErrorBox, Field, Input, Select, Spinner } from '../components/ui'
import { addDays, api, fmt, inr, useFetch } from '../lib'

type Errs = Record<string, string>


function SplitBar({ items }: { items: any[] }) {
  const { color } = usePlantLook(), used = items.filter(a => a.quantity > 0), total = used.reduce((t, a) => t + a.quantity, 0) || 1
  return (
    <div>
      <div className="flex h-8 rounded-full overflow-hidden bg-card2 border border-line" role="img" aria-label={used.map(a => `${a.plant} ${fmt(a.quantity)}`).join(', ')}>
        {used.map(a => <div key={a.plant_id} style={{ width: `${a.quantity / total * 100}%`, background: color(a.plant_id) }} className="grid place-items-center text-xs font-semibold text-onbrand overflow-hidden whitespace-nowrap">{a.quantity / total >= 0.15 ? `${(a.quantity / total * 100).toFixed(0)}%` : ''}</div>)}
      </div>
      <div className="flex flex-wrap gap-x-5 gap-y-1 mt-2 text-xs text-soft">{items.map(a => <span key={a.plant_id} className="flex items-center gap-1.5"><i className="h-2 w-2 rounded-full inline-block" style={{ background: color(a.plant_id) }} />{a.plant.replace(' Plant', '')} <b className="text-ink font-medium">{fmt(a.quantity)}</b></span>)}</div>
    </div>)
}

const Delta = ({ label, value, good }: { label: string; value: string; good: boolean | null }) => (
  <div className="rounded-2xl border border-line bg-card2 px-4 py-3"><div className="text-xs text-muted">{label}</div>
    <div className={`font-display text-figure ${good === null ? 'text-ink' : good ? 'text-good' : 'text-bad'}`}>{value}</div></div>)

function Side({ title, s, tone }: { title: string; s: any; tone?: string }) {
  return (
    <Card title={title}>
      {s.status === 'optimal' || s.status === 'feasible' ? <>
        <div className="grid grid-cols-3 gap-3 mb-4">
          <div><div className="text-xs text-muted">Est. cost</div><div className="font-display text-2xl">{inr(s.total_cost)}</div></div>
          <div><div className="text-xs text-muted">Completion</div><div className="font-display text-2xl">{s.completion.slice(5)}</div><div className="text-xs text-muted">{s.working_days} working days</div></div>
          <div><div className="text-xs text-muted">Plants</div><div className="font-display text-2xl">{s.plants_used}</div></div>
        </div><SplitBar items={s.allocation} /></> :
        <div className={`rounded-xl p-3 text-sm ${tone === 'bad' ? 'bg-bad/10 text-bad' : 'bg-card2 text-soft'}`}>{s.status === 'infeasible' ? 'No feasible plan. ' : ''}{s.message}</div>}
    </Card>)
}

function Result({ r }: { r: any }) {
  const c = r.comparison, tone = r.tone as string
  const box = tone === 'bad' ? 'border-bad/40 bg-bad/10' : tone === 'warn' ? 'border-warn/40 bg-warn/10' : 'border-good/40 bg-good/10'
  return (
    <div className="space-y-5" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>{r.product.name}</span>·<span>{fmt(r.request.quantity)} units</span>·<span>{r.request.deadline ? `deadline ${r.request.deadline}` : 'no deadline'}</span>·
        {r.outages.map((o: any) => <Badge key={o.plant_id} tone="amber">{o.plant}: {o.start_date} → {o.end_date}{o.remaining_output_pct ? ` at ${o.remaining_output_pct}% output` : ' full stop'}</Badge>)}
        <Badge tone={r.dataset.data_type === 'simulated' ? 'slate' : 'green'}>{r.dataset.data_type === 'simulated' ? 'Simulated data' : 'Actual data'}</Badge>
      </div>
      <section className={`rounded-3xl border p-6 ${box}`} role="status">
        <div className="text-xs text-muted mb-1">Verdict</div>
        <p className="font-display text-figure text-ink max-w-4xl">{r.verdict}</p>
      </section>
      {c.cost_delta != null && <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Delta label="Cost change" value={`${c.cost_delta >= 0 ? '+' : '−'}${inr(Math.abs(c.cost_delta))}`} good={Math.abs(c.cost_delta) < 1 ? null : c.cost_delta < 0} />
        <Delta label="Cost change %" value={`${c.cost_delta_pct >= 0 ? '+' : '−'}${Math.abs(c.cost_delta_pct * 100).toFixed(1)}%`} good={Math.abs(c.cost_delta) < 1 ? null : c.cost_delta < 0} />
        <Delta label="Completion change" value={c.days_delta === 0 ? 'none' : `${c.days_delta > 0 ? '+' : '−'}${Math.abs(c.days_delta)} days`} good={c.days_delta === 0 ? null : c.days_delta < 0} />
        <Delta label="Expected acceptance" value={c.acceptance_delta == null ? 'n/a' : `${c.acceptance_delta >= 0 ? '+' : '−'}${Math.abs(c.acceptance_delta * 100).toFixed(2)} pts`} good={c.acceptance_delta == null || Math.abs(c.acceptance_delta) < 5e-5 ? null : c.acceptance_delta > 0} />
      </div>}
      <div className="grid xl:grid-cols-2 gap-5"><Side title="Normal operation" s={r.baseline} /><Side title="With the outage" s={r.scenario} tone={tone} /></div>

      <div className="grid xl:grid-cols-2 gap-5">
        <Card title="Where the units move"><table className="w-full"><thead><tr><th>Plant</th><th className="text-right">Normal</th><th></th><th className="text-right">With Outage</th><th className="text-right">Change</th></tr></thead>
          <tbody>{r.shifts.map((x: any) => <tr key={x.plant_id}><td>{x.plant}{x.outage && <span className="ml-2"><Badge tone="amber">outage</Badge></span>}</td><td className="text-right">{fmt(x.baseline)}</td><td className="text-dim"><ArrowRight size={14} /></td>
            <td className="text-right font-medium">{fmt(x.scenario)}</td><td className={`text-right ${x.change > 0 ? 'text-warn' : x.change < 0 ? 'text-muted' : 'text-dim'}`}>{x.change === 0 ? '–' : `${x.change > 0 ? '+' : '−'}${fmt(Math.abs(x.change))}`}</td></tr>)}</tbody></table>
          {r.scenario.notes?.length > 0 && <ul className="mt-3 text-xs text-muted space-y-1">{r.scenario.notes.map((n: string) => <li key={n}>• {n}</li>)}</ul>}</Card>
        <Card title="What you can do about it">{r.mitigations.length ? <ul className="space-y-2.5 text-sm text-soft">{r.mitigations.map((m: string, i: number) => <li key={i} className="flex gap-2"><span className="text-accent mt-0.5">▸</span><span>{m}</span></li>)}</ul> : <p className="text-sm text-muted">Nothing needs to change for this scenario.</p>}</Card>
      </div>

      <Card title="Which plant matters most"><p className="text-xs text-muted mb-3">{r.criticality_note}</p>
        <table className="w-full"><thead><tr><th>Plant</th><th className="text-right">Units Normally</th><th>If It Goes Down</th><th className="text-right">Extra Cost</th><th className="text-right">Extra Time</th></tr></thead>
          <tbody>{r.criticality.map((x: any) => <tr key={x.plant_id}><td className="font-medium">{x.plant}</td><td className="text-right">{fmt(x.units_in_baseline)}</td>
            <td>{['optimal', 'feasible'].includes(x.status) ? <Badge tone={x.cost_delta > 1 ? 'amber' : 'green'}>{x.cost_delta > 1 ? 'order survives, costs more' : 'no impact'}</Badge> : <Badge tone="red">order fails</Badge>}</td>
            <td className="text-right">{x.cost_delta != null ? (x.cost_delta > 1 ? `+${inr(x.cost_delta)}` : '–') : <span className="text-bad">short by {fmt(x.shortfall)}</span>}</td>
            <td className="text-right">{x.days_delta != null ? (x.days_delta ? `+${x.days_delta} days` : '–') : '–'}</td></tr>)}</tbody></table></Card>
      <details className="text-xs text-muted"><summary className="cursor-pointer text-accent">Method and Limits</summary><ul className="list-disc ml-5 mt-2 space-y-1">{r.assumptions.map((a: string) => <li key={a}>{a}</li>)}</ul><p className="mt-2">{r.disclaimer}</p></details>
    </div>)
}

export default function WhatIf() {
  const { datasetId, plants } = useApp()
  const prods = useFetch<any[]>('/api/master/products')
  const hist = useFetch<any[]>('/api/scenarios')
  const today = addDays(null, 0)
  const [f, setF] = useState({ product_id: '', quantity: '', start_date: today, deadline: addDays(today, 75), objective: 'cost', plant_id: '', o_start: addDays(today, 14), o_end: addDays(today, 44), remaining: 0 })
  const [errs, setErrs] = useState<Errs>({})
  const [sumErrs, setSumErrs] = useState<Errs>({})
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [srv, setSrv] = useState('')
  const summary = useRef<HTMLDivElement>(null)
  const live = useRef(datasetId); live.current = datasetId
  useEffect(() => { setRes(null) }, [datasetId])
  const set = (p: Partial<typeof f>) => setF(s => ({ ...s, ...p }))
  const check = (v = f): Errs => {
    const e: Errs = {}
    if (!v.product_id) e.product_id = 'Choose a product.'
    if (!v.quantity || !(Number(v.quantity) > 0)) e.quantity = 'Enter a quantity greater than zero.'
    if (!v.plant_id) e.plant_id = 'Choose the plant that goes down.'
    if (!v.start_date) e.start_date = 'Choose a start date.'
    if (!v.o_start || !v.o_end) e.o_start = 'Choose both outage dates.'
    else if (v.o_end < v.o_start) e.o_start = 'The outage cannot end before it starts.'
    if (v.deadline && v.deadline < v.start_date) e.deadline = 'The deadline must be on or after the start date.'
    return e
  }
  const blur = (k: string) => { const e = check(); setErrs(p => ({ ...p, [k]: e[k] || '' })) }
  const run = async (ev?: FormEvent) => {
    ev?.preventDefault(); const e = check(); setErrs(e); setSumErrs(e); setSrv('')
    if (Object.keys(e).length) { setTimeout(() => summary.current?.focus(), 0); return }
    setBusy(true)
    try {
      const at = datasetId, r = await api('/api/scenarios/outage', { body: { dataset_id: datasetId, product_id: Number(f.product_id), quantity: Number(f.quantity), start_date: f.start_date, deadline: f.deadline || null,
        objective: f.objective, outages: [{ plant_id: Number(f.plant_id), start_date: f.o_start, end_date: f.o_end, remaining_output_pct: Number(f.remaining) }] } })
      if (at === live.current) setRes(r)
      hist.reload()
    } catch (x: any) { setSrv(x.message); setRes(null) } finally { setBusy(false) }
  }
  const errList = Object.entries(sumErrs).filter(([, v]) => v)
  const d = (k: string, help = false) => errs[k] ? `${k}-err` : help ? `${k}-help` : undefined

  return (
    <div className="space-y-5">
      <form onSubmit={run} noValidate className="glass rounded-3xl p-5 md:p-6" aria-label="Plant outage scenario">
        {errList.length > 0 && <div ref={summary} tabIndex={-1} role="alert" className="bg-bad/10 border border-bad/30 rounded-xl p-3 text-sm text-bad mb-4">
          <div className="font-medium">Fix {errList.length} problem{errList.length > 1 ? 's' : ''} to continue</div>
          <ul className="list-disc ml-4">{errList.map(([k, v]) => <li key={k}><a href={`#${k}`} className="underline" onClick={e => { e.preventDefault(); document.getElementById(k)?.focus() }}>{v}</a></li>)}</ul></div>}
        <div className="flex items-center gap-2 text-sm text-ink mb-3"><PowerOff size={16} className="text-warn" />What if a plant stops?</div>
        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <Field id="product_id" label="Product" error={errs.product_id}>
            <Select id="product_id" className="w-full" value={f.product_id} aria-invalid={!!errs.product_id} aria-describedby={d('product_id')} onBlur={() => blur('product_id')} onChange={e => set({ product_id: e.target.value })}>
              <option value="">Select a product…</option>{prods.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
          <Field id="quantity" label="Order quantity (units)" error={errs.quantity} help="e.g. 900000">
            <Input id="quantity" className="w-full" type="number" min={1} value={f.quantity} aria-invalid={!!errs.quantity} aria-describedby={d('quantity', true)} onBlur={() => blur('quantity')} onChange={e => set({ quantity: e.target.value })} /></Field>
          <Field id="start_date" label="Order start" error={errs.start_date}><Input id="start_date" className="w-full" type="date" value={f.start_date} onChange={e => set({ start_date: e.target.value })} /></Field>
          <Field id="deadline" label="Deadline" error={errs.deadline} help="Clear it to use a 90-day horizon."><Input id="deadline" className="w-full" type="date" value={f.deadline} aria-invalid={!!errs.deadline} aria-describedby={d('deadline', true)} onBlur={() => blur('deadline')} onChange={e => set({ deadline: e.target.value })} /></Field>
          <Field id="plant_id" label="Plant that goes down" error={errs.plant_id}>
            <Select id="plant_id" className="w-full" value={f.plant_id} aria-invalid={!!errs.plant_id} aria-describedby={d('plant_id')} onBlur={() => blur('plant_id')} onChange={e => set({ plant_id: e.target.value })}>
              <option value="">Select a plant…</option>{plants.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
          <Field id="o_start" label="Outage from" error={errs.o_start}><Input id="o_start" className="w-full" type="date" value={f.o_start} aria-invalid={!!errs.o_start} aria-describedby={d('o_start')} onChange={e => set({ o_start: e.target.value })} /></Field>
          <Field id="o_end" label="Outage until"><Input id="o_end" className="w-full" type="date" value={f.o_end} onChange={e => set({ o_end: e.target.value })} /></Field>
          <Field id="remaining" label={`Output during outage: ${f.remaining}%`} help={f.remaining === 0 ? 'Full stop' : 'Reduced output'}>
            <input id="remaining" type="range" min={0} max={100} step={5} value={f.remaining} className="w-full" onChange={e => set({ remaining: Number(e.target.value) })} /></Field>
        </div>
        <div className="flex flex-wrap items-end gap-3 mt-5">
          <label className="text-xs text-muted flex flex-col gap-1.5">Plan objective<Select value={f.objective} onChange={e => set({ objective: e.target.value })}>
            {[['cost', 'Minimize cost'], ['time', 'Minimize delivery time'], ['quality', 'Maximize quality'], ['balance', 'Balance load'], ['risk', 'Minimize risk']].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></label>
          <Btn kind="ghost" onClick={() => set({ o_start: f.start_date, o_end: addDays(f.start_date, 13) })}>Outage: first 2 weeks</Btn>
          <Btn kind="ghost" onClick={() => set({ o_start: f.start_date, o_end: f.deadline || addDays(f.start_date, 90) })}>Outage: whole window</Btn>
          <Btn type="submit" disabled={busy}>{busy ? 'Comparing…' : 'Compare scenarios'}</Btn>
        </div>
      </form>
      {srv && <ErrorBox message={srv} />}
      {busy ? <Spinner label="Solving normal operation and the outage…" /> : res ? <Result r={res} /> :
        <Empty title="Stress-test an order" hint="Pick a plant and the dates it is unavailable. You will see how the plan, cost and delivery date change, and which plant the order depends on most." />}
      {hist.data && hist.data.length > 0 && <Card title="Earlier scenarios"><table className="w-full"><thead><tr><th>#</th><th>When</th><th>Product</th><th className="text-right">Quantity</th><th>Outage</th><th>Result</th><th></th></tr></thead>
        <tbody>{hist.data.slice(0, 8).map(h => <tr key={h.id}><td>{h.id}</td><td>{h.created_at.slice(0, 16).replace('T', ' ')}</td><td>{h.product}</td><td className="text-right">{fmt(h.quantity)}</td><td className="text-xs text-muted">{h.outages.join(', ')}</td>
          <td><Badge tone={h.tone === 'bad' ? 'red' : h.tone === 'warn' ? 'amber' : 'green'}>{h.tone === 'bad' ? 'order fails' : h.tone === 'warn' ? 'costs more' : 'no impact'}</Badge></td>
          <td><Btn kind="ghost" onClick={() => api(`/api/scenarios/${h.id}`).then(setRes).catch(e => setSrv(e.message))}>Open</Btn></td></tr>)}</tbody></table></Card>}
    </div>)
}
