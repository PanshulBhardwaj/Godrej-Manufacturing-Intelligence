import { ReactNode, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowDown, ArrowRight, Check, ClipboardCheck, Factory, FileSpreadsheet, IndianRupee, Landmark, Lock, PackageSearch, Power, ScrollText, ShieldCheck, Truck, Users } from 'lucide-react'
import { clamp, ease, Hands, HandsRef, part, still, useThrough, Veins, VeinsRef } from '../components/hands'
import data from './landing-data.json'

/** The public first page. Every figure on it comes from the simulated demo data of the app and says so. It asks the server for nothing. */
const lakh = (v: number) => v < 1e5 ? `₹${v.toLocaleString('en-IN')}` : `₹${(v / 1e5).toFixed(2)} lakh`
const day = (d: string) => new Date(d + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
const Demo = ({ children = 'Simulated demo data' }: { children?: ReactNode }) => <span className="drop flat grey rounded-full px-3 py-0.5 text-sm font-medium text-soft inline-block">{children}</span>
const big = 'solid press rounded-2xl px-7 h-14 text-[1.05rem] font-semibold inline-flex items-center justify-center gap-2.5', quiet = 'outline-btn press rounded-2xl px-7 h-14 text-[1.05rem] font-semibold inline-flex items-center justify-center gap-2.5'
const H2 = ({ id, children }: { id: string; children: ReactNode }) => <h2 id={id} className="font-display text-ink text-[clamp(2rem,1.2rem+2.6vw,3.5rem)] leading-[1.08] tracking-[-.035em] text-balance">{children}</h2>
const Lead = ({ children, className = '' }: { children: ReactNode; className?: string }) => <p className={`text-soft text-[clamp(1.05rem,1rem+.3vw,1.25rem)] leading-relaxed mt-4 max-w-[36rem] text-pretty ${className}`}>{children}</p>

/** Comes in once, when it is first reached. */
function Rise({ children, className = '', wait = 0 }: { children: ReactNode; className?: string; wait?: number }) {
  const ref = useRef<HTMLDivElement>(null), [on, setOn] = useState(still)
  useEffect(() => { if (on || !ref.current) return; const o = new IntersectionObserver(e => { if (e.some(x => x.isIntersecting)) { setOn(true); o.disconnect() } }, { rootMargin: '0px 0px -12% 0px' }); o.observe(ref.current); return () => o.disconnect() }, [on])
  return <div ref={ref} className={`transition-[opacity,transform] duration-700 ${on ? '' : 'opacity-0 translate-y-6'} ${className}`} style={{ transitionDelay: `${wait}ms`, transitionTimingFunction: 'var(--ease)' }}>{children}</div>
}

const PLACES = [['choice', 'Plant Choice'], ['checks', 'Daily Checks'], ['what-if', 'What If'], ['proof', 'Proof']] as const
function Bar() {
  const go = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: still() ? 'auto' : 'smooth', block: 'start' })
  return <header className="fixed z-40 inset-x-0 top-3 px-3 sm:px-6"><div className="max-w-[80rem] mx-auto flex items-center justify-between gap-3">
    <a href="#top" onClick={e => { e.preventDefault(); scrollTo({ top: 0, behavior: still() ? 'auto' : 'smooth' }) }} className="topbar press rounded-full px-6 h-[3.25rem] inline-flex items-center font-display text-[1.45rem] text-brand tracking-[-.02em]" aria-label="GMI, to the top">GMI</a>
    <nav aria-label="On this page" className="topbar rounded-full p-1.5 hidden lg:flex">{PLACES.map(([id, n]) => <a key={id} href={`#${id}`} onClick={e => { e.preventDefault(); go(id) }} className="press rounded-full px-5 h-10 inline-flex items-center text-[.9375rem] font-medium text-soft hover:text-ink hover:bg-brand/5">{n}</a>)}</nav>
    <Link to="/login" className="solid press rounded-full px-7 h-[3.25rem] inline-flex items-center font-semibold">Log In</Link></div></header>
}

