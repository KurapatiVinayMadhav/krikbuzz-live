import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// In development the Vite server proxies REST and native WebSocket traffic to
// the FastAPI backend on :8000. In production FastAPI serves the built files
// itself, so the browser talks to a single origin and no proxy is involved.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/ws': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 900,
  },
});
