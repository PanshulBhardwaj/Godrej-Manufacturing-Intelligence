/** Liquid glass for the boxes: what lies behind a box bends at its edge, as in a thick lens.
 *  Each size of box needs a picture that says which way every point is bent: red for sideways, green for up and down, middle grey for "straight on".
 *  The picture is drawn by the browser from a few shapes, so it costs next to nothing. Browsers that cannot bend a background (Safari, Firefox)
 *  and people who ask for less transparency keep the soft glass from the style sheet. */
const NS = 'http://www.w3.org/2000/svg', EDGE = 26, BEND = 92, RADIUS = 28
export const picture = (w: number, h: number, edge = EDGE, r = RADIUS) => `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="${NS}" width="${w}" height="${h}"><defs><linearGradient id="x"><stop stop-color="#f00"/><stop offset="1" stop-color="#000"/></linearGradient><linearGradient id="y" x2="0" y2="1"><stop stop-color="#0f0"/><stop offset="1" stop-color="#000"/></linearGradient><filter id="b" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="${edge / 3}"/></filter></defs><rect width="100%" height="100%"/><rect width="100%" height="100%" fill="url(#x)"/><rect width="100%" height="100%" fill="url(#y)" style="mix-blend-mode:screen"/><rect x="${edge * .8}" y="${edge * .8}" width="${Math.max(0, w - edge * 1.6)}" height="${Math.max(0, h - edge * 1.6)}" rx="${r}" fill="#808000" filter="url(#b)"/></svg>`)}`

export function liquid(root: HTMLElement) {
  if (!('chrome' in window) || matchMedia('(prefers-reduced-transparency: reduce)').matches || !('ResizeObserver' in window)) return () => {}
  const svg = document.createElementNS(NS, 'svg'); svg.setAttribute('aria-hidden', 'true'); svg.setAttribute('width', '0'); svg.setAttribute('height', '0'); svg.style.cssText = 'position:absolute;pointer-events:none'; document.body.append(svg)
  const made = new Map<string, SVGFilterElement>(), boxes = new Map<HTMLElement, string>(); let wait = 0
  const lens = (w: number, h: number) => {
    const key = `lens${w}x${h}`; if (made.has(key)) return key
    const f = document.createElementNS(NS, 'filter'), img = document.createElementNS(NS, 'feImage'), move = document.createElementNS(NS, 'feDisplacementMap'), set = (e: Element, a: Record<string, string | number>) => Object.entries(a).forEach(([k, v]) => e.setAttribute(k, String(v)))
    set(f, { id: key, x: 0, y: 0, width: w, height: h, filterUnits: 'userSpaceOnUse', 'color-interpolation-filters': 'sRGB' }); set(img, { href: picture(w, h), x: 0, y: 0, width: w, height: h, result: 'map', preserveAspectRatio: 'none' }); set(move, { in: 'SourceGraphic', in2: 'map', scale: BEND, xChannelSelector: 'R', yChannelSelector: 'G' })
    f.append(img, move); svg.append(f); made.set(key, f); return key
  }
  const fit = () => {
    wait = 0; boxes.forEach((old, e) => { if (!e.isConnected) { size.unobserve(e); boxes.delete(e); return } const w = Math.round(e.offsetWidth), h = Math.round(e.offsetHeight), key = w > EDGE * 2 && h > EDGE * 2 ? lens(w, h) : ''; if (key === old) return; boxes.set(e, key); if (key) { e.style.setProperty('--lens', `url(#${key})`); e.style.setProperty('--soft', '2px') } else { e.style.removeProperty('--lens'); e.style.removeProperty('--soft') } })
    const used = new Set(boxes.values()); made.forEach((f, k) => { if (!used.has(k)) { f.remove(); made.delete(k) } })
  }
  const soon = () => { if (!wait) wait = requestAnimationFrame(fit) }, size = new ResizeObserver(soon)
  const find = () => { root.querySelectorAll<HTMLElement>('.glass').forEach(e => { if (!boxes.has(e) && !e.parentElement?.closest('.glass')) { boxes.set(e, ''); size.observe(e) } }); soon() }
  const look = new MutationObserver(l => { if (l.some(m => m.addedNodes.length || m.removedNodes.length)) find() }); look.observe(root, { childList: true, subtree: true }); find()
  return () => { cancelAnimationFrame(wait); size.disconnect(); look.disconnect(); boxes.forEach((_, e) => { e.style.removeProperty('--lens'); e.style.removeProperty('--soft') }); svg.remove() }
}
