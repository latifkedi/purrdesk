// Gerçek masa.toml profilleri (pwsh -NoExit içinde `claude`), gerçek hook köprüsü ve gerçek daemon; yalnız `claude` komutu
// benzetimdir (gercekci_claude.py). Kabukta kalan terminal, güven sorusu, /clear, /compact, Esc ve /exit burada sınanır.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { skipFirstSetup } from "./daemonRun";
import { ask, box, chat, focusTerm, GercekOrtam, report, screenText, setSetting } from "./gercekOrtam";

const env = new GercekOrtam();
const open = env.open.bind(env);
let session = "";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial" });
test.beforeAll(() => env.setup());
test.afterAll(() => env.dispose());
test.beforeEach(({ page }) => skipFirstSetup(page));
test.afterEach(async ({ page }, info) => { if (info.status !== info.expectedStatus) await report(page); });

test("güven sorusundan sonra oturum hazır olur; sohbetten istem, araç ve yanıt görünür", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/ayarlar/genel");
  await expect(page.locator('.side[data-conn="online"]')).toBeVisible({ timeout: 30_000 });
  // Araç sürümü sorgusu (15 sn kadar) sürerken ayar kaydedilir ve proje sayfası dolar; eskiden hepsi onu bekliyordu.
  await setSetting(page, "setup_dismissed", true); // geç gelen kurulum penceresi klavye adımlarını yutmasın
  const sw = page.getByRole("switch", { name: /Sohbet görünümü/ });
  await sw.click();
  await expect(sw).toBeChecked();
  await page.evaluate(() => { location.hash = "#/proje/alfa"; });
  await expect(page.getByRole("button", { name: "main için terminal aç" })).toBeVisible({ timeout: 12_000 });
  await page.getByRole("button", { name: "main için terminal aç" }).click({ timeout: 30_000 });
  await page.getByRole("group", { name: "main içinde açılacak araç" }).getByRole("button", { name: /Claude/ }).first().click();
  await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("Do you trust");
  await page.evaluate(() => { location.hash = "#/terminaller"; });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Do you trust");
  await focusTerm(page);
  await page.keyboard.press("Enter");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR startup");
  await expect(page.getByText("Sıra sende").first()).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".pane-chat-toggle").first()).toBeVisible({ timeout: 20_000 });
  await page.keyboard.press("Control+Shift+M");
  await expect(chat(page)).toBeVisible({ timeout: 10_000 });
  // Tek bölmede sohbet alanın kenarına kadar uzanır; kapsayıcısı köşelerini kırpmaz.
  expect(await chat(page).evaluate((el) => {
    const r = el.getBoundingClientRect();
    return [[r.left + 3, r.top + 3], [r.right - 3, r.bottom - 3]].every(([x, y]) => el.contains(document.elementFromPoint(x, y)));
  })).toBe(true);
  await ask(page, "araç kullan\nikinci satır");
  await expect(chat(page).getByText("Yanıt: araç kullan")).toBeVisible({ timeout: 30_000 });
});

test("sohbette Durdur turu keser, sonraki istem gider", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR startup");
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "uzun iş");
  await chat(page).getByRole("button", { name: "Durdur" }).click({ timeout: 20_000 });
  await expect(chat(page).getByText("Tur durduruldu")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Sıra sende").first()).toBeVisible({ timeout: 40_000 });
  await ask(page, "kesilmeden sonra");
  await expect(chat(page).getByText("Yanıt: kesilmeden sonra")).toBeVisible({ timeout: 30_000 });
});

