import { usePlantLook } from '../components/plantfocus'
import { FormEvent, useEffect, useRef, useState } from 'react'
import { CalendarClock, Download, Factory, Layers, ShieldCheck, Sparkles } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Empty, ErrorBox, Field, Input, Select, Spinner, Tabs } from '../components/ui'
import WhatIf from './WhatIf'
import { addDays, api, download, fmt, inr, pct, shortPlant, useFetch } from '../lib'
import { C } from '../theme'
import { PageTitle } from '../components/page'

const OBJ_HINT: Record<string, string> = {
  cost: 'Lowest estimated total cost', time: 'Finish the whole order soonest', quality: 'Fewest expected rejects',
  balance: 'Spread load by available capacity', risk: 'Use the most reliable plants',
}
type Errs = Record<string, string>


const Metric = ({ icon: Icon, label, value, sub }: any) => (
  <div className="flex gap-3 items-start"><div className="mt-1 h-9 w-9 rounded-full bg-accent/10 text-accent grid place-items-center shrink-0"><Icon size={17} /></div>
    <div><div className="text-xs text-muted">{label}</div><div className="font-display text-section text-ink">{value}</div>{sub && <div className="text-xs text-muted">{sub}</div>}</div></div>)

function AllocationBar({ items }: { items: any[] }) {
  const { color } = usePlantLook(), used = items.filter(a => a.quantity > 0)
  return (
    <div>
      <div className="flex h-11 rounded-full overflow-hidden bg-card2 border border-line" role="img" aria-label={'Allocation: ' + used.map(a => `${a.plant} ${(a.share * 100).toFixed(0)}%`).join(', ')}>
        {used.map(a => <div key={a.plant_id} style={{ width: `${a.share * 100}%`, background: color(a.plant_id) }} className="grid place-items-center text-[13px] font-semibold text-onbrand min-w-0 overflow-hidden whitespace-nowrap px-2">{a.share >= 0.12 ? `${(a.share * 100).toFixed(0)}%` : ''}</div>)}
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-1 mt-3 text-sm">{items.map(a => <span key={a.plant_id} className="flex items-center gap-2 text-soft"><i className="h-2.5 w-2.5 rounded-full inline-block" style={{ background: color(a.plant_id) }} />{a.plant}<b className="text-ink font-medium">{fmt(a.quantity)}</b></span>)}</div>
    </div>)
}

