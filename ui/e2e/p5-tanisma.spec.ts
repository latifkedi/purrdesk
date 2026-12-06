// v0.4 P5: ilk açılış → reddet → uyarı → kapat → Ayarlar'dan geri aç → sürdür. Sahte daemon + tanisma.* istemci tarafı yanıtları.
// NOT: bu dosya tek başına koşulur (denetçi); geliştirme sırasında koşturulmadı.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

test.use({ storageState: { cookies: [], origins: [] }, viewport: { width: 1280, height: 800 } });

const url = `/?port=${MOCK_PORT}&token=${MOCK_TOKEN}`;
type Sent = { cmd: string; data: Record<string, unknown> };

/** Tanışma durumu bellekte tutulur; `fresh`: ilk kurulum bayrakları silinir, `upgrade`: v0.3'ten yükseltme (davet görülmedi). */
function tanismaDaemon(page: Page, mode: "fresh" | "upgrade") {
  const sent: Sent[] = [];
  const state: Record<string, unknown> = {
    status: "baslamadi", lang: "tr", mode: "hizli", current_index: 0, answers: {}, skipped: [],
    total_count: 2, quick_count: 2, vault_ready: true, profile_rel_path: "00-ozet/Beni tanı.md", private_rel_path: "ozel/tanisma-cevaplari.md",
  };
  const get = () => ({
    state,
    categories: [{ id: "k1", title: "Genel", description: "Genel" }],
    questions: [
      { id: "q1", kategori: "k1", tip: "text", hizli: true, soru: "Soru bir?" },
      { id: "q2", kategori: "k1", tip: "text", hizli: true, soru: "Soru iki?" },
    ],
    profile_preview: "# önizleme",
  });
  void page.routeWebSocket(/\/ws\/control$/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => {
      const msg = JSON.parse(String(m)) as Sent & { id: string };
      sent.push(msg);
      if (msg.cmd === "tanisma.get") { ws.send(JSON.stringify({ v: 1, id: msg.id, ok: true, data: get() })); return; }
      if (msg.cmd === "tanisma.save_draft") {
        Object.assign(state, msg.data, { status: "devam_ediyor" });
        ws.send(JSON.stringify({ v: 1, id: msg.id, ok: true, data: { state, profile_preview: "# önizleme" } })); return;
      }
      if (msg.cmd === "tanisma.dismiss") {
        state.status = "reddedildi";
        ws.send(JSON.stringify({ v: 1, id: msg.id, ok: true, data: { state } })); return;
      }
      server.send(m);
    });
    server.onMessage((m) => {
      const msg = JSON.parse(String(m));
      if (msg?.data?.settings) {
        const st = msg.data.settings;
        if (mode === "fresh") for (const k of ["ilk_acilis_goruldu", "tur_goruldu", "setup_dismissed"]) delete st[k];
        else { st.ilk_acilis_goruldu = true; st.tur_goruldu = true; st.setup_dismissed = true; }
        delete st.tanisma_durum; delete st.tanisma_davet_goruldu;
        ws.send(JSON.stringify(msg));
      } else ws.send(m);
    });
  });
  return { sent, state };
}

