import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useLocation, useNavigate } from 'react-router-dom'
import { ArrowRight, Check, Compass } from 'lucide-react'
import { api } from '../lib'
import { useWords } from '../prefs'
import { SAY, Step, stepsFor, WELCOME } from '../tour'
import { Box, EDGE, line, place, round, crosses, scrollFor, sheet, strip, tidy } from '../tourplace'
import { useMe } from './session'

type Hole = Box & { r: number }
const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches, ease = (t: number) => t < .5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2, PAD = 10, MOVE = 430, HIDE = 150
const find = (mark: string) => [...document.querySelectorAll<HTMLElement>(`[data-tour="${mark}"]`)].find(e => e.getClientRects().length > 0)
const box = (e: HTMLElement): Hole => { const b = e.getBoundingClientRect(); return { x: b.left - PAD, y: b.top - PAD, w: b.width + 2 * PAD, h: b.height + 2 * PAD, r: (parseFloat(getComputedStyle(e).borderTopLeftRadius) || 8) + PAD } }
const view = () => ({ w: document.documentElement.clientWidth, h: innerHeight })
/** The page is ready when its first part stands and nothing in it is still loading. */
const ready = () => { const m = document.querySelector('main'); return !!m?.querySelector('h1') && m.getAttribute('aria-busy') !== 'true' && !m.querySelector('[role=status][aria-label=Loading]') }
const wide = (from: Hole | undefined, to: Hole, t: number): Hole => { const a = from ?? { x: to.x + to.w / 2, y: to.y + to.h / 2, w: 0, h: 0, r: to.r }, f = (p: number, q: number) => p + (q - p) * t; return { x: f(a.x, to.x), y: f(a.y, to.y), w: f(a.w, to.w), h: f(a.h, to.h), r: f(a.r, to.r) } }

/** Asks for the tour from the beginning, from any page. */
export const startTour = () => { window.dispatchEvent(new Event('gmi-tour')) }

