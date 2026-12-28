import { ReactNode, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Bot, Building2, ChevronLeft, ChevronRight, Coins, Factory, Leaf, LayoutGrid, PackageSearch, Pin, PinOff, PowerOff, SearchCheck, ShoppingCart, SlidersHorizontal, Trophy, Truck, Users } from 'lucide-react'
import { useWords, Word } from '../prefs'
import { useMe } from './session'

/** One colour per service, so it is recognised again without reading. */
export const HUE = { violet: '#a994ff,#6d4aff', blue: '#7cc4ff,#2f7bff', green: '#6fe3a5,#17a568', amber: '#ffd27a,#f09a1a', rose: '#ff9fb8,#ef4d7c', teal: '#7ce9e2,#12a3a8', slate: '#b9bdd3,#6f748f' }
export type Hue = keyof typeof HUE

/** The twelve main tools. */
export const APPS: [string, any, Hue, Word][] = [['/choose', Factory, 'violet', 'best'], ['/allocation', Truck, 'blue', 'i_orders'], ['/rankings', Trophy, 'amber', 'i_compare'], ['/demand', PackageSearch, 'teal', 't_stock'], ['/root-cause', SearchCheck, 'rose', 'i_why'], ['/automations', Bot, 'slate', 'i_auto'],
  ['/profit', Coins, 'amber', 't_money'], ['/manpower', Users, 'blue', 't_people'], ['/sustainability', Leaf, 'green', 't_power'], ['/optimization', PowerOff, 'rose', 'i_stop'], ['/maximise', Building2, 'violet', 'i_plan'], ['/investments', ShoppingCart, 'teal', 'i_buy']]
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

const App = ({ a, children }: { a: (typeof APPS)[number]; children?: ReactNode }) => { const [to, I, hue, k] = a, { t } = useWords()
  return <li data-app={to} className="flex flex-col items-center"><Link to={to} className="press flex flex-col items-center gap-1.5 text-center w-full rounded-2xl py-1"><span aria-hidden className="h-12 w-12 md:h-[3.25rem] md:w-[3.25rem] rounded-[1rem] grid place-items-center text-[#0b0b12]" style={{ background: `linear-gradient(160deg,${HUE[hue]})`, boxShadow: 'inset 0 1px 0 rgb(255 255 255 / .6), inset 0 -2px 4px rgb(0 0 0 / .14), 0 10px 22px -12px rgb(0 0 0 / .9)' }}><I size={24} strokeWidth={2} /></span><span className="text-sm leading-tight text-soft">{t(k)}</span></Link>{children}</li> }
const small = 'press h-8 w-8 grid place-items-center rounded-full glass text-soft cursor-pointer disabled:opacity-35'

/** Six shortcuts. The other tools are one press away, and people can choose their own six. */
export function Shortcuts() {
  const me = useMe(), { t } = useWords(), p = usePins(), [all, setAll] = useState(false), [edit, setEdit] = useState(false)
  const may = APPS.filter(([to]) => me.pages.includes(to)), of = (to: string) => may.find(a => a[0] === to)!, rest = may.filter(([to]) => !p.pins.includes(to)), open = all || edit
  if (!may.length) return null
  const grid = 'keep grid grid-cols-3 sm:grid-cols-6 gap-x-2 gap-y-3', btn = 'press rounded-full px-4 py-2 text-sm text-soft glass inline-flex items-center gap-2 cursor-pointer'
  return <section data-shortcuts aria-label={t('quick')} className="glass rounded-[1.6rem] p-4 md:px-5"><div className="md:flex md:items-center md:gap-3"><ul className={`${grid} flex-1`}>{p.pins.map((to, i) => <App key={to} a={of(to)}>{edit && <span className="flex gap-1 mt-1.5"><button type="button" className={small} disabled={!i} aria-label={`${t(of(to)[3])}: ←`} onClick={() => p.move(to, -1)}><ChevronLeft size={15} /></button><button type="button" className={small} aria-label={`${t('unpin')}: ${t(of(to)[3])}`} title={t('unpin')} onClick={() => p.toggle(to)}><PinOff size={14} /></button><button type="button" className={small} disabled={i === p.pins.length - 1} aria-label={`${t(of(to)[3])}: →`} onClick={() => p.move(to, 1)}><ChevronRight size={15} /></button></span>}</App>)}</ul>
    {!open && rest.length > 0 && <div className="flex justify-center mt-3 md:mt-0"><button type="button" aria-expanded={false} className={btn} onClick={() => setAll(true)}><LayoutGrid size={15} />{t('tools')}</button></div>}</div>
    {open && rest.length > 0 && <ul data-all-tools className={`${grid} mt-3 pt-3 border-t border-white/10`}>{rest.map(a => <App key={a[0]} a={a}>{edit && <button type="button" className={`${small} mt-1.5`} aria-label={`${t('pin')}: ${t(a[3])}`} title={t('pin')} onClick={() => p.toggle(a[0])}><Pin size={14} /></button>}</App>)}</ul>}
    {(open || !rest.length) && <div className="flex flex-wrap justify-center md:justify-end gap-2 mt-3">{rest.length > 0 && !edit && <button type="button" aria-expanded={open} className={btn} onClick={() => setAll(!all)}><LayoutGrid size={15} />{t('tools_less')}</button>}{<button type="button" aria-pressed={edit} className={btn} onClick={() => { setEdit(!edit); setAll(true) }}><SlidersHorizontal size={15} />{t(edit ? 'done' : 'edit')}</button>}{edit && p.own && <button type="button" className={btn} onClick={p.restore}>{t('restore')}</button>}</div>}</section>
}
