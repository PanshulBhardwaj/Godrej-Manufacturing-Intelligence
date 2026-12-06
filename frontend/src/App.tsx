import { NavLink, Route, Routes, Navigate } from 'react-router-dom'
import { Database, Factory, GitCompareArrows, LayoutDashboard, ListOrdered, Package, Settings as Cog, Target, Workflow } from 'lucide-react'
import { useApp } from './ctx'
import { Select, Badge, Spinner, ErrorBox } from './components/ui'
import Overview from './pages/Overview'
import Rankings from './pages/Rankings'
import PlantAnalytics from './pages/PlantAnalytics'
import ProductAnalysis from './pages/ProductAnalysis'
import DataManagement from './pages/DataManagement'
import MasterData from './pages/MasterData'
import SettingsPage from './pages/Settings'
import PlantSelection from './pages/PlantSelection'
import Optimization from './pages/Optimization'

const NAV = [
  { to: '/overview', label: 'Overview', icon: LayoutDashboard },
  { to: '/rankings', label: 'Plant Rankings', icon: ListOrdered },
  { to: '/plants', label: 'Plant Analytics', icon: Factory },
  { to: '/products', label: 'Product Analysis', icon: Package },
  { to: '/selection', label: 'Plant Selection', icon: Target },
  { to: '/optimization', label: 'Production Optimization', icon: Workflow },
]
const NAV2 = [
  { to: '/data', label: 'Data Management', icon: Database },
  { to: '/master', label: 'Master Data', icon: GitCompareArrows },
  { to: '/settings', label: 'Settings', icon: Cog },
]
const link = ({ isActive }: { isActive: boolean }) => `flex items-center gap-3 px-4 py-2.5 rounded-full text-sm mb-1 transition-colors duration-150 ${isActive ? 'bg-accent text-accent-ink font-medium' : 'text-soft hover:bg-card2'}`

export default function App() {
  const { datasets, datasetId, setDatasetId, dataset, error } = useApp()
  return (
    <div className="min-h-screen p-3 md:p-4 flex gap-4 bg-bg">
      <aside className="w-64 shrink-0 bg-card border border-line rounded-3xl p-4 flex flex-col sticky top-3 md:top-4 self-start h-[calc(100vh-1.5rem)] md:h-[calc(100vh-2rem)]">
        <div className="flex items-start gap-2.5 px-2 pt-2 pb-5"><span className="mt-1.5 shrink-0">
          <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true"><path d="M11 1a10 10 0 1 0 0 20z" fill="#c6e86b" /></svg></span>
          <div><div className="font-display text-[1.55rem] leading-[1.05] text-ink">Godrej<br />Manufacturing<br />Intelligence</div></div>
        </div>
        <nav aria-label="Main" className="flex-1 overflow-y-auto">
          {NAV.map(n => <NavLink key={n.to} to={n.to} className={link}><n.icon size={17} />{n.label}</NavLink>)}
          <div className="h-px bg-line my-3 mx-2" />
          {NAV2.map(n => <NavLink key={n.to} to={n.to} className={link}><n.icon size={17} />{n.label}</NavLink>)}
        </nav>
        <div className="text-[11px] text-dim px-3 pt-3 border-t border-line">Plant Performance Optimization System</div>
      </aside>
      <div className="flex-1 min-w-0 flex flex-col gap-4">
        <div className="bg-warn/10 border border-warn/30 text-warn text-xs font-medium px-5 py-2 rounded-full text-center">
          DEMO ENVIRONMENT — SIMULATED MANUFACTURING DATA. Results on simulated datasets are not Godrej performance.
        </div>
        <header className="flex items-center gap-3 flex-wrap px-1">
          <label className="text-xs text-muted" htmlFor="ds">Dataset</label>
          <Select id="ds" value={datasetId ?? ''} onChange={e => setDatasetId(Number(e.target.value))} className="min-w-[18rem] rounded-full">
            {datasets.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
          </Select>
          {dataset && <>
            <Badge tone={dataset.data_type === 'simulated' ? 'amber' : 'green'}>{dataset.data_type === 'simulated' ? 'Simulated' : 'Actual (uploaded)'}</Badge>
            <span className="text-xs text-muted">{dataset.record_count?.toLocaleString()} records · {dataset.date_min} to {dataset.date_max}</span></>}
        </header>
        <main className="flex-1 min-w-0">
          {!datasets.length && !error ? <Spinner /> : error ? <ErrorBox message={error} /> :
            <Routes>
              <Route path="/" element={<Navigate to="/overview" replace />} />
              <Route path="/overview" element={<Overview />} />
              <Route path="/rankings" element={<Rankings />} />
              <Route path="/plants" element={<PlantAnalytics />} />
              <Route path="/plants/:id" element={<PlantAnalytics />} />
              <Route path="/products" element={<ProductAnalysis />} />
              <Route path="/selection" element={<PlantSelection />} />
              <Route path="/optimization" element={<Optimization />} />
              <Route path="/data" element={<DataManagement />} />
              <Route path="/master" element={<MasterData />} />
              <Route path="/settings" element={<SettingsPage />} />
            </Routes>}
        </main>
      </div>
    </div>)
}
