import { useState } from 'react'
import { useApp } from '../ctx'
import { useWords, Word } from '../prefs'
import { day, fmt, pct, shortPlant, useFetch } from '../lib'
import { Btn, Card, Drawer, Empty, ErrorBox, Spinner } from './ui'
import ScoreExplain from './ScoreExplain'

const FEW = 6
/** The measures that decide between plants, most important first. `of` is the measure whose score stands behind the figure, `low`: less is better.
 *  Capacity used has no best plant: a high share can mean a good load or no room left. */
const ROWS: { key: string; name: Word; sub?: Word; of?: string; low?: boolean; d: number }[] = [
  { key: 'cost_deviation_pct', name: 'k_cost', sub: 'k_cost_s', of: 'cost_index', low: true, d: 1 }, { key: 'on_time_delivery', name: 'k_late', of: 'on_time_delivery', d: 1 }, { key: 'rejection_rate', name: 'k_rej', of: 'acceptance_rate', low: true, d: 1 },
  { key: 'target_achievement', name: 'k_plan', of: 'target_achievement', d: 1 }, { key: 'machine_availability', name: 'k_mach', of: 'machine_availability', d: 1 }, { key: 'lead_time_days', name: 'k_lead', of: 'lead_time_days', low: true, d: 1 }, { key: 'capacity_utilization', name: 'k_cap', d: 0 }]

const measure = (p: any, key?: string): any => Object.values(p.categories as Record<string, any>).flatMap(c => c.metrics).find((m: any) => m.key === key)
/** As shown, so that two plants with the same figure on the screen are both best or both not. */
const shown = (r: typeof ROWS[number], p: any) => { const v = p.kpis?.[r.key]; return v == null ? null : Number((r.key === 'lead_time_days' ? v : v * 100).toFixed(r.d)) }