/** The opening. The hands follow the scroll position and nothing else: apart at the top, touching at 78 of 100, and back again when the page goes back. */
const TOUCH = .78
function Opening() {
  const box = useRef<HTMLElement>(null), hands = useRef<HandsRef>(null), veins = useRef<VeinsRef>(null), words = useRef<HTMLDivElement>(null), who = useRef<HTMLDivElement>(null), end = useRef<HTMLDivElement>(null), wrap = useRef<HTMLDivElement>(null), glow = useRef<HTMLDivElement>(null), hint = useRef<HTMLDivElement>(null)
  useThrough(box, x => {
    if (still()) return
    const p = part(x, 0, TOUCH), after = part(x, TOUCH, 1), away = part(x, .16, .42), mid = part(x, .34, .5) * (1 - part(x, .66, TOUCH)), last = part(x, .8, .88)
    hands.current?.set(p); veins.current?.set(ease(part(x, TOUCH - .004, 1)) * .95, after > 0 ? 1 - after * .3 : 0)
    if (words.current) { words.current.style.opacity = String(1 - away); words.current.style.transform = `translate3d(0,${-away * 9}vh,0)`; words.current.style.visibility = away >= 1 ? 'hidden' : 'visible' }
    if (who.current) { who.current.style.opacity = String(mid); who.current.style.setProperty('--in', `${(1 - part(x, .34, .5)) * 26}px`) }
    if (glow.current) { const g = part(x, TOUCH - .02, TOUCH) * (1 - part(x, TOUCH, .95)); glow.current.style.opacity = String(g); glow.current.style.transform = `translate(-50%,-50%) scale(${.5 + ease(part(x, TOUCH - .02, .95)) * 1.5})` }
    if (end.current) { end.current.style.opacity = String(last); end.current.style.transform = `translate3d(0,${(1 - ease(last)) * 28}px,0)`; end.current.style.visibility = last > .01 ? 'visible' : 'hidden' }
    if (hint.current) hint.current.style.opacity = String(1 - part(x, .02, .1))
    if (wrap.current) wrap.current.style.transform = `translate3d(0,${after * 3}vh,0)`
  })
  return <section ref={box} id="top" aria-label="Introduction" className="relative h-[430vh] motion-reduce:h-auto"><div className="sticky top-0 h-[100svh] min-h-[34rem] overflow-hidden motion-reduce:relative">
    <Veins ref={veins} /><div ref={wrap} className="absolute inset-0"><Hands ref={hands} gap={17} at={still() ? 1 : 0} /></div>
    <div ref={glow} aria-hidden className="absolute left-1/2 top-[62%] h-56 w-56 rounded-full pointer-events-none" style={{ opacity: 0, transform: 'translate(-50%,-50%) scale(.5)', background: 'radial-gradient(circle, #fff 0 6%, rgb(255 255 255 / .75) 16%, rgb(190 218 250 / .38) 34%, rgb(255 214 170 / .22) 48%, transparent 66%)' }} />
    <div ref={words} className="absolute inset-x-0 top-[13vh] sm:top-[14vh] px-5 text-center">
      <h1 className="font-display text-ink text-[clamp(2.05rem,1rem+4.5vw,5.1rem)] leading-[1.03] tracking-[-.045em] text-balance">Human Judgement.<br />Machine Precision.</h1>
      <p className="mx-auto mt-5 max-w-[41rem] text-[clamp(1.05rem,1rem+.35vw,1.3rem)] leading-relaxed text-soft text-pretty">GMI shows which plant should make each order, what it will really cost to deliver, and what needs attention today. Your people decide.</p></div>
    <div ref={who} className="absolute inset-x-0 top-[17vh] sm:top-[23vh] px-6 sm:px-[7vw] flex justify-between gap-6 pointer-events-none motion-reduce:hidden" style={{ opacity: 0 }}>
      <p className="max-w-[17rem]" style={{ transform: 'translateX(calc(-1 * var(--in, 0px)))' }}><span className="block font-display text-[clamp(1.35rem,1rem+1.3vw,2.1rem)] leading-tight text-ink">Experience</span><span className="block mt-1.5 text-soft">Your people know the plants, the customers and the exceptions.</span></p>
      <p className="max-w-[17rem] text-right" style={{ transform: 'translateX(var(--in, 0px))' }}><span className="block font-display text-[clamp(1.35rem,1rem+1.3vw,2.1rem)] leading-tight text-brand">Precision</span><span className="block mt-1.5 text-soft">GMI works through every cost, line, shift and truck.</span></p></div>
    <div ref={end} className="absolute inset-x-0 top-[15vh] sm:top-[17vh] px-5 text-center motion-reduce:hidden" style={{ opacity: 0, visibility: 'hidden' }}><p className="font-display text-ink text-[clamp(2.1rem,1.1rem+3.6vw,4.3rem)] leading-[1.05] tracking-[-.04em] text-balance">Together, One Better Decision.</p><Link to="/login" className={`${big} mt-6 sm:mt-8`}>Log In<ArrowRight size={19} aria-hidden /></Link></div>
    <div ref={hint} className="absolute inset-x-0 bottom-6 flex flex-col items-center gap-2 text-sm font-medium text-muted motion-reduce:hidden" aria-hidden>Scroll to bring them together<span className="topbar h-11 w-7 rounded-full grid justify-center pt-2"><span className="h-2.5 w-1 rounded-full bg-brand animate-[drip_1.9s_var(--ease)_infinite]" /></span></div></div></section>
}

