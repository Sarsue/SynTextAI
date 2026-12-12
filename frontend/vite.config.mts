import path from 'path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    // Keep the same output directory CRA used, so the Dockerfile and
    // api/app.py's static-file mount don't need to change.
    outDir: 'build',
  },
  server: {
    // 5173, Vite's own default, because the container holds 3000 and serves the
    // API there. This defaulted to 3000, which is the one port the dev server
    // can never have while the stack it proxies to is running: starting it
    // collided with Colima's forwarder every time, and tooling that reads this
    // file for the port concluded the dev server wanted a busy port and
    // refused. Overridable with VITE_DEV_PORT either way.
    port: Number(process.env.VITE_DEV_PORT ?? 5173),
    // Inotify events do not cross the Colima sshfs mount, so a dev server
    // running inside a container sees an edit on the host as nothing at all and
    // silently serves stale code. Polling costs CPU and is only wanted there,
    // hence the env var rather than always-on.
    watch: process.env.VITE_POLL ? { usePolling: true, interval: 300 } : undefined,
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET ?? 'http://localhost:5000',
        changeOrigin: true,
        secure: false,
      },
      // Plug-ins' own pages and addresses (docs/DEVELOPERS.md).
      '/addons': {
        target: process.env.VITE_API_TARGET ?? 'http://localhost:5000',
        changeOrigin: true,
        secure: false,
      },
      // The developer guide, pages the server writes (api/guide.py). Not /docs.css.
      '^/docs(/.*)?$': {
        target: process.env.VITE_API_TARGET ?? 'http://localhost:5000',
        changeOrigin: true,
        secure: false,
      },
      '/ws': {
        target: (process.env.VITE_API_TARGET ?? 'http://localhost:5000').replace(/^http/, 'ws'),
        ws: true,
        changeOrigin: true,
      },
    },
  },
});
