// P6b: terminal bölme, sekme adı, düzen saklama/geri yükleme. Sahte daemon (düzen kayıtlı ayardan gelir; kontrol soketi
// araya girilip settings.set kaydedilir) ve gerçek daemon (gerçek pwsh, bölme açar, sayfa yenilenince düzen döner).
import { spawn, spawnSync } from "node:child_process";
import type { ChildProcess } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";
import { DAEMON_RUN, skipFirstSetup } from "./daemonRun";
import { freePort } from "./freePort";
import { baslatPenceresi } from "./baslatPenceresi";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const KEY = "terminal_layout";
const open = (page: Page, port = MOCK_PORT, token = MOCK_TOKEN, hash = "#/terminaller") =>
  page.goto(`/?port=${port}&token=${token}${hash}`);
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

type Frame = { id?: string; cmd?: string; data?: Record<string, unknown> };
/** Kontrol soketine araya girer: snapshot'a ayar katar, settings.set ve terminal.close'u kaydeder/yanıtlar, gerisini sahte daemon'a bırakır. */
async function routeControl(page: Page, settings: Record<string, unknown>) {
  const sets: { key: string; value: unknown }[] = [];
  const closed: string[] = [];
  await page.routeWebSocket(/\/ws\/control/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => {
      const f: Frame = typeof m === "string" ? JSON.parse(m) : {};
      if (f.cmd === "settings.set") { sets.push(f.data as { key: string; value: unknown }); ws.send(JSON.stringify({ v: 1, id: f.id, ok: true, data: {} })); }
      else if (f.cmd === "terminal.close") { closed.push(String(f.data?.id)); ws.send(JSON.stringify({ v: 1, id: f.id, ok: true, data: {} })); }
      else server.send(m);
    });
    server.onMessage((m) => {
      if (typeof m === "string") {
        const f = JSON.parse(m);
        if (f.ok && f.data && Array.isArray(f.data.terminals) && f.data.settings) {
          f.data.settings = { ...f.data.settings, ...settings };
          ws.send(JSON.stringify(f));
          return;
        }
      }
      ws.send(m);
    });
  });
  return { sets, closed, last: () => sets.filter((s) => s.key === KEY).at(-1)?.value as { tabs: { id: string; name: string; dir: string; panes: string[]; focus: string }[] } | undefined };
}

const SPLIT = { tabs: [{ id: "A", name: "Derleme", dir: "cols", panes: ["t1", "t2"], focus: "t1" }] };
const tabs = (page: Page) => page.getByRole("tablist", { name: "Açık terminaller" }).getByRole("tab");
const liveTerms = (page: Page) => page.evaluate(() => [...((window as unknown as { __masaTerms?: Map<string, unknown> }).__masaTerms?.keys() ?? [])].sort());
const panes = (page: Page) => page.locator(".pane-grid:not([hidden]) .pane");
const box = async (page: Page, id: string) => (await page.locator(`.pane[data-pane="${id}"]`).boundingBox())!;
const sizeOf = (page: Page, id: string) => page.evaluate((i) => {
  const t = (window as unknown as { __masaTerms?: Map<string, { cols: number; rows: number }> }).__masaTerms?.get(i);
  return t ? { cols: t.cols, rows: t.rows } : null;
}, id);

test.use({ viewport: { width: 1440, height: 900 } });

