import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { searchForWorkspaceRoot } from "vite";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// Worktree'lerde ui/node_modules ana depoya bağlantı (junction) olabilir: gerçek yolu da sunulabilir olsun
// (yoksa Geist yazı tipi "allow list dışında" kalır, ekran görüntüleri yedek yazı tipiyle çıkar).
const modules = existsSync("node_modules") ? realpathSync("node_modules") : null;

// Ayarlar > Sürüm: derleme anında gömülür. Sürümün tek kaynağı depo kökündeki VERSION (tools/surum.py); yoksa
// tauri.conf.json'a, o da yoksa "bilinmiyor"a düşer. (Protokol şema sürümü ayrıdır, buradan gelmez.)
function appVersion(): string {
  try {
    const v = readFileSync(new URL("../VERSION", import.meta.url), "utf8").trim();
    if (v) return v;
  } catch {
    /* VERSION yok: tauri.conf.json'a düş */
  }
  try {
    const conf = JSON.parse(readFileSync(new URL("../shell/src-tauri/tauri.conf.json", import.meta.url), "utf8")) as { version?: unknown };
    return typeof conf.version === "string" ? conf.version : "bilinmiyor";
  } catch {
    return "bilinmiyor";
  }
}
function gitCommit(): string {
  try {
    const out = execFileSync("git", ["rev-parse", "--short", "HEAD"], { stdio: ["ignore", "pipe", "ignore"], timeout: 5000 });
    const hash = out.toString().trim();
    return /^[0-9a-f]{4,40}$/.test(hash) ? hash : "bilinmiyor";
  } catch {
    return "bilinmiyor";
  }
}

export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify(appVersion()),
    __GIT_COMMIT__: JSON.stringify(gitCommit()),
    __BUILD_DATE__: JSON.stringify(new Date().toISOString()),
  },
  server: {
    host: "127.0.0.1", port: Number(process.env.MASA_UI_PORT ?? 5173), strictPort: true,
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), ...(modules ? [modules] : [])] },
  },
  build: {
    target: "es2022",
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("node_modules/@xterm/")) return "xterm";
          if (
            id.includes("node_modules/react/") ||
            id.includes("node_modules/react-dom/") ||
            id.includes("node_modules/scheduler/") ||
            id.includes("node_modules/zustand/")
          ) {
            return "react-vendor";
          }
          if (id.includes("node_modules/lucide-react/")) return "icons";
          return undefined;
        },
      },
    },
  },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
