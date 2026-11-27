import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// npm run dev/build 的 cwd 即 web/，故 root 取默认；
// outDir / fs.allow 用相对路径，避免引入 node:path 与 @types/node。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    fs: { allow: ['..'] },
    proxy: {
      '/api': { target: 'http://127.0.0.1:8765', changeOrigin: true },
      '/ws': { target: 'ws://127.0.0.1:8765', ws: true },
    },
  },
  build: {
    outDir: '../app/web_dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
  },
});
