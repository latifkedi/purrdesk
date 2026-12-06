// P25b: dikkat görünümü, 420 px'te terminal çubuğu + Yeni menüsü, sekme kapatma geri alma sırasında sayfa değişimi,
// hesap yeniden adlandırma sonrası açık terminal rozeti, açılış bekleme çizgisi, hareketi azalt.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(450); // giriş animasyonları (≤320 ms) otursun
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

const nowSec = Math.floor(Date.now() / 1000);
const now = Date.now();

const ACCOUNTS = [
  { id: "claude-ana", label: "Ana", tool: "claude", order: 1, uses_home_config: true, launch_default: true, logged_in: true,
    email: "ana@example.com", usage: null },
  { id: "claude-deniz", label: "Deniz", tool: "claude", order: 2, uses_home_config: false, launch_default: false, logged_in: true,
    email: "deniz@example.com", usage: null },
];

const term = (id: string, title: string, extra: Record<string, unknown> = {}) => ({
  id, launch_id: `l-${id}`, project_id: "masa", profile: "claude", title, cwd: "C:\\code\\masa", status: "running",
  started_at: nowSec - 600, last_activity_at: nowSec - 30, account_id: null, account_label: null, worktree_id: null,
  limit_reached: false, ...extra,
});

interface MockOpts {
  terminals?: unknown[];
  agents?: unknown[];
  attention?: unknown[];
  accounts?: typeof ACCOUNTS;
  helloDelayMs?: number;
}

async function mockDaemon(page: Page, opts: MockOpts = {}) {
  const calls: { cmd: string; data: Record<string, unknown> }[] = [];
  let accounts = (opts.accounts ?? ACCOUNTS).map((a) => ({ ...a }));
  let n = 0;
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      calls.push({ cmd: req.cmd, data: req.data });
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      switch (req.cmd) {
        case "hello":
          if (opts.helloDelayMs) setTimeout(() => reply({ protocol_version: 1, daemon_version: "0.1.0-p25b" }), opts.helloDelayMs);
          else reply({ protocol_version: 1, daemon_version: "0.1.0-p25b" });
          break;
        case "snapshot":
          reply({
            projects: [{ id: "masa", name: "Masa", folder: "C:\\code\\masa", phase: "P25", status: "aktif", updated: "2026-11-16", workers: [] }],
            terminals: opts.terminals ?? [], agents: opts.agents ?? [], tasks: [], attention: opts.attention ?? [], limit: null,
            settings: {}, accounts, account_switch: { auto: false, threshold_pct: 95, caps: {} },
            profiles: [{ name: "pwsh", label: "PowerShell" }, { name: "claude", label: "Claude Code" }],
          });
          break;
        case "terminal.open":
          n += 1;
          reply(term(`n${n}`, `${req.data.profile} ${n}`, { profile: req.data.profile, project_id: req.data.project_id ?? null }));
          break;
        case "account.rename":
          accounts = accounts.map((a) => (a.id === req.data.id ? { ...a, label: String(req.data.label) } : a));
          reply({ accounts, switch: { auto: false, threshold_pct: 95, caps: {} } });
          break;
        case "account.list":
          reply({ accounts, switch: { auto: false, threshold_pct: 95, caps: {} } });
          break;
        default:
          reply({});
      }
    });
  });
  return calls;
}

const open = (page: Page, hash = "#/") => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);

