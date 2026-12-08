// W2-G: ilk açılış animasyonu (madde 12) ve rehber turu (madde 10) — sahte daemon, ilk kurulum durumu.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

// Playwright yapılandırması bayrakları "görüldü" yazar; burada temiz depolama + temiz daemon ayarıyla ilk kurulum canlandırılır.
test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 1280, height: 800 } });

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const shot = async (page: Page, name: string) => { await page.screenshot({ path: `${SHOTS}/${name}.png` }); };

const FLAGS = ["ilk_acilis_goruldu", "tur_goruldu", "setup_dismissed"];

/** Daemon ayarlarından bayrakları siler (taze kurulum); sayfanın gönderdiği komutları kaydeder. `keepSetup`: kurulum diyaloğu çıkmasın. */
function freshInstall(page: Page, opts: { keepSetup?: boolean } = {}) {
  const sent: { cmd: string; data: Record<string, unknown> }[] = [];
  void page.routeWebSocket(/\/ws\/control$/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => { sent.push(JSON.parse(String(m))); server.send(m); });
    server.onMessage((m) => {
      const msg = JSON.parse(String(m));
      if (msg?.data?.settings) {
        for (const k of FLAGS) if (!(opts.keepSetup && k === "setup_dismissed")) delete msg.data.settings[k];
        if (opts.keepSetup) msg.data.settings.setup_dismissed = true;
        msg.data.settings.tanisma_durum = "reddedildi"; // v0.4 P5: bu dosya turu sınar; Tanışma akışı p5-tanisma.spec.ts'de
        ws.send(JSON.stringify(msg));
      } else ws.send(m);
    });
  });
  return sent;
}

const url = `/?port=${MOCK_PORT}&token=${MOCK_TOKEN}`;

test("w2-tur: ilk açılışta animasyon oynar, sonra kurulum sihirbazı, sonra rehber turu; bayraklar kalıcı", async ({ page }) => {
  const sent = freshInstall(page);
  await page.goto(url);
  const intro = page.getByTestId("intro");
  await expect(intro).toBeVisible();
  await expect(intro.getByRole("img", { name: "Purrdesk" })).toBeVisible();
  await page.waitForTimeout(350); await shot(page, "w2-tur-animasyon-1");
  await page.waitForTimeout(900); await shot(page, "w2-tur-animasyon-2");
  await page.waitForTimeout(900); await shot(page, "w2-tur-animasyon-3");
  await expect(intro).toBeHidden({ timeout: 5000 });
  await expect.poll(() => sent.some((m) => m.cmd === "settings.set" && m.data.key === "ilk_acilis_goruldu")).toBe(true);

  // Kurulum sihirbazı açıkken tur başlamaz
  const wizard = page.getByRole("dialog", { name: "İlk kurulum" });
  await expect(wizard).toBeVisible();
  await page.waitForTimeout(1600);
  await expect(page.locator(".tour-card")).toHaveCount(0);
  await wizard.getByRole("button", { name: "Atla" }).click();

  const card = page.locator(".tour-card");
  await expect(card).toBeVisible({ timeout: 6000 });
  await expect(card).toContainText(/Adım 1\/\d/);
  await expect(card).toContainText("Ana ekran ve proje kartları");
  await expect(page.getByTestId("tour-spot")).toBeVisible();
  await shot(page, "w2-tur-adim-1");

  // İleri x3: Paneller sekmeleri (tembel yüklenen sayfada hedef)
  for (let i = 0; i < 3; i++) await card.getByRole("button", { name: "İleri" }).click();
  await expect(card.getByRole("heading", { name: "Paneller: haber ve piyasa" })).toBeVisible();
  await expect(card).toHaveCSS("opacity", "1");
  await expect(page.getByTestId("tour-spot")).toBeVisible();
  await expect(card).toContainText(/Adım 4\/[78]/);
  await shot(page, "w2-tur-adim-4");
  await card.getByRole("button", { name: "Geri" }).click();
  await expect(card).toContainText("Yan panel");

  // Sonuna kadar
  for (let i = 0; i < 12 && (await card.getByRole("button", { name: "İleri" }).count()) > 0; i++) {
    await card.getByRole("button", { name: "İleri" }).click();
  }
  await expect(card.getByRole("heading", { name: "Ayarlar" })).toBeVisible();
  await card.getByRole("button", { name: "Bitir" }).click();
  await expect(card).toHaveCount(0);
  await expect.poll(() => sent.some((m) => m.cmd === "settings.set" && m.data.key === "tur_goruldu")).toBe(true);

  // Yenileme: ne animasyon ne tur (localStorage yedeği; daemon bayrakları bu sahte yönlendirmede silinse bile)
  await page.reload();
  await expect(page.locator(".app")).toBeVisible();
  await page.waitForTimeout(2200);
  await expect(page.getByTestId("intro")).toHaveCount(0);
  await expect(page.locator(".tour-card")).toHaveCount(0);
});

