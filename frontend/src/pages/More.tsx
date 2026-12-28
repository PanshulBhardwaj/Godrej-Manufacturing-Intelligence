import { Link } from 'react-router-dom'
import { ArrowRight, Award, BarChart3, Boxes, Building2, Coins, Factory, FileSpreadsheet, FlaskConical, HelpCircle, Leaf, ListOrdered, Bot, Hand, PackageSearch, PowerOff, Scale, Settings, ShieldQuestion, ShoppingCart, Target, TrendingUp, Truck, Users, Wrench, ClipboardCheck, SearchCheck, TriangleAlert } from 'lucide-react'
import { useMe } from '../components/session'
import { PLACES, useWords } from '../prefs'

const I: Record<string, any> = { '/rankings': ListOrdered, '/plants': TrendingUp, '/products': Boxes, '/root-cause': Wrench, '/demand': PackageSearch, '/manpower': Users, '/sustainability': Leaf, '/profit': Coins, '/overview': BarChart3, '/choose': Target, '/problems': TriangleAlert, '/allocation': Truck, '/selection': Award, '/optimization': PowerOff, '/maximise': Building2, '/investments': ShoppingCart, '/approvals': Hand, '/investigations': SearchCheck, '/decisions': ClipboardCheck, '/automations': Bot, '/data': FileSpreadsheet, '/master': Factory, '/logistics': Scale, '/backtest': FlaskConical, '/robustness': ShieldQuestion, '/guide': HelpCircle, '/settings': Settings }

/** Every tool of the app, by a name that says what it is for. */
export default function More() {
  const me = useMe(), { lang, t } = useWords(), may = PLACES.filter(([to]) => ['/guide', '/settings'].includes(to) || me.pages.includes(to))
  return <div className="max-w-5xl mx-auto"><h1 className="font-display text-[2.2rem] md:text-[3rem] leading-tight text-ink mb-6">{t('more_t')}</h1>
    <div className="space-y-8">{(['g_look', 'g_decide', 'g_follow', 'g_set'] as const).map(g => { const xs = may.filter(p => p[1] === g); return xs.length > 0 && <section key={g}><h2 className="text-lg text-soft mb-3">{t(g)}</h2>
      <ul className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">{xs.map(([to, , en, hi]) => { const X = I[to]; return <li key={to}><Link to={to} className="press glass rounded-[1.4rem] px-5 py-4 flex items-center gap-4 h-full"><X size={22} className="text-accent shrink-0" aria-hidden /><span className="flex-1 text-[1.0625rem] text-ink">{lang === 'hi' ? hi : en}</span><ArrowRight size={16} className="text-dim" /></Link></li> })}</ul></section> })}</div></div>
}
