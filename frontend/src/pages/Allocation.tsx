import { FormEvent, useEffect, useRef, useState } from 'react'
import { CalendarClock, Download, Factory, Truck, Wallet } from 'lucide-react'
import { useApp } from '../ctx'
import { Feasible, Limits, PlanDetail } from '../components/plan'
import { Changes, Checks, DataAge, Duplicate, Effect } from '../components/decision'
import { Badge, Btn, Card, Empty, ErrorBox, Field, Input, Select, Spinner, Tabs } from '../components/ui'
import { addDays, api, day, download, fmt, inr, pct, shortPlant, useFetch } from '../lib'

const LINES = [['manufacturing', 'Manufacturing', '#8b6cff'], ['quality_loss', 'Cost of rejects', '#e5527a'], ['freight', 'Freight', '#ff6a1a'], ['handling', 'Loading and unloading', '#f5b342'], ['setup', 'Set-up', '#6b6b78'], ['changeover', 'Changing over', '#4dc3ff'], ['overtime', 'Overtime', '#1fa463']] as const
const TONE: Record<string, 'green' | 'amber' | 'red' | 'slate'> = { approved: 'green', proposed: 'amber', rejected: 'red', cancelled: 'slate', completed: 'green' }

const Big = ({ icon: I, label, value, sub, tone = '' }: any) => <div className="flex gap-3"><span className="mt-1 h-9 w-9 rounded-full bg-white/10 grid place-items-center shrink-0"><I size={17} /></span>
  <div><div className="text-xs text-muted">{label}</div><div className={`font-display text-[1.7rem] leading-tight ${tone}`}>{value}</div>{sub && <div className="text-xs text-muted">{sub}</div>}</div></div>

/** Landed cost per plant on one shared scale, so making and transport can be compared by eye. */
function CostBars({ options, chosen }: { options: any[]; chosen: number[] }) {
  const max = Math.max(...options.map(o => o.plan?.landed ?? 0))
  return <div className="space-y-3">
    {options.map(o => <div key={o.plant_id} className="grid grid-cols-[7.5rem_1fr_6.5rem] gap-3 items-center text-sm">
      <span className={chosen.includes(o.plant_id) ? 'text-ink font-medium' : 'text-soft'}>{shortPlant(o.plant)}</span>
      {o.plan ? <><div className="flex h-6 gap-px" role="img" aria-label={`${o.plant}: ` + LINES.map(([k, l]) => `${l} ${inr(o.plan[k])}`).join(', ')}>
        {LINES.map(([k, l, c]) => o.plan[k] > 0 && <div key={k} title={`${l}: ${inr(o.plan[k])}`} className="first:rounded-l-md last:rounded-r-md transition-[width] duration-500" style={{ width: `${o.plan[k] / max * 100}%`, background: c, opacity: chosen.includes(o.plant_id) ? 1 : 0.55 }} />)}</div>
        <span className="text-right">{inr(o.plan.landed)}</span></> : <span className="col-span-2 text-xs text-muted">Can supply up to {fmt(o.available_units)} good units in time, so not the whole order</span>}
    </div>)}
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted pt-1">{LINES.map(([k, l, c]) => <span key={k} className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-sm inline-block" style={{ background: c }} />{l}</span>)}</div>
  </div>
}

