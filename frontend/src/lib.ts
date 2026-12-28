import { useCallback, useEffect, useRef, useState } from 'react'

export class ApiError extends Error {
  code: string; details: any
  constructor(message: string, code = 'error', details: any = null) { super(message); this.code = code; this.details = details }
}

export const getToken = () => localStorage.getItem('gmi_admin_token') || ''
export const getKey = () => { try { return localStorage.getItem('gmi_access_key') || '' } catch { return '' } }
export const setKey = (k: string) => { if (k) localStorage.setItem('gmi_access_key', k); else localStorage.removeItem('gmi_access_key') }
/** Who is asking. The server decides what that allows; nothing in the browser does. */
export const authHeaders = (): Record<string, string> => { const t = getToken(), k = getKey(); return { 'X-Requested-With': 'gmi', ...(t ? { 'X-Admin-Token': t } : {}), ...(k ? { 'X-Access-Key': k } : {}) } }

async function parse(res: Response) {
  if (res.ok) return res
  let err: any = null
  try { err = (await res.json()).error } catch { /* not json */ }
  if (err?.code === 'sign_in') window.dispatchEvent(new Event('gmi-sign-in'))
  throw new ApiError(err?.message || `Request failed (${res.status})`, err?.code, err?.details)
}

type Opts = { method?: string; body?: any; form?: FormData }
export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> { return (await call(path, opts)).json() }

async function call(path: string, opts: Opts = {}): Promise<Response> {
  const headers: Record<string, string> = authHeaders()
  let body: any
  if (opts.form) body = opts.form
  else if (opts.body !== undefined) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(opts.body) }
  let res: Response
  try { res = await fetch(path, { method: opts.method || (body ? 'POST' : 'GET'), headers, body }) }
  catch { throw new ApiError('Cannot reach the server. Check that the backend is running.', 'network') }
  await parse(res)
  if ((opts.method || (body ? 'POST' : 'GET')) !== 'GET' && !path.startsWith('/api/allocation/evaluate')) forget()          // something was saved: nothing older may be shown again
  return res
}

export async function download(path: string, body?: any, fallbackName = 'report') {
  const headers: Record<string, string> = authHeaders()
  if (body) headers['Content-Type'] = 'application/json'
  const res = await fetch(path, { method: body ? 'POST' : 'GET', headers, body: body ? JSON.stringify(body) : undefined })
  await parse(res)
  const cd = res.headers.get('Content-Disposition') || ''
  const name = /filename="?([^"]+)"?/.exec(cd)?.[1] || fallbackName
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a'); a.href = url; a.download = name; a.click(); URL.revokeObjectURL(url)
}

// How many page loads are in flight: the shell shows one bar, so old numbers never sit silently under new filters.
let inFlight = 0
const watchers = new Set<(n: number) => void>()
function busy(d: number) { inFlight += d; watchers.forEach(w => w(inFlight)) }
export function useBusy() {
  const [n, setN] = useState(inFlight)
  useEffect(() => { watchers.add(setN); return () => { watchers.delete(setN) } }, [])
  return n > 0
}

// Pages already seen are shown at once and checked again in the background. Only the text is kept, so no page can alter what another one gets.
const kept = new Map<string, string>(), asked = new Map<string, Promise<string>>()
export function forget() { kept.clear(); asked.clear() }
window.addEventListener('gmi-sign-in', forget)
const slot = (path: string) => `${getKey()}|${getToken()}|${path}`
/** The same question asked twice at the same moment goes to the server once. */
function load(path: string): Promise<string> {
  const k = slot(path), now = asked.get(k)
  if (now) return now
  const p: Promise<string> = call(path).then(r => r.text()).then(t => {
    if (asked.get(k) === p) { kept.delete(k); kept.set(k, t); if (kept.size > 150) kept.delete(kept.keys().next().value!) }      // not kept if something was saved meanwhile
    return t
  }).finally(() => { if (asked.get(k) === p) asked.delete(k) })
  asked.set(k, p)
  return p
}

