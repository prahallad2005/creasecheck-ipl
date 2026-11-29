import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    rolldownOptions: {
      output: {
        // Recharts and its d3 maths are the heaviest dependencies and only chart pages need them.
        // Separate vendor chunks keep every page chunk small, let the browser cache them once,
        // and keep each one well under Vite's 500 kB warning (together they are ~500 kB).
        // Higher priority wins when a module matches more than one group.
        codeSplitting: {
          groups: [
            { name: "charts-d3", priority: 40, test: /node_modules[\\/](d3-[^\\/]+|victory-vendor|internmap|decimal\.js-light)[\\/]/ },
            {
              name: "charts",
              priority: 30,
              test: /node_modules[\\/](recharts|es-toolkit|eventemitter3|immer|reselect|@reduxjs|redux|redux-thunk|react-redux|use-sync-external-store|tiny-invariant)[\\/]/,
            },
            { name: "react", priority: 20, test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/ },
            { name: "icons", priority: 10, test: /node_modules[\\/]lucide-react[\\/]/ },
          ],
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
  preview: {
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
});
