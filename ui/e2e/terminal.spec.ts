// P6 terminal arayüzü: sahte daemon (kayıtlı çıktı + yankı), sahnelenmiş terminal soketi ve gerçek daemon (pwsh).
import { spawn } from "node:child_process";
import type { ChildProcess } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { expect, test } from "@playwright/test";
import type { Page, WebSocket as PwSocket } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";
import { DAEMON_RUN, skipFirstSetup } from "./daemonRun";
import { freePort } from "./freePort";
import { baslatPenceresi } from "./baslatPenceresi";

// Ekran görüntüleri: MASA_SHOTS verilirse oraya (ör. vault .runtime), yoksa depodaki klasöre.
const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const open = (page: Page, port = MOCK_PORT, token = MOCK_TOKEN, hash = "#/terminaller") =>
  page.goto(`/?port=${port}&token=${token}${hash}`);
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

/** Görünür terminalin tamponu (WebGL çiziminde metin DOM'da yok; yalnız geliştirme sürümündeki kayıt). */
const screenText = (page: Page) => page.evaluate(() => {
  const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
  const reg = (window as unknown as { __masaTerms?: Map<string, { buffer: { active: { length: number; getLine(i: number): { translateToString(trim: boolean): string } | undefined } } }> }).__masaTerms;
  const t = id ? reg?.get(id) : undefined;
  if (!t) return "";
  const b = t.buffer.active;
  const lines: string[] = [];
  for (let i = 0; i < b.length; i++) lines.push(b.getLine(i)?.translateToString(true) ?? "");
  return lines.join("\n");
});
const termCount = (page: Page) => page.evaluate(() => (window as unknown as { __masaTerms?: Map<string, unknown> }).__masaTerms?.size ?? 0);
const termSize = (page: Page) => page.evaluate(() => {
  const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
  const t = (window as unknown as { __masaTerms?: Map<string, { cols: number; rows: number }> }).__masaTerms?.get(id ?? "");
  return t ? { cols: t.cols, rows: t.rows } : null;
});
const focusTerm = (page: Page) => page.locator(".xterm-box:not([hidden]) .xterm-host").click({ position: { x: 40, y: 40 } });

/** Açık terminal soketleri: sayfadaki /ws/term bağlantılarını izler. */
function trackTermSockets(page: Page) {
  const all: PwSocket[] = [];
  const sent: Buffer[] = [];
  page.on("websocket", (ws) => {
    if (!ws.url().includes("/ws/term/")) return;
    all.push(ws);
    ws.on("framesent", (f) => { if (typeof f.payload !== "string") sent.push(f.payload); });
  });
  return { all, sent, open: () => all.filter((w) => !w.isClosed()).length };
}

test.use({ viewport: { width: 1440, height: 900 } });

