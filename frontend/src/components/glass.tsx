import { useEffect, useRef } from 'react'
import { LENS, LIGHT } from '../glass'

const calm = () => matchMedia('(prefers-reduced-motion: reduce)')

/* ------------------------------------------------------------------ The lens of the menu: neutral glass on a spring */

type Place = { x: number; y: number; w: number; h: number }
/** Moves one element between places. It keeps its speed when it gets a new target on the way. Nothing here goes through React. */
export class Lens {
  private now: Place | null = null
  private to: Place = { x: 0, y: 0, w: 0, h: 0 }
  private v = { x: 0, y: 0, w: 0, h: 0 }
  private s = 0; private k = 0; private c = 0; private f = 0; private last = 0
  constructor(private el: HTMLElement) {}
  /** `jump`: be there at once (first paint, new window size, less motion wanted). */
  go(p: Place | null, jump = false) {
    if (!p) { this.stop(); this.now = null; this.el.style.display = 'none'; return }
    this.el.style.display = ''; const same = !!this.f && Math.hypot(p.x - this.to.x, p.y - this.to.y) < 16; this.to = p; if (same) return      // on its way there already
    if (!this.now || (jump && !this.f && Math.hypot(p.x - this.now.x, p.y - this.now.y) < 40) || calm().matches) { this.stop(); this.now = { ...p }; this.v = { x: 0, y: 0, w: 0, h: 0 }; this.s = 0; return this.draw() }
    const d = Math.hypot(p.x - this.now.x, p.y - this.now.y); if (d < .5 && Math.abs(p.w - this.now.w) < .5 && !this.f) { this.now = { ...p }; return this.draw() }
    // The damping follows from the distance, so that a short and a long way both end with the same few pixels too far.
    const ln = Math.log(Math.min(.3, LENS.overshoot / Math.max(d, 10))), z = -ln / Math.sqrt(Math.PI ** 2 + ln * ln), t = LENS.travel[0] + (LENS.travel[1] - LENS.travel[0]) * Math.min(1, d / LENS.far), w = (Math.PI - Math.acos(z)) / t / Math.sqrt(1 - z * z)
    this.k = w * w; this.c = 2 * z * w
    if (!this.f) { this.last = performance.now(); this.f = requestAnimationFrame(this.step) }
  }
  private step = (at: number) => {
    const n = this.now!, keys = ['x', 'y', 'w', 'h'] as const; let left = Math.min(.034, Math.max(0, (at - this.last) / 1000)); this.last = at      // a slow frame makes it wait, never jump
    while (left > 0) { const dt = Math.min(left, 1 / 240); left -= dt
      for (const i of keys) { this.v[i] += (this.k * (this.to[i] - n[i]) - this.c * this.v[i]) * dt; n[i] += this.v[i] * dt }
      this.s += (Math.min(1, Math.abs(this.v.x) / LENS.speed) * LENS.stretch - this.s) * Math.min(1, LENS.follow * dt) }
    if (keys.every(i => Math.abs(this.to[i] - n[i]) < .25 && Math.abs(this.v[i]) < 10) && this.s < .004) { this.now = { ...this.to }; this.v = { x: 0, y: 0, w: 0, h: 0 }; this.s = 0; this.f = 0; return this.draw() }
    this.draw(); this.f = requestAnimationFrame(this.step)
  }
  private draw() {
    const { x, y, w, h } = this.now!, more = w * this.s, dir = Math.max(-1, Math.min(1, this.v.x / 300))      // three quarters of the extra length go ahead, the rest trails behind
    const e = this.el.style; e.width = `${w + more}px`; e.height = `${h}px`; e.transform = `translate3d(${x - more / 2 + dir * more / 4}px, ${y}px, 0) scaleY(${1 - this.s * LENS.flatten})`; e.setProperty('--v', dir.toFixed(2)); e.setProperty('--s', (this.s / LENS.stretch).toFixed(2))
  }
  stop() { cancelAnimationFrame(this.f); this.f = 0 }
}

/* ------------------------------------------------------------------ The light at the edge of Home and Quick Search, and nowhere else */

const VERT = 'attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}'
/* White light at a curved edge. Every colour is the same light, a little further along and across the edge; where all three meet it is white,
   where it begins or ends it is warm or blue. The edge is the real outline of the control, whatever its width. */