/** What the touch leads to: the app itself, on a sheet of glass that turns to face the reader. */
function Whole() {
  const box = useRef<HTMLElement>(null), pane = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (still()) return; let id = 0
    const f = () => { id = 0; const e = box.current, x = pane.current; if (!e || !x) return; const b = e.getBoundingClientRect(), q = ease(clamp(1 - (b.top - innerHeight * .12) / (innerHeight * .8))); x.style.transform = `perspective(1800px) rotateX(${(1 - q) * 24}deg) scale(${.9 + q * .1})` }
    const w = () => { id ||= requestAnimationFrame(f) }; w(); addEventListener('scroll', w, { passive: true }); addEventListener('resize', w); return () => { cancelAnimationFrame(id); removeEventListener('scroll', w); removeEventListener('resize', w) }
  }, [])
  return <section ref={box} aria-labelledby="whole" className="px-5 pt-10 pb-24 sm:pb-32"><div className="max-w-[80rem] mx-auto"><div className="text-center max-w-[52rem] mx-auto"><H2 id="whole">Your Whole Network, on One Page</H2><Lead className="mx-auto">The best plant for the next order, the money still on the table and the problems that cannot wait. Everything else is one click away.</Lead></div>
    <div ref={pane} className="glass still rounded-[1.4rem] sm:rounded-[2rem] p-2 sm:p-3 mt-10 sm:mt-14 will-change-transform" style={{ transformOrigin: '50% 100%' }}><img src={`${import.meta.env.BASE_URL}home/dashboard.webp`} width={1760} height={1100} alt="The Home page of GMI: the recommended plant for an order with its expected savings and delivered cost, the savings found, and what needs attention" className="block w-full h-auto rounded-[1rem] sm:rounded-[1.4rem]" /></div>
    <p className="text-center mt-5"><Demo>Real screen, simulated data</Demo></p></div></section>
}

