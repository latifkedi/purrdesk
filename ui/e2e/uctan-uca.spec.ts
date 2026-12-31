// Uçtan uca: gerçek daemon, gerçek git deposu, gerçek PTY ve sahte bir ajan (sahte_ajan.py). Tek kullanıcı yolculuğu:
// worktree aç → ajanla çalış → commit → ana daldan al → birleştir → sil; ayrıca bitmiş terminali sürdürme ve sohbet görünümü.
import { spawn, spawnSync } from "node:child_process";
import type { ChildProcess } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { DAEMON_RUN, skipFirstSetup } from "./daemonRun";
import { freePort } from "./freePort";

const pyCandidates = [process.env.MASA_PYTHON ?? "", resolve("../.venv/Scripts/python.exe"), resolve("../../../../.venv/Scripts/python.exe")];
const PYTHON = pyCandidates.find((p) => p && existsSync(p)) ?? "python";
const BRANCH = "ozellik/arama";

let proc: ChildProcess | null = null;
let root = "";
let repo = "";
let session = "";
let info: { port: number; token: string } = { port: 0, token: "" };
const problems: string[] = [];

const git = (cwd: string, ...args: string[]) => {
  const r = spawnSync("git", ["-c", "user.name=Sınama", "-c", "user.email=sinama@ornek.invalid", "-C", cwd, ...args], { encoding: "utf8" });
  if (r.status !== 0) throw new Error(`git ${args.join(" ")}: ${r.stderr}`);
  return r.stdout.trim();
};
const worktree = () => {
  const m = /worktree (.+)\r?\n(?:HEAD .+\r?\n)?branch refs\/heads\/ozellik\/arama/.exec(git(repo, "worktree", "list", "--porcelain"));
  return m ? m[1] : "";
};
const screenText = (page: Page) => page.evaluate(() => {
  const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
  const reg = (window as unknown as { __masaTerms?: Map<string, { buffer: { active: { length: number; getLine(i: number): { translateToString(trim: boolean): string } | undefined } } }> }).__masaTerms;
  const b = id ? reg?.get(id)?.buffer.active : undefined;
  return b ? Array.from({ length: b.length }, (_, i) => b.getLine(i)?.translateToString(true) ?? "").join("\n").trim() : "";
});
const focusTerm = (page: Page) => page.locator(".xterm-box:not([hidden]) .xterm-host").click({ position: { x: 40, y: 40 } });