const FRAG = `precision highp float;
uniform vec2 size,box;uniform float dpr,pad,rim,split,drift,inside_,outside_,level,sweep,spot,spotOn;
float len,r,per;
float along(vec2 q){ if(abs(q.x)<len) return q.y<0.? q.x+len : 2.*len+3.14159265*r+(len-q.x);
  if(q.x>=len) return 2.*len+r*(atan(q.y,q.x-len)+1.5707963); return 4.*len+3.14159265*r+r*(atan(-q.y,-(q.x+len))+1.5707963); }
float lobe(float u,float c,float w){ float d=abs(fract(u-c+.5)-.5); return exp(-d*d/(w*w)); }
float light(float u){ float s=sweep; float swell=sin(3.14159265*s); swell*=swell;
  float still=.8*lobe(u,.05+.05*sin(s*6.2831853),.06)+.62*lobe(u,.60-.04*sin(s*6.2831853),.075)+.3*lobe(u,.36+.03*sin(s*6.2831853),.05)+.24*lobe(u,.86,.05);
  float moving=1.5*swell*lobe(u,.02+s,.045+.07*swell);
  return still*(.92+.16*sin(u*37.7+s*12.566))+moving+spotOn*.55*lobe(u,spot,.06); }
void main(){ vec2 q=vec2(gl_FragCoord.x,size.y-gl_FragCoord.y)/dpr-size/dpr*.5; r=box.y*.5; len=max(0.,box.x*.5-r); per=4.*len+6.2831853*r;
  float d=length(vec2(max(abs(q.x)-len,0.),q.y))-r, u=along(q)/per, a=1./dpr;
  vec3 col=vec3(0.),halo=vec3(0.);
  for(int i=0;i<3;i++){ float o=float(i)-1., f=light(u+o*drift/per), half_=rim*(.32+.2*min(f,1.2)), e=d+rim*.55+o*split*.5;
    float band=1.-smoothstep(half_-a*.6,half_+a*.6+.35,abs(e)); float v=band*min(f*1.25,1.15);
    float h=light(u+o*drift*1.6/per); float glow=d<0.? exp(d/inside_)*.34 : exp(-d/outside_)*.42*(1.-smoothstep(pad*.6,pad,d)); 
    if(i==0){col.r=v;halo.r=glow*h;} else if(i==1){col.g=v;halo.g=glow*h;} else {col.b=v;halo.b=glow*h;} }
  float groove=(1.-smoothstep(rim*.5,rim*.5+.7,abs(d+rim*.55)))*.8;      // the edge is dark where no light falls
  halo=mix(vec3(dot(halo,vec3(.3333))),halo,.8);
  vec3 c=(col+halo)*level; float m=max(c.r,max(c.g,c.b)); float al=max(groove*min(level*1.6,1.),m*.75);
  gl_FragColor=vec4(min(c,vec3(1.)),clamp(al,0.,1.)); }`

type Draw = (c: HTMLCanvasElement, w: number, h: number, u: Record<string, number>) => boolean
let gpu: Draw | null | undefined
/** One drawing context for the whole app, made when it is first needed. Without it the controls keep their still glass. */
function painter(): Draw | null {
  if (gpu !== undefined) return gpu
  try {
    const cv = document.createElement('canvas'), gl = cv.getContext('webgl', { premultipliedAlpha: true, antialias: false, depth: false, stencil: false, powerPreference: 'low-power' })
    if (!gl) return gpu = null
    const part = (type: number, src: string) => { const s = gl.createShader(type)!; gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) ?? 'shader'); return s }
    const p = gl.createProgram()!; gl.attachShader(p, part(gl.VERTEX_SHADER, VERT)); gl.attachShader(p, part(gl.FRAGMENT_SHADER, FRAG)); gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error('link'); gl.useProgram(p)
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW); const a = gl.getAttribLocation(p, 'p'); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0)
    const at: Record<string, WebGLUniformLocation | null> = {}, loc = (n: string) => at[n] ??= gl.getUniformLocation(p, n)
    cv.addEventListener('webglcontextlost', e => { e.preventDefault(); gpu = null })
    return gpu = (c, w, h, u) => {
      if (gl.isContextLost()) return false
      const x = c.getContext('2d'); if (!x) return false
      const W = c.width, H = c.height; if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H }
      gl.viewport(0, 0, W, H); gl.uniform2f(loc('size'), W, H); gl.uniform2f(loc('box'), w, h); for (const k in u) gl.uniform1f(loc(k), u[k])
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); gl.drawArrays(gl.TRIANGLES, 0, 3); x.clearRect(0, 0, W, H); x.drawImage(cv, 0, 0); return true
    }
  } catch { return gpu = null }
}

/** The light at the edge of one control. Put it inside a `relative isolate` control: it lies behind the text and takes no clicks.
 *  `on`: the control is the chosen one. `near`: a wider part (the question field) whose focus counts as well. */
