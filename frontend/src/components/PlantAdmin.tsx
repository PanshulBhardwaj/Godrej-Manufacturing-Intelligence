import { useState } from 'react'
import { Check, CircleDashed, Plus } from 'lucide-react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Drawer, ErrorBox, Field, Input, Select, Spinner } from './ui'
import { api, fmt, useFetch } from '../lib'

const TONE: Record<string, 'green' | 'amber' | 'slate'> = { Operational: 'green', Draft: 'amber', Maintenance: 'amber' }
const ACTIONS: Record<string, [string, string][]> = {
  Draft: [['activate', 'Activate'], ['archive', 'Archive']], Operational: [['deactivate', 'Deactivate']], Maintenance: [['activate', 'Back in operation'], ['deactivate', 'Deactivate']],
  Inactive: [['activate', 'Reactivate'], ['archive', 'Archive']], 'Shut down': [['activate', 'Reactivate'], ['archive', 'Archive']], Planned: [['activate', 'Activate'], ['archive', 'Archive']], Archived: [['restore', 'Restore']],
}
const EMPTY = { code: '', name: '', location: '', state: '', region: '', capabilities: '', registered: '', address: '', latitude: '', longitude: '', shifts: '' }
const num = (v: string) => v === '' ? null : Number(v)

function Editor({ plant, onClose, onSaved }: { plant: any | null; onClose: () => void; onSaved: (id?: number) => void }) {
  const { products, refreshDatasets } = useApp()
  const prof = useFetch<any>(plant ? `/api/master/plants/${plant.id}/profile` : null)
  const comp = useFetch<any[]>(plant ? '/api/master/compatibility' : null)
  const [f, setF] = useState<any>(plant ? { ...EMPTY, ...Object.fromEntries(['code', 'name', 'location', 'state', 'region'].map(k => [k, plant[k] ?? ''])), capabilities: (plant.capabilities || []).join(', '), registered: plant.registered_capacity_units_per_day ?? '' } : EMPTY)
  const [seen, setSeen] = useState(false)
  const [add, setAdd] = useState({ product_id: '', cap: '' })
  const [err, setErr] = useState(''); const [busy, setBusy] = useState(false)
  if (prof.data && !seen) { setSeen(true); setF((x: any) => ({ ...x, address: prof.data.address ?? '', latitude: prof.data.latitude ?? '', longitude: prof.data.longitude ?? '', shifts: prof.data.shifts_per_day ?? '' })) }
  const run = async (fn: () => Promise<any>) => { setBusy(true); setErr(''); try { await fn(); prof.reload(); comp.reload(); refreshDatasets() } catch (e: any) { setErr(e.message + (Array.isArray(e.details) ? ` ${e.details.join(' ')}` : '')) } finally { setBusy(false) } }
  const save = () => run(async () => {
    const body: any = { name: f.name, location: f.location || null, state: f.state || null, region: f.region || null, capabilities: f.capabilities.split(',').map((x: string) => x.trim()).filter(Boolean), registered_capacity_units_per_day: num(String(f.registered)) }
    const p = plant ? await api(`/api/master/plants/${plant.id}`, { method: 'PATCH', body }) : await api('/api/master/plants', { body: { ...body, code: f.code, status: 'Draft' } })
    await api(`/api/master/plants/${p.id}/profile`, { method: 'PUT', body: { address: f.address || null, latitude: num(String(f.latitude)), longitude: num(String(f.longitude)), shifts_per_day: num(String(f.shifts)) } })
    onSaved(p.id)
  })
  const F = (k: string, label: string, help?: string, type = 'text') => <Field id={'pl-' + k} label={label} help={help}><Input id={'pl-' + k} type={type} step="any" className="w-full" value={f[k]} disabled={k === 'code' && !!plant} onChange={e => setF({ ...f, [k]: e.target.value })} /></Field>
  const mine = (comp.data || []).filter(c => c.plant_id === plant?.id)
  return (
    <div className="space-y-6">
      {err && <ErrorBox message={err} />}
      <div className="grid sm:grid-cols-2 gap-4">{F('code', 'Plant ID', 'Short and unique, for example PUN')}{F('name', 'Plant name')}{F('location', 'Town')}{F('state', 'State')}{F('region', 'Region')}{F('registered', 'Total capacity (units per day)', 'Shared by all its products. Leave empty if not known.', 'number')}
        {F('capabilities', 'Capabilities', 'Separate with commas')}{F('shifts', 'Shifts per day', undefined, 'number')}{F('latitude', 'Latitude', 'Needed to estimate transport cost', 'number')}{F('longitude', 'Longitude', undefined, 'number')}</div>
      {F('address', 'Address')}
      <Btn onClick={save} disabled={busy || !f.code || !f.name}>{plant ? 'Save changes' : 'Save as draft'}</Btn>
      {plant && <>
        <div><h3 className="font-display text-xl mb-2">Products it can make</h3>
          {mine.length ? <table className="w-full"><tbody>{mine.map(c => <tr key={c.id}><td>{c.product}</td><td className="text-right">{c.daily_capacity_units != null ? `${fmt(c.daily_capacity_units)} per day` : 'No capacity set'}</td><td><Badge tone={c.is_compatible && c.approval_status !== 'Not approved' ? 'green' : 'slate'}>{c.is_compatible ? c.approval_status : 'Not compatible'}</Badge></td></tr>)}</tbody></table> : <p className="text-sm text-muted">None yet.</p>}
          <div className="flex flex-wrap gap-2 mt-3 items-end">
            <Field id="pl-prod" label="Product"><Select id="pl-prod" value={add.product_id} onChange={e => setAdd({ ...add, product_id: e.target.value })}><option value="">Select…</option>{products.filter(p => !mine.some(c => c.product_id === p.id)).map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
            <Field id="pl-cap" label="Capacity (units per day)"><Input id="pl-cap" type="number" min={1} className="w-36" value={add.cap} onChange={e => setAdd({ ...add, cap: e.target.value })} /></Field>
            <Btn kind="ghost" disabled={busy || !add.product_id || !(Number(add.cap) > 0)} onClick={() => run(async () => { await api('/api/master/compatibility', { body: { plant_id: plant.id, product_id: Number(add.product_id), daily_capacity_units: Number(add.cap) } }); setAdd({ product_id: '', cap: '' }) })}>Add product</Btn></div></div>
        {prof.data && <div><h3 className="font-display text-xl mb-2">Ready to activate?</h3>
          <ul className="space-y-1.5 text-sm">{prof.data.checks.map((c: any) => <li key={c.key} className="flex items-center gap-2">{c.ok ? <Check size={15} className="text-good" /> : <CircleDashed size={15} className="text-warn" />}{c.label}{!c.required && !c.ok && <span className="text-xs text-muted">(optional)</span>}</li>)}</ul>
          <div className="flex gap-2 mt-4">{(ACTIONS[prof.data.status] || []).map(([a, l]) => <Btn key={a} kind={a === 'activate' ? 'primary' : 'ghost'} disabled={busy || (a === 'activate' && !prof.data.can_activate)} onClick={() => run(async () => { await api(`/api/master/plants/${plant.id}/lifecycle`, { body: { action: a } }); onSaved(plant.id) })}>{l}</Btn>)}</div>
          <p className="text-xs text-muted mt-3">Deactivating or archiving never deletes production history. A new plant is scored once it has production records.</p></div>}
      </>}
    </div>)
}

export default function PlantAdmin() {
  const { data, reload, error } = useFetch<any[]>('/api/master/plants')
  const [edit, setEdit] = useState<number | 'new' | null>(null)
  const [arch, setArch] = useState(false)
  if (error) return <ErrorBox message={error} />
  if (!data) return <Spinner />
  const list = data.filter(p => arch || p.status !== 'Archived'), hidden = data.filter(p => p.status === 'Archived').length
  const cur = typeof edit === 'number' ? data.find(p => p.id === edit) : null
  return (
    <Card title="Plants" action={<Btn onClick={() => setEdit('new')}><Plus size={15} />Add new plant</Btn>}>
      <table className="w-full"><thead><tr><th>ID</th><th>Plant</th><th>Location</th><th>Capabilities</th><th className="text-right">Total capacity per day</th><th>Status</th><th>Origin</th><th></th></tr></thead>
        <tbody>{list.map(p => <tr key={p.id}><td>{p.code}</td><td className="font-medium">{p.name}</td><td>{[p.location, p.state].filter(Boolean).join(', ') || '–'}</td><td className="text-muted">{(p.capabilities || []).join(', ') || '–'}</td><td className="text-right">{fmt(p.registered_capacity_units_per_day)}</td>
          <td><Badge tone={TONE[p.status] || 'slate'}>{p.status}</Badge></td><td>{p.is_demo ? <Badge tone="amber">demo</Badge> : <Badge>user</Badge>}</td><td><Btn kind="ghost" onClick={() => setEdit(p.id)}>Manage</Btn></td></tr>)}</tbody></table>
      {hidden > 0 && <button className="text-xs text-accent underline mt-3" onClick={() => setArch(!arch)}>{arch ? 'Hide' : 'Show'} archived plants ({hidden})</button>}
      <p className="text-xs text-muted mt-3">Demo plants are real GCPL locations. Their capabilities and capacities are demonstration assumptions, not Godrej data.</p>
      <Drawer open={edit !== null} onClose={() => setEdit(null)} title={edit === 'new' ? 'Add new plant' : cur?.name}>{edit !== null && <Editor key={String(edit)} plant={cur ?? null} onClose={() => setEdit(null)} onSaved={id => { reload(); if (id && edit === 'new') setTimeout(() => setEdit(id), 300) }} />}</Drawer>
    </Card>)
}
