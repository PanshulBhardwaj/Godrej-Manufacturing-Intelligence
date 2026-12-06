import { useCallback, useEffect, useState } from 'react'

export class ApiError extends Error {
  code: string; details: any
  constructor(message: string, code = 'error', details: any = null) { super(message); this.code = code; this.details = details }
}

export const getToken = () => localStorage.getItem('gmi_admin_token') || ''

async function parse(res: Response) {
  if (res.ok) return res
  let err: any = null
  try { err = (await res.json()).error } catch { /* not json */ }
  throw new ApiError(err?.message || `Request failed (${res.status})`, err?.code, err?.details)
}

export async function api<T = any>(path: string, opts: { method?: string; body?: any; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = {}
  const t = getToken(); if (t) headers['X-Admin-Token'] = t
  let body: any
  if (opts.form) body = opts.form
  else if (opts.body !== undefined) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(opts.body) }
  let res: Response
  try { res = await fetch(path, { method: opts.method || (body ? 'POST' : 'GET'), headers, body }) }
  catch { throw new ApiError('Cannot reach the server. Check that the backend is running.', 'network') }
  await parse(res)
  return res.json()
}

export async function download(path: string, body?: any, fallbackName = 'report') {
  const headers: Record<string, string> = {}
  if (body) headers['Content-Type'] = 'application/json'
  const res = await fetch(path, { method: body ? 'POST' : 'GET', headers, body: body ? JSON.stringify(body) : undefined })
  await parse(res)
  const cd = res.headers.get('Content-Disposition') || ''
  const name = /filename="?([^"]+)"?/.exec(cd)?.[1] || fallbackName
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a'); a.href = url; a.download = name; a.click(); URL.revokeObjectURL(url)
}

export function useFetch<T = any>(path: string | null) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [n, setN] = useState(0)
  useEffect(() => {
    if (!path) { setData(null); return }
    let alive = true
    setLoading(true); setError(null)
    api<T>(path).then(d => alive && setData(d)).catch(e => alive && setError(e.message)).finally(() => alive && setLoading(false))
    return () => { alive = false }
  }, [path, n])
  const reload = useCallback(() => setN(x => x + 1), [])
  return { data, error, loading, reload }
}

export const fmt = (v: any, d = 0) => v == null ? '–' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: d, minimumFractionDigits: d })
export const pct = (v: any, d = 1) => v == null ? '–' : `${(Number(v) * 100).toFixed(d)}%`
export const inr = (v: any) => v == null ? '–' : v >= 1e7 ? `₹${(v / 1e7).toFixed(2)} Cr` : v >= 1e5 ? `₹${(v / 1e5).toFixed(2)} L` : `₹${fmt(v)}`
export const score = (v: any) => v == null ? '–' : Number(v).toFixed(1)
export const scoreTone = (v: number | null | undefined) => v == null ? 'text-dim' : v >= 75 ? 'text-good' : v >= 55 ? 'text-warn' : 'text-bad'
export const scoreBg = (v: number | null | undefined) => v == null ? 'bg-card2 text-dim' : v >= 75 ? 'bg-good/15 text-good' : v >= 55 ? 'bg-warn/15 text-warn' : 'bg-bad/15 text-bad'
export const PALETTE = ['#c6e86b', '#f0a45b', '#7fd1ae', '#8fa8ff', '#e57f8b', '#b79cff']
export const monthLabel = (s: string) => new Date(s + 'T00:00:00').toLocaleDateString('en-GB', { month: 'short', year: '2-digit' })

export const FIELD_UNITS: Record<string, string> = {}