async function start(): Promise<void> {
  const port = await freePort();
  const json = join(root, "data", "runtime", "daemon.json");
  rmSync(json, { force: true });
  proc = spawn(PYTHON, [...DAEMON_RUN, "--root", root, "--port", String(port)], {
    cwd: resolve("../daemon/src"), stdio: "ignore",
    env: { ...process.env, USERPROFILE: join(root, "ev"), HOME: join(root, "ev"), CODEX_HOME: join(root, "ev", ".codex"), SINAMA_DAEMON_JSON: json },
  });
  const deadline = Date.now() + 30_000;
  while (!existsSync(json)) {
    if (proc.exitCode !== null) throw new Error(`daemon çıktı (kod ${proc.exitCode})`);
    if (Date.now() > deadline) throw new Error("daemon hazır olmadı");
    await new Promise((r) => setTimeout(r, 100));
  }
  info = JSON.parse(readFileSync(json, "utf8"));
}
const stop = () => { if (proc?.pid) spawnSync("taskkill", ["/F", "/T", "/PID", String(proc.pid)]); };

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  root = mkdtempSync(join(tmpdir(), "purrdesk-uctan-"));
  repo = join(root, "code", "alfa");
  const card = join(root, "vault", "projeler", "Alfa");
  for (const d of [repo, card, join(root, "ev"), join(root, "vault", "00-ozet")]) mkdirSync(d, { recursive: true });
  writeFileSync(join(root, "vault", "AGENTS.md"), "# AGENTS.md\n");
  writeFileSync(join(root, "vault", "inbox.md"), "# Inbox\n");
  writeFileSync(join(card, "Alfa.md"), `---\ntype: proje\ndurum: aktif\nid: alfa\nklasör: ${repo}\nsensitivity: E0\n---\n# Alfa\n`);
  writeFileSync(join(root, "ev", ".gitconfig"), "[user]\n\tname = Sınama\n\temail = sinama@ornek.invalid\n[core]\n\tautocrlf = false\n");
  git(repo, "init", "-q", "-b", "main");
  writeFileSync(join(repo, "okuma.txt"), "bir\niki\nüç\n");
  writeFileSync(join(repo, ".gitignore"), ".env\n");
  git(repo, "add", ".");
  git(repo, "commit", "-qm", "ilk");
  writeFileSync(join(repo, ".env"), "ANAHTAR=1\n"); // yok sayılır; worktree'ye istenince kopyalanır, silmeyi engellemez
  const arg = (s: string) => JSON.stringify(s);
  const agent = `command = ${arg(PYTHON)}\nargs = [${arg(resolve("e2e/sahte_ajan.py"))}]\n`;
  writeFileSync(join(root, "masa.toml"), '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
    + `[profiles.pwsh]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoProfile"]\n[profiles.claude]\n${agent}[profiles.claude-surdur]\n${agent}`
    + ["codex", "codex-surdur"].map((n) => `[profiles.${n}]\n${agent.replace(/\]\n$/, ', "codex"]\n')}`).join("")
    + '[[accounts]]\nid = "claude-ana"\nlabel = "Ana"\ntool = "claude"\norder = 1\n'
    + `[[accounts]]\nid = "claude-iki"\nlabel = "İki"\ntool = "claude"\norder = 2\n[accounts.env]\nCLAUDE_CONFIG_DIR = ${arg(join(root, "ev", ".claude-iki"))}\n`);
  await start();
});
test.afterAll(() => {
  stop();
  try { rmSync(root, { recursive: true, force: true }); } catch { /* daemon dosyayı bırakınca silinir */ }
});
test.beforeEach(async ({ page }) => {
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  await skipFirstSetup(page);
});
test.afterEach(async ({ page }, testInfo) => {
  if (testInfo.status !== testInfo.expectedStatus) {
    console.log("EKRAN:", (await page.locator("body").innerText().catch(() => "?")).slice(0, 3000));
    console.log("TERMİNAL:", (await screenText(page).catch(() => "?")).slice(-1500));
  }
  if (problems.length) console.log("SORUNLAR:", problems.splice(0).join("\n"));
});
const open = (page: Page, hash: string) => page.goto(`/?port=${info.port}&token=${info.token}${hash}`);
const inWorktree = (page: Page) => page.getByRole("button", { name: `${BRANCH} değişikliklerini göster` });