test.describe("sahte daemon: kayıtlı düzen", () => {
  test("bölmeli sekme geri yüklenir; odak, kapatma, sızıntı, ayrı resize", async ({ page }) => {
    const resizes: Record<string, { cols: number; rows: number }[]> = {};
    page.on("websocket", (ws) => {
      const id = /\/ws\/term\/(.+)$/.exec(ws.url())?.[1];
      if (!id) return;
      ws.on("framesent", (f) => { if (typeof f.payload === "string" && f.payload.includes('"resize"')) (resizes[id] ??= []).push(JSON.parse(f.payload)); });
    });
    const ctl = await routeControl(page, { [KEY]: SPLIT });
    await open(page);
    // t1+t2 tek sekme "Derleme", t3 ve t4 kendi sekmesi
    await expect(tabs(page)).toHaveCount(3);
    await expect(tabs(page).first()).toHaveText("Derleme");
    await expect(panes(page)).toHaveCount(2);
    await expect.poll(() => liveTerms(page)).toEqual(["t1", "t2"]);
    const [a, b] = [await box(page, "t1"), await box(page, "t2")];
    expect(Math.abs(a.y - b.y)).toBeLessThan(2); // yan yana
    expect(b.x).toBeGreaterThan(a.x + a.width - 2);
    expect(a.width).toBeGreaterThan(300);
    await expect.poll(async () => (await sizeOf(page, "t1"))?.cols ?? 0).toBeGreaterThan(30);
    // her bölme kendi boyutunu ayrı yollar, ≥1
    const s1 = (await sizeOf(page, "t1"))!, s2 = (await sizeOf(page, "t2"))!;
    expect(s1.cols).toBeGreaterThanOrEqual(1); expect(s2.rows).toBeGreaterThanOrEqual(1);
    await shot(page, "p6b-1-bolme-yan-yana");

    // odak: t1 odaklı; t2'ye tıkla, klavye odağı geçer ve kayıt güncellenir
    await expect(page.locator('.pane[data-pane="t1"]')).toHaveAttribute("data-focus", "true");
    await page.locator('.pane[data-pane="t2"] .xterm-host').click({ position: { x: 40, y: 40 } });
    await expect(page.locator('.pane[data-pane="t2"]')).toHaveAttribute("data-focus", "true");
    await expect.poll(() => ctl.last()?.tabs[0].focus).toBe("t2");
    await page.keyboard.press("Control+Shift+ArrowLeft");
    await expect(page.locator('.pane[data-pane="t1"]')).toHaveAttribute("data-focus", "true");
    await page.keyboard.press("Control+Shift+ArrowRight");
    await expect(page.locator('.pane[data-pane="t2"]')).toHaveAttribute("data-focus", "true");

    // bölmeyi kapat: sekme kalır, xterm+soket bırakılır
    await page.locator('.pane[data-pane="t2"]').hover();
    await page.locator('.pane[data-pane="t2"] .pane-close').click();
    await page.locator(".term-close-dialog").getByRole("button", { name: "Kapat", exact: true }).click(); // v0.3: canlı ajan kapatma onayı
    await expect(panes(page)).toHaveCount(1);
    await expect(tabs(page)).toHaveCount(3);
    expect(ctl.closed).toEqual(["t2"]);
    await expect.poll(() => liveTerms(page)).toEqual(["t1"]);
    // son bölme kapanınca sekme kapanır
    await page.keyboard.press("Control+Shift+W");
    await page.locator(".term-close-dialog").getByRole("button", { name: "Kapat", exact: true }).click(); // v0.3: canlı ajan kapatma onayı
    await expect(tabs(page)).toHaveCount(2);
    expect(ctl.closed).toEqual(["t2", "t1"]);
  });

  test("her bölmenin pencere başlığı var: ad ve × hep görünür, başlık sürüklenince bölmeler yer değiştirir", async ({ page }) => {
    await routeControl(page, { [KEY]: SPLIT });
    await open(page);
    await expect(panes(page)).toHaveCount(2);
    for (const id of ["t1", "t2"]) {
      const pane = page.locator(`.pane[data-pane="${id}"]`);
      await expect(pane.locator(".pane-name")).not.toBeEmpty();
      await expect(pane.locator(".pane-close")).toBeVisible();
    }
    const [a, b] = [await box(page, "t1"), await box(page, "t2")];
    const bar = (await page.locator('.pane[data-pane="t1"] .pane-name').boundingBox())!;
    await page.mouse.move(bar.x + 5, bar.y + 5);
    await page.mouse.down();
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 6 });
    await expect(page.locator(".pane-drop")).toBeVisible();
    await page.mouse.up();
    await expect(page.locator(".pane-drop")).toHaveCount(0);
    await expect.poll(async () => Math.round((await box(page, "t1")).x)).toBe(Math.round(b.x));
    expect(Math.round((await box(page, "t2")).x)).toBe(Math.round(a.x));

    // Ekranı kapla: öteki bölme gizlenir ama kapanmaz; aynı düğme eski düzene döner.
    const t2 = page.locator('.pane[data-pane="t2"]');
    await t2.getByRole("button", { name: "Ekranı kapla" }).click();
    await expect(page.locator('.pane[data-pane="t1"]')).toBeHidden();
    expect((await box(page, "t2")).width).toBeGreaterThan(a.width * 1.8);
    await t2.getByRole("button", { name: "Eski boyuta dön" }).click();
    await expect(page.locator('.pane[data-pane="t1"]')).toBeVisible();
    await expect(panes(page)).toHaveCount(2);
  });

  test("başlıkta ok tuşu bölmeyi taşır ve odak başlıkta kalır: art arda basılabilir", async ({ page }) => {
    await routeControl(page, { [KEY]: SPLIT });
    await open(page);
    await expect(panes(page)).toHaveCount(2);
    const [a, b] = [await box(page, "t1"), await box(page, "t2")];
    const at = () => page.evaluate(() => { const e = document.activeElement; return e?.classList.contains("pane-grip") ? e.closest(".pane")?.getAttribute("data-pane") : null; });
    await page.locator('.pane[data-pane="t1"] .pane-grip').focus();
    await page.keyboard.press("ArrowRight");
    await expect.poll(async () => Math.round((await box(page, "t1")).x)).toBe(Math.round(b.x));
    expect(await at()).toBe("t1");
    await page.keyboard.press("ArrowLeft");
    await expect.poll(async () => Math.round((await box(page, "t1")).x)).toBe(Math.round(a.x));
    expect(await at()).toBe("t1");
    // Öteki bölmenin başlığına klavyeyle geçince odak terminale kaçmaz; fareyle tıklamak ise yazmayı kesmez.
    await page.locator('.pane[data-pane="t2"] .pane-grip').focus();
    await expect(page.locator('.pane[data-pane="t2"]')).toHaveAttribute("data-focus", "true");
    await page.waitForTimeout(150);
    expect(await at()).toBe("t2");
    await page.locator('.pane[data-pane="t1"] .pane-name').click();
    await expect.poll(() => page.evaluate(() => document.activeElement?.closest(".xterm")?.closest(".pane")?.getAttribute("data-pane"))).toBe("t1");
    await page.locator('.pane[data-pane="t1"] .pane-name').click();
    expect(await page.evaluate(() => !!document.activeElement?.closest(".xterm"))).toBe(true);
  });

  test("uygulama yeniden açılınca tarayıcı bölmesi sekmeleriyle eski yerine ve boyutuna döner", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("masa.tarayici_bolmeler", JSON.stringify([{ id: "p4", active: "p5",
      tabs: [{ id: "p4", url: "https://a.example.com/", title: "Bir" }, { id: "p5", url: "https://b.example.com/", title: "İki" }] }])));
    await routeControl(page, { [KEY]: { tabs: [{ id: "A", name: "İş", dir: "cols", panes: ["t1", "page:p4"], focus: "t1", shape: { d: "cols", r: 0.7, a: 0, b: 0 } }] } });
    await open(page);
    await expect(page.locator(".pane-browser .browser-tab-item")).toHaveCount(2);
    const [t, b] = [await box(page, "t1"), await box(page, "page:p4")];
    expect(b.x).toBeGreaterThan(t.x + t.width - 2);
    expect(Math.round((t.width / (t.width + b.width)) * 10)).toBe(7);
  });

  test("900 px: iki bölme okunaklı, alt alta düzen de çalışır", async ({ page }) => {
    await routeControl(page, { [KEY]: SPLIT });
    await page.setViewportSize({ width: 900, height: 800 });
    await open(page);
    await expect(panes(page)).toHaveCount(2);
    await expect.poll(async () => (await sizeOf(page, "t2"))?.cols ?? 0).toBeGreaterThan(25);
    const tasma = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(tasma).toBeLessThanOrEqual(0);
    await shot(page, "p6b-2-bolme-900");
    await page.close();

    const p2 = await page.context().newPage();
    await routeControl(p2, { [KEY]: { tabs: [{ ...SPLIT.tabs[0], dir: "rows" }] } });
    await p2.setViewportSize({ width: 900, height: 800 });
    await open(p2);
    await expect(panes(p2)).toHaveCount(2);
    const [a, b] = [await box(p2, "t1"), await box(p2, "t2")];
    expect(Math.abs(a.x - b.x)).toBeLessThan(2); // alt alta
    expect(b.y).toBeGreaterThan(a.y + a.height - 2);
    await expect.poll(async () => (await sizeOf(p2, "t2"))?.rows ?? 0).toBeGreaterThanOrEqual(5);
    await shot(p2, "p6b-3-bolme-alt-alta");
  });

  test("bozuk ve bayat kayıt çökertmez; var olmayan terminal sessizce atlanır", async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    const bayat = { tabs: [{ id: "x", name: "Hayalet", dir: "cols", panes: ["yok1", "yok2"], focus: "yok1" }, { id: "y", name: "Kalan", dir: "rows", panes: ["yok3", "t3"], focus: "yok3" }, 7, null] };
    await routeControl(page, { [KEY]: bayat });
    await open(page);
    await expect(tabs(page)).toHaveCount(4); // Kalan(t3) + t1 + t2 + t4
    await expect(tabs(page).first()).toHaveText("Kalan");
    for (const bad of ["bozuk", 42, [1, 2], { tabs: "x" }]) {
      const p = await page.context().newPage();
      await routeControl(p, { [KEY]: bad });
      p.on("pageerror", (e) => errors.push(e.message));
      await open(p);
      await expect(tabs(p)).toHaveCount(4);
      await p.close();
    }
    expect(errors).toEqual([]);
  });

  test("çift tıkla ad ver: Enter kaydeder, Esc iptal, boş ad eskisini korur, uzun ad kırpılır, HTML basılmaz", async ({ page }) => {
    const ctl = await routeControl(page, {});
    await open(page);
    const first = tabs(page).first();
    const old = (await first.textContent())!;
    const edit = page.getByRole("textbox", { name: "Sekme adı" });
    // Esc: iptal
    await first.dblclick();
    await edit.fill("vazgeçilen");
    await page.keyboard.press("Escape");
    await expect(edit).toHaveCount(0);
    await expect(tabs(page).first()).toHaveText(old);
    expect(ctl.sets.length).toBe(0);
    // boş ad: eski ad
    await first.dblclick();
    await edit.fill("   ");
    await page.keyboard.press("Enter");
    await expect(tabs(page).first()).toHaveText(old);
    // Enter: kaydeder, düzen saklanır
    await tabs(page).first().dblclick();
    await expect(edit).toBeFocused();
    await edit.fill("Derleme ğüş");
    await page.keyboard.press("Enter");
    await expect(tabs(page).first()).toHaveText("Derleme ğüş");
    await expect.poll(() => ctl.last()?.tabs[0].name).toBe("Derleme ğüş");
    // uzun ad kırpılır
    await tabs(page).first().dblclick();
    await edit.fill("u".repeat(300));
    await page.keyboard.press("Enter");
    await expect.poll(() => ctl.last()?.tabs[0].name.length).toBe(40);
    // HTML basılmaz
    await tabs(page).first().dblclick();
    await edit.fill("<b id=\"x\">kalın</b>");
    await page.keyboard.press("Enter");
    await expect(page.locator("#x")).toHaveCount(0);
    await expect(tabs(page).first()).toHaveText('<b id="x">kalın</b>');
    await shot(page, "p6b-4-sekme-adi");
  });
});

