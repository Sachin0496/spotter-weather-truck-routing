import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the Django API runs on :8000 and Vite proxies /api to it, so
// the browser only ever talks to one origin (same as in production).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": process.env.API_ORIGIN ?? "http://127.0.0.1:8000" },
  },
  worker: { format: "es" },
  build: { chunkSizeWarningLimit: 1600 },
});
