import { lazy, ReactNode, Suspense, useEffect, useRef, useState } from 'react'
import { NavLink, Route, Routes, Navigate, useLocation, Link } from 'react-router-dom'
import { ClipboardCheck, Compass, Factory, HelpCircle, Home as House, KeyRound, LayoutGrid, Loader2, LogOut, MessageCircleQuestion, Settings as Cog, Target, UploadCloud, UserRound, X } from 'lucide-react'
import { useApp } from './ctx'
import { signOut, useMe } from './components/session'
import { useBusy, usePoll } from './lib'
import { Select, Spinner, ErrorBox } from './components/ui'
import { Pick } from './components/pick'
import { DataLine } from './components/reliability'
import { AskButton, QuickSearch } from './components/quick'
import { startTour, Tour } from './components/tour'
import { Glide, Safe, Short, SlideNav } from './components/simple'
import { nameOf, PLACES, usePrefs, useWords, word } from './prefs'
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
const Schedule = lazy(() => import('./pages/Schedule'))
const Setup = lazy(() => import('./pages/Setup'))
const Evidence = lazy(() => import('./pages/Evidence'))
const Scenarios = lazy(() => import('./pages/Scenarios'))
const Guide = lazy(() => import('./pages/Guide'))
const RootCause = lazy(() => import('./pages/RootCause'))
const Investigations = lazy(() => import('./pages/Investigations'))

/** The same four sections and the same names as under More. */
const GROUPS = [{ name: 'Home', items: [['/home', 'Home']] }, { name: 'Ask', items: [['/ask', 'Ask']] },
  ...(['g_decide', 'g_look', 'g_follow', 'g_set'] as const).map(g => ({ name: word('en', g), items: PLACES.filter(p => p[1] === g && !['/problems', '/guide', '/settings'].includes(p[0])).map(p => [p[0], nameOf(p[0])]) }))]

const initials = (n: string) => n.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0]).join('').toUpperCase() || 'LU'
/** Who is working, how the app looks, which records it shows, and the pages that belong to the person instead of the work. */
function Account() {
  const p = usePrefs(), me = useMe(), { t } = useWords(), { pathname } = useLocation(), { datasets, datasetId, setDatasetId } = useApp(), [open, setOpen] = useState(false), box = useRef<HTMLDivElement>(null)
  useEffect(() => setOpen(false), [pathname])
  useEffect(() => { if (!open) return; const f = (e: any) => { if (e.key === 'Escape' || (e.type === 'pointerdown' && !box.current?.contains(e.target))) setOpen(false) }; document.addEventListener('keydown', f); document.addEventListener('pointerdown', f); return () => { document.removeEventListener('keydown', f); document.removeEventListener('pointerdown', f) } }, [open])
  const may = (to: string) => me.pages.includes(to), row = 'press w-full rounded-xl px-3 min-h-[2.75rem] flex items-center gap-3 text-left text-[.9375rem] leading-tight text-soft hover:text-ink hover:bg-brand/[.06] cursor-pointer', big = initials(me.name)
  const Row = ({ to, I, children }: { to: string; I: any; children: ReactNode }) => <li><Link to={to} onClick={() => setOpen(false)} className={row}><I size={18} strokeWidth={1.7} className="shrink-0 text-muted" aria-hidden />{children}</Link></li>
  const Part = ({ name, children }: { name: string; children: ReactNode }) => <section aria-label={name} className="border-t border-line pt-3"><h2 className="px-3 text-xs font-semibold text-muted mb-1">{name}</h2>{children}</section>
  return <div ref={box} className="relative"><button type="button" data-account aria-expanded={open} aria-label={`${big}, ${me.name}. ${t('display')}`} title={me.name} onClick={() => setOpen(!open)} className="press outline-btn text-brand h-11 w-11 rounded-full grid place-items-center font-semibold cursor-pointer">{open ? <X size={19} strokeWidth={1.8} aria-hidden /> : big}</button>
    {open && <div data-profile className={`sheet !absolute right-0 top-14 z-50 w-[21rem] max-w-[calc(100vw-2rem)] ${p.view === 'simple' ? 'max-lg:max-h-[calc(100dvh-10.5rem)]' : ''} max-h-[calc(100dvh-7rem)] overflow-y-auto rounded-3xl p-4 space-y-3`}>
      <div className="flex items-center gap-3.5 px-1 pt-1"><span className="drop navy h-12 w-12 rounded-full grid place-items-center font-semibold text-brand shrink-0" aria-hidden>{big}</span><p className="leading-snug min-w-0"><span className="block font-semibold text-ink break-words">{me.name}</span><span className="block text-sm text-muted">{me.role}</span>{me.plant_names && <span className="block text-sm text-muted">{me.plant_names.length ? me.plant_names.join(', ') : t('u_noplant')}</span>}</p></div>
      <Part name={t('u_account')}><ul>{me.controlled && <><Row to="/settings#account" I={UserRound}>{t('u_mine')}</Row><Row to="/settings#password" I={KeyRound}>{t('u_pass')}</Row></>}<Row to="/settings" I={Cog}>{nameOf('/settings', p.lang)}</Row><li><button type="button" onClick={signOut} className={row}><LogOut size={18} strokeWidth={1.7} className="shrink-0 text-muted" aria-hidden />{t('sign_out')}</button></li></ul></Part>
      <Part name={t('u_app')}><ul>{may('/ask') && <Row to="/ask" I={MessageCircleQuestion}>{t('ask')}</Row>}{may('/add') && <Row to="/add" I={UploadCloud}>{t('add')}</Row>}<Row to="/guide" I={HelpCircle}>{nameOf('/guide', p.lang)}</Row>{may('/home') && <li><button type="button" onClick={() => { setOpen(false); startTour() }} className={row}><Compass size={18} strokeWidth={1.7} className="shrink-0 text-muted" aria-hidden />{t('u_tour')}</button></li>}</ul>
        <div className="space-y-3 px-3 pt-2">{p.view === 'simple' && <Pick k="lang" label={t('language')} xs={[['en', 'English'], ['hi', 'हिंदी']]} />}
          <label className="block text-xs text-muted">{t('records')}<Select value={datasetId ?? ''} onChange={e => setDatasetId(Number(e.target.value))} className="mt-1.5 w-full !py-2.5">{datasets.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}</Select></label></div></Part></div>}</div>
}

