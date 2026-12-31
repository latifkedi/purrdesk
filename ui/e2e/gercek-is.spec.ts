// Gerçek profillerle iş akışı: worktree'de ajan, uzun istem, bol çıktı, limit dolunca öteki hesap, mühürleme.
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { expect, test } from "./kaldiTest";
import type { Page } from "@playwright/test";
import { skipFirstSetup } from "./daemonRun";
import { ask, chat, focusTerm, GercekOrtam, git, report, screenText, setSetting } from "./gercekOrtam";

const env = new GercekOrtam(true);
const open = env.open.bind(env);
const tab = (page: Page, i: number) => page.locator('.tabs [role="tab"]').nth(i);
/** Oturumun dökümündeki kullanıcı istemleri. */
const prompts = (home: string, sid: string): unknown[] => {
  const base = join(home, "projects");
  const file = readdirSync(base).map((d) => join(base, d, `${sid}.jsonl`)).find((f) => existsSync(f));
  return file ? readFileSync(file, "utf8").trim().split("\n").map((l) => JSON.parse(l)).filter((r) => r.type === "user").map((r) => r.message.content) : [];
};
let movedSid = ""; // limit dolunca öteki hesaba geçen oturum
let workSid = ""; // worktree'deki ajanın oturumu
const sidOf = async (page: Page) => [...(await screenText(page)).matchAll(/HAZIR \w+ ([0-9a-f-]{36})/g)].at(-1)![1];

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial" });
test.beforeAll(() => env.setup('[[accounts]]\nid = "claude-ana"\nlabel = "Ana"\ntool = "claude"\norder = 1\n'
  + '[[accounts]]\nid = "claude-iki"\nlabel = "İki"\ntool = "claude"\norder = 2\n[accounts.env]\nCLAUDE_CONFIG_DIR = "{ev}/.claude-iki"\n'));
test.afterAll(() => env.dispose());
test.beforeEach(({ page }) => skipFirstSetup(page));
test.afterEach(async ({ page }, info) => { if (info.status !== info.expectedStatus) await report(page); });

async function openAgent(page: Page, group: string): Promise<void> {
  await page.getByRole("group", { name: `${group} içinde açılacak araç` }).getByRole("button", { name: /Claude/ }).first().click({ timeout: 60_000 });
}

test("ana klasörde ve worktree'de iki ajan: iş commit'lenir, birleştirme ana klasördeki ajanı haber verir", async ({ page }) => {
  test.setTimeout(240_000);
  await open(page, "#/ayarlar/genel");
  await expect(page.locator('.side[data-conn="online"]')).toBeVisible({ timeout: 30_000 });
  await setSetting(page, "setup_dismissed", true);
  await setSetting(page, "experimental_chat_view", true);
  await page.evaluate(() => { location.hash = "#/proje/alfa"; });
  await page.getByRole("button", { name: "main için terminal aç" }).click({ timeout: 30_000 });
  await openAgent(page, "main");
  await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("Do you trust");
  await focusTerm(page);
  await page.keyboard.press("Enter");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR startup");
  await open(page, "#/proje/alfa");
  await page.getByRole("button", { name: "Yeni worktree" }).click({ timeout: 30_000 });
  await page.getByLabel("Yeni dalın adı").fill("ozellik/arama");
  await page.getByRole("dialog").getByRole("button", { name: "Oluştur" }).click();
  await openAgent(page, "ozellik/arama");
  await open(page, "#/terminaller");
  await expect(page.locator('.tabs [role="tab"]')).toHaveCount(2, { timeout: 30_000 });
  await tab(page, 1).click();
  await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("HAZIR startup");
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "dosya yaz arama.txt");
  await expect(chat(page).getByText("Yanıt: dosya yaz arama.txt")).toBeVisible({ timeout: 40_000 });
  await page.getByRole("button", { name: "Değişiklikler", exact: true }).click();
  const dlg = page.getByRole("dialog");
  await expect(dlg.getByRole("option", { name: /arama\.txt/ })).toBeVisible({ timeout: 30_000 });
  await dlg.getByLabel("Commit mesajı").fill("Arama eklendi");
  await dlg.getByRole("button", { name: "1 dosyayı commit'le" }).click();
  await dlg.getByRole("button", { name: "main dalına birleştir" }).click({ timeout: 30_000 });
  await expect(dlg.getByText("Ana klasörde 1 ajan açık")).toBeVisible();
  await dlg.getByRole("button", { name: "Birleştir", exact: true }).click();
  await expect(dlg.getByText(/commit main dalına birleştirildi/)).toBeVisible({ timeout: 30_000 });
  expect(readFileSync(join(env.repo, "arama.txt"), "utf8").replace("\r", "")).toBe("ajan yazdı\n");
  expect(git(env.repo, "log", "-1", "--format=%s")).toBe("Arama eklendi");
});

