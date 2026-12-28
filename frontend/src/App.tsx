import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { NavLink, Route, Routes, Navigate, useLocation, Link } from 'react-router-dom'
import { Target, ALargeSmall, Asterisk, Factory, HelpCircle, Home as House, LayoutGrid, Loader2, MessageCircleQuestion, Settings as Cog, UploadCloud, X } from 'lucide-react'
import { useApp } from './ctx'
import { useMe } from './components/session'
import { PageHelp } from './components/help'
import { useBusy, usePoll } from './lib'
import { Select, Badge, Spinner, ErrorBox } from './components/ui'
import { Glide, Safe, Short, SlideNav } from './components/simple'
import { Prefs, setPrefs, usePrefs, useWords } from './prefs'
import Home from './pages/Home'

const Overview = lazy(() => import('./pages/Overview'))
const MyPlants = lazy(() => import('./pages/MyPlants'))
const Problems = lazy(() => import('./pages/Problems'))
const More = lazy(() => import('./pages/More'))
const Choose = lazy(() => import('./pages/Choose'))
const Add = lazy(() => import('./pages/Add'))

const Rankings = lazy(() => import('./pages/Rankings'))
const PlantAnalytics = lazy(() => import('./pages/PlantAnalytics'))
const ProductAnalysis = lazy(() => import('./pages/ProductAnalysis'))
const DataManagement = lazy(() => import('./pages/DataManagement'))
const MasterData = lazy(() => import('./pages/MasterData'))
const SettingsPage = lazy(() => import('./pages/Settings'))
const PlantSelection = lazy(() => import('./pages/PlantSelection'))
const Optimization = lazy(() => import('./pages/Optimization'))
const Backtest = lazy(() => import('./pages/Backtest'))
const Robustness = lazy(() => import('./pages/Robustness'))
const Allocation = lazy(() => import('./pages/Allocation'))
const Profit = lazy(() => import('./pages/Profit'))
const Decisions = lazy(() => import('./pages/Decisions'))
const Ask = lazy(() => import('./pages/Ask'))
const Logistics = lazy(() => import('./pages/Logistics'))
const Automations = lazy(() => import('./pages/Automations'))
const AutomationDetail = lazy(() => import('./pages/AutomationDetail'))
const AutomationRun = lazy(() => import('./pages/AutomationRun'))
const Approvals = lazy(() => import('./pages/Approvals'))
const DemandStock = lazy(() => import('./pages/DemandStock'))
const Sustainability = lazy(() => import('./pages/Sustainability'))
const Maximise = lazy(() => import('./pages/Maximise'))
const Investments = lazy(() => import('./pages/Investments'))
const Manpower = lazy(() => import('./pages/Manpower'))
const Guide = lazy(() => import('./pages/Guide'))
const RootCause = lazy(() => import('./pages/RootCause'))
const Investigations = lazy(() => import('./pages/Investigations'))

const GROUPS = [
  { name: 'Dashboard', items: [['/overview', 'Overview'], ['/rankings', 'Plant Rankings'], ['/plants', 'Plant Analytics'], ['/products', 'Product Analysis'], ['/root-cause', 'Root Cause'], ['/demand', 'Demand & Stock'], ['/manpower', 'Manpower'], ['/sustainability', 'Sustainability']] },
  { name: 'Ask', items: [['/ask', 'Ask a question']] },
  { name: 'Automate', items: [['/automations', 'Automations'], ['/investigations', 'Investigations'], ['/approvals', 'Approvals']] },
  { name: 'Decide', items: [['/choose', 'Best plant'], ['/allocation', 'Order Allocation'], ['/selection', 'Plant Selection'], ['/optimization', 'Production Optimization']] },
  { name: 'Profit', items: [['/profit', 'Profit Analytics'], ['/maximise', 'Company Profit'], ['/investments', 'Investments'], ['/decisions', 'Decisions']] },
  { name: 'Trust', items: [['/backtest', 'Backtest & Impact'], ['/robustness', 'Robustness Check']] },
  { name: 'Data', items: [['/data', 'Data Management'], ['/master', 'Master Data'], ['/logistics', 'Logistics & Prices']] },
]