export function useFetch<T = any>(path: string | null) {
  const seen = path ? kept.get(slot(path)) : undefined
  const [data, setData] = useState<T | null>(() => seen === undefined ? null : JSON.parse(seen))
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [n, setN] = useState(0)
  const shown = useRef<string | undefined>(seen)
  useEffect(() => {
    if (!path) { setData(null); shown.current = undefined; return }
    let alive = true
    const have = kept.get(slot(path)), show = (t: string) => { if (t !== shown.current) { shown.current = t; setData(JSON.parse(t)) } }
    setError(null)
    if (have !== undefined) show(have); else { setLoading(true); busy(1) }
    load(path).then(t => { if (alive) show(t) }).catch(e => { if (alive) setError(e.message) }).finally(() => { if (have === undefined) busy(-1); if (alive) setLoading(false) })
    return () => { alive = false }
  }, [path, n])
  const reload = useCallback(() => { if (path) { kept.delete(slot(path)); asked.delete(slot(path)) } setN(x => x + 1) }, [path])
  return { data, error, loading, reload }
}

/** Like useFetch, but asks again every `ms` while it is a number. Used to follow work that is really running on the server. */
export function usePoll<T = any>(path: string | null, ms: (d: T | null) => number | null) {
  const f = useFetch<T>(path)
  const [live, setLive] = useState<T | null>(null)
  const data = live ?? f.data
  useEffect(() => { setLive(null) }, [f.data])
  const wait = ms(data)
  useEffect(() => {
    if (!path || wait == null) return
    let alive = true
    const t = setInterval(() => { if (!document.hidden) api<T>(path).then(d => alive && setLive(d)).catch(() => { /* keep the last answer; the next try may work */ }) }, wait)
    return () => { alive = false; clearInterval(t) }
  }, [path, wait])
  return { ...f, data }
}

const IST: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }
const utc = (s: string) => /(Z|[+-]\d\d:?\d\d)$/.test(s) ? s : s + 'Z'        // the server stores UTC; some databases drop the marker
export const when = (s?: string | null) => s ? new Date(utc(s)).toLocaleString('en-GB', IST) : '–'
export const took = (ms?: number | null) => ms == null ? '–' : ms < 1000 ? `${ms} ms` : ms < 60000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.floor(ms / 60000)} min ${Math.round(ms % 60000 / 1000)} s`

export const fmt = (v: any, d = 0) => v == null ? '–' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: d, minimumFractionDigits: d })
export const pct = (v: any, d = 1) => v == null ? '–' : `${(Number(v) * 100).toFixed(d)}%`
export const inr = (v: any): string => v == null ? '–' : v < 0 ? `−${inr(-v)}` : v >= 1e7 ? `₹${(v / 1e7).toFixed(2)} Cr` : v >= 1e5 ? `₹${(v / 1e5).toFixed(2)} L` : `₹${fmt(v)}`
export const score = (v: any) => v == null ? '–' : Number(v).toFixed(1)
export const scoreTone = (v: number | null | undefined) => v == null ? 'text-dim' : v >= 75 ? 'text-good' : v >= 55 ? 'text-warn' : 'text-bad'
export const scoreBg = (v: number | null | undefined) => v == null ? 'bg-card2 text-dim' : v >= 75 ? 'bg-good/15 text-good' : v >= 55 ? 'bg-warn/15 text-warn' : 'bg-bad/15 text-bad'
export const PALETTE = ['#ff6a1a', '#8b6cff', '#1fa463', '#f5b342', '#4dc3ff', '#e5527a']
export const monthLabel = (s: string) => new Date(s + 'T00:00:00').toLocaleDateString('en-GB', { month: 'short', year: '2-digit' })

/** Local calendar date as yyyy-mm-dd. toISOString() must not be used for this: in India it returns yesterday before 05:30. */
export const isoDate = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
export const addDays = (from: string | null, n: number) => { const d = from ? new Date(from + 'T00:00:00') : new Date(); if (isNaN(+d)) return ''; d.setDate(d.getDate() + n); return isoDate(d) }
/** First day of a window of n months ending on `end`, e.g. 30 Sep minus 1 month = 1 Sep. */
export const monthsBack = (end: string, n: number) => { const e = new Date(end + 'T00:00:00'); const next = new Date(e.getFullYear(), e.getMonth(), e.getDate() + 1); const last = new Date(next.getFullYear(), next.getMonth() - n + 1, 0).getDate(); return isoDate(new Date(next.getFullYear(), next.getMonth() - n, Math.min(next.getDate(), last))) }
/** A day. A full time stamp is turned into the local day first: in India it can already be tomorrow. */
export const day = (s: string | null | undefined) => !s ? '–' : new Date(s.length > 10 ? utc(s) : s + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
export const shortPlant = (n: string) => n.replace(/ Plant$/, '').replace(/\s*\(.*\)/, '')
