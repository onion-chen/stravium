/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{vue,ts,tsx}'],
  corePlugins: {
    preflight: false,
  },
  theme: {
    extend: {
      fontFamily: {
        display: [
          '"Space Grotesk"',
          '"Inter"',
          '"Noto Sans SC"',
          '-apple-system',
          'BlinkMacSystemFont',
          'sans-serif',
        ],
        sans: [
          '"Inter"',
          '"Noto Sans SC"',
          '-apple-system',
          'BlinkMacSystemFont',
          '"Segoe UI"',
          '"PingFang SC"',
          '"Hiragino Sans GB"',
          '"Microsoft YaHei"',
          'sans-serif',
        ],
        mono: [
          '"JetBrains Mono"',
          '"Fira Code"',
          'ui-monospace',
          'SFMono-Regular',
          'Menlo',
          'Monaco',
          'Consolas',
          'monospace',
        ],
      },
      colors: {
        cyber: {
          obsidian: '#040711',
          bg: '#040711',
          surface: '#070d1c',
          card: '#0b1426',
          elevated: '#101d35',
          border: '#192a46',
          electric: '#00e5ff',
          cyan: '#22d3ee',
          sky: '#38bdf8',
          indigo: '#6366f1',
        },
      },
    },
  },
  plugins: [],
}
