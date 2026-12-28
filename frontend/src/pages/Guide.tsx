import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Search } from 'lucide-react'
import { useMe } from '../components/session'
import { tips, useTips } from '../components/help'
import { Title } from '../components/charts'
import { Card, Input } from '../components/ui'
import { JOBS, PAGES, WORDS } from '../help'
import { Switch } from './Automations'

const NAMES: Record<string, string> = { '/overview': 'Overview', '/rankings': 'Plant Rankings', '/plants': 'Plant Analytics', '/products': 'Product Analysis', '/demand': 'Demand & Stock', '/manpower': 'Manpower', '/sustainability': 'Sustainability', '/ask': 'Ask a question', '/automations': 'Automations', '/approvals': 'Approvals', '/allocation': 'Order Allocation', '/selection': 'Plant Selection', '/optimization': 'Production Optimization', '/profit': 'Profit Analytics', '/maximise': 'Company Profit', '/investments': 'Investments', '/decisions': 'Decisions', '/backtest': 'Backtest & Impact', '/robustness': 'Robustness Check', '/data': 'Data Management', '/master': 'Master Data', '/logistics': 'Logistics & Prices', '/settings': 'Settings' }
const FLOW = [['Records', 'You upload production, sales, stock, manpower and other records.'], ['Checks', 'The app checks them. Wrong rows are listed, never repaired silently.'], ['Calculations', 'Fixed calculations work out cost, profit, risk and savings. You can always see how.'], ['Suggestions', 'Automations send what matters to Approvals.'], ['Your decision', 'A person says yes or no. Nothing happens without that.'], ['Result', 'After the work is done, the real result is compared with the estimate.']]

export default function Guide() {
  const me = useMe(), on = useTips(), [q, setQ] = useState(''), can = (to: string) => me.pages.some(p => to.startsWith(p)), s = q.trim().toLowerCase()
  const words = Object.entries(WORDS).filter(([, [a, b]]) => !s || (a + ' ' + b).toLowerCase().includes(s)).sort((a, b) => a[1][0].localeCompare(b[1][0])), jobs = JOBS.map(j => ({ ...j, steps: j.steps.filter(([to]) => can(to)) })).filter(j => j.steps.length)
  return <div><Title t="Guide" d="How the app works, where to do what, and what the words mean. No experience needed." /><div className="space-y-5">
    <Card title="What do you want to do?"><ul className="grid sm:grid-cols-2 xl:grid-cols-3 gap-3">{jobs.map(j => <li key={j.t} className="rounded-2xl border border-line p-4"><h3 className="text-ink font-medium text-sm">{j.t}</h3><p className="text-xs text-muted mt-0.5">{j.d}</p><ol className="mt-3 space-y-1.5 text-sm">{j.steps.map(([to, l], i) => <li key={to}><span className="text-muted">{i + 1}. </span><Link to={to} className="text-accent underline">{l}</Link></li>)}</ol></li>)}</ul></Card>
    <Card title="How it fits together"><ol className="grid sm:grid-cols-2 xl:grid-cols-3 gap-x-8 gap-y-5">{FLOW.map(([t, d], i) => <li key={t} className="flex gap-3"><span className="font-display text-2xl text-purple leading-none">{i + 1}</span><span><span className="block text-sm font-medium text-ink">{t}</span><span className="block text-sm text-soft">{d}</span></span></li>)}</ol></Card>
    <Card title="Every page in one line"><ul className="grid md:grid-cols-2 gap-x-8 text-sm">{Object.entries(NAMES).filter(([to]) => to === '/settings' || can(to)).map(([to, n]) => <li key={to} className="py-2 border-b border-line"><Link to={to} className="text-ink hover:underline">{n}</Link><span className="block text-xs text-muted">{PAGES[to].what}</span></li>)}</ul></Card>
    <Card title="What the words mean" action={<span className="relative"><Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted" /><Input aria-label="Search the words" placeholder="Search" className="pl-8" value={q} onChange={e => setQ(e.target.value)} /></span>}>{words.length ? <dl className="grid md:grid-cols-2 gap-x-8">{words.map(([k, [a, b]]) => <div key={k} className="py-2.5 border-b border-line"><dt className="text-sm text-ink">{a}</dt><dd className="text-sm text-muted">{b}</dd></div>)}</dl> : <p className="text-sm text-muted">No word matches "{q}". Try <Link className="text-accent underline" to="/ask">Ask</Link> instead.</p>}</Card>
    <div className="rounded-3xl border border-line p-5 flex items-center gap-4"><Switch on={on} label="Explanations on every page" onChange={() => tips.set(!on)} /><p className="text-sm text-soft">Show a short explanation at the top of every page</p></div>
  </div></div>
}