function Results({ res, onUseDate }: { res: any; onUseDate?: (d: string) => void }) {
  const { color } = usePlantLook()
  const [err, setErr] = useState('')
  const rq = res.request, plan = res.plan, alloc: any[] = res.allocation
  const chosen = res.alternatives?.find((a: any) => a.chosen)
  const ex = (f: string) => download(`/api/export/optimization/${res.id}?format=${f}`).catch(e => setErr(e.message))
  const chart = alloc.map(a => ({ plant: a.plant.replace(' Plant', ''), 'Capacity before deadline': Math.round(a.capacity_limit), Allocated: a.quantity }))
  return (
    <div className="space-y-5" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>{res.product.name}</span>·<span>{fmt(rq.quantity)} units{rq.inventory_on_hand ? ` (${fmt(rq.inventory_on_hand)} in stock → ${fmt(rq.net_quantity)} to make)` : ''}</span>·<span>{rq.objective_label}</span>·
        <span>{rq.deadline ? `deadline ${rq.deadline}` : `no deadline · ${rq.horizon_days}-day horizon`}</span>
        <Badge tone={res.dataset.data_type === 'simulated' ? 'slate' : 'green'}>{res.dataset.data_type === 'simulated' ? 'Simulated data' : 'Actual data'}</Badge>
        {res.id && <span className="ml-auto flex gap-2"><Btn kind="ghost" onClick={() => ex('xlsx')}><Download size={14} />Excel</Btn><Btn kind="ghost" onClick={() => ex('csv')}><Download size={14} />CSV</Btn></span>}
      </div>
      {err && <ErrorBox message={err} />}

      {plan && ['optimal', 'feasible'].includes(res.status) && <>
        <section className="rounded-3xl border border-accent/25 glass p-6 md:p-7">
          <div className="flex items-center gap-2 text-xs text-accent mb-1"><Sparkles size={14} />Recommended production plan</div>
          <div className="flex flex-wrap items-end gap-x-10 gap-y-4">
            <div><div className="text-xs text-muted">Estimated total cost</div><div className="font-display text-figure text-ink">{inr(plan.total_cost)}</div><div className="text-sm text-muted mt-1">₹{plan.avg_unit_cost.toFixed(2)} per unit · from historical cost</div></div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-x-8 gap-y-4 flex-1 min-w-[20rem]">
              <Metric icon={Factory} label="Plants used" value={plan.plants_used} sub={`of ${alloc.length} eligible`} />
              <Metric icon={CalendarClock} label="Completion" value={plan.completion.slice(5)} sub={`${plan.working_days} working days`} />
              <Metric icon={ShieldCheck} label="Expected acceptance" value={plan.expected_acceptance != null ? pct(plan.expected_acceptance, 2) : 'n/a'} />
              <Metric icon={Layers} label="Peak plant load" value={pct(plan.max_load, 0)} sub="of free capacity" />
            </div>
          </div>
          <div className="mt-6"><AllocationBar items={alloc} /></div>
        </section>

        <Card title="Allocation by plant"><div className="overflow-x-auto"><table className="w-full">
          <thead><tr><th>Plant</th><th className="text-right">Units</th><th className="text-right">Share</th><th className="text-right">₹/unit</th><th className="text-right">Cost</th><th>Time</th><th>Capacity Used</th><th>Utilisation (Window)</th></tr></thead>
          <tbody>{alloc.map(a => <tr key={a.plant_id}>
            <td><i className="h-2.5 w-2.5 rounded-full inline-block mr-2" style={{ background: color(a.plant_id) }} /><span className="font-medium">{a.plant}</span>{a.quantity === 0 && <span className="ml-2"><Badge>not used</Badge></span>}</td>
            <td className="text-right font-medium">{fmt(a.quantity)}</td><td className="text-right">{pct(a.share, 1)}</td><td className="text-right">{a.unit_cost.toFixed(2)}</td><td className="text-right">{inr(a.cost)}</td>
            <td>{a.quantity ? <>{a.working_days} days<div className="text-xs text-muted">done {a.completion}</div></> : '–'}</td>
            <td className="w-44"><div className="h-1.5 rounded-full bg-card2 overflow-hidden"><div className="h-full rounded-full bg-accent" style={{ width: `${Math.min(100, (a.capacity_used_pct || 0) * 100)}%` }} /></div><div className="text-xs text-muted mt-1">{pct(a.capacity_used_pct, 0)} of {fmt(a.capacity_limit)}</div></td>
            <td className="text-sm">{a.utilization_before != null ? `${pct(a.utilization_before, 0)} → ` : ''}<b className="font-medium">{a.utilization_after != null ? pct(a.utilization_after, 0) : '–'}</b></td></tr>)}</tbody></table></div></Card>

        <div className="grid xl:grid-cols-2 gap-5">
          <Card title="Why this allocation"><ul className="space-y-2.5 text-sm text-soft">{res.explanation.map((l: string, i: number) => <li key={i} className={`flex gap-2 ${i === 0 ? 'text-ink' : ''}`}><span className="text-accent mt-0.5">▸</span><span>{l}</span></li>)}</ul></Card>
          <Card title="What constrains the answer">{res.constraints.length ? <ul className="space-y-2.5 text-sm text-soft">{res.constraints.map((l: string, i: number) => <li key={i} className="flex gap-2"><span className="text-warn mt-0.5">●</span><span>{l}</span></li>)}</ul> : <p className="text-sm text-muted">No constraint is binding: capacity and the deadline leave room.</p>}</Card>
        </div>

        <Card title="Capacity versus allocation"><div className="h-60"><ResponsiveContainer><BarChart data={chart} margin={{ right: 12 }}><CartesianGrid stroke={C.grid} vertical={false} /><XAxis dataKey="plant" /><YAxis tickFormatter={v => fmt(v / 1e6, 1) + 'M'} width={50} />
          <Tooltip formatter={(v: any) => fmt(v)} /><Legend /><Bar dataKey="Capacity before deadline" fill={C.stone} radius={[6, 6, 0, 0]} /><Bar dataKey="Allocated" fill={C.brand} radius={[6, 6, 0, 0]} /></BarChart></ResponsiveContainer></div></Card>

        <Card title="Compared with feasible alternatives" info={'All plans use the same history-based estimates, so differences are comparable but are estimates, not guaranteed savings.'}><div className="overflow-x-auto"><table className="w-full">
          <thead><tr><th>Plan</th><th className="text-right">Est. Cost</th><th className="text-right">Versus Chosen</th><th>Completion</th><th className="text-right">Acceptance</th><th className="text-right">Plants</th><th>Split</th></tr></thead>
          <tbody>{res.alternatives.map((a: any) => <tr key={a.key} className={a.chosen ? 'bg-accent/10' : ''}>
            <td className="font-medium">{a.label}{a.chosen && <span className="ml-2"><Badge tone="navy">chosen</Badge></span>}{a.kind === 'baseline' && <span className="ml-2"><Badge>baseline</Badge></span>}</td>
            {a.feasible && a.metrics ? <>
              <td className="text-right">{inr(a.metrics.total_cost)}</td>
              <td className={`text-right ${a.metrics.total_cost - chosen.metrics.total_cost > 1 ? 'text-bad' : a.metrics.total_cost - chosen.metrics.total_cost < -1 ? 'text-good' : 'text-muted'}`}>{a.chosen || Math.abs(a.metrics.total_cost - chosen.metrics.total_cost) < 1 ? '–' : `${a.metrics.total_cost - chosen.metrics.total_cost >= 0 ? '+' : '−'}${inr(Math.abs(a.metrics.total_cost - chosen.metrics.total_cost))}`}</td>
              <td>{a.metrics.completion}<div className="text-xs text-muted">{a.metrics.working_days} days</div></td><td className="text-right">{a.metrics.expected_acceptance != null ? pct(a.metrics.expected_acceptance, 2) : 'n/a'}</td><td className="text-right">{a.metrics.plants_used}</td>
              <td className="text-xs text-muted">{Object.entries(a.allocation || {}).map(([k, v]: any) => `${shortPlant(k)} ${fmt(v)}`).join(' · ')}</td></> :
              <td colSpan={6} className="text-muted text-sm">Not feasible. {a.note}</td>}</tr>)}</tbody></table></div>
          </Card>
      </>}

      {res.notices?.length > 0 && <div role="note" className="border border-warn/30 rounded-xl p-4 text-sm text-warn space-y-1">{res.notices.map((n: string) => <p key={n}>{n}</p>)}</div>}
      {res.status === 'feasible' && <p role="status" className="text-sm text-warn">{res.message}</p>}
      {(res.status === 'infeasible' || res.status === 'not_solved') && <div className="rounded-3xl border border-bad/35 bg-bad/10 p-6" role="alert">
        <div className="font-display text-3xl text-ink mb-2">{res.status === 'not_solved' ? 'The plan could not be calculated' : 'This order cannot be met as specified'}</div>
        <p className="text-sm text-soft max-w-3xl">{res.message}</p>
        {res.earliest_completion && onUseDate && <div className="mt-4"><Btn onClick={() => onUseDate(res.earliest_completion)}>Set deadline to {res.earliest_completion} and re-run</Btn></div>}
        {res.constraints.length > 0 && <ul className="mt-4 text-sm text-soft space-y-1">{res.constraints.map((c: string) => <li key={c}>• {c}</li>)}</ul>}</div>}
      {res.status === 'no_production_needed' && <div className="rounded-3xl glass p-6"><div className="font-display text-3xl">No production needed</div><p className="text-sm text-muted mt-1">{res.message}</p></div>}

      {res.excluded.length > 0 && <Card title={`Not considered (${res.excluded.length})`}><ul className="space-y-2 text-sm">{res.excluded.map((e: any) => <li key={e.plant_id} className="flex gap-2">
        <Badge tone={e.stage === 'eligibility' ? 'slate' : 'amber'}>{e.stage === 'eligibility' ? 'not eligible' : e.stage === 'data' ? 'missing data' : 'not feasible'}</Badge><div className="text-soft"><span className="text-ink font-medium">{e.plant}</span> — {e.reasons.join(' ')}</div></li>)}</ul></Card>}
      <details className="text-xs text-muted"><summary className="cursor-pointer text-accent">Method, Assumptions and Limits</summary>
        <ul className="list-disc ml-5 mt-2 space-y-1">{res.assumptions.map((a: string) => <li key={a}>{a}</li>)}</ul><p className="mt-2">{res.disclaimer}</p></details>
    </div>)
}