test("p5: sıfır kurulum → Kurulum → Tanışma kendiliğinden açılır → Esc → uyarı → 'Devam Et (Kapat)' kalıcı reddeder → tekrar zorlanmaz", async ({ page }) => {
  const { sent } = tanismaDaemon(page, "fresh");
  await page.goto(url);
  await page.getByTestId("intro").click(); // tanıtımı geç
  const setup = page.getByRole("dialog", { name: "İlk kurulum" });
  await expect(setup).toBeVisible();
  await expect(page.getByTestId("tanisma-sihirbazi")).toHaveCount(0); // Kurulum açıkken Tanışma çıkmaz
  await setup.getByRole("button", { name: "Atla" }).click();

  const wizard = page.getByRole("dialog", { name: "Tanışma Sihirbazı" });
  await expect(wizard).toBeVisible({ timeout: 8000 });
  await expect(page.locator(".tour-card")).toHaveCount(0); // Tur, Tanışma bitmeden başlamaz

  await page.keyboard.press("Escape"); // klavye: aynı uyarı akışı
  const warn = page.getByRole("dialog", { name: "Tanışma olmadan devam edilsin mi?" });
  await expect(warn).toBeVisible();
  await expect(warn.getByRole("button", { name: "Sihirbaza Dön" })).toBeFocused(); // baskı yok: odak güvenli seçenekte
  await warn.getByRole("button", { name: "Sihirbaza Dön" }).click();
  await expect(warn).toBeHidden();
  await expect(wizard).toBeVisible();

  await page.keyboard.press("Escape");
  await warn.getByRole("button", { name: "Devam Et (Kapat)" }).click();
  await expect(wizard).toBeHidden();
  await expect.poll(() => sent.some((m) => m.cmd === "tanisma.dismiss")).toBe(true);
  await expect.poll(() => sent.some((m) => m.cmd === "settings.set" && m.data.key === "tanisma_durum" && m.data.value === "reddedildi")).toBe(true);

  // Karar kalıcı: yenileyince (yerel yedek) tekrar zorla açılmaz
  await page.reload();
  await page.waitForTimeout(3500);
  await expect(page.getByRole("dialog", { name: "Tanışma Sihirbazı" })).toHaveCount(0);
});

test("p5: Ayarlar > Genel'den geri aç: baştan başla, cevapla, ara ver, kaldığın yerden sürdür", async ({ page }) => {
  const { sent, state } = tanismaDaemon(page, "upgrade");
  await page.addInitScript(() => { try { localStorage.setItem("masa.tanisma_durum", "reddedildi"); } catch { /* yok */ } });
  await page.goto(`${url}#/ayarlar/genel`);
  const row = page.getByTestId("ayarlar-tanisma");
  await expect(row).toBeVisible();
  await expect(row.getByTestId("ayarlar-tanisma-durum")).toContainText("Şimdi değil");

  await row.getByRole("button", { name: "Baştan başla" }).click();
  const wizard = page.getByRole("dialog", { name: "Tanışma Sihirbazı" });
  await expect(wizard.getByText("Soru bir?")).toBeVisible();
  await expect.poll(() => sent.some((m) => m.cmd === "tanisma.save_draft" && JSON.stringify(m.data.answers) === "{}")).toBe(true);
  await wizard.getByRole("textbox", { name: "Soru bir?" }).fill("Merhaba");
  await wizard.getByRole("button", { name: "İleri" }).click();
  await expect(wizard.getByText("Soru iki?")).toBeVisible();
  await wizard.getByRole("button", { name: "Ara ver" }).click(); // Ayarlar'dan açılan pencerede uyarı çıkmaz
  await expect(wizard).toBeHidden();
  expect((state.answers as Record<string, string>).q1).toBe("Merhaba");

  await row.getByRole("button", { name: "Kaldığın yerden sürdür" }).click();
  await expect(wizard.getByText("Soru iki?")).toBeVisible(); // kaldığı soruda
  await page.keyboard.press("Escape"); // elle açılıp yarım bırakılan: uyarı yok, doğrudan kapanır
  await expect(wizard).toBeHidden();
  await expect(page.getByRole("dialog", { name: "Tanışma olmadan devam edilsin mi?" })).toHaveCount(0);

  await row.getByRole("button", { name: "Cevapları gözden geçir" }).click();
  await expect(wizard.getByTestId("tanisma-ozet")).toBeVisible();
});

test("p5: v0.3'ten yükseltme: bir kez nazik davet (modal değil); 'Şimdi değil' kalıcı susturur", async ({ page }) => {
  const { sent } = tanismaDaemon(page, "upgrade");
  await page.goto(url);
  const davet = page.getByTestId("tanisma-davet");
  await expect(davet).toBeVisible({ timeout: 8000 });
  await expect(page.getByRole("dialog", { name: "Tanışma Sihirbazı" })).toHaveCount(0); // zorlama yok
  await davet.getByRole("button", { name: "Şimdi değil" }).click();
  await expect(davet).toBeHidden();
  await expect.poll(() => sent.some((m) => m.cmd === "settings.set" && m.data.key === "tanisma_davet_goruldu")).toBe(true);
  await page.reload();
  await page.waitForTimeout(3000);
  await expect(page.getByTestId("tanisma-davet")).toHaveCount(0);
});
