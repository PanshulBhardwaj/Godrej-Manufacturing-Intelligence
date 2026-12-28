import { Fragment, useState } from 'react'
import { useApp } from '../ctx'
import { api, useFetch, when } from '../lib'
import { Badge, Btn, Card, ErrorBox, Field, Input, Select } from './ui'

const EVENT: Record<string, string> = { security_event: 'Blocked question', question_restricted: 'Restricted question', access_denied: 'Page or action refused', question_rules_changed: 'Rules changed', user_added: 'Person added', user_changed: 'Person changed' }
const Check = ({ on, set, children, disabled }: any) => <label className={`flex items-start gap-2 text-sm py-1 ${disabled ? 'text-dim' : 'text-soft cursor-pointer'}`}><input type="checkbox" className="mt-0.5" checked={on} disabled={disabled} onChange={e => set(e.target.checked)} /><span>{children}</span></label>

function NewKey({ k, close }: { k: { name: string; key: string }; close: () => void }) {
  const [done, setDone] = useState(false)
  return <div className="rounded-2xl border border-white/40 p-4 mb-4"><p className="text-sm text-ink">Access key for {k.name}. It is shown only now, so copy it and hand it over privately.</p>
    <code className="block mt-2 text-sm text-soft break-all">{k.key}</code>
    <div className="flex gap-2 mt-3"><Btn onClick={() => navigator.clipboard?.writeText(k.key).then(() => setDone(true))}>{done ? 'Copied' : 'Copy key'}</Btn><Btn kind="ghost" onClick={close}>Done</Btn></div></div>
}

