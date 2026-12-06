// P14b: Günlük Bakış kartı (dolu, bayat, yok durumları; yalnız http(s) adres açma; XSS güvenliği).
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const open = (page: Page, hash = "#/") => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

const SAMPLE_PROJECTS = [
  {
    id: "masa",
    name: "Masa",
    status: "aktif",
    phase: "Faz 1.5 · Günlük Bakış",
    next_action: "P14b kart entegrasyonu ve e2e doğrulaması",
    updated: "2026-11-14",
    folder: "C:\\code\\masa",
    workers: [{ text: "2026-11-14 20:50 · agy · P14b kart", stale: false }],
  },
  {
    id: "ahbar",
    name: "Ahbar",
    status: "yayında",
    phase: "Otomatik günlük bülten",
    next_action: null,
    updated: "2026-11-13",
    folder: "C:\\code\\haber",
    workers: [],
  },
];

const SAMPLE_TASKS = [
  { id: "tk-1", project: "Masa", title: "P14b Günlük Bakış kartı", priority: "yüksek", model: "opus", status: "sürüyor" },
  { id: "tk-2", project: "Ornek Oyun", title: "Play Console mağaza girişi", priority: "orta", model: "sonnet", status: "açık" },
];

const FRESH_BRIEF = {
  generated_at: "2026-11-14T08:05:00+03:00",
  expires_at: "2099-01-01T00:00:00+03:00",
  stale: false,
  news: [
    {
      title: "Nöromorfik algılayıcılarda olay tabanlı yeni mimari tanıtıldı",
      source: "Ahbar",
      url: "https://sahtekisi.github.io/ahbar/1",
      published_at: "2026-11-14T07:30:00+03:00",
    },
    {
      title: "Merkez Bankası enflasyon raporu ve politika çerçevesini paylaştı",
      source: "TRT Haber",
      url: "https://www.trthaber.com/haber/ekonomi/1",
      published_at: "2026-11-14T07:45:00+03:00",
    },
    {
      title: "Açık kaynak derleyici araç zincirinde bellek güvenliği iyileştirmeleri",
      source: "Hacker News",
      url: "https://news.ycombinator.com/item?id=1",
      published_at: "2026-11-14T07:55:00+03:00",
    },
  ],
  markets: [
    { key: "XU100", label: "BIST 100", value: 9850, change_pct: 1.42, as_of: "2026-11-14T08:00:00+03:00", stale: false },
    { key: "USDTRY", label: "USD/TRY", value: 34.52, change_pct: 0.15, as_of: "2026-11-14T08:00:00+03:00", stale: false },
    { key: "GAUTRY", label: "Gram Altın", value: 3026, change_pct: -0.35, as_of: "2026-11-14T08:00:00+03:00", stale: false },
    { key: "BTCUSD", label: "BTC/USD", value: 89400, change_pct: 3.1, as_of: "2026-11-14T08:00:00+03:00", stale: false },
  ],
};

async function mockWithBrief(page: Page, dailyBrief: unknown) {
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (ok: boolean, data: unknown) =>
        ws.send(JSON.stringify({ v: 1, id: req.id, ok, ...(ok ? { data } : { error: data }) }));
      if (req.cmd === "hello") {
        reply(true, { protocol_version: 1, daemon_version: "0.1.0-p14b" });
      } else if (req.cmd === "snapshot") {
        reply(true, {
          projects: SAMPLE_PROJECTS,
          terminals: [],
          agents: [],
          tasks: SAMPLE_TASKS,
          attention: [],
          limit: { five_hour_pct: 28, weekly_pct: 16, measured_at: Date.now(), stale: false },
          settings: {},
          daily_brief: dailyBrief,
        });
      } else {
        reply(true, {});
      }
    });
  });
}

test.use({ viewport: { width: 1440, height: 900 } });

test("P14b: 1) dolu kart (3 haber, 4 piyasa, üretim saati) ve yalnız http(s) adres açma", async ({ page }) => {
  await page.addInitScript(() => {
    (window as unknown as { __openedUrls: string[] }).__openedUrls = [];
    window.open = ((url?: string | URL) => {
      (window as unknown as { __openedUrls: string[] }).__openedUrls.push(String(url ?? ""));
      return null;
    }) as typeof window.open;
  });

  await mockWithBrief(page, FRESH_BRIEF);
  await open(page);

  const card = page.getByRole("region", { name: "Günlük bakış" });
  await expect(card).toBeVisible();
  await expect(card).toHaveAttribute("data-stale", "false");
  await expect(page.getByTestId("daily-brief-time")).toContainText("Üretim");
  await expect(page.getByTestId("daily-brief-stale")).toHaveCount(0);

  const markets = card.getByRole("list", { name: "Piyasalar" }).getByRole("listitem");
  await expect(markets).toHaveCount(4);
  await expect(markets.nth(0)).toContainText("BIST 100");
  await expect(markets.nth(1)).toContainText("USD/TRY");
  await expect(markets.nth(2)).toContainText("Gram Altın");
  await expect(markets.nth(3)).toContainText("BTC/USD");

  const headlines = card.getByRole("list", { name: "Haber başlıkları" }).getByRole("listitem");
  await expect(headlines).toHaveCount(3);
  await headlines.nth(0).click();

  // P48: haber başlığı dahili tarayıcıda açılır (window.open / dış tarayıcı yok)
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect(page.getByRole("textbox", { name: "Adres çubuğu" })).toHaveValue("https://sahtekisi.github.io/ahbar/1");
  const opened = await page.evaluate(() => (window as unknown as { __openedUrls: string[] }).__openedUrls);
  expect(opened).toEqual([]);

  await shot(page, "p14b-1-dolu");
});