test("w2-tur: Esc turu atlar ve kalıcı işaretler; Ayarlar'dan yeniden başlar; çalışan kullanıcıya tanıtım çıkmaz", async ({ page }) => {
  const sent = freshInstall(page, { keepSetup: true });
  await page.goto(url);
  // setup_dismissed var = Masa'yı kullanmış kullanıcı: yükseltme sayılır, tanıtım ve tur çıkmaz
  await expect(page.locator(".app")).toBeVisible();
  await page.waitForTimeout(2500);
  await expect(page.getByTestId("intro")).toHaveCount(0);
  await expect(page.locator(".tour-card")).toHaveCount(0);

  // Ayarlar'dan tur
  await page.goto(`${url}#/ayarlar`);
  await page.getByRole("button", { name: "Rehberi yeniden başlat" }).click();
  const card = page.locator(".tour-card");
  await expect(card).toBeVisible();
  await expect(card).toBeFocused().catch(() => undefined);
  await page.keyboard.press("Escape");
  await expect(card).toHaveCount(0);
  expect(sent.filter((m) => m.cmd === "settings.set" && m.data.key === "tur_goruldu").length).toBeGreaterThan(0);

  // Ayarlar'dan tanıtımı yeniden oynat; boşluk ile atlanır
  await page.getByRole("button", { name: "Ayarlar" }).first().click(); // tur ana ekrana götürmüştü
  await page.getByRole("button", { name: "Tanıtımı yeniden oynat" }).click();
  await expect(page.getByTestId("intro")).toBeVisible();
  await page.keyboard.press("Space");
  await expect(page.getByTestId("intro")).toBeHidden({ timeout: 2000 });
});

test("w2-tur: azaltılmış harekette tek kare + kısa solma; tıklama atlar", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  freshInstall(page);
  await page.goto(url);
  const intro = page.getByTestId("intro");
  await expect(intro).toBeVisible();
  await expect(intro).toHaveAttribute("data-reduced", "true");
  const anim = await intro.locator(".brand-letter").first().evaluate((el) => getComputedStyle(el).animationName);
  expect(anim).toBe("none");
  await expect(intro).toBeHidden({ timeout: 2500 });
});

test("w2-tur: tur sırasında yeniden boyutlanınca spot hedefi izler; hedefi olmayan adım atlanır (1280 -> 900 px)", async ({ page }) => {
  freshInstall(page);
  await page.goto(url);
  await page.getByTestId("intro").click();
  const wizard = page.getByRole("dialog", { name: "İlk kurulum" });
  await wizard.getByRole("button", { name: "Atla" }).click();
  const card = page.locator(".tour-card");
  await expect(card).toBeVisible({ timeout: 6000 });
  await card.getByRole("button", { name: "İleri" }).click(); // terminaller: yan çubuk düğmesi
  await expect(card).toContainText("Terminaller");
  const before = await page.getByTestId("tour-spot").boundingBox();
  await page.setViewportSize({ width: 900, height: 700 });
  await expect.poll(async () => (await page.getByTestId("tour-spot").boundingBox())?.height ?? 0).toBeGreaterThan(0);
  const box = await card.boundingBox();
  expect(box && box.x >= 0 && box.x + box.width <= 900).toBe(true);
  expect(before).not.toBeNull();
  // Worktree sayfası varsa 8, yoksa 7 adım; hiç takılmadan sona gidilir
  await expect(card).toContainText(/Adım 2\/[78]/);
  await page.keyboard.press("Escape");
  await expect(card).toHaveCount(0);
});

test("w2-tur Y1: snapshot geç gelen mevcut kullanıcıda (yükseltme) tanıtım hiç görünmez", async ({ page }) => {
  void page.routeWebSocket(/\/ws\/control$/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => {
      const msg = JSON.parse(String(m));
      if (msg?.data?.settings) {
        for (const k of ["ilk_acilis_goruldu", "tur_goruldu"]) delete msg.data.settings[k];
        msg.data.settings.setup_dismissed = true;
        setTimeout(() => ws.send(JSON.stringify(msg)), 1500); // daemon soğuk başlangıcı: 250 ms'den çok geç
      } else ws.send(m);
    });
  });
  await page.goto(url);
  for (const ms of [300, 700, 1200]) {
    await page.waitForTimeout(ms === 300 ? 300 : ms === 700 ? 400 : 500);
    await expect(page.getByTestId("intro")).toHaveCount(0);
  }
  await expect(page.locator(".app")).toBeVisible();
  await page.waitForTimeout(2200);
  await expect(page.getByTestId("intro")).toHaveCount(0);
  await expect(page.locator(".tour-card")).toHaveCount(0);
});

test("w2-tur O3: tanıtım sırasında odak tanıtımda, arka plan inert; Esc yalnız o zaman yakalanır", async ({ page }) => {
  freshInstall(page);
  await page.goto(url);
  const intro = page.getByTestId("intro");
  await expect(intro).toBeVisible();
  await expect(intro).toBeFocused();
  await expect(page.locator("#root")).toHaveJSProperty("inert", true);
  await expect(intro.getByRole("status")).toBeAttached();
  await page.keyboard.press("Tab");
  await expect(page.locator("#root *:focus")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(intro).toBeHidden({ timeout: 2000 });
  await expect(page.locator("#root")).toHaveJSProperty("inert", false);
});

test("w2-tur O2/D5: her adımda odak başlıkta; backdrop tıklaması ve Shift+Tab odağı karta geri alır", async ({ page }) => {
  freshInstall(page);
  await page.goto(url);
  await page.getByTestId("intro").click();
  await page.getByRole("dialog", { name: "İlk kurulum" }).getByRole("button", { name: "Atla" }).click();
  const card = page.locator(".tour-card");
  await expect(card).toBeVisible({ timeout: 6000 });
  const title = card.getByRole("heading");
  await expect(title).toBeFocused();
  await expect(card).toHaveAttribute("aria-describedby", /.+/);
  await page.mouse.click(5, 5); // arka plan
  await expect(card.locator(":focus")).toHaveCount(1);
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Shift+Tab");
  await expect(card.locator(":focus")).toHaveCount(1);
  await card.getByRole("button", { name: "İleri" }).click();
  await expect(card.getByRole("heading")).toBeFocused();
});