function NewRun() {
  const { datasetId } = useApp()
  const prods = useFetch<any[]>('/api/master/products')
  const cfg = useFetch<any>('/api/optimizations/config')
  const [f, setF] = useState({ product_id: '', quantity: '', inventory: '', start_date: addDays(null, 0), deadline: addDays(null, 75), min_acc: '', min_batch: '', objective: 'cost' })
  const [errs, setErrs] = useState<Errs>({})
  const [sumErrs, setSumErrs] = useState<Errs>({})  // shown only after a submit attempt, so blur-validation can't shift the layout mid-click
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
    if (v.inventory && Number(v.inventory) < 0) e.inventory = 'Inventory cannot be negative.'
    if (!v.start_date) e.start_date = 'Choose a start date.'
    if (v.deadline && v.start_date && v.deadline < v.start_date) e.deadline = 'The deadline must be on or after the start date.'
    if (v.min_acc && !(Number(v.min_acc) > 0 && Number(v.min_acc) <= 100)) e.min_acc = 'Enter a percentage between 0 and 100.'
    if (v.min_batch && Number(v.min_batch) < 0) e.min_batch = 'Minimum batch cannot be negative.'
    return e
  }
  const blur = (k: string) => { const e = check(); setErrs(p => ({ ...p, [k]: e[k] || '' })) }
  const run = async (over: Partial<typeof f> = {}) => {
    const v = { ...f, ...over }; const e = check(v); setErrs(e); setSumErrs(e); setSrv('')
    if (Object.keys(e).length) { setTimeout(() => summary.current?.focus(), 0); return }
    setBusy(true)
    try {
      const at = datasetId, r = await api('/api/optimizations', { body: { dataset_id: datasetId, product_id: Number(v.product_id), quantity: Number(v.quantity), inventory_on_hand: Number(v.inventory || 0), start_date: v.start_date,
        deadline: v.deadline || null, min_acceptance_pct: v.min_acc ? Number(v.min_acc) : null, min_batch_units: v.min_batch ? Number(v.min_batch) : null, objective: v.objective } })
      if (at === live.current) setRes(r)
    } catch (x: any) { setSrv(x.message); setRes(null) } finally { setBusy(false) }
  }
  const submit = (ev: FormEvent) => { ev.preventDefault(); run() }
  const errList = Object.entries(sumErrs).filter(([, v]) => v)
  const d = (k: string, help = false) => errs[k] ? `${k}-err` : help ? `${k}-help` : undefined
  const onProduct = (id: string) => { const p = prods.data?.find(x => String(x.id) === id); set({ product_id: id, min_acc: p?.min_acceptance_pct != null ? String(p.min_acceptance_pct) : '' }) }

  return (
    <div className="space-y-5">
      <form onSubmit={submit} noValidate className="glass rounded-3xl p-5 md:p-6" aria-label="Production order">
        {errList.length > 0 && <div ref={summary} tabIndex={-1} role="alert" className="bg-bad/10 border border-bad/30 rounded-xl p-3 text-sm text-bad mb-4">
          <div className="font-medium">Fix {errList.length} problem{errList.length > 1 ? 's' : ''} to continue</div>
          <ul className="list-disc ml-4">{errList.map(([k, v]) => <li key={k}><a href={`#${k}`} className="underline" onClick={e => { e.preventDefault(); document.getElementById(k)?.focus() }}>{v}</a></li>)}</ul></div>}
        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <Field id="product_id" label="Product" error={errs.product_id}>
            <Select id="product_id" className="w-full" value={f.product_id} aria-invalid={!!errs.product_id} aria-describedby={d('product_id')} onBlur={() => blur('product_id')} onChange={e => onProduct(e.target.value)}>
              <option value="">Select a product…</option>{prods.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
          <Field id="quantity" label="Units to produce" error={errs.quantity} help="e.g. 1800000">
            <Input id="quantity" className="w-full" type="number" min={1} value={f.quantity} aria-invalid={!!errs.quantity} aria-describedby={d('quantity', true)} onBlur={() => blur('quantity')} onChange={e => set({ quantity: e.target.value })} /></Field>
          <Field id="inventory" label="Finished stock on hand" error={errs.inventory} help="Optional. Reduces what must be made.">
            <Input id="inventory" className="w-full" type="number" min={0} value={f.inventory} aria-describedby={d('inventory', true)} onChange={e => set({ inventory: e.target.value })} /></Field>
          <Field id="min_batch" label="Minimum batch per plant" error={errs.min_batch} help="Optional. A plant makes none or at least this.">
            <Input id="min_batch" className="w-full" type="number" min={0} value={f.min_batch} aria-describedby={d('min_batch', true)} onChange={e => set({ min_batch: e.target.value })} /></Field>
          <Field id="start_date" label="Start date" error={errs.start_date}><Input id="start_date" className="w-full" type="date" value={f.start_date} onChange={e => set({ start_date: e.target.value })} /></Field>
          <Field id="deadline" label="Deadline" error={errs.deadline} help="Clear it to use a 90-day horizon."><Input id="deadline" className="w-full" type="date" value={f.deadline} aria-invalid={!!errs.deadline} aria-describedby={d('deadline', true)} onBlur={() => blur('deadline')} onChange={e => set({ deadline: e.target.value })} /></Field>
          <Field id="min_acc" label="Minimum quality acceptance (%)" error={errs.min_acc} help="Plants below this are excluded.">
            <Input id="min_acc" className="w-full" type="number" step="0.1" value={f.min_acc} aria-invalid={!!errs.min_acc} aria-describedby={d('min_acc', true)} onBlur={() => blur('min_acc')} onChange={e => set({ min_acc: e.target.value })} /></Field>
          <div className="flex items-end"><Btn type="submit" disabled={busy}>{busy ? 'Optimising…' : 'Optimise allocation'}</Btn></div>
        </div>
        <fieldset className="mt-5"><legend className="text-xs text-muted mb-2">Objective</legend>
          <div className="flex flex-wrap gap-2">{Object.entries(cfg.data?.objectives || {}).map(([k, label]: any) => (
            <label key={k} className={`cursor-pointer rounded-2xl border px-4 py-2.5 transition-colors duration-150 ${f.objective === k ? 'border-accent bg-accent/10' : 'border-line hover:border-accent/40'}`}>
              <input type="radio" name="obj" className="sr-only" checked={f.objective === k} onChange={() => set({ objective: k })} />
              <div className="text-sm text-ink font-medium">{label.split(' (')[0]}</div><div className="text-xs text-muted">{OBJ_HINT[k]}</div></label>))}</div></fieldset>
      </form>
      {srv && <ErrorBox message={srv} />}
      {busy ? <Spinner label="Solving the allocation…" /> : res ? <Results res={res} onUseDate={dt => { set({ deadline: dt }); run({ deadline: dt }) }} /> :
        <Empty title="Split an order across plants" hint="The optimiser decides how many units each plant makes, within capacity, approval, quality and deadline limits, and shows how the answer compares with the alternatives." />}
    </div>)
}

