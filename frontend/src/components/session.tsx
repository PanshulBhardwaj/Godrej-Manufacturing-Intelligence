import { createContext, lazy, ReactNode, Suspense, useContext, useEffect, useState } from 'react'
import { api, setKey } from '../lib'
import { ErrorBox, Spinner } from './ui'

export type Me = { name: string; role: string; plants: number[] | null; plant_names: string[] | null; data: string[]; actions: string[]; controlled: boolean; pages: string[]; approval_limit: number | null; onboarding?: { status: 'not_started' | 'in_progress' | 'completed' | 'skipped'; version: number; completed_at: string | null; skipped_at: string | null } }
const C = createContext<Me>(null as any)
export const useMe = () => useContext(C)
export const signOut = () => { api('/api/auth/logout', { method: 'POST' }).catch(() => { /* leaving anyway */ }).finally(() => { setKey(''); location.href = '/login' }) }

const Login = lazy(() => import('../pages/Login'))

/** Loads who is signed in before the app, and shows the login page in its place when the server asks for a key. */
export function SignedIn({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null); const [ask, setAsk] = useState(false); const [err, setErr] = useState('')
  const load = () => api<Me>('/api/me').then(m => { setMe(m); setAsk(false) }).catch(e => e.code === 'sign_in' ? setAsk(true) : setErr(e.message))
  useEffect(() => {
    load()
    const f = () => { setMe(null); setAsk(true) }
    window.addEventListener('gmi-sign-in', f); return () => window.removeEventListener('gmi-sign-in', f)
  }, [])
  if (ask) return <Suspense fallback={<Spinner />}><Login again={load} /></Suspense>
  if (!me) return err ? <div className="p-6"><ErrorBox message={err} /></div> : <Spinner />
  return <C.Provider value={me}>{children}</C.Provider>
}