const CITIES = Object.keys(data.routes) as (keyof typeof data.routes)[], NAMES = ['South', 'Coast', 'Central']
/** The planner's own answers. The bar is what it costs to make, and beyond it what it costs to move. */
function Choice() {
  const [city, setCity] = useState<(typeof CITIES)[number]>('Hyderabad'), rows = data.routes[city] as [string, number, number, number, string][], best = rows[0], cheap = [...rows].sort((a, b) => a[1] - b[1])[0], top = 660000, flip = cheap[0] !== best[0]
  return <section id="choice" aria-labelledby="choice-h" className="px-5 py-20 sm:py-28 scroll-mt-16"><div className="max-w-[80rem] mx-auto grid lg:grid-cols-[1fr_1.25fr] gap-x-16 gap-y-10 items-center">
    <Rise><H2 id="choice-h">The Cheapest Plant to Make It Is Not Always the Cheapest to Deliver From</H2><Lead>GMI prices each plant that can really do the job: materials, labour, rejects, set-up and trucks. Then it recommends one and says why.</Lead><p className="mt-6 text-soft font-medium">Try it. Send the order to Delhi and watch the answer change.</p></Rise>
    <Rise wait={120}><div className="glass key still rounded-panel p-5 sm:p-8">
      <fieldset><legend className="text-sm font-medium text-muted mb-2.5">Deliver 50,000 units to</legend><div className="flex flex-wrap gap-2">{CITIES.map(c => <button key={c} type="button" aria-pressed={c === city} onClick={() => setCity(c)} className={`press outline-btn rounded-xl px-4 h-11 text-[.9375rem] font-medium cursor-pointer ${c === city ? 'on' : ''}`}>{c}</button>)}</div></fieldset>
      <ul className="mt-7 space-y-5" aria-live="polite">{NAMES.map(n => { const r = rows.find(x => x[0] === n)!, on = n === best[0]; return <li key={n}><div className="flex items-baseline justify-between gap-3"><span className={`font-semibold ${on ? 'text-brand' : 'text-soft'}`}>{n}<span className="max-sm:sr-only"> Plant</span>{on && <span className="drop flat navy text-brand rounded-full text-sm px-2.5 py-0.5 ml-2.5">Recommended</span>}</span><span className={`font-display text-[1.15rem] whitespace-nowrap ${on ? 'text-ink' : 'text-soft'}`}>{lakh(r[3])}</span></div>
        <div className="mt-2 h-7 flex gap-[3px]" role="img" aria-label={`${n}: making ${lakh(r[1])}, transport ${lakh(r[2])}`}><span className="column rounded-lg !transition-[width] !duration-500" style={{ width: `${r[1] / top * 100}%`, '--col': on ? '#183B63' : '#8391A5' } as any} /><span className="column rounded-lg !transition-[width] !duration-500" style={{ width: `${r[2] / top * 100}%`, '--col': '#AE5F32' } as any} /></div></li> })}</ul>
      <p className="mt-5 flex flex-wrap gap-x-6 gap-y-1 text-sm text-muted"><span className="inline-flex items-center gap-2"><i className="h-3 w-3 rounded bg-brand" />Making it</span><span className="inline-flex items-center gap-2"><i className="h-3 w-3 rounded" style={{ background: '#AE5F32' }} />Moving it</span></p>
      <div className={`drop wide ${flip ? 'amber' : 'green'} rounded-2xl px-5 py-4 mt-6`}><p className="font-semibold text-ink">{flip ? `Transport changes the answer: ${best[0]}, not ${cheap[0]}.` : `Even with transport, ${best[0]} costs the least.`}</p><p className="text-soft mt-1">{flip ? `${cheap[0]} makes it for ${lakh(best[1] - cheap[1])} less, but pays ${lakh(cheap[2] - best[2])} more for the road.` : `It is ${lakh(rows[1][3] - best[3])} below ${rows[1][0]}, the next option.`} It arrives on {day(best[4])}.</p></div>
      <p className="mt-5"><Demo>Worked out by GMI on simulated demo data</Demo></p></div></Rise></div></section>
}