export function AllocationResult({ r, children }: { r: any; children?: React.ReactNode }) {
  const p = r.plan
  return (
    <div className="space-y-5" aria-live="polite">
      {!p ? <section role="alert" className="rounded-3xl border border-bad/40 bg-bad/10 p-6"><h2 className="font-display text-[1.8rem] leading-snug">{r.status === 'not_solved' ? 'The plan could not be calculated' : 'This order cannot be delivered as asked'}</h2><p className="text-sm text-soft mt-2">{r.message}</p>
        {r.earliest_full_delivery && <p className="text-sm text-soft mt-1">The full quantity could arrive by <b>{day(r.earliest_full_delivery)}</b>.</p>}{children}</section> :
        <section className="rounded-3xl glass p-6 md:p-7">
          <div className="text-xs text-muted">Recommended</div>
          <h2 className="font-display text-[2.2rem] leading-tight">{p.rows.map((x: any) => p.rows.length > 1 ? `${shortPlant(x.plant)} ${fmt(x.units)}` : x.plant).join(' + ')}</h2>
          <div className="grid sm:grid-cols-2 xl:grid-cols-4 gap-5 mt-5">
            <Big icon={Wallet} label="Total delivered cost" value={inr(p.landed)} sub={`₹${p.landed_per_unit.toFixed(2)} per good unit`} />
            <Big icon={Truck} label="Transport share" value={pct(p.logistics / p.landed)} sub={`${inr(p.logistics)} freight and handling`} />
            <Big icon={CalendarClock} label="Delivered by" value={day(p.delivery_date)} sub={r.request.due_date ? `requested ${day(r.request.due_date)}` : 'no date requested'} />
            <Big icon={Factory} label="Contribution" value={p.contribution != null ? inr(p.contribution) : 'Not available'} sub={p.contribution != null ? `${pct(p.contribution_pct)} of revenue, before overheads` : 'no selling price on file'} tone={p.contribution < 0 ? 'text-bad' : ''} />
          </div>
          <Feasible f={r.feasibility} className="mt-5" /><DataAge f={r.freshness} className="mt-4" />{r.status === 'feasible' && <p className="text-sm text-warn mt-2">{r.solver.text}</p>}
          <ul className="mt-4 space-y-1.5 text-sm text-soft max-w-4xl">{r.reasons.map((x: string) => <li key={x}>{x}</li>)}</ul>{children}
        </section>}

      {r.checks && <Card title="What was checked, and what was not"><Checks items={r.checks} />{r.plan && <p className="text-xs text-muted mt-4">{r.solver?.text}</p>}</Card>}

      {p && <PlanDetail rows={p.rows} />}<Limits options={r.options} />
      {r.workforce && <Card title="Labour in this order">{r.workforce.known ? <><p className="text-sm text-soft"><span className="font-display text-2xl text-ink">{inr(r.workforce.labour)}</span> of the making cost is labour, {pct(r.workforce.share, 0)}. {r.workforce.text}</p><ul className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm text-muted">{r.workforce.plants.map((x: any) => <li key={x.plant_id}>{shortPlant(x.plant)}: ₹{x.per_unit.toFixed(2)} a good unit</li>)}</ul></> : <p className="text-sm text-muted">{r.workforce.text}</p>}</Card>}
      {r.emissions && <Card title="CO₂ of this order">{r.emissions.known ? <><p className="text-sm text-soft"><span className="font-display text-2xl text-ink">{fmt(r.emissions.co2_kg)} kg</span> for making and delivering it. {r.emissions.lower?.text ?? 'No plant that can make it would emit clearly less.'}{r.emissions.mode === 'sustainable' && ' CO₂ counted when this plan was chosen.'}</p><p className="text-xs text-muted mt-2">{r.emissions.boundary}</p></> : <p className="text-sm text-muted">{r.emissions.why}</p>}</Card>}
      {r.options.length > 0 && <Card title="What each plant would cost for the whole order"><CostBars options={r.options} chosen={p ? p.rows.map((x: any) => x.plant_id) : []} /></Card>}
      {p && <Card title="Production and delivery plan"><table className="w-full"><thead><tr><th>Plant</th><th className="text-right">Good units</th><th className="text-right">Trucks</th><th className="text-right">Landed cost</th><th>Ready</th><th>Delivered</th><th className="text-right">Free capacity used</th></tr></thead>
        <tbody>{p.rows.map((x: any) => <tr key={x.plant_id}><td className="font-medium">{x.plant}</td><td className="text-right">{fmt(x.units)}</td><td className="text-right">{fmt(x.trucks)} <span className="text-xs text-muted">({pct(x.truck_fill, 0)} full)</span></td><td className="text-right">{inr(x.landed)}</td><td>{day(x.ready_date)}</td><td>{day(x.delivery_date)} <span className="text-xs text-muted">({x.transit_days} in transit)</span></td><td className="text-right">{pct(x.capacity_share, 0)}</td></tr>)}</tbody></table></Card>}
      <div className="grid xl:grid-cols-2 gap-5">
        {r.comparisons.length > 0 && <Card title="Compared with other choices"><table className="w-full"><thead><tr><th>Choice</th><th className="text-right">Landed cost</th><th className="text-right">Difference</th><th>Delivered</th></tr></thead>
          <tbody>{r.comparisons.map((c: any) => <tr key={c.key}><td>{c.label}</td>{c.feasible ? <><td className="text-right">{inr(c.landed)}</td><td className="text-right">{c.same_as_plan ? <span className="text-muted">same plan</span> : `${c.difference > 0 ? '+' : ''}${inr(c.difference)}`}</td><td>{day(c.delivery_date)}</td></> : <td colSpan={3} className="text-muted">Not possible in time</td>}</tr>)}</tbody></table></Card>}
        <Card title="Risks and confidence">
          {r.risks.length ? <ul className="space-y-1.5 text-sm text-soft list-disc ml-4">{r.risks.map((x: string) => <li key={x}>{x}</li>)}</ul> : p && <p className="text-sm text-soft">No specific risk stands out in the data.</p>}
          {r.confidence && <div className="mt-4 text-sm"><Badge tone={r.confidence.level === 'high' ? 'green' : r.confidence.level === 'medium' ? 'amber' : 'red'}>{r.confidence.level} confidence</Badge><ul className="mt-2 text-xs text-muted space-y-1">{r.confidence.issues.map((x: string) => <li key={x}>{x}</li>)}</ul></div>}
        </Card>
      </div>
      {r.excluded.length > 0 && <Card title="Plants not considered"><ul className="space-y-1.5 text-sm">{r.excluded.map((e: any) => <li key={e.plant_id}><b className="font-medium">{e.plant}:</b> <span className="text-soft">{e.reasons.join(' ')}</span></li>)}</ul></Card>}
      <details className="text-xs text-muted"><summary className="cursor-pointer text-accent">Assumptions behind these numbers</summary><ul className="list-disc ml-5 mt-2 space-y-1">{r.assumptions.map((a: string) => <li key={a}>{a}</li>)}</ul></details>
    </div>)
}

function NewOrder({ onSaved }: { onSaved: () => void }) {
  const { datasetId, products } = useApp()
  const opt = useFetch<any>(datasetId ? `/api/allocation/options?dataset_id=${datasetId}` : null)
  const [f, setF] = useState({ product_id: '', quantity: '', destination_id: '', start_date: addDays(null, 1), due_date: addDays(null, 45), priority: 'normal', objective: 'landed', min_batch_units: '', allow_overtime: false })
  const [errs, setErrs] = useState<Record<string, string>>({})
  const [res, setRes] = useState<any>(null); const [sent, setSent] = useState<any>(null)
  const [busy, setBusy] = useState(false); const [err, setErr] = useState(''); const [saved, setSaved] = useState<number | null>(null), [twin, setTwin] = useState<any>(null), [ref, setRef] = useState('')
  const live = useRef(0)
  useEffect(() => { live.current++; setRes(null); setErr(''); setBusy(false) }, [datasetId])
  const set = (p: Partial<typeof f>) => setF(s => ({ ...s, ...p }))
  const run = async (ev?: FormEvent, over: Partial<typeof f> = {}) => {
    ev?.preventDefault(); const v = { ...f, ...over }, e: Record<string, string> = {}
    if (!v.product_id) e.product_id = 'Choose a product.'
    if (!(Number(v.quantity) > 0) || !Number.isInteger(Number(v.quantity))) e.quantity = 'Enter a whole number above zero.'
    if (!v.destination_id) e.destination_id = 'Choose where it is going.'
    if (!v.start_date) e.start_date = 'Choose a start date.'
    if (v.due_date && v.due_date < v.start_date) e.due_date = 'Must be on or after the start date.'
    setErrs(e); setErr(''); setSaved(null); setTwin(null)
    const first = Object.keys(e)[0]; if (first) { document.getElementById('al-' + first)?.focus(); return }
    const body = { dataset_id: datasetId, product_id: Number(v.product_id), destination_id: Number(v.destination_id), quantity: Number(v.quantity), start_date: v.start_date, due_date: v.due_date || null, priority: v.priority, objective: v.objective, min_batch_units: v.min_batch_units ? Number(v.min_batch_units) : null, allow_overtime: v.allow_overtime }
    const id = ++live.current; setBusy(true)
    try { const r = await api('/api/allocation/evaluate', { body }); if (id === live.current) { setRes(r); setSent(body) } } catch (x: any) { if (id === live.current) { setErr(x.message); setRes(null) } } finally { if (id === live.current) setBusy(false) }
  }
  const save = async (separate = false) => { setBusy(true); try { setErr(''); const o = await api('/api/orders', { body: { ...sent, separate, note: separate ? ref.trim() : null } }); setSaved(o.id); setTwin(null); onSaved() } catch (x: any) { if (x.code === 'duplicate_proposal') setTwin(x.details); else setErr(x.message) } finally { setBusy(false) } }
  const example = () => { const p = products.find(x => /cinthol/i.test(x.name)) ?? products[0], d = opt.data?.destinations.find((x: any) => x.name === 'Delhi') ?? opt.data?.destinations[0]; if (p && d) { const v = { product_id: String(p.id), destination_id: String(d.id), quantity: '50000' }; set(v); run(undefined, v) } }
  const a = (k: string) => ({ id: 'al-' + k, 'aria-invalid': !!errs[k], 'aria-describedby': errs[k] ? `al-${k}-err` : undefined, className: 'w-full' })
  if (opt.error) return <ErrorBox message={opt.error} />
  return (
    <div className="space-y-5">
      <form onSubmit={run} noValidate className="glass rounded-3xl p-5 md:p-6">
        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <Field id="al-product_id" label="Product" error={errs.product_id}><Select {...a('product_id')} value={f.product_id} onChange={e => set({ product_id: e.target.value })}><option value="">Select…</option>{products.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
          <Field id="al-quantity" label="Good units to deliver" error={errs.quantity}><Input {...a('quantity')} type="number" min={1} value={f.quantity} onChange={e => set({ quantity: e.target.value })} /></Field>
          <Field id="al-destination_id" label="Deliver to" error={errs.destination_id}><Select {...a('destination_id')} value={f.destination_id} onChange={e => set({ destination_id: e.target.value })}><option value="">Select…</option>{opt.data?.destinations.map((d: any) => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></Field>
          <Field id="al-due_date" label="Delivery date" error={errs.due_date} help="Leave empty to look 90 days ahead."><Input {...a('due_date')} type="date" value={f.due_date} onChange={e => set({ due_date: e.target.value })} /></Field>
          <Field id="al-start_date" label="Production can start" error={errs.start_date}><Input {...a('start_date')} type="date" value={f.start_date} onChange={e => set({ start_date: e.target.value })} /></Field>
          <Field id="al-priority" label="Priority" help={f.priority === 'normal' ? undefined : `Keeps ${opt.data?.priorities[f.priority]} spare days before the date.`}><Select {...a('priority')} value={f.priority} onChange={e => set({ priority: e.target.value })}><option value="normal">Normal</option><option value="high">High</option><option value="critical">Critical</option></Select></Field>
          <Field id="al-objective" label="Choose the plan with"><Select {...a('objective')} value={f.objective} onChange={e => set({ objective: e.target.value })}>{Object.entries(opt.data?.objectives || { landed: 'Lowest total landed cost' }).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</Select></Field>
          <Field id="al-min_batch_units" label="Smallest batch per plant" help="Optional"><Input {...a('min_batch_units')} type="number" min={0} value={f.min_batch_units} onChange={e => set({ min_batch_units: e.target.value })} /></Field>
 </div>
        <label className="flex items-center gap-2 text-sm text-soft mt-4 cursor-pointer w-fit"><input type="checkbox" checked={f.allow_overtime} onChange={e => set({ allow_overtime: e.target.checked })} />Overtime shifts may be used</label>
        <div className="flex flex-wrap gap-2 mt-5"><Btn type="submit" disabled={busy}>{busy ? 'Comparing plants…' : 'Compare plants'}</Btn><Btn kind="ghost" onClick={example} disabled={busy || !opt.data}>Try an example</Btn></div>
      </form>
      {err && <ErrorBox message={err} />}
      {busy ? <Spinner label="Comparing delivered cost within capacity…" /> : res ? <AllocationResult r={res}>
        {res.plan ? <div className="flex flex-wrap items-center gap-3 mt-6">{twin ? <Duplicate found={twin} reference={ref} setReference={setRef} separate={() => save(true)} close={() => setTwin(null)} busy={busy} /> : saved ? <p className="text-sm text-good" role="status">Saved as order {saved}. Approve it under Approvals to reserve the capacity.</p> : <><Btn onClick={() => save()}>Save as a proposal</Btn><span className="text-xs text-muted">Saving does not reserve capacity. Approval does.</span></>}</div> :
          res.earliest_full_delivery && <div className="mt-4"><Btn onClick={() => { set({ due_date: res.earliest_full_delivery }); run(undefined, { due_date: res.earliest_full_delivery }) }}>Use {day(res.earliest_full_delivery)} instead</Btn></div>}
      </AllocationResult> : <Empty title="Where should this order be made?" hint="Every eligible plant is compared on the full cost of delivering the order, not only the cost of making it." />}
    </div>)
}

const DELIVERY: Record<string, 'green' | 'amber' | 'red' | 'slate' | 'navy'> = { overdue: 'red', delayed: 'red', risk: 'amber', soon: 'navy', track: 'green', unknown: 'slate' }
function Saved() {
  const { datasetId } = useApp()
  const l = useFetch<any[]>(datasetId ? `/api/orders?dataset_id=${datasetId}` : null)
  const [open, setOpen] = useState<any>(null); const [err, setErr] = useState(''); const [busy, setBusy] = useState(false), [sure, setSure] = useState(false)
  useEffect(() => { setSure(false) }, [open?.id, open?.status, open?.result?.plan_key])
  useEffect(() => { setOpen(null); setErr('') }, [datasetId])
  const act = async (fn: () => Promise<any>, id: number) => { setBusy(true); setErr(''); try { await fn() } catch (e: any) { setErr(e.message) } try { setOpen(await api(`/api/orders/${id}`)) } catch { /* list still refreshes */ } l.reload(); setBusy(false) }
  if (l.error) return <ErrorBox message={l.error} />
  if (!l.data) return <Spinner />
  if (!l.data.length) return <Empty title="No saved orders" hint="Compare plants for an order, then save the plan." />
  return <div className="space-y-5">
    <Card><table className="w-full"><thead><tr><th>#</th><th>Product</th><th className="text-right">Units</th><th>To</th><th>Due</th><th>Plan</th><th className="text-right">Landed cost</th><th>Status</th><th>Delivery</th><th></th></tr></thead>
      <tbody>{l.data.map(o => <tr key={o.id}><td>{o.id}</td><td>{o.product}</td><td className="text-right">{fmt(o.quantity)}</td><td>{o.destination}</td><td>{day(o.due_date)}</td><td className="text-xs text-muted">{Object.entries(o.split).map(([k, v]: any) => `${shortPlant(k)} ${fmt(v)}`).join(' + ')}</td><td className="text-right">{inr(o.landed)}</td><td><Badge tone={TONE[o.status]}>{o.status}</Badge></td><td className="min-w-[13rem]">{o.delivery && <><Badge tone={DELIVERY[o.delivery.key]}>{o.delivery.label}</Badge><span className="block text-xs text-muted mt-1">{o.delivery.reason}</span></>}</td>
        <td><Btn kind="ghost" onClick={() => { setErr(''); api(`/api/orders/${o.id}`).then(setOpen).catch(e => setErr(e.message)) }}>Open</Btn></td></tr>)}</tbody></table></Card>
    {err && <ErrorBox message={err} />}
    {open && <AllocationResult key={open.id} r={open.result}>{open.status === 'proposed' && <div className="mt-5"><Changes items={open.result.changes} /></div>}{sure && <div className="mt-5 rounded-2xl border border-line bg-black/20 p-4"><Effect title={`order ${open.id}`} plan={Object.entries(open.split).map(([k, v]: any) => `${fmt(v)} units at ${shortPlant(k)}`).join(' and ')} /></div>}<div className="flex flex-wrap gap-2 mt-6">
      {open.status === 'proposed' && <>{sure ? <><Btn disabled={busy} onClick={() => act(() => api(`/api/orders/${open.id}/approve`, { body: { plan_key: open.result.plan_key ?? null } }), open.id)}>Approve plan</Btn><Btn kind="ghost" onClick={() => setSure(false)}>Cancel</Btn></> : <Btn disabled={busy} onClick={() => setSure(true)}>Review approval</Btn>}<Btn kind="danger" disabled={busy} onClick={() => act(() => api(`/api/orders/${open.id}/status`, { body: { status: 'rejected' } }), open.id)}>Reject plan</Btn></>}
      {open.status === 'approved' && <><Btn disabled={busy} onClick={() => act(() => api(`/api/orders/${open.id}/status`, { body: { status: 'completed' } }), open.id)}>Mark completed</Btn><Btn kind="danger" disabled={busy} onClick={() => act(() => api(`/api/orders/${open.id}/status`, { body: { status: 'cancelled' } }), open.id)}>Cancel order</Btn></>}
      <Btn kind="ghost" onClick={() => download(`/api/export/order/${open.id}`).catch(e => setErr(e.message))}><Download size={14} />Excel report</Btn></div></AllocationResult>}
  </div>
}

export default function Allocation() {
  const [tab, setTab] = useState(new URLSearchParams(location.search).get('tab') === 'saved' ? 'Saved orders' : 'New order'); const [n, setN] = useState(0)
  return <div>
    <h1 className="font-display text-[2.6rem] leading-tight text-ink">Orders</h1>
    <p className="text-sm text-muted mt-1 mb-5 max-w-3xl">Find the plant, or the split between plants, that delivers a customer order at the lowest total cost, on time and within capacity.</p>
    <Tabs tabs={['New order', 'Saved orders']} value={tab} onChange={setTab} />
    <div className={tab === 'New order' ? '' : 'hidden'}><NewOrder onSaved={() => setN(n + 1)} /></div>{tab === 'Saved orders' && <Saved key={n} />}
  </div>
}
