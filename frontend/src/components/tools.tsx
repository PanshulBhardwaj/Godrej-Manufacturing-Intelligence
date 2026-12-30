import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Bot, Building2, ChevronDown, ChevronUp, Coins, Factory, Leaf, PackageSearch, Pin, PinOff, PowerOff, SearchCheck, ShoppingCart, Trophy, Truck, Users } from 'lucide-react'
import { useWords, Word } from '../prefs'
import { PAGES } from '../help'
import { Tip } from './info'
import { useMe } from './session'

/** The twelve main tools. */
export const APPS: [string, any, Word][] = [['/choose', Factory, 'best'], ['/allocation', Truck, 'i_orders'], ['/rankings', Trophy, 'i_compare'], ['/demand', PackageSearch, 't_stock'], ['/root-cause', SearchCheck, 'i_why'], ['/automations', Bot, 'i_auto'],
  ['/profit', Coins, 't_money'], ['/manpower', Users, 't_people'], ['/sustainability', Leaf, 't_power'], ['/optimization', PowerOff, 'i_stop'], ['/maximise', Building2, 'i_plan'], ['/investments', ShoppingCart, 'i_buy']]
export const PINS = 6
const KEY = 'gmi_pins', TO = APPS.map(a => a[0])
/** Stored shortcuts, cleaned: only tools that exist and that this person may open, each once. */
export const clean = (saved: unknown, pages: string[]) => (Array.isArray(saved) ? saved : TO.slice(0, PINS)).filter((x, i, l) => TO.includes(x) && pages.includes(x) && l.indexOf(x) === i) as string[]
/** With no choice of their own, a person gets six tools they may open, in the standard order. */
export const standard = (pages: string[]) => TO.filter(x => pages.includes(x)).slice(0, PINS)
const read = (): string[] | null => { try { const v = JSON.parse(localStorage.getItem(KEY) || 'null'); return Array.isArray(v) ? v : null } catch { return null } }

export function usePins() {
  const me = useMe(), [saved, set] = useState<string[] | null>(read)
  useEffect(() => { const f = () => set(read()); window.addEventListener('gmi-pins', f); return () => window.removeEventListener('gmi-pins', f) }, [])
  const pins = saved ? clean(saved, me.pages) : standard(me.pages)
  const save = (v: string[] | null) => { try { if (v) localStorage.setItem(KEY, JSON.stringify(v)); else localStorage.removeItem(KEY) } catch { /* this visit only */ } set(v); window.dispatchEvent(new Event('gmi-pins')) }
  return { pins, own: !!saved, restore: () => save(null), toggle: (to: string) => save(pins.includes(to) ? pins.filter(p => p !== to) : [...pins, to]), move: (to: string, d: number) => { const l = [...pins], i = l.indexOf(to), j = i + d; if (i < 0 || j < 0 || j >= l.length) return; [l[i], l[j]] = [l[j], l[i]]; save(l) } }
}

const small = 'press h-9 w-9 grid place-items-center rounded-full outline-btn text-soft cursor-pointer disabled:opacity-35'
export const chip = 'press outline-btn rounded-xl px-4 2xl:px-5 h-11 inline-flex items-center gap-2 text-[.95rem] font-medium whitespace-nowrap cursor-pointer'

/** One quiet row: the person's own shortcuts, and every other tool one press away. */
export function Shortcuts() {
  const me = useMe(), { t } = useWords(), nav = useNavigate(), p = usePins(), [open, setOpen] = useState(false), [edit, setEdit] = useState(false), box = useRef<HTMLDivElement>(null)
  const may = APPS.filter(([to]) => me.pages.includes(to)), of = (to: string) => may.find(a => a[0] === to)!, rest = may.filter(([to]) => !p.pins.includes(to))
  useEffect(() => { if (!open) return; const f = (e: any) => { if (e.key === 'Escape' || (e.type === 'pointerdown' && !box.current?.contains(e.target))) { setOpen(false); setEdit(false) } }; document.addEventListener('keydown', f); document.addEventListener('pointerdown', f); return () => { document.removeEventListener('keydown', f); document.removeEventListener('pointerdown', f) } }, [open])
  if (!may.length) return null
  const row = 'flex items-center gap-3 rounded-xl px-3 py-2.5 text-ink', act = 'press outline-btn rounded-full px-4 py-2 text-sm cursor-pointer'
  return <section data-shortcuts aria-label={t('quick')}><div className="flex flex-wrap gap-2">
    <ul className="contents">{p.pins.map(to => <li key={to} data-app={to}><Link to={to} aria-describedby={PAGES[to] ? `tip${to.replace('/', '-')}` : undefined} className={`${chip} group relative`}>{(() => { const I = of(to)[1]; return <I size={18} strokeWidth={1.8} className="text-brand" aria-hidden /> })()}{t(of(to)[2])}{PAGES[to] && <Tip id={`tip${to.replace('/', '-')}`}>{PAGES[to].what}</Tip>}</Link></li>)}</ul>
    <div ref={box} className="sm:relative"><button type="button" aria-expanded={open} className={chip} onClick={() => { setOpen(!open); setEdit(false) }}>{t('tools')}</button>
      {open && <div data-all-tools className="sheet !absolute z-30 mt-2 max-sm:inset-x-4 sm:left-0 sm:w-[25rem] xl:left-auto xl:right-0 rounded-3xl p-4">
        {edit && <><h3 className="text-xs text-muted px-3 mb-1">{t('quick')}</h3><ul className="mb-3">{p.pins.map((to, i) => { const [, I, k] = of(to), n = t(k); return <li key={to} className={row}><I size={19} strokeWidth={1.7} className="text-muted" aria-hidden /><span className="flex-1">{n}</span><button type="button" className={small} disabled={!i} aria-label={`${n}: ←`} onClick={() => p.move(to, -1)}><ChevronUp size={16} /></button><button type="button" className={small} disabled={i === p.pins.length - 1} aria-label={`${n}: →`} onClick={() => p.move(to, 1)}><ChevronDown size={16} /></button><button type="button" className={small} aria-label={`${t('unpin')}: ${n}`} title={t('unpin')} onClick={() => p.toggle(to)}><PinOff size={15} /></button></li> })}</ul></>}
        {rest.length > 0 && <ul className={edit ? 'border-t border-line pt-3' : ''}>{rest.map(([to, I, k]) => <li key={to} data-app={to} className="flex items-center"><Link to={to} className={`press flex-1 hover:bg-brand/[.07] ${row}`}><I size={19} strokeWidth={1.7} className="text-muted" aria-hidden />{t(k)}</Link>{edit && <button type="button" className={`${small} mr-3`} aria-label={`${t('pin')}: ${t(k)}`} title={t('pin')} onClick={() => p.toggle(to)}><Pin size={15} /></button>}</li>)}</ul>}
        <div className="flex flex-wrap gap-2 mt-3 pt-4 border-t border-line">{me.pages.includes('/more') && !edit && <button type="button" className={act} onClick={() => nav('/more')}>{t('every')}</button>}<button type="button" aria-pressed={edit} className={act} onClick={() => setEdit(!edit)}>{t(edit ? 'done' : 'edit')}</button>{edit && p.own && <button type="button" className={act} onClick={p.restore}>{t('restore')}</button>}</div></div>}</div></div></section>
}