test.describe("sahte daemon", () => {
  test("terminal görünür: kayıtlı çıktı, Türkçe karakter, yazılan yankılanır", async ({ page }) => {
    const socks = trackTermSockets(page);
    await open(page);
    await expect(page.locator(".xterm-box:not([hidden]) .xterm")).toBeVisible();
    await expect.poll(() => screenText(page)).toContain("Türkçe: çğıöşü ÇĞİÖŞÜ");
    await focusTerm(page);
    await page.keyboard.type("echo merhaba ğüşiöç İ ı");
    await expect.poll(() => screenText(page)).toContain("echo merhaba ğüşiöç İ ı");
    expect(Buffer.concat(socks.sent).toString("utf8")).toContain("echo merhaba ğüşiöç İ ı");
    await shot(page, "p6-1-terminal-sahte");
  });

  test("terminal odaktayken Ctrl+K palete gider, Ctrl+C terminale gider", async ({ page }) => {
    const socks = trackTermSockets(page);
    await open(page);
    await expect.poll(() => screenText(page)).toContain("Türkçe");
    await focusTerm(page);
    await page.keyboard.press("Control+c");
    await expect.poll(() => socks.sent.some((b) => b.includes(0x03))).toBe(true);
    await page.keyboard.press("Control+k");
    await expect(page.getByRole("combobox", { name: "Komut ara" })).toBeFocused();
    expect(socks.sent.some((b) => b.includes(0x0b))).toBe(false); // Ctrl+K terminale gitmedi
  });

  test("sekmeler: görünmeyenlerin soketi kapanır (son 2 hariç), kapatılan sekme bırakılır", async ({ page }) => {
    const socks = trackTermSockets(page);
    await open(page);
    const tabs = page.getByRole("tablist", { name: "Açık terminaller" }).getByRole("tab");
    await expect(tabs).toHaveCount(4);
    for (let i = 0; i < 4; i++) {
      await tabs.nth(i).click();
      await expect.poll(() => screenText(page)).toContain("Türkçe");
    }
    await expect.poll(() => socks.open()).toBe(3);
    expect(await termCount(page)).toBe(3);
    // çıkmış süreç (t4) durumu gösteriliyor
    await expect(page.getByRole("status").filter({ hasText: "Süreç çıktı" })).toBeVisible();
    await shot(page, "p6-2-cikmis-surec");
    await page.getByRole("button", { name: "vault · agy sekmesini kapat" }).click();
    await expect(tabs).toHaveCount(3);
    await expect.poll(() => socks.open()).toBeLessThanOrEqual(3);
    await expect.poll(() => termCount(page)).toBeLessThanOrEqual(3);
    // orta tıklama da kapatır
    await tabs.first().click({ button: "middle" });
    await page.locator(".term-close-dialog").getByRole("button", { name: "Kapat", exact: true }).click(); // v0.3: canlı ajan kapatma onayı
    await expect(tabs).toHaveCount(2);
    await expect.poll(() => socks.open()).toBe(2);
    expect(await termCount(page)).toBe(2);
    // P16: sayfadan çıkınca son terminaller havuzda yaşar (imleç/konum korunur), yeni soket açılmaz;
    // sınır aynı: en çok 2. Dönüşte aynı örnekler kullanılır, soket sayısı artmaz.
    const nav = page.getByRole("navigation", { name: "Görünümler" });
    await nav.getByRole("button", { name: "Ana ekran" }).click();
    await expect.poll(() => socks.open()).toBeLessThanOrEqual(2);
    expect(await termCount(page)).toBeLessThanOrEqual(2);
    const opened = socks.open();
    await page.goBack();
    await expect(tabs).toHaveCount(2);
    await expect.poll(() => socks.open()).toBe(opened);
  });

  test("yanlış token: terminal açılmaz, net hata", async ({ page }) => {
    await page.routeWebSocket(/\/ws\/term\//, (ws) => {
      const server = ws.connectToServer();
      ws.onMessage((m) => {
        const f = typeof m === "string" ? JSON.parse(m) : null;
        server.send(f?.type === "attach" ? JSON.stringify({ ...f, token: "yanlis" }) : m);
      });
    });
    await open(page);
    await expect(page.getByRole("alert").filter({ hasText: "yetki reddedildi" })).toBeVisible();
    await shot(page, "p6-3-yanlis-token");
  });

  for (const width of [900, 1920]) {
    test(`terminal ${width} px: taşma yok, boyut daemon'a gider`, async ({ page }) => {
      const socks = trackTermSockets(page);
      const resizes: { cols: number; rows: number }[] = [];
      page.on("websocket", (ws) => ws.on("framesent", (f) => {
        if (typeof f.payload === "string" && f.payload.includes('"resize"')) resizes.push(JSON.parse(f.payload));
      }));
      await page.setViewportSize({ width: width === 900 ? 1920 : 900, height: 800 });
      await open(page);
      await expect.poll(() => screenText(page)).toContain("Türkçe");
      await page.setViewportSize({ width, height: 800 });
      const before = (await termSize(page))!.cols;
      await expect.poll(() => termSize(page).then((s) => s?.cols ?? 0)).not.toBe(before);
      const after = (await termSize(page))!.cols;
      if (width === 900) expect(after).toBeGreaterThan(40); else expect(after).toBeGreaterThan(before);
      const cur = await termSize(page);
      await expect.poll(() => resizes.at(-1)).toEqual({ type: "resize", ...cur });
      const tasma = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(tasma).toBeLessThanOrEqual(0);
      expect(socks.open()).toBe(1);
      await shot(page, `p6-4-terminal-${width}`);
    });
  }
});

