import { FormEvent, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Empty, ErrorBox, Field, Input, Select, Spinner } from '../components/ui'
import { Flow, Lines, active } from '../components/automation'
import { api, usePoll, when } from '../lib'
import { RunButton, runPath, useStart } from '../components/runs'
import { RunTable, Switch, scheduleText } from './Automations'

function Settings({ a, done }: { a: any; done: () => void }) {
  const [s, setS] = useState<any>(a.schedule || {}), [c, setC] = useState<any>(a.config), [ev, setEv] = useState(a.on_events), [msg, setMsg] = useState(''), [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  useEffect(() => { setS(a.schedule || {}); setC(a.config); setEv(a.on_events) }, [a.key])
  const save = async (e: FormEvent) => { e.preventDefault(); setBusy(true); setErr(''); setMsg(''); try { await api(`/api/automations/${a.key}`, { method: 'PUT', body: { on_events: ev, config: c, ...(a.can_schedule ? { schedule: s } : {}) } }); setMsg('Saved.'); done() } catch (x: any) { setErr(x.message) } finally { setBusy(false) } }
  return <form onSubmit={save} className="space-y-4">
    {a.can_schedule && <div className="flex flex-wrap gap-3"><Field id="freq" label="Run by itself"><Select id="freq" value={s.frequency} onChange={e => setS({ ...s, frequency: e.target.value })}><option value="off">Not on a schedule</option><option value="daily">Every day</option><option value="weekly">Every week</option><option value="monthly">Every month</option></Select></Field>
      {s.frequency === 'weekly' && <Field id="wd" label="On"><Select id="wd" value={s.weekday} onChange={e => setS({ ...s, weekday: Number(e.target.value) })}>{['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].map((d, i) => <option key={d} value={i}>{d}</option>)}</Select></Field>}
      {s.frequency === 'monthly' && <Field id="dm" label="On day"><Input id="dm" type="number" min={1} max={28} className="w-20" value={s.day} onChange={e => setS({ ...s, day: Number(e.target.value) })} /></Field>}
      {s.frequency !== 'off' && <Field id="tm" label="At"><Input id="tm" type="time" required value={s.time} onChange={e => setS({ ...s, time: e.target.value })} /></Field>}</div>}
    <label className="flex items-center gap-2 text-sm text-soft"><input type="checkbox" checked={ev} onChange={e => setEv(e.target.checked)} />Also run when: {a.events.join(', ').toLowerCase()}</label>
    {a.options.map((o: any) => o.kind === 'flag' ? <div key={o.key}><label className="flex items-center gap-2 text-sm text-soft"><input type="checkbox" checked={c[o.key]} onChange={e => setC({ ...c, [o.key]: e.target.checked })} />{o.label}</label><p className="text-[11px] text-dim mt-1">{o.help}</p></div>
      : <Field key={o.key} id={o.key} label={o.label} help={o.help}>{o.kind === 'choice' ? <Select id={o.key} value={String(c[o.key])} onChange={e => setC({ ...c, [o.key]: o.choices.find((x: any) => String(x.value) === e.target.value).value })}>{o.choices.map((x: any) => <option key={x.value} value={String(x.value)}>{x.label}</option>)}</Select>
        : <Input id={o.key} type="number" min={o.lo} max={o.hi} step="any" required value={c[o.key]} onChange={e => setC({ ...c, [o.key]: e.target.value === '' ? '' : Number(e.target.value) })} />}</Field>)}
    {err && <ErrorBox message={err} />}<div className="flex items-center gap-3"><Btn type="submit" kind="ghost" disabled={busy}>Save settings</Btn><span role="status" className="text-sm text-good">{msg}</span></div></form>
}

const IN: Record<string, [string, any]> = { received: ['Waiting to start', 'slate'], processing: ['Being planned', 'navy'], recommended: ['Waiting for approval', 'amber'], needs_information: ['Needs information', 'red'], cannot_fulfil: ['Not possible by that date', 'red'], failed: ['Failed', 'red'], needs_analysis: ['Being analysed', 'navy'], approved: ['Approved', 'green'], rejected: ['Rejected', 'slate'], completed: ['Completed', 'green'], cancelled: ['Cancelled', 'slate'] }
const BLANK = { product: '', destination: '', quantity: '', due_date: '', priority: 'normal', reference: '', customer: '' }

function OrderForm({ start, id, done }: { start?: any; id?: number; done: () => void }) {
  const { datasetId, products } = useApp()
  const [f, setF] = useState<any>({ ...BLANK, ...Object.fromEntries(Object.entries(start || {}).filter(([, v]) => v != null)) }), [err, setErr] = useState(''), [msg, setMsg] = useState(''), [busy, setBusy] = useState(false), [wait, setWait] = useState<{ inbox: number; was: number | null } | null>(null), nav = useNavigate()
  useEffect(() => { if (!wait) return          // the order starts its own run; open that run as soon as the server has made it
    let n = 0; const t = setInterval(async () => { n++; try { const o = (await api<any[]>(`/api/order-inbox?dataset_id=${datasetId}`)).find(x => x.id === wait.inbox); if (o?.run_id && o.run_id !== wait.was) { clearInterval(t); nav(runPath(o.run_id), { state: { started: true } }) } else if (n > 25) { clearInterval(t); setWait(null); setMsg('Received. It is waiting to be planned and is listed below.') } } catch { /* try again */ } }, 700)
    return () => clearInterval(t) }, [wait])
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }), p = id ? `o${id}-` : 'new-'
  const go = async (e: FormEvent) => { e.preventDefault(); setBusy(true); setErr(''); setMsg(''); try { const r = id ? await api(`/api/order-inbox/${id}`, { method: 'PUT', body: f }) : await api('/api/order-inbox', { body: { ...f, reference: f.reference || null, dataset_id: datasetId } }); if (r.already_received) setMsg(`Order ${f.reference} was already received. Nothing was added.`); else { setMsg('Received. Opening the run…'); if (!id) setF(BLANK); setWait({ inbox: r.id, was: id ? r.run_id : null }) } done() } catch (x: any) { setErr(x.message) } finally { setBusy(false) } }
  return <form onSubmit={go} className="space-y-3"><datalist id="prods">{products.map((x: any) => <option key={x.id} value={x.name} />)}</datalist>
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <Field id={p + 'p'} label="Product"><Input id={p + 'p'} list="prods" className="w-full" value={f.product} onChange={set('product')} /></Field><Field id={p + 'd'} label="Delivery city"><Input id={p + 'd'} className="w-full" value={f.destination} onChange={set('destination')} /></Field>
      <Field id={p + 'q'} label="Units"><Input id={p + 'q'} inputMode="numeric" className="w-full" value={f.quantity} onChange={set('quantity')} /></Field><Field id={p + 't'} label="Deliver by"><Input id={p + 't'} type="date" className="w-full" value={f.due_date} onChange={set('due_date')} /></Field>
      {!id && <><Field id="new-r" label="Order number (optional)"><Input id="new-r" className="w-full" value={f.reference} onChange={set('reference')} /></Field><Field id="new-c" label="Customer (optional)"><Input id="new-c" className="w-full" value={f.customer} onChange={set('customer')} /></Field></>}
      <Field id={p + 'pr'} label="Priority"><Select id={p + 'pr'} className="w-full" value={f.priority} onChange={set('priority')}><option value="normal">Normal</option><option value="high">High</option><option value="critical">Critical</option></Select></Field></div>
    {id && <label className="flex items-center gap-2 text-sm text-soft"><input type="checkbox" checked={!!f.confirmed_not_duplicate} onChange={set('confirmed_not_duplicate')} />This is a separate order, not a repeat</label>}
    {err && <ErrorBox message={err} />}<div className="flex items-center gap-3"><Btn type="submit" disabled={busy}>{id ? 'Send again' : 'Submit order'}</Btn><span role="status" className="text-sm text-soft">{msg}</span></div></form>
}

function Inbox() {
  const { datasetId } = useApp()
  const { data: d, error, reload } = usePoll<any[]>(datasetId ? `/api/order-inbox?dataset_id=${datasetId}` : null, x => x?.some(o => ['received', 'processing'].includes(o.status)) ? 1500 : 20000)
  const [msg, setMsg] = useState(''), [err, setErr] = useState('')
  const file = async (e: any) => { const f = e.target.files?.[0]; if (!f) return; setErr(''); setMsg(''); const b = new FormData(); b.append('file', f); try { const r = await api(`/api/order-inbox/upload?dataset_id=${datasetId}`, { form: b }); setMsg(`${r.received} ${r.received === 1 ? 'order' : 'orders'} received${r.already_received ? `, ${r.already_received} already known` : ''}.`); reload() } catch (x: any) { setErr(x.message) } finally { e.target.value = '' } }
  return <><Card title="Add an order"><OrderForm done={reload} />
    <div className="mt-5 pt-4 border-t border-line flex items-center gap-3 flex-wrap text-sm text-soft"><label className="text-sm px-4 py-2 rounded-full font-medium bg-card2 border border-line hover:border-accent/50 cursor-pointer">Upload a file of orders<input type="file" accept=".csv,.xlsx,.xls" className="sr-only" onChange={file} /></label><span>CSV or Excel with product, city, quantity and due date. Up to 200 orders.</span><span role="status" className="text-good">{msg}</span></div>{err && <div className="mt-3"><ErrorBox message={err} /></div>}</Card>
    <Card title="Incoming orders">{error ? <ErrorBox message={error} /> : !d ? <Spinner /> : !d.length ? <Empty title="No orders have arrived" hint="Add one above, or upload a file." /> : <ul className="divide-y divide-line">{d.map(o => <li key={o.id} className="py-3">
      <div className="flex items-start gap-3 flex-wrap"><div className="flex-1 min-w-[14rem]"><p className="text-sm text-ink">{o.headline || `${o.raw.quantity ?? '?'} ${o.raw.product || 'unknown product'} to ${o.raw.destination || 'unknown city'}`}</p><p className="text-xs text-muted mt-0.5">{[o.reference && `Order ${o.reference}`, o.raw.customer, when(o.created_at)].filter(Boolean).join(' · ')}</p></div><Badge tone={IN[o.status][1]}>{IN[o.status][0]}</Badge>
        {o.status === 'recommended' ? <Link className="text-sm text-accent underline" to="/approvals">Review</Link> : o.run_id && <Link className="text-sm text-accent underline" to={`/automations/runs/${o.run_id}`}>Details</Link>}</div>
      {['needs_information', 'cannot_fulfil', 'failed'].includes(o.status) && <details className="mt-2" open={o.status === 'needs_information' && o.id === d[0].id}><summary className="cursor-pointer text-sm text-soft underline">Correct this order</summary><ul className="my-2 text-sm text-warn space-y-1">{o.issues.map((x: string) => <li key={x}>{x}</li>)}</ul><OrderForm key={o.run_id} id={o.id} start={o.raw} done={reload} /></details>}
    </li>)}</ul>}</Card></>
}

export default function AutomationDetail() {
  const { key } = useParams(), { dataset } = useApp(), s = useStart()
  const { data: a, error, reload } = usePoll<any>(`/api/automations/${key}`, x => x?.runs.some((r: any) => active(r.status)) ? 1500 : key === 'order_processing' ? 4000 : 20000)
  const [err, setErr] = useState('')
  if (error) return <ErrorBox message={error} />
  if (!a || a.key !== key) return <Spinner />
  const flip = async () => { setErr(''); try { await api(`/api/automations/${key}`, { method: 'PUT', body: { enabled: !a.enabled } }); reload() } catch (e: any) { setErr(e.message) } }
  return <div className="space-y-5"><div><Link to="/automations" className="text-sm text-muted hover:text-ink">Automations</Link>
    <div className="flex items-center gap-4 flex-wrap mt-1"><h1 className="font-display text-[2.4rem] leading-tight text-ink">{a.name}</h1><span className="flex items-center gap-2 text-sm text-soft"><Switch on={a.enabled} label={`${a.name}: ${a.enabled ? 'on' : 'off'}`} onChange={flip} />{a.enabled ? 'On' : 'Paused'}</span>{a.manual && <span className="ml-auto"><RunButton k={a.key} s={s} label={`Run now on ${dataset?.name || 'this dataset'}`} /></span>}</div>
    <p className="text-sm text-soft mt-2 max-w-3xl">{a.description}</p><p className="text-xs text-muted mt-1">{[scheduleText(a), a.next_run_at && `Next run ${when(a.next_run_at)}`].filter(Boolean).join('. ')}</p></div>
    {(err || s.err) && <ErrorBox message={err || s.err} />}
    {a.key === 'order_processing' && <Inbox />}
    <div className="grid gap-5 xl:grid-cols-[1fr_24rem]"><Card title="How it works"><p className="text-xs text-muted mb-4">Steps on the same row can run at the same time.</p><Flow steps={a.steps} /></Card>
      <div className="space-y-5"><Card title="Settings"><Settings a={a} done={reload} /></Card>
        <Card title="Good to know"><div className="space-y-4"><Lines title="What you still approve" items={[a.approval]} /><Lines title="Uses" items={[a.reads.join(', ')]} /><Lines title="Gives you" items={[a.produces.join(', ')]} /><Lines title="If something goes wrong" items={[a.on_failure]} /></div></Card></div></div>
    <Card title="History">{a.runs.length ? <RunTable runs={a.runs} /> : <Empty title="It has not run yet" />}</Card></div>
}
