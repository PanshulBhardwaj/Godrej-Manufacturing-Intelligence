import { useMemo, useState } from 'react'
import { useApp } from '../ctx'
import { DASH, SERIES } from '../theme'

/** One plant keeps one colour and one stroke in every graph of the app, whatever the order of the rows. */
export function usePlantLook() {
  const { plants } = useApp()
  return useMemo(() => { const at = new Map([...plants].sort((a, b) => a.id - b.id).flatMap((p, i) => [[p.id, i], [p.name, i]] as [number | string, number][])), of = (k: number | string) => at.get(k) ?? SERIES.length - 1
    return { color: (k: number | string) => SERIES[of(k) % SERIES.length], dash: (k: number | string) => DASH[of(k) % DASH.length] } }, [plants])
}

export type Key = number | string
/** The plant that is pointed at, or the one that was chosen in the legend and stays. */
export function usePlantFocus() {
  const [over, setOver] = useState<Key | null>(null), [kept, setKept] = useState<Key | null>(null)
  return { on: over ?? kept, kept, point: setOver, keep: (k: Key) => { setOver(null); setKept(x => x === k ? null : k) } }
}
export type Focus = ReturnType<typeof usePlantFocus>
/** Chosen: 2.8 pixels at full strength. The others: 1.7 at 45%. Nothing chosen: all the same. */
export const lineLook = (k: Key, on: Key | null) => on == null ? { strokeWidth: 2.2, strokeOpacity: 1 } : k === on ? { strokeWidth: 2.8, strokeOpacity: 1 } : { strokeWidth: 1.7, strokeOpacity: .45 }

/** The names under a graph. Pointing at one brings its line forward; pressing it keeps it there. */
export const PlantLegend = ({ items, f, label }: { items: { id: Key; name: string; color: string; dash?: string }[]; f: Focus; label: string }) => <ul aria-label={label} className="mt-2 -mx-2 flex flex-wrap gap-x-1 gap-y-0.5 text-sm">{items.map(p => <li key={p.id}><button type="button" data-legend={p.id} aria-pressed={f.kept === p.id} onClick={() => f.keep(p.id)} onPointerEnter={e => { if (e.pointerType === 'mouse') f.point(p.id) }} onPointerLeave={() => f.point(null)} onFocus={e => { if (e.currentTarget.matches(':focus-visible')) f.point(p.id) }} onBlur={() => f.point(null)}
  className={`press rounded-lg px-2 h-7 sm:h-8 inline-flex items-center gap-2 cursor-pointer ${f.kept === p.id ? 'chosen' : 'text-soft hover:text-ink hover:bg-brand/5'}`}><svg width="20" height="8" aria-hidden><line x1="1" x2="19" y1="4" y2="4" stroke={p.color} strokeWidth="2.6" strokeDasharray={p.dash?.split(' ').map(x => +x * .7).join(' ')} /></svg>{p.name}</button></li>)}</ul>
