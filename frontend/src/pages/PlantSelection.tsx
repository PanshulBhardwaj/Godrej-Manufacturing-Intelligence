import { FormEvent, useEffect, useRef, useState } from 'react'
import { AlertCircle, ChevronDown, ChevronRight, Download, Trophy } from 'lucide-react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Drawer, Empty, ErrorBox, Input, ScoreCell, Select, Spinner, Tabs } from '../components/ui'
import { api, download, fmt, inr, pct, useFetch } from '../lib'

const iso = (d: Date) => d.toISOString().slice(0, 10)
const addDays = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return iso(d) }
const unit = (c: any) => c.unit === '%' ? pct(c.value, 2) : c.unit === 'x' ? `${c.value.toFixed(2)}×` : c.value.toFixed(3)

type Errs = Record<string, string>

function Field({ id, label, help, error, children }: { id: string; label: string; help?: string; error?: string; children: React.ReactNode }) {
  return (
    <div>
      <label htmlFor={id} className="block text-sm font-medium text-soft mb-1">{label}</label>
      {children}
      {error ? <p id={`${id}-err`} className="text-xs text-bad mt-1 flex items-center gap-1"><AlertCircle size={12} />{error}</p>
        : help && <p id={`${id}-help`} className="text-xs text-muted mt-1">{help}</p>}
    </div>)
}

function Breakdown({ r }: { r: any }) {
  const s = r.suitability
  return (
    <div className="space-y-4 text-sm">
      <div className="flex gap-6">
        <div><div className="text-xs text-muted">Suitability</div><div className="font-display text-4xl text-ink">{s.score != null ? s.score.toFixed(1) : '–'}<span className="text-base text-dim"> / 100</span></div></div>
        <div><div className="text-xs text-muted">Rank for this product</div><div className="font-display text-4xl text-ink">{r.rank ?? '–'}</div></div>
        <div><div className="text-xs text-muted">Overall plant rank (Phase 1)</div><div className="font-display text-4xl text-muted">{r.overall_plant_rank ?? '–'}</div></div>
        <div><div className="text-xs text-muted">Coverage</div><div className="text-xl font-semibold">{pct(s.coverage, 0)}</div></div>
      </div>
      <p className="text-soft">Suitability = Σ(weight × criterion score) ÷ Σ(weights of criteria that have data). Every criterion is scored 0–100 from this plant's history of <em>this product</em>. Overall plant performance is a different measure and is shown only for comparison.</p>
      <table className="w-full"><thead><tr><th>Criterion</th><th className="text-right">Value</th><th className="text-right">Score</th><th className="text-right">Weight used</th></tr></thead>
        <tbody>{s.criteria.map((c: any) => <tr key={c.key}><td>{c.label}</td><td className="text-right">{unit(c)}</td><td className="text-right"><ScoreCell v={c.score} /></td><td className="text-right">{(c.effective_weight * 100).toFixed(1)}%</td></tr>)}
          {s.missing.map((c: any) => <tr key={c.key} className="bg-card2"><td className="text-muted">{c.label}</td><td colSpan={3} className="text-xs text-muted">Not scored — the data needed is not available; its weight was redistributed.</td></tr>)}</tbody></table>
      <div className="grid grid-cols-2 gap-3 text-sm">
        {[['History used', `${r.history_records} records over ${r.history_days} days`], ['Product capacity', r.daily_capacity ? fmt(r.daily_capacity) + ' units/day' : '–'], ['Existing commitments (proxy)', r.committed_daily != null ? fmt(r.committed_daily) + ' units/day' : '–'],
          ['Free capacity', r.free_daily_capacity != null ? fmt(r.free_daily_capacity) + ' units/day' : '–'], ['Effective output after downtime', r.effective_daily_output != null ? fmt(r.effective_daily_output) + ' units/day' : '–'], ['Approval status', r.approval_status]].map(([a, b]) =>
          <div key={a} className="border border-line rounded-xl px-3 py-2"><div className="text-xs text-muted">{a}</div><div className="font-medium">{b}</div></div>)}</div>
    </div>)
}

