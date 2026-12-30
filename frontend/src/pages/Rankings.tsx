import { useState } from 'react'
import { Download, ArrowDown, ArrowUp, Minus } from 'lucide-react'
import { useApp } from '../ctx'
import { Badge, Btn, Card, Drawer, Empty, ErrorBox, FilterBar, ScoreCell, Spinner } from '../components/ui'
import { DatasetFreshness, LowCoverage, Score } from '../components/reliability'
import ScoreExplain from '../components/ScoreExplain'
import Compare from '../components/compare'
import { usePrefs } from '../prefs'
import { download, pct, score, useFetch } from '../lib'
import { PageTitle } from '../components/page'

const CATS = ['production', 'cost', 'quality', 'capacity', 'operational', 'delivery', 'resource']

export default function Rankings() {
  const { query, datasetId } = useApp(), { view } = usePrefs()
  const { data: d, error } = useFetch<any>(datasetId ? `/api/rankings?${query()}` : null)
  const [sel, setSel] = useState<any>(null)
  const [dlErr, setDlErr] = useState('')
  const exp = async (f: string) => { try { setDlErr(''); await download(`/api/export/rankings?${query({ format: f })}`) } catch (e: any) { setDlErr(e.message) } }
  if (error) return <><PageTitle /><DatasetFreshness /><FilterBar /><ErrorBox message={error} /></>
  if (!d) return <Spinner />
  const active = d.empty ? [] : CATS.filter(c => d.weights[c] > 0)
  return (
    <div>
      <div className="flex items-center justify-between mb-4"><PageTitle className="" />
        {!d.empty && <div className="flex gap-2"><Btn kind="ghost" onClick={() => exp('csv')}><Download size={14} />CSV</Btn><Btn kind="ghost" onClick={() => exp('xlsx')}><Download size={14} />Excel</Btn></div>}</div>
      
      <FilterBar />
      {dlErr && <ErrorBox message={dlErr} />}
      {d.empty ? <Empty title="No ranking available" hint={d.message} /> : <>
        {view === 'full' && <div className="mb-4"><Compare /></div>}{/* the simple view already shows it above */}
        <Card title="Scores by Category" info={<>Period {d.period.date_from} to {d.period.date_to}{d.previous_period ? ` · compared with ${d.previous_period.date_from} to ${d.previous_period.date_to}` : ' · choose a date range to compare with the previous period'}. Click a plant to see how its score is built. Weights are set in Settings. A plant is ranked only when at least {pct(d.min_coverage, 0)} of the scoring weight has data.</>}>
          <div className="overflow-x-auto"><table className="w-full">
            <thead><tr><th>Rank</th><th>Plant</th><th>Score and Data Behind It</th>{active.map(c => <th key={c}>{c[0].toUpperCase() + c.slice(1)} <span className="text-dim">{d.weights[c]}%</span></th>)}<th>Versus Previous</th></tr></thead>
            <tbody>{d.plants.filter((p: any) => p.status === 'ranked').map((p: any) => (
              <tr key={p.plant_id} className="hover:bg-card2 cursor-pointer" onClick={() => setSel(p)} tabIndex={0} onKeyDown={e => e.key === 'Enter' && setSel(p)}>
                <td className="font-semibold">{p.rank ?? '–'}</td>
                <td className="font-medium text-accent">{p.plant}{p.reliability?.level === 'partial' && <span className="ml-2"><Badge tone="amber">compare with care</Badge></span>}</td>
                <td><Score p={p} /></td>
                {active.map(c => <td key={c}><ScoreCell v={p.categories[c].score} /></td>)}
                <td>{p.score_change == null ? <span className="text-dim">–</span> : <span className={`inline-flex items-center gap-1 ${p.score_change > 0.05 ? 'text-good' : p.score_change < -0.05 ? 'text-bad' : 'text-muted'}`}>
                  {p.score_change > 0.05 ? <ArrowUp size={14} /> : p.score_change < -0.05 ? <ArrowDown size={14} /> : <Minus size={14} />}{score(Math.abs(p.score_change))}
                  {p.rank_change ? <span className="text-xs text-muted">(rank {p.rank_change > 0 ? '+' : ''}{p.rank_change})</span> : null}</span>}</td>
              </tr>))}</tbody></table></div>
          {!d.plants.some((p: any) => p.status === 'ranked') && <p className="text-sm text-soft py-3">No plant has enough data to be ranked. See why below.</p>}
        </Card>
        <div className="mt-4"><LowCoverage plants={d.plants} /></div>
        <div className="grid md:grid-cols-2 gap-4 mt-4">
          {d.plants.filter((p: any) => p.status === 'ranked').map((p: any) => (
            <Card key={p.plant_id} title={`${p.rank}. ${p.plant}`}>
              <div className="text-sm space-y-2">
                <div><span className="text-good font-medium">Strengths: </span>{p.strengths.map((s: string) => s.split(':')[0]).join(', ') || 'none above network average'}</div>
                <div><span className="text-bad font-medium">Weaknesses: </span>{p.weaknesses.map((s: string) => s.split(':')[0]).join(', ') || 'none'}</div>
                <div className="text-soft">Biggest drivers: {p.key_factors.slice(0, 2).map((f: any) => `${f.label} (${f.points_vs_network_avg >= 0 ? '+' : ''}${f.points_vs_network_avg.toFixed(1)} pts)`).join(', ')}</div>
              </div></Card>))}
        </div>
        {d.unscored?.length > 0 && <Card className="mt-4" title="Insufficient data"><p className="text-sm text-soft">{d.unscored.map((u: any) => u.plant).join(', ')}: registered, but this dataset has no production records for them. They are ranked automatically once records exist.</p></Card>}
        <p className="text-xs text-muted mt-4">A high overall rank does not mean a plant is the best one for every product; use Plant selection for a product-specific ranking and Disruption simulation to split an order.</p>
      </>}
      <Drawer open={!!sel} onClose={() => setSel(null)} title={sel?.plant}>{sel && <ScoreExplain r={sel} />}</Drawer>
    </div>)
}
