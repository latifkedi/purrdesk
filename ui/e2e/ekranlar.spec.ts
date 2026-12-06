import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const open = (page: Page, port = MOCK_PORT) => page.goto(`/?port=${port}&token=${MOCK_TOKEN}`);
/** Paket D: panel kartları ana ekrandan Paneller sayfasına (#/paneller) taşındı. */
const openPanels = (page: Page) => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/paneller`);
const settle = (page: Page) => page.evaluate(() => document.fonts.ready.then(() => undefined));
const shot = async (page: Page, name: string) => {
  await settle(page);
  await page.waitForTimeout(350); // giriş animasyonları otursun
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

test.use({ viewport: { width: 1440, height: 900 } });

/** Sahte daemon yerine sahne: hello'ya ok, snapshot'a boş veri döner. */
async function fakeEmptyDaemon(page: Page, hello: object = { ok: true, data: { protocol_version: 1, daemon_version: "test" } }) {
  const empty = { projects: [], terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {} };
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const body = req.cmd === "hello" ? hello : { ok: true, data: empty };
      ws.send(JSON.stringify({ v: 1, id: req.id, ...body }));
    });
  });
}

test("1 ana sayfa özet satırı; panel ızgarası Paneller sayfasında (paket D)", async ({ page }) => {
  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Panellerden özet" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Limit durumu paneli" })).toHaveCount(0);
  await shot(page, "1-ana-sayfa");
  await page.getByRole("button", { name: "Paneller", exact: true }).first().click();
  await expect(page.getByRole("heading", { name: "Paneller", level: 1 })).toBeVisible();
  for (const t of ["Ajanlar ve terminaller", "Projeler", "Görev panosu", "Bugün", "Inbox ve notlar", "Otomasyon sağlığı", "Limit durumu"]) {
    await expect(page.getByRole("button", { name: `${t} paneli` })).toBeVisible();
  }
  await expect(page.getByText("Henüz bağlı değil").first()).toBeVisible();
  await shot(page, "1b-paneller");
});

test("2 ajan başlat alanı görünür; şef varsayılan, proje seçilebilir", async ({ page }) => {
  await open(page);
  // P26: ana ekranda tek satır: hedef kutusu + dört düğme; sol çubukta tek "Yeni terminal"
  const box = page.getByRole("region", { name: "Ajan başlat" });
  const target = box.getByRole("combobox", { name: "Başlatma hedefi" });
  await expect(target).toHaveValue("");
  await expect(box.getByRole("button", { name: /Claude/ })).toBeVisible();
  await expect(box.getByRole("button", { name: /Antigravity/ })).toBeVisible();
  await expect(box.getByRole("button", { name: /PowerShell/ })).toBeVisible();
  await expect(page.getByRole("navigation").getByRole("button", { name: "Yeni terminal" })).toBeVisible();
  await target.selectOption({ label: "Masa" });
  await expect(target).not.toHaveValue("");
  await shot(page, "2-ajan-baslat");
});

test("Claude düğmesi terminal.open çağırır ve terminaller sayfasına geçer", async ({ page }) => {
  await open(page);
  const sent: { cmd: string; data: Record<string, unknown> }[] = [];
  page.on("websocket", (ws) => { if (ws.url().endsWith("/ws/control")) ws.on("framesent", (f) => sent.push(JSON.parse(String(f.payload)))); });
  await page.reload();
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await page.getByRole("region", { name: "Ajan başlat" }).getByRole("button", { name: /Claude/ }).click();
  await expect(page.getByRole("region", { name: "Terminal alanı" })).toBeVisible();
  const call = sent.find((m) => m.cmd === "terminal.open");
  expect(call?.data).toEqual({ profile: "claude", project_id: null });
});

test("3 ajanlar ve terminaller sayfası", async ({ page }) => {
  await openPanels(page);
  await page.getByRole("button", { name: "Ajanlar ve terminaller paneli" }).click();
  await expect(page.getByRole("tablist", { name: "Açık terminaller" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Terminal alanı" })).toBeVisible();
  const area = await page.getByRole("region", { name: "Terminal alanı" }).boundingBox();
  expect(area!.width).toBeGreaterThan(900);
  expect(area!.height).toBeGreaterThan(500);
  await shot(page, "3-ajanlar-terminaller");
});

for (const width of [900, 1920]) {
  test(`taşma yok: ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await open(page);
    const gez = ["Ana ekran", "Ajanlar ve terminaller paneli", "Projeler paneli", "Görev panosu paneli", "Limit durumu paneli"];
    for (const ad of gez) {
      if (ad !== "Ana ekran") {
        if (!(await page.getByRole("heading", { name: "Paneller", level: 1 }).isVisible())) await openPanels(page);
        await page.getByRole("button", { name: ad }).first().click();
        await page.waitForTimeout(350);
      }
      const tasma = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(tasma, ad).toBeLessThanOrEqual(0);
      if (ad !== "Ana ekran") await page.getByRole("button", { name: "Geri" }).click();
      await page.waitForTimeout(350);
    }
    await shot(page, `9-tasma-${width}`);
  });
}