export default function Compare() {
  const { query, datasetId, filters, setFilters } = useApp(), { t } = useWords(), { data: d, error } = useFetch<any>(datasetId ? `/api/rankings?${query()}` : null), [sel, setSel] = useState<any>(null), [all, setAll] = useState(false)
  if (error) return <ErrorBox message={error} />
  if (!d) return <Spinner />
  if (d.empty || !d.plants.length) return <Empty title="No plants to compare" hint={d.message} />
  const list: any[] = [...d.plants].sort((a, b) => (a.rank ?? 1e9) - (b.rank ?? 1e9)), ranked = list.filter(p => p.status === 'ranked'), plants = all ? list : list.slice(0, FEW)
  const set = !!(filters.date_from || filters.date_to || filters.product_id || filters.category_id || filters.plant_ids.length)
  const text = (r: typeof ROWS[number], p: any) => { const v = shown(r, p); return v == null ? null : r.key === 'lead_time_days' ? t('k_days', { n: fmt(v, 1) }) : r.key === 'cost_deviation_pct' ? v === 0 ? '0.0%' : t(v > 0 ? 'k_above' : 'k_below', { n: `${Math.abs(v).toFixed(1)}%` }) : `${v.toFixed(r.d)}%` }
  const mark = (r: typeof ROWS[number], p: any): 'best' | 'weak' | null => {
    const v = shown(r, p), xs = ranked.map(x => shown(r, x)).filter((x): x is number => x != null)
    if (!r.of || v == null || p.status !== 'ranked' || new Set(xs).size < 2) return null
    const [good, bad] = r.low ? [Math.min(...xs), Math.max(...xs)] : [Math.max(...xs), Math.min(...xs)]
    return v === good ? 'best' : v === bad && (measure(p, r.of)?.score ?? 100) < 75 ? 'weak' : null
  }
  const Cell = ({ r, p }: { r: typeof ROWS[number]; p: any }) => { const x = text(r, p), m = mark(r, p), part = measure(p, r.of)?.filled
    return <span className="inline-flex flex-wrap items-baseline gap-x-2 max-lg:justify-end"><span className={`tabular-nums ${x == null ? 'text-muted' : m === 'best' ? 'text-ink font-semibold' : 'text-soft'}`}>{x ?? t('k_none')}</span>{m && <span className={`text-xs ${m === 'best' ? 'text-good' : 'text-bad'}`}>{t(m === 'best' ? 'k_best' : 'k_weak')}</span>}{x != null && part != null && part < .995 && <span className="basis-full text-xs text-warn">{t('k_part', { n: pct(part, 0) })}</span>}</span> }
  const Overall = ({ p }: { p: any }) => <span className="whitespace-nowrap">{p.status !== 'ranked' || p.overall_score == null ? <span className="text-muted">{t('k_none')}</span> : <><span className="font-display text-figure text-ink">{Number(p.overall_score).toFixed(1)}</span><span className="text-sm text-muted"> / 100</span></>}</span>
  const Rank = ({ p }: { p: any }) => p.status !== 'ranked' ? <span className="text-xs text-warn font-normal">{t('k_unr')}</span> : <span className={`inline-block text-xs ${p.rank === 1 ? 'solid rounded-full px-2.5 py-px font-semibold' : 'text-muted font-normal'}`}>{t('k_rank', { n: p.rank })}</span>
  const factor = (p: any, up: boolean) => { const f = [...(p.key_factors ?? [])].filter(x => up ? x.points_vs_network_avg > 0 : x.points_vs_network_avg < 0).sort((a, b) => up ? b.points_vs_network_avg - a.points_vs_network_avg : a.points_vs_network_avg - b.points_vs_network_avg)[0]; return f ? f.label : '–' }
  return <div data-compare>
    {set && <div className="mb-4 flex flex-wrap items-center gap-3 text-sm text-warn"><p>{t('k_filt')}</p><Btn kind="ghost" onClick={() => setFilters({ ...filters, date_from: '', date_to: '', category_id: null, product_id: null, plant_ids: [] })}>{t('k_clear')}</Btn></div>}
    <Card title={t('k_side')} action={<span className="text-sm text-muted">{t('k_period', { a: day(d.period.date_from), b: day(d.period.date_to) })}</span>}>
      <div className="hidden lg:block"><table className="w-full table-fixed" style={{ minWidth: `${12 + plants.length * 8}rem` }}><thead><tr><td className="w-[12.5rem] xl:w-[15rem]" />{plants.map(p => <th key={p.plant_id} scope="col" className="!text-base align-bottom"><button type="button" title="How the score is made up" onClick={() => setSel(p)} className="link font-semibold cursor-pointer">{shortPlant(p.plant)}</button><span className="block mt-1"><Rank p={p} /></span></th>)}</tr></thead>
        <tbody><tr><th scope="row" className="!text-sm !text-soft !whitespace-normal">{t('k_score')}</th>{plants.map(p => <td key={p.plant_id} data-m="score" data-plant={p.plant_id}><Overall p={p} /></td>)}</tr>
          {ROWS.map(r => <tr key={r.key}><th scope="row" className="!text-sm !text-soft !whitespace-normal">{t(r.name)}{r.sub && <span className="block text-xs text-muted font-normal">{t(r.sub)}</span>}</th>{plants.map(p => <td key={p.plant_id} className="!text-base" data-m={r.key} data-plant={p.plant_id}><Cell r={r} p={p} /></td>)}</tr>)}
          {[true, false].map(up => <tr key={String(up)}><th scope="row" className={`!text-sm !text-soft !whitespace-normal ${up ? '' : 'border-b-0'}`}>{t(up ? 'k_up' : 'k_down')}</th>{plants.map(p => <td key={p.plant_id} className="text-soft">{factor(p, up)}</td>)}</tr>)}</tbody></table></div>
      <div className="lg:hidden space-y-6"><section><h3 className="text-soft font-medium">{t('k_score')}</h3><ul className="divide-y divide-line">{plants.map(p => <li key={p.plant_id} className="py-2 flex items-center gap-3"><span className="flex-1"><button type="button" onClick={() => setSel(p)} className="link cursor-pointer mr-3 py-1">{shortPlant(p.plant)}</button><Rank p={p} /></span><span data-m="score" data-plant={p.plant_id}><Overall p={p} /></span></li>)}</ul></section>
        {ROWS.map(r => <section key={r.key}><h3 className="text-soft font-medium">{t(r.name)}{r.sub && <span className="block text-sm text-muted font-normal">{t(r.sub)}</span>}</h3><ul className="divide-y divide-line">{plants.map(p => <li key={p.plant_id} className="py-2 flex justify-between gap-3"><span className="text-soft">{shortPlant(p.plant)}</span><span className="text-right" data-m={r.key} data-plant={p.plant_id}><Cell r={r} p={p} /></span></li>)}</ul></section>)}</div>
      <p className="text-xs text-muted mt-4">{t('k_note')}{d.unscored?.length > 0 && ` ${t('k_unsc', { p: d.unscored.map((u: any) => shortPlant(u.plant)).join(', ') })}.`}</p>
      {list.length > FEW && !all && <div className="mt-3"><Btn kind="ghost" onClick={() => setAll(true)}>{t('k_all', { n: list.length })}</Btn></div>}</Card>
    <Drawer open={!!sel} onClose={() => setSel(null)} title={sel?.plant}>{sel && <ScoreExplain r={sel} />}</Drawer></div>
}
