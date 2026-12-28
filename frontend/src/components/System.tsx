import { useEffect, useState } from 'react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, ErrorBox, Field, Input, Select } from './ui'
import { api, fmt, useFetch, when } from '../lib'

const KINDS = [['production', 'Production'], ['sales', 'Sales'], ['stock', 'Stock'], ['purchases', 'Purchases'], ['environment', 'Energy, water and waste'], ['workforce', 'Workforce cost']]
const RES: Record<string, [string, any]> = { imported: ['Imported', 'green'], nothing_new: ['Nothing new', 'slate'], needs_review: ['Needs review', 'amber'], failed: ['Failed', 'red'] }

function Connections() {
  const { datasets, datasetId } = useApp(), c = useFetch<any>('/api/integrations')
  const empty = { name: '', system: 'erp', adapter: 'https', kind: 'sales', address: '', secret_env: '', enabled: false }
  const [n, setN] = useState<any>(null), [err, setErr] = useState(''), [msg, setMsg] = useState(''), [busy, setBusy] = useState(0)
  if (!c.data) return c.error ? <ErrorBox message={c.error} /> : null
  const act = async (f: () => Promise<any>, ok = '') => { setErr(''); setMsg(''); try { const r = await f(); setMsg(ok || r?.detail || ''); c.reload(); return true } catch (e: any) { setErr(e.message); return false } }
  const body = (i: any) => ({ name: i.name, system: i.system, adapter: i.adapter, kind: i.kind, address: i.address, secret_env: i.secret_env || null, dataset_id: i.dataset_id ?? datasetId, mapping: i.mapping ?? null, enabled: i.enabled })
  return <Card title="Connections" action={!n && <Btn kind="ghost" onClick={() => setN(empty)}>Add a connection</Btn>}>
    <p className="text-sm text-soft">Reads from company systems on a schedule. It only reads: nothing is ever written back.</p>
    {err && <div className="mt-3"><ErrorBox message={err} /></div>}{msg && <p className="text-sm text-good mt-3" role="status">{msg}</p>}
    {!c.data.items.length && !n && <p className="text-sm text-muted mt-3">No system is connected.</p>}
    <ul className="divide-y divide-line">{c.data.items.map((i: any) => <li key={i.id} className="py-3 flex flex-wrap items-center gap-3 text-sm"><span className="flex-1 min-w-[14rem]"><span className="text-ink">{i.name}</span> <span className="text-muted">{c.data.systems[i.system]}</span><span className="block text-xs text-muted break-all">{i.address}</span>{i.runs[0] && <span className="block text-xs mt-1"><Badge tone={RES[i.runs[0].status]?.[1] ?? 'slate'}>{RES[i.runs[0].status]?.[0] ?? i.runs[0].status}</Badge> <span className="text-muted">{when(i.runs[0].at)}. {i.runs[0].detail}</span></span>}</span>
      <Btn kind="ghost" disabled={busy === i.id} onClick={async () => { setBusy(i.id); await act(() => api(`/api/integrations/${i.id}/sync`, { body: {} })); setBusy(0) }}>{busy === i.id ? 'Fetching…' : 'Fetch now'}</Btn><Btn kind="ghost" onClick={() => act(() => api(`/api/integrations/${i.id}`, { method: 'PUT', body: body({ ...i, enabled: !i.enabled }) }), i.enabled ? 'Switched off.' : 'Switched on. It is read every day.')}>{i.enabled ? 'Switch off' : 'Switch on'}</Btn><Btn kind="danger" onClick={() => confirm(`Delete the connection ${i.name}? Imported data stays.`) && act(() => api(`/api/integrations/${i.id}`, { method: 'DELETE' }), 'Deleted.')}>Delete</Btn></li>)}</ul>
    {n && <div className="mt-4 rounded-2xl border border-line p-4"><div className="grid sm:grid-cols-2 gap-3">
      <Field id="in" label="Name"><Input id="in" className="w-full" value={n.name} onChange={e => setN({ ...n, name: e.target.value })} /></Field><Field id="is" label="System"><Select id="is" className="w-full" value={n.system} onChange={e => setN({ ...n, system: e.target.value })}>{Object.entries<string>(c.data.systems).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>
      <Field id="ia" label="How to read it"><Select id="ia" className="w-full" value={n.adapter} onChange={e => setN({ ...n, adapter: e.target.value })}><option value="https">Web address (CSV or JSON)</option><option value="folder">Newest file in a folder</option></Select></Field><Field id="ik" label="What it brings"><Select id="ik" className="w-full" value={n.kind} onChange={e => setN({ ...n, kind: e.target.value })}>{KINDS.filter(([k]) => k !== 'production').map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>
      <Field id="iu" label={n.adapter === 'https' ? 'Address' : 'Folder'}><Input id="iu" className="w-full" value={n.address} onChange={e => setN({ ...n, address: e.target.value })} /></Field>{n.adapter === 'https' && <Field id="ie" label="Name of the environment variable with the key" help="Starts with INTEGRATION_. Never type the key itself here."><Input id="ie" className="w-full" value={n.secret_env} onChange={e => setN({ ...n, secret_env: e.target.value })} /></Field>}
      <Field id="id" label="Dataset"><Select id="id" className="w-full" value={n.dataset_id ?? datasetId ?? ''} onChange={e => setN({ ...n, dataset_id: Number(e.target.value) })}>{datasets.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></Field></div>
      <p className="text-xs text-muted mt-3">{n.adapter === 'https' ? (c.data.hosts.length ? `Allowed servers: ${c.data.hosts.join(', ')}.` : 'No server is allowed yet. Set INTEGRATION_HOSTS in the environment first.') : c.data.folder ? 'Only folders inside INTEGRATION_FOLDER can be read.' : 'No folder is allowed yet. Set INTEGRATION_FOLDER in the environment first.'}</p>
      <div className="flex gap-2 mt-4"><Btn disabled={n.name.trim().length < 2 || !n.address.trim()} onClick={async () => { if (await act(() => api('/api/integrations', { body: body(n) }), 'Saved, and still switched off. Fetch once to test it.')) setN(null) }}>Save</Btn><Btn kind="ghost" onClick={() => setN(null)}>Cancel</Btn></div></div>}
  </Card>
}

function Mail() {
  const m = useFetch<any>('/api/notifications'); const [to, setTo] = useState(''), [err, setErr] = useState(''), [msg, setMsg] = useState('')
  useEffect(() => { if (m.data) setTo(m.data.to.join(', ')) }, [m.data])
  if (!m.data) return null
  const save = async (enabled: boolean) => { setErr(''); setMsg(''); try { await api('/api/notifications', { method: 'PUT', body: { enabled, to: to.split(/[,\s]+/).filter(Boolean) } }); setMsg(enabled ? 'Management reports will be e-mailed when they are made.' : 'E-mail is off.'); m.reload() } catch (e: any) { setErr(e.message) } }
  return <Card title="E-mail" action={<Badge tone={m.data.enabled ? 'green' : 'slate'}>{m.data.enabled ? 'On' : 'Off'}</Badge>}><p className="text-sm text-soft">Sends the daily, weekly and monthly management reports. Nothing else is ever e-mailed.</p>
    {!m.data.ready && <p className="text-sm text-warn mt-2">No mail server is set up. Set SMTP_HOST and SMTP_FROM in the environment first.</p>}{err && <div className="mt-3"><ErrorBox message={err} /></div>}{msg && <p className="text-sm text-good mt-3" role="status">{msg}</p>}
    <div className="mt-3"><Field id="mt" label="Send to" help="Separate addresses with commas"><Input id="mt" className="w-full max-w-lg" value={to} onChange={e => setTo(e.target.value)} /></Field></div><div className="flex gap-2 mt-3"><Btn disabled={!m.data.ready || !to.trim()} onClick={() => save(true)}>{m.data.enabled ? 'Save' : 'Switch on'}</Btn>{m.data.enabled && <Btn kind="ghost" onClick={() => save(false)}>Switch off</Btn>}</div></Card>
}

function Status() {
  const s = useFetch<any>('/api/system/status'); const [err, setErr] = useState('')
  if (!s.data) return null
  return <Card title="This installation"><dl className="grid grid-cols-2 sm:grid-cols-3 gap-4 text-sm"><div><dt className="text-xs text-muted">Runs as</dt><dd>{s.data.environment === 'production' ? 'Deployed' : 'On this computer'}</dd></div><div><dt className="text-xs text-muted">Database</dt><dd>{s.data.database}</dd></div><div><dt className="text-xs text-muted">Schedules</dt><dd>{s.data.scheduler ? 'Running' : 'Not running'}</dd></div></dl>
    <h3 className="text-sm font-medium text-ink mt-5">Backups</h3>{err && <ErrorBox message={err} />}{s.data.backup_here ? <><p className="text-sm text-soft mt-1">A copy is made every day. The last {s.data.backups.length === 1 ? 'one is' : `${s.data.backups.length} are`} kept:</p><ul className="text-sm text-muted mt-1">{s.data.backups.map((b: any) => <li key={b.file}>{b.file}, {fmt(b.bytes / 1048576, 1)} MB</li>)}</ul><div className="mt-3"><Btn kind="ghost" onClick={() => api('/api/system/backup', { body: {} }).then(() => s.reload()).catch(e => setErr(e.message))}>Back up now</Btn></div></> : <p className="text-sm text-soft mt-1">This database is backed up by its host, not by the app.</p>}</Card>
}
export default function System() { return <><Connections /><Mail /><Status /></> }
