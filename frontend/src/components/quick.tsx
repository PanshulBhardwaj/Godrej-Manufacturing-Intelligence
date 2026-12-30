import { KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { Bot, CircleHelp, Clock, CloudLightning, CornerDownLeft, Factory, FileText, LayoutGrid, MessageCircleQuestion, Package, Search, Sparkles, Truck, X } from 'lucide-react'
import { useApp } from '../ctx'
import { useWords } from '../prefs'
import { useFetch } from '../lib'
import { Cat, Hit, index, search, START } from '../search'
import { useMe } from './session'
import { Chromatic } from './glass'

const ICON: Record<Cat, any> = { 'Best Match': Sparkles, 'Pages & Tools': LayoutGrid, Simulations: CloudLightning, Plants: Factory, Orders: Truck, Products: Package, Automations: Bot, Reports: FileText, Ask: MessageCircleQuestion }
const KEY = 'gmi_recent'
const recent = (): Hit[] => { try { const v = JSON.parse(localStorage.getItem(KEY) || '[]'); return Array.isArray(v) ? v.filter(x => x?.label && x?.to).slice(0, 5) : [] } catch { return [] } }

function Palette({ close }: { close: () => void }) {
  const { datasetId, plants, products } = useApp(), me = useMe(), nav = useNavigate(), may = (p: string) => me.pages.includes(p), list = useRef<HTMLUListElement>(null), id = useId(), box = useRef<HTMLDivElement>(null)
  const [was] = useState(() => document.activeElement as HTMLElement | null)      // read before the field takes the focus
  const [q, setQ] = useState(''), [at, setAt] = useState(0), [old, setOld] = useState(recent)
  const au = useFetch<any>(datasetId && may('/automations') ? `/api/automations?dataset_id=${datasetId}` : null).data, or = useFetch<any>(datasetId && may('/allocation') ? `/api/orders?dataset_id=${datasetId}` : null).data, op = useFetch<any>(datasetId && may('/choose') ? `/api/allocation/options?dataset_id=${datasetId}` : null).data
  const known = useMemo(() => ({ pages: me.pages, plants, products, cities: op?.destinations, automations: au?.items, orders: Array.isArray(or) ? or.slice(0, 200) : or?.items }), [me, plants, products, op, au, or]), all = useMemo(() => index(known), [known])
  const hits = useMemo(() => q.trim() ? search(q, known, all) : [], [q, known, all])
  const groups: [string, Hit[]][] = q.trim() ? hits.reduce((g, h) => { const l = g[g.length - 1]; if (l && l[0] === h.cat) l[1].push(h); else g.push([h.cat, [h]]); return g }, [] as [string, Hit[]][]) : [...(old.length ? [['Recent Searches', old] as [string, Hit[]]] : []), ['Suggestions', START.map(s => all.find(h => h.id === s)).filter((h): h is Hit => !!h && !old.some(o => o.to === h.to))]]
  const flat = groups.flatMap(g => g[1])
  useEffect(() => { setAt(0) }, [q])
  useEffect(() => { list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' }) }, [at])
  useEffect(() => { const y = document.body.style.overflow; document.body.style.overflow = 'hidden'; return () => { document.body.style.overflow = y; was?.focus?.() } }, [])
  const go = (h?: Hit) => { if (!h) return; try { localStorage.setItem(KEY, JSON.stringify([{ id: h.id, label: h.label, note: h.note, to: h.to, cat: h.cat }, ...recent().filter(x => x.to !== h.to)].slice(0, 5))) } catch { /* this visit only */ } close(); nav(h.to) }
  const key = (e: KeyboardEvent) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close() }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); if (flat.length) setAt((at + (e.key === 'ArrowDown' ? 1 : flat.length - 1)) % flat.length) }
    else if (e.key === 'Enter' && (e.target as HTMLElement).tagName === 'INPUT') { e.preventDefault(); go(flat[at]) }
    else if (e.key === 'Tab') { const f = [...box.current!.querySelectorAll<HTMLElement>('input, button')], i = f.indexOf(document.activeElement as HTMLElement); if ((e.shiftKey && i <= 0) || (!e.shiftKey && i === f.length - 1)) { e.preventDefault(); f[e.shiftKey ? f.length - 1 : 0].focus() } }
  }
  let n = -1
  // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- the keys of the field bubble up to its dialog
  return createPortal(<div className="fixed inset-0 z-[60] flex justify-center items-start p-3 sm:pt-[12vh]" role="dialog" aria-modal="true" aria-label="Quick Search" onKeyDown={key}><button type="button" tabIndex={-1} aria-hidden="true" className="absolute inset-0 w-full bg-ink/25 cursor-default" onClick={close} />
    <div ref={box} data-palette className="sheet w-full max-w-[40rem] rounded-3xl overflow-hidden flex flex-col max-h-[min(38rem,calc(100vh-1.5rem))]">
      <div className="flex items-center gap-3 px-5 h-16 border-b border-line shrink-0"><Search size={20} strokeWidth={1.8} className="text-brand shrink-0" aria-hidden />
        {/* eslint-disable-next-line jsx-a11y/no-autofocus -- the person has just asked for this field */}
        <input autoFocus role="combobox" aria-expanded aria-controls={id} aria-activedescendant={flat[at] ? `${id}-${at}` : undefined} aria-autocomplete="list" aria-label="Search for a tool, plant, order or report" placeholder="Search tools, plants, orders, reports" autoComplete="off" spellCheck={false} className="bare flex-1 min-w-0 h-full bg-transparent text-[1.0625rem] text-ink placeholder:text-dim outline-none" value={q} onChange={e => setQ(e.target.value)} />
        <button type="button" aria-label="Close" onClick={close} className="press h-9 w-9 grid place-items-center rounded-full text-muted hover:text-ink hover:bg-brand/5 cursor-pointer"><X size={18} aria-hidden /></button></div>
      <ul ref={list} id={id} role="listbox" aria-label="Results" className="overflow-y-auto p-2.5 flex-1">{groups.filter(g => g[1].length).map(([name, xs]) => <li key={name} role="presentation"><p className="flex items-center px-3 pt-2.5 pb-1 text-xs font-medium text-muted" id={`${id}-${name}`}><span className="flex-1">{name}</span>{name === 'Recent Searches' && <button type="button" tabIndex={-1} className="link text-xs cursor-pointer" onClick={() => { try { localStorage.removeItem(KEY) } catch { /* nothing kept */ } setOld([]) }}>Clear</button>}</p>
        <ul role="group" aria-labelledby={`${id}-${name}`}>{xs.map(h => { n++; const i = n, on = i === at, I = name === 'Recent Searches' ? Clock : ICON[h.cat] ?? LayoutGrid
          // eslint-disable-next-line jsx-a11y/click-events-have-key-events -- the arrow keys and Enter are handled by the field, as a combobox asks for
          return <li key={h.id + i} id={`${id}-${i}`} role="option" aria-selected={on} data-hit={h.to} onPointerMove={() => { if (!on) setAt(i) }} onClick={() => go(h)} className={`flex items-center gap-3.5 rounded-xl px-3 py-2.5 cursor-pointer ${on ? 'bg-brand/[.07]' : ''}`}><span className={`h-9 w-9 rounded-xl grid place-items-center shrink-0 border ${on ? 'border-brand/30 text-brand bg-surface' : 'border-line text-muted bg-surface2'}`} aria-hidden><I size={17} strokeWidth={1.8} /></span><span className="flex-1 min-w-0"><span className="block text-ink font-medium leading-snug truncate">{h.label}</span>{h.note && <span className="block text-xs text-muted truncate">{h.note}</span>}</span>{on && <CornerDownLeft size={16} className="text-muted shrink-0" aria-hidden />}</li> })}</ul></li>)}
        {q.trim() && !flat.length && <li role="presentation" className="px-4 py-8 text-center text-soft">No tool or record matches “{q.trim()}”.</li>}</ul>
      <p className="max-sm:hidden border-t border-line px-5 py-2.5 text-xs text-muted flex gap-5 shrink-0" aria-hidden><span>↑ ↓ Move</span><span>Enter Open</span><span>Esc Close</span></p>
    </div></div>, document.body)
}

