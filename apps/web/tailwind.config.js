/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ['Hanken Grotesk', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'Roboto', 'sans-serif'],
      },
      colors: {
        // Redesign palette, same values as the mobile app (components/market/tokens.ts).
        ws: {
          bg: '#F7F7F7',
          card: '#FFFFFF',
          text: '#1C1C1E',
          grey: '#8E8E93',
          'grey-light': '#AEAEB2',
          line: '#E9E9EB',
          fill: '#F2F2F4',
          border: '#ECECEF',
          green: '#34C759',
          'green-text': '#2FA84F',
          'green-light': '#E3F5E8',
          red: '#FF3B30',
          'red-text': '#D70015',
          'red-light': '#FDE8E7',
          blue: '#3478F6',
          'blue-text': '#1F5FC8',
          'blue-light': '#E4EEFB',
          amber: '#C27A00',
          black: '#1C1C1E',
        },
        primary: {
          DEFAULT: '#1A1A1A',
          foreground: '#FFFFFF',
        },
        accent: {
          DEFAULT: '#D4AF37',
          foreground: '#1A1A1A',
        },
        background: '#FFFFFF',
        foreground: '#1A1A1A',
        card: '#FFFFFF',
        'card-foreground': '#1A1A1A',
        muted: {
          DEFAULT: '#F5F5F5',
          foreground: '#737373',
        },
        secondary: {
          DEFAULT: '#F5F5F5',
          foreground: '#1A1A1A',
        },
        destructive: {
          DEFAULT: '#FF3B30',
          foreground: '#FFFFFF',
        },
        border: '#E5E5E5',
        input: '#E5E5E5',
        ring: '#1A1A1A',
      },
      borderRadius: {
        lg: '0.5rem',
        md: 'calc(0.5rem - 2px)',
        sm: 'calc(0.5rem - 4px)',
      },
    },
  },
  plugins: [],
}
