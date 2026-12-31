import { expect, it, vi } from 'vitest'
import { liquid, picture } from '../src/liquid'
it('the picture has the size of its box', () => { const s = decodeURIComponent(picture(300, 120)); expect(s).toContain('width="300" height="120"'); expect(s).toContain('#808000') })
it('leaves the page alone in a browser that cannot bend a background', () => { vi.stubGlobal('chrome', undefined); delete (window as any).chrome; const d = document.createElement('div'); d.innerHTML = '<div class="glass"></div>'; const stop = liquid(d); expect(document.querySelector('svg')).toBeNull(); expect((d.firstChild as HTMLElement).style.cssText).toBe(''); stop(); vi.unstubAllGlobals() })
