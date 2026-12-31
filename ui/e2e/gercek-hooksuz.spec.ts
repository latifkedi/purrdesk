// Claude Code hook'u kurulmamış bilgisayarda sohbet görünümü, gerçek daemon ve gerçek profille. 31.12.2026: terminalde
// Claude ile konuşurken sohbet görünümüne geçince ekran boş kalıyor, yazı yazılamıyordu (öteki senaryolarda hook hep vardı).
import { expect, test } from "@playwright/test";
import { skipFirstSetup } from "./daemonRun";
import { ask, box, chat, focusTerm, GercekOrtam, report, screenText, setSetting } from "./gercekOrtam";

const env = new GercekOrtam(true);
const open = env.open.bind(env);

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial" });
test.beforeAll(() => env.setup());
test.afterAll(() => env.dispose());
test.beforeEach(({ page }) => skipFirstSetup(page));
test.afterEach(async ({ page }, info) => { if (info.status !== info.expectedStatus) await report(page); });

test("açılış sorusu sohbetten yanıtlanır; oturum tanınmadan da yazılır, yanıt görünür", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/proje/alfa");
  await expect(page.locator('.side[data-conn="online"]')).toBeVisible({ timeout: 30_000 });
  await setSetting(page, "setup_dismissed", true);
  await setSetting(page, "experimental_chat_view", true);
  await page.getByRole("button", { name: "main için terminal aç" }).click({ timeout: 30_000 });
  await page.getByRole("group", { name: "main içinde açılacak araç" }).getByRole("button", { name: /Claude/ }).first().click();
  await page.evaluate(() => { location.hash = "#/terminaller"; });
  await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("Trust this folder?");
  await page.keyboard.press("Control+Shift+M");
  await expect(chat(page)).toBeVisible({ timeout: 10_000 });
  await expect(box(page)).toBeEnabled({ timeout: 20_000 });
  await ask(page, "erken istem");
  await expect(chat(page).getByText(/önce onu yanıtla/)).toBeVisible();
  await chat(page).getByRole("list", { name: "Terminaldeki seçenekler" }).getByRole("button", { name: /Yes, I trust this folder/ }).click();
  await expect(chat(page).getByText(/Trust this folder/)).toHaveCount(0, { timeout: 20_000 });
  await box(page).press("Enter");
  await expect(chat(page).getByText("Yanıt: erken istem")).toBeVisible({ timeout: 30_000 });
});

test("terminalde konuşurken sohbet görünümüne geçince konuşma durur, oradan sürer", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit erken istem");
  await focusTerm(page);
  await page.keyboard.type("terminalden soru\r");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit terminalden soru");
  await page.keyboard.press("Control+Shift+M");
  await expect(chat(page).getByText("Yanıt: terminalden soru")).toBeVisible({ timeout: 10_000 });
  await expect(chat(page).getByText("Yanıt: erken istem")).toBeVisible();
  await ask(page, "sohbetten soru");
  await expect(chat(page).getByText("Yanıt: sohbetten soru")).toBeVisible({ timeout: 20_000 });
});

test("izin sorusu, sıraya yazma ve durdurma hook olmadan da çalışır", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit sohbetten soru");
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "izin iste");
  const card = chat(page).getByRole("group", { name: "İzin isteği" });
  await expect(card.getByRole("button", { name: /Yes$/ })).toBeEnabled({ timeout: 30_000 });
  await ask(page, "sıradaki istem");
  await expect(chat(page).getByText("Yanıt: sıradaki istem")).toHaveCount(0);
  await card.getByRole("button", { name: /Yes$/ }).click();
  await expect(chat(page).getByText("Yanıt: izin iste")).toBeVisible({ timeout: 30_000 });
  await expect(chat(page).getByText("Yanıt: sıradaki istem")).toBeVisible({ timeout: 30_000 });
  await expect(chat(page).getByRole("button", { name: "Durdur" })).toHaveCount(0, { timeout: 20_000 });  // yoksa sıraya girer
  await ask(page, "uzun iş");
  await chat(page).getByRole("button", { name: "Durdur" }).click({ timeout: 20_000 });
  await expect(chat(page).getByText("Tur durduruldu", { exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(chat(page).getByRole("button", { name: "Durdur" })).toHaveCount(0, { timeout: 20_000 });
});

test("sohbette gösterilemeyen pencere belli olur; o sırada yazılan istem kaybolmaz, pencere kapanınca gider", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Interrupted");
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "/model");
  await expect(chat(page).getByText(/açık bir sorusu ya da penceresi var/)).toBeVisible({ timeout: 20_000 });
  await ask(page, "pencereden sonra");
  await expect(chat(page).getByText(/önce onu yanıtla ya da kapat/)).toBeVisible();
  await expect(box(page)).toHaveValue("pencereden sonra");
  await page.keyboard.press("Control+Shift+M");
  await focusTerm(page);
  await page.keyboard.press("Escape");
  await expect.poll(() => screenText(page), { timeout: 20_000 }).toContain("Kept model");
  await page.keyboard.press("Control+Shift+M");
  await box(page).press("Enter");
  await expect(chat(page).getByText("Yanıt: pencereden sonra")).toBeVisible({ timeout: 30_000 });
});

test("/clear, /exit ve yeniden sürdürme: istem kabuğa düşmez, konuşma geri gelir", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit pencereden sonra");
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "/clear");
  await expect(chat(page).getByText("Yanıt: sıradaki istem")).toHaveCount(0, { timeout: 30_000 });
  await ask(page, "temizlikten sonra");
  await expect(chat(page).getByText("Yanıt: temizlikten sonra")).toBeVisible({ timeout: 30_000 });
  await page.keyboard.press("Control+Shift+M");
  await focusTerm(page);
  await page.keyboard.type("/exit\r");
  await page.keyboard.press("Control+Shift+M");
  await expect(box(page)).toBeDisabled({ timeout: 30_000 });
  await chat(page).getByRole("button", { name: "Oturumu sürdür" }).click();
  await expect(box(page)).toBeEnabled({ timeout: 40_000 });
  await expect.poll(async () => { await page.keyboard.press("Control+Shift+M"); const s = await screenText(page); await page.keyboard.press("Control+Shift+M"); return s; }, { timeout: 30_000 }).toContain("HAZIR resume");
  await ask(page, "sürdürdükten sonra");
  await expect(chat(page).getByText("Yanıt: sürdürdükten sonra")).toBeVisible({ timeout: 40_000 });
  await expect(chat(page).getByText("Yanıt: temizlikten sonra")).toBeVisible();
});

test("mühürle ve kapat hook olmadan da biter", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit sürdürdükten sonra");
  await page.getByRole("button", { name: "Mühürle ve kapat" }).click();
  await expect(page.getByText("Mühürlendi ve kapatıldı")).toBeVisible({ timeout: 60_000 });
});
