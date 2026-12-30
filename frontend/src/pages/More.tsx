import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Award, BadgeCheck, CalendarRange, CloudLightning, ListChecks, BarChart3, Boxes, Building2, Coins, Factory, FileSpreadsheet, FlaskConical, HelpCircle, Leaf, ListOrdered, Bot, Hand, PackageSearch, PowerOff, Scale, Settings, ShieldQuestion, ShoppingCart, Target, TrendingUp, Truck, Users, Wrench, ClipboardCheck, SearchCheck, TriangleAlert, Pin, Search } from 'lucide-react'
import { useMe } from '../components/session'
import { APPS, usePins } from '../components/tools'
import { Input } from '../components/ui'
import { Tip } from '../components/info'
import { PAGES } from '../help'
import { PLACES, useWords } from '../prefs'

const I: Record<string, any> = { '/rankings': ListOrdered, '/plants': TrendingUp, '/products': Boxes, '/root-cause': Wrench, '/demand': PackageSearch, '/manpower': Users, '/sustainability': Leaf, '/profit': Coins, '/overview': BarChart3, '/choose': Target, '/problems': TriangleAlert, '/allocation': Truck, '/selection': Award, '/optimization': PowerOff, '/maximise': Building2, '/investments': ShoppingCart, '/approvals': Hand, '/investigations': SearchCheck, '/decisions': ClipboardCheck, '/automations': Bot, '/data': FileSpreadsheet, '/master': Factory, '/logistics': Scale, '/backtest': FlaskConical, '/robustness': ShieldQuestion, '/guide': HelpCircle, '/settings': Settings, '/schedule': CalendarRange, '/setup': ListChecks, '/evidence': BadgeCheck, '/what-if': CloudLightning }

/** Every tool of the app by its one name, in four sections. The main twelve can be pinned to Home from here. */
export default function More() {
  const me = useMe(), { lang, t } = useWords(), pins = usePins(), [q, setQ] = useState(''), s = q.trim().toLowerCase()
  const may = PLACES.filter(([to, , en, hi]) => (['/guide', '/settings'].includes(to) || me.pages.includes(to)) && (!s || `${en} ${hi}`.toLowerCase().includes(s)))
  return <div><div className="flex flex-wrap items-center gap-4 mb-6"><h1 className="font-display text-title text-ink flex-1">{t('more_t')}</h1><label className="relative w-full sm:w-72"><span className="sr-only">{t('search_tools')}</span><Search size={17} className="absolute left-4 top-1/2 -translate-y-1/2 text-muted" aria-hidden /><Input type="search" className="w-full !pl-11 !py-3 !rounded-xl" placeholder={t('search_tools')} value={q} onChange={e => setQ(e.target.value)} /></label></div>
    {!may.length && <p role="status" className="text-soft">{t('no_tool')}</p>}
    <div className="grid lg:grid-cols-2 gap-4 items-start">{(['g_decide', 'g_look', 'g_follow', 'g_set'] as const).map(g => { const xs = may.filter(p => p[1] === g); return xs.length > 0 && <section key={g} className="glass rounded-panel p-3 pt-5"><h2 className="font-display text-sub px-3 mb-2">{t(g)}</h2>
      <ul className="grid sm:grid-cols-2 gap-x-2">{xs.map(([to, , en, hi]) => { const X = I[to], n = lang === 'hi' ? hi : en, on = pins.pins.includes(to); return <li key={to} className="flex items-center rounded-2xl hover:bg-brand/[.06] transition-colors"><Link to={to} aria-describedby={PAGES[to] && `m${to.replace('/', '-')}`} className="press group relative flex-1 min-w-0 px-3 py-3 flex items-center gap-3.5 rounded-2xl"><X size={20} strokeWidth={1.7} className="text-brand shrink-0" aria-hidden /><span className="text-ink leading-snug">{n}</span>{PAGES[to] && <Tip id={`m${to.replace('/', '-')}`} className="left-3">{PAGES[to].what}</Tip>}</Link>
        {APPS.some(a => a[0] === to) && <button type="button" aria-pressed={on} aria-label={`${t(on ? 'unpin' : 'pin')}: ${n}`} title={t(on ? 'unpin' : 'pin')} onClick={() => pins.toggle(to)} className={`press h-10 w-10 grid place-items-center rounded-full cursor-pointer ${on ? 'text-ink' : 'text-dim hover:text-ink'}`}><Pin size={16} strokeWidth={1.7} fill={on ? 'currentColor' : 'none'} /></button>}</li> })}</ul></section> })}</div></div>
}
