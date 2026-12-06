import { useEffect, useState } from 'react'
import { useApp } from '../ctx'
import { Btn, Card, ErrorBox, Input, Spinner } from '../components/ui'
import { api, getToken, useFetch } from '../lib'

export default function SettingsPage() {
  const { refreshDatasets } = useApp()
  const w = useFetch<any>('/api/settings/weights')
  const m = useFetch<any>('/api/settings/methodology')
  const auth = useFetch<any>('/api/auth/status')
  const [vals, setVals] = useState<Record<string, number>>({})
  const [msg, setMsg] = useState(''); const [err, setErr] = useState('')
  const [token, setToken] = useState(getToken())
  useEffect(() => { if (w.data) setVals(w.data.weights) }, [w.data])
  if (!w.data) return w.error ? <ErrorBox message={w.error} /> : <Spinner />
  const total = Object.values(vals).reduce((a, b) => a + (Number(b) || 0), 0)
  const run = async (f: () => Promise<any>, ok: string) => { try { setErr(''); setMsg(''); await f(); setMsg(ok) } catch (e: any) { setErr(e.message) } }
  return (
    <div className="max-w-3xl space-y-4">
      <h1 className="font-display text-[2rem] leading-tight text-ink">Settings</h1>
      {err && <ErrorBox message={err} />}{msg && <div className="text-sm text-good bg-good/15 border border-good/30 rounded-xl px-3 py-2">{msg}</div>}
      <Card title="Scoring weights">
        <p className="text-sm text-soft mb-3">Choose how much each category counts toward the overall plant score. Weights do not have to add up to 100; they are re-balanced automatically. A category with weight 0 is ignored. Rankings update immediately after saving.</p>
        <table className="w-full"><tbody>{Object.keys(w.data.defaults).map(k => <tr key={k}><td className="w-56">{w.data.labels[k]}</td>
          <td><input type="range" min={0} max={100} value={vals[k] ?? 0} onChange={e => setVals({ ...vals, [k]: Number(e.target.value) })} className="w-full" aria-label={w.data.labels[k]} /></td>
          <td className="w-24"><Input type="number" min={0} max={100} className="w-20" value={vals[k] ?? 0} onChange={e => setVals({ ...vals, [k]: Number(e.target.value) })} /></td>
          <td className="w-20 text-muted text-xs">{total > 0 ? ((vals[k] || 0) / total * 100).toFixed(1) : 0}% effective</td></tr>)}</tbody></table>
        <div className="flex gap-2 mt-3"><Btn onClick={() => run(() => api('/api/settings/weights', { method: 'PUT', body: { weights: vals } }).then(r => setVals(r.weights)), 'Weights saved.')} disabled={total <= 0}>Save weights</Btn>
          <Btn kind="ghost" onClick={() => setVals(w.data.defaults)}>Reset to defaults</Btn></div>
      </Card>
      <Card title="Admin access">
        <p className="text-sm text-soft mb-2">{auth.data?.write_protected ? 'This server requires an admin token for uploads, imports, master-data edits and settings changes.' : 'This server has no ADMIN_TOKEN set, so write actions are open. Set ADMIN_TOKEN in the backend environment before sharing the app.'}</p>
        <div className="flex gap-2"><Input type="password" placeholder="Admin token" value={token} onChange={e => setToken(e.target.value)} /><Btn kind="ghost" onClick={() => { localStorage.setItem('gmi_admin_token', token); setMsg('Token stored in this browser.') }}>Save token</Btn></div>
      </Card>
      <Card title="Demo environment">
        <p className="text-sm text-soft mb-2">Regenerates the two simulated datasets from the fixed seed. Datasets you uploaded are not touched.</p>
        <Btn kind="danger" onClick={() => confirm('Delete and regenerate the simulated demo datasets?') && run(() => api('/api/admin/reset-demo', { method: 'POST', body: {} }).then(refreshDatasets), 'Demo datasets regenerated.')}>Reset demo data</Btn>
      </Card>
      {m.data && <Card title="Methodology"><ul className="list-disc ml-4 text-sm text-soft mb-3">{m.data.rules.map((r: string) => <li key={r}>{r}</li>)}</ul>
        <table className="w-full"><thead><tr><th>Category</th><th>Metric</th><th>Definition</th></tr></thead><tbody>{Object.values(m.data.categories).flatMap((c: any) => c.metrics.map((x: any) => <tr key={x.key}><td>{c.label}</td><td>{x.label}</td><td className="text-xs text-muted">{x.definition} Score bands: {x.band_x.map((b: number, i: number) => `${b}→${x.band_score[i]}`).join(', ')}</td></tr>))}</tbody></table></Card>}
    </div>)
}