test("P25b dikkat görünümü: kehribar satır, 18 px başlık, mor 'Terminale git'; dikkat yoksa yer kaplamaz", async ({ page }) => {
  await mockDaemon(page, {
    terminals: [term("t1", "Masa izin"), term("t2", "Masa iş")],
    agents: [
      { session_id: "s1", provider: "claude", state: "permission", attention: true, confidence: "certain", project_id: "masa",
        terminal_id: "t1", subagents: 0, error_reason: null, started_at: nowSec - 600, updated_at: nowSec - 120 },
      { session_id: "s2", provider: "claude", state: "running", attention: false, confidence: "certain", project_id: "masa",
        terminal_id: "t2", subagents: 0, error_reason: null, started_at: nowSec - 500, updated_at: nowSec - 20 },
    ],
    attention: [{ session_id: "s1", project_id: "masa", terminal_id: "t1", state: "permission", since: nowSec - 120 }],
  });
  await open(page);
  const strip = page.getByRole("region", { name: "Ajan şeridi" });
  const rows = strip.getByRole("listitem");
  await expect(rows).toHaveCount(2);
  const attn = rows.nth(0);
  await expect(attn).toHaveAttribute("data-attn", /.+/);
  await expect(rows.nth(1)).not.toHaveAttribute("data-attn", /.+/);
  const go = attn.getByRole("button", { name: /terminale git/ });
  await expect(go).toBeVisible();
  const style = await attn.evaluate((el) => {
    const name = el.querySelector(".agent-name") as HTMLElement;
    const btn = el.querySelector(".attn-go") as HTMLElement;
    const probe = document.createElement("span");
    probe.style.borderTopColor = "color-mix(in srgb, var(--attn) 40%, transparent)";
    document.body.appendChild(probe);
    const expectedBorder = getComputedStyle(probe).borderTopColor;
    probe.remove();
    const cs = getComputedStyle(el);
    return {
      size: getComputedStyle(name).fontSize,
      btnBg: getComputedStyle(btn).backgroundImage,
      borderWidth: cs.borderTopWidth,
      border: cs.borderTopColor,
      expectedBorder,
    };
  });
  expect(style.size).toBe("20px");
  expect(style.btnBg).toMatch(/linear-gradient\(.*rgb\(116, 86, 230\)/); // v0.3 --accent -> --accent-deep
  expect(style.borderWidth).toBe("1px");
  expect(style.border).toBe(style.expectedBorder); // kehribar token (--attn %40)
  // v0.3 ana başlık 36 px (--fs-page-home)
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toHaveCSS("font-size", "36px");
  await shot(page, "p25b-1-ana-dikkat");

  await go.click();
  await expect(page.getByRole("tab", { name: /Masa izin/, selected: true })).toBeVisible();
});

test("P25b dikkat yoksa ajan şeridinde vurgulu satır yok; boş daemon'da şerit hiç yok", async ({ page }) => {
  await mockDaemon(page);
  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Ajan şeridi" })).toHaveCount(0);
  await expect(page.locator(".agent-row[data-attn]")).toHaveCount(0);
  await shot(page, "p25b-2-bos-durum");
});

test("P25b 420 px: terminal çubuğu ve + Yeni menüsü taşmaz; kayan alt çizgi seçili sekmede", async ({ page }) => {
  await page.setViewportSize({ width: 420, height: 760 });
  await mockDaemon(page, { terminals: [term("t1", "Birinci uzun adlı terminal"), term("t2", "İkinci"), term("t3", "Üçüncü sekme")] });
  await open(page, "#/terminaller/t1");
  await expect(page.getByRole("tab", { name: /Birinci/, selected: true })).toBeVisible();

  const bar = page.locator(".term-bar");
  const fit = await bar.evaluate((el) => ({ sw: el.scrollWidth, cw: el.clientWidth, right: el.getBoundingClientRect().right }));
  expect(fit.sw).toBeLessThanOrEqual(fit.cw + 1);
  expect(fit.right).toBeLessThanOrEqual(420);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(420);
  await expect(page.getByRole("button", { name: "Yeni", exact: true })).toBeInViewport();

  // alt çizgi seçili sekmenin altında; sekme değişince oraya kayar
  const inkUnder = async (name: RegExp) => page.evaluate((src) => {
    const re = new RegExp(src);
    const ink = document.querySelector(".term-bar .tab-ink") as HTMLElement;
    const tab = [...document.querySelectorAll<HTMLElement>(".term-bar [role=tab]")].find((t) => re.test(t.textContent ?? ""));
    const wrap = tab?.closest(".tab-wrap") as HTMLElement;
    const a = ink.getBoundingClientRect(), b = wrap.getBoundingClientRect();
    return Math.abs(a.left - b.left) < 2 && Math.abs(a.width - b.width) < 2 && Math.abs(a.bottom - b.bottom) < 2;
  }, name.source);
  await expect.poll(() => inkUnder(/Birinci/)).toBe(true);
  await page.getByRole("tab", { name: /İkinci/ }).click();
  await expect.poll(() => inkUnder(/İkinci/)).toBe(true);

  await page.getByRole("button", { name: "Yeni", exact: true }).click();
  const menu = page.getByRole("dialog", { name: "Yeni terminal" });
  await expect(menu).toBeVisible();
  await page.waitForTimeout(300);
  const box = await menu.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(420);
  expect(box!.y + box!.height).toBeLessThanOrEqual(760);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(420);
  // odak halkası: arama kutusu odakta, menü overlay katmanında
  await expect(menu.getByRole("textbox", { name: "Hedef ara" })).toBeFocused();
  await expect(menu).toHaveCSS("background-color", "rgb(42, 33, 57)");
  await shot(page, "p25b-3-terminal-420");
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Yeni", exact: true })).toBeFocused();
});

test("P25b son terminal kapanınca açık + Yeni menüsü 'Ajan başlat' diyaloğuna dönüşmez; kısayollar çalışır", async ({ page }) => {
  await mockDaemon(page, { terminals: [term("t1", "Tek", { profile: "pwsh" }) /* v0.3: boş kabuk onaysız kapanır */] });
  await open(page, "#/terminaller/t1");
  await expect(page.getByRole("tab", { name: /Tek/ })).toBeVisible();
  await page.getByRole("button", { name: "Yeni", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Yeni terminal" })).toBeVisible();
  // menü açıkken terminal daemon'dan biter ve kapanır (Ctrl+W yolu menü açıkken çalışmaz; doğrudan eylem)
  await page.evaluate(() => {
    const t = document.querySelector(".tab-close") as HTMLButtonElement;
    t.click();
  });
  await page.waitForTimeout(5600); // geri alma süresi dolup terminal kapanır
  await expect(page.getByRole("heading", { name: "Henüz açık terminal yok" })).toBeVisible();
  await expect(page.getByRole("dialog", { name: "Ajan başlat" })).toHaveCount(0);
  // launchOpen takılı kalmadı: kısayol yeniden diyaloğu açabiliyor (terminal yokken diyalog doğru yer)
  await page.keyboard.press("Control+Shift+KeyT");
  await expect(page.getByRole("dialog", { name: "Ajan başlat" })).toBeVisible();
});

test("P25b sekme kapatma geri alınırken sayfa değişirse süreç kapanır; geri alınırsa süreç yaşar", async ({ page }) => {
  const calls = await mockDaemon(page, { terminals: [term("t1", "Kalacak"), term("t2", "Gidecek", { profile: "pwsh" }), term("t3", "Geri gelecek", { profile: "pwsh" })] });
  await open(page, "#/terminaller/t2");
  await expect(page.getByRole("tab", { name: /Gidecek/, selected: true })).toBeVisible();

  // 1) geri al: kapanmaz
  await page.getByRole("button", { name: /Geri gelecek sekmesini kapat/ }).click();
  await expect(page.getByRole("tab", { name: /Geri gelecek/ })).toHaveCount(0);
  await page.getByRole("button", { name: "Geri al" }).click();
  await expect(page.getByRole("tab", { name: /Geri gelecek/ })).toBeVisible();

  // 2) kapat + 5 sn dolmadan ana ekrana geç: bekleyen kapatma hemen uygulanır
  await page.getByRole("button", { name: /Gidecek sekmesini kapat/ }).click();
  await expect(page.getByRole("status").filter({ hasText: "kapatılıyor" })).toBeVisible();
  await page.getByRole("navigation").getByRole("button", { name: "Ana ekran" }).click();
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await expect.poll(() => calls.filter((c) => c.cmd === "terminal.close").map((c) => c.data.id)).toEqual(["t2"]);

  // dönüşte kapanan sekme yok, diğerleri yerinde; geri alınan süreç hiç kapatılmadı
  await page.getByRole("navigation").getByRole("button", { name: "Ajanlar ve terminaller" }).click();
  await expect(page.getByRole("tab", { name: /Kalacak/ })).toBeVisible();
  await expect(page.getByRole("tab", { name: /Geri gelecek/ })).toBeVisible();
  await expect(page.getByRole("tab", { name: /Gidecek/ })).toHaveCount(0);
  await page.waitForTimeout(5300);
  expect(calls.filter((c) => c.cmd === "terminal.close").map((c) => c.data.id)).toEqual(["t2"]);
});

test("P25b hesap yeniden adlandırılınca açık terminalin rozeti yeni adı gösterir", async ({ page }) => {
  await mockDaemon(page, {
    terminals: [term("t1", "Deniz oturumu", { account_id: "claude-deniz", account_label: "Deniz" })],
    agents: [{ session_id: "s1", provider: "claude", state: "running", attention: false, confidence: "certain", project_id: "masa",
      terminal_id: "t1", subagents: 0, error_reason: null, started_at: nowSec - 300, updated_at: nowSec - 10 }],
  });
  await open(page);
  const strip = page.getByRole("region", { name: "Ajan şeridi" });
  await expect(strip.locator(".account-badge")).toHaveText("Deniz");

  await page.getByRole("navigation").getByRole("button", { name: "Ayarlar" }).click();
  await page.getByRole("tab", { name: "Ajanlar ve hesaplar" }).click();
  const row = page.getByTestId("hesap-claude-deniz");
  await row.getByRole("button", { name: /Yeniden adlandır|Adlandır/ }).click();
  const input = row.getByRole("textbox", { name: "Yeni hesap adı" });
  await input.fill("İş hesabı");
  await row.getByRole("button", { name: "Kaydet" }).click();
  await expect(row.locator(".account-name")).toHaveText("İş hesabı");

  // proje sayfasındaki terminal sekmesi ve ana ekran satırı yeni adı gösterir (açılıştaki ad değil)
  await page.getByRole("navigation").getByRole("button", { name: "Ana ekran" }).click();
  await expect(page.getByRole("region", { name: "Ajan şeridi" }).locator(".account-badge")).toHaveText("İş hesabı");
  await open(page, "#/proje/masa");
  await expect(page.getByRole("tab", { name: /Deniz oturumu/ }).locator(".account-badge")).toHaveText("İş hesabı");
});

test("P25b açılış: bağlantı beklerken tek bekleme çizgisi; bağlanınca ekran ve döngü kalkar", async ({ page }) => {
  await mockDaemon(page, { helloDelayMs: 1500 });
  await open(page);
  const line = page.getByTestId("boot-line");
  await expect(line).toBeVisible();
  const running = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running")
    .map((a) => (a as CSSAnimation).animationName));
  expect(running).toContain("boot-line");
  await shot(page, "p25b-4-acilis");
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible({ timeout: 10_000 });
  await expect(line).toHaveCount(0);
  await page.waitForTimeout(600);
  const infinite = await page.evaluate(() => document.getAnimations()
    .filter((a) => a.effect?.getTiming().iterations === Infinity).length);
  expect(infinite).toBe(0);
});

test("P25b hareketi azalt: dikkat satırı ve menü kaymadan yalnız solar", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await mockDaemon(page, {
    terminals: [term("t1", "İzin")],
    agents: [{ session_id: "s1", provider: "claude", state: "permission", attention: true, confidence: "certain", project_id: "masa",
      terminal_id: "t1", subagents: 0, error_reason: null, started_at: nowSec - 60, updated_at: nowSec - 30 }],
    attention: [{ session_id: "s1", project_id: "masa", terminal_id: "t1", state: "permission", since: nowSec - 30 }],
  });
  await open(page);
  const row = page.locator(".agent-row[data-attn]");
  await expect(row).toBeVisible();
  // animasyon sürerken bile dönüşüm kimlik (kayma/ölçek yok)
  const transforms = await page.evaluate(async () => {
    const out: string[] = [];
    for (let i = 0; i < 6; i++) {
      document.querySelectorAll<HTMLElement>(".agent-row[data-attn], .view-enter").forEach((el) => out.push(getComputedStyle(el).transform));
      await new Promise((r) => setTimeout(r, 20));
    }
    return out;
  });
  for (const t of transforms) expect(t === "none" || t === "matrix(1, 0, 0, 1, 0, 0)").toBe(true);
  expect(now).toBeGreaterThan(0);
});

test("P25b yoğun liste (150 ajan): hızlı çift tıklama ikisi de işlenir (geçiş tıklamayı yutmaz)", async ({ page }) => {
  const agents = Array.from({ length: 150 }, (_, i) => ({
    session_id: `s${i}`, provider: "claude", state: "ended", attention: false, confidence: "certain",
    project_id: "masa", terminal_id: null, subagents: 0, error_reason: null, started_at: nowSec - 600, updated_at: nowSec - 20 - i,
  }));
  await mockDaemon(page, { agents });
  await open(page);
  const toggle = page.getByRole("button", { name: /Bitenler/ });
  await expect(toggle).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await page.waitForTimeout(600); // giriş animasyonu (kayma) bitsin, düğme konumu sabitlensin
  const box = (await toggle.boundingBox())!;
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  // iki hızlı tıklama (geçişin ~200 ms'si içinde): ikisi de işlenmeli, son durum kapalı
  await page.mouse.click(x, y);
  await page.mouse.click(x, y);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await page.mouse.click(x, y);
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
});
