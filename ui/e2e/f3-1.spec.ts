// F3-1: toplayıcı panelleri. Daemon Günlük Bakış kartını panelden besler (snapshot daily_brief) ve eskisi gibi görünür; kayıtsız panel genel kartla gelir (Ö14, Ö15).
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const open = (page: Page) => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
const now = Date.now();

const BRIEF = {
  generated_at: new Date(now).toISOString(),
  expires_at: new Date(now + 45 * 60000).toISOString(),
  news: [{ title: "Panelden gelen haber", source: "Kaynak", url: "https://example.org/a", published_at: new Date(now).toISOString() }],
  markets: ["a", "b", "c", "d"].map((k) => ({ key: k, label: `Piyasa ${k}`, value: 10, change_pct: 1, as_of: new Date(now).toISOString(), stale: false })),
};
const panel = (name: string, extra: Record<string, unknown>) => ({
  name, title: name, privacy: "E0", interval_s: 60, stale_after_s: 120, stale: false, generated_at: now, ...extra,
});

async function mockPanels(page: Page, panels: unknown[], dailyBrief: unknown = null) {
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      if (req.cmd === "hello") reply({ protocol_version: 1, daemon_version: "0.1.0-f3-1" });
      else if (req.cmd === "snapshot") {
        reply({ projects: [], terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {}, daily_brief: dailyBrief, panels });
      } else reply({});
    });
  });
}

test.use({ viewport: { width: 1440, height: 900 } });

test("F3-1: gunluk-bakis paneli eski kartı doldurur, ikinci kart çıkmaz", async ({ page }) => {
  await mockPanels(page, [panel("gunluk-bakis", { title: "Günlük bakış", data: BRIEF })], BRIEF);
  await open(page);
  const card = page.getByRole("region", { name: "Günlük bakış" });
  await expect(card).toBeVisible();
  await expect(card.getByRole("list", { name: "Piyasalar" }).getByRole("listitem")).toHaveCount(4);
  await expect(card.getByRole("list", { name: "Haber başlıkları" }).getByRole("listitem")).toHaveCount(1);
  await expect(page.getByRole("region", { name: "Veri panelleri" })).toHaveCount(0);
});

test("F3-1: kayıtsız panel genel kart; bayatlık, bozuk ve boş panel yalnız kendi kartını etkiler; HTML basılmaz", async ({ page }) => {
  await mockPanels(page, [
    panel("taze", { data: { sicaklik: 21, ad: "<img src=x onerror=window.__xss=1>" } }),
    panel("bayat", { stale: true, last_error: "ağ yok", data: { x: 1 } }),
    panel("bozuk", { problem: "dosya okunamadı", data: null }),
    panel("bos", { generated_at: null, data: null }),
  ]);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/paneller`); // paket D: veri kartları Paneller sayfasında
  const taze = page.getByTestId("data-panel-taze");
  await expect(taze).toContainText("21");
  await expect(taze).toHaveAttribute("data-stale", "false");
  await expect(page.getByTestId("data-panel-bayat")).toHaveAttribute("data-stale", "true");
  await expect(page.getByTestId("data-panel-bayat")).toContainText("Son deneme: ağ yok");
  await expect(page.getByTestId("data-panel-bozuk")).toContainText("Panel okunamadı");
  await expect(page.getByTestId("data-panel-bos")).toContainText("İlk veri bekleniyor");
  expect(await taze.locator("img").count()).toBe(0);
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();
});