test("4 projeler aktif / pasif ve sabitleme", async ({ page }) => {
  await openPanels(page);
  await page.getByRole("button", { name: "Projeler paneli" }).click();
  const liste = page.getByRole("region", { name: "Proje listesi" });
  await expect(liste.getByRole("listitem")).toHaveCount(5);
  await expect(liste.getByRole("button", { name: "Tümünü gör (6)" })).toBeVisible();
  await liste.getByRole("button", { name: /^Masa\b/ }).click();
  await expect(liste.getByRole("button", { name: "Masa projesini aç" })).toBeVisible();
  await expect(liste).not.toContainText("aktif (Pasif)");
  await liste.getByRole("radiogroup", { name: "Masa sabitleme" }).getByRole("radio", { name: "Pasif" }).click();
  await expect(liste).toContainText("aktif (Pasif)");
  await liste.getByRole("radiogroup", { name: "Masa sabitleme" }).getByRole("radio", { name: "Otomatik" }).click();
  await expect(liste).not.toContainText("aktif (Pasif)");
  await expect(liste.getByRole("button", { name: "Masa projesini aç" })).toBeVisible();
  await shot(page, "4-projeler-aktif-pasif");
});

test("5 proje sayfası ve geri dönüş", async ({ page }) => {
  await openPanels(page);
  await page.getByRole("button", { name: "Projeler paneli" }).click();
  await page.getByRole("region", { name: "Proje listesi" }).getByRole("button", { name: /^Masa\b/ }).click();
  await page.getByRole("button", { name: "Masa projesini aç" }).click();
  await expect(page.getByRole("heading", { name: "Masa", level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Bu projede ajan aç" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Git durumu" })).toBeVisible();
  await shot(page, "5-proje-sayfasi");
  await page.getByRole("button", { name: "Geri" }).click();
  await expect(page.getByRole("heading", { name: "Projeler", level: 1 })).toBeVisible();
  await page.getByRole("button", { name: "Geri" }).click();
  await expect(page.getByRole("heading", { name: "Paneller", level: 1 })).toBeVisible();
});

test("6 panel sayfası: klavye ile açılır, bağlı olmayan panel dürüsttür", async ({ page }) => {
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/paneller`);
  const card = page.getByRole("button", { name: "Bugün paneli" });
  await card.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Bugün", level: 1 })).toBeVisible();
  await expect(page.getByText("Henüz bağlı değil")).toBeVisible();
  await shot(page, "6-panel-sayfasi");
  await page.keyboard.press("Alt+ArrowLeft");
  await expect(page.getByRole("heading", { name: "Paneller", level: 1 })).toBeVisible();
});

test("görev panosu ve limit sayfaları gerçek veriyi gösterir", async ({ page }) => {
  await openPanels(page);
  await page.getByRole("button", { name: "Görev panosu paneli" }).click();
  await expect(page.getByRole("heading", { name: "Görev panosu", level: 1 })).toBeVisible();
  await expect(page.getByText("P1 protokol")).toHaveCount(1); // geçiş animasyonu bitince eski sayfa kalkar
  await page.getByRole("button", { name: "Geri" }).click();
  await page.getByRole("button", { name: "Limit durumu paneli" }).click();
  await expect(page.getByText("Beş saatlik", { exact: true })).toBeVisible();
});

test("7 komut paleti açık", async ({ page }) => {
  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await page.keyboard.press("Control+k");
  const input = page.getByRole("combobox", { name: "Komut ara" });
  await expect(input).toBeFocused();
  await input.fill("yönetim");
  await expect(page.getByRole("dialog").getByRole("option").first()).toContainText("Yönetim");
  await shot(page, "7-palet");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Yönetim", level: 1 })).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("Ctrl+1 ilk projeye gider", async ({ page }) => {
  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await page.keyboard.press("Control+1");
  await expect(page.getByRole("heading", { name: "Masa", level: 1 })).toBeVisible();
});

test("boş daemon: ana sayfa bozulmaz", async ({ page }) => {
  await fakeEmptyDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/paneller`);
  await expect(page.getByRole("button", { name: "Projeler paneli" })).toContainText("Proje yok");
  await expect(page.getByText("Veri paneli yok")).toBeVisible();
});

