import { forwardRef, RefObject, useEffect, useImperativeHandle, useRef } from 'react'

/** Two hands, each a short sequence of still pictures made for this page (docs/HOMEPAGE.md). Which picture is shown and how far the hands are apart depends on
 *  one number from 0 (apart) to 1 (the fingertips touch). Nothing here moves by itself. */
export const FRAMES = 36
const WIDE = .46, TIP = .03
type Size = 'small' | 'large'      // 800 and 1400 pixels wide
export const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches
export const clamp = (x: number, a = 0, b = 1) => Math.min(b, Math.max(a, x))
export const part = (x: number, a: number, b: number) => clamp((x - a) / (b - a))
export const ease = (x: number) => x * x * (3 - 2 * x)

/** The first and the last picture come first, then the ones between, coarse to fine, so that a slow connection still sees the whole movement. */
const order = () => { const o = [0, FRAMES - 1]; for (const s of [16, 8, 4, 2, 1]) for (let i = 0; i < FRAMES; i += s) if (!o.includes(i)) o.push(i); return o }
const store = new Map<string, HTMLImageElement>()
const name = (w: 'h' | 'r', i: number, size: Size) => `${import.meta.env.BASE_URL}home/${size}/${w}${String(i).padStart(2, '0')}.webp`

export type HandsRef = { set: (p: number) => void }
/** `gap`: distance of each fingertip from the middle at 0, in hundredths of the width of the window. `y`: height of the point where they touch. */
export const Hands = forwardRef<HandsRef, { gap: number; y?: string; at?: number; className?: string; onlyLast?: boolean }>(function Hands({ gap, y = '62%', at = 0, className = '', onlyLast }, ref) {
  const h = useRef<HTMLCanvasElement>(null), r = useRef<HTMLCanvasElement>(null), p = useRef(at), seen = useRef<Record<string, string>>({}), size = useRef<Size>('large')
  const draw = () => {
    const f = clamp(p.current) * (FRAMES - 1), want = Math.round(f), d = gap * (1 - ease(clamp(p.current)))
    for (const [w, c] of [['h', h.current], ['r', r.current]] as const) {
      if (!c) continue
      c.style.transform = `translate3d(${w === 'h' ? -d : d}vw,0,0)`
      let img: HTMLImageElement | undefined, src = ''
      for (let k = 0; k < FRAMES && !img; k++) for (const i of k ? [want - k, want + k] : [want]) { const n = name(w, i, size.current), x = store.get(n); if (x?.complete && x.naturalWidth) { img = x; src = n; break } }
      if (!img || seen.current[w] === src) continue
      seen.current[w] = src; if (c.width !== img.naturalWidth) { c.width = img.naturalWidth; c.height = img.naturalHeight }
      const g = c.getContext('2d')!; g.clearRect(0, 0, c.width, c.height); g.drawImage(img, 0, 0)
    }
  }
  useImperativeHandle(ref, () => ({ set: (x: number) => { p.current = x; draw() } }))
  useEffect(() => {
    size.current = innerWidth * Math.min(devicePixelRatio, 2) < 1100 ? 'small' : 'large'; let on = true
    const list = still() || onlyLast ? [Math.round(at * (FRAMES - 1)), FRAMES - 1] : order()
    const load = (i: number) => Promise.all((['h', 'r'] as const).map(w => { const n = name(w, i, size.current); let x = store.get(n); if (!x) { x = new Image(); x.decoding = 'async'; x.src = n; store.set(n, x) } return x.decode().catch(() => undefined) }))
    void (async () => { for (let k = 0; k < list.length && on; k += k ? 3 : 1) { await Promise.all(list.slice(k, k + (k ? 3 : 1)).map(load)); if (on) draw() } })()
    draw(); return () => { on = false }
  }, [])
  const box = 'absolute w-[134vw] sm:w-[92vw] lg:w-[62vw] aspect-[5/3] will-change-transform', off = `${TIP / WIDE * 100}%`
  return <div aria-hidden data-hands className={`absolute inset-0 overflow-hidden pointer-events-none ${className}`}><div className="absolute left-1/2 h-0 w-0" style={{ top: y }}>
    <span className="absolute right-0 top-0"><canvas ref={h} className={`${box} right-0`} style={{ marginRight: 0, top: 0, translate: `${off} -45.65%` }} /></span>
    <span className="absolute left-0 top-0"><canvas ref={r} className={`${box} left-0`} style={{ top: 0, translate: `-${off} -45.65%` }} /></span></div></div>
})

