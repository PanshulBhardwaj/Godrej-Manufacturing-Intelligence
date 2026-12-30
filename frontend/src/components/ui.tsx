import { ReactNode, useEffect, useRef, useState } from 'react'
import { AlertCircle, AlertTriangle, Loader2, Inbox, X } from 'lucide-react'
import { money, monthsBack, scoreBg, score as fmtScore, tcn } from '../lib'
import { Info } from './info'
import { useApp } from '../ctx'
import { useWords } from '../prefs'

export const pill = 'press inline-flex items-center gap-1.5 rounded-xl text-sm font-medium px-4 min-h-[2.5rem] py-1.5 cursor-pointer'
export const pillPrimary = `${pill} solid`
export const pillGhost = `${pill} outline-btn`

/** A part that is wider than the screen can be scrolled with the keyboard too. It is only a stop for the Tab key while there is something to scroll. */
export function Scroll({ label, className = 'p-5 pt-3', children }: { label?: string; className?: string; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null), [wide, setWide] = useState(false)
  useEffect(() => {
    const e = box.current; if (!e || typeof ResizeObserver === 'undefined') return
    const look = () => setWide(e.scrollWidth > e.clientWidth + 1), o = new ResizeObserver(look)
    o.observe(e); Array.from(e.children).forEach(c => o.observe(c)); look()
    return () => o.disconnect()
  }, [children])
  return <div ref={box} className={className} {...(wide ? { tabIndex: 0, role: 'region', 'aria-label': label ? `${label}, can be scrolled sideways` : 'Table, can be scrolled sideways' } : {})}>{children}</div>
}

/** `info`: what a reader may want to know about the figures. It stays behind the ⓘ, so that the figures come first. */
export const Card = ({ title, action, info, children, className = '' }: { title?: ReactNode; action?: ReactNode; info?: ReactNode; children: ReactNode; className?: string }) => (
  <section className={`glass rounded-3xl ${className}`}>
    {(title || action) && <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 px-5 pt-4 pb-1">
      <div className="flex items-center gap-1 min-w-0"><h2 className="font-display text-sub text-ink">{tcn(title)}</h2>{info && <Info>{info}</Info>}</div>{action}</header>}
    <Scroll label={typeof title === 'string' ? title : undefined}>{children}</Scroll>
  </section>
)

export const Stat = ({ label, value, sub, tone }: { label: ReactNode; value: ReactNode; sub?: ReactNode; tone?: string }) => (
  <div className="glass rounded-3xl px-5 py-4">
    <div className="text-xs font-medium text-muted">{tcn(label)}</div>
    <div className={`font-display text-figure mt-2 ${tone || 'text-ink'}`}>{value}</div>
    {sub && <div className="text-xs text-muted mt-1.5">{sub}</div>}
  </div>
)

export const Unavailable = ({ why }: { why?: string }) => <span className="text-dim text-base font-sans" title={why}>Not in dataset</span>

export const Spinner = ({ label = 'Loading…' }: { label?: string }) => (
  <div className="flex items-center gap-2 text-sm text-muted py-10 justify-center" role="status"><Loader2 className="animate-spin" size={16} />{label}</div>)

export const ErrorBox = ({ message }: { message: string }) => (
  <div className="flex gap-2 items-start bg-badsoft border border-bad/25 text-bad rounded-xl p-3 text-sm" role="alert"><AlertTriangle size={16} className="mt-0.5 shrink-0" /><div>{message}</div></div>)

export const Empty = ({ title, hint }: { title: string; hint?: ReactNode }) => (
  <div className="flex flex-col items-center text-center py-14 text-muted"><Inbox size={28} className="mb-3 text-dim" /><div className="font-display text-section text-ink">{tcn(title)}</div>{hint && <div className="text-sm mt-1.5 max-w-md">{hint}</div>}</div>)