function Results({ res }: { res: any }) {
  const [sel, setSel] = useState<any>(null)
  const [open, setOpen] = useState<number | null>(res.ranking[0]?.plant_id ?? null)
  const [err, setErr] = useState('')
  const rq = res.request, top = res.recommended
  return (
    <div className="space-y-4" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>{res.product.name}</span>·<span>{fmt(rq.quantity)} units</span>·<span>{rq.objective_label}</span>·<span>{rq.deadline ? `deadline ${rq.deadline}` : 'no deadline'}</span>·<span>history {rq.history_from} to {rq.history_to}</span>
        <Badge tone={res.dataset.data_type === 'simulated' ? 'amber' : 'green'}>{res.dataset.data_type === 'simulated' ? 'Simulated data' : 'Actual data'}</Badge>
        {res.id && <span className="ml-auto flex gap-2"><Btn kind="ghost" onClick={() => download(`/api/export/recommendation/${res.id}?format=xlsx`).catch(e => setErr(e.message))}><Download size={14} />Excel</Btn>
          <Btn kind="ghost" onClick={() => download(`/api/export/recommendation/${res.id}?format=csv`).catch(e => setErr(e.message))}><Download size={14} />CSV</Btn></span>}
      </div>
      {err && <ErrorBox message={err} />}
      {top ? (
        <div className="bg-accent/10 border border-accent/30 rounded-xl p-4 flex flex-wrap gap-x-8 gap-y-2 items-center">
          <div className="flex items-center gap-2"><Trophy size={20} className="text-accent" /><div><div className="text-xs text-muted">Recommended plant</div><div className="text-lg font-semibold text-ink">{top.plant}</div></div></div>
          <div><div className="text-xs text-muted">Suitability</div><div className="font-semibold">{top.suitability.score?.toFixed(1)} / 100</div></div>
          <div><div className="text-xs text-muted">Estimated cost</div><div className="font-semibold">{top.est_total_cost != null ? inr(top.est_total_cost) : 'n/a'}{top.est_unit_cost != null && <span className="text-muted font-normal"> (₹{top.est_unit_cost.toFixed(2)}/unit)</span>}</div></div>
          <div><div className="text-xs text-muted">Expected completion</div><div className="font-semibold">{top.expected_completion ?? 'n/a'}{top.working_days_needed ? <span className="text-muted font-normal"> ({top.working_days_needed} working days)</span> : null}</div></div>
        </div>
      ) : <div className="bg-warn/15 border border-warn/30 rounded-xl p-4 text-sm text-warn" role="alert"><div className="font-semibold mb-1">No plant can be recommended</div>{res.message}</div>}

      {res.ranking.length > 0 && <Card title={`Product-specific ranking (${res.ranking.length} feasible plant${res.ranking.length > 1 ? 's' : ''})`}>
        <div className="overflow-x-auto"><table className="w-full">
          <thead><tr><th></th><th>Plant</th><th>Suitability</th><th>Est. cost</th><th>Free capacity / day</th><th>Time and delivery</th><th>Quality</th></tr></thead>
          <tbody>{res.ranking.map((r: any) => <>
            <tr key={r.plant_id} className="hover:bg-card2">
              <td className="w-8"><button aria-label={open === r.plant_id ? 'Hide details' : 'Show details'} aria-expanded={open === r.plant_id} className="p-1 rounded hover:bg-card2 cursor-pointer" onClick={() => setOpen(open === r.plant_id ? null : r.plant_id)}>{open === r.plant_id ? <ChevronDown size={16} /> : <ChevronRight size={16} />}</button></td>
              <td><span className="font-semibold mr-2">{r.rank}</span><span className="font-medium text-accent">{r.plant}</span><div className="text-xs text-muted ml-5">Overall plant rank: {r.overall_plant_rank ?? '–'}</div></td>
              <td><ScoreCell v={r.suitability.score} /></td>
              <td className="whitespace-nowrap">{r.est_total_cost != null ? inr(r.est_total_cost) : <span className="text-dim">n/a</span>}</td><td>{fmt(r.free_daily_capacity)}</td>
              <td>{r.working_days_needed ? `${r.working_days_needed} working days` : '–'}<div>{r.meets_deadline == null ? <span className="text-xs text-dim">no deadline set</span> : r.meets_deadline ? <Badge tone="green">on time · {r.expected_completion}</Badge> : <Badge tone="red">late · {r.expected_completion}</Badge>}</div></td>
              <td>{r.acceptance_rate != null ? pct(r.acceptance_rate, 2) : 'n/a'}</td></tr>
            {open === r.plant_id && <tr key={r.plant_id + 'd'}><td></td><td colSpan={6} className="bg-card2">
              <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 text-sm py-1">
                <div><div className="font-medium text-good mb-1">Advantages</div>{r.advantages.length ? <ul className="list-disc ml-4">{r.advantages.map((a: string) => <li key={a}>{a}</li>)}</ul> : <span className="text-muted">None stand out versus the other plants.</span>}</div>
                <div><div className="font-medium text-bad mb-1">Limitations</div>{r.limitations.length ? <ul className="list-disc ml-4">{r.limitations.map((a: string) => <li key={a}>{a}</li>)}</ul> : <span className="text-muted">None found.</span>}</div>
                <div><div className="font-medium mb-1">Why this rank</div><ul className="list-disc ml-4">{r.reasons.map((a: string) => <li key={a}>{a}</li>)}</ul>
                  <button className="text-accent underline mt-2 cursor-pointer" onClick={() => setSel(r)}>See the full score breakdown</button></div></div></td></tr>}
          </>)}</tbody></table></div>
        <p className="text-xs text-muted mt-3">A plant ranks here on how well it suits this order. It can differ from its overall performance rank.</p>
      </Card>}

      {res.excluded.length > 0 && <Card title={`Not recommended (${res.excluded.length})`}>
        <ul className="space-y-2 text-sm">{res.excluded.map((e: any) => <li key={e.plant_id} className="flex gap-2"><Badge tone={e.stage === 'eligibility' ? 'slate' : 'amber'}>{e.stage === 'eligibility' ? 'not eligible' : e.stage === 'data' ? 'no history' : 'not feasible'}</Badge>
          <div><span className="font-medium">{e.plant}</span> — {e.reasons.join(' ')}</div></li>)}</ul></Card>}

      <details className="text-xs text-muted"><summary className="cursor-pointer">Assumptions and limits</summary>
        <ul className="list-disc ml-5 mt-2 space-y-1">{res.assumptions.map((a: string) => <li key={a}>{a}</li>)}</ul><p className="mt-2">{res.disclaimer}</p></details>
      <Drawer open={!!sel} onClose={() => setSel(null)} title={sel?.plant}>{sel && <Breakdown r={sel} />}</Drawer>
    </div>)
}