test("8 daemon yoksa 'Daemon çalışmıyor' ekranı", async ({ page }) => {
  await open(page, 1);
  await expect(page.getByRole("heading", { name: "Daemon çalışmıyor" })).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("button", { name: "Tekrar dene" })).toBeVisible();
  await shot(page, "8-daemon-yok");
});

test("sürüm uyuşmazlığı ekranı", async ({ page }) => {
  await fakeEmptyDaemon(page, { ok: false, error: { code: "version_mismatch", message: "daemon protokol 2" } } as object);
  await open(page);
  await expect(page.getByRole("heading", { name: "Sürüm uyuşmuyor" })).toBeVisible();
  await expect(page.getByText("daemon protokol 2")).toBeVisible();
});

test("kimlik reddi: 'Kimlik doğrulanamadı' ekranı yeniden denemede silinmez", async ({ page }) => {
  await fakeEmptyDaemon(page, { ok: false, error: { code: "unauthorized", message: "token yok" } } as object);
  await open(page);
  await expect(page.getByRole("heading", { name: "Kimlik doğrulanamadı" })).toBeVisible();
  await page.waitForTimeout(1500); // en az bir yeniden deneme geçsin
  await expect(page.getByRole("heading", { name: "Kimlik doğrulanamadı" })).toBeVisible();
});

test("bozuk snapshot pencereyi boşaltmaz; bozuk olay görünümü düşürmez", async ({ page }) => {
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const ok = { ok: true, data: req.cmd === "hello" ? { protocol_version: 1, daemon_version: "t" } : { weird: 1 } };
      ws.send(JSON.stringify({ v: 1, id: req.id, ...ok }));
    });
  });
  await open(page);
  await expect(page.getByRole("heading", { name: "Daemon çalışmıyor" })).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("navigation", { name: "Görünümler" })).toBeVisible();
});

/** W2-F: görsel temizlik matrisi: 800/1280/1920 px x açık/koyu; yatay taşma yok + ekran görüntüsü (MASA_SHOTS ile yönlendirilir). */
/** W2-F: taşma ölçümü (pencere + iç öğeler): yatay taşma ve palet düğmesinde satır kırılması sorun listesi olarak döner. */
async function tasmalar(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const sorun: string[] = [];
    const de = document.documentElement;
    if (de.scrollWidth > de.clientWidth) sorun.push(`html ${de.scrollWidth}>${de.clientWidth}`);
    for (const sel of [".view", ".topbar", ".palette-trigger"]) {
      const el = document.querySelector<HTMLElement>(sel);
      if (el && el.scrollWidth > el.clientWidth) sorun.push(`${sel} scrollWidth ${el.scrollWidth}>${el.clientWidth}`);
    }
    const tr = document.querySelector<HTMLElement>(".palette-trigger");
    if (tr) {
      const kutu = tr.getBoundingClientRect();
      for (const c of Array.from(tr.querySelectorAll<HTMLElement>(".row"))) {
        const r = c.getBoundingClientRect();
        if (r.height > 26 || r.top < kutu.top - 0.5 || r.bottom > kutu.bottom + 0.5) sorun.push(`palette-trigger metni kırıldı/taştı (h=${Math.round(r.height)}, düğme h=${Math.round(kutu.height)})`);
      }
    }
    return sorun;
  });
}
const MATRIS_SAYFALAR: [string, string][] = [
  ["ana", "#/"],
  ["paneller", "#/paneller"],
  ["limit", "#/panel/limit"],
  ["ayarlar", "#/ayarlar"],
  ["terminaller", "#/terminaller"],
];
for (const width of [800, 1280, 1920]) {
  for (const tema of ["koyu", "acik"] as const) {
    test(`W2-F matris: ${width} px ${tema}`, async ({ page }) => {
      await page.addInitScript((t) => { try { localStorage.setItem("masa.theme", t === "acik" ? "light" : "dark"); } catch { /* yok */ } }, tema);
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
      await page.getByRole("button", { name: "Paneller", exact: true }).first().click();
      await page.getByRole("button", { name: "Projeler paneli" }).click();
      await page.getByRole("region", { name: "Proje listesi" }).getByRole("button", { name: /^Masa\b/ }).click();
      await page.getByRole("button", { name: "Masa projesini aç" }).click();
      await expect(page.getByRole("heading", { name: "Masa", level: 1 })).toBeVisible();
      await page.waitForTimeout(250);
      expect(await tasmalar(page), `proje ${width}`).toEqual([]);
      await shot(page, `w2f-proje-${width}-${tema}`);
      await page.getByRole("tab", { name: "Geçmiş" }).click();
      await page.waitForTimeout(250);
      expect(await tasmalar(page), `gecmis ${width}`).toEqual([]);
      await shot(page, `w2f-gecmis-${width}-${tema}`);
      for (const [ad, hash] of MATRIS_SAYFALAR) {
        await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);
        await expect(page.getByRole("banner")).toBeVisible();
        await page.waitForTimeout(250);
        expect(await tasmalar(page), `${ad} ${width}`).toEqual([]);
        await shot(page, `w2f-${ad}-${width}-${tema}`);
      }
    });
  }
}