export const Badge = ({ children, tone = 'slate' }: { children: ReactNode; tone?: 'slate' | 'green' | 'amber' | 'red' | 'navy' }) => {
  const t = { slate: 'grey text-soft', green: 'green text-good', amber: 'amber text-warn', red: 'red text-bad', navy: 'navy text-brand' }[tone]
  return <span className={`inline-block text-xs px-2.5 py-px rounded-full drop flat ${t}`}>{children}</span>
}

export const ScoreCell = ({ v }: { v: number | null | undefined }) => (
  <span className={`inline-block min-w-[3rem] text-center text-sm font-medium rounded-full px-2.5 py-0.5 ${scoreBg(v)}`}>{v == null ? 'n/a' : fmtScore(v)}</span>)

export const Btn = ({ children, onClick, kind = 'primary', disabled, type = 'button', title, expanded }: { expanded?: boolean; children: ReactNode; onClick?: () => void; kind?: 'primary' | 'ghost' | 'danger'; disabled?: boolean; type?: 'button' | 'submit'; title?: string }) => {
  const k = { primary: 'solid', ghost: 'outline-btn', danger: 'bg-transparent border border-bad/40 text-bad hover:bg-bad/10' }[kind]
  return <button type={type} title={title} aria-expanded={expanded} onClick={onClick} disabled={disabled} className={`press text-sm px-4 min-h-[2.5rem] py-1.5 rounded-xl font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:cursor-not-allowed ${k}`}>{Array.isArray(children) ? children : tcn(children)}</button>
}

export function Field({ id, label, help, error, children }: { id: string; label: string; help?: string; error?: string; children: ReactNode }) {
  return (
    <div>
      <label htmlFor={id} className="block text-xs text-muted mb-1.5">{label}</label>{children}
      {error ? <p id={`${id}-err`} className="text-xs text-bad mt-1 flex items-center gap-1"><AlertCircle size={12} />{error}</p> : help && <p id={`${id}-help`} className="text-xs text-dim mt-1">{help}</p>}
    </div>)
}

export const Select = (p: React.SelectHTMLAttributes<HTMLSelectElement>) => <select {...p} className={`border border-line rounded-xl text-sm px-3 py-2 bg-card2 text-ink cursor-pointer ${p.className || ''}`} />
export const Input = (p: React.InputHTMLAttributes<HTMLInputElement>) => <input {...p} className={`border border-line rounded-xl text-sm px-3 py-2 bg-card2 text-ink placeholder:text-dim ${p.className || ''}`} />

export function Drawer({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode }) {
  const closeRef = useRef<HTMLButtonElement>(null), box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const prev = document.activeElement as HTMLElement | null
    closeRef.current?.focus()
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && [...document.querySelectorAll('[role=dialog]')].pop() === box.current) onClose() }        // only the one on top
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('keydown', onKey); prev?.focus?.() }
  }, [open])
  if (!open) return null
  return (
    <div ref={box} className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true" aria-label={typeof title === 'string' ? title : 'Details'}>
      <button type="button" tabIndex={-1} aria-hidden="true" className="absolute inset-0 w-full bg-ink/25 cursor-default" onClick={onClose} />
      <div className="relative w-full max-w-2xl sheet h-full overflow-y-auto shadow-2xl">
        <div className="sticky top-0 sheet !border-x-0 !border-t-0 px-6 py-4 flex items-center justify-between z-10">
          <h2 className="font-display text-section text-ink">{tcn(title)}</h2>
          <button ref={closeRef} onClick={onClose} aria-label="Close" className="p-1.5 rounded-full hover:bg-card2 cursor-pointer text-muted"><X size={18} /></button>
        </div>
        <div className="p-6">{children}</div>
      </div>
    </div>)
}