function History() {
  const h = useFetch<any[]>('/api/optimizations')
  const [open, setOpen] = useState<any>(null)
  const [err, setErr] = useState('')
  if (h.error) return <ErrorBox message={h.error} />
  if (!h.data) return <Spinner />
  return !h.data.length ? <Empty title="No optimisations yet" hint="Every run is saved here for audit." /> : (
    <div className="space-y-5"><Card><table className="w-full"><thead><tr><th>#</th><th>When</th><th>Product</th><th className="text-right">Quantity</th><th>Objective</th><th>Result</th><th className="text-right">Est. Cost</th><th>Allocation</th><th>Data</th><th></th></tr></thead>
      <tbody>{h.data.map(r => <tr key={r.id}><td>{r.id}</td><td>{r.created_at.slice(0, 16).replace('T', ' ')}</td><td>{r.product}</td><td className="text-right">{fmt(r.quantity)}</td><td>{r.objective}</td>
        <td><Badge tone={r.status === 'optimal' ? 'green' : r.status === 'infeasible' ? 'red' : 'slate'}>{r.status.replace('_', ' ')}</Badge></td><td className="text-right">{r.total_cost != null ? inr(r.total_cost) : '–'}</td><td className="text-xs text-muted">{r.plants.join(' · ')}</td>
        <td><Badge tone={r.data_type === 'simulated' ? 'slate' : 'green'}>{r.data_type}</Badge></td><td><Btn kind="ghost" onClick={() => api(`/api/optimizations/${r.id}`).then(setOpen).catch(e => setErr(e.message))}>Open</Btn></td></tr>)}</tbody></table></Card>
      {err && <ErrorBox message={err} />}{open && <Results key={open.id} res={open} />}</div>)
}

export default function Optimization() {
  const [tab, setTab] = useState('Optimise')
  return (
    <div>
      <div className="mb-5"><PageTitle className="" extra="Split an order between plants, and see what happens if a plant stops. A mixed-integer optimiser (Google OR-Tools) respects plant approval, free capacity, quality and the deadline, then explains the plan against the alternatives. It counts units produced, before rejects, and leaves out transport; for a customer delivery use Orders." /></div>
      <Tabs tabs={['Optimise', 'What-if: plant outage', 'History']} value={tab} onChange={setTab} />
      {tab === 'Optimise' ? <NewRun /> : tab === 'History' ? <History /> : <WhatIf />}
    </div>)
}