export default function AccessSettings() {
  const { plants, datasets } = useApp()
  const us = useFetch<any[]>('/api/access/users'), pol = useFetch<any>('/api/access/policy'), ev = useFetch<any[]>('/api/access/events?limit=30')
  const [n, setN] = useState({ name: '', role: 'Administrator', plant_ids: [] as number[] })
  const [key, setK] = useState<{ name: string; key: string } | null>(null)
  const [err, setErr] = useState(''); const [msg, setMsg] = useState(''); const [role, setRole] = useState('Operations Manager')
  const [edit, setEdit] = useState<{ id: number; pw: string; all: boolean; ds: number[] } | null>(null)
  const [topic, setTopic] = useState({ topic: '', words: '' })
  if (!pol.data || !us.data) return pol.error || us.error ? <ErrorBox message={(pol.error || us.error)!} /> : null
  const p = pol.data.policy, r = p.roles[role], act = async (f: () => Promise<any>, ok = '') => { setErr(''); setMsg(''); try { const x = await f(); setMsg(ok); us.reload(); pol.reload(); ev.reload(); return x } catch (e: any) { setErr(e.message) } }
  const save = (body: any, ok = 'Rules saved. They apply from the next question.') => act(() => api('/api/access/policy', { method: 'PUT', body }), ok)
  const saveRole = (x: any) => save({ roles: { ...p.roles, [role]: { ...r, ...x } } })
  const flip = (list: string[], k: string, on: boolean) => on ? [...list, k] : list.filter(x => x !== k)
  const scoped = !p.roles[n.role].all_plants, name = (id: number) => plants.find(x => x.id === id)?.name ?? `Plant ${id}`
  return <>
    {err && <ErrorBox message={err} />}{msg && <div className="text-sm text-good bg-good/15 border border-good/30 rounded-xl px-3 py-2" role="status">{msg}</div>}
    <Card title="People and access" action={<Badge tone={p.enabled ? 'green' : 'slate'}>{p.enabled ? 'Sign-in required' : 'Open'}</Badge>}>
      <p className="text-sm text-soft mb-4">{p.enabled ? 'Everyone signs in with a password or their own key, and sees only what their role allows. The server checks this on every request.' : 'Anyone who can open this app sees everything. Add an Administrator for yourself first, then require sign-in.'}</p>
      {key && <NewKey k={key} close={() => setK(null)} />}
      {us.data.length > 0 && <div className="overflow-x-auto"><table className="w-full"><thead><tr><th>Name</th><th>Role</th><th>Plants</th><th>Last seen</th><th /></tr></thead><tbody>{us.data.map(u => <Fragment key={u.id}><tr className={u.active ? '' : 'opacity-60'}>
        <td className="font-medium">{u.name}</td><td>{u.role}</td><td>{p.roles[u.role].all_plants ? 'All' : u.plant_ids.map(name).join(', ')}</td><td>{u.active ? when(u.last_seen) : 'Switched off'}</td>
        <td className="text-right whitespace-nowrap space-x-2"><Btn kind="ghost" expanded={edit?.id === u.id} onClick={() => setEdit(edit?.id === u.id ? null : { id: u.id, pw: '', all: !u.datasets, ds: u.datasets ?? [] })}>Password and data</Btn><Btn kind="ghost" onClick={() => act(() => api(`/api/access/users/${u.id}`, { method: 'PATCH', body: { new_key: true } })).then(x => x && setK({ name: u.name, key: x.access_key }))}>New key</Btn>
          <Btn kind="ghost" onClick={() => act(() => api(`/api/access/users/${u.id}`, { method: 'PATCH', body: { active: !u.active } }), u.active ? 'Switched off. The key no longer works.' : 'Switched on.')}>{u.active ? 'Switch off' : 'Switch on'}</Btn></td></tr>
        {edit?.id === u.id && edit && <tr><td colSpan={5}><div className="flex flex-wrap items-end gap-3"><Field id="np" label={u.password ? 'New password' : 'Set a password'} help="At least 12 characters, with letters and a number"><Input id="np" type="password" autoComplete="new-password" value={edit.pw} onChange={e => setEdit({ ...edit, pw: e.target.value })} /></Field><Btn disabled={!edit.pw} onClick={() => act(() => api(`/api/access/users/${u.id}`, { method: 'PATCH', body: { password: edit.pw } }), 'Password set. Their other sessions were ended.').then(x => x && setEdit(null))}>Save password</Btn></div>
          <fieldset className="mt-4"><legend className="text-xs text-muted">May see</legend><Check on={edit.all} set={(on: boolean) => setEdit({ ...edit, all: on })}>Every dataset</Check>{!edit.all && datasets.map(d => <Check key={d.id} on={edit.ds.includes(d.id)} set={(on: boolean) => setEdit({ ...edit, ds: on ? [...edit.ds, d.id] : edit.ds.filter(i => i !== d.id) })}>{d.name}</Check>)}</fieldset>
          <div className="mt-2"><Btn kind="ghost" disabled={!edit.all && !edit.ds.length} onClick={() => act(() => api(`/api/access/users/${u.id}`, { method: 'PATCH', body: edit.all ? { all_datasets: true } : { datasets: edit.ds } }), 'Saved.').then(x => x && setEdit(null))}>Save datasets</Btn></div></td></tr>}</Fragment>)}</tbody></table></div>}
      <div className="flex flex-wrap items-end gap-3 mt-4">
        <Field id="un" label="Name"><Input id="un" value={n.name} onChange={e => setN({ ...n, name: e.target.value })} /></Field>
        <Field id="ur" label="Role"><Select id="ur" value={n.role} onChange={e => setN({ ...n, role: e.target.value, plant_ids: [] })}>{Object.keys(p.roles).map(x => <option key={x}>{x}</option>)}</Select></Field>
        <Btn disabled={n.name.trim().length < 2 || (scoped && !n.plant_ids.length)} onClick={() => act(() => api('/api/access/users', { method: 'POST', body: n })).then(x => { if (x) { setK({ name: x.name, key: x.access_key }); setN({ ...n, name: '', plant_ids: [] }) } })}>Add person</Btn></div>
      {scoped && <div className="flex flex-wrap gap-x-5 mt-3">{plants.map(x => <Check key={x.id} on={n.plant_ids.includes(x.id)} set={(on: boolean) => setN({ ...n, plant_ids: on ? [...n.plant_ids, x.id] : n.plant_ids.filter(i => i !== x.id) })}>{x.name}</Check>)}</div>}
      <div className="mt-5 pt-4 border-t border-line flex flex-wrap items-center gap-3"><Btn kind={p.enabled ? 'danger' : 'primary'} disabled={!p.enabled && !us.data.some(u => u.active && u.role === 'Administrator')}
        onClick={() => (p.enabled || confirm('From now on everyone must sign in, including you. Have you copied your Administrator key?')) && save({ enabled: !p.enabled }, p.enabled ? 'Sign-in is off.' : 'Sign-in is on.').then(() => location.reload())}>{p.enabled ? 'Stop requiring sign-in' : 'Require sign-in'}</Btn>
        <span className="text-xs text-muted">{p.enabled ? '' : 'Needs at least one active Administrator, so nobody is locked out.'}</span></div>
      <div className="mt-4"><Check on={p.two_person} disabled={!p.enabled} set={(on: boolean) => save({ two_person: on })}>Two-person rule: whoever makes a proposal cannot approve it{!p.enabled && ' (needs sign-in)'}</Check></div>
    </Card>

    <Card title="What each role may see and do">
      <Select aria-label="Role" value={role} onChange={e => setRole(e.target.value)}>{Object.keys(p.roles).map(x => <option key={x}>{x}</option>)}</Select>
      {role === 'Administrator' && <p className="text-sm text-muted mt-3">The Administrator role always has everything, so the rules can be repaired.</p>}
      <div className="grid sm:grid-cols-2 gap-x-8 mt-3">
        <div><h3 className="text-sm font-medium text-ink mb-1">May see</h3>{Object.entries<string>(pol.data.data).map(([k, l]) => <Check key={k} disabled={role === 'Administrator'} on={r.data.includes(k)} set={(on: boolean) => saveRole({ data: flip(r.data, k, on) })}>{l}</Check>)}
          <Check disabled={role === 'Administrator'} on={!r.all_plants} set={(on: boolean) => saveRole({ all_plants: !on })}>Only the plants assigned to the person</Check></div>
        <div><h3 className="text-sm font-medium text-ink mb-1">May do</h3>{Object.entries<string>(pol.data.actions).map(([k, l]) => <Check key={k} disabled={role === 'Administrator' || k === 'admin'} on={r.actions.includes(k)} set={(on: boolean) => saveRole({ actions: flip(r.actions, k, on) })}>{l}</Check>)}</div></div>
      {(r.actions.includes('approve_orders') || r.actions.includes('approve_decisions')) && role !== 'Administrator' && <div className="mt-3 max-w-xs"><Field id="lim" label="May approve up to (₹, empty = no limit)"><Input id="lim" key={role} type="number" min={0} defaultValue={r.approval_limit ?? ''} onBlur={e => { const v = e.target.value === '' ? null : Number(e.target.value); if (v !== r.approval_limit) saveRole({ approval_limit: v }) }} /></Field></div>}
    </Card>

    <Card title="Question rules">
      <h3 className="text-sm font-medium text-ink">Subjects people may ask about</h3>
      <div className="mt-1">{Object.entries<string>(pol.data.domains).map(([k, l]) => <Check key={k} on={p.domains[k]} set={(on: boolean) => save({ domains: { ...p.domains, [k]: on } })}>{l}</Check>)}</div>
      <details className="mt-4"><summary className="text-sm font-medium text-ink cursor-pointer">Analyses a question can start ({pol.data.tools.length - p.tools_off.length} of {pol.data.tools.length} on)</summary>
        <div className="mt-2 grid sm:grid-cols-2 gap-x-8">{pol.data.tools.map((t: any) => <Check key={t.name} on={!p.tools_off.includes(t.name)} set={(on: boolean) => save({ tools_off: flip(p.tools_off, t.name, !on) })}><span className="text-ink">{t.agent}</span><span className="block text-xs text-muted">{t.what}</span></Check>)}</div></details>
      {(['sensitive', 'out_of_scope'] as const).map(k => <div key={k} className="mt-5"><h3 className="text-sm font-medium text-ink">{k === 'sensitive' ? 'Never answered, for anyone' : 'Outside the scope'}</h3>
        <ul className="mt-1 divide-y divide-line">{p[k].map((t: any, i: number) => <li key={i} className="py-2 text-sm flex items-start gap-3"><span className="flex-1"><span className="text-soft">{t.topic}</span><span className="block text-xs text-muted">{t.words.join(', ')}</span></span><button className="text-xs text-muted hover:text-bad cursor-pointer" onClick={() => save({ [k]: p[k].filter((_: any, j: number) => j !== i) })}>Remove</button></li>)}</ul></div>)}
      <div className="flex flex-wrap items-end gap-3 mt-3"><Field id="tn" label="New topic never to answer"><Input id="tn" value={topic.topic} onChange={e => setTopic({ ...topic, topic: e.target.value })} /></Field>
        <Field id="tw" label="Words, separated by commas"><Input id="tw" value={topic.words} onChange={e => setTopic({ ...topic, words: e.target.value })} /></Field>
        <Btn kind="ghost" disabled={!topic.topic.trim() || !topic.words.trim()} onClick={() => save({ sensitive: [...p.sensitive, { topic: topic.topic.trim(), words: topic.words.split(',').map(w => w.trim()).filter(Boolean) }] }).then(x => x && setTopic({ topic: '', words: '' }))}>Add topic</Btn></div>
      <div className="flex flex-wrap items-end gap-3 mt-5">{([['per_minute', 'Questions a minute, per person'], ['max_chars', 'Longest question, in characters'], ['max_parts', 'Questions in one message']] as const).map(([k, l]) => <Field key={k} id={k} label={l}><Input id={k} key={p.limits[k]} type="number" className="w-32" defaultValue={p.limits[k]} onBlur={e => { const v = Number(e.target.value); if (v !== p.limits[k]) save({ limits: { ...p.limits, [k]: v } }) }} /></Field>)}</div>
      <p className="text-xs text-muted mt-4 max-w-2xl">Questions never change, approve or send anything, whatever is set here. Passwords, keys and other people's questions are never shown.</p>
    </Card>

    <Card title="Security log">{ev.data?.length ? <ul className="divide-y divide-line text-sm">{ev.data.map(x => <li key={x.id} className="py-2 flex flex-wrap gap-x-3"><span className={x.action === 'security_event' ? 'text-bad' : 'text-soft'}>{EVENT[x.action]}</span><span className="text-muted">{x.actor}, {when(x.at)}</span>
      <span className="w-full text-xs text-muted break-words">{x.detail?.question || x.detail?.reason || (x.detail?.changed || []).join(', ') || x.detail?.role}{x.detail?.path && ` (${x.detail.method} ${x.detail.path})`}</span></li>)}</ul> : <p className="text-sm text-muted">Nothing has been blocked or refused yet.</p>}</Card>
  </>
}