/** How the app looks and which records it shows. One place instead of a row of controls on every page. */
function Display() {
  const p = usePrefs(), { t } = useWords(), { datasets, datasetId, setDatasetId } = useApp(), [open, setOpen] = useState(false), box = useRef<HTMLDivElement>(null)
  useEffect(() => { if (!open) return; const f = (e: any) => { if (e.key === 'Escape' || (e.type === 'pointerdown' && !box.current?.contains(e.target))) setOpen(false) }; document.addEventListener('keydown', f); document.addEventListener('pointerdown', f); return () => { document.removeEventListener('keydown', f); document.removeEventListener('pointerdown', f) } }, [open])
  const Pick = <K extends keyof Prefs>({ k, label, xs }: { k: K; label: string; xs: [Prefs[K], string][] }) => <div role="group" aria-label={label}><p className="text-sm text-muted mb-1.5">{label}</p><div className="flex rounded-2xl bg-black/30 p-1">{xs.map(([v, l]) => <button key={v} type="button" aria-pressed={p[k] === v} onClick={() => setPrefs({ [k]: v })} className={`press flex-1 rounded-xl px-3 py-2.5 cursor-pointer ${p[k] === v ? 'lens text-ink font-medium' : 'text-soft'}`}>{l}</button>)}</div></div>
  return <div ref={box} className="relative"><button type="button" aria-expanded={open} aria-label={t('display')} title={t('display')} onClick={() => setOpen(!open)} className="press bar h-12 w-12 rounded-full grid place-items-center text-ink cursor-pointer">{open ? <X size={20} /> : <ALargeSmall size={22} />}</button>
    {open && <div className="sheet absolute right-0 top-14 z-50 w-80 max-w-[calc(100vw-1.5rem)] rounded-3xl p-5 space-y-4">
      <Pick k="view" label={t('view')} xs={[['simple', t('simple')], ['full', t('full')]]} />
      {p.view === 'simple' && <Pick k="lang" label={t('language')} xs={[['en', 'English'], ['hi', 'हिंदी']]} />}
      <Pick k="size" label={t('size')} xs={[['normal', t('n_')], ['big', t('big')], ['huge', t('huge')]]} />
      <label className="block text-sm text-muted">{t('records')}<Select value={datasetId ?? ''} onChange={e => setDatasetId(Number(e.target.value))} className="mt-1.5 w-full !py-2.5">{datasets.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></label></div>}</div>
}

const TABS = [['/home', 'home', House], ['/choose', 'choose', Target], ['/my-plants', 'plants', Factory], ['/ask', 'ask', MessageCircleQuestion], ['/add', 'add', UploadCloud], ['/more', 'more', LayoutGrid]] as const

function Simple({ busy, waiting, children }: { busy: boolean; waiting: number; children: any }) {
  const { dataset } = useApp(), me = useMe(), { t } = useWords(), { pathname } = useLocation(), tabs = TABS.filter(([to]) => me.pages.includes(to))
  const on = tabs.find(([to]) => pathname === to || pathname.startsWith(to + '/'))?.[0] ?? (pathname === '/data' ? '/add' : '/more')
  useEffect(() => { window.scrollTo(0, 0) }, [pathname])
  return <div className="relative z-10 min-h-screen px-4 md:px-6 pb-32 md:pb-16"><Loading on={busy} />
    <header className="sticky top-0 z-40 pt-3 md:pt-4 flex items-center gap-3 max-w-6xl mx-auto"><Link to="/home" aria-label={t('home')} className="press h-12 w-12 rounded-full bg-white grid place-items-center text-black shrink-0"><Asterisk size={24} strokeWidth={2.2} /></Link>
      <SlideNav on={on} className="relative hidden md:flex bar rounded-full p-1.5 mx-auto" item="rounded-full px-4 lg:px-5 py-2.5 gap-2" tabs={tabs.map(([to, k, I]) => ({ to, label: t(k), I, dot: k === 'more' && waiting > 0 }))} />
      <span className="flex-1 md:hidden" /><Display /></header>
    {dataset && dataset.data_type !== 'actual' && <p className="text-center text-warn text-sm mt-4">{t('practice')}</p>}
    <div className="mt-6 md:mt-10 max-w-6xl mx-auto"><Glide order={tabs.findIndex(([to]) => to === on)}>{children}</Glide></div>
    <SlideNav on={on} className="md:hidden fixed inset-x-3 bottom-3 z-40 bar rounded-[1.9rem] p-1.5 flex" item="flex-1 min-w-0 rounded-[1.5rem] py-2 flex-col gap-0.5 text-[11px] leading-tight text-center" tabs={tabs.map(([to, k, I]) => ({ to, label: t(k), I, dot: k === 'more' && waiting > 0 }))} /></div>
}

const Loading = ({ on }: { on: boolean }) => <div className={`fixed inset-x-0 top-0 h-0.5 bg-purple z-50 transition-opacity duration-150 ${on ? 'opacity-100 animate-pulse' : 'opacity-0'}`} role="status" aria-label={on ? 'Loading' : undefined} />

export default function App() {
  const { datasets, datasetId, setDatasetId, dataset, error } = useApp(), { view } = usePrefs(), simple = view === 'simple'
  const { pathname } = useLocation()
  const busy = useBusy()
  const me = useMe()
  const groups = GROUPS.map(g => ({ ...g, items: g.items.filter(([to]) => me.pages.includes(to)) })).filter(g => g.items.length)
  const poll = usePoll<any>(datasetId && me.pages.includes('/approvals') ? `/api/approvals/count?dataset_id=${datasetId}` : null, x => x?.running ? 2500 : 8000).data, waiting = poll?.count ?? 0, running = poll?.running ?? 0
  const group = groups.find(g => g.items.some(([to]) => pathname.startsWith(to))) ?? (/^\/(settings|guide)/.test(pathname) ? null : groups[0])
  const main = <main className="min-w-0" aria-busy={busy}>
          {!datasets.length && !error ? <Spinner /> : error ? <ErrorBox message={error} /> :
            <Safe at={pathname}><Suspense fallback={<Spinner />}><Short><Routes>
              <Route path="/" element={<Navigate to={simple ? '/home' : '/overview'} replace />} />
              <Route path="/home" element={<Home />} />
              <Route path="/my-plants" element={<MyPlants />} />
              <Route path="/my-plants/:id" element={<MyPlants />} />
              <Route path="/problems" element={<Problems />} />
              <Route path="/problems/:plant/:area" element={<Problems />} />
              <Route path="/choose" element={<Choose />} />
              <Route path="/more" element={<More />} />
              <Route path="/add" element={<Add />} />
              <Route path="/overview" element={<Overview />} />
              <Route path="/rankings" element={<Rankings />} />
              <Route path="/plants" element={<PlantAnalytics />} />
              <Route path="/plants/:id" element={<PlantAnalytics />} />
              <Route path="/products" element={<ProductAnalysis />} />
              <Route path="/selection" element={<PlantSelection />} />
              <Route path="/optimization" element={<Optimization />} />
              <Route path="/backtest" element={<Backtest />} />
              <Route path="/robustness" element={<Robustness />} />
              <Route path="/allocation" element={<Allocation />} />
              <Route path="/profit" element={<Profit />} />
              <Route path="/decisions" element={<Decisions />} />
              <Route path="/automations" element={<Automations />} />
              <Route path="/automations/runs/:id" element={<AutomationRun />} />
              <Route path="/automations/:key" element={<AutomationDetail />} />
              <Route path="/approvals" element={<Approvals />} />
              <Route path="/ask" element={<Ask />} />
              <Route path="/demand" element={<DemandStock />} />
              <Route path="/sustainability" element={<Sustainability />} />
              <Route path="/manpower" element={<Manpower />} />
              <Route path="/guide" element={<Guide />} />
              <Route path="/root-cause" element={<RootCause />} />
              <Route path="/investigations" element={<Investigations />} />
              <Route path="/investigations/:id" element={<Investigations />} />
              <Route path="/maximise" element={<Maximise />} />
              <Route path="/investments" element={<Investments />} />
              <Route path="/logistics" element={<Logistics />} />
              <Route path="/data" element={<DataManagement />} />
              <Route path="/master" element={<MasterData />} />
              <Route path="/settings" element={<SettingsPage />} />
            </Routes></Short></Suspense></Safe>}
        </main>
  if (simple) return <><div className="lights" /><Simple busy={busy} waiting={waiting}>{main}</Simple></>
  return (
    <><div className="lights" /><div className="relative z-10 min-h-screen p-3 md:p-5">
      <div className="max-w-[1600px] mx-auto">
        <Loading on={busy} />
        {dataset?.data_type !== 'actual' && <div className="mb-3 rounded-full border border-warn/30 bg-warn/10 text-warn text-xs font-medium px-5 py-1.5 text-center">
          Practice figures. These are simulated, not real Godrej results.
        </div>}
        <header className="flex items-center gap-3 flex-wrap relative z-40">
          <Link to="/overview" aria-label="Godrej Manufacturing Intelligence home" className="h-12 w-12 rounded-full bg-white grid place-items-center text-black shrink-0"><Asterisk size={24} strokeWidth={2.2} /></Link>
          <nav aria-label="Main" className="flex-1 flex justify-center gap-2 flex-wrap">
            {groups.map(g => {
              const active = group?.name === g.name
              return <NavLink key={g.name} to={g.items[0][0]} className={`rounded-full px-4 xl:px-6 py-2.5 md:py-3 text-sm border transition-colors duration-150 ${active ? 'bg-white text-black border-white font-medium' : 'bar text-soft hover:text-ink'}`}>{g.name}{g.name === 'Automate' && running > 0 && <Loader2 size={13} className="inline ml-2 animate-spin" aria-label={`${running} running`} />}{g.name === 'Automate' && waiting > 0 && <span className="ml-2 rounded-full bg-orange text-black text-xs font-medium px-1.5 py-0.5" aria-label={`${waiting} waiting for approval`}>{waiting}</span>}</NavLink>
            })}
          </nav>
          <NavLink to="/guide" aria-label="Guide and explanations" title="Guide" className={({ isActive }) => `h-12 w-12 rounded-full border grid place-items-center transition-colors duration-150 ${isActive ? 'bg-white text-black border-white' : 'bar text-soft hover:text-ink'}`}><HelpCircle size={19} /></NavLink>
          <NavLink to="/settings" aria-label="Settings" className={({ isActive }) => `h-12 w-12 rounded-full border grid place-items-center transition-colors duration-150 ${isActive ? 'bg-white text-black border-white' : 'bar text-soft hover:text-ink'}`}><Cog size={19} /></NavLink><Display />
        </header>

        {group && <div className="flex items-center gap-2 flex-wrap mt-4 pl-1" aria-label={`${group.name} pages`}>
          {group.items.map(([to, label]) => <NavLink key={to} to={to} className={({ isActive }) => `rounded-full px-4 py-1.5 text-[13px] transition-colors duration-150 ${isActive ? 'bg-purple/20 text-ink border border-purple/60' : 'text-muted hover:text-ink border border-transparent'}`}>{label}{to === '/approvals' && waiting > 0 && ` (${waiting})`}</NavLink>)}
          <div className="ml-auto flex items-center gap-2 flex-wrap">
            <label className="text-xs text-muted" htmlFor="ds">Choose dataset:</label>
            <Select id="ds" value={datasetId ?? ''} onChange={e => setDatasetId(Number(e.target.value))} className="rounded-full pl-4 max-w-[16rem] md:max-w-none md:min-w-[16rem]">
              {datasets.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}</Select>
            {dataset && <Badge tone={dataset.data_type === 'simulated' ? 'amber' : 'green'}>{dataset.data_type === 'simulated' ? 'Simulated' : 'Actual'}</Badge>}
          </div>
        </div>}
        {!group && <div className="mt-4 flex items-center gap-2"><label className="text-xs text-muted" htmlFor="ds2">Dataset:</label><Select id="ds2" value={datasetId ?? ''} onChange={e => setDatasetId(Number(e.target.value))} className="rounded-full pl-4 min-w-0">{datasets.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></div>}

        <PageHelp />
        <div className="mt-6">{main}</div>
        <footer className="mt-10 text-center text-[11px] text-dim">Godrej Manufacturing Intelligence &amp; Plant Performance Optimization System · demo build</footer>
      </div>
    </div></>)
}
