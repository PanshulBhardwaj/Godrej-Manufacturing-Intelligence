import { FormEvent, ReactNode, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowLeft, ArrowRight, Loader2 } from 'lucide-react'
import { clamp, ease, Hands, HandsRef, still, Veins, VeinsRef } from '../components/hands'
import { ErrorBox, Input } from '../components/ui'
import { api, setKey } from '../lib'

const APART = .62, field = 'w-full !rounded-xl h-12 !text-base !px-4'
/** Only pages of this app: a full address or one with two slashes would lead somewhere else. */
export const safeNext = (n: string | null) => n && /^\/(?![/\\])/.test(n) && !/^\/login/.test(n) ? n : '/home'

/** The way in. The hands wait on both sides of the card; when the server has accepted the person they touch, and the dashboard opens. `again`: shown in place of a page that asked for a sign-in. */
export default function Login({ again }: { again?: () => void }) {
  const nav = useNavigate(), [q] = useSearchParams(), [name, setName] = useState(''), [pw, setPw] = useState(''), [k, setK] = useState(''), [byKey, setByKey] = useState(false), [err, setErr] = useState(''), [busy, setBusy] = useState(false), [open, setOpen] = useState<{ name: string; free: boolean } | null>(null), [done, setDone] = useState(false)
  const hands = useRef<HandsRef>(null), veins = useRef<VeinsRef>(null), run = useRef(0)
  useEffect(() => { document.title = 'Log In to GMI'; void import('../App'); if (!again) api('/api/me').then(m => setOpen({ name: m.name, free: !m.controlled })).catch(() => { /* the form is the answer */ }); return () => cancelAnimationFrame(run.current) }, [])
  const enter = () => {
    const go = () => again ? again() : nav(safeNext(q.get('next')), { replace: true }); setDone(true); if (still()) return go()
    const t0 = performance.now(), f = (t: number) => { const s = (t - t0) / 1000; hands.current?.set(APART + (1 - APART) * ease(clamp(s / .75))); veins.current?.set(clamp((s - .72) / .75) * .9, s > .72 ? 1 : 0); if (s < 1.35) run.current = requestAnimationFrame(f); else go() }; run.current = requestAnimationFrame(f)
  }
  const send = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr('')
    try { if (byKey) { setKey(k.trim()); await api('/api/me') } else { setKey(''); await api('/api/auth/login', { body: { name: name.trim(), password: pw } }) } enter() }
    catch (x: any) { if (byKey) setKey(''); setErr(byKey ? 'That key is not valid, or it was switched off. Ask your administrator for a new one.' : x.message) } finally { setBusy(false) }
  }
  const Label = ({ f, children }: { f: string; children: ReactNode }) => <label htmlFor={f} className="block font-medium text-soft mb-1.5">{children}</label>
  return <main className="relative min-h-[100svh] overflow-hidden grid place-items-center px-5 py-24"><Veins ref={veins} y={.5} /><Hands ref={hands} gap={61} y="50%" at={APART} className={`max-lg:opacity-0 ${done ? 'max-lg:!opacity-100' : ''} transition-opacity duration-300`} />
    <Link to="/" className="outline-btn press absolute left-5 top-5 rounded-full px-5 h-11 inline-flex items-center gap-2 font-medium"><ArrowLeft size={17} aria-hidden />Home Page</Link>
    <div data-login className={`glass key still w-full max-w-[27rem] rounded-panel p-7 sm:p-9 transition-[opacity,transform] duration-300 ${done ? 'opacity-0 scale-95 pointer-events-none' : ''}`} style={{ backgroundColor: 'rgb(241 243 246 / .72)' }}>
      <p className="font-display text-[1.9rem] leading-none text-brand">GMI</p><h1 className="font-display text-title text-ink mt-5">Welcome Back</h1><p className="text-soft mt-1.5">Log in to open your dashboard.</p>
      <form onSubmit={send} className="mt-6">{byKey ? <><Label f="key">Access key</Label><Input id="key" type="password" autoComplete="off" className={field} value={k} onChange={e => setK(e.target.value)} /></>
        : <><Label f="name">Your name</Label><Input id="name" autoComplete="username" className={field} value={name} onChange={e => setName(e.target.value)} /><div className="h-4" /><Label f="pw">Password</Label><Input id="pw" type="password" autoComplete="current-password" className={field} value={pw} onChange={e => setPw(e.target.value)} /></>}
        {err && <div className="mt-4"><ErrorBox message={err} /></div>}
        <button type="submit" disabled={busy || done || (byKey ? !k.trim() : !name.trim() || !pw)} className="solid press w-full h-[3.25rem] rounded-xl text-[1.05rem] mt-6 inline-flex items-center justify-center gap-2.5 cursor-pointer">{busy ? <><Loader2 size={18} className="animate-spin" aria-hidden />Checking</> : 'Log In'}</button>
        <button type="button" className="link mt-4 py-1 cursor-pointer" onClick={() => { setByKey(!byKey); setErr('') }}>{byKey ? 'Use a password instead' : 'Use an access key instead'}</button></form>
      {open && <div data-open className="mt-5 pt-5 border-t border-line">{!open.free && <p className="text-soft leading-snug mb-3.5">You are already logged in as {open.name}.</p>}<button type="button" onClick={enter} disabled={done} className="outline-btn press w-full h-12 rounded-xl font-semibold inline-flex items-center justify-center gap-2.5 cursor-pointer">Open the Dashboard<ArrowRight size={18} aria-hidden /></button></div>}</div>
    <p role="status" className="sr-only">{done ? 'Logged in. Opening the dashboard.' : ''}</p></main>
}