/** W2-F (rebase sonrası): ilk açılış animasyonu ve rehber turu kartı görünür alanın dışına taşmaz. */
for (const width of [800, 1280, 1920]) {
  for (const tema of ["koyu", "acik"] as const) {
    test.describe(`W2-F tur/tanıtım: ${width} px ${tema}`, () => {
      test.use({ storageState: { cookies: [], origins: [] } });
      test("intro + tur kartı sığar", async ({ page }) => {
        await page.addInitScript((t) => { try { localStorage.setItem("masa.theme", t === "acik" ? "light" : "dark"); } catch { /* yok */ } }, tema);
        await page.setViewportSize({ width, height: 900 });
        void page.routeWebSocket(/\/ws\/control$/, (ws) => {
          const server = ws.connectToServer();
          ws.onMessage((m) => server.send(m));
          server.onMessage((m) => {
            const msg = JSON.parse(String(m));
            if (msg?.data?.settings) {
              for (const k of ["ilk_acilis_goruldu", "tur_goruldu", "setup_dismissed"]) delete msg.data.settings[k];
              msg.data.settings.tanisma_durum = "reddedildi"; // v0.4 P5: Tanışma kendiliğinden açılıp tur ekran görüntüsünü örtmesin
              ws.send(JSON.stringify(msg));
            } else ws.send(m);
          });
        });
        await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}`);
        const sigar = (sel: string) => page.evaluate((q) => {
          const el = document.querySelector<HTMLElement>(q); if (!el) return [`${q} yok`];
          const r = el.getBoundingClientRect(); const sorun: string[] = [];
          if (r.left < -0.5 || r.top < -0.5 || r.right > innerWidth + 0.5 || r.bottom > innerHeight + 0.5) sorun.push(`${q} görünür alan dışı ${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.right)},${Math.round(r.bottom)}`);
          if (el.scrollWidth > el.clientWidth + 1) sorun.push(`${q} iç taşma ${el.scrollWidth}>${el.clientWidth}`);
          return sorun;
        }, sel);
        await expect(page.getByTestId("intro")).toBeVisible({ timeout: 15_000 }); // yük altında snapshot geç gelir; koşula bağlı bekleme
        expect(await sigar('[data-testid="intro"]'), `intro ${width}`).toEqual([]);
        await shot(page, `w2f-intro-${width}-${tema}`);
        const sihirbaz = page.getByRole("dialog", { name: "İlk kurulum" });
        await expect(sihirbaz).toBeVisible({ timeout: 8000 });
        await sihirbaz.getByRole("button", { name: "Atla" }).click();
        const card = page.locator(".tour-card");
        await expect(card).toBeVisible({ timeout: 8000 });
        await page.waitForTimeout(500);
        expect(await sigar(".tour-card"), `tur ${width}`).toEqual([]);
        await shot(page, `w2f-tur-${width}-${tema}`);
      });
    });
  }
}