const CHECKS = ['Stock Levels', 'Delivery Promises', 'Plant Performance', 'Profit Leaks', 'Data Quality', 'Sustainability', 'Manpower Cost', 'Workforce Efficiency', 'Pay Irregularities', 'Overtime Savings', 'Machine Downtime', 'Unexplained Stops', 'Late Order Causes', 'Quality Defects', 'Connected Problems', 'Decision Results', 'Data Connections']
function Checks() {
  const box = useRef<HTMLElement>(null), [n, setN] = useState(() => still() ? 17 : 0), [f, setF] = useState(() => still() ? 61 : 0)
  useThrough(box, x => { if (still()) return; const q = part(x, .06, .78); setN(Math.round(q * 17)); setF(Math.round(ease(q) * 61)) })
  return <section ref={box} id="checks" aria-labelledby="checks-h" className="relative lg:h-[240vh] motion-reduce:!h-auto scroll-mt-16 lg:scroll-mt-0"><div className="lg:sticky lg:top-0 lg:min-h-[100svh] flex items-center px-5 py-20 lg:py-24 motion-reduce:!relative"><div className="max-w-[80rem] w-full mx-auto">
    <div className="grid lg:grid-cols-[1.15fr_1fr] gap-x-16 gap-y-6 items-end"><div><H2 id="checks-h">Seventeen Checks Before Your First Coffee</H2><Lead>They start by themselves, every morning or when new records arrive, and put the few things that matter most at the top.</Lead></div>
      <dl className="grid grid-cols-3 gap-4">{([[n, 'checks done'], [f, 'findings'], [n === 17 ? 5 : 0, 'to look at first']] as const).map(([v, l], i) => <div key={l} className="flex flex-col-reverse"><dt className="text-sm text-muted leading-snug">{l}</dt><dd className={`font-display text-[clamp(2.4rem,1.6rem+2.6vw,4rem)] leading-none tracking-[-.04em] ${i === 2 ? 'text-warn' : 'text-ink'}`}>{v}</dd></div>)}</dl></div>
    <ul className="mt-9 sm:mt-12 grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 sm:gap-3">{CHECKS.map((c, i) => { const on = i < n; return <li key={c} className={`glass still quiet rounded-2xl px-3.5 sm:px-4 py-3 sm:py-4 flex sm:flex-col gap-2.5 sm:gap-4 items-center sm:items-start transition-opacity duration-300 ${on ? '' : 'opacity-50'}`}><span className={`h-7 w-7 sm:h-9 sm:w-9 rounded-xl grid place-items-center shrink-0 drop ${on ? 'green text-good' : 'grey text-transparent'}`} aria-hidden><Check size={18} strokeWidth={2.4} /></span><span className="text-[.875rem] sm:text-[.9375rem] font-medium text-ink leading-snug">{c}</span></li> })}</ul><p className="mt-6"><Demo>One run, simulated demo data</Demo></p></div></div></section>
}

