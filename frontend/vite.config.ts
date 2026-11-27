import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "node:path";

const proxyTarget = process.env.VITE_PROXY_TARGET ?? "http://localhost:8000";
const osrmProxyTarget = process.env.VITE_OSRM_PROXY_TARGET ?? "http://localhost:5001";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: proxyTarget,
        changeOrigin: true,
      },
      "/osrm": {
        target: osrmProxyTarget,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/osrm/, ""),
      },
    },
  },
});