export function Chromatic({ strength = 1, on = false, near }: { strength?: number; on?: boolean; near?: string }) {
  const ref = useRef<HTMLCanvasElement>(null), api = useRef<{ chosen: (on: boolean) => void } | null>(null)
  useEffect(() => {
    const c = ref.current, host = c?.parentElement; if (!c || !host) return
    const L = LIGHT, still = calm(), area = near ? host.closest<HTMLElement>(near) ?? host : host
    let w = 0, h = 0, dpr = 1, level = 0, spotOn = 0, spot = 0, chosen = false, over = false, focus = false, down = false, start = -1, sweep = 0, last = 0, f = 0, gone = false
    const want = () => (down ? L.press : over || focus ? L.hover : chosen ? L.rest : 0) * strength
    const draw = () => { const p = painter(), ok = w > 0 && !!p && p(c, w, h, { dpr, pad: L.pad, rim: L.rim * (h < 40 ? .85 : 1), split: L.split, drift: Math.min(L.drift[1], L.drift[0] * (2 * Math.max(0, w - h) + Math.PI * h)), inside_: L.inside, outside_: L.outside, level, sweep, spot, spotOn }); c.classList.toggle('flat', w > 0 && !ok); c.style.opacity = ok ? '' : String(Math.min(1, level)) }
    const step = (at: number) => {
      f = 0; if (document.hidden) return
      const dt = Math.min(.05, (at - last) / 1000), to = want(), near1 = (a: number, b: number, t: number) => a + (b - a) * (1 - Math.exp(-dt / t)); last = at
      level = near1(level, to, to > level ? L.rise : L.fall); spotOn = near1(spotOn, over ? 1 : 0, .15); if (Math.abs(level - to) < .004) level = to; if (Math.abs(spotOn - (over ? 1 : 0)) < .01) spotOn = over ? 1 : 0
      if (start >= 0) { sweep = (at - start) / 1000 / L.lap; if (sweep >= 1 || !level) { sweep = 0; start = -1 } }
      draw(); if (start >= 0 || level !== to || spotOn !== (over ? 1 : 0)) f = requestAnimationFrame(step)      // nothing runs once it is calm
    }
    const run = () => { if (still.matches) { level = want(); sweep = 0; start = -1; spotOn = 0; return draw() } if (!f && !gone && !document.hidden) { last = performance.now(); f = requestAnimationFrame(step) } }
    const light = () => { if (start < 0 && !still.matches) start = performance.now(); run() }
    const size = () => { const b = { w: host.offsetWidth, h: host.offsetHeight }, d = Math.min(3, window.devicePixelRatio || 1); if (b.w === w && b.h === h && d === dpr) return; w = b.w; h = b.h; dpr = d; if (!w) return; c.width = Math.round((w + 2 * L.pad) * d); c.height = Math.round((h + 2 * L.pad) * d); draw() }
    const on_: [EventTarget, string, (e: any) => void][] = [
      [host, 'pointerenter', e => { if (e.pointerType === 'touch') return; over = true; light() }], [host, 'pointerleave', () => { over = down = false; run() }],
      [host, 'pointermove', e => { if (e.pointerType === 'touch' || still.matches) return; const b = host.getBoundingClientRect(), r = b.height / 2, l = Math.max(0, b.width / 2 - r), x = e.clientX - b.left - b.width / 2, y = e.clientY - b.top - r, P = 4 * l + 2 * Math.PI * r; spot = (Math.abs(x) < l ? y < 0 ? x + l : 2 * l + Math.PI * r + l - x : x >= l ? 2 * l + r * (Math.atan2(y, x - l) + Math.PI / 2) : 4 * l + Math.PI * r + r * (Math.atan2(-y, -(x + l)) + Math.PI / 2)) / P; run() }],
      [host, 'pointerdown', () => { down = true; light(); setTimeout(() => { down = false; run() }, 220) }],
      [area, 'focusin', e => { if (area === host && !host.matches(':focus-visible') && e.target === host) return; focus = true; light() }], [area, 'focusout', () => { focus = false; run() }],
      [document, 'visibilitychange', () => { if (document.hidden) { cancelAnimationFrame(f); f = 0; start = -1; sweep = 0 } else run() }], [window, 'resize', size], [still, 'change', run]]
    on_.forEach(([t, n, g]) => t.addEventListener(n, g)); const ro = new ResizeObserver(size); ro.observe(host); size()
    api.current = { chosen: x => { if (x === chosen) return; chosen = x; if (x) light(); else run() } }
    return () => { gone = true; cancelAnimationFrame(f); ro.disconnect(); on_.forEach(([t, n, g]) => t.removeEventListener(n, g)); api.current = null }
  }, [strength, near])
  useEffect(() => { api.current?.chosen(on) }, [on])
  return <canvas ref={ref} data-chromatic aria-hidden className="chromatic" style={{ inset: -LIGHT.pad, width: `calc(100% + ${2 * LIGHT.pad}px)`, height: `calc(100% + ${2 * LIGHT.pad}px)` }} />
}
