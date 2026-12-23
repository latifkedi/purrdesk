// Gerçek masa.toml profilleri (pwsh -NoExit içinde `claude`), gerçek hook köprüsü ve gerçek daemon; yalnız `claude` komutu
// benzetimdir (gercekci_claude.py). Kabukta kalan terminal, güven sorusu, /clear, /compact, Esc ve /exit burada sınanır.
import { spawn, spawnSync } from "node:child_process";
import type { ChildProcess } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join, resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { DAEMON_RUN, skipFirstSetup } from "./daemonRun";
import { freePort } from "./freePort";

const pyCandidates = [process.env.MASA_PYTHON ?? "", resolve("../.venv/Scripts/python.exe"), resolve("../../../../.venv/Scripts/python.exe")];
const PYTHON = pyCandidates.find((p) => p && existsSync(p)) ?? "python";

let proc: ChildProcess | null = null;
let root = "";
let info: { port: number; token: string } = { port: 0, token: "" };
let session = "";

const screenText = (page: Page) => page.evaluate(() => {
  const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
  const reg = (window as unknown as { __masaTerms?: Map<string, { buffer: { active: { length: number; getLine(i: number): { translateToString(trim: boolean): string } | undefined } } }> }).__masaTerms;
  const b = id ? reg?.get(id)?.buffer.active : undefined;
  return b ? Array.from({ length: b.length }, (_, i) => b.getLine(i)?.translateToString(true) ?? "").join("\n").trim() : "";
});
const open = (page: Page, hash: string) => page.goto(`/?port=${info.port}&token=${info.token}${hash}`);
const chat = (page: Page) => page.locator(".chat-pane");
const box = (page: Page) => chat(page).getByRole("combobox", { name: "İstem" });
const ask = async (page: Page, text: string) => { await box(page).fill(text); await box(page).press("Enter"); };
const focusTerm = (page: Page) => page.locator(".xterm-box:not([hidden]) .xterm-host").click({ position: { x: 40, y: 40 } });

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial" });

/** Daemon'ı aynı klasörde (yeniden) başlatır. */
async function start(): Promise<void> {
  const bin = join(root, "bin");
  const home = join(root, "ev");
  const port = await freePort();
  const json = join(root, "data", "runtime", "daemon.json");
  rmSync(json, { force: true });
  proc = spawn(PYTHON, [...DAEMON_RUN, "--root", root, "--port", String(port)], {
    cwd: resolve("../daemon/src"), stdio: "ignore",
    env: { ...process.env, PATH: `${bin}${delimiter}${process.env.PATH ?? process.env.Path ?? ""}`, Path: undefined, USERPROFILE: home, HOME: home,
      CODEX_HOME: join(home, ".codex"), MASA_DAEMON_JSON: json, SINAMA_KOPRU: resolve("../tools/masa_hook.py") },
  });
  const deadline = Date.now() + 30_000;
  while (!existsSync(json)) {
    if (proc.exitCode !== null) throw new Error(`daemon çıktı (kod ${proc.exitCode})`);
    if (Date.now() > deadline) throw new Error("daemon hazır olmadı");
    await new Promise((r) => setTimeout(r, 100));
  }
  info = JSON.parse(readFileSync(json, "utf8"));
}

test.beforeAll(async () => {
  root = mkdtempSync(join(tmpdir(), "purrdesk-profil-"));
  const repo = join(root, "code", "alfa");
  const card = join(root, "vault", "projeler", "Alfa");
  const bin = join(root, "bin");
  const home = join(root, "ev");
  for (const d of [repo, card, bin, home, join(root, "vault", "00-ozet")]) mkdirSync(d, { recursive: true });
  writeFileSync(join(root, "vault", "AGENTS.md"), "# AGENTS.md\n");
  writeFileSync(join(root, "vault", "inbox.md"), "# Inbox\n");
  writeFileSync(join(card, "Alfa.md"), `---\ntype: proje\ndurum: aktif\nid: alfa\nklasör: ${repo}\nsensitivity: E0\n---\n# Alfa\n`);
  for (const a of [["init", "-q", "-b", "main"], ["-c", "user.name=Sınama", "-c", "user.email=sinama@ornek.invalid", "commit", "-q", "--allow-empty", "-m", "ilk"]]) spawnSync("git", ["-C", repo, ...a]);
  copyFileSync(resolve("../masa.toml"), join(root, "masa.toml"));
  writeFileSync(join(root, "masa.local.toml"), '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n');
  // npm kurulumundaki gibi iki dosya: kabuk .ps1'i, daemon .cmd'yi çalıştırır.
  const script = resolve("e2e/gercekci_claude.py");
  writeFileSync(join(bin, "claude.cmd"), `@"${PYTHON}" "${script}" %*\r\n`);
  writeFileSync(join(bin, "claude.ps1"), `& "${PYTHON}" "${script}" @args\nexit $LASTEXITCODE\n`);
  await start();
});
test.afterAll(() => {
  if (proc?.pid) spawnSync("taskkill", ["/F", "/T", "/PID", String(proc.pid)]);
  try { rmSync(root, { recursive: true, force: true }); } catch { /* daemon dosyayı bırakınca silinir */ }
});
test.beforeEach(({ page }) => skipFirstSetup(page));
test.afterEach(async ({ page }, testInfo) => {
  if (testInfo.status === testInfo.expectedStatus) return;
  console.log("EKRAN:", (await page.locator("body").innerText().catch(() => "?")).slice(0, 3000));
  console.log("TERMİNAL:", (await screenText(page).catch(() => "?")).slice(-1500));
});

test("güven sorusundan sonra oturum hazır olur; sohbetten istem, araç ve yanıt görünür", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/ayarlar/genel");
  await expect(page.getByText("Daemon bağlı").first()).toBeVisible({ timeout: 30_000 });
  // Araç sürümü sorgusu (15 sn kadar) sürerken ayar kaydedilir ve proje sayfası dolar; eskiden hepsi onu bekliyordu.
  await page.evaluate(async () => {
    const path = "/src/app/actions/sessionActions.ts";
    const { setSetting } = await import(/* @vite-ignore */ path);
    await setSetting("setup_dismissed", true); // geç gelen kurulum penceresi klavye adımlarını yutmasın
  });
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

test("şablonun çok satırlı ilk istemi olduğu gibi ulaşır; daemon yeniden başlayınca iki oturum da geri gelir", async ({ page }) => {
  test.setTimeout(240_000);
  await open(page, "#/terminaller");
  await expect(page.getByText("Daemon bağlı").first()).toBeVisible({ timeout: 30_000 });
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
  spawnSync("taskkill", ["/F", "/T", "/PID", String(proc!.pid)]);
  await start();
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
