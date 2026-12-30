import { Component, PointerEvent, ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { Check, ChevronDown, CircleDashed, Clock, Eye, IndianRupee, Package, ShieldCheck, Square, TriangleAlert, Volume2, Wrench } from 'lucide-react'
import { useApp } from '../ctx'
import { usePrefs, useWords, Word } from '../prefs'
import { useFetch } from '../lib'
import { C } from '../theme'

export type Light = 'good' | 'watch' | 'help' | 'none'
const L: Record<Light, [any, string, string]> = { good: [Check, 'border border-good/35 bg-good/5 text-good', 'text-good'], watch: [Eye, 'border border-warn/35 bg-warn/5 text-warn', 'text-warn'], help: [TriangleAlert, 'border border-bad/35 bg-bad/5 text-bad', 'text-bad'], none: [CircleDashed, 'border border-brand/25 text-muted', 'text-muted'] }
/** Colour, shape and word together, so nobody has to rely on the colour alone. */
export const Lamp = ({ l, big }: { l: Light; big?: boolean }) => { const [I, c] = L[l]; return <span aria-hidden className={`grid place-items-center rounded-full shrink-0 ${c} ${big ? 'h-14 w-14' : 'h-9 w-9'}`} ><I size={big ? 26 : 17} strokeWidth={1.8} /></span> }
export const LampWord = ({ l }: { l: Light }) => { const { t } = useWords(); return <span className={`font-medium ${L[l][2]}`}>{t(l)}</span> }
export const AREA: Record<string, any> = { delivery: Clock, quality: ShieldCheck, machines: Wrench, cost: IndianRupee, output: Package }

/** Reads the page aloud with the voice built into the browser. */
export function Listen({ text }: { text: string[] }) {
  const { lang, t } = useWords(), [on, setOn] = useState(false), can = typeof speechSynthesis !== 'undefined'
  useEffect(() => () => { if (can) speechSynthesis.cancel() }, [])
  useEffect(() => { if (can) speechSynthesis.cancel(); setOn(false) }, [lang])
  if (!can) return null
  const go = () => {
    speechSynthesis.cancel()
    if (on) { setOn(false); return }
    const u = new SpeechSynthesisUtterance(text.filter(Boolean).join('. ')); u.lang = lang === 'hi' ? 'hi-IN' : 'en-IN'; u.rate = .92; u.onend = u.onerror = () => setOn(false)
    const v = speechSynthesis.getVoices().find(x => x.lang.replace('_', '-').startsWith(lang === 'hi' ? 'hi' : 'en-IN')); if (v) u.voice = v
    setOn(true); speechSynthesis.speak(u)
  }
  return <button type="button" onClick={go} aria-pressed={on} className="press glass rounded-full px-5 py-3 inline-flex items-center gap-2 text-soft cursor-pointer">{on ? <Square size={18} /> : <Volume2 size={18} />}{t(on ? 'stop' : 'listen')}</button>
}

/** A picture of "14 of every 100". Counting dots needs no arithmetic. */
export function Dots({ n, per, color = C.bad, label }: { n: number; per: number; color?: string; label: string }) {
  const cols = per === 1000 ? 40 : 10, rows = per / cols, hit = Math.round(n), s = per === 1000 ? 8 : 20, r = per === 1000 ? 2.9 : 7.6
  return <svg viewBox={`0 0 ${cols * s} ${rows * s}`} role="img" aria-label={label} className="w-full h-auto">{Array.from({ length: per }, (_, i) => <circle key={i} cx={(i % cols) * s + s / 2} cy={Math.floor(i / cols) * s + s / 2} r={r} fill={i < hit ? color : C.track} />)}</svg>
}

export const Bar = ({ label, share, strong, right }: { label: ReactNode; share: number; strong?: string; right?: ReactNode }) => <div><div className="flex justify-between gap-4 text-[1.0625rem]"><span className="text-ink">{label}</span><span className="text-soft tabular-nums whitespace-nowrap">{right}</span></div>
  <div className="mt-1.5 h-3 rounded-full bg-brand/10 overflow-hidden"><div className={`h-full rounded-full ${strong ?? 'bg-brand'}`} style={{ width: `${Math.max(1.5, Math.min(100, share))}%` }} /></div></div>

/** Pages that are mostly figures start with one or two sentences in the simple view. Everything else stays one press away. */
const HEAVY: Record<string, string | null> = { '/rankings': 'rankings', '/products': 'products', '/root-cause': 'root-cause', '/demand': 'demand', '/manpower': 'manpower', '/profit': 'profit' }
export function Short({ children }: { children: ReactNode }) {
  const { pathname, search } = useLocation(), { view } = usePrefs(), { lang, t } = useWords(), { datasetId } = useApp(), key = HEAVY[pathname]
  const [open, setOpen] = useState(false)
  useEffect(() => setOpen(new URLSearchParams(search).has('details') || /tab=/.test(search)), [pathname])
  const on = view === 'simple' && !!key, d = useFetch<any>(on && datasetId ? `/api/simple/page/${key}?dataset_id=${datasetId}&lang=${lang}` : null)
  if (!on) return <>{children}</>
  if (key === 'rankings') return <><PlainTitle /><Compare /><div className="mt-5 flex flex-wrap items-center gap-3"><button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="press rounded-xl outline-btn font-medium px-6 py-3 inline-flex items-center gap-2 cursor-pointer">{t(open ? 'hide' : 'details')}<ChevronDown size={18} className={`transition-transform ${open ? 'rotate-180' : ''}`} /></button>{d.data && <Listen text={d.data.lines} />}{lang === 'hi' && <p className="text-sm text-muted">{t('en_only')}</p>}</div>{open && <div className="mt-8 again">{children}</div>}</>
  return <><PlainTitle /><section aria-label={t('in_short')} className="glass rounded-panel p-6 md:p-7">
    {d.error ? <p className="text-soft">{d.error}</p> : !d.data ? <p className="text-muted" role="status">…</p> : <ul className="space-y-3">{d.data.lines.map((x: string, i: number) => <li key={x} className={i ? 'text-lg text-soft' : 'font-display text-lead text-ink'}>{x}</li>)}</ul>}
    <div className="mt-6 flex flex-wrap gap-3"><button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="press rounded-xl solid font-medium px-6 py-3 inline-flex items-center gap-2 cursor-pointer">{t(open ? 'hide' : 'details')}<ChevronDown size={18} className={`transition-transform ${open ? 'rotate-180' : ''}`} /></button>{d.data && <Listen text={d.data.lines} />}</div>
    {lang === 'hi' && <p className="text-sm text-muted mt-4">{t('en_only')}</p>}</section>
    {open && <div className="mt-8 again">{children}</div>}</>
}
import { PLACES } from '../prefs'
import Compare from './compare'
import { Chromatic, Lens } from './glass'
import { PageTitle } from './page'
export function PlainTitle() {
  const { pathname } = useLocation(), { lang } = useWords(), p = PLACES.find(([to]) => to === pathname)
  return p ? <PageTitle>{lang === 'hi' ? p[3] : p[2]}</PageTitle> : null
}

export const Back = ({ to, children }: { to: string; children?: ReactNode }) => { const { t } = useWords(); return <Link to={to} className="press inline-flex items-center gap-1 text-accent py-2 pr-3 mb-2 text-lg">‹ {children ?? t('back')}</Link> }
export const areaWord = (a: string) => `a_${a}` as Word

/** A fault in one page must never take the menu away. */
export class Safe extends Component<{ children: ReactNode; at: string }, { bad: boolean }> {
  state = { bad: false }
  static getDerivedStateFromError() { return { bad: true } }
  componentDidUpdate(p: { at: string }) { if (p.at !== this.props.at && this.state.bad) this.setState({ bad: false }) }
  render() { return this.state.bad ? <div role="alert" className="glass rounded-panel p-8 max-w-xl mx-auto text-center"><p className="font-display text-section text-ink">This page could not be shown.</p><p className="text-soft mt-2">Your records are safe. Try again, or choose another page.</p><button type="button" onClick={() => location.reload()} className="press rounded-xl solid font-medium px-6 py-3 mt-5 cursor-pointer">Try again</button></div> : this.props.children }
}

/** The menu. One piece of ivory marks the open page and moves to the next one. */
export function SlideNav({ tabs, on, className, item, mark }: { mark?: string; tabs: { to: string; label: string; I?: any; dot?: string }[]; on: string; className: string; item: string }) {
  const nav = useRef<HTMLElement>(null), glass = useRef<HTMLSpanElement>(null), lens = useRef<Lens | null>(null), was = useRef(''), back = useRef(() => {})
  useLayoutEffect(() => {
    const l = lens.current ??= new Lens(glass.current!)
    const find = back.current = () => { const a = nav.current?.querySelector<HTMLElement>('[aria-current=page]'); l.go(a?.offsetWidth ? { x: a.offsetLeft, y: a.offsetTop, w: a.offsetWidth, h: a.offsetHeight } : null, was.current === on); was.current = on }
    find()
    const o = new ResizeObserver(find); if (nav.current) { o.observe(nav.current); nav.current.querySelectorAll('a').forEach(a => o.observe(a)) }
    return () => o.disconnect()
  }, [on, tabs.map(t => t.label).join()])
  useEffect(() => () => lens.current?.stop(), [])
  // With a mouse the lens leaves when the button goes down, before the new page is built. If the click does not follow, it comes back.
  const leave = (e: PointerEvent<HTMLElement>) => {
    const a = (e.target as HTMLElement).closest('a'); if (!a || e.button || e.pointerType !== 'mouse' || e.ctrlKey || e.metaKey || e.shiftKey) return
    lens.current?.go({ x: a.offsetLeft, y: a.offsetTop, w: a.offsetWidth, h: a.offsetHeight }); const end = new AbortController(), over = () => { end.abort(); setTimeout(() => back.current(), 60) }; addEventListener('pointerup', over, { signal: end.signal }); addEventListener('pointercancel', over, { signal: end.signal })      // cancelled when a drag begins
  }
  return <nav ref={nav} aria-label="Main" data-tour={mark} className={className} onPointerDown={leave}><span ref={glass} aria-hidden data-lens className="lens-glass absolute left-0 top-0 rounded-full pointer-events-none" />
    {tabs.map(({ to, label, I, dot }) => <Link key={to} to={to} aria-current={on === to ? 'page' : undefined} className={`press relative isolate z-10 flex items-center rounded-full ${item} ${on === to ? 'text-brand font-semibold' : 'text-soft font-medium hover:text-ink hover:bg-brand/5'}`}>{to === '/home' && <Chromatic on />}{I && <I size={20} strokeWidth={1.7} aria-hidden />}<span className="truncate max-w-full">{label}</span>{dot && <span className={`text-xs tabular-nums ${I ? 'absolute top-0.5 right-1.5' : ''} ${on === to ? 'text-brand' : 'text-warn'}`}><span aria-hidden>{dot}</span></span>}</Link>)}</nav>
}

/** A new page appears softly. The first one is simply there. */
export function Glide({ children }: { children: ReactNode }) {
  const { pathname } = useLocation(), first = useRef(pathname), moved = useRef(false)
  if (first.current !== pathname) moved.current = true
  return <div key={pathname} className={moved.current ? 'glide' : undefined}>{children}</div>
}
