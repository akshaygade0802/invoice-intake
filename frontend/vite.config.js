import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the React dev server runs on 5173 and Flask on 5001, so
// /api is proxied across. In production Flask serves the built files itself
// and everything is same-origin, so no CORS anywhere.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": "http://127.0.0.1:5001" },
  },
  build: { outDir: "dist" },
});
