import { useState } from 'react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, ErrorBox, Input, Select, Spinner, Tabs } from '../components/ui'
import { api, fmt, useFetch } from '../lib'

function useSave(reload: () => void, refresh: () => void) {
  const [err, setErr] = useState('')
  return { err, save: async (path: string, body: any, method = 'PATCH') => { try { setErr(''); await api(path, { method, body }); reload(); refresh() } catch (e: any) { setErr(e.message) } } }
}

function Plants() {
  const { refreshDatasets } = useApp()
  const { data, reload, loading } = useFetch<any[]>('/api/master/plants')
  const { err, save } = useSave(reload, refreshDatasets)
  const [f, setF] = useState({ code: '', name: '', location: '', state: '', region: '', registered_capacity_units_per_day: '' })
  if (!data) return <Spinner />
  return <div className="space-y-4">{err && <ErrorBox message={err} />}
    <Card><table className="w-full"><thead><tr><th>Code</th><th>Name</th><th>Location</th><th>Region</th><th>Capabilities</th><th>Registered capacity (units/day)</th><th>Status</th><th>Origin</th></tr></thead>
      <tbody>{data?.map(p => <tr key={p.id}><td>{p.code}</td><td className="font-medium">{p.name}</td><td>{p.location}, {p.state}</td><td>{p.region}</td><td>{(p.capabilities || []).join(', ')}</td>
        <td><Input type="number" className="w-32" defaultValue={p.registered_capacity_units_per_day ?? ''} onBlur={e => e.target.value !== String(p.registered_capacity_units_per_day ?? '') && save(`/api/master/plants/${p.id}`, { registered_capacity_units_per_day: e.target.value ? Number(e.target.value) : null })} /></td>
        <td><Select defaultValue={p.status} onChange={e => save(`/api/master/plants/${p.id}`, { status: e.target.value })}>{['Operational', 'Maintenance', 'Shut down', 'Planned'].map(s => <option key={s}>{s}</option>)}</Select></td>
        <td>{p.is_demo ? <Badge tone="amber">demo</Badge> : <Badge>user</Badge>}</td></tr>)}</tbody></table>
      <p className="text-xs text-muted mt-2">Demo plants: locations are public; capabilities and capacities are demonstration assumptions, not Godrej data.</p></Card>
    <Card title="Add a plant"><div className="flex flex-wrap gap-2 items-end">{(['code', 'name', 'location', 'state', 'region'] as const).map(k => <label key={k} className="text-xs text-muted flex flex-col gap-1 capitalize">{k}<Input value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} /></label>)}
      <label className="text-xs text-muted flex flex-col gap-1">Capacity (units/day)<Input type="number" value={f.registered_capacity_units_per_day} onChange={e => setF({ ...f, registered_capacity_units_per_day: e.target.value })} /></label>
      <Btn disabled={!f.code || !f.name} onClick={() => save('/api/master/plants', { ...f, registered_capacity_units_per_day: f.registered_capacity_units_per_day ? Number(f.registered_capacity_units_per_day) : null }, 'POST').then(() => setF({ code: '', name: '', location: '', state: '', region: '', registered_capacity_units_per_day: '' }))}>Add plant</Btn></div></Card></div>
}

