import { useEffect, useId, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { ChevronDown, HelpCircle, X } from 'lucide-react'
import { WORDS, helpFor } from '../help'
import { useMe } from './session'

const read = (k: string) => { try { return localStorage.getItem(k) } catch { return null } }
const write = (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* private window: it is only a convenience */ } }
export const tips = { on: () => read('gmi_tips') !== 'off', set: (on: boolean) => { write('gmi_tips', on ? 'on' : 'off'); window.dispatchEvent(new Event('gmi-tips')) } }
export function useTips() { const [on, set] = useState(tips.on); useEffect(() => { const f = () => set(tips.on()); window.addEventListener('gmi-tips', f); return () => window.removeEventListener('gmi-tips', f) }, []); return on }

/** A word with a dotted line. Click it, or press Enter on it, to read what it means. */
export function Term({ k, children }: { k: string; children?: any }) {
  const [open, setOpen] = useState(false), id = useId(), box = useRef<HTMLSpanElement>(null), w = WORDS[k]
  useEffect(() => { if (!open) return; const f = (e: any) => { if (e.key === 'Escape' || (e.type === 'pointerdown' && !box.current?.contains(e.target))) setOpen(false) }; document.addEventListener('keydown', f); document.addEventListener('pointerdown', f); return () => { document.removeEventListener('keydown', f); document.removeEventListener('pointerdown', f) } }, [open])
  if (!w) return <>{children}</>
  return <span ref={box} className="relative inline-block"><button type="button" aria-expanded={open} aria-controls={id} onClick={e => { e.preventDefault(); e.stopPropagation(); setOpen(!open) }} className="underline decoration-dotted decoration-muted underline-offset-4 cursor-help text-inherit">{children ?? w[0]}</button>
    {open && <span id={id} role="note" className="absolute left-0 top-full mt-2 z-30 w-64 max-w-[80vw] whitespace-normal text-left font-sans font-normal text-xs leading-relaxed text-soft sheet rounded-xl shadow-2xl p-3"><b className="block text-ink font-medium">{w[0]}</b>{w[1]}</span>}</span>
}

/** Under the menu on every page: what this page is for, how to use it, and the words it uses. */
export function PageHelp() {
  const { pathname } = useLocation(), on = useTips(), me = useMe(), h = helpFor(pathname), [open, setOpen] = useState(false)
  useEffect(() => setOpen(false), [pathname])
  if (!h || !on) return null
  const next = (h.next ?? []).filter(([to]) => me.pages.some(p => to.startsWith(p)))
  return <section aria-label="About this page" className="mt-4 rounded-2xl border border-line bg-card text-sm"><div className="flex items-center gap-3 px-4 py-2.5"><HelpCircle size={16} className="text-purple shrink-0" /><p className="flex-1 text-soft">{h.what}</p>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="text-accent whitespace-nowrap cursor-pointer inline-flex items-center gap-1">{open ? 'Close' : 'How to use it'}<ChevronDown size={14} className={`transition-transform ${open ? 'rotate-180' : ''}`} /></button><button type="button" aria-label="Hide these explanations on every page" title="Hide these explanations. You can switch them on again in the guide." onClick={() => tips.set(false)} className="text-muted hover:text-ink cursor-pointer p-1"><X size={14} /></button></div>
    {open && <div className="border-t border-line px-4 py-4 grid gap-6 md:grid-cols-2"><div><h2 className="font-medium text-ink">How to use it</h2><ol className="mt-2 space-y-1.5 list-decimal ml-4 text-soft">{h.steps.map(s => <li key={s}>{s}</li>)}</ol>{next.length > 0 && <p className="mt-3">{next.map(([to, l]) => <Link key={to} to={to} className="text-accent underline mr-4">{l}</Link>)}</p>}</div>
      <div><h2 className="font-medium text-ink">Words on this page</h2><dl className="mt-2 space-y-2">{h.words.map(k => <div key={k}><dt className="text-ink inline">{WORDS[k][0]}: </dt><dd className="text-muted inline">{WORDS[k][1]}</dd></div>)}</dl><Link to="/guide" className="inline-block mt-3 text-accent underline">All words and the guide</Link></div></div>}</section>
}

/** Once, for somebody who opens the app for the first time. */
export function Welcome() {
  const me = useMe(), [seen, setSeen] = useState(() => read('gmi_welcome') === 'done')
  if (seen) return null
  const done = () => { write('gmi_welcome', 'done'); setSeen(true) }
  const go = ([['/rankings', 'See which plant does best', 'Click a score to see what it is made of'], ['/ask', 'Ask a question', 'In your own words, answered from the records'], ['/automations?tab=all', 'Let the app look for problems', 'Press Run now and you are taken to the result']] as const).filter(([to]) => me.pages.some(p => to.startsWith(p)))
  return <section aria-label="Welcome" className="rounded-3xl border border-purple/50 bg-purple/[.08] p-6 mb-5"><div className="flex items-start gap-4"><div className="flex-1"><h2 className="font-display text-[1.7rem] leading-tight text-ink">Welcome{me.controlled ? `, ${me.name}` : ''}. New here?</h2><p className="text-sm text-soft mt-1 max-w-2xl">This app reads the records of your plants, shows what is going on, and suggests what to do. It never acts by itself: a person decides. Three good places to start:</p></div><button type="button" aria-label="Close the welcome" onClick={done} className="p-1 text-muted hover:text-ink cursor-pointer"><X size={18} /></button></div>
    <ul className="grid sm:grid-cols-3 gap-3 mt-4">{go.map(([to, t, d]) => <li key={to}><Link to={to} onClick={done} className="block h-full rounded-2xl border border-line bg-black/30 hover:border-white/40 p-4"><span className="block text-sm font-medium text-ink">{t}</span><span className="block text-xs text-muted mt-1">{d}</span></Link></li>)}</ul>
    <div className="mt-4 flex flex-wrap gap-4 text-sm"><Link to="/guide" onClick={done} className="text-accent underline">Open the guide</Link><button type="button" onClick={done} className="text-muted underline cursor-pointer">I know my way around</button></div></section>
}