/** 24 orders of one plant that stops. Each dot goes where the planner put it. */
function Stop() {
  const [off, setOff] = useState(false), moved = data.moved as [number, number][], seat = [0, 0, 0], at = moved.map(([p, late]) => ({ p, late, n: seat[p]++ })), names = ['Central Plant', 'Coast Plant', 'North Plant'], late = moved.filter(x => x[1]).length
  return <section id="what-if" aria-labelledby="what-h" className="px-5 py-20 sm:py-28 scroll-mt-16"><div className="max-w-[80rem] mx-auto grid lg:grid-cols-[1.25fr_1fr] gap-x-16 gap-y-10 items-center">
    <Rise className="lg:order-2"><H2 id="what-h">What If a Plant Stops Tomorrow?</H2><Lead>GMI plans the affected orders again on a copy, so you see the late deliveries and the extra cost before they happen. Your real orders are not touched.</Lead>
      <button type="button" aria-pressed={off} onClick={() => setOff(!off)} className={`${off ? quiet : big} mt-7 cursor-pointer`}><Power size={19} aria-hidden />{off ? 'Start South Plant Again' : 'Stop South Plant'}</button></Rise>
    <Rise wait={120}><div className="glass key still rounded-panel p-5 sm:p-8"><div className="relative h-[21rem]" role="img" aria-label={off ? `South Plant is stopped. Its 24 orders move to three other plants; ${late} of them will be late.` : 'South Plant with 24 orders. Central, Coast and North Plant stand ready.'}>
      <div className={`absolute left-1/2 -translate-x-1/2 top-0 w-60 h-14 rounded-2xl drop ${off ? 'red text-bad' : 'navy text-brand'} grid place-items-center font-semibold`}>{off ? 'South Plant: Stopped' : 'South Plant'}</div>
      {names.map((n, i) => <div key={n} className="absolute bottom-0 h-[7.75rem] w-[31.5%] rounded-2xl glass quiet still grid content-end justify-center pb-3 text-sm sm:text-[.9375rem] font-semibold text-ink text-center" style={{ left: `${i * 34.25}%` }}>{n.split(' ')[0]}<span className="hidden sm:inline"> Plant</span></div>)}
      {at.map((d, i) => { const x0 = 50 + ((i % 12) - 5.5) * 4.6, y0 = 23 + Math.floor(i / 12) * 6.4, x1 = d.p * 34.25 + 15.75 + ((d.n % 7) - 3) * 3.9, y1 = 69 + Math.floor(d.n / 7) * 6.2; return <span key={i} aria-hidden className="absolute h-3.5 w-3.5 -m-[7px] rounded-full transition-all duration-700 motion-reduce:!duration-0" style={{ left: `${off ? x1 : x0}%`, top: `${off ? y1 : y0}%`, transitionDelay: `${off ? i * 38 : 0}ms`, transitionTimingFunction: 'var(--ease)', background: off ? d.late ? '#A61E15' : '#06664A' : '#183B63', boxShadow: 'inset 0 1.5px 1px rgb(255 255 255 / .6), 0 2px 4px rgb(32 42 56 / .3)' }} /> })}</div>
      <dl className="grid grid-cols-3 gap-4 mt-7 pt-5 border-t border-line" aria-live="polite">{[[off ? '24' : '0', 'orders planned again', 'text-ink'], [off ? String(late) : '0', 'would be late', off ? 'text-bad' : 'text-ink'], [off ? '₹1.33 crore' : '₹0', 'extra cost, seen in advance', 'text-ink']].map(([v, l, c]) => <div key={l} className="flex flex-col-reverse justify-end"><dt className="text-sm text-muted leading-snug mt-1">{l}</dt><dd className={`font-display text-[clamp(1.35rem,1rem+1.2vw,2.1rem)] leading-none ${c}`}>{v}</dd></div>)}</dl>
      <p className="mt-6"><Demo>One dot is one order, simulated demo data</Demo></p></div></Rise></div></section>
}

function Person() {
  const steps = [[PackageSearch, 'GMI Proposes', 'With the reason, the cost and what could go wrong.'], [ClipboardCheck, 'A Person Decides', 'Approve, reject or ask for changes. Nothing approves itself.'], [ScrollText, 'The Record Stays', 'Who decided, when, and what came of it.']] as const
  return <section aria-labelledby="person" className="px-5 py-20 sm:py-28"><div className="max-w-[80rem] mx-auto"><Rise className="text-center max-w-[50rem] mx-auto"><H2 id="person">A Person Always Has the Last Word</H2></Rise>
    <ol className="grid md:grid-cols-3 gap-4 sm:gap-6 mt-12">{steps.map(([I, h, t], i) => <li key={h}><Rise wait={i * 130} className="h-full"><div className="glass still rounded-panel p-7 sm:p-8 h-full"><span className="drop navy text-brand h-14 w-14 rounded-2xl grid place-items-center" aria-hidden><I size={26} strokeWidth={1.7} /></span><h3 className="font-display text-[1.4rem] text-ink mt-6">{h}</h3><p className="text-soft mt-2 leading-relaxed">{t}</p></div></Rise></li>)}</ol></div></section>
}

