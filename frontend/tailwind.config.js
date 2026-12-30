import { readFileSync } from 'node:fs'
const c = JSON.parse(readFileSync(new URL('./src/theme.json', import.meta.url), 'utf8'))
const FONT = ['Montserrat', '"IBM Plex Sans Devanagari"', '"Nirmala UI"', 'system-ui', 'sans-serif']
/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      /* Six sizes for headings and figures: page 26 to 30 pixels, section 18 to 22, the main figures 26 to 30. */
      fontSize: {
        xs: ['0.875rem', '1.3rem'], sm: ['0.9375rem', '1.45rem'],             // 14 pixels for labels, 15 for tables; running text is 16
        sub: ['1.125rem', '1.45rem'], section: ['clamp(1.1875rem, 1.1rem + .3vw, 1.375rem)', '1.3'], lead: ['clamp(1.25rem, 1.12rem + .5vw, 1.4375rem)', '1.35'],
        figure: ['clamp(1.6rem, 1.4rem + .6vw, 1.875rem)', '1.15'], title: ['clamp(1.625rem, 1.5rem + .45vw, 1.875rem)', '1.2'], hero: ['clamp(2rem, 1.6rem + 1.1vw, 2.5rem)', '1.1'],
      },
      fontFamily: { sans: FONT, display: FONT },
      colors: { ...c, bg: c.page, card: 'rgb(24 59 99 / .025)', card2: 'rgb(255 255 255 / .62)', surface2: 'rgb(255 255 255 / .46)', track: 'rgb(24 59 99 / .11)', line: 'rgb(24 59 99 / .17)' },
      borderRadius: { '2xl': '.875rem', '3xl': '1.25rem', panel: '1.75rem', inner: '1.375rem' },
      lineHeight: { snug: '1.45' },                                        // running text; headings set their own
      transitionDuration: { DEFAULT: '150ms' },
      boxShadow: { card: '0 2px 6px rgb(15 23 42 / .04)', key: '0 4px 14px rgb(15 23 42 / .07)', float: '0 8px 24px rgb(15 23 42 / .10)' },      // three levels; index.css uses the same three
    },
  },
  plugins: [({ addVariant }) => addVariant('low', '@media (min-width: 1024px) and (max-height: 830px)')],      // laptops: the same page, a little closer together
}
