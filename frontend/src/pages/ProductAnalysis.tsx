import { useApp } from '../ctx'
import { Card, Empty, ErrorBox, FilterBar, Spinner } from '../components/ui'
import { fmt, pct, useFetch } from '../lib'

export default function ProductAnalysis() {
  const { query, datasetId } = useApp()
  const { data: d, loading, error } = useFetch<any>(datasetId ? `/api/products/analysis?${query()}` : null)
  if (error) return <><h1 className="font-display text-[2rem] leading-tight text-ink mb-4">Product Analysis</h1><FilterBar showPlants /><ErrorBox message={error} /></>
  if (!d) return <Spinner />
  const groups: Record<string, any[]> = {}
  ;(d.rows || []).forEach((r: any) => (groups[r.product] ||= []).push(r))
  return (
    <div>
      <h1 className="font-display text-[2rem] leading-tight text-ink mb-4">Product Analysis</h1>
      <FilterBar showPlants />
      {d.empty || !d.rows.length ? <Empty title="No product-level data" hint={d.message || 'The selected dataset has no product column, or no rows match the filters.'} /> : <>
        <p className="text-sm text-soft mb-3">How each plant performs on each product. Costs are compared within a product only (a soap and a hair-care product are not comparable per unit). The best plant per measure is marked.</p>
        <div className="space-y-4">{Object.entries(groups).map(([prod, rows]) => {
          const best = (k: string, low = true) => { const v = rows.map(r => r[k]).filter(x => x != null); return v.length > 1 ? (low ? Math.min(...v) : Math.max(...v)) : null }
          const mark = (r: any, k: string, low = true) => best(k, low) != null && r[k] === best(k, low) ? 'font-semibold text-good' : ''
          return <Card key={prod} title={<>{prod} <span className="text-muted font-normal">· {rows[0].category}</span></>}>
            <table className="w-full"><thead><tr><th>Plant</th><th>Production (units)</th><th>Cost / unit</th><th>Cost index</th><th>Acceptance</th><th>Plan achievement</th><th>Utilization</th><th>On-time delivery</th></tr></thead>
              <tbody>{rows.map(r => <tr key={r.plant_id}><td>{r.plant}</td><td>{fmt(r.total_production)}</td><td className={mark(r, 'cost_per_unit')}>{r.cost_per_unit != null ? '₹' + r.cost_per_unit.toFixed(2) : 'n/a'}</td>
                <td className={mark(r, 'cost_index')}>{r.cost_index?.toFixed(3) ?? 'n/a'}</td><td className={mark(r, 'acceptance_rate', false)}>{r.acceptance_rate != null ? pct(r.acceptance_rate, 2) : 'n/a'}</td>
                <td>{r.target_achievement != null ? pct(r.target_achievement) : 'n/a'}</td><td>{r.capacity_utilization != null ? pct(r.capacity_utilization) : 'n/a'}</td><td className={mark(r, 'on_time_delivery', false)}>{r.on_time_delivery != null ? pct(r.on_time_delivery) : 'n/a'}</td></tr>)}</tbody></table></Card>
        })}</div>
        {d.records_without_product > 0 && <p className="text-xs text-muted mt-3">{fmt(d.records_without_product)} records have no product and are excluded here.</p>}
        <p className="text-xs text-muted mt-3">{d.note}</p></>}
    </div>)
}