test("uzun, çok satırlı istem sohbetten eksiksiz ulaşır", async ({ page }) => {
  test.setTimeout(120_000);
  await open(page, "#/terminaller");
  await tab(page, 1).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR startup");
  const sid = await sidOf(page);
  workSid = sid;
  await page.keyboard.press("Control+Shift+M");
  const text = Array.from({ length: 160 }, (_, i) => `${i}. satır: "tırnak" %YOL% $env:X \`kod\` \\ters\\ çğıöşü İ — 🐈 ${"x".repeat(i % 40)}`).join("\n");
  await ask(page, text);
  await expect.poll(() => prompts(join(env.home, ".claude"), sid).at(-1), { timeout: 60_000 }).toBe(text);
  await expect(chat(page).getByText("x".repeat(39)).first()).toBeVisible({ timeout: 40_000 });
});

test("binlerce satır çıktıdan sonra terminal ve sohbet yanıt verir", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await tab(page, 1).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("159. satır");
  await focusTerm(page);
  await page.keyboard.type("bol çıktı\r");
  await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("Yanit bol çıktı");
  const lines = (await screenText(page)).split("\n").filter((l) => /^satır \d{5}/.test(l)).map((l) => Number(l.slice(6, 11)));
  expect(lines.at(-1)).toBe(5999);
  expect(lines.every((n, i) => i === 0 || n === lines[i - 1] + 1)).toBe(true); // satır atlanmadı, yinelenmedi
  await page.keyboard.type("sonraki iş\r");
  await expect.poll(() => screenText(page), { timeout: 20_000 }).toContain("Yanit sonraki iş");
  // Sayfa yenilenince (terminal yeniden kurulunca) son ekran aynı kalır.
  await open(page, "#/terminaller");
  await tab(page, 1).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit sonraki iş");
});