/** The first tour: a welcome, then a light that goes from one part of Home to the next. The page behind it is `inert`: nothing in it can be pressed or changed until the tour is closed. */
export function Tour() {
  const me = useMe(), nav = useNavigate(), { pathname } = useLocation(), { lang } = useWords(), hi = lang === 'hi' ? 1 : 0, home = pathname === '/home'
  const [mode, setMode] = useState<null | 'welcome' | 'tour'>(null), [steps, setSteps] = useState<Step[]>([]), [at, setAt] = useState(0), [shown, setShown] = useState(false), [lit, setLit] = useState(false), [note, setNote] = useState(false), [asked, setAsked] = useState(0)
  const card = useRef<HTMLDivElement>(null), text = useRef<HTMLDivElement>(null), main = useRef<HTMLButtonElement>(null), dark = useRef<SVGPathElement>(null), rim = useRef<SVGPathElement>(null), glow = useRef<SVGPathElement>(null), wire = useRef<SVGPathElement>(null), dots = useRef<SVGPathElement>(null), sheetRef = useRef<HTMLDivElement>(null)
  const holes = useRef<Hole[]>([]), run = useRef(0), wait = useRef(0), moving = useRef(false), cap = useRef(Infinity), offered = useRef(false), back = useRef<{ y: number; focus: HTMLElement | null }>({ y: 0, focus: null }), step = steps[at], live = useRef<Step | undefined>(undefined); live.current = mode === 'tour' ? step : undefined

  const save = (status: 'in_progress' | 'completed' | 'skipped') => { api('/api/me/tour', { method: 'PUT', body: { status } }).catch(() => { /* the work goes on; the tour is only offered once more */ }) }
  const begin = (m: 'welcome' | 'tour') => {
    const list = stepsFor(me, k => !!find(k)); if (!list.length) return
    offered.current = true; back.current = { y: scrollY, focus: m === 'tour' ? document.querySelector('[data-account]') : document.activeElement as HTMLElement }; holes.current = []; setSteps(list); setAt(0); setShown(m === 'welcome'); setNote(false); setMode(m); requestAnimationFrame(() => setLit(true))
  }
  // Closing gives the page back at once; only the picture of the dark sheet fades after it.
  const end = useCallback((status: 'completed' | 'skipped' | null) => {
    cancelAnimationFrame(run.current); clearTimeout(wait.current); moving.current = false; if (status) save(status)
    setLit(false); setShown(false); document.getElementById('root')?.removeAttribute('inert'); if (status === 'completed') { window.scrollTo({ top: back.current.y, behavior: still() ? 'instant' : 'smooth' }); setNote(true) }
    const f = back.current.focus; if (f?.isConnected && f !== document.body) f.focus({ preventScroll: true }); else (document.activeElement as HTMLElement | null)?.blur()
    wait.current = window.setTimeout(() => setMode(null), still() ? 0 : 240)
  }, [])

  // When to begin: for a new person once Home is complete, and whenever somebody asks for it.
  useEffect(() => { const f = () => { setMode(null); setAsked(n => n + 1); nav('/home') }; window.addEventListener('gmi-tour', f); return () => window.removeEventListener('gmi-tour', f) }, [nav])
  const fresh = ['not_started', 'in_progress'].includes(me.onboarding?.status ?? '')
  useEffect(() => {
    if (!home || (!asked && (!fresh || offered.current))) return
    let t = 0; const root = document.getElementById('root')!, look = () => { clearTimeout(t); if (ready()) t = window.setTimeout(() => { if (!ready() || document.querySelector('[role=dialog]')) return; o.disconnect(); begin(asked ? 'tour' : 'welcome'); setAsked(0) }, 350) }, o = new MutationObserver(look)
    o.observe(root, { subtree: true, childList: true, attributes: true, attributeFilter: ['aria-busy'] }); look()
    return () => { clearTimeout(t); o.disconnect() }
  }, [home, asked, fresh])
  useEffect(() => { if (mode && !home) end(asked ? null : 'skipped') }, [home])
  useEffect(() => { if (!note) return; const t = setTimeout(() => setNote(false), 6000); return () => clearTimeout(t) }, [note])

  const draw = (hs: Hole[]) => { holes.current = hs; const v = view(), edge = hs.map(round).join(''); dark.current?.setAttribute('d', sheet(v, hs)); rim.current?.setAttribute('d', edge); glow.current?.setAttribute('d', edge) }
  const boxes = (els: HTMLElement[]) => tidy(els.map(box), view(), cap.current)
  const size = () => ({ w: card.current!.offsetWidth, h: card.current!.offsetHeight })
  /** The lit parts of a step and the place of the page for them. A second part is left dark when both do not fit on the screen. */
  const aim = (s: Step) => {
    const all = s.marks.map(find).filter((e): e is HTMLElement => !!e); if (!all.length || !card.current) return null
    const el = card.current; el.style.maxHeight = ''; delete el.dataset.tight; cap.current = Infinity
    const bar = document.querySelector<HTMLElement>('header'), hb = bar?.getBoundingClientRect(), stuck = !!bar && getComputedStyle(bar).position === 'sticky', max = document.documentElement.scrollHeight - innerHeight
    if (s.top) return { els: all, y: 0 }
    const head = stuck ? hb!.height + 12 : 0
    const low = Math.max(0, ...[...document.querySelectorAll<HTMLElement>('nav[aria-label=Main]')].filter(e => getComputedStyle(e).position === 'fixed' && e.offsetWidth).map(e => innerHeight - e.getBoundingClientRect().top)), of = (els: HTMLElement[]) => scrollFor(scrollY, max, size(), boxes(els), view(), head, low)
    const both = of(all); if (both.good) return { els: all, y: both.y }
    const one = all.slice(0, 1), a = of(one); if (a.good) return { els: one, y: a.y }
    // No place for the whole card: the part goes under the header, a very high one is lit from its top, and the card takes the rest.
    const b = box(one[0]); cap.current = Math.max(72, innerHeight - head - 8 - 240); return { els: one, y: Math.max(0, Math.min(max, scrollY + b.y - head - 8)) }
  }
  const settle = (els: HTMLElement[], s: Step) => {
    const hs = boxes(els), el = card.current!; draw(hs); let p = place(size(), hs, view())
    if (!p.clear) { const r = strip(hs, view()); el.dataset.tight = ''; el.style.maxHeight = `${Math.floor(Math.max(120, r.h))}px`; const c = size(), x = (view().w - c.w) / 2, y = r.y < view().h / 2 ? r.y : view().h - EDGE - c.h; p = { ...c, x, y, hole: 0, clear: r.h >= 120 } }
     el.style.left = `${Math.round(p.x)}px`; el.style.top = `${Math.round(p.y)}px`; el.dataset.clear = String(p.clear); if (text.current) { if (text.current.scrollHeight > text.current.clientHeight + 1) text.current.tabIndex = 0; else text.current.removeAttribute('tabindex') }
    const lines = (s.top ? hs : [hs[p.hole]]).map(h => [h, line(p, h)] as const).filter(([h, l]) => l && !hs.some(o => o !== h && crosses(l, o))).map(x => x[1]); wire.current?.setAttribute('d', lines.join('')); dots.current?.setAttribute('d', lines.map(l => `M${l.slice(1).split(/[HVLQ]/)[0]}h.01`).join(''))
  }
  const lost = (s: Step) => { const rest = steps.filter(x => x !== s && find(x.marks[0])); if (!rest.length) return end('skipped'); setSteps(rest); setAt(Math.min(at, rest.length - 1)) }
  /** Moves the page and the light together, then shows the card. */
  useLayoutEffect(() => {
    if (mode !== 'tour' || !step) return
    const a = aim(step); if (!a) return lost(step)
    const from = holes.current, y0 = scrollY, t0 = performance.now(), long = still() ? 0 : MOVE; moving.current = true
    const f = (t: number) => {
      const k = long ? Math.min(1, Math.max(0, (t - t0) / long)) : 1, e = ease(k); window.scrollTo({ top: y0 + (a.y - y0) * e, behavior: 'instant' }); const to = boxes(a.els)
      if (k < 1) { const gone = from.slice(to.length).map(h => wide(h, { x: h.x + h.w / 2, y: h.y + h.h / 2, w: 0, h: 0, r: h.r }, e)); draw([...to.map((h, i) => wide(from[i], h, e)), ...gone]); run.current = requestAnimationFrame(f); return }
      moving.current = false; settle(a.els, step); setShown(true); main.current?.focus({ preventScroll: true })
    }
    run.current = requestAnimationFrame(f); return () => cancelAnimationFrame(run.current)
  }, [mode, step, hi])

  // The light stays on its part when the window, the zoom, the text size or the page changes.
  useEffect(() => {
    if (!mode) return
    let r = 0; const now = (again: boolean) => { cancelAnimationFrame(r); r = requestAnimationFrame(() => { const s = live.current; if (!s) return draw([]); if (moving.current) return; const a = aim(s); if (!a) return lost(s); if (again && Math.abs(a.y - scrollY) > 1) window.scrollTo({ top: a.y, behavior: 'instant' }); settle(a.els, s) }) }, size_ = () => now(true), roll = () => now(false)
    const o = new ResizeObserver(size_); o.observe(document.body); if (card.current) o.observe(card.current); steps[at]?.marks.forEach(k => { const e = find(k); if (e) o.observe(e) })
    const swap = new MutationObserver(() => { if (live.current && !moving.current) size_() }), m = document.querySelector('main'); if (m) swap.observe(m, { subtree: true, childList: true })
    addEventListener('resize', size_); addEventListener('scroll', roll, { passive: true }); visualViewport?.addEventListener('resize', size_)
    return () => { cancelAnimationFrame(r); o.disconnect(); swap.disconnect(); removeEventListener('resize', size_); removeEventListener('scroll', roll); visualViewport?.removeEventListener('resize', size_) }
  }, [mode, at, steps])
  // While it is open: the page behind rests, Escape closes, and the shortcut of the search waits.
  const open = !!mode && lit
  useEffect(() => {
    if (!open) return; const root = document.getElementById('root'), el = sheetRef.current; root?.setAttribute('inert', ''); if (mode === 'welcome') main.current?.focus({ preventScroll: true })
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); end('skipped') } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); e.stopImmediatePropagation() } }, hold = (e: Event) => { const c = text.current; if (!(c?.contains(e.target as Node) && c.scrollHeight > c.clientHeight + 1) && !(e as WheelEvent).ctrlKey) e.preventDefault() }
    window.addEventListener('keydown', key, true); el?.addEventListener('wheel', hold, { passive: false }); el?.addEventListener('touchmove', hold, { passive: false })
    return () => { root?.removeAttribute('inert'); window.removeEventListener('keydown', key, true); el?.removeEventListener('wheel', hold); el?.removeEventListener('touchmove', hold) }
  }, [open, mode, end])
  useEffect(() => () => { cancelAnimationFrame(run.current); clearTimeout(wait.current) }, [])

  const go = (i: number) => { setShown(false); clearTimeout(wait.current); wait.current = window.setTimeout(() => setAt(i), still() ? 0 : HIDE) }, first = () => { save('in_progress'); setShown(false); clearTimeout(wait.current); wait.current = window.setTimeout(() => setMode('tour'), still() ? 0 : HIDE + 60) }
  const say = (x: [string, string], v: Record<string, any> = {}) => Object.entries(v).reduce((s, [a, b]) => s.replace(`{${a}}`, String(b)), x[hi]), n = steps.length, last = at === n - 1, big = 'press rounded-xl min-h-[2.875rem] px-5 inline-flex items-center justify-center gap-2 font-semibold whitespace-nowrap cursor-pointer group-data-[tight]:px-4', mac = /Mac|iPhone|iPad/.test(navigator.platform)
  const over = <div ref={sheetRef} data-tour-open={mode ?? undefined} className={`fixed inset-0 z-[90] transition-opacity duration-[240ms] ${lit ? '' : 'opacity-0 pointer-events-none'}`} lang={hi ? 'hi' : 'en'}>
    <svg className="absolute inset-0 h-full w-full" aria-hidden><path ref={dark} fill="rgb(11 19 32 / .6)" fillRule="evenodd" d={mode === 'welcome' ? sheet(view(), []) : undefined} />{mode === 'tour' && <g fill="none"><path ref={glow} stroke="#fff" strokeOpacity=".22" strokeWidth="9" /><path ref={rim} data-rim stroke="#fff" strokeWidth="1.75" /><g className={`transition-opacity duration-200 ${shown ? '' : 'opacity-0'}`} stroke="#fff"><path ref={wire} data-wire strokeWidth="1.5" /><path ref={dots} strokeWidth="7" strokeLinecap="round" /></g></g>}</svg>
    {mode === 'welcome' ? <div className="absolute inset-0 grid place-items-center p-3.5"><div ref={card} role="dialog" aria-modal="true" aria-labelledby="tour-t" aria-describedby="tour-d" className={`tourcard welcome w-full max-w-[30rem] max-h-[calc(100dvh-1.75rem)] flex flex-col rounded-[1.75rem] p-6 sm:p-9 [@media(max-height:560px)]:py-5 text-center ${shown ? '' : 'away'}`}>
        <div ref={mode === 'welcome' ? text : undefined} className="min-h-0 overflow-y-auto"><span className="h-14 w-14 rounded-2xl drop navy text-brand grid place-items-center mx-auto mt-0.5 [@media(max-height:680px)]:hidden" aria-hidden><Compass size={27} strokeWidth={1.7} /></span><h2 id="tour-t" className="font-display text-[1.75rem] leading-tight text-ink mt-5 [@media(max-height:680px)]:mt-0">{say(WELCOME.title)}</h2><p id="tour-d" className="text-soft leading-relaxed mt-2.5 text-pretty">{say(WELCOME.text)}</p><p className="drop flat navy rounded-full inline-block text-sm font-medium text-brand px-3.5 py-1 mt-5 mb-1.5">{say(n === 1 ? WELCOME.count1 : WELCOME.count, { n })}</p></div>
        <div className="flex flex-col sm:flex-row-reverse gap-3 mt-5 sm:mt-6 shrink-0 [@media(max-height:680px)]:mt-3"><button ref={main} type="button" onClick={first} className={`solid ${big} flex-[1.25]`}>{say(WELCOME.go)}<ArrowRight size={18} aria-hidden /></button><button type="button" onClick={() => end('skipped')} className={`outline-btn ${big} flex-1`}>{say(WELCOME.skip)}</button></div></div></div>
      : step && <div ref={card} role="dialog" aria-modal="true" aria-label={say(SAY.tour)} aria-describedby="tour-d" data-step={step.key} className={`group tourcard absolute flex flex-col w-[min(23rem,calc(100vw-1.75rem))] data-[tight]:w-[min(38rem,calc(100vw-1.75rem))] max-h-[calc(100dvh-1.75rem)] rounded-[1.4rem] px-6 pt-4 pb-5 data-[tight]:px-5 data-[tight]:pt-2 data-[tight]:pb-3 ${shown ? '' : 'away'}`} style={{ left: 0, top: 0 }}>
        <div className="flex items-center justify-between -mr-2"><p className="text-sm font-medium text-muted tabular-nums">{say(SAY.step, { i: at + 1, n })}</p><button type="button" onClick={() => end('skipped')} className="press rounded-lg px-2 h-10 text-sm font-semibold text-soft hover:text-ink cursor-pointer">{say(SAY.skip)}</button></div>
        <div ref={text} className="min-h-0 flex-1 overflow-y-auto"><h2 className="font-display text-[1.375rem] leading-snug text-ink mt-1">{say(step.title)}</h2><div id="tour-d"><p className="text-[.9375rem] leading-relaxed text-soft mt-2 text-pretty">{say(step.text)}</p><p className="text-sm leading-relaxed text-muted border-t border-line mt-3.5 pt-3 text-pretty">{say(step.hint)}</p></div>
        {step.keys && matchMedia('(hover: hover)').matches && <p className="text-sm text-muted mt-2 flex items-center gap-1.5"><kbd className="drop flat grey rounded-md px-1.5 font-sans font-semibold text-soft">{mac ? '⌘' : 'Ctrl'}</kbd><kbd className="drop flat grey rounded-md px-1.5 font-sans font-semibold text-soft">K</kbd>{say(SAY.keys)}</p>}</div>
        <div className="flex items-center gap-1.5 mt-5 shrink-0 group-data-[tight]:hidden" aria-hidden data-progress>{steps.map((s, i) => <span key={s.key} data-now={i === at || undefined} className={`h-1.5 rounded-full transition-all duration-200 ${i === at ? 'w-7 bg-brand' : i < at ? 'w-3 bg-brand/55' : 'w-3 bg-brand/[.16]'}`} />)}</div>
        <div className="flex items-center justify-between gap-3 mt-3.5 shrink-0 flex-wrap group-data-[tight]:mt-2">{at > 0 ? <button type="button" onClick={() => go(at - 1)} className={`outline-btn ${big}`}>{say(SAY.back)}</button> : <span />}<button ref={main} type="button" onClick={() => last ? end('completed') : go(at + 1)} className={`solid ${big}`}>{say(last ? SAY.finish : SAY.next)}{last ? <Check size={18} aria-hidden /> : <ArrowRight size={18} aria-hidden />}</button></div></div>}
    <p className="sr-only" aria-live="polite">{mode === 'tour' && step && shown ? `${say(SAY.step, { i: at + 1, n })}. ${say(step.title)}. ${say(step.text)} ${say(step.hint)}` : ''}</p></div>
  return createPortal(<>{mode && over}<div role="status" data-tour-note className="fixed inset-x-0 bottom-24 lg:bottom-7 z-[70] grid justify-items-center px-4 pointer-events-none">{note && <div className="tourcard pointer-events-auto rounded-2xl pl-4 pr-6 py-3.5 flex items-center gap-3.5"><span className="h-9 w-9 rounded-xl drop green text-good grid place-items-center shrink-0" aria-hidden><Check size={19} strokeWidth={2.2} /></span><p><span className="block font-semibold text-ink">{say(SAY.done)}</span><span className="block text-sm text-soft">{say(SAY.again)}</span></p></div>}</div></>, document.body)
}