test("worktree açılır, ajan orada çalışır, Shift+Enter yeni satırdır", async ({ page }) => {
  test.setTimeout(120_000);
  await open(page, "#/proje/alfa");
  await page.getByRole("button", { name: "Yeni worktree" }).click();
  await page.getByLabel("Yeni dalın adı").fill(BRANCH);
  await page.getByRole("checkbox", { name: /\.env dosyalarını kopyala/ }).check();
  await page.getByRole("dialog").getByRole("button", { name: "Oluştur" }).click();
  const tools = page.getByRole("group", { name: `${BRANCH} içinde açılacak araç` });
  await tools.getByRole("button", { name: /Claude/ }).first().click({ timeout: 60_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR");
  expect(existsSync(join(worktree(), "okuma.txt"))).toBe(true);
  expect(readFileSync(join(worktree(), ".env"), "utf8")).toBe("ANAHTAR=1\n");
  await focusTerm(page);
  await page.keyboard.type("birinci satır");
  await page.keyboard.press("Shift+Enter");
  await expect.poll(() => screenText(page)).toContain("YENISATIR");
  await page.keyboard.type("ğüşiöç");
  await page.keyboard.press("Enter");
  await expect.poll(() => screenText(page), { timeout: 15_000 }).toContain("YANIT 'birinci sat\\u0131r\\n\\u011f\\xfc\\u015fi\\xf6\\xe7'");
});

test("terminalden değişiklikler: diff, commit, ana daldan alma, birleştirme, silme", async ({ page }) => {
  test.setTimeout(180_000);
  const wt = worktree();
  writeFileSync(join(wt, "okuma.txt"), "bir\nIKI\nüç\n");
  writeFileSync(join(wt, "yeni dosya ğ.txt"), "yeni\n");
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR");
  await page.getByRole("button", { name: "Değişiklikler", exact: true }).click();
  const dlg = page.getByRole("dialog");
  await expect(dlg.getByRole("option")).toHaveCount(2);
  await dlg.getByRole("option", { name: /okuma\.txt/ }).click();
  await expect(dlg.locator('.wtd-line[data-kind="add"]')).toContainText("IKI");
  await dlg.getByLabel("Commit mesajı").fill("Arama: iki büyük yazıldı");
  await dlg.getByRole("button", { name: "2 dosyayı commit'le" }).click();
  await expect(dlg.getByText(`2 dosya ${BRANCH} dalına commit'lendi`)).toBeVisible({ timeout: 30_000 });
  expect(git(wt, "log", "-1", "--format=%s")).toBe("Arama: iki büyük yazıldı");
  expect(git(wt, "status", "--porcelain")).toBe("");

  // Ana dal ilerler: yenilikler tek düğmeyle worktree'ye gelir.
  writeFileSync(join(repo, "ana.txt"), "ana\n");
  git(repo, "add", ".");
  git(repo, "commit", "-qm", "ana daldaki iş");
  await dlg.getByRole("button", { name: "Yenile", exact: true }).click();
  await dlg.getByRole("button", { name: "main dalındaki yenilikleri al" }).click({ timeout: 30_000 });
  await dlg.getByRole("button", { name: "Al", exact: true }).click();
  await expect(dlg.getByText("main dalından 1 commit bu dala alındı.")).toBeVisible({ timeout: 30_000 });
  expect(existsSync(join(wt, "ana.txt"))).toBe(true);

  await dlg.getByRole("button", { name: "main dalına birleştir" }).click({ timeout: 30_000 });
  await dlg.getByRole("button", { name: "Birleştir", exact: true }).click();
  await expect(dlg.getByText(/commit main dalına birleştirildi/)).toBeVisible({ timeout: 30_000 });
  expect(readFileSync(join(repo, "okuma.txt"), "utf8")).toContain("IKI");
  expect(git(repo, "status", "--porcelain")).toBe("");
});

test("ajan çıkınca oturum aynı bölmede sürer; ajansız worktree listeden silinir", async ({ page }) => {
  test.setTimeout(180_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR");
  const sid = /HAZIR ([0-9a-f-]{36})/.exec(await screenText(page))![1];
  await focusTerm(page);
  await page.keyboard.type("/exit");
  await page.keyboard.press("Enter");
  const strip = page.locator(".xterm-box:not([hidden]) .term-note");
  await expect(strip).toContainText("Süreç çıktı", { timeout: 15_000 });
  await strip.getByRole("button", { name: "Oturumu sürdür" }).click();
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`SURDU ${sid}`);
  await expect(page.getByRole("tablist", { name: "Açık terminaller" }).getByRole("tab")).toHaveCount(1);
  await expect(page.locator(".term-path")).toContainText("arama"); // kendi worktree'sinde sürer
  await focusTerm(page);
  await page.keyboard.type("/exit");
  await page.keyboard.press("Enter");
  await expect(strip).toContainText("Süreç çıktı", { timeout: 15_000 });
  await page.keyboard.press("Control+Shift+W");
  await open(page, "#/proje/alfa");
  await expect(inWorktree(page)).toBeVisible({ timeout: 30_000 });
  const wt = worktree();
  await page.getByRole("button", { name: `${BRANCH} worktree'sini sil` }).click({ timeout: 30_000 });
  await page.getByRole("dialog").getByRole("button", { name: "Sil", exact: true }).click();
  await expect(inWorktree(page)).toHaveCount(0, { timeout: 30_000 });
  expect(existsSync(wt)).toBe(false);
});

test("sohbet görünümü: istem gider, yanıt baloncuk olur, meşgulken yazılan sıraya girer; daemon yeniden başlayınca oturum geri gelir", async ({ page }) => {
  test.setTimeout(240_000);
  await open(page, "#/proje/alfa");
  await page.getByRole("button", { name: "main için terminal aç" }).click({ timeout: 30_000 });
  await page.getByRole("group", { name: "main içinde açılacak araç" }).getByRole("button", { name: /Claude/ }).first().click();
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR");
  const sid = /HAZIR ([0-9a-f-]{36})/.exec(await screenText(page))![1];
  session = sid;
  await page.evaluate(() => { location.hash = "#/ayarlar/genel"; });
  await page.getByRole("switch", { name: /Sohbet görünümü/ }).or(page.getByRole("checkbox", { name: /Sohbet görünümü/ })).first().click();
  await page.evaluate(() => { location.hash = "#/terminaller"; });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR");
  await page.keyboard.press("Control+Shift+M");
  const chat = page.locator(".chat-pane");
  const box = chat.getByRole("combobox", { name: "İstem" });
  await box.fill("yavas ilk istem\nikinci satır");
  await box.press("Enter");
  await expect(box).toHaveValue("");
  await expect(chat.getByText("Yanıt: yavas ilk istem")).toHaveCount(0);
  await box.fill("sıradaki istem");
  await box.press("Enter");
  await expect(chat.getByText("Yanıt: yavas ilk istem")).toBeVisible({ timeout: 30_000 });
  await expect(chat.getByText("Yanıt: sıradaki istem")).toBeVisible({ timeout: 40_000 });
  const lines = readFileSync(join(root, "ev", ".claude", "projects", realpathSync.native(repo).replace(/[^A-Za-z0-9]/g, "-"), `${sid}.jsonl`), "utf8").trim().split("\n");
  expect(lines.map((l) => JSON.parse(l)).filter((r) => r.type === "user").map((r) => r.message.content)).toEqual(["yavas ilk istem\nikinci satır", "sıradaki istem"]);

  stop();
  await start();
  await open(page, "#/terminaller");
  const card = page.getByRole("button", { name: /geri yükle/ });
  await card.first().click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`SURDU ${sid}`);
});

test("sohbet geçmişi: oturum listelenir, aranır, açıkken ikinci kez açılmaz, bitince terminalde sürer", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/sohbet");
  await page.getByRole("button", { name: "Şimdi tara" }).click({ timeout: 30_000 });
  await expect(page.locator(".sohbet-row", { hasText: "yavas ilk istem" })).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".sohbet-row", { hasText: "birinci satır" })).toContainText("alfa");  // silinen worktree'nin oturumu
  await page.getByRole("textbox", { name: "Sohbetlerde ara" }).or(page.getByRole("searchbox", { name: "Sohbetlerde ara" })).fill("sıradaki istem");
  await page.locator(".sohbet-row", { hasText: "sıradaki istem" }).first().click({ timeout: 30_000 });
  await expect(page.locator(".sohbet-messages")).toContainText("Yanıt: sıradaki istem", { timeout: 30_000 });
  const resume = page.getByRole("button", { name: "Terminalde sürdür" });
  await expect(resume).toHaveCount(0); // açık oturum ikinci kez açılmaz, terminaline gidilir
  await page.getByRole("button", { name: "Açık terminaline git" }).click();
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`SURDU ${session}`);
  await focusTerm(page);
  await page.keyboard.type("/exit\r");
  await expect(page.getByRole("button", { name: /Yeniden aç/ }).first()).toBeVisible({ timeout: 30_000 });
  await page.evaluate(() => { location.hash = "#/sohbet"; });
  await page.locator(".sohbet-row", { hasText: "yavas ilk istem" }).first().click({ timeout: 30_000 });
  await resume.click({ timeout: 30_000 });
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`SURDU ${session}`);
});

