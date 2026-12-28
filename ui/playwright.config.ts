import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { defineConfig } from "@playwright/test";
import { claimPort } from "./e2e/portClaim";

// Sahte daemon için Python: MASA_PYTHON, yerel .venv ya da ana çalışma ağacının .venv'i.
const candidates = [
  process.env.MASA_PYTHON ?? "",
  resolve("../.venv/Scripts/python.exe"),
  resolve("../../../../.venv/Scripts/python.exe"),
];
const python = candidates.find((p) => p && existsSync(p)) ?? "python";

// Yalnız sahte daemon için üretilmiş, sır olmayan sabit test token'ı.
export const MOCK_TOKEN = "e2e-test-token";
// Portlar: MASA_UI_PORT / MASA_MOCK_PORT (açık), MASA_E2E_PORT_BASE (UI=base, mock=base+1) ya da varsayılan 5173/8780.
// Varsayılan portlar başka bir koşuda (paralel e2e: başka worktree) tutuluyorsa işletim sisteminden boş port alınır;
// seçim process.env'e yazılır, böylece worker'lar (bu dosyayı yeniden yükler), vite ve sahte daemon aynı değeri görür.
// MASA_E2E_REUSE=1 ile var olan sunucular yeniden kullanılacağı için sabit varsayılan portlar kalır.
// Aksi halde var olan sunucu yeniden kullanılmaz: başka dalın dev sunucusuyla yanlış arayüz sınanmaz.
const reuse = process.env.MASA_E2E_REUSE === "1";
const base = process.env.MASA_E2E_PORT_BASE ? Number(process.env.MASA_E2E_PORT_BASE) : null;
if (!process.env.MASA_UI_PORT) {
  process.env.MASA_UI_PORT = String(base ?? (reuse ? 5173 : await claimPort(5173)));
}
if (!process.env.MASA_MOCK_PORT) {
  process.env.MASA_MOCK_PORT = String(base !== null ? base + 1 : reuse ? 8780 : await claimPort(8780));
}
export const MOCK_PORT = Number(process.env.MASA_MOCK_PORT);
const UI_PORT = Number(process.env.MASA_UI_PORT);

export default defineConfig({
  testDir: "e2e",
  testMatch: "akicilik.spec.ts", // yalnız ölçüm dalı: üretim derlemesinde akıcılık
  workers: 1,
  reporter: "list",
  use: {
    baseURL: `http://127.0.0.1:${UI_PORT}`,
    // Sistemdeki Edge: tarayıcı indirmek gerekmez.
    channel: "msedge",
    viewport: { width: 1280, height: 800 },
    colorScheme: "dark",
    // Dil seçilmemişse arayüz sistem diline uyar; senaryolar Türkçe metin beklediği için tarayıcı dili sabit.
    locale: "tr-TR",
    // Açılış animasyonu, rehber turu ve Tanışma daveti e2e'lerde kapalı (v0.4 P5 daveti diğer testlerin tıklamalarını örtmesin; akış p5-tanisma.spec.ts'de sınanır); w2-tur.spec.ts bunu kendi boş depolamasıyla açar.
    storageState: {
      cookies: [],
      origins: [{
        origin: `http://127.0.0.1:${UI_PORT}`,
        localStorage: [{ name: "masa.ilk_acilis_goruldu", value: "1" }, { name: "masa.tur_goruldu", value: "1" }, { name: "masa.tanisma_durum", value: "reddedildi" }],
      }],
    },
  },
  webServer: [
    { command: `npx vite build && npx vite preview --host 127.0.0.1 --strictPort --port ${UI_PORT}`, timeout: 180_000, url: `http://127.0.0.1:${UI_PORT}`, reuseExistingServer: reuse },
    {
      command: `"${python}" ../tools/mock_daemon.py --port ${MOCK_PORT} --interval 3600 --token ${MOCK_TOKEN}`,
      url: `http://127.0.0.1:${MOCK_PORT}/health`,
      reuseExistingServer: reuse,
    },
  ],
});