test("çakışma ve commit kancasının reddi değişiklik penceresinden ajana gider", async ({ page }) => {
  test.setTimeout(180_000);
  const work = git(env.repo, "worktree", "list", "--porcelain").split("\n").filter((l) => l.startsWith("worktree "))[1].slice(9).trim();
  for (const [dir, text] of [[env.repo, "ana"], [work, "dal"]]) {
    writeFileSync(join(dir, "ortak.txt"), `${text}\n`);
    git(dir, "add", "ortak.txt");
    git(dir, "commit", "-q", "-m", `Ortak: ${text}`);
  }
  await open(page, "#/terminaller");
  await tab(page, 1).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit sonraki iş");
  await page.getByRole("button", { name: "Değişiklikler", exact: true }).click();
  const dlg = page.getByRole("dialog");
  await expect(dlg.getByText("main dalına birleşirse 1 dosya çakışır: ortak.txt")).toBeVisible({ timeout: 30_000 });
  await dlg.getByRole("button", { name: "Çakışmayı ajana çözdür" }).click();
  await expect(dlg.getByText("Ajana gönderildi.")).toBeVisible();
  const last = () => String(prompts(join(env.home, ".claude"), workSid).at(-1));
  await expect.poll(last, { timeout: 30_000 }).toMatch(/^main dalını bu dala birleştir \(git merge main\).*ortak\.txt/);
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit main dalını bu dala birleştir");

  const hook = join(env.repo, ".git", "hooks", "pre-commit");
  mkdirSync(dirname(hook), { recursive: true });
  writeFileSync(hook, "#!/bin/sh\necho 'kural: imza eksik' >&2\nexit 1\n", { mode: 0o755 });
  writeFileSync(join(work, "yeni.txt"), "yeni\n");
  // Proje sayfasından: ajanın terminali o an ekranda değildir, istem yine ulaşır.
  await open(page, "#/proje/alfa");
  await page.getByRole("button", { name: "ozellik/arama değişikliklerini göster" }).click({ timeout: 30_000 });
  await dlg.getByRole("radio", { name: "Commit'lenmemiş" }).click();
  await dlg.getByLabel("Commit mesajı").fill("Yeni dosya", { timeout: 30_000 });
  await dlg.getByRole("button", { name: "1 dosyayı commit'le" }).click();
  await expect(dlg.getByRole("alert").filter({ hasText: "kural: imza eksik" })).toBeVisible({ timeout: 30_000 });
  await dlg.getByRole("button", { name: "Ajana düzelttir" }).click();
  await expect.poll(last, { timeout: 30_000 }).toContain('"kural: imza eksik"');
  rmSync(hook);
  await dlg.getByRole("button", { name: "1 dosyayı commit'le" }).click();
  await expect(dlg.getByText(/1 dosya ozellik\/arama dalına commit'lendi/)).toBeVisible({ timeout: 30_000 });
  await open(page, "#/terminaller");
  await tab(page, 1).click({ timeout: 30_000 });
  await focusTerm(page);
  await page.keyboard.type("sonraki iş\r");
  await expect.poll(async () => (await screenText(page)).split("Yanit sonraki iş").length, { timeout: 20_000 }).toBe(3);
});

test("limit sıfırlanınca aynı terminalde kaldığı yerden sürer", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  await tab(page, 0).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR startup");
  await focusTerm(page);
  await page.keyboard.type("limit\r");
  const strip = page.getByRole("region", { name: "Limit geçişi" });
  await expect(strip).toBeVisible({ timeout: 40_000 });
  await expect(strip.getByRole("button", { name: /[Ss]ürdür/ })).toHaveCount(0); // ölçüm yokken saat uydurulmaz
  const measure = (resetsIn: number) => page.evaluate(async (ms) => {
    const path = "/src/lib/store.ts";
    const { useStore } = await import(/* @vite-ignore */ path);
    useStore.setState((s: { accounts: { id: string }[] }) => ({ accounts: s.accounts.map((a) => (a.id === "claude-ana"
      ? { ...a, usage: { five_hour_pct: 100, weekly_pct: 10, five_hour_resets_at: Date.now() + ms, weekly_resets_at: Date.now() + 9e8 } } : a)) }));
  }, resetsIn);
  await page.waitForTimeout(2_500);
  await measure(3_600_000);
  await strip.getByRole("button", { name: /Sıfırlanınca sürdür/ }).click();
  await expect(strip.getByText(/sonrasında kendiliğinden sürecek/)).toBeVisible();
  await strip.getByRole("button", { name: "Vazgeç" }).click();
  await page.waitForTimeout(31_000); // daemon limit işaretini ancak bundan sonraki girdide indirir
  await measure(-120_000);
  await strip.getByRole("button", { name: "Limit sıfırlandı, sürdür" }).click({ timeout: 40_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit Limit sıfırlandı, kaldığın yerden devam et.");
  await expect(strip).toHaveCount(0, { timeout: 20_000 });
});

test("limit dolunca otomatik geçiş: öteki hesapta aynı oturum kendiliğinden sürer; o hesabın güven sorusu yanıtlanınca istem gider", async ({ page }) => {
  test.setTimeout(180_000);
  await open(page, "#/terminaller");
  await tab(page, 1).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("Yanit sonraki iş");
  const autoSwitch = (auto: boolean) => page.evaluate(async (on) => {
    const path = "/src/app/actions.ts";
    const { setAccountSwitch } = await import(/* @vite-ignore */ path);
    await setAccountSwitch({ auto: on, threshold_pct: 95, caps: {} });
  }, auto);
  await autoSwitch(true);
  await focusTerm(page);
  await page.keyboard.type("limit\r");
  const strip = page.getByRole("region", { name: "Limit geçişi" });
  await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("Do you trust");
  await focusTerm(page);
  await page.keyboard.press("Enter");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR resume");
  const sid = await sidOf(page);
  movedSid = sid;
  await expect(strip).toHaveCount(0, { timeout: 20_000 });
  await expect.poll(() => prompts(join(env.home, ".claude-iki"), sid).at(-1), { timeout: 40_000 }).toContain("kaldığın yerden devam et"); // otomatik geçişte iş kendiliğinden sürer
  await autoSwitch(false);
  await page.keyboard.press("Control+Shift+M");
  await ask(page, "öteki hesapta devam");
  await expect(chat(page).getByText("Yanıt: öteki hesapta devam")).toBeVisible({ timeout: 40_000 });
  await expect(chat(page).getByText("Yanıt: sonraki iş").first()).toBeVisible();
  expect(prompts(join(env.home, ".claude-iki"), sid).at(-1)).toBe("öteki hesapta devam");
  // Eski terminaldeki Claude'dan çıkmak, artık öteki terminalde süren oturumu bitmiş göstermez.
  await tab(page, 1).click();
  await focusTerm(page);
  await page.keyboard.type("/exit\r");
  await page.waitForTimeout(3_000);
  await page.locator('.tabs [role="tab"]').last().click();
  await ask(page, "eski kapandıktan sonra");
  await expect(chat(page).getByText("Yanıt: eski kapandıktan sonra")).toBeVisible({ timeout: 40_000 });
});

test("mühürle ve kapat: kabuk profilinde not yazılınca terminal kapanır, temiz oturum açılır", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/terminaller");
  const tabs = page.locator('.tabs [role="tab"]');
  await expect(tabs.first()).toBeVisible({ timeout: 30_000 });
  await tabs.first().click();
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR startup");
  await page.getByRole("button", { name: "Mühürle ve kapat" }).click();
  await expect(page.getByRole("button", { name: "Temiz başlat" })).toBeVisible({ timeout: 60_000 });
  // Sekme "Temiz başlat" için kalır; içindeki süreç kapanmıştır.
  await expect(page.getByText("Mühürlendi ve kapatıldı")).toBeVisible();
  await expect(page.getByText("Bitti · çıkış 0").first()).toBeVisible();
  const open_ = await tabs.count();
  await page.getByRole("button", { name: "Temiz başlat" }).click();
  await expect(page.getByText("Mühürlendi ve kapatıldı")).toHaveCount(0, { timeout: 30_000 }); // aynı bölmede yenisi açıldı
  await expect(tabs).toHaveCount(open_);
  await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("HAZIR startup");
});

test("yeniden başlayınca öteki hesaba geçen oturumu o hesaptaki terminal sürdürür", async ({ page }) => {
  test.setTimeout(180_000);
  await open(page, "#/terminaller");
  const tabs = page.locator('.tabs [role="tab"]');
  await expect(tabs).toHaveCount(3, { timeout: 30_000 });
  await page.waitForTimeout(2_000); // düzen kaydı kısa gecikmeyle yazılır
  env.kill();
  await env.start();
  await open(page, "#/terminaller");
  await page.getByRole("button", { name: /geri yükle/ }).first().click({ timeout: 30_000 });
  await expect(tabs).toHaveCount(3, { timeout: 60_000 });
  const resumed = async () => {
    const found: number[] = [];
    for (let i = 0; i < 3; i++) {
      await tabs.nth(i).click();
      await page.waitForTimeout(700);
      if ((await screenText(page)).includes(`HAZIR resume ${movedSid}`)) found.push(i);
    }
    return found;
  };
  await expect.poll(async () => (await resumed()).length, { timeout: 60_000 }).toBe(1);
  await tabs.nth((await resumed())[0]).click();
  await focusTerm(page);
  await page.keyboard.type("yeniden açılınca\r");
  await expect.poll(() => prompts(join(env.home, ".claude-iki"), movedSid).at(-1), { timeout: 30_000 }).toBe("yeniden açılınca");
});
