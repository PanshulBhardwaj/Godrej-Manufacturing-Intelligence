import { useEffect, useId, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { X } from 'lucide-react'
import { WORDS } from '../help'
import { useWords } from '../prefs'

const read = (k: string) => { try { return localStorage.getItem(k) } catch { return null } }
const write = (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* private window: it is only a convenience */ } }
/** A word with a dotted line. Click it, or press Enter on it, to read what it means. */
export function Term({ k, children }: { k: string; children?: any }) {
  const [open, setOpen] = useState(false), id = useId(), box = useRef<HTMLSpanElement>(null), w = WORDS[k]
  useEffect(() => { if (!open) return; const f = (e: any) => { if (e.key === 'Escape' || (e.type === 'pointerdown' && !box.current?.contains(e.target))) setOpen(false) }; document.addEventListener('keydown', f); document.addEventListener('pointerdown', f); return () => { document.removeEventListener('keydown', f); document.removeEventListener('pointerdown', f) } }, [open])
  if (!w) return <>{children}</>
  return <span ref={box} className="relative inline-block"><button type="button" aria-expanded={open} aria-controls={id} onClick={e => { e.preventDefault(); e.stopPropagation(); setOpen(!open) }} className="underline decoration-dotted decoration-muted underline-offset-4 cursor-help text-inherit">{children ?? w[0]}</button>
    {open && <span id={id} role="note" className="absolute left-0 top-full mt-2 z-30 w-64 max-w-[80vw] whitespace-normal text-left font-sans font-normal text-xs leading-relaxed text-soft sheet rounded-xl shadow-2xl p-3"><b className="block text-ink font-medium">{w[0]}</b>{w[1]}</span>}</span>
}

/** One line for somebody who opens the app for the first time. Closing it, or opening the guide, ends it for good in this browser. */
export function Welcome() {
  const { t } = useWords(), [seen, setSeen] = useState(() => read('gmi_welcome') === 'done')
  if (seen) return null
  const done = () => { write('gmi_welcome', 'done'); setSeen(true) }
  return <section aria-label={t('new_q')} className="glass rounded-2xl pl-5 pr-2 py-1.5 flex items-center gap-3 text-sm"><p className="flex-1 min-w-0 text-soft"><span className="text-ink">{t('new_q')}</span> <span className="max-sm:hidden">{t('new_t')}</span></p><Link to="/guide" onClick={done} className="link py-1.5 whitespace-nowrap">{t('new_o')}</Link><button type="button" aria-label={t('new_x')} onClick={done} className="h-9 w-9 grid place-items-center text-muted hover:text-ink cursor-pointer"><X size={17} aria-hidden /></button></section>
}