test.describe("sahnelenmiş terminal soketi", () => {
  test("daemon kopar/döner: terminal yeniden bağlanır, tampondan gelir, çift soket yok", async ({ page }) => {
    let peak = 0, n = 0;
    const live = new Set<{ close(): Promise<void> }>();
    const routes: { close(): Promise<void> }[] = [];
    const drop = async () => { const r = routes.at(-1)!; live.delete(r); await r.close(); };
    await page.routeWebSocket(/\/ws\/term\//, (ws) => {
      routes.push(ws);
      live.add(ws);
      peak = Math.max(peak, live.size);
      ws.onClose(() => { live.delete(ws); });
      ws.onMessage((m) => {
        if (typeof m === "string" && JSON.parse(m).type === "attach") ws.send(Buffer.from(`\x1bcoturum-${++n} ğüş\r\n`));
      });
    });
    await open(page);
    await expect.poll(() => screenText(page)).toContain("oturum-1 ğüş");
    await drop();
    await expect.poll(() => screenText(page), { timeout: 15_000 }).toContain("oturum-2 ğüş");
    expect(await screenText(page)).not.toContain("oturum-1"); // yeniden oynatma ekranı sıfırladı
    await drop();
    await expect.poll(() => screenText(page), { timeout: 15_000 }).toContain("oturum-3");
    expect(peak).toBe(1);
  });

  test("okunan yer: yukarı kaydırılmış terminal sayfa değişiminde ve yeniden bağlanınca aynı satırda kalır, dipteki dipte", async ({ page }) => {
    const satirlar = (from: number, to: number) => Array.from({ length: to - from }, (_, i) => `okuma satırı ${from + i}`).join("\r\n");
    let sonraki = satirlar(0, 300);
    const routes: { close(): Promise<void> }[] = [];
    await page.routeWebSocket(/\/ws\/term\//, (ws) => {
      routes.push(ws);
      ws.onMessage((m) => {
        if (typeof m === "string" && JSON.parse(m).type === "attach") ws.send(Buffer.from(`\x1bc${sonraki}`));
      });
    });
    const gorunum = () => page.evaluate(() => {
      const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
      const reg = (window as unknown as { __masaTerms?: Map<string, { buffer: { active: { viewportY: number; baseY: number; getLine(i: number): { translateToString(t: boolean): string } | undefined } } }> }).__masaTerms;
      const b = reg?.get(id ?? "")?.buffer.active;
      return b ? { ilk: b.getLine(b.viewportY)?.translateToString(true) ?? "", dipte: b.viewportY >= b.baseY } : null;
    });
    await open(page);
    await expect.poll(() => screenText(page)).toContain("okuma satırı 299");
    await expect.poll(async () => (await gorunum())?.dipte).toBe(true);
    await page.locator(".xterm-box:not([hidden]) .xterm-host").hover({ position: { x: 200, y: 200 } });
    for (let i = 0; i < 20; i++) await page.mouse.wheel(0, -300);
    await expect.poll(async () => (await gorunum())?.dipte).toBe(false);
    await page.waitForTimeout(400); // yumuşak kaydırma bitsin
    const okunan = (await gorunum())!.ilk;
    expect(okunan).toMatch(/^okuma satırı \d+$/);

    // Bağlantı kopup dönünce tampon baştan oynatılır; arada yeni satırlar çıkmıştır.
    sonraki = satirlar(5, 330);
    await routes.at(-1)!.close();
    await expect.poll(() => screenText(page), { timeout: 15_000 }).toContain("okuma satırı 329");
    await expect.poll(async () => (await gorunum())?.ilk).toBe(okunan);

    // Sayfa değişimi: başka sayfaya gidip dönünce de aynı satır.
    const nav = page.getByRole("navigation", { name: "Görünümler" });
    await nav.getByRole("button", { name: "Ana ekran" }).click();
    await page.waitForTimeout(300);
    await page.goBack();
    await expect.poll(async () => (await gorunum())?.ilk).toBe(okunan);

    // Dipte okunan terminal dipte kalır.
    await page.locator(".xterm-box:not([hidden]) .xterm-host").hover({ position: { x: 200, y: 200 } });
    // xterm bir tekerlek olayını büyüklüğüne bakmadan bir çentik (üç satır) sayar.
    for (let i = 0; i < 40 && !(await gorunum())?.dipte; i++) await page.mouse.wheel(0, 300);
    await expect.poll(async () => (await gorunum())?.dipte).toBe(true);
    await page.waitForTimeout(400);
    sonraki = satirlar(0, 360);
    await routes.at(-1)!.close();
    await expect.poll(() => screenText(page), { timeout: 15_000 }).toContain("okuma satırı 359");
    await expect.poll(async () => (await gorunum())?.dipte).toBe(true);
  });

  test("5 MB hızlı çıktı arayüzü dondurmaz", async ({ page }) => {
    const line = "0123456789 ğüşiöç İ ı abcdefghijklmnopqrstuvwxyz ═══ \x1b[32myeşil\x1b[0m\r\n";
    const chunk = Buffer.from(line.repeat(Math.ceil(65536 / Buffer.byteLength(line))));
    const total = 5 * 1024 * 1024;
    await page.routeWebSocket(/\/ws\/term\//, (ws) => {
      ws.onMessage((m) => {
        if (typeof m !== "string" || JSON.parse(m).type !== "attach") return;
        ws.send(Buffer.from("\x1bc"));
        for (let sent = 0; sent < total; sent += chunk.length) ws.send(chunk);
        ws.send(Buffer.from("SON-5MB\r\n"));
      });
    });
    // Kare ölçümü çıktı başlamadan kurulur: terminal bağlanınca başlar (attach öncesi sayfa yüklemesi sayılmaz).
    await page.addInitScript(() => {
      const w = window as unknown as { __maxGap: number; __measure(): void };
      w.__maxGap = 0;
      let last = 0;
      const tick = () => { const t = performance.now(); if (last) w.__maxGap = Math.max(w.__maxGap, t - last); last = t; requestAnimationFrame(tick); };
      w.__measure = () => { if (!last) requestAnimationFrame(tick); };
      const Orig = window.WebSocket;
      window.WebSocket = class extends Orig {
        constructor(url: string | URL, p?: string | string[]) { super(url, p); if (String(url).includes("/ws/term/")) w.__measure(); }
      };
    });
    const t0 = Date.now();
    await open(page);
    await expect.poll(() => screenText(page), { timeout: 60_000 }).toContain("SON-5MB");
    const elapsed = Date.now() - t0;
    const maxGap = await page.evaluate(() => (window as unknown as { __maxGap: number }).__maxGap);
    console.log(`5 MB: ${elapsed} ms, en uzun kare arası ${Math.round(maxGap)} ms`);
    expect(maxGap).toBeLessThan(500);
    // tıklama hâlâ yanıt veriyor
    await page.keyboard.press("Control+k");
    await expect(page.getByRole("combobox", { name: "Komut ara" })).toBeFocused({ timeout: 2000 });
  });

  test("çıkış çerçevesi: süreç durumu gösterilir, yeniden bağlanılmaz", async ({ page }) => {
    let conns = 0;
    await page.routeWebSocket(/\/ws\/term\//, (ws) => {
      conns++;
      ws.onMessage((m) => {
        if (typeof m !== "string" || JSON.parse(m).type !== "attach") return;
        ws.send(Buffer.from("\x1bcson satır\r\n"));
        ws.send(JSON.stringify({ type: "exit", exit_code: 7 }));
        void ws.close();
      });
    });
    await open(page);
    await expect(page.getByText("Süreç çıktı · çıkış kodu 7")).toBeVisible();
    await page.waitForTimeout(2000);
    expect(conns).toBe(1);
  });
});