function Products() {
  const { refreshDatasets, categories } = useApp()
  const { data, reload, loading } = useFetch<any[]>('/api/master/products')
  const { err, save } = useSave(reload, refreshDatasets)
  const [f, setF] = useState({ code: '', name: '', brand: '', category_id: '', required_process: '', min_acceptance_pct: '' })
  if (!data) return <Spinner />
  return <div className="space-y-4">{err && <ErrorBox message={err} />}
    <Card><table className="w-full"><thead><tr><th>Code</th><th>Product</th><th>Brand</th><th>Category</th><th>Required process</th><th>Min acceptance</th><th>Origin</th></tr></thead>
      <tbody>{data?.map(p => <tr key={p.id}><td>{p.code}</td><td className="font-medium">{p.name}</td><td>{p.brand}</td><td>{p.category}</td><td>{p.required_process}</td><td>{p.min_acceptance_pct != null ? p.min_acceptance_pct + '%' : '–'}</td><td>{p.is_demo ? <Badge tone="amber">demo</Badge> : <Badge>user</Badge>}</td></tr>)}</tbody></table></Card>
    <Card title="Add a product"><div className="flex flex-wrap gap-2 items-end">{(['code', 'name', 'brand', 'required_process'] as const).map(k => <label key={k} className="text-xs text-muted flex flex-col gap-1">{k.replace('_', ' ')}<Input value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} /></label>)}
      <label className="text-xs text-muted flex flex-col gap-1">Category<Select value={f.category_id} onChange={e => setF({ ...f, category_id: e.target.value })}><option value="">—</option>{categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></label>
      <label className="text-xs text-muted flex flex-col gap-1">Min acceptance %<Input type="number" className="w-24" value={f.min_acceptance_pct} onChange={e => setF({ ...f, min_acceptance_pct: e.target.value })} /></label>
      <Btn disabled={!f.code || !f.name} onClick={() => save('/api/master/products', { ...f, category_id: f.category_id ? Number(f.category_id) : null, min_acceptance_pct: f.min_acceptance_pct ? Number(f.min_acceptance_pct) : null }, 'POST')}>Add product</Btn></div></Card></div>
}

function Compat() {
  const { plants, products, refreshDatasets } = useApp()
  const { data, reload, loading } = useFetch<any[]>('/api/master/compatibility')
  const { err, save } = useSave(reload, refreshDatasets)
  const [n, setN] = useState({ plant_id: '', product_id: '' })
  if (!data) return <Spinner />
  return <div className="space-y-4">{err && <ErrorBox message={err} />}
    <Card><p className="text-xs text-muted mb-2">Which plant may make which product is configured here and is never inferred from names. Demo values are assumptions.</p>
      <table className="w-full"><thead><tr><th>Plant</th><th>Product</th><th>Compatible</th><th>Approval status</th><th>Capacity (units/day)</th><th>Constraints</th></tr></thead>
        <tbody>{data?.map(c => <tr key={c.id}><td>{c.plant}</td><td>{c.product}</td>
          <td><input type="checkbox" checked={c.is_compatible} onChange={e => save(`/api/master/compatibility/${c.id}`, { is_compatible: e.target.checked })} aria-label={`${c.plant} can make ${c.product}`} /></td>
          <td><Select defaultValue={c.approval_status} onChange={e => save(`/api/master/compatibility/${c.id}`, { approval_status: e.target.value })}>{['Approved', 'Trial', 'Not approved'].map(s => <option key={s}>{s}</option>)}</Select></td>
          <td><Input type="number" className="w-32" defaultValue={c.daily_capacity_units ?? ''} onBlur={e => e.target.value !== String(c.daily_capacity_units ?? '') && save(`/api/master/compatibility/${c.id}`, { daily_capacity_units: e.target.value ? Number(e.target.value) : null })} /></td>
          <td className="text-xs text-muted max-w-xs">{c.constraints}</td></tr>)}</tbody></table></Card>
    <Card title="Add a plant–product pair"><div className="flex gap-2 items-end">
      <Select value={n.plant_id} onChange={e => setN({ ...n, plant_id: e.target.value })}><option value="">Plant…</option>{plants.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select>
      <Select value={n.product_id} onChange={e => setN({ ...n, product_id: e.target.value })}><option value="">Product…</option>{products.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select>
      <Btn disabled={!n.plant_id || !n.product_id} onClick={() => save('/api/master/compatibility', { plant_id: Number(n.plant_id), product_id: Number(n.product_id), is_compatible: true, approval_status: 'Trial' }, 'POST')}>Add</Btn></div></Card></div>
}

export default function MasterData() {
  const [tab, setTab] = useState('Plants')
  return <div><h1 className="font-display text-[2rem] leading-tight text-ink mb-4">Master Data</h1>
    <Tabs tabs={['Plants', 'Products', 'Plant–product compatibility']} value={tab} onChange={setTab} />
    {tab === 'Plants' ? <Plants /> : tab === 'Products' ? <Products /> : <Compat />}</div>
}
