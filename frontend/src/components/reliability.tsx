import { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { pct, tc } from '../lib'
import { Warn } from './info'
import { useApp } from '../ctx'
import { dayIn, useWords } from '../prefs'
import { useMe } from './session'
import { Badge, Card, ScoreCell } from './ui'

/** How old the data is. The same sentence on every page: it is worked out once, on the server. */
export function Freshness({ f, children }: { f: any; children?: ReactNode }) {
  const may = useMe().pages.includes('/data')
  if (!f) return null
  if (!f.warn) return null
  const bad = f.state === 'stale' || f.state === 'none'
  return <div role="status" aria-label="Age of the data" data-freshness={f.state} className="mb-5 flex flex-wrap items-center gap-3"><Warn short={tc(f.title)}><p className="font-semibold text-ink">{tc(f.title)}</p><p className="mt-1">{f.text}</p>{f.action && <p className="mt-1">{f.action}</p>}{children}</Warn>{bad && may && <Link to="/data" className="link text-sm">Import Data</Link>}</div>
}
/** One line at the top of every page: whose records these are, and how old. It is read before any figure below it. The choice of records is in the menu of the person. */
export function DataLine({ className = '' }: { className?: string }) {
  const { dataset: d } = useApp(), { lang, t } = useWords()
  if (!d) return null
  const f = d.freshness, demo = d.data_type !== 'actual', old = f?.days_old, age = !f?.to ? null : old > 1 ? t('age_n', { n: old }) : t(old === 1 ? 'age_1' : 'age_0')
  return <div data-line className={`flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm text-muted ${className}`}>{demo && <span className="rounded-full drop flat grey px-2.5 py-0.5 font-medium text-soft" title={d.name}>{t('practice')}</span>}<span>{f?.to ? t('upto', { d: dayIn(f.to, lang) }) : t('no_rec')}</span>
    {age && (f.warn ? <Warn short={age}><p className="font-semibold text-ink">{tc(f.title)}</p><p className="mt-1">{f.text}</p>{f.action && <p className="mt-1">{f.action}</p>}</Warn> : <span>{age}</span>)}</div>
}
/** The line above every page already gives the age of the chosen records, so nothing is repeated here. */
export const DatasetFreshness = () => null

/** A score never stands alone: the share of data behind it is always beside it. Too little data means no score. */
export const Score = ({ p, big }: { p: any; big?: boolean }) => {
  const s = p.overall_score ?? p.score, r = p.reliability
  return <span className="inline-flex items-center gap-x-2 gap-y-0.5 flex-wrap" title={r?.text}>{s == null ? <Badge tone="amber">Not scored</Badge> : big ? <span className="font-display text-4xl text-ink">{Number(s).toFixed(1)}<span className="text-base text-dim"> / 100</span></span> : <ScoreCell v={s} />}{p.coverage != null && <span className={`text-xs ${p.coverage < 0.95 ? 'text-warn' : 'text-muted'}`}>{pct(p.coverage, 0)} of data</span>}</span>
}

/** Plants without enough data: apart from the ranking, with what is missing and why that matters. */
export function LowCoverage({ plants }: { plants: any[] }) {
  const xs = plants.filter(p => p.reliability && !p.reliability.comparable)
  return !xs.length ? null : <Card title="Not ranked: too little data"><ul className="divide-y divide-line">{xs.map(p => <li key={p.plant_id} className="py-3 text-sm"><div className="flex items-center gap-3 flex-wrap"><span className="text-ink font-medium">{p.plant}</span><Badge tone="amber">{p.reliability.label}</Badge><span className="text-xs text-warn">{pct(p.coverage, 0)} of data</span></div><p className="text-soft mt-1.5 max-w-3xl">{p.reliability.text}</p><Missing r={p.reliability} />
    {p.partial_score != null && <details className="mt-1.5 text-xs text-muted"><summary className="cursor-pointer">What the Available Data Alone Would Give</summary><p className="mt-1">{Number(p.partial_score).toFixed(1)}, from {pct(p.coverage, 0)} of the weight. It is shown for explanation only and must not be compared with other plants.</p></details>}</li>)}</ul></Card>
}
export const Missing = ({ r }: { r: any }) => !r?.missing?.length ? null : <p className="text-xs text-muted mt-1.5">Missing: {r.missing.map((m: any) => `${m.metric.replace(/ \(.*\)/, '')}${m.filled > 0 ? ` (${pct(m.filled, 0)} filled in)` : ''}`).join(', ')}.</p>