function Proof() {
  const rows = [['Would have cost less', 23, '₹43.75 lakh', '#06664A'], ['The same choice or the same cost', 12, '', '#8391A5'], ['Would have cost more', 20, '₹26.39 lakh', '#A61E15']] as const
  return <section id="proof" aria-labelledby="proof-h" className="px-5 py-20 sm:py-28 scroll-mt-16"><div className="max-w-[80rem] mx-auto grid lg:grid-cols-[1fr_1.25fr] gap-x-16 gap-y-10 items-center">
    <Rise><H2 id="proof-h">It Checks Its Own Advice, and Shows When It Was Wrong</H2><Lead>Give GMI your past orders. It works out what it would have advised, using only what was known on that day, and puts the good and the bad side by side.</Lead></Rise>
    <Rise wait={120}><div className="glass key still rounded-panel p-5 sm:p-8"><ul className="space-y-6">{rows.map(([l, n, m, c]) => <li key={l}><div className="flex items-baseline justify-between gap-4"><span className="font-medium text-ink">{l}</span><span className="text-soft whitespace-nowrap"><b className="font-display text-ink text-[1.3rem]">{n}</b> orders{m && `, ${m}`}</span></div><div className="mt-2 h-5 rounded-lg bg-track overflow-hidden"><span className="column block h-full rounded-lg" style={{ width: `${n / 23 * 100}%`, '--col': c } as any} /></div></li>)}</ul>
      <p className="mt-6 pt-5 border-t border-line text-soft">On these 55 orders the advice would have cost <b className="text-good">₹17.35 lakh less</b> in total, about 1%. That is on paper, not money saved.</p><p className="mt-5"><Demo>55 example orders, simulated demo data</Demo></p></div></Rise></div></section>
}

const ROLES = [['CEO', Landmark, 'Where are we losing money, and what is being done about it?', ['Savings found, waiting, approved and really earned are four separate figures', 'Every decision with its reason, its owner and what came of it', 'One page to open before the morning meeting']],
  ['Plant Manager', Factory, 'What needs me first today?', ['The few problems that cannot wait, in plain words', 'Late orders, rejects and stops with their recorded causes', 'Works on a phone, in English and Hindi']],
  ['Operations', Users, 'Can we still promise this order?', ['Lines, shifts, people and materials are checked before a date is promised', 'A new plan on a copy when a machine or a plant stops', 'The schedule by line and by shift']],
  ['Supply Chain', Truck, 'From where should we ship it?', ['Full delivered cost, with a truck price for each route', 'What will run out, and when to order', 'What happens if truck prices rise']]] as const
function Roles() {
  const [k, setK] = useState(0), [, , q, xs] = ROLES[k], tabs = useRef<HTMLDivElement>(null), go = (i: number) => { const n = (i + ROLES.length) % ROLES.length; setK(n); (tabs.current?.children[n] as HTMLElement)?.focus() }
  return <section aria-labelledby="roles" className="px-5 py-20 sm:py-28"><div className="max-w-[80rem] mx-auto"><Rise className="text-center"><H2 id="roles">Everyone Gets Their Own Answer</H2></Rise>
    <Rise wait={100}><div ref={tabs} role="tablist" aria-label="Your role" className="flex flex-wrap justify-center gap-2.5 mt-9">{ROLES.map(([n, I], i) => <button key={n} role="tab" id={`role-${i}`} aria-selected={i === k} aria-controls="role-panel" tabIndex={i === k ? 0 : -1} onClick={() => setK(i)} onKeyDown={e => { if (e.key === 'ArrowRight') go(i + 1); if (e.key === 'ArrowLeft') go(i - 1) }} className={`press outline-btn rounded-2xl px-5 h-12 font-semibold inline-flex items-center gap-2.5 cursor-pointer ${i === k ? 'on' : ''}`}><I size={19} strokeWidth={1.8} aria-hidden />{n}</button>)}</div>
      <div role="tabpanel" id="role-panel" aria-labelledby={`role-${k}`} className="glass key still rounded-panel p-7 sm:p-12 mt-7 max-w-[58rem] mx-auto min-h-[19rem]"><div key={k} className="glide"><p className="font-display text-brand text-[clamp(1.5rem,1.1rem+1.5vw,2.3rem)] leading-tight tracking-[-.03em] text-balance">“{q}”</p><ul className="mt-7 space-y-3.5">{xs.map(x => <li key={x} className="flex gap-3.5 text-soft text-[1.05rem] leading-relaxed"><span className="drop green text-good h-7 w-7 rounded-lg grid place-items-center shrink-0" aria-hidden><Check size={16} strokeWidth={2.4} /></span>{x}</li>)}</ul></div></div></Rise></div></section>
}

