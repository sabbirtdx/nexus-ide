import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    // This host (Termux/Android) is easily oversubscribed by 8 parallel
    // jsdom workers; capping concurrency keeps async query timeouts reliable.
    maxWorkers: 4,
  },
})
