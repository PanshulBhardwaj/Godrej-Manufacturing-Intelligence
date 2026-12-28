import { ReactNode, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { CheckCheck, Check, ChevronDown, CircleDashed, CircleHelp, Download, FileSearch, Minus, Shuffle, TrendingDown, TrendingUp } from 'lucide-react'
import { useApp } from '../ctx'
import { api, day, download, fmt, inr, pct, shortPlant, useFetch } from '../lib'
import { useMe } from './session'
import { Badge, Btn, Drawer, ErrorBox, Spinner } from './ui'

export const SUBJECT: Record<string, { t: string; short: string; unit: string; one: string; dig: number }> = {
  downtime: { t: 'Machine downtime', short: 'Downtime', unit: 'hours', one: 'of planned hours', dig: 1 }, delivery: { t: 'Late orders', short: 'Late orders', unit: 'orders', one: 'of orders', dig: 1 }, quality: { t: 'Rejected units', short: 'Rejects', unit: 'units', one: 'of units made', dig: 2 },
}
export const amt = (d: string, v: any) => v == null ? '–' : `${fmt(v)} ${SUBJECT[d]?.unit ?? ''}`
export const range = (a: any, b: any) => b == null ? 'cannot be calculated' : Math.abs(b - a) < 1 ? inr(b) : `${inr(a)} to ${inr(b)}`

const LEVEL: Record<string, [any, string]> = { confirmed: [CheckCheck, 'border-[#4dc3ff]/40 bg-[#4dc3ff]/10 text-[#8ad8ff]'], strong: [Check, 'border-[#4dc3ff]/30 bg-[#4dc3ff]/5 text-[#8ad8ff]'], possible: [CircleHelp, 'border-warn/35 bg-warn/10 text-warn'], correlation: [Shuffle, 'border-line bg-card2 text-soft'], insufficient: [Minus, 'border-line bg-card2 text-muted'], unknown: [CircleDashed, 'border-line bg-card2 text-muted'] }
/** How sure we are. An icon and words, never colour alone. */
export function Level({ k, label }: { k: string; label: string }) {
  const [I, c] = LEVEL[k] ?? LEVEL.unknown
  return <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs whitespace-nowrap ${c}`}><I size={12} aria-hidden />{label}</span>
}
const PRI: Record<string, ['red' | 'amber' | 'slate', string]> = { high: ['red', 'High priority'], medium: ['amber', 'Medium priority'], low: ['slate', 'Low priority'] }
export const Priority = ({ p }: { p: string }) => <Badge tone={PRI[p]?.[0] ?? 'slate'}>{PRI[p]?.[1] ?? p}</Badge>

export function Trend({ t, none = 'too few weeks' }: { t: any; none?: string }) {
  if (!t) return <span className="text-dim text-xs">{none}</span>
  const I = t.word === 'better' ? TrendingDown : t.word === 'worse' ? TrendingUp : Minus
  return <span className={`inline-flex items-center gap-1 text-xs ${t.word === 'better' ? 'text-good' : t.word === 'worse' ? 'text-bad' : 'text-muted'}`} title={`Latest 28 days ${pct(t.now, 2)}, the 28 days before ${pct(t.before, 2)}`}><I size={13} aria-hidden />{t.word === 'steady' ? 'no clear change' : `${t.word}, ${t.change > 0 ? '+' : '−'}${Math.abs(t.change * 100).toFixed(0)}%`}</span>
}

const HEAD: Record<string, string> = { ref: 'ID', start_at: 'Start', end_at: 'End', minutes: 'Minutes', units_lost: 'Units not made', recorded_cost: 'Recorded cost', production_order: 'Production order', reason_text: 'Text in the file', created_on: 'Ordered', promised_on: 'Promised', dispatched_on: 'Dispatched', delivered_on: 'Delivered', days_late: 'Days late', inspected_at: 'Inspected', reworked: 'Rework', scrapped: 'Scrap', failure: 'Part that failed' }
const name = (c: string) => HEAD[c] ?? c[0].toUpperCase() + c.slice(1)
export type Look = { kind: string; title: string; q: Record<string, any> }

/** The stored rows behind a figure, each with the file and the row it came from. */
export function Records({ look, onClose }: { look: Look | null; onClose: () => void }) {
  const { datasetId } = useApp(), [off, setOff] = useState(0), [err, setErr] = useState('')
  const p = new URLSearchParams({ dataset_id: String(datasetId ?? '') })
  Object.entries(look?.q ?? {}).forEach(([k, v]) => v != null && v !== '' && v !== false && !(Array.isArray(v) && !v.length) && p.set(k, Array.isArray(v) ? v.join(',') : String(v)))
  const { data: d, error } = useFetch<any>(look ? `/api/root-cause/records/${look.kind}?${p}&limit=50&offset=${off}` : null)
  const close = () => { setOff(0); setErr(''); onClose() }
  return <Drawer open={!!look} onClose={close} title={look?.title ?? ''}>{(error || err) && <ErrorBox message={error || err} />}{!d ? !error && <Spinner /> : !d.total ? <p className="text-sm text-soft">There is no detailed record for this. Only the totals from production records are known. <Link className="text-accent underline" to="/data">Import records</Link></p> : <>
    <div className="flex items-center gap-3 flex-wrap text-sm text-soft"><span className="flex-1">{fmt(d.total)} records, {amt(d.kind, d.amount)}.</span><Btn kind="ghost" onClick={() => { setErr(''); download(`/api/root-cause/records/${look!.kind}?${p}&format=csv`).catch(e => setErr(e.message)) }}><Download size={14} />CSV</Btn></div>
    <div className="overflow-x-auto mt-4 rounded-xl border border-line"><table className="w-full"><thead><tr>{d.columns.map((c: string) => <th key={c} className="whitespace-nowrap">{name(c)}</th>)}<th>Source</th></tr></thead><tbody>{d.rows.map((r: any) => <tr key={r.id}>{d.columns.map((c: string) => <td key={c} className="whitespace-nowrap text-soft">{c === 'reason' ? r.reason ?? <span className="text-muted">{r.reason_state}</span> : typeof r[c] === 'boolean' ? (r[c] ? 'Yes' : 'No') : c === 'recorded_cost' && r[c] != null ? inr(r[c]) : typeof r[c] === 'number' ? fmt(r[c]) : c === 'plant' ? shortPlant(r[c]) : r[c] ?? <span className="text-dim">–</span>}</td>)}<td className="whitespace-nowrap text-xs text-muted">{r.source.file ? `${r.source.file}, row ${r.source.row}` : '–'}</td></tr>)}</tbody></table></div>
    {d.total > 50 && <div className="flex items-center gap-3 mt-3 text-sm text-soft"><Btn kind="ghost" disabled={!off} onClick={() => setOff(Math.max(0, off - 50))}>Newer</Btn><span>{fmt(off + 1)} to {fmt(Math.min(off + 50, d.total))}</span><Btn kind="ghost" disabled={off + 50 >= d.total} onClick={() => setOff(off + 50)}>Older</Btn></div>}</>}</Drawer>
}

/** A short list that still adds up: the largest reasons, the rest together, and always what has no reason. */
function short(rows: any[], n: number) {
  const k = rows.filter(r => r.known), u = rows.filter(r => !r.known), sum = (x: any[], f: string) => x.reduce((a, r) => a + (r[f] ?? 0), 0), one = (x: any[], reason: string, known: boolean) => !x.length ? [] : x.length === 1 && known ? x : [{ reason, known, reason_id: null, amount: sum(x, 'amount'), share: sum(x, 'share'), records: known ? null : sum(x, 'records') || null }]
  return [...k.slice(0, n), ...one(k.slice(n), `${k.length - n} other reasons`, true), ...one(u, 'No recorded reason', false)]
}

/** Reasons as bars. What has no reason is hatched and grey, and stays in the total. */
export function Reasons({ rows: all, pick, few }: { rows: any[]; kind?: string; pick?: (r: any) => void; few?: number }) {
  const rows = few ? short(all, few) : all
  const top = Math.max(1, ...rows.map(r => r.amount))
  if (!rows.length) return <p className="text-sm text-muted">Nothing on record for this selection.</p>
  return <ul className="space-y-1">{rows.map(r => { const can = pick && r.records, body = <><span className={`text-left ${r.known ? 'text-soft' : 'text-muted'}`}>{r.reason}</span><span className={`relative h-3 rounded bg-white/[.04] ${few ? 'order-last col-span-2' : 'order-last sm:order-none col-span-2 sm:col-span-1'} overflow-hidden`}><span className="absolute inset-y-0 left-0 rounded" style={{ width: `${Math.max(.6, r.amount / top * 100)}%`, background: r.known ? '#4d9fd6' : 'repeating-linear-gradient(45deg,#6b6b78 0 4px,#3a3a44 4px 8px)' }} /></span><span className="text-right text-ink whitespace-nowrap">{fmt(r.amount)} <span className="text-muted text-xs">{pct(r.share, 0)}</span></span></>
    const cls = `grid w-full grid-cols-[1fr_auto] ${few ? '' : 'sm:grid-cols-[13rem_1fr_7.5rem]'} gap-x-3 gap-y-1 items-center text-sm rounded-lg px-2 -mx-2 py-1.5`
    return <li key={r.reason}>{can ? <button type="button" title={`Open the ${fmt(r.records)} records`} onClick={() => pick!(r)} className={`${cls} hover:bg-white/[.05] cursor-pointer`}>{body}</button> : <div className={cls}>{body}</div>}</li> })}</ul>
}

/** One finding: what, how sure, what to do. Everything behind it opens on request. */
export function Finding({ x, see, q, first }: { x: any; see: (l: Look) => void; q?: string; first?: boolean }) {
  const [open, setOpen] = useState(!!first), [err, setErr] = useState(''), [busy, setBusy] = useState(false), nav = useNavigate(), may = useMe().actions.includes('investigate')
  const start = async () => { setBusy(true); setErr(''); try { const i = await api(`/api/investigations?${q}`, { body: { finding: x.key } }); nav(`/investigations/${i.id}`) } catch (e: any) { if (e.details?.id) nav(`/investigations/${e.details.id}`); else setErr(e.message) } finally { setBusy(false) } }
  const L = ({ t, children }: { t: string; children: ReactNode }) => <div><dt className="text-xs text-muted">{t}</dt><dd className="text-soft mt-0.5">{children}</dd></div>
  return <li className="py-4"><div className="flex items-start gap-x-4 gap-y-2 flex-wrap"><div className="flex-1 min-w-[16rem]"><h3 className="text-ink font-medium">{x.title}</h3><p className="text-sm text-soft mt-1">{x.text[0]}</p>
    <div className="flex items-center gap-2 flex-wrap mt-2"><Level k={x.status} label={x.status_label} />{x.priority && <Priority p={x.priority} />}{x.money?.high > 0 && <span className="text-xs text-muted">{range(x.money.low, x.money.high)}, estimate</span>}</div></div>
    <div className="flex items-center gap-2 flex-wrap">{x.investigation ? <Link to={`/investigations/${x.investigation.id}`} className="rounded-full border border-line bg-card2 px-4 py-2 text-sm hover:border-accent/50">Investigation {x.investigation.id}: {x.investigation.status_label.toLowerCase()}</Link> : q && may && <Btn kind="ghost" disabled={busy} onClick={start}><FileSearch size={14} />Investigate</Btn>}
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="inline-flex items-center gap-1 text-sm text-accent cursor-pointer">{open ? 'Less' : 'Evidence'}<ChevronDown size={14} className={`transition-transform duration-200 ${open ? 'rotate-180' : ''}`} /></button></div></div>
    {err && <div className="mt-2"><ErrorBox message={err} /></div>}
    {open && <div className="mt-3 rounded-2xl border border-line bg-black/20 p-4 text-sm"><dl className="grid md:grid-cols-2 gap-x-8 gap-y-4"><L t="Why this level">{x.why}</L><L t="Next step">{x.next}</L>{x.text.length > 1 && <L t="More from the records"><ul className="space-y-1">{x.text.slice(1).map((s: string) => <li key={s}>{s}</li>)}</ul></L>}<L t="Calculation"><ul className="space-y-1">{x.calculations.map((s: string) => <li key={s}>{s}</li>)}</ul></L>{x.baseline && <L t="Compared with">{x.baseline}</L>}
      {x.limits.length > 0 && <L t="Limits"><ul className="space-y-1">{x.limits.map((s: string) => <li key={s}>{s}</li>)}</ul></L>}{x.money?.high > 0 && <L t="Money">{x.money.inputs.join('; ')}<span className="block text-xs text-muted">{x.money.formula}. {x.money.kind_label}, {x.money.confidence} confidence. Not a saving.</span></L>}{x.parts && <L t={`Priority ${fmt(x.priority_score)} of 100`}><span className="text-xs">{Object.entries<number>(x.parts).map(([k, v]) => `${k} ${fmt(v)}`).join(', ')}</span></L>}</dl>
      <div className="flex items-center gap-4 flex-wrap mt-4 text-xs text-muted">{x.query && <button type="button" className="text-sm text-accent underline cursor-pointer" onClick={() => see({ kind: x.query.kind, title: x.title, q: { ...(x.from ? { date_from: x.from, date_to: x.to } : {}), ...x.query, kind: undefined } })}>Open the records</button>}<span>{fmt(x.records)} records, {day(x.from)} to {day(x.to)}</span></div></div>}</li>
}
