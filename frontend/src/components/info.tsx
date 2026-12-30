import { ReactNode, useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Info as I, TriangleAlert } from 'lucide-react'

/** A small control that explains something. Pointing at it or reaching it with the keyboard shows the text; a click or a tap keeps it open
 *  until Escape, a click elsewhere or a second click. The text is drawn above the page, so no card can cut it off. */
export function Hint({ label, className, icon, children, wide }: { label: string; className?: string; icon: ReactNode; children: ReactNode; wide?: boolean }) {
  const [open, setOpen] = useState(false), [pos, setPos] = useState<{ left: number; top: number } | null>(null), kept = useRef(false), wait = useRef<any>(0), btn = useRef<HTMLButtonElement>(null), box = useRef<HTMLDivElement>(null), id = useId()
  const show = (ms = 0) => { clearTimeout(wait.current); wait.current = setTimeout(() => setOpen(true), ms) }
  const hide = (ms = 0) => { clearTimeout(wait.current); if (!kept.current) wait.current = setTimeout(() => setOpen(false), ms) }
  const shut = useCallback(() => { clearTimeout(wait.current); kept.current = false; setOpen(false) }, [])
  const place = useCallback(() => {
    const b = btn.current?.getBoundingClientRect(), p = box.current; if (!b || !p) return
    const w = p.offsetWidth, h = p.offsetHeight, gap = 8, left = Math.max(12, Math.min(b.left + b.width / 2 - w / 2, innerWidth - w - 12))
    setPos({ left, top: b.bottom + gap + h > innerHeight - 12 && b.top - gap - h > 12 ? b.top - gap - h : b.bottom + gap })
  }, [])
  useLayoutEffect(() => { if (open) place(); else setPos(null) }, [open])
  useEffect(() => {
    if (!open) return
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); shut() } }, away = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node) && !btn.current?.contains(e.target as Node)) shut() }
    document.addEventListener('keydown', key, true); document.addEventListener('pointerdown', away); addEventListener('scroll', place, true); addEventListener('resize', place)
    return () => { document.removeEventListener('keydown', key, true); document.removeEventListener('pointerdown', away); removeEventListener('scroll', place, true); removeEventListener('resize', place) }
  }, [open])
  useEffect(() => () => clearTimeout(wait.current), [])
  return <><button ref={btn} type="button" aria-label={label} aria-expanded={open} aria-describedby={open ? id : undefined} data-hint
    onPointerEnter={e => { if (e.pointerType === 'mouse') show(90) }} onPointerLeave={e => { if (e.pointerType === 'mouse') hide(140) }} onFocus={e => { if (e.currentTarget.matches(':focus-visible')) show() }} onBlur={e => { if (!box.current?.contains(e.relatedTarget as Node)) hide(60) }}
    onClick={e => { e.preventDefault(); e.stopPropagation(); if (kept.current) shut(); else { kept.current = true; show() } }}
    className={className ?? 'press h-8 w-8 rounded-full grid place-items-center text-muted hover:text-brand hover:bg-brand/5 shrink-0 cursor-pointer'}>{icon}</button>
    {open && createPortal(<div ref={box} id={id} role="note" data-hint-text onPointerEnter={() => clearTimeout(wait.current)} onPointerLeave={() => hide(140)} style={{ left: pos?.left ?? 0, top: pos?.top ?? 0, visibility: pos ? 'visible' : 'hidden' }}
      className={`sheet !fixed z-[70] ${wide ? 'w-[25rem]' : 'w-80'} max-w-[calc(100vw-1.5rem)] max-h-[70vh] overflow-y-auto rounded-2xl px-4 py-3.5 text-left text-sm font-normal leading-snug text-soft whitespace-normal tracking-normal`}>{children}</div>, document.body)}</>
}

/** ⓘ beside a heading. */
export const Info = ({ label = 'What this is', children, wide }: { label?: string; children: ReactNode; wide?: boolean }) => <Hint label={label} wide={wide} icon={<I size={18} strokeWidth={1.8} aria-hidden />}>{children}</Hint>

/** A warning that says in one or two words what it is about. The full sentence opens on demand. Red is only for what is critical. */
export const Warn = ({ short, tone = 'warn', children, className = '' }: { short?: string; tone?: 'warn' | 'bad'; children: ReactNode; className?: string }) => <Hint label={short ? `${short}. Show the explanation` : 'Warning. Show the explanation'}
  className={`press inline-flex items-center gap-1.5 rounded-full cursor-pointer text-sm font-medium shrink-0 ${short ? `drop flat pl-2 pr-2.5 py-0.5 ${tone === 'bad' ? 'red text-bad' : 'amber text-warn'}` : `h-8 w-8 justify-center hover:bg-warn/10 ${tone === 'bad' ? 'text-bad' : 'text-warn'}`} ${className}`} icon={<><TriangleAlert size={16} strokeWidth={1.9} aria-hidden />{short && <span>{short}</span>}</>}>{children}</Hint>

/** One sentence under a tool or a card, shown while it is pointed at or focused. Its parent is `group relative` and names it with aria-describedby. */
export const Tip = ({ id, children, className = 'left-0' }: { id: string; children: ReactNode; className?: string }) => <span id={id} role="tooltip" className={`sheet !absolute top-[calc(100%+.4rem)] ${className} z-40 hidden w-max max-w-[17rem] rounded-xl px-3.5 py-2.5 text-left text-sm font-normal leading-snug text-soft whitespace-normal pointer-events-none [@media(hover:hover)]:group-hover:block group-focus-visible:block`}>{children}</span>
