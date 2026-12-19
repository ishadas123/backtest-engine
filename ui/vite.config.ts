import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Production build goes to ui/dist, which scripts/run_api.py serves at http://127.0.0.1:8000/
export default defineConfig({ plugins: [react()], base: "./", build: { outDir: "dist", emptyOutDir: true } });