function NewRequest() {
  const { datasetId, dataset } = useApp()
  const prods = useFetch<any[]>('/api/master/products')
  const cfg = useFetch<any>('/api/recommendations/config')
  const [f, setF] = useState({ product_id: '', quantity: '', start_date: addDays(0), deadline: addDays(45), min_acc: '', objective: 'balanced', h_from: '', h_to: '' })
  const [custom, setCustom] = useState<Record<string, number> | null>(null)
  const [errs, setErrs] = useState<Errs>({})
  const [sumErrs, setSumErrs] = useState<Errs>({})  // shown only after a submit attempt, so blur-validation can't shift the layout mid-click
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [srv, setSrv] = useState('')
  const summary = useRef<HTMLDivElement>(null)
  useEffect(() => { setRes(null) }, [datasetId])
  const set = (p: Partial<typeof f>) => setF({ ...f, ...p })

  const check = (v = f): Errs => {
    const e: Errs = {}
    if (!v.product_id) e.product_id = 'Choose a product.'
    const q = Number(v.quantity)
    if (!v.quantity || !(q > 0)) e.quantity = 'Enter a quantity greater than zero.'
    if (!v.start_date) e.start_date = 'Choose a start date.'
    if (v.deadline && v.start_date && v.deadline < v.start_date) e.deadline = 'The deadline must be on or after the start date.'
    if (v.min_acc && !(Number(v.min_acc) > 0 && Number(v.min_acc) <= 100)) e.min_acc = 'Enter a percentage between 0 and 100.'
    if (v.h_from && v.h_to && v.h_from > v.h_to) e.h_from = 'The history start must be before its end.'
    return e
  }
  const blur = (k: string) => { const e = check(); setErrs(prev => ({ ...prev, [k]: e[k] || '' })) }
  const onProduct = (id: string) => { const p = prods.data?.find(x => String(x.id) === id); set({ product_id: id, min_acc: p?.min_acceptance_pct != null ? String(p.min_acceptance_pct) : '' }) }

  const submit = async (ev: FormEvent) => {
    ev.preventDefault()
    const e = check(); setErrs(e); setSumErrs(e); setSrv('')
    if (Object.keys(e).length) { setTimeout(() => summary.current?.focus(), 0); return }
    setBusy(true)
    try {
      setRes(await api('/api/recommendations', { body: { dataset_id: datasetId, product_id: Number(f.product_id), quantity: Number(f.quantity), start_date: f.start_date, deadline: f.deadline || null,
        min_acceptance_pct: f.min_acc ? Number(f.min_acc) : null, objective: f.objective, weights: custom || undefined, history_from: f.h_from || undefined, history_to: f.h_to || undefined } }))
    } catch (x: any) { setSrv(x.message); setRes(null) } finally { setBusy(false) }
  }
  const objs = cfg.data?.objectives || {}
  const errList = Object.entries(sumErrs).filter(([, v]) => v)
  const fid = (k: string, help = false) => errs[k] ? `${k}-err` : help ? `${k}-help` : undefined

  return (
    <div className="grid 2xl:grid-cols-[21rem_1fr] gap-4 items-start">
      <form onSubmit={submit} noValidate className="bg-card border border-line rounded-2xl p-4 space-y-3 2xl:sticky 2xl:top-4" aria-label="Order details">
        <h2 className="text-sm font-semibold text-soft">Order details</h2>
        {errList.length > 0 && <div ref={summary} tabIndex={-1} role="alert" className="bg-bad/15 border border-bad/30 rounded-xl p-2 text-sm text-bad">
          <div className="font-medium">Fix {errList.length} problem{errList.length > 1 ? 's' : ''} to continue</div>
          <ul className="list-disc ml-4">{errList.map(([k, v]) => <li key={k}><a href={`#${k}`} className="underline" onClick={e => { e.preventDefault(); document.getElementById(k)?.focus() }}>{v}</a></li>)}</ul></div>}
        <Field id="product_id" label="Product" error={errs.product_id}>
          <Select id="product_id" className="w-full" value={f.product_id} aria-invalid={!!errs.product_id} aria-describedby={fid('product_id')} onBlur={() => blur('product_id')} onChange={e => onProduct(e.target.value)}>
            <option value="">Select a product…</option>{prods.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
        <Field id="quantity" label="Quantity (units)" error={errs.quantity} help="Total units required, e.g. 100000">
          <Input id="quantity" className="w-full" type="number" inputMode="numeric" min={1} value={f.quantity} aria-invalid={!!errs.quantity} aria-describedby={fid('quantity', true)} onBlur={() => blur('quantity')} onChange={e => set({ quantity: e.target.value })} /></Field>
        <div className="grid grid-cols-2 gap-2">
          <Field id="start_date" label="Start date" error={errs.start_date}><Input id="start_date" className="w-full" type="date" value={f.start_date} aria-invalid={!!errs.start_date} aria-describedby={fid('start_date')} onChange={e => set({ start_date: e.target.value })} /></Field>
          <Field id="deadline" label="Deadline" error={errs.deadline}><Input id="deadline" className="w-full" type="date" value={f.deadline} aria-invalid={!!errs.deadline} aria-describedby={fid('deadline')} onBlur={() => blur('deadline')} onChange={e => set({ deadline: e.target.value })} /></Field>
        </div>
        <p className="text-xs text-muted -mt-1">Clear the deadline to rank without one; schedule slack is then not scored.</p>
        <Field id="min_acc" label="Minimum quality acceptance (%)" error={errs.min_acc} help="Plants whose history falls below this are not recommended. Prefilled from the product.">
          <Input id="min_acc" className="w-full" type="number" step="0.1" value={f.min_acc} aria-invalid={!!errs.min_acc} aria-describedby={fid('min_acc', true)} onBlur={() => blur('min_acc')} onChange={e => set({ min_acc: e.target.value })} /></Field>
        <fieldset>
          <legend className="text-sm font-medium text-soft mb-1">Business objective</legend>
          <div className="space-y-1">{Object.entries(objs).map(([k, o]: any) => <label key={k} className={`flex items-center gap-2 border rounded-xl px-3 py-2 text-sm cursor-pointer transition-colors duration-150 ${f.objective === k ? 'border-accent bg-accent/10' : 'border-line hover:bg-card2'}`}>
            <input type="radio" name="objective" checked={f.objective === k} onChange={() => { set({ objective: k }); setCustom(null) }} />{o.label}</label>)}</div>
        </fieldset>
        <details className="text-sm"><summary className="cursor-pointer text-accent font-medium py-1">Advanced: history window and custom weights</summary>
          <div className="space-y-3 mt-2">
            <div className="grid grid-cols-2 gap-2">
              <Field id="h_from" label="History from" error={errs.h_from}><Input id="h_from" className="w-full" type="date" min={dataset?.date_min} max={dataset?.date_max} value={f.h_from} onChange={e => set({ h_from: e.target.value })} /></Field>
              <Field id="h_to" label="History to"><Input id="h_to" className="w-full" type="date" min={dataset?.date_min} max={dataset?.date_max} value={f.h_to} onChange={e => set({ h_to: e.target.value })} /></Field></div>
            <p className="text-xs text-muted">Default: the latest 90 days in the dataset ({dataset?.date_max}).</p>
            <div><div className="font-medium mb-1">Criterion weights {custom ? <Badge tone="navy">custom</Badge> : <span className="text-xs text-muted font-normal">(from objective)</span>}</div>
              {cfg.data && Object.entries(cfg.data.criteria).map(([k, c]: any) => { const w = (custom ?? objs[f.objective]?.weights ?? {})[k] ?? 0
                return <label key={k} className="flex items-center gap-2 text-xs py-0.5"><span className="w-40">{c.label}</span>
                  <input type="range" min={0} max={100} value={w} aria-label={`${c.label} weight`} className="flex-1" onChange={e => setCustom({ ...(custom ?? objs[f.objective]?.weights ?? {}), [k]: Number(e.target.value) })} /><span className="w-7 text-right">{w}</span></label> })}
              {custom && <button type="button" className="text-xs text-accent underline cursor-pointer" onClick={() => setCustom(null)}>Back to objective defaults</button>}</div>
          </div></details>
        <Btn type="submit" disabled={busy}>{busy ? 'Ranking plants…' : 'Rank plants'}</Btn>
      </form>
      <div className="min-w-0">
        {srv && <ErrorBox message={srv} />}
        {busy ? <Spinner label="Evaluating eligible plants…" /> : res ? <Results res={res} /> :
          <Empty title="Rank the plants for a specific order" hint="Pick a product, quantity and deadline. Only plants approved for that product, with enough free capacity and acceptable quality, are recommended." />}
      </div>
    </div>)
}

function History() {
  const h = useFetch<any[]>('/api/recommendations')
  const [open, setOpen] = useState<any>(null)
  if (h.error) return <ErrorBox message={h.error} />
  if (!h.data) return <Spinner />
  return !h.data.length ? <Empty title="No recommendations yet" hint="Each ranking you run is saved here for audit." /> : (
    <div className="space-y-4"><Card><table className="w-full"><thead><tr><th>#</th><th>When</th><th>Product</th><th>Quantity</th><th>Objective</th><th>Deadline</th><th>Recommended</th><th>Data</th><th></th></tr></thead>
      <tbody>{h.data.map(r => <tr key={r.id}><td>{r.id}</td><td>{r.created_at.slice(0, 16).replace('T', ' ')}</td><td>{r.product}</td><td>{fmt(r.quantity)}</td><td>{r.objective}</td><td>{r.deadline ?? '–'}</td><td className="font-medium">{r.recommended ?? <span className="text-dim">none feasible</span>}</td>
        <td><Badge tone={r.data_type === 'simulated' ? 'amber' : 'green'}>{r.data_type}</Badge></td><td><Btn kind="ghost" onClick={() => api(`/api/recommendations/${r.id}`).then(setOpen)}>Open</Btn></td></tr>)}</tbody></table></Card>
      {open && <Results res={open} />}</div>)
}

export default function PlantSelection() {
  const [tab, setTab] = useState('New ranking')
  return (
    <div>
      <div className="mb-4"><h1 className="font-display text-[2rem] leading-tight text-ink">Plant Selection</h1>
        <p className="text-sm text-soft mt-1">Which plant should make a specific product? This is separate from overall plant performance: a plant must be approved for the product, have free capacity and meet the quality requirement before it is ranked.</p></div>
      <Tabs tabs={['New ranking', 'History']} value={tab} onChange={setTab} />
      {tab === 'New ranking' ? <NewRequest /> : <History />}
    </div>)
}