test.describe("sahte daemon: bölme kapanınca odak", () => {
  test("odaklı olmayan bölme kapanınca klavye odağı kalan xterm'e döner (body'de kalmaz)", async ({ page }) => {
    await routeControl(page, { [KEY]: SPLIT });
    await open(page);
    await expect(panes(page)).toHaveCount(2);
    await expect(page.locator('.pane[data-pane="t1"]')).toHaveAttribute("data-focus", "true");
    await expect.poll(() => page.evaluate(() => document.activeElement?.closest(".pane")?.getAttribute("data-pane"))).toBe("t1");
    // odak kalan bölmede zaten "focused" (prop değişmez); klavye odağı dışarıda: yalnız bölme sayısı değişimi odağı geri verir
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    expect(await page.evaluate(() => document.activeElement?.closest(".pane"))).toBeNull();
    await page.locator('.pane[data-pane="t2"] .pane-close').dispatchEvent("click"); // fare basışı olmadan: odak t2'ye kaymaz
    await page.locator(".term-close-dialog").getByRole("button", { name: "Kapat", exact: true }).click(); // v0.3: canlı ajan kapatma onayı
    await expect(panes(page)).toHaveCount(1);
    await expect(page.locator('.pane[data-pane="t1"]')).toHaveAttribute("data-focus", "true");
    await expect.poll(() => page.evaluate(() => document.activeElement?.closest(".pane")?.getAttribute("data-pane"))).toBe("t1");
  });
});

