// Şef şeridi: "Şu an çalışan" satırlarında durum noktası sabit daire kalır, metin görünür, rozet kesilmez.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const pad = (n: number) => String(n).padStart(2, "0");
const stamp = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;

function workers(n: number) {
  const out = [];
  for (let i = 0; i < n; i++) {
    const old = i === 0; // ilk satır bayat (>2 sa)
    const d = new Date(Date.now() - (old ? 5 * 3_600_000 : i * 60_000));
    const name = i === 0 ? "şef" : `şef-${i + 1}`;
    out.push({ text: `${stamp(d)} · ${name} · projeler: Masa (Faz 2 şef şeridi düzeltmesi ve çok uzun bir proje listesi), Ornek Oyun, Asistan`, stale: false });
  }
  return out;
}

async function mockDaemon(page: Page, n: number) {
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      if (req.cmd === "hello") return reply({ protocol_version: 1, daemon_version: "0.1.0-fix" });
      if (req.cmd === "snapshot") {
        return reply({
          projects: [{ id: "yonetim", name: "Yönetim", folder: "C:\\code\\yonetim", workers: workers(n) }],
          terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {}, accounts: [],
          profiles: [{ name: "pwsh", label: "PowerShell" }],
        });
      }
      reply({});
    });
  });
}

async function measure(page: Page, scope: string) {
  const rows = page.locator(`${scope} .worker-line`);
  const count = await rows.count();
  for (let i = 0; i < count; i++) {
    const row = rows.nth(i);
    const dot = await row.locator(".dot").boundingBox();
    const text = await row.locator(".worker-rest").boundingBox();
    const rowBox = await row.boundingBox();
    expect(dot!.width).toBeLessThanOrEqual(12);
    expect(dot!.height).toBeLessThanOrEqual(12);
    // gece yarısından sonra bayat satırda tarih öneki ('24.11 19:00') çıkar, dar ekranda metin ~50 px kalır: görünür olması yeter
    expect(text!.width).toBeGreaterThan(40);
    expect(text!.x + text!.width).toBeLessThanOrEqual(rowBox!.x + rowBox!.width + 1);
  }
  return count;
}

for (const [n, width] of [[2, 1280], [5, 1280], [5, 420]] as const) {
  test(`şef şeridi: ${n} satır, ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await mockDaemon(page, n);
    await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/sefler`);
    await expect(page.locator(".proj-workers .worker-line").first()).toBeVisible();
    expect(await measure(page, ".proj-workers")).toBe(n);
    await expect(page.locator(".worker-line .worker-time").first()).toHaveText(/\d{2}:\d{2}/);
    // bayat rozet kesilmez: kutusu satırın içinde ve okunur genişlikte
    const tag = page.locator(".worker-line .stale-tag").first();
    await expect(tag).toBeVisible();
    const tb = await tag.boundingBox();
    expect(tb!.width).toBeGreaterThan(40);
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    await page.screenshot({ path: `${SHOTS}/fix-serit-${n}-${width}.png` });
  });
}

test("proje sayfasında da nokta sabit", async ({ page }) => {
  await mockDaemon(page, 3);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/proje/yonetim`);
  await expect(page.locator(".proj-workers .worker-line").first()).toBeVisible();
  await measure(page, ".proj-workers");
});