test("/compact ve /clear sonrası sohbet görünümü yeni oturumla sürer", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("kesilmeden sonra");
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "/compact");
  await expect(page.getByText("Sıra sende").first()).toBeVisible({ timeout: 40_000 });
  await ask(page, "sıkıştırmadan sonra");
  await expect(chat(page).getByText("Yanıt: sıkıştırmadan sonra")).toBeVisible({ timeout: 30_000 });
  await ask(page, "/clear");
  await expect(chat(page).getByText("Yanıt: sıkıştırmadan sonra")).toHaveCount(0, { timeout: 30_000 });
  await ask(page, "temizlikten sonra");
  await expect(chat(page).getByText("Yanıt: temizlikten sonra")).toBeVisible({ timeout: 40_000 });
  await expect(chat(page).getByText("<command-name>")).toHaveCount(0);
  await expect(page.locator(".term-status")).toContainText("Sıra sende", { timeout: 15_000 }); // biten eski oturum değil
});

test("/exit kabuğa döner; sohbetten aynı terminalde sürdürülür", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR clear");
  session = /HAZIR clear ([0-9a-f-]{36})/.exec(await screenText(page))![1];
  await focusTerm(page);
  await page.keyboard.type("/exit\r");
  await page.keyboard.press("Control+Shift+M");
  await expect(chat(page).getByText(/Oturum bitti; terminal kabuğa dönmüş olabilir/)).toBeVisible({ timeout: 30_000 });
  await chat(page).getByRole("button", { name: "Oturumu sürdür" }).click();
  await expect(box(page)).toBeEnabled({ timeout: 40_000 });
  await ask(page, "sürdürdükten sonra");
  await expect(chat(page).getByText("Yanıt: sürdürdükten sonra")).toBeVisible({ timeout: 40_000 });
  await expect(chat(page).getByText("Yanıt: temizlikten sonra")).toBeVisible();
  await page.keyboard.press("Control+Shift+M");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`HAZIR resume ${session}`);
});

test("izin sorusu sohbette belli olur; o sırada yazılan istem sıraya girer, onaydan sonra gider", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`HAZIR resume ${session}`);
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "izin iste");
  await expect(chat(page).getByRole("button", { name: "Sıraya ekle" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("İzin bekliyor").first()).toBeVisible({ timeout: 20_000 });
  await ask(page, "onaydan sonraki");
  await page.waitForTimeout(1500);
  await page.keyboard.press("Control+Shift+M");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Do you want to proceed?");
  expect(await screenText(page)).not.toContain("onaydan sonraki");
  await focusTerm(page);
  await page.keyboard.type("1");
  await page.keyboard.press("Control+Shift+M");
  await expect(chat(page).getByText("Yanıt: izin iste")).toBeVisible({ timeout: 30_000 });
  await expect(chat(page).getByText("Yanıt: onaydan sonraki")).toBeVisible({ timeout: 40_000 });
  await expect(page.getByText("İzin bekliyor")).toHaveCount(0);
});

test("alt ajan çalışırken sayısı görünür, bitince kalkar", async ({ page }) => {
  test.setTimeout(120_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("onaydan sonraki");
  await focusTerm(page);
  await page.keyboard.type("alt ajan aç\r");
  await page.evaluate(() => { location.hash = "#/"; });
  await expect(page.getByText(/\+1 alt ajan/).first()).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText(/\+1 alt ajan/)).toHaveCount(0, { timeout: 30_000 });
  await page.evaluate(() => { location.hash = "#/terminaller"; });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit alt ajan aç");
});

