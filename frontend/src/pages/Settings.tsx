import { useEffect, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { useApp } from '../ctx'
import { Btn, Card, ErrorBox, Input, Select, Spinner } from '../components/ui'
import { api, day, getToken, useFetch } from '../lib'
import AccessSettings from '../components/access'
import { signOut, useMe } from '../components/session'
import System from '../components/System'
import { PageTitle } from '../components/page'
import { Pick } from '../components/pick'
import { useWords } from '../prefs'

function Password() {
  const { hash } = useLocation()
  const [f, setF] = useState({ current: '', new: '' }), [err, setErr] = useState('')
  const go = async () => { try { await api('/api/me/password', { body: f }); signOut() } catch (e: any) { setErr(e.message) } }
  return <details id="password" open={hash === '#password' || undefined} className="mt-4"><summary className="text-sm text-accent cursor-pointer">Change Password</summary>{err && <div className="mt-2"><ErrorBox message={err} /></div>}<div className="flex flex-wrap items-end gap-3 mt-3"><label className="text-xs text-muted flex flex-col gap-1.5">Current password<Input type="password" autoComplete="current-password" value={f.current} onChange={e => setF({ ...f, current: e.target.value })} /></label><label className="text-xs text-muted flex flex-col gap-1.5">New password<Input type="password" autoComplete="new-password" value={f.new} onChange={e => setF({ ...f, new: e.target.value })} /></label><Btn disabled={!f.new} onClick={go}>Change</Btn></div><p className="text-xs text-muted mt-2">At least 12 characters. You sign in again afterwards.</p></details>
}

function Rules({ admin, run }: { admin: boolean; run: (f: () => Promise<any>, ok: string) => void }) {
  const r = useFetch<any>('/api/settings/rules'), [v, setV] = useState<any>(null)
  useEffect(() => { if (r.data) setV({ ...r.data.rules, min_coverage: Math.round(r.data.rules.min_coverage * 100) }) }, [r.data])
  if (!v) return null
  const I = (k: string, l: string, d: string, a: number, b: number) => <label className="block text-sm text-soft">{l}<Input type="number" min={a} max={b} className="w-24 ml-3" disabled={!admin} value={v[k]} onChange={e => setV({ ...v, [k]: e.target.value })} /><span className="block text-xs text-muted mt-1">{d}</span></label>
  return <Card title="When data can be trusted"><div className="space-y-4">{I('min_coverage', 'Least data for a score (%)', 'A plant with data for less of the scoring weight gets no score and no rank.', 50, 100)}{I('aging_after', 'Data counts as aging after (days)', 'A light notice appears.', 0, 364)}{I('stale_after', 'Data counts as stale after (days)', 'A clear warning appears at the top of every page with scores.', 1, 365)}</div>
    {admin && <div className="flex gap-2 mt-4"><Btn onClick={() => run(() => api('/api/settings/rules', { method: 'PUT', body: { min_coverage: Number(v.min_coverage) / 100, aging_after: Number(v.aging_after), stale_after: Number(v.stale_after) } }), 'Saved.')}>Save</Btn><Btn kind="ghost" onClick={() => setV({ ...r.data.defaults, min_coverage: Math.round(r.data.defaults.min_coverage * 100) })}>Reset to defaults</Btn></div>}</Card>
}

/** What an alert means for the business decides its colour, on Home and in its order. */
function Severity({ admin, run }: { admin: boolean; run: (f: () => Promise<any>, ok: string) => void }) {
  const r = useFetch<any>('/api/settings/severity'), [v, setV] = useState<Record<string, string> | null>(null), W: Record<string, string> = { critical: 'Critical', high: 'High', warning: 'Warning', info: 'Information' }
  useEffect(() => { if (r.data) setV(Object.fromEntries(r.data.events.map((e: any) => [e.key, e.level]))) }, [r.data])
  if (!v) return r.error ? <ErrorBox message={r.error} /> : null
  return <Card title="How serious each alert is" info={'This sets the colour and the order of the alerts on Home. A plant figure that is only a little outside its band counts one level lower.'}>
    <ul className="divide-y divide-line">{r.data.events.map((e: any) => <li key={e.key}><label className="py-2.5 flex items-center gap-4 text-sm text-soft"><span className="flex-1">{e.label}</span><Select disabled={!admin} value={v[e.key]} onChange={x => setV({ ...v, [e.key]: x.target.value })} className="w-36">{r.data.levels.map((l: string) => <option key={l} value={l}>{W[l]}</option>)}</Select></label></li>)}</ul>
    {admin && <div className="flex gap-2 mt-4"><Btn onClick={() => run(() => api('/api/settings/severity', { method: 'PUT', body: { levels: v } }), 'Alert levels saved.')}>Save levels</Btn><Btn kind="ghost" onClick={() => setV(Object.fromEntries(r.data.events.map((e: any) => [e.key, e.default])))}>Reset to defaults</Btn></div>}</Card>
}

/** Days on which no plant runs. Plans and approvals leave them out of the capacity. */
function Calendar({ admin, run }: { admin: boolean; run: (f: () => Promise<any>, ok: string) => void }) {
  const c = useFetch<any>('/api/calendar'), [d, setD] = useState('')
  if (!c.data) return c.error ? <ErrorBox message={c.error} /> : null
  const days: string[] = c.data.closed, save = (l: string[]) => run(async () => { await api('/api/calendar', { method: 'PUT', body: { closed: l } }); setD(''); c.reload() }, 'Calendar saved. Plans use it from now on.')
  return <Card title="Production calendar"><p className="text-sm text-soft">Plants run {c.data.week}. Add public holidays and planned shutdowns, so that no plan counts on those days. None are assumed.</p>
    {days.length > 0 ? <ul className="flex flex-wrap gap-2 mt-3">{days.map(x => <li key={x} className="rounded-full border border-line bg-card2 pl-4 pr-1 py-1 text-sm text-soft flex items-center gap-2">{day(x)}{admin && <button type="button" aria-label={`Remove ${day(x)}`} onClick={() => save(days.filter(y => y !== x))} className="h-7 w-7 rounded-full grid place-items-center hover:bg-brand/10 cursor-pointer">×</button>}</li>)}</ul> : <p className="text-sm text-muted mt-3">No closed days are entered.</p>}
    {admin && <div className="flex flex-wrap items-end gap-3 mt-4"><label className="text-xs text-muted flex flex-col gap-1.5">Closed day<Input type="date" value={d} onChange={e => setD(e.target.value)} /></label><Btn disabled={!d || days.includes(d)} onClick={() => save([...days, d])}>Add closed day</Btn></div>}</Card>
}

export default function SettingsPage() {
  const { refreshDatasets } = useApp()
  const me = useMe(), admin = me.actions.includes('admin')
  const w = useFetch<any>('/api/settings/weights')
  const m = useFetch<any>('/api/settings/methodology')
  const auth = useFetch<any>('/api/auth/status')
  const [vals, setVals] = useState<Record<string, number>>({})
  const [msg, setMsg] = useState(''); const [err, setErr] = useState('')
  const [token, setToken] = useState(getToken())
  useEffect(() => { if (w.data) setVals(w.data.weights) }, [w.data])
  const { hash } = useLocation(), { t } = useWords()
  useEffect(() => { if (w.data && ['#account', '#password'].includes(hash)) document.getElementById('account')?.scrollIntoView({ block: 'start' }) }, [hash, !w.data])
  if (!w.data) return w.error ? <ErrorBox message={w.error} /> : <Spinner />
  const total = Object.values(vals).reduce((a, b) => a + (Number(b) || 0), 0)
  const run = async (f: () => Promise<any>, ok: string) => { try { setErr(''); setMsg(''); await f(); setMsg(ok) } catch (e: any) { setErr(e.message) } }
  return (
    <div className="max-w-5xl space-y-5">
      <PageTitle className="" />
      {err && <ErrorBox message={err} />}{msg && <div className="text-sm text-good bg-good/15 border border-good/30 rounded-xl px-3 py-2">{msg}</div>}
      {me.controlled && <div id="account" className="scroll-mt-28"><Card title={me.name} action={<Btn kind="ghost" onClick={signOut}>Log Out</Btn>}><p className="text-sm text-soft">{me.role}{me.plant_names ? `, for ${me.plant_names.join(', ')}` : ''}. You can see {me.data.join(', ')}.</p><Password /></Card></div>}
      <Card title="Display"><div className="grid sm:grid-cols-2 gap-5 max-w-2xl"><Pick k="view" label={t('view')} xs={[['simple', t('simple')], ['full', t('full')]]} /><Pick k="size" label={t('size')} xs={[['normal', t('n_')], ['big', t('big')], ['huge', t('huge')]]} /></div></Card>
      {admin && <><AccessSettings /><System /></>}
      <Calendar admin={admin} run={run} />
      <Card title="Scoring weights" info={'Choose how much each category counts toward the overall plant score. Weights do not have to add up to 100; they are re-balanced automatically. A category with weight 0 is ignored. Rankings update immediately after saving.'}>
        
        <table className="w-full"><tbody>{Object.keys(w.data.defaults).map(k => <tr key={k}><td className="w-56">{w.data.labels[k]}</td>
          <td><input type="range" min={0} max={100} value={vals[k] ?? 0} onChange={e => setVals({ ...vals, [k]: Number(e.target.value) })} className="w-full" aria-label={w.data.labels[k]} /></td>
          <td className="w-24"><Input type="number" aria-label={`${w.data.labels[k]}, exact value`} min={0} max={100} className="w-20" value={vals[k] ?? 0} onChange={e => setVals({ ...vals, [k]: Number(e.target.value) })} /></td>
          <td className="w-20 text-muted text-xs">{total > 0 ? ((vals[k] || 0) / total * 100).toFixed(1) : 0}% effective</td></tr>)}</tbody></table>
        {admin && <div className="flex gap-2 mt-3"><Btn onClick={() => run(() => api('/api/settings/weights', { method: 'PUT', body: { weights: vals } }).then(r => setVals(r.weights)), 'Weights saved.')} disabled={total <= 0}>Save weights</Btn>
          <Btn kind="ghost" onClick={() => setVals(w.data.defaults)}>Reset to defaults</Btn></div>}
      </Card>
      <Rules admin={admin} run={run} />
      <Severity admin={admin} run={run} />
      {admin && <><Card title="Admin token">
        <p className="text-sm text-soft mb-2">{auth.data?.write_protected ? 'This server requires an admin token for uploads, imports, master-data edits and settings changes.' : 'This server has no ADMIN_TOKEN set, so write actions are open. Set ADMIN_TOKEN in the backend environment before sharing the app.'}</p>
        <div className="flex gap-2"><Input type="password" placeholder="Admin token" value={token} onChange={e => setToken(e.target.value)} /><Btn kind="ghost" onClick={() => { localStorage.setItem('gmi_admin_token', token); setMsg('Token stored in this browser.') }}>Save token</Btn></div>
      </Card>
      <Card title="Demo environment" info={'Regenerates the two simulated datasets from the fixed seed. Datasets you uploaded are not touched.'}>
        
        <Btn kind="danger" onClick={() => confirm('Delete and regenerate the simulated demo datasets?') && run(() => api('/api/admin/reset-demo', { method: 'POST', body: {} }).then(refreshDatasets), 'Demo datasets regenerated.')}>Reset demo data</Btn>
      </Card></>}
      {m.data && <Card title={`Methodology, version ${m.data.version}`}><ul className="list-disc ml-4 text-sm text-soft mb-3">{m.data.rules.map((r: string) => <li key={r}>{r}</li>)}</ul>
        <table className="w-full"><thead><tr><th>Category</th><th>Metric</th><th>Definition</th></tr></thead><tbody>{Object.values(m.data.categories).flatMap((c: any) => c.metrics.map((x: any) => <tr key={x.key}><td>{c.label}</td><td>{x.label}</td><td className="text-xs text-muted">{x.definition} Score bands: {x.band_x.map((b: number, i: number) => `${b}→${x.band_score[i]}`).join(', ')}</td></tr>))}</tbody></table></Card>}
    </div>)
}