test("izin sorusu ana ekranda görünür, terminalde yanıtlanınca kalkar", async ({ page }) => {
  test.setTimeout(120_000);
  await open(page, "#/terminaller");
  await page.getByRole("tab", { name: /#2/ }).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`SURDU ${session}`);
  await focusTerm(page);
  await page.keyboard.type("izin iste\r");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("IZIN?");
  await page.evaluate(() => { location.hash = "#/"; });
  const row = page.getByRole("button", { name: /izin/i }).first();
  await expect(row).toBeVisible({ timeout: 15_000 });
  console.log("IZIN EKRANI:", (await page.locator("main, #root").first().innerText()).slice(0, 1500));
  await row.click();
  await expect(page).toHaveURL(/#\/terminaller/);
  await focusTerm(page);
  await page.keyboard.type("1");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("YANIT 'izin iste'");
  await expect(page.getByText("İzin bekliyor")).toHaveCount(0);
  // Sonuç ekranda okundu: ana ekrana dönünce hâlâ "seni bekliyor" demez
  await page.mouse.move(700, 400);
  await expect.poll(() => page.locator(".xterm-box:not([hidden])").count()).toBeGreaterThan(0);
  await page.evaluate(() => { location.hash = "#/"; });
  await expect(page.getByText("Bir ajan seni bekliyor")).toHaveCount(0, { timeout: 15_000 });
});

test("rutin: komut elle çalıştırılır, çıktısı geçmişte görünür", async ({ page }) => {
  test.setTimeout(90_000);
  await open(page, "#/rutinler");
  await page.getByRole("button", { name: "Yeni rutin" }).first().click({ timeout: 30_000 });
  const form = page.getByRole("form", { name: "Yeni rutin" });
  await form.getByRole("textbox", { name: "Ad", exact: true }).fill("Durum");
  await form.getByRole("combobox", { name: "Tür" }).selectOption("command");
  await form.getByRole("textbox", { name: "Komut", exact: true }).fill("git");
  await form.getByRole("textbox", { name: /Argümanlar/ }).fill("log\n--oneline");
  await form.getByRole("textbox", { name: "Çalışma dizini" }).fill(repo);
  await form.getByRole("button", { name: "Kaydet" }).click();
  await expect(form).toHaveCount(0);
  await page.getByRole("button", { name: "Şimdi Çalıştır: Durum" }).click();
  const runs = page.getByRole("list", { name: "Geçmiş" });
  await expect(page.getByText(/Son çalışma: .*Başarılı/)).toBeVisible({ timeout: 30_000 });
  const history = page.getByRole("button", { name: "Geçmiş: Durum" });
  if (await history.getAttribute("aria-expanded") !== "true") await history.click();
  await expect(runs).toContainText("Başarılı", { timeout: 30_000 });
  await expect(runs).toContainText("ilk");
});

test("bölme: yan yana ikinci terminal açılır, kapatılınca ilki kalır; palet oturumu bulur", async ({ page }) => {
  test.setTimeout(120_000);
  await open(page, "#/terminaller");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(session);
  const before = await page.locator(".xterm-box:not([hidden])").count();
  await page.getByRole("button", { name: "Bölme ekle" }).click();
  await expect(page.locator(".xterm-box:not([hidden])")).toHaveCount(before + 1, { timeout: 30_000 });
  await page.keyboard.type("bolme istemi\r");  // yeni bölme açılır açılmaz yazılır: ilk harfler kaybolmamalı
  await expect(page.getByText(/· bolme istemi/).first()).toBeVisible({ timeout: 30_000 });
  // Bölmeler sayfada kimlik sırasıyla durur, son düğme ikinci bölmenin olmayabilir: odaktaki (yeni açılan) kapatılır.
  await page.locator('.pane-grid:not([hidden]) .pane[data-focus="true"]').getByRole("button", { name: "Bölmeyi kapat" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Kapat", exact: true }).click();
  await expect(page.locator(".xterm-box:not([hidden])")).toHaveCount(before, { timeout: 30_000 });
  await page.keyboard.press("Control+k");
  await page.keyboard.type("yavas ilk");
  await expect(page.getByRole("option", { name: /yavas ilk istem/ }).first()).toBeVisible({ timeout: 15_000 });
});

test("limit dolunca öteki hesapta sürer; eski limit iletisi yeni terminali dolu göstermez", async ({ page }) => {
  test.setTimeout(120_000);
  await open(page, "#/terminaller");
  await page.getByRole("tab", { name: /#2/ }).click({ timeout: 30_000 });
  await focusTerm(page);
  await page.keyboard.type("limit sına\r");
  const strip = page.getByRole("region", { name: "Limit geçişi" });
  await expect(strip).toBeVisible({ timeout: 30_000 });
  await strip.getByRole("button", { name: /Sıradaki hesapla devam et \(İki\)/ }).click();
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`SURDU ${session}`);
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("ESKI You've hit your limit");
  expect(existsSync(join(root, "ev", ".claude-iki", "projects", realpathSync.native(repo).replace(/[^A-Za-z0-9]/g, "-"), `${session}.jsonl`))).toBe(true);
  await expect(strip).toHaveCount(0);
  await focusTerm(page);
  await page.keyboard.type("öteki hesapta devam\r");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("YANIT ");
  await expect(strip).toHaveCount(0);
});

test("mühürleme devir notunu yazdırıp terminali kapatır; temiz başlat yeni oturum açar", async ({ page }) => {
  test.setTimeout(120_000);
  await open(page, "#/terminaller");
  await page.getByRole("tab").last().click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("YANIT");
  await page.getByRole("button", { name: "Mühürle ve kapat" }).click();
  await page.getByRole("button", { name: "Temiz başlat" }).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toMatch(/HAZIR [0-9a-f-]{36}/);
  expect(await screenText(page)).not.toContain(session);
  // Hemen açılmış oturum mühürlenince de takılmaz
  await page.getByRole("button", { name: "Mühürle ve kapat" }).click();
  await expect(page.getByRole("button", { name: "Temiz başlat" })).toBeVisible({ timeout: 30_000 });
});

test("Codex: durum dökümden okunur, oturum geçmişten sürer", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/proje/alfa");
  await page.getByRole("button", { name: "main için terminal aç" }).click({ timeout: 30_000 });
  await page.getByRole("group", { name: "main içinde açılacak araç" }).getByRole("button", { name: /Codex/ }).first().click();
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR");
  const sid = /HAZIR ([0-9a-f-]{36})/.exec(await screenText(page))![1];
  await focusTerm(page);
  await page.keyboard.type("codex istemi\r");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("YANIT 'codex istemi'");
  await page.evaluate(() => { location.hash = "#/terminaller"; });
  await expect(page.locator("main, #root").getByText("Sıra sende").first()).toBeVisible({ timeout: 40_000 });
  await focusTerm(page);
  await page.keyboard.type("/exit\r");
  await expect(page.getByRole("button", { name: /Oturumu sürdür/ }).first()).toBeVisible({ timeout: 40_000 });
  await page.evaluate(() => { location.hash = "#/sohbet"; });
  await page.getByRole("button", { name: "Şimdi tara" }).click({ timeout: 30_000 });
  const row = page.locator(".sohbet-row", { hasText: "codex istemi" });
  await expect(row).toContainText("alfa", { timeout: 30_000 });
  await row.click();
  await page.getByRole("button", { name: "Terminalde sürdür" }).click({ timeout: 30_000 });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(`SURDU ${sid}`);
  await focusTerm(page);
  await page.keyboard.type("ikinci codex istemi\r");
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("YANIT 'ikinci codex istemi'");
});

test("inceleme notu ajana tek istem olarak gider; yeniden açılınca bölmeler yerinde kalır", async ({ page }) => {
  test.setTimeout(150_000);
  await open(page, "#/proje/alfa");
  await page.getByRole("button", { name: "main için terminal aç" }).click({ timeout: 30_000 });
  await page.getByRole("group", { name: "main içinde açılacak araç" }).getByRole("button", { name: /Claude/ }).first().click();
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("HAZIR");
  const sid = /HAZIR ([0-9a-f-]{36})/.exec(await screenText(page))![1];
  writeFileSync(join(repo, "okuma.txt"), "bir\nIKI BUCUK\nüç\n");
  await page.evaluate(() => { location.hash = "#/terminaller"; });
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain(sid);
  await page.getByRole("button", { name: "Değişiklikler", exact: true }).click();
  const dlg = page.getByRole("dialog");
  await dlg.getByRole("option", { name: /okuma\.txt/ }).click({ timeout: 30_000 });
  await dlg.locator('.wtd-line[data-kind="add"] .wtd-no').nth(1).click();
  await dlg.getByRole("textbox", { name: "Ajana not" }).fill("bunu geri al; şöyle yaz");
  await dlg.getByRole("button", { name: "Not ekle" }).click();
  await dlg.getByRole("group", { name: "İnceleme notları" }).getByRole("button", { name: /gönder/i }).click();
  await expect(dlg.getByText(/Notlar ajana gönderildi|notlar sıraya alındı/)).toBeVisible({ timeout: 30_000 });
  await dlg.getByRole("button", { name: "Kapat", exact: true }).click();
  await expect.poll(() => screenText(page), { timeout: 30_000 }).toContain("YANIT");
  const rows = readFileSync(join(root, "ev", ".claude", "projects", realpathSync.native(repo).replace(/[^A-Za-z0-9]/g, "-"), `${sid}.jsonl`), "utf8").trim().split("\n").map((l) => JSON.parse(l));
  const prompts = rows.filter((r) => r.type === "user").map((r) => r.message.content as string);
  expect(prompts).toHaveLength(1);
  expect(prompts[0]).toContain("okuma.txt");
  expect(prompts[0]).toContain("bunu geri al; şöyle yaz");

  await page.getByRole("button", { name: "Bölme ekle" }).click();
  await expect(page.locator(".xterm-box:not([hidden])")).toHaveCount(2, { timeout: 30_000 });
  await page.goto("about:blank");
  await open(page, "#/terminaller");
  await page.getByRole("tab").last().click({ timeout: 30_000 }); // açılışta ilk sekme seçilidir
  await expect(page.locator(".xterm-box:not([hidden])")).toHaveCount(2, { timeout: 30_000 });
});
