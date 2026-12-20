// Vitrin derlemesi: `npx vite build -c vitrin.config.ts`. Sahte daemonlu, tek başına açılan önizleme (ağ/daemon yok).
import { mergeConfig } from "vite";
import base from "./vite.config";

export default mergeConfig(base, {
  base: "./",
  build: {
    outDir: process.env.VITRIN_OUT ?? "dist-vitrin",
    emptyOutDir: true,
    rollupOptions: { input: { vitrin: "vitrin.html" } },
  },
});