const TABS = [['/home', 'home', House], ['/choose', 'choose', Target], ['/my-plants', 'plants', Factory], ['/approvals', 'approvals', ClipboardCheck], ['/more', 'more', LayoutGrid]] as const
/** The frame of every page: a header of clear glass that stays in reach, the pages of the section, and the page itself on the marble. */
function Shell({ busy, nav, below, tabs, children }: { busy: boolean; nav: ReactNode; below?: ReactNode; tabs?: ReactNode; children: ReactNode }) {
  const { t } = useWords(), { pathname } = useLocation(), [moved, setMoved] = useState(false)
  useEffect(() => { const f = () => setMoved(scrollY > 24); f(); addEventListener('scroll', f, { passive: true }); return () => removeEventListener('scroll', f) }, [])      // the name has no box of its own, so it steps aside once the page moves under it
  useEffect(() => { window.scrollTo(0, 0); document.querySelectorAll<HTMLElement>('.no-bar').forEach(b => { const a = b.querySelector<HTMLElement>('[aria-current=page]'); if (a && b.scrollWidth > b.clientWidth) b.scrollLeft = a.offsetLeft - (b.clientWidth - a.offsetWidth) / 2 }) }, [pathname])
  return <div className={`min-h-screen pt-2 lg:pt-3 px-3 sm:px-5 lg:px-8 2xl:px-12 ${tabs ? 'pb-44 lg:pb-28' : 'pb-28'}`}><Loading on={busy} /><div className="max-w-[1600px] mx-auto">
    <header className={`z-40 top-2 lg:top-3 ${tabs ? 'sticky' : 'xl:sticky'}`}><div className={`flex items-center gap-x-3 gap-y-2 px-1 lg:px-2 ${tabs ? '' : 'max-xl:flex-wrap'}`}><Link to="/home" aria-label={`GMI, Godrej Manufacturing Intelligence. ${t('home')}`} className={`press lg:flex-1 max-lg:mr-auto font-display text-[1.6rem] leading-none text-brand py-1.5 tracking-[-.02em] transition-opacity duration-200 ${moved ? 'opacity-0 pointer-events-none focus:opacity-100' : ''}`}>GMI</Link>
      {nav && <div data-tour="main-navigation" className={`topbar rounded-[1.75rem] p-1.5 ${tabs ? 'max-lg:hidden' : 'max-xl:order-last max-xl:w-full'}`}>{nav}</div>}
      <span className="lg:flex-1 flex justify-end items-center gap-2.5"><QuickSearch /><Account /></span></div></header>
    {below}<DataLine className="mt-4 mb-4 lg:mb-5 px-1" />
    {children}</div>
    <AskButton tabs={!!tabs} />{tabs}</div>
}

