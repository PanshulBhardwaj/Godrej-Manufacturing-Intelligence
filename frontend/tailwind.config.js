/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"DM Sans"', 'system-ui', 'Segoe UI', 'sans-serif'],
        display: ['"Instrument Serif"', 'Georgia', '"Times New Roman"', 'serif'],
      },
      colors: {
        bg: '#000000', card: '#0f0f11', card2: '#18181b', line: '#27272a',
        ink: '#fafafa', soft: '#d4d4d8', muted: '#a1a1aa', dim: '#8b8b94',
        accent: '#c6e86b', 'accent-ink': '#12200e',
        good: '#7ddc9b', warn: '#f2b94b', bad: '#ff8f87',
      },
      borderRadius: { '2xl': '1.25rem', '3xl': '1.75rem' },
    },
  },
  plugins: [],
}
