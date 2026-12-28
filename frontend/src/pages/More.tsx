import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Award, BadgeCheck, CalendarRange, CloudLightning, ListChecks, BarChart3, Boxes, Building2, Coins, Factory, FileSpreadsheet, FlaskConical, HelpCircle, Leaf, ListOrdered, Bot, Hand, PackageSearch, PowerOff, Scale, Settings, ShieldQuestion, ShoppingCart, Target, TrendingUp, Truck, Users, Wrench, ClipboardCheck, SearchCheck, TriangleAlert, Pin, PinOff, Search } from 'lucide-react'
import { useMe } from '../components/session'
import { APPS, usePins } from '../components/tools'
import { Input } from '../components/ui'
import { PLACES, useWords } from '../prefs'

const I: Record<string, any> = { '/rankings': ListOrdered, '/plants': TrendingUp, '/products': Boxes, '/root-cause': Wrench, '/demand': PackageSearch, '/manpower': Users, '/sustainability': Leaf, '/profit': Coins, '/overview': BarChart3, '/choose': Target, '/problems': TriangleAlert, '/allocation': Truck, '/selection': Award, '/optimization': PowerOff, '/maximise': Building2, '/investments': ShoppingCart, '/approvals': Hand, '/investigations': SearchCheck, '/decisions': ClipboardCheck, '/automations': Bot, '/data': FileSpreadsheet, '/master': Factory, '/logistics': Scale, '/backtest': FlaskConical, '/robustness': ShieldQuestion, '/guide': HelpCircle, '/settings': Settings, '/schedule': CalendarRange, '/setup': ListChecks, '/evidence': BadgeCheck, '/what-if': CloudLightning }

/** Every tool of the app by its one name, in four sections. The main twelve can be pinned to Home from here. */
export default function More() {
  const me = useMe(), { lang, t } = useWords(), pins = usePins(), [q, setQ] = useState(''), s = q.trim().toLowerCase()
  const may = PLACES.filter(([to, , en, hi]) => (['/guide', '/settings'].includes(to) || me.pages.includes(to)) && (!s || `${en} ${hi}`.toLowerCase().includes(s)))
  return <div className="max-w-5xl mx-auto"><div className="flex flex-wrap items-center gap-4 mb-6"><h1 className="font-display text-[2.2rem] md:text-[2.8rem] leading-tight text-ink flex-1">{t('more_t')}</h1><label className="relative w-full sm:w-72"><span className="sr-only">{t('search_tools')}</span><Search size={17} className="absolute left-4 top-1/2 -translate-y-1/2 text-muted" aria-hidden /><Input type="search" className="w-full !pl-11 !py-3 !rounded-full" placeholder={t('search_tools')} value={q} onChange={e => setQ(e.target.value)} /></label></div>
    {!may.length && <p role="status" className="text-soft">{t('no_tool')}</p>}
    <div className="space-y-7">{(['g_decide', 'g_look', 'g_follow', 'g_set'] as const).map(g => { const xs = may.filter(p => p[1] === g); return xs.length > 0 && <section key={g}><h2 className="text-lg text-soft mb-3">{t(g)}</h2>
      <ul className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">{xs.map(([to, , en, hi]) => { const X = I[to], n = lang === 'hi' ? hi : en, on = pins.pins.includes(to); return <li key={to} className="glass rounded-[1.4rem] flex items-center"><Link to={to} className="press flex-1 min-w-0 px-5 py-4 flex items-center gap-4"><X size={22} className="text-accent shrink-0" aria-hidden /><span className="text-[1.0625rem] text-ink">{n}</span></Link>
        {APPS.some(a => a[0] === to) && <button type="button" aria-pressed={on} aria-label={`${t(on ? 'unpin' : 'pin')}: ${n}`} title={t(on ? 'unpin' : 'pin')} onClick={() => pins.toggle(to)} className={`press h-11 w-11 mr-2 grid place-items-center rounded-full cursor-pointer ${on ? 'text-ink' : 'text-dim'}`}>{on ? <Pin size={17} fill="currentColor" /> : <PinOff size={17} />}</button>}</li> })}</ul></section> })}</div></div>
}
