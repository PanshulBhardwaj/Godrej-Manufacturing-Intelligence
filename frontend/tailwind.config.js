/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontSize: { xs: ['0.8125rem', '1.15rem'] },      // 13 pixels: the smallest text for reading
      fontFamily: {
        sans: ['"DM Sans"', 'system-ui', 'Segoe UI', 'sans-serif'],
        display: ['Outfit', '"DM Sans"', 'system-ui', 'sans-serif'],
      },
      colors: {
        bg: '#050506', card: 'rgb(255 255 255 / .055)', card2: 'rgb(255 255 255 / .09)', line: 'rgb(255 255 255 / .14)',
        ink: '#f7f7f9', soft: '#dcdce4', muted: '#cacad5', dim: '#bfbfcb',
        accent: '#c5b7ff', 'accent-ink': '#0b0b0d', orange: '#ff6a1a', purple: '#8b6cff', green: '#1fa463',
        good: '#4fd990', warn: '#f5b342', bad: '#ff938a',
      },
      borderRadius: { '2xl': '1.25rem', '3xl': '1.75rem' },
    },
  },
  plugins: [],
}
