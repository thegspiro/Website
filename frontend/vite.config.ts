import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// The portal is served by the API at /portal/, from the same origin as the
// API it calls, so there is no CORS and no proxy in production. `npm run dev`
// proxies /api and /static to a local API on port 8077.
export default defineConfig({
  base: '/portal/',
  plugins: [react()],
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8077',
      '/static': 'http://127.0.0.1:8077',
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
  },
});
