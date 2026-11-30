import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the API runs on :8000 (uv run wms serve); Vite proxies /api (incl. WebSockets).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:8000", ws: true, changeOrigin: false } },
  },
  build: { outDir: "dist", sourcemap: true },
});
