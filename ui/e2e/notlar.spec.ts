// P21: Notlar sekmesi — sahte daemon (bağlantı başına gerçek notes.py mantığı, bellek içi SQLite) ile uçtan uca.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const open = (page: Page) => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/notlar`);
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

test.use({ viewport: { width: 1440, height: 900 } });

test.beforeEach(async ({ page }) => {
  // Tarayıcıda openExternalUrl window.open'a düşer: çağrıları kaydet, sekme açılmasın.
  await page.addInitScript(() => {
    const w = window as unknown as { __opened: string[] };
    w.__opened = [];
    window.open = ((url?: string | URL) => { w.__opened.push(String(url)); return null; }) as typeof window.open;
  });
  // İlk açılış kurulum penceresi (SetupDialog) tıklamaları kapatmasın: sahte daemon snapshot'ında kapatılmış say.
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => server.send(raw));
    server.onMessage((raw) => {
      if (typeof raw === "string") {
        const f = JSON.parse(raw);
        if (f.ok && f.data && Array.isArray(f.data.terminals) && f.data.settings) {
          f.data.settings = { ...f.data.settings, setup_dismissed: true };
          ws.send(JSON.stringify(f));
          return;
        }
      }
      ws.send(raw);
    });
  });
});

const sentCmds = (page: Page) => {
  const sent: { cmd: string; data: Record<string, unknown> }[] = [];
  page.on("websocket", (ws) => {
    if (ws.url().endsWith("/ws/control")) ws.on("framesent", (f) => sent.push(JSON.parse(String(f.payload))));
  });
  return sent;
};

