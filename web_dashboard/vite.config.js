import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
// Dev server proxies API calls to the FastAPI backend (default http://localhost:8000)
const target = process.env.VITE_API_TARGET || 'http://localhost:8000';
const paths = ['/auth', '/provider', '/admin', '/health'];
export default defineConfig({
  plugins: [react()],
  test: { environment: 'jsdom', globals: true, setupFiles: './src/setupTests.js' },
  server: { port: 5173, proxy: Object.fromEntries(paths.map((p) => [p, { target, changeOrigin: true }])) },
});