test("P14b: 2) bayat kart soluk görünür ve bayat etiketi taşır", async ({ page }) => {
  const staleBrief = {
    ...FRESH_BRIEF,
    expires_at: "2020-01-01T00:00:00+03:00",
    stale: true,
  };
  await mockWithBrief(page, staleBrief);
  await open(page);

  const card = page.getByRole("region", { name: "Günlük bakış" });
  await expect(card).toBeVisible();
  await expect(card).toHaveAttribute("data-stale", "true");
  await expect(page.getByTestId("daily-brief-stale")).toHaveText("bayat");

  const borderStyle = await card.locator(".daily-brief-box").evaluate((el) => getComputedStyle(el).borderTopStyle);
  expect(borderStyle).toBe("dashed");

  await shot(page, "p14b-2-bayat");
});

test("P14b: 3) dosya yokken (daily_brief: null) kart görünmez", async ({ page }) => {
  await mockWithBrief(page, null);
  await open(page);

  await expect(page.getByRole("region", { name: "Proje kartları" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Günlük bakış" })).toHaveCount(0);

  await shot(page, "p14b-3-yok");
});

test("P14b: 4) tehlikeli şemalar (javascript:, file:, data:) ve HTML/XSS engellenir", async ({ page }) => {
  await page.addInitScript(
    ({ port, token }) => {
      (window as unknown as { __xss: boolean; __invoked: unknown[] }).__xss = false;
      (window as unknown as { __invoked: unknown[] }).__invoked = [];
      (window as unknown as { __TAURI_INTERNALS__: { invoke: (cmd: string, args?: unknown) => Promise<unknown> } }).__TAURI_INTERNALS__ = {
        invoke: async (cmd: string, args?: unknown) => {
          if (cmd === "daemon_info") return { port, token };
          (window as unknown as { __invoked: unknown[] }).__invoked.push({ cmd, args });
          return null;
        },
      };
    },
    { port: MOCK_PORT, token: MOCK_TOKEN },
  );

  await mockWithBrief(page, {
    ...FRESH_BRIEF,
    news: [
      {
        title: "<img src=x onerror=\"window.__xss=true\"><b>Tehlikeli Başlık</b>",
        source: "<script>window.__xss=true</script>",
        url: "javascript:alert(1)",
        published_at: "2026-11-14T07:30:00+03:00",
      },
      {
        title: "Yerel dosya sızıntı denemesi",
        source: "Test",
        url: "file:///C:/Windows/win.ini",
        published_at: "2026-11-14T07:40:00+03:00",
      },
      {
        title: "Geçerli güvenli haber",
        source: "Ahbar",
        url: "https://sahtekisi.github.io/ahbar/safe",
        published_at: "2026-11-14T07:50:00+03:00",
      },
    ],
  });
  await open(page);

  const card = page.getByRole("region", { name: "Günlük bakış" });
  const headlines = card.getByRole("list", { name: "Haber başlıkları" }).getByRole("button");
  await expect(headlines.nth(0)).toBeDisabled();
  await expect(headlines.nth(1)).toBeDisabled();
  await expect(headlines.nth(2)).toBeEnabled();

  await headlines.nth(2).click();
  // P48: güvenli haber dahili tarayıcıda açılır; dış tarayıcı (open_url) çağrılmaz
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect(page.getByRole("textbox", { name: "Adres çubuğu" })).toHaveValue("https://sahtekisi.github.io/ahbar/safe");
  const invoked = (await page.evaluate(() => (window as unknown as { __invoked: Array<{ cmd: string }> }).__invoked));
  expect(invoked.some((c) => c.cmd === "open_url")).toBe(false);

  const xss = await page.evaluate(() => (window as unknown as { __xss: boolean }).__xss);
  expect(xss).toBe(false);
  expect(await card.locator("img, script, b").count()).toBe(0);
});
