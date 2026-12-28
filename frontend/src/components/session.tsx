import { createContext, FormEvent, ReactNode, useContext, useEffect, useState } from 'react'
import { Asterisk } from 'lucide-react'
import { api, setKey } from '../lib'
import { Btn, ErrorBox, Input, Spinner } from './ui'

export type Me = { name: string; role: string; plants: number[] | null; plant_names: string[] | null; data: string[]; actions: string[]; controlled: boolean; pages: string[]; approval_limit: number | null }
const C = createContext<Me>(null as any)
export const useMe = () => useContext(C)
export const signOut = () => { api('/api/auth/logout', { method: 'POST' }).catch(() => { /* leaving anyway */ }).finally(() => { setKey(''); location.href = '/' }) }

function SignIn({ again }: { again: () => void }) {
  const [k, setK] = useState(''); const [n, setN] = useState(''); const [pw, setPw] = useState(''); const [byKey, setByKey] = useState(false); const [err, setErr] = useState(''); const [busy, setBusy] = useState(false)
  const go = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr('')
    if (!byKey) { setKey(''); try { await api('/api/auth/login', { body: { name: n.trim(), password: pw } }); again() } catch (x: any) { setErr(x.message) } finally { setBusy(false) } return }
    setKey(k.trim())
    try { await api('/api/me'); again() } catch { setKey(''); setErr('That key is not valid, or it was switched off. Ask your administrator for a new one.') } finally { setBusy(false) }
  }
  return <><div className="lights" /><div className="min-h-screen relative z-10 grid place-items-center p-5"><form onSubmit={go} className="w-full max-w-sm">
    <span className="h-12 w-12 rounded-full bg-white grid place-items-center text-black"><Asterisk size={24} strokeWidth={2.2} /></span>
    <h1 className="font-display text-[2rem] leading-tight text-ink mt-5">Godrej Manufacturing Intelligence</h1>
    {byKey ? <><label htmlFor="key" className="block text-sm text-soft mt-4 mb-1.5">Your access key</label>
      <Input id="key" type="password" autoComplete="off" autoFocus className="w-full" value={k} onChange={e => setK(e.target.value)} /></>
      : <><label htmlFor="name" className="block text-sm text-soft mt-4 mb-1.5">Your name</label><Input id="name" autoComplete="username" autoFocus className="w-full" value={n} onChange={e => setN(e.target.value)} />
        <label htmlFor="pw" className="block text-sm text-soft mt-4 mb-1.5">Password</label><Input id="pw" type="password" autoComplete="current-password" className="w-full" value={pw} onChange={e => setPw(e.target.value)} /></>}
    {err && <div className="mt-3"><ErrorBox message={err} /></div>}
    <div className="mt-4"><Btn type="submit" disabled={busy || (byKey ? !k.trim() : !n.trim() || !pw)}>Sign in</Btn><button type="button" className="ml-4 text-sm text-muted underline cursor-pointer" onClick={() => { setByKey(!byKey); setErr('') }}>{byKey ? 'Use a password' : 'Use an access key'}</button></div>
  </form></div></>
}

/** Loads who is signed in before the app, and shows the sign-in form when the server asks for a key. */
export function SignedIn({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null); const [ask, setAsk] = useState(false); const [err, setErr] = useState('')
  const load = () => api<Me>('/api/me').then(m => { setMe(m); setAsk(false) }).catch(e => e.code === 'sign_in' ? setAsk(true) : setErr(e.message))
  useEffect(() => {
    load()
    const f = () => { setMe(null); setAsk(true) }
    window.addEventListener('gmi-sign-in', f); return () => window.removeEventListener('gmi-sign-in', f)
  }, [])
  if (ask) return <SignIn again={load} />
  if (!me) return err ? <div className="p-6"><ErrorBox message={err} /></div> : <Spinner />
  return <C.Provider value={me}>{children}</C.Provider>
}
