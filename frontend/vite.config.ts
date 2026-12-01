import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { '/api': 'http://127.0.0.1:8000' } },
  build: {
    rollupOptions: {
      output: {
        // Split heavy vendors so cached chunks are reused across deployments
        // and no single chunk dominates the initial download.
        manualChunks(id) {
          if (id.includes('node_modules/recharts') || id.includes('node_modules/d3-') || id.includes('node_modules/victory-vendor')) return 'charts';
          if (id.includes('node_modules/react-dom') || id.includes('node_modules/react/') || id.includes('node_modules/scheduler')) return 'react-vendor';
          if (id.includes('node_modules/react-router') || id.includes('node_modules/@remix-run')) return 'router-vendor';
          if (id.includes('node_modules/axios')) return 'axios';
          return undefined;
        },
      },
    },
  },
});