// --- gerçek daemon (P5 PTY çekirdeği, gerçek pwsh) ---
const pyCandidates = [process.env.MASA_PYTHON ?? "", resolve("../.venv/Scripts/python.exe"), resolve("../../../../.venv/Scripts/python.exe")];
const PYTHON = pyCandidates.find((p) => p && existsSync(p)) ?? "python";
const DAEMON_SRC = resolve("../daemon/src");

test.describe("gerçek daemon", () => {
  test.describe.configure({ mode: "serial" });
  let proc: ChildProcess | null = null;
  let root = "";
  let info: { port: number; token: string } = { port: 0, token: "" };

  test.beforeAll(async () => {
    root = mkdtempSync(join(tmpdir(), "masa-p6-"));
    for (const d of ["vault", "code"]) mkdirSync(join(root, d));
    writeFileSync(join(root, "masa.toml"),
      '[paths]\nvault_root = "vault"\ncode_root = "code"\ndata_dir = "data"\n'
      + '[profiles.pwsh]\ncommand = "pwsh"\nargs = ["-NoLogo", "-NoProfile"]\n', "utf8");
    const port = await freePort();
    proc = spawn(PYTHON, [...DAEMON_RUN, "--root", root, "--port", String(port)], { cwd: DAEMON_SRC, stdio: "ignore" });
    const json = join(root, "data", "runtime", "daemon.json");
    const deadline = Date.now() + 30_000;
    while (!existsSync(json)) {
      if (proc.exitCode !== null) throw new Error(`daemon çıktı (kod ${proc.exitCode}), port ${port}`);
      if (Date.now() > deadline) throw new Error("daemon hazır olmadı");
      await new Promise((r) => setTimeout(r, 100));
    }
    info = JSON.parse(readFileSync(json, "utf8"));
  });

  test.afterAll(() => {
    if (proc?.pid) spawnSync("taskkill", ["/F", "/T", "/PID", String(proc.pid)]);
    try { rmSync(root, { recursive: true, force: true }); } catch { /* daemon dosyayı bırakınca silinir */ }
  });

  test("PowerShell açılır, Türkçe echo, Ctrl+C, boyut, çıkış", async ({ page }) => {
    test.setTimeout(120_000);
    await skipFirstSetup(page);
    await open(page, info.port, info.token, "#/");
    await (await baslatPenceresi(page)).getByRole("button", { name: /PowerShell/ }).click();
    await expect(page.locator(".xterm-box:not([hidden]) .xterm")).toBeVisible();
    await expect.poll(() => screenText(page), { timeout: 30_000 }).toMatch(/PS .*>/);
    await focusTerm(page);
    await page.keyboard.type('echo "merhaba ğüşiöç İ ı"');
    await page.keyboard.press("Enter");
    await expect.poll(async () => (await screenText(page)).split("\n").some((l) => l.trim() === "merhaba ğüşiöç İ ı"), { timeout: 20_000 }).toBe(true);
    await shot(page, "p6-5-gercek-daemon-dolu");

    // Ctrl+C çalışan komutu keser
    await page.keyboard.type("Start-Sleep 60");
    await page.keyboard.press("Enter");
    await page.waitForTimeout(800);
    const prompts = async () => ((await screenText(page)).match(/PS .*?>/g) ?? []).length;
    const before = await prompts();
    await page.keyboard.press("Control+c");
    await expect.poll(prompts, { timeout: 10_000 }).toBeGreaterThan(before); // uyku kesildi, istem döndü
    await page.keyboard.type("Write-Output ('KES'+'ILDI')");
    await page.keyboard.press("Enter");
    await expect.poll(() => screenText(page), { timeout: 10_000 }).toContain("KESILDI");

    // boyutlandırma daemon'a gidiyor: pwsh pencere genişliği xterm sütunlarına eşit
    await page.setViewportSize({ width: 1100, height: 760 });
    await page.waitForTimeout(500);
    const size = await termSize(page);
    await page.keyboard.type("Write-Output ('W='+$Host.UI.RawUI.WindowSize.Width)");
    await page.keyboard.press("Enter");
    await expect.poll(() => screenText(page), { timeout: 10_000 }).toContain(`W=${size!.cols}`);

    // çıkış durumu
    await page.keyboard.type("exit 0");
    await page.keyboard.press("Enter");
    await expect(page.getByText(/Süreç çıktı · çıkış kodu 0/)).toBeVisible({ timeout: 15_000 });
    await shot(page, "p6-6-gercek-daemon-cikis");
  });
});
