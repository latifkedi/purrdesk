// K4: ilk açılış kurulum ekranı — sahte daemon (setup.* fixture yanıtı: Claude eski, agy yok). Gerçek kurulum yapılmaz.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

test.use({ viewport: { width: 1440, height: 900 } });

/** Sahte daemon snapshot'ında `setup_dismissed` var (öbür e2e'ler kurulum penceresiyle örtülmesin): burada silinir,
 * böylece ilk açılış davranışı sınanır. Sayfanın gönderdiği komutlar da kaydedilir. */
const sentCmds = (page: Page) => {
  const sent: { cmd: string; data: Record<string, unknown> }[] = [];
  void page.routeWebSocket(/\/ws\/control$/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => { sent.push(JSON.parse(String(m))); server.send(m); });
    server.onMessage((m) => {
      const msg = JSON.parse(String(m));
      if (msg?.data?.settings && "setup_dismissed" in msg.data.settings) {
        delete msg.data.settings.setup_dismissed;
        ws.send(JSON.stringify(msg));
      } else ws.send(m);
    });
  });
  return sent;
};

test("k4: eksik araç varsa ilk açılışta çıkar, onayla kurulur, Atla kalıcı kapatır", async ({ page }) => {
  const sent = sentCmds(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}`);
  const dialog = page.getByRole("dialog", { name: "İlk kurulum" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("Sen onaylamadan hiçbir şey indirilmez");
  await expect(dialog.getByTestId("kurulum-claude")).toContainText("güncellenecek");
  await expect(dialog.getByTestId("kurulum-agy")).toContainText("Yok");
  const agy = dialog.getByRole("checkbox", { name: "Antigravity (agy) kur" });
  await expect(agy).toBeChecked();
  expect(sent.some((m) => m.cmd === "setup.install")).toBe(false); // onaydan önce hiçbir şey kurulmaz

  await dialog.getByRole("checkbox", { name: "Claude Code kur" }).uncheck();
  await dialog.getByRole("button", { name: /^(Kur|Tekrar dene)$/ }).click();
  await expect.poll(() => sent.filter((m) => m.cmd === "setup.install").map((m) => m.data.target)).toEqual(["agy"]);

  await dialog.getByRole("button", { name: "Atla" }).click();
  await expect(dialog).toBeHidden();
  await expect.poll(() => sent.some((m) => m.cmd === "settings.set" && m.data.key === "setup_dismissed")).toBe(true);
});

test("k4: Ayarlar'dan tekrar açılır", async ({ page }) => {
  sentCmds(page); // ilk açılış penceresi çıksın
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/ayarlar/gelismis`);
  const dialog = page.getByRole("dialog", { name: "İlk kurulum" });
  await dialog.getByRole("button", { name: "Atla" }).click();
  await expect(dialog).toBeHidden();
  await page.getByRole("button", { name: "Kurulumu aç" }).click();
  await expect(dialog).toBeVisible();
});