function Trust() {
  const xs = [[Lock, 'Your Data Stays With You', 'GMI runs on your own server.'], [ShieldCheck, 'Roles Decide Who Sees What', 'By plant, by kind of figure and by action.'], [FileSpreadsheet, 'Starts With Excel', 'CSV and Excel files are checked before they are used.'], [IndianRupee, 'Every Figure Explained', 'Open any number to see how it was worked out.']] as const
  return <section aria-label="What you can rely on" className="px-5 py-14"><ul className="max-w-[80rem] mx-auto grid sm:grid-cols-2 lg:grid-cols-4 gap-4 sm:gap-5">{xs.map(([I, h, t], i) => <li key={h}><Rise wait={i * 80} className="h-full"><div className="glass quiet still rounded-3xl p-6 h-full"><I size={24} strokeWidth={1.7} className="text-brand" aria-hidden /><h3 className="font-semibold text-ink mt-4">{h}</h3><p className="text-soft mt-1 leading-snug">{t}</p></div></Rise></li>)}</ul></section>
}

const MAIL = import.meta.env.VITE_CONTACT_EMAIL as string | undefined
function End() {
  return <section aria-labelledby="end" className="px-5 pt-20 sm:pt-28 pb-16"><Rise className="max-w-[62rem] mx-auto text-center"><H2 id="end">Start With One Product, Two Plants and Thirty Days</H2><Lead className="mx-auto">Bring your past orders. GMI shows what it would have done, and you compare it with what you did.</Lead>
    <div className="flex flex-wrap justify-center gap-3.5 mt-9"><Link to="/login" className={big}>Log In<ArrowRight size={19} aria-hidden /></Link>{MAIL ? <a href={`mailto:${MAIL}`} className={quiet}>Talk to Us</a> : <a href="#choice" onClick={e => { e.preventDefault(); document.getElementById('choice')?.scrollIntoView({ behavior: still() ? 'auto' : 'smooth' }) }} className={quiet}>Try the Plant Choice</a>}</div></Rise>
    <footer className="max-w-[80rem] mx-auto mt-24 pt-6 border-t border-line flex flex-wrap items-center justify-between gap-x-8 gap-y-2 text-sm text-muted"><span><b className="font-display text-brand text-base">GMI</b>&ensp;Godrej Manufacturing Intelligence</span><span>Demo build. All plant data is simulated.</span></footer></section>
}

export default function Landing() {
  useEffect(() => { const t = document.title; document.title = 'GMI: Know Which Plant Should Make It'; document.documentElement.classList.add('public-page'); return () => { document.title = t; document.documentElement.classList.remove('public-page') } }, [])
  return <><a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:z-50 focus:top-4 focus:left-4 solid rounded-xl px-5 py-3" onClick={e => { e.preventDefault(); document.getElementById('whole')?.scrollIntoView() }}>Skip the opening<ArrowDown size={16} className="inline ml-2" aria-hidden /></a><Bar /><main id="main" className="overflow-x-clip"><Opening /><Whole /><Choice /><Checks /><Stop /><Person /><Proof /><Roles /><Trust /><End /></main></>
}