/** The grey lines of the marble, lit by a ring that travels outward from the point of contact. Their picture was taken from the marble itself, and it is laid over it with the same rule (`cover`). */
export type VeinsRef = { set: (radius: number, strength: number) => void }
export const Veins = forwardRef<VeinsRef, { y?: number }>(function Veins({ y = .62 }, ref) {
  const c = useRef<HTMLCanvasElement>(null), img = useRef<HTMLImageElement | null>(null), last = useRef('')
  useEffect(() => { const x = new Image(); x.src = `${import.meta.env.BASE_URL}home/veins.webp`; x.onload = () => { img.current = x } }, [])
  useImperativeHandle(ref, () => ({ set: (radius, strength) => {
    const e = c.current, i = img.current; if (!e) return
    const key = `${radius.toFixed(3)} ${strength.toFixed(2)}`; if (key === last.current) return; last.current = key
    e.style.visibility = strength > .01 ? 'visible' : 'hidden'; if (!i || strength <= .01) return
    const W = e.width = Math.round(innerWidth / 2), H = e.height = Math.round(innerHeight / 2), g = e.getContext('2d')!, k = Math.max(W / 1920, H / 1320), w = 1920 * k, h = 1320 * k, x0 = W / 2, y0 = H * y, R = Math.hypot(W, H) * .75
    const ring = (inner: number, peak: number, outer: number, a: number) => { const q = g.createRadialGradient(x0, y0, 0, x0, y0, Math.max(1, outer)); const s = (v: number) => clamp(v / Math.max(1, outer)); q.addColorStop(0, `rgba(0,0,0,${a * .42})`); q.addColorStop(s(inner), `rgba(0,0,0,${a * .42})`); q.addColorStop(s(peak), `rgba(0,0,0,${a})`); q.addColorStop(1, 'rgba(0,0,0,0)'); return q }
    const r = radius * R; for (let n = 0; n < 2; n++) g.drawImage(i, (W - w) / 2, (H - h) / 2, w, h);      // twice: the lines are faint
    g.globalCompositeOperation = 'source-in'
    const t = g.createLinearGradient(0, 0, W, 0); t.addColorStop(0, '#d9772f'); t.addColorStop(.36, '#2f7fd6'); t.addColorStop(.5, '#1668cc'); t.addColorStop(1, '#1f5793'); g.fillStyle = t; g.fillRect(0, 0, W, H)
    g.globalCompositeOperation = 'destination-in'; g.fillStyle = ring(r - R * .16, r, r + R * .05, strength); g.fillRect(0, 0, W, H); g.globalCompositeOperation = 'source-over'
  } }))
  return <canvas ref={c} aria-hidden className="absolute inset-0 h-full w-full pointer-events-none" style={{ visibility: 'hidden' }} />
})

/** How far a tall section has been scrolled through, from 0 to 1. It follows the page with a small delay that takes the steps out of a mouse wheel, and rests as soon as the page rests. */
export function useThrough(ref: RefObject<HTMLElement | null>, tell: (p: number) => void) {      // a section that is not pinned on a small screen counts from when it comes into view
  const f = useRef(tell); f.current = tell
  useEffect(() => {
    let now = -1, id = 0
    const goal = () => { const e = ref.current; if (!e) return 0; const b = e.getBoundingClientRect(); return b.height > innerHeight * 1.9 ? clamp(-b.top / (b.height - innerHeight)) : clamp((innerHeight * .75 - b.top) / (innerHeight * .9)) }
    const step = () => { const g = goal(), d = g - now; now = now < 0 || still() || Math.abs(d) < .0006 ? g : now + d * .2; f.current(now); id = now === g ? 0 : requestAnimationFrame(step) }
    const wake = () => { if (!id) id = requestAnimationFrame(step) }
    wake(); addEventListener('scroll', wake, { passive: true }); addEventListener('resize', wake)
    return () => { cancelAnimationFrame(id); removeEventListener('scroll', wake); removeEventListener('resize', wake) }
  }, [])
}