export function Tabs({ tabs, value, onChange }: { tabs: string[]; value: string; onChange: (t: string) => void }) {
  return <div className="flex flex-wrap max-w-full gap-2.5 mb-5" role="tablist">{tabs.map(t =>
    <button key={t} role="tab" aria-selected={t === value} onClick={() => onChange(t)}
      className={`press outline-btn px-4 h-11 text-sm rounded-xl cursor-pointer ${t === value ? 'on' : ''}`}>{tcn(t)}</button>)}</div>
}

export function FilterBar({ showProduct = true, showPlants = true }: { showProduct?: boolean; showPlants?: boolean }) {
  const { filters, setFilters, plants, products, categories, dataset } = useApp()
  const [open, setOpen] = useState(false)
  const set = (p: Partial<typeof filters>) => setFilters({ ...filters, ...p })
  const last = (months: number) => {
    if (!dataset?.date_max) return
    set({ date_from: monthsBack(dataset.date_max, months), date_to: dataset.date_max })
  }
  return (
    <div className="glass rounded-2xl px-5 py-3.5 mb-5 flex flex-wrap items-end gap-x-3 gap-y-3 text-sm">
      <label className="flex flex-col gap-1 text-xs text-muted">From<Input type="date" value={filters.date_from} min={dataset?.date_min} max={dataset?.date_max} onChange={e => set({ date_from: e.target.value })} /></label>
      <label className="flex flex-col gap-1 text-xs text-muted">To<Input type="date" value={filters.date_to} min={dataset?.date_min} max={dataset?.date_max} onChange={e => set({ date_to: e.target.value })} /></label>
      <div className="flex gap-1.5">
        <Btn kind="ghost" onClick={() => last(1)}>Last month</Btn><Btn kind="ghost" onClick={() => last(3)}>Last 3 months</Btn>
        <Btn kind="ghost" onClick={() => set({ date_from: '', date_to: '' })}>Full range</Btn>
      </div>
      {showProduct && <>
        <label className="flex flex-col gap-1 text-xs text-muted">Category
          <Select className="max-w-[11.5rem]" value={filters.category_id ?? ''} onChange={e => set({ category_id: e.target.value ? Number(e.target.value) : null })}><option value="">All categories</option>{categories.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></label>
        <label className="flex flex-col gap-1 text-xs text-muted">Product
          <Select className="max-w-[11.5rem]" value={filters.product_id ?? ''} onChange={e => set({ product_id: e.target.value ? Number(e.target.value) : null })}><option value="">All products</option>{products.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></label></>}
      {showPlants && <div className="relative">
        <div className="text-xs text-muted mb-1">Plants</div>
        <Btn kind="ghost" expanded={open} onClick={() => setOpen(!open)}>{filters.plant_ids.length ? `${filters.plant_ids.length} selected` : 'All plants'}</Btn>
        {/* eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- Escape bubbles up from the checkboxes inside */}
        {open && <div role="group" aria-label="Plants" className="absolute z-20 mt-1 sheet rounded-xl shadow-xl p-3 w-60 max-h-80 overflow-y-auto" onKeyDown={e => e.key === 'Escape' && setOpen(false)}>
          {plants.map(p => <label key={p.id} className="flex items-center gap-2 py-1 text-sm cursor-pointer"><input type="checkbox" checked={filters.plant_ids.includes(p.id)}
            onChange={e => set({ plant_ids: e.target.checked ? [...filters.plant_ids, p.id] : filters.plant_ids.filter(x => x !== p.id) })} />{p.name}</label>)}
          <div className="pt-1 text-right"><button className="text-xs text-accent cursor-pointer" onClick={() => { set({ plant_ids: [] }); setOpen(false) }}>Clear</button></div></div>}
      </div>}
    </div>)
}

/** A large amount: the figure strong, the unit (lakh, crore) quiet beside it. */
export const Money = ({ v, className = '' }: { v: number; className?: string }) => { const { lang } = useWords(), [a, u] = money(v, lang); return <span className={`whitespace-nowrap ${className}`}>{a}{u && <span className="font-normal"> {u}</span>}</span> }