test("p21 notlar: gezinme, ekleme (Ctrl+Enter), durum, filtre", async ({ page }) => {
  const sent = sentCmds(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}`);
  await page.getByRole("navigation").getByRole("button", { name: "Notlar" }).click();
  await expect(page.getByRole("heading", { name: "Notlar", level: 1 })).toBeVisible();
  const list = page.getByRole("list", { name: "Notlar" });
  await expect(list.getByRole("listitem")).toHaveCount(2); // fixture: açık + işleniyor (bitti gizli)
  await shot(page, "p21-1-notlar");

  const box = page.getByRole("textbox", { name: "Not metni" });
  await box.fill("   \n  ");
  await expect(page.getByRole("button", { name: "Ekle" })).toBeDisabled();
  await box.fill("İncele: https://github.com/ornek/yeni-skill 🧩\nikinci satır");
  await box.press("Control+Enter");
  await expect(box).toHaveValue("");
  const first = list.getByRole("listitem").first();
  await expect(first).toContainText("ikinci satır");
  await expect(first).toContainText("link");
  expect(sent.find((m) => m.cmd === "note.add")?.data).toEqual({
    text: "İncele: https://github.com/ornek/yeni-skill 🧩\nikinci satır", source: "masa",
  });

  // Link: P48 ile dahili tarayıcıda açılır (window.open / dış tarayıcı yok)
  await first.getByRole("button", { name: "https://github.com/ornek/yeni-skill" }).click();
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect(page.getByRole("textbox", { name: "Adres çubuğu" })).toHaveValue("https://github.com/ornek/yeni-skill");
  expect(await page.evaluate(() => (window as unknown as { __opened: string[] }).__opened)).toEqual([]);
  await page.getByRole("navigation").getByRole("button", { name: "Notlar" }).click();
  await expect(page.getByRole("heading", { name: "Notlar", level: 1 })).toBeVisible();

  const id = Number((await first.getAttribute("aria-label"))?.replace("Not ", ""));
  await first.getByRole("combobox", { name: `Not ${id} durumu` }).selectOption("bitti");
  await expect(list.getByRole("listitem")).toHaveCount(2);
  await expect(list).not.toContainText("yeni-skill");
  await page.getByRole("radio", { name: "Tümü" }).click();
  await expect(list.getByRole("listitem")).toHaveCount(4);
  await expect(list.getByRole("listitem", { name: `Not ${id}` })).toContainText("Bitti");
  await shot(page, "p21-2-tumu");
});

test("p21 notlar: sil + geri al, sonra 5 sn sonunda kalıcı silme", async ({ page }) => {
  const sent = sentCmds(page);
  await open(page);
  const list = page.getByRole("list", { name: "Notlar" });
  await expect(list.getByRole("listitem")).toHaveCount(2);
  await page.getByRole("button", { name: "Not 3 sil" }).click();
  await expect(list.getByRole("listitem")).toHaveCount(1);
  await expect(page.getByRole("status").filter({ hasText: "Not silindi" })).toBeVisible();
  await shot(page, "p21-3-geri-al");
  await page.getByRole("button", { name: "Geri al" }).click();
  await expect(list.getByRole("listitem")).toHaveCount(2);
  expect(sent.some((m) => m.cmd === "note.delete")).toBe(false);

  await page.getByRole("button", { name: "Not 3 sil" }).click();
  await expect.poll(() => sent.filter((m) => m.cmd === "note.delete").length, { timeout: 8000 }).toBe(1);
  expect(sent.find((m) => m.cmd === "note.delete")?.data).toEqual({ id: 3 });
  await expect(list.getByRole("listitem")).toHaveCount(1);
  await expect(page.getByRole("status").filter({ hasText: "Not silindi" })).toHaveCount(0);
});

test("p21 notlar: XSS metni düz yazılır, güvensiz şema tıklanamaz, uzun metin taşmaz", async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 900 });
  await open(page);
  const box = page.getByRole("textbox", { name: "Not metni" });
  await box.fill('<img src=x onerror="window.__xss=1"> javascript:alert(1) data:text/html,x');
  await page.getByRole("button", { name: "Ekle" }).click();
  const list = page.getByRole("list", { name: "Notlar" });
  const xss = list.getByRole("listitem").first();
  await expect(xss).toContainText("<img src=x");
  await expect(xss.getByRole("button", { name: /javascript|data:/ })).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();

  await box.fill("https://ornek.com/" + "a".repeat(3000) + "\n" + "uzun ".repeat(800));
  await page.getByRole("button", { name: "Ekle" }).click();
  const long = list.getByRole("listitem").first();
  await expect(long.getByRole("button", { name: "Devamını göster" })).toBeVisible();
  const fits = await long.evaluate((el) => el.scrollWidth <= el.clientWidth + 1);
  expect(fits).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await shot(page, "p21-4-uzun-900");

  await box.fill("x".repeat(16 * 1024 + 1));
  await page.getByRole("button", { name: "Ekle" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "çok uzun" })).toBeVisible();
});

const PNG_1X1 = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8AAAAMBAQAY3Y2wAAAAAElFTkSuQmCC",
  "base64",
);
const MP4_MINI = Buffer.concat([
  Buffer.from([0x00, 0x00, 0x00, 0x18]),
  Buffer.from("ftypisom", "ascii"),
  Buffer.from([0x00, 0x00, 0x02, 0x00]),
  Buffer.from("isomiso2mp41", "ascii"),
  Buffer.alloc(64),
]);

test("paket C not medyası: ekleme, lightbox (Esc), video controls, sahte .png reddi, ek kaldırma ve geri al", async ({ page }) => {
  const sent = sentCmds(page);
  await open(page);
  const list = page.getByRole("list", { name: "Notlar" });
  await expect(list.getByRole("listitem")).toHaveCount(2);

  // 1) Uzantısı .png ama içi HTML: daemon 415 ile reddeder
  const fileInput = page.locator('input[aria-label="Medya dosyası seç"]');
  await fileInput.setInputFiles({
    name: "sahte.png",
    mimeType: "image/png",
    buffer: Buffer.from("<html><script>alert(1)</script></html>"),
  });
  await page.getByRole("button", { name: "Ekle" }).click();
  await expect(page.getByRole("alert").filter({ hasText: /desteklenmeyen/i })).toBeVisible();
  await page.getByRole("button", { name: "sahte.png taslaktan kaldır" }).click();

  // 2) Gerçek PNG (Türkçe ve boşluklu ad) + MP4 ekle
  await fileInput.setInputFiles([
    { name: "Çalışma ödevi ş.png", mimeType: "image/png", buffer: PNG_1X1 },
    { name: "deneme klip.mp4", mimeType: "video/mp4", buffer: MP4_MINI },
  ]);
  await page.getByRole("textbox", { name: "Not metni" }).fill("Medyalı not");
  await page.getByRole("button", { name: "Ekle" }).click();

  const first = list.getByRole("listitem").first();
  await expect(first).toContainText("Medyalı not");
  const thumbBtn = first.getByRole("button", { name: "Büyüt: Çalışma ödevi ş.png" });
  await expect(thumbBtn).toBeVisible();
  const img = thumbBtn.locator("img");
  await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.complete && el.naturalWidth > 0)).toBe(true);

  // Video yerinde oynatılır: controls var, autoplay yok
  const video = first.locator("video");
  await expect(video).toBeVisible();
  expect(await video.evaluate((v: HTMLVideoElement) => v.controls && !v.autoplay)).toBe(true);

  // 3) Resme tıklayınca büyük görünüm (Dialog), Esc ile kapanır
  await thumbBtn.click();
  const dlg = page.getByRole("dialog");
  await expect(dlg).toBeVisible();
  await expect(dlg).toContainText("Çalışma ödevi ş.png");
  await page.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);

  // 4) Ek kaldır + Geri al (5 sn içinde daemon'a note.media_detach gitmez)
  await first.getByRole("button", { name: "Çalışma ödevi ş.png ekini kaldır" }).click();
  await expect(thumbBtn).toHaveCount(0);
  await expect(page.getByRole("status").filter({ hasText: "Ek kaldırıldı" })).toBeVisible();
  await page.getByRole("button", { name: "Geri al" }).click();
  await expect(thumbBtn).toBeVisible();
  expect(sent.some((m) => m.cmd === "note.media_detach")).toBe(false);

  // 5) Panodan resim yapıştırma taslağa eklenir
  const box = page.getByRole("textbox", { name: "Not metni" });
  await box.evaluate((el, b64) => {
    const raw = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([raw], "pano-goruntu.png", { type: "image/png" }));
    const ev = new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true });
    el.dispatchEvent(ev);
  }, PNG_1X1.toString("base64"));
  await expect(page.getByRole("list", { name: "Eklenecek medya" })).toContainText("pano-goruntu.png");
});