test("izin sorusu sohbette yanıtlanır: seçenekler terminaldekiyle aynı, onay ve ret doğru seçeneğe gider", async ({ page }) => {
  test.setTimeout(180_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit alt ajan aç");
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "izin sohbetten");
  const card = chat(page).getByRole("group", { name: "İzin isteği" });
  const options = card.getByRole("list", { name: "Terminaldeki seçenekler" }).getByRole("button");
  await expect(options).toHaveCount(3, { timeout: 30_000 });
  await expect(options.nth(1)).toHaveText(/Yes, and don't ask again for git push commands$/);
  await expect(card).toContainText("git push");
  await card.getByRole("button", { name: /Yes, and don't ask again/ }).click();  // işaret bir aşağı iner, sonra Enter
  await expect(chat(page).getByText("Yanıt: izin sohbetten")).toBeVisible({ timeout: 30_000 });
  await expect(card).toHaveCount(0, { timeout: 20_000 });
  await ask(page, "izin reddet");
  await expect(options).toHaveCount(3, { timeout: 30_000 });
  await card.getByRole("button", { name: /No, and tell Claude/ }).click();
  await expect(chat(page).getByText("izin verilmedi").first()).toBeVisible({ timeout: 30_000 });
  await expect(chat(page).getByText("Yanıt: izin reddet")).toHaveCount(0);
  await expect(page.getByText("Sıra sende").first()).toBeVisible({ timeout: 40_000 });
  await ask(page, "retten sonra");
  await expect(chat(page).getByText("Yanıt: retten sonra")).toBeVisible({ timeout: 40_000 });
});

test("art arda izin sorularında çift tıklama ikinci soruyu onaylamaz; dar pencerede bölünen seçenek de okunur", async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 620, height: 800 });
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit retten sonra");
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "izin art arda");
  const card = chat(page).getByRole("group", { name: "İzin isteği" });
  const yes = card.getByRole("button", { name: /1\s*Yes$/ });
  await expect(yes).toBeEnabled({ timeout: 30_000 });
  await expect(card).toContainText("git push");
  await expect(card.getByRole("button", { name: /Yes, and don't ask again for git push commands/ })).toBeVisible();
  await yes.dblclick();
  await yes.click({ force: true, timeout: 500 }).catch(() => undefined);  // ajan ilk yanıtı işlerken üçüncü basış
  await expect(card).toContainText("rm -rf build", { timeout: 20_000 });
  await page.waitForTimeout(3_000);
  await expect(card).toContainText("rm -rf build");                          // kendiliğinden onaylanmadı
  await expect(chat(page).getByText("Yanıt: izin art arda")).toHaveCount(0);
  await card.getByRole("button", { name: /No, and tell Claude/ }).click();
  await expect(chat(page).getByText("izin verilmedi").last()).toBeVisible({ timeout: 30_000 });
  await expect(chat(page).getByText("Yanıt: izin art arda")).toHaveCount(0);
});

test("şablonun çok satırlı ilk istemi olduğu gibi ulaşır; daemon yeniden başlayınca iki oturum da geri gelir", async ({ page }) => {
  test.setTimeout(240_000);
  await open(page, "#/terminaller");
  await expect(page.locator('.side[data-conn="online"]')).toBeVisible({ timeout: 30_000 });
  await page.evaluate(async () => {
    const path = "/src/app/connection.ts";
    const { client } = await import(/* @vite-ignore */ path);
    const saved = await client.request("template.save", { label: "Sınama şablonu", profile: "claude-ilk", where: "project", prompt: "ilk satır $HOME 'tek' çğış\nikinci; satır -- son" });
    const id = (saved.items ?? []).find((x: { label: string }) => x.label === "Sınama şablonu")?.id ?? saved.id;
    await client.request("template.launch", { template_id: id, project_id: "alfa" });
  });
  await expect(page.locator('.tabs [role="tab"]')).toHaveCount(2, { timeout: 30_000 });
  await page.locator('.tabs [role="tab"]').last().click();
  await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("Yanit ilk satır $HOME 'tek' çğış");
  expect(await screenText(page)).toContain("ikinci; satır -- son");
  const second = /HAZIR startup ([0-9a-f-]{36})/.exec(await screenText(page))![1];
  env.kill();
  await env.start();
  await open(page, "#/terminaller");
  await page.getByRole("button", { name: /geri yükle/ }).first().click({ timeout: 30_000 });
  await expect.poll(async () => {
    const seen: string[] = [];
    for (const tab of await page.locator('.tabs [role="tab"]').all()) { await tab.click(); await page.waitForTimeout(700); seen.push(await screenText(page)); }
    return [session, second].filter((id) => seen.some((x) => x.includes(`HAZIR resume ${id}`))).length;
  }, { timeout: 60_000 }).toBe(2);
});

test("ajan habersiz çökerse çalışıyor görünmez; kabukta elle açılan yeni oturum aynı terminale bağlanır", async ({ page }) => {
  test.setTimeout(240_000);
  await open(page, "#/terminaller");
  await expect(page.locator('.tabs [role="tab"]')).toHaveCount(2, { timeout: 30_000 });
  await page.locator('.tabs [role="tab"]').last().click();
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR resume");
  await focusTerm(page);
  await page.keyboard.type("çök\r");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toMatch(/> çök\s+PS /);
  await page.keyboard.press("Control+Shift+M");
  await expect(chat(page).getByText(/Oturum bitti/).first()).toBeVisible({ timeout: 90_000 });
  await page.keyboard.press("Control+Shift+M");
  await focusTerm(page);
  await page.keyboard.type("claude\r");
  await expect.poll(() => screenText(page), { timeout: 40_000 }).toContain("HAZIR startup");
  await page.keyboard.press("Control+Shift+M");
  await expect(box(page)).toBeEnabled({ timeout: 40_000 });
  await ask(page, "elle açılan oturum");
  await expect(chat(page).getByText("Yanıt: elle açılan oturum")).toBeVisible({ timeout: 40_000 });
});

test("zamanı gelen ajan rutini penceresiz çalışır: tek bildirim, biçimli yanıt; dosya düzenleyen seçenek dosyayı yazar, oturum terminalde sürer", async ({ page }) => {
  test.setTimeout(240_000);
  await open(page, "#/rutinler");
  await page.getByRole("button", { name: "Yeni rutin" }).first().click({ timeout: 30_000 });
  const form = page.locator(".routine-form");
  await form.getByLabel("Ad", { exact: true }).fill("Sabah özeti");
  await form.getByLabel("Zamanlama", { exact: true }).selectOption("interval");
  await form.getByLabel("Ne sıklıkla", { exact: true }).fill("5");
  await form.getByLabel("Birim", { exact: true }).selectOption("1");
  await form.getByLabel("Tür", { exact: true }).selectOption("agent");
  await form.getByLabel("Profil", { exact: true }).selectOption("claude-duzenle-ilk");
  await form.locator("textarea").fill("dünü özetle çğış");
  await form.getByLabel("Çalışma dizini", { exact: true }).fill(env.repo);
  await form.getByRole("button", { name: "Kaydet" }).click();
  await expect(form).toHaveCount(0, { timeout: 15_000 });
  await expect(page.getByText(/Rutin bitti: Sabah özeti/).first()).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: /geçmiş.*Sabah özeti/i }).first().click();
  const answer = page.locator(".routine-answer").last();
  await expect(answer.getByText("dünü özetle çğış")).toBeVisible({ timeout: 20_000 });
  await expect(answer.locator("strong")).toHaveText("istem:");
  await expect(answer.getByText("--permission-mode acceptEdits")).toBeVisible();
  expect(readFileSync(join(env.repo, "rutin.txt"), "utf8")).toBe("rutin yazdı\n");
  await page.getByRole("button", { name: /: Sabah özeti$/ }).filter({ hasText: "Etkin" }).click(); // yeni çalışma listeyi kaydırmasın
  const sid = /--session-id ([0-9a-f-]{36})/.exec(await answer.innerText())![1];
  await expect(async () => { // geçmiş dakikada bir taranır
    await page.locator(".routine-output-wrap").last().getByRole("button", { name: "Terminalde sürdür" }).click({ timeout: 2_000 });
    await expect(page).toHaveURL(/terminaller/, { timeout: 4_000 });
  }).toPass({ timeout: 90_000, intervals: [3_000] });
  await expect.poll(() => screenText(page), { timeout: 40_000 }).toContain(`HAZIR resume ${sid}`);
});