function Simple({ busy, waiting, children }: { busy: boolean; waiting: number; children: any }) {
  const me = useMe(), { t } = useWords(), { pathname } = useLocation(), mine = TABS.filter(([to]) => me.pages.includes(to))
  const on = mine.find(([to]) => pathname === to || pathname.startsWith(to + '/'))?.[0] ?? '/more', dot = (k: string) => k === 'approvals' && waiting > 0 ? String(waiting) : undefined
  return <Shell busy={busy} nav={<SlideNav on={on} className="hidden lg:flex relative" item="px-5 xl:px-7 py-2.5 gap-2 text-[.9375rem]" tabs={mine.map(([to, k]) => ({ to, label: t(k) }))} />}
    tabs={<SlideNav mark="main-navigation" on={on} className="lg:hidden !fixed inset-x-2 sm:inset-x-4 md:max-w-xl md:mx-auto bottom-2 z-40 topbar rounded-3xl p-1.5 flex" item="flex-1 min-w-0 px-1 py-1.5 flex-col gap-0.5 text-[.8125rem] leading-tight text-center" tabs={mine.map(([to, k, I]) => ({ to, label: t(k === 'choose' ? 'plan_s' : k), I, dot: dot(k) }))} />}><Glide>{children}</Glide></Shell>
}

const Loading = ({ on }: { on: boolean }) => <div className={`fixed inset-x-0 top-0 h-0.5 bg-brand z-[80] transition-opacity duration-150 ${on ? 'opacity-100 animate-pulse' : 'opacity-0'}`} role="status" aria-label={on ? 'Loading' : undefined} />

export default function App() {
  const { datasets, datasetId, error } = useApp(), { view } = usePrefs(), simple = view === 'simple'
  const { pathname } = useLocation()
  const busy = useBusy()
  const me = useMe()
  const groups = GROUPS.map(g => ({ ...g, items: g.items.filter(([to]) => me.pages.includes(to)) })).filter(g => g.items.length)
  const poll = usePoll<any>(datasetId && me.pages.includes('/approvals') ? `/api/approvals/count?dataset_id=${datasetId}` : null, x => x?.running ? 2500 : 8000).data, waiting = poll?.count ?? 0, running = poll?.running ?? 0
  const group = groups.find(g => g.items.some(([to]) => pathname.startsWith(to))) ?? (/^\/(settings|guide)/.test(pathname) ? null : groups[0])
  const main = <main className="min-w-0" aria-busy={busy}>
          {!datasets.length && !error ? <Spinner /> : error ? <ErrorBox message={error} /> :
            <Safe at={pathname}><Suspense fallback={<Spinner />}><Short><Routes>
              <Route path="/" element={<Navigate to={me.pages.includes('/home') ? '/home' : '/overview'} replace />} />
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
              <Route path="/schedule" element={<Schedule />} />
              <Route path="/setup" element={<Setup />} />
              <Route path="/evidence" element={<Evidence />} />
              <Route path="/what-if" element={<Scenarios />} />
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
  if (simple) return <><Simple busy={busy} waiting={waiting}>{main}</Simple><Tour /></>
  return <><Shell busy={busy} nav={<SlideNav on={group?.items[0][0] ?? ''} className="relative flex flex-wrap max-md:flex-nowrap max-md:overflow-x-auto no-bar max-md:py-1 max-md:px-1" item="shrink-0 px-3.5 2xl:px-5 py-2.5 gap-2 text-[.9375rem] whitespace-nowrap" tabs={groups.map(g => ({ to: g.items[0][0], label: g.name }))} />}
    below={group && group.items.length > 1 && <div role="group" aria-label={`${group.name} pages`} data-subnav className="flex flex-wrap max-md:flex-nowrap max-md:overflow-x-auto no-bar max-md:-mx-3 max-md:px-3 max-md:pb-1.5 gap-2 mt-4">{group.items.map(([to, label]) => <NavLink key={to} to={to} className={({ isActive }) => `press outline-btn shrink-0 whitespace-nowrap rounded-xl px-3 2xl:px-4 h-11 inline-flex items-center gap-2 text-[.9375rem] font-medium ${isActive ? 'on' : ''}`}>{label}{to === '/approvals' && waiting > 0 && <span className="text-xs rounded-full drop flat amber text-warn font-semibold px-2">{waiting}</span>}</NavLink>)}{running > 0 && <span className="text-sm text-soft inline-flex items-center gap-1.5 ml-auto" role="status"><Loader2 size={14} className="animate-spin" aria-hidden />{running} running</span>}</div>}>
    {main}
    <footer className="mt-10 text-center text-xs text-dim">Godrej Manufacturing Intelligence, Demo Build</footer></Shell><Tour /></>
}