/** The search of the whole app, in the header of every page. Ctrl or ⌘ and K opens it too. */
export function QuickSearch() {
  const { t } = useWords(), [open, setOpen] = useState(false)
  useEffect(() => { const f = (e: globalThis.KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') { e.preventDefault(); setOpen(o => !o) } }; document.addEventListener('keydown', f); return () => document.removeEventListener('keydown', f) }, [])
  useEffect(() => { const f = () => setOpen(false); addEventListener('popstate', f); return () => removeEventListener('popstate', f) }, [])      // back and forward leave the search
  return <><button type="button" data-tour="global-search" aria-label={t('look')} aria-keyshortcuts="Control+K Meta+K" aria-haspopup="dialog" title={`${t('look')} (Ctrl K)`} onClick={() => setOpen(true)} className="press outline-btn text-brand relative isolate h-11 w-11 rounded-full grid place-items-center cursor-pointer"><Chromatic on /><Search size={19} strokeWidth={1.9} aria-hidden /></button>{open && <Palette close={() => setOpen(false)} />}</>
}

/** Questions about the data. It stays in the corner while the page moves, above the menu on a phone, and leaves room at the end of the page. */
export function AskButton({ tabs }: { tabs: boolean }) {
  const { t } = useWords(), me = useMe(), { pathname } = useLocation()
  if (!me.pages.includes('/ask') || pathname === '/ask') return null
  return <Link to="/ask" data-ask aria-label={`${t('ask')}: ${t('ask_hint')}`} title={t('ask_hint')} className={`press outline-btn !fixed right-4 lg:right-7 z-30 h-12 pl-3.5 pr-5 rounded-full inline-flex items-center gap-2 font-semibold text-brand hover:-translate-y-0.5 ${tabs ? 'bottom-[5.6rem] lg:bottom-6' : 'bottom-6'}`}><CircleHelp size={21} strokeWidth={1.9} aria-hidden />{t('ask')}</Link>
}
