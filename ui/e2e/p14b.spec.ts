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

test("P14b: 1) günlük bakış verisi ana ekranda basılmaz; güvenli adres dahili tarayıcıda açılır, dışarı açılmaz", async ({ page }) => {
  await page.addInitScript(() => {
    (window as unknown as { __openedUrls: string[] }).__openedUrls = [];
    window.open = ((url?: string | URL) => {
      (window as unknown as { __openedUrls: string[] }).__openedUrls.push(String(url ?? ""));
      return null;
    }) as typeof window.open;
  });

  await mockWithBrief(page, FRESH_BRIEF);
  await open(page);

  // v2/v3 (932516c, 0711f32): Günlük Bakış kartı ana ekrandan kalktı; veri DOM'a basılmaz.
  await expect(page.getByRole("region", { name: "Proje kartları" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Günlük bakış" })).toHaveCount(0);
  await expect(page.getByTestId("daily-brief-time")).toHaveCount(0);
  await expect(page.getByTestId("daily-brief-stale")).toHaveCount(0);
  await expect(page.getByText("BIST 100")).toHaveCount(0);
  await expect(page.getByText("Nöromorfik algılayıcılarda olay tabanlı yeni mimari tanıtıldı")).toHaveCount(0);

  // Güvenli https adres dahili tarayıcıda açılır; window.open (dış tarayıcı) çağrılmaz.
  const openedBrowser = await page.evaluate(async () => {
    const p = "/src/app/actions/browserActions.ts";
    const m = await import(/* @vite-ignore */ p);
    return m.openBrowserUrl("https://sahtekisi.github.io/ahbar/1");
  });
  expect(openedBrowser).toBe(true);
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect(page.getByRole("combobox", { name: "Adres çubuğu" })).toHaveValue("https://sahtekisi.github.io/ahbar/1");
  const opened = await page.evaluate(() => (window as unknown as { __openedUrls: string[] }).__openedUrls);
  expect(opened).toEqual([]);

  await shot(page, "p14b-1-gunluk-veri-basilmaz");
});

test("P14b: 2) bayat günlük bakış verisi de ana ekranda kart/etiket açmaz", async ({ page }) => {
  const staleBrief = {
    ...FRESH_BRIEF,
    expires_at: "2020-01-01T00:00:00+03:00",
    stale: true,
  };
  await mockWithBrief(page, staleBrief);
  await open(page);

  // Kart v2/v3'te kaldırıldı: bayat veri ne kart ne "bayat" etiketi çizer; ana ekran özeti sağlam kalır.
  const card = page.getByRole("region", { name: "Günlük bakış" });
  await expect(card).toHaveCount(0);
  await expect(page.getByTestId("daily-brief-stale")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Özet" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Proje kartları" })).toBeVisible();

  await shot(page, "p14b-2-bayat-veri-kart-yok");
});

test("P14b: 3) dosya yokken (daily_brief: null) kart görünmez", async ({ page }) => {
  await mockWithBrief(page, null);
  await open(page);

  await expect(page.getByRole("region", { name: "Proje kartları" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Günlük bakış" })).toHaveCount(0);

  await shot(page, "p14b-3-yok");
});

test("P14b: 4) tehlikeli şemalar (javascript:, file:, data:) ve HTML/XSS engellenir", async ({ page }) => {
  await page.addInitScript(() => {
    (window as unknown as { __xss: boolean }).__xss = false;
    (window as unknown as { __openedUrls: string[] }).__openedUrls = [];
    window.open = ((url?: string | URL) => {
      (window as unknown as { __openedUrls: string[] }).__openedUrls.push(String(url ?? ""));
      return null;
    }) as typeof window.open;
  });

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
        title: "Veri şeması denemesi",
        source: "Test",
        url: "data:text/html,<script>window.__xss=true</script>",
        published_at: "2026-11-14T07:45:00+03:00",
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

  // Günlük Bakış kartı kalktı (v2/v3): zararlı başlık/kaynak DOM'a hiç basılmaz, betik çalışmaz.
  await expect(page.getByRole("region", { name: "Günlük bakış" })).toHaveCount(0);
  expect(await page.locator('img[src="x"], #xss, .view script').count()).toBe(0);
  const xss0 = await page.evaluate(() => (window as unknown as { __xss: boolean }).__xss);
  expect(xss0).toBe(false);

  // Ortak dahili bağlantı kapısı: tehlikeli şemalar reddedilir, hiçbiri açılmaz (ne dahili ne dış tarayıcı).
  for (const bad of ["javascript:alert(1)", "file:///C:/Windows/win.ini", "data:text/html,<script>window.__xss=true</script>"]) {
    const ok = await page.evaluate(async (u) => {
      const p = "/src/app/actions/browserActions.ts";
      const m = await import(/* @vite-ignore */ p);
      return m.openBrowserUrl(u);
    }, bad);
    expect(ok, bad).toBe(false);
  }
  expect(await page.evaluate(() => (window as unknown as { __openedUrls: string[] }).__openedUrls)).toEqual([]);
  expect(await page.locator(".browser-pane").count()).toBe(0);

  // Geçerli https adres dahili tarayıcıda açılır; dış tarayıcı (window.open) çağrılmaz.
  const ok = await page.evaluate(async () => {
    const p = "/src/app/actions/browserActions.ts";
    const m = await import(/* @vite-ignore */ p);
    return m.openBrowserUrl("https://sahtekisi.github.io/ahbar/safe");
  });
  expect(ok).toBe(true);
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect(page.getByRole("combobox", { name: "Adres çubuğu" })).toHaveValue("https://sahtekisi.github.io/ahbar/safe");
  expect(await page.evaluate(() => (window as unknown as { __openedUrls: string[] }).__openedUrls)).toEqual([]);

  const xss = await page.evaluate(() => (window as unknown as { __xss: boolean }).__xss);
  expect(xss).toBe(false);
  expect(await page.locator(".browser-pane img, .browser-pane script, .browser-pane b").count()).toBe(0);
});