// --- gerçek daemon ---
const pyCandidates = [process.env.MASA_PYTHON ?? "", resolve("../.venv/Scripts/python.exe"), resolve("../../../../.venv/Scripts/python.exe")];
const PYTHON = pyCandidates.find((p) => p && existsSync(p)) ?? "python";
const DAEMON_SRC = resolve("../daemon/src");

test.describe("gerçek daemon: bölme ve düzen geri yükleme", () => {
  test.describe.configure({ mode: "serial" });
  let proc: ChildProcess | null = null;
  let root = "";
  let info: { port: number; token: string } = { port: 0, token: "" };

  test.beforeAll(async () => {
    root = mkdtempSync(join(tmpdir(), "masa-p6b-"));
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

  test("böl, her bölmede yaz, adlandır, sayfayı yenile: düzen döner; kapat", async ({ page }) => {
    test.setTimeout(150_000);
    await skipFirstSetup(page);
    await open(page, info.port, info.token, "#/");
    await (await baslatPenceresi(page)).getByRole("button", { name: /PowerShell/ }).click();
    await expect(panes(page)).toHaveCount(1);
    await expect.poll(async () => (await liveTerms(page)).length).toBe(1);
    // yan yana böl, sonra alt alta böl (3 bölme; yerlerini Purrdesk seçer)
    await page.getByRole("button", { name: "Bölme ekle" }).click();
    await expect(panes(page)).toHaveCount(2);
    await expect.poll(async () => (await liveTerms(page)).length).toBe(2);
    await expect(tabs(page)).toHaveCount(1);
    const ids = await liveTerms(page) as string[];
    const text = (id: string) => page.evaluate((i) => {
      const t = (window as unknown as { __masaTerms?: Map<string, { buffer: { active: { length: number; getLine(n: number): { translateToString(t: boolean): string } | undefined } } }> }).__masaTerms?.get(i);
      if (!t) return "";
      const b = t.buffer.active; const out: string[] = [];
      for (let n = 0; n < b.length; n++) out.push(b.getLine(n)?.translateToString(true) ?? "");
      return out.join("\n");
    }, id);
    for (const id of ids) await expect.poll(() => text(id), { timeout: 30_000 }).toMatch(/PS .*>/);
    // yeni bölme odaklı: yazılan yalnız onda görünür
    const focused = await page.locator(".pane[data-focus=true]").getAttribute("data-pane");
    const other = ids.find((i) => i !== focused)!;
    await page.keyboard.type("Write-Output ('ODAK'+'A')");
    await page.keyboard.press("Enter");
    await expect.poll(() => text(focused!), { timeout: 15_000 }).toContain("ODAKA");
    expect(await text(other)).not.toContain("ODAKA");
    // diğer bölmeye geç, orada yaz
    await page.locator(`.pane[data-pane="${other}"] .xterm-host`).click({ position: { x: 40, y: 40 } });
    await page.keyboard.type("Write-Output ('ODAK'+'B')");
    await page.keyboard.press("Enter");
    await expect.poll(() => text(other), { timeout: 15_000 }).toContain("ODAKB");
    // her bölme ayrı boyut: pwsh pencere genişliği o bölmenin sütunlarına eşit
    const sz = (await page.evaluate((i) => {
      const t = (window as unknown as { __masaTerms?: Map<string, { cols: number }> }).__masaTerms?.get(i);
      return t?.cols ?? 0;
    }, other));
    await page.keyboard.type("Write-Output ('W='+$Host.UI.RawUI.WindowSize.Width)");
    await page.keyboard.press("Enter");
    await expect.poll(() => text(other), { timeout: 15_000 }).toContain(`W=${sz}`);
    await shot(page, "p6b-5-gercek-bolme");

    // ad ver
    await tabs(page).first().dblclick();
    await page.getByRole("textbox", { name: "Sekme adı" }).fill("İş masası");
    await page.keyboard.press("Enter");
    await expect(tabs(page).first()).toHaveText("İş masası");
    // ikinci sekme + üçüncü bölme alt alta
    await page.getByRole("button", { name: "Bölme ekle" }).click();
    await expect(panes(page)).toHaveCount(3);
    await expect(page.locator(".pane-grid:not([hidden]) .pane-divider")).toHaveCount(2);
    await page.waitForTimeout(800); // settings.set gitsin

    // sayfayı yenile: düzen (ad, 3 bölme, yön) daemon ayarından döner
    await open(page, info.port, info.token, "#/terminaller");
    await expect(tabs(page)).toHaveCount(1);
    await expect(tabs(page).first()).toHaveText("İş masası");
    await expect(panes(page)).toHaveCount(3);
    await expect(page.locator(".pane-grid:not([hidden]) .pane-divider")).toHaveCount(2);
    await expect.poll(async () => (await liveTerms(page)).length).toBe(3);
    await shot(page, "p6b-6-geri-yuklendi");

    // bölmeleri kapat: 2 kalır, sekme durur; hepsi kapanınca sekme kapanır
    await page.locator(".pane").first().hover();
    await page.locator(".pane .pane-close").first().click();
    await expect(panes(page)).toHaveCount(2);
    await expect(tabs(page)).toHaveCount(1);
    await expect.poll(async () => (await liveTerms(page)).length).toBe(2);
    await page.getByRole("button", { name: /İş masası sekmesini kapat/ }).click();
    await expect(tabs(page)).toHaveCount(0);
    await expect.poll(async () => (await liveTerms(page)).length).toBe(0);
  });
});
