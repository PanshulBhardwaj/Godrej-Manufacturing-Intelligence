import { Link } from 'react-router-dom'
import { AlertTriangle, CheckCircle2, CircleHelp, Clock3, Equal } from 'lucide-react'
import { dayIn } from '../prefs'

/** Colour, icon and word together. One meaning for each colour in the whole app. */
export const TONE: Record<string, { text: string; box: string; dot: string; word: 'crit' | 'high' | 'warn' | 'recd' | 'info' | 'ok' | 'none' }> = {
  critical: { text: 'text-bad', box: 'border-bad/45 bg-bad/10', dot: 'bg-bad', word: 'crit' }, warning: { text: 'text-warn', box: 'border-warn/40 bg-warn/10', dot: 'bg-warn', word: 'warn' },
  high: { text: 'text-[#ffa56b]', box: 'border-[#ff8a3d]/45 bg-[#ff8a3d]/10', dot: 'bg-[#ff8a3d]', word: 'high' },
  recommendation: { text: 'text-[#bcaaff]', box: 'border-purple/45 bg-purple/10', dot: 'bg-purple', word: 'recd' }, info: { text: 'text-[#7cc4ff]', box: 'border-[#4dc3ff]/40 bg-[#4dc3ff]/10', dot: 'bg-[#4dc3ff]', word: 'info' },
  good: { text: 'text-good', box: 'border-good/40 bg-good/10', dot: 'bg-good', word: 'ok' }, none: { text: 'text-muted', box: 'border-line', dot: 'bg-white/40', word: 'none' },
}

/** How old the records behind a decision are. Always shown: green only when they are current. */
export function DataAge({ f, className = '', short }: { f: any; className?: string; short?: boolean }) {
  if (!f) return null
  const old = f.state !== 'current', I = old ? AlertTriangle : CheckCircle2
  return <p data-age={f.state} className={`flex items-start gap-2 text-sm ${old ? 'text-warn' : 'text-good'} ${className}`}><I size={16} className="mt-0.5 shrink-0" aria-hidden /><span>{short && f.to ? `Based on records up to ${dayIn(f.to, 'en')}, ${f.days_old} days old.` : f.text}{!short && old && f.to && ' Costs, speeds and rejects in this plan come from that time.'}</span></p>
}

const MARK: Record<string, [any, string, string]> = { verified: [CheckCircle2, 'text-good', 'Checked'], estimated: [Clock3, 'text-warn', 'Estimated'], conditional: [Clock3, 'text-warn', 'On a condition'], not_verified: [CircleHelp, 'text-warn', 'Not verified'] }
/** What was really checked for a plan, and what was not. */
export function Checks({ items }: { items?: any[] }) {
  if (!items?.length) return null
  return <ul data-checks className="grid gap-x-8 gap-y-3 sm:grid-cols-2 text-sm">{items.map(c => { const [I, tone, word] = MARK[c.status] ?? MARK.not_verified; return <li key={c.key} className="flex gap-2.5"><I size={17} className={`mt-0.5 shrink-0 ${tone}`} aria-hidden /><span><span className="text-ink">{c.label}</span> <span className={tone}>{word}</span><span className="block text-muted">{c.text}</span></span></li> })}</ul>
}

/** The plan that was reviewed beside the plan of today. */
export function Changes({ items }: { items?: any[] | null }) {
  if (!items?.length) return null
  return <section role="alert" data-changes className="rounded-2xl border border-warn/45 bg-warn/10 p-4"><h3 className="font-medium text-warn flex items-center gap-2"><Equal size={17} aria-hidden />The plan changed. Compare it, then decide again</h3>
    <div className="overflow-x-auto mt-2"><table className="w-full"><thead><tr><th scope="col">What</th><th scope="col">Plan you reviewed</th><th scope="col">Plan now</th></tr></thead><tbody>{items.map(c => <tr key={c.what}><th scope="row" className="!text-sm !text-soft !font-normal">{c.what}</th><td className="text-muted">{c.before}</td><td className={c.material ? 'text-ink font-medium' : 'text-soft'}>{c.after}</td></tr>)}</tbody></table></div></section>
}

/** Exactly what approving an order does, and what it does not do. */
export const Effect = ({ plan, title }: { plan: string; title: string }) => <div className="text-sm text-soft"><p className="text-ink">Approving this plan reserves plant capacity: {plan}.</p><p className="mt-1">It does not start production, buy material, send anything to the customer or change another system. A person still has to release the work for {title}. Where lines and materials are set up, their time and stock are set aside too. You can cancel the order later, and everything is free again.</p></div>

/** The same order already waits for a decision. */
export function Duplicate({ found, reference, setReference, separate, close, busy }: { found: any; reference: string; setReference: (v: string) => void; separate: () => void; close: () => void; busy?: boolean }) {
  const o = found.existing[0]
  return <section role="alert" data-duplicate className="w-full rounded-2xl border border-warn/45 bg-warn/10 p-4 text-sm"><p className="text-warn font-medium">The same order is already waiting for approval</p><p className="text-soft mt-1">Order {o.id}, saved on {dayIn(o.created_at, 'en')}{o.note ? ` (${o.note})` : ''}, has the same product, city, quantity and date.</p>
    <div className="flex flex-wrap items-end gap-3 mt-3"><Link to={`/approvals?focus=order${o.id}`} className="press solid rounded-full px-5 py-2.5 font-medium">Open order {o.id}</Link>
      <label className="flex flex-col gap-1 text-muted">Customer or reference of the separate order<input className="rounded-xl bg-black/30 border border-line px-3 py-2 text-ink" value={reference} maxLength={200} onChange={e => setReference(e.target.value)} /></label>
      <button type="button" disabled={busy || !reference.trim()} onClick={separate} className="press glass rounded-full px-5 py-2.5 text-ink cursor-pointer disabled:opacity-50">Save as a separate order</button><button type="button" onClick={close} className="text-soft underline px-2 py-2.5 cursor-pointer">Cancel</button></div></section>
}
