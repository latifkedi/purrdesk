// Claude Code hook'u kurulmamış bilgisayarda sohbet görünümü, gerçek daemon ve gerçek profille. 31.12.2026: terminalde
// Claude ile konuşurken sohbet görünümüne geçince ekran boş kalıyor, yazı yazılamıyordu (öteki senaryolarda hook hep vardı).
import { expect, test, type Page } from "@playwright/test";
import { skipFirstSetup } from "./daemonRun";
import { ask, box, chat, GercekOrtam, report, screenText, setSetting } from "./gercekOrtam";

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


const ring = (page: Page, port: number, token: string) => page.evaluate(async ([p, tk]) => {
  const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
  const ws = new WebSocket(`ws://127.0.0.1:${p}/ws/term/${id}`); ws.binaryType = "arraybuffer";
  const parts: string[] = [];
  ws.onopen = () => ws.send(JSON.stringify({ type: "attach", token: tk, cols: 120, rows: 30 }));
  ws.onmessage = (e) => parts.push(typeof e.data === "string" ? e.data : new TextDecoder().decode(e.data));
  await new Promise((r) => setTimeout(r, 2500)); ws.close();
  return parts.map((x) => JSON.stringify(x.slice(-1800)));
}, [port, token] as const);

test("döngü", async ({ browser }) => {
  test.setTimeout(1_500_000);
  let bad = 0;
  for (let i = 0; i < 40 && bad < 3; i++) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    let page = await ctx.newPage();
    await skipFirstSetup(page);
    try {
      await open(page, "#/terminaller");
      await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit");
      await page.keyboard.press("Control+Shift+M");
      if (i % 2 === 0) {
        await ask(page, `izin iste ${i}`);
        const card = chat(page).getByRole("group", { name: "İzin isteği" });
        await expect(card.getByRole("button", { name: /Yes$/ })).toBeEnabled({ timeout: 30_000 });
        await ask(page, `sıradaki istem ${i}`);
        await card.getByRole("button", { name: /Yes$/ }).click();
        await expect(chat(page).getByText(`Yanıt: sıradaki istem ${i}`)).toBeVisible({ timeout: 30_000 });
      }
      const n = await chat(page).getByText("Tur durduruldu").count();
      await ask(page, `uzun iş ${i}`);
      await chat(page).getByRole("button", { name: "Durdur" }).click({ timeout: 20_000 });
      await expect(chat(page).getByText("Tur durduruldu")).toHaveCount(n + 1, { timeout: 20_000 });
      await expect(chat(page).getByRole("button", { name: "Durdur" })).toHaveCount(0, { timeout: 20_000 });
      const before = await screenText(page);
      await page.close();
      page = await ctx.newPage(); await skipFirstSetup(page);
      await open(page, "#/terminaller");
      const want = new RegExp(`uzun iş ${i}\\s+Interrupted`);
      const ok = await expect.poll(() => screenText(page), { timeout: 10_000 }).toMatch(want).then(() => true, () => false);
      console.log(`TUR ${i} ${ok ? "tamam" : "EKSIK"} once=${want.test(before)}`);
      if (!ok) {
        bad++;
        console.log("ONCE", JSON.stringify(before.slice(-400)));
        console.log("SONRA", JSON.stringify((await screenText(page)).slice(-400)));
        for (const r of await ring(page, env.info.port, env.info.token)) console.log("HALKA", r);
        console.log("SONRA2", JSON.stringify((await screenText(page)).slice(-400)));
        await ask(page, "x").catch(() => undefined);
      }
    } catch (e) { bad++; console.log(`TUR ${i} HATA`, String(e).slice(0, 700)); await report(page); }
    await ctx.close();
  }
});
