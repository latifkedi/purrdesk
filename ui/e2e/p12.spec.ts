// P12: dikkat satırı önceliği ve Ctrl+Shift+A, dış oturum, bildirim 60sn/odak/ayar kapısı,
// üst limit göstergesi, 200 ajanda 900/1920 taşmama, Şefler görünümü, kök/profil ayarları ve palet çift-Enter.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const open = (page: Page, hash = "#/") => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(200);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

interface MockOptions {
  projects?: unknown[];
  terminals?: unknown[];
  agents?: unknown[];
  tasks?: unknown[];
  attention?: unknown[];
  limit?: unknown;
  settings?: Record<string, unknown>;
  vault_root?: string;
  code_root?: string;
  profiles?: { name: string; label: string }[];
}

interface WsSender {
  push(event: string, data: unknown): void;
  terminalOpens: Record<string, unknown>[];
}

async function mockP12(page: Page, opts: MockOptions = {}): Promise<WsSender> {
  await page.unrouteAll({ behavior: "ignoreErrors" });
  const terminalOpens: Record<string, unknown>[] = [];
  let seq = 1;
  let activeWs: { send(data: string): void } | null = null;
  let termSeq = 0;

  await page.routeWebSocket(/\/ws\/term\//, (ws) => {
    const id = /\/ws\/term\/([^?]+)/.exec(ws.url())?.[1] ?? "term";
    ws.onMessage((raw) => {
      if (typeof raw !== "string") return;
      const msg = JSON.parse(raw);
      if (msg.type === "attach") {
        ws.send(Buffer.from(`\x1bcOturum ${id}\r\nPS> `));
      }
    });
  });

  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    activeWs = ws;
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (ok: boolean, data: unknown) =>
        ws.send(JSON.stringify({ v: 1, id: req.id, ok, ...(ok ? { data } : { error: data }) }));
      switch (req.cmd) {
        case "hello":
          reply(true, { protocol_version: 1, daemon_version: "0.1.0-p12" });
          break;
        case "snapshot":
          reply(true, {
            projects: opts.projects ?? [],
            terminals: opts.terminals ?? [],
            agents: opts.agents ?? [],
            tasks: opts.tasks ?? [],
            attention: opts.attention ?? [],
            limit: opts.limit === undefined ? null : opts.limit,
            settings: opts.settings ?? {},
            ...(opts.vault_root !== undefined ? { vault_root: opts.vault_root } : {}),
            ...(opts.code_root !== undefined ? { code_root: opts.code_root } : {}),
            ...(opts.profiles !== undefined ? { profiles: opts.profiles } : {}),
          });
          break;
        case "terminal.open": {
          terminalOpens.push(req.data ?? {});
          const created = {
            id: `term-new-${++termSeq}`,
            launch_id: `launch-${termSeq}`,
            project_id: req.data?.project_id ?? null,
            profile: req.data?.profile ?? "claude",
            title: `${req.data?.profile ?? "claude"} terminal`,
            cwd: "C:\\code",
            status: "running",
            started_at: Math.floor(Date.now() / 1000),
            last_activity_at: Math.floor(Date.now() / 1000),
          };
          reply(true, created);
          ws.send(JSON.stringify({ v: 1, seq: seq++, event: "terminal.opened", data: created }));
          break;
        }
        case "settings.set":
          reply(true, {});
          break;
        default:
          reply(true, {});
      }
    });
  });

  return {
    terminalOpens,
    push(event: string, data: unknown) {
      activeWs?.send(JSON.stringify({ v: 1, seq: seq++, event, data }));
    },
  };
}

test("1 dikkat sırası (izin > hata > sıra sende; en eski önce), dış oturum ve Ctrl+Shift+A", async ({ page }) => {
  const nowSec = Math.floor(Date.now() / 1000);
  const pageErrors: string[] = [];
  page.on("pageerror", (e) => pageErrors.push(e.message));

  await mockP12(page, {
    projects: [
      { id: "p1", name: "Masa", phase: "M3", status: "aktif", next_action: "P12", updated: "2026-11-15", workers: [] },
      { id: "p2", name: "Ahbar", phase: "M1", status: "aktif", next_action: null, updated: "2026-11-15", workers: [] },
    ],
    terminals: [
      { id: "t-turn", launch_id: "l1", project_id: "p1", profile: "claude", title: "Turn Term", cwd: "C:\\p1", status: "running", started_at: nowSec - 700, last_activity_at: nowSec - 600 },
      { id: "t-err-old", launch_id: "l2", project_id: "p1", profile: "claude", title: "Err Old", cwd: "C:\\p1", status: "running", started_at: nowSec - 400, last_activity_at: nowSec - 300 },
      { id: "t-err-new", launch_id: "l3", project_id: "p1", profile: "claude", title: "Err New", cwd: "C:\\p1", status: "running", started_at: nowSec - 200, last_activity_at: nowSec - 100 },
      { id: "t-perm-new", launch_id: "l4", project_id: "p2", profile: "claude", title: "Perm New", cwd: "C:\\p2", status: "running", started_at: nowSec - 120, last_activity_at: nowSec - 60 },
    ],
    agents: [
      { session_id: "s-turn", provider: "claude", state: "your_turn", attention: true, confidence: "certain", project_id: "p1", terminal_id: "t-turn", subagents: 0, error_reason: null, started_at: nowSec - 700, updated_at: nowSec - 600 },
      { session_id: "s-err-new", provider: "claude", state: "error", attention: true, confidence: "certain", project_id: "p1", terminal_id: "t-err-new", subagents: 0, error_reason: "komut 1 döndü", started_at: nowSec - 200, updated_at: nowSec - 100 },
      { session_id: "s-err-old", provider: "claude", state: "error", attention: true, confidence: "certain", project_id: "p1", terminal_id: "t-err-old", subagents: 0, error_reason: "zaman aşımı", started_at: nowSec - 400, updated_at: nowSec - 300 },
      { session_id: "s-perm-new", provider: "claude", state: "permission", attention: true, confidence: "certain", project_id: "p2", terminal_id: "t-perm-new", subagents: 1, error_reason: null, started_at: nowSec - 120, updated_at: nowSec - 60 },
      { session_id: "s-perm-ext", provider: "claude", state: "permission", attention: true, confidence: "external", project_id: null, terminal_id: null, subagents: 0, error_reason: null, started_at: nowSec - 500, updated_at: nowSec - 500 },
    ],
    attention: [
      { session_id: "s-turn", project_id: "p1", terminal_id: "t-turn", state: "your_turn", since: nowSec - 600 },
      { session_id: "s-err-new", project_id: "p1", terminal_id: "t-err-new", state: "error", since: nowSec - 100 },
      { session_id: "s-err-old", project_id: "p1", terminal_id: "t-err-old", state: "error", since: nowSec - 300 },
      { session_id: "s-perm-new", project_id: "p2", terminal_id: "t-perm-new", state: "permission", since: nowSec - 60 },
      { session_id: "s-perm-ext", project_id: null, terminal_id: null, state: "permission", since: nowSec - 500 },
    ],
  });

  await open(page);
  // P26: dikkat isteyen ajanlar ayrı kutuda değil, tek listede üstte ve rozetli
  const attn = page.getByRole("region", { name: "Ajan şeridi" }).getByRole("listitem");
  await expect(attn).toHaveCount(5);
  await expect(attn.nth(0)).toContainText("Purrdesk dışında açılmış oturum");
  await expect(attn.nth(0)).toContainText("Purrdesk dışı");
  await expect(attn.nth(1)).toContainText("Perm New");
  await expect(attn.nth(1)).toContainText("Claude");
  await expect(attn.nth(2)).toContainText("Err Old");
  await expect(attn.nth(3)).toContainText("Err New");
  await expect(attn.nth(4)).toContainText("Turn Term");

  // Dış oturumda terminal olmadığı için tıklama hata üretmez, ana ekranda kalır
  await attn.nth(0).click();
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  expect(pageErrors).toEqual([]);
  await expect(page.locator("[role='alert'] .error-text")).toHaveCount(0);

  // Perm New terminaline tıklayınca terminaller görünümüne atlar, Ctrl+Shift+A ile sonraki dikkat öğesine döner
  await attn.nth(1).click();
  await expect(page.getByRole("tab", { name: "Perm New", selected: true })).toBeVisible();

  await page.keyboard.press("Control+Shift+KeyA");
  await expect(page.getByRole("tab", { name: "Err Old", selected: true })).toBeVisible();
});

test("2 masaüstü bildirimi: yalnız odaksız, ayar açıkken, 60 sn sınırı ve yalnız izin/sıra sende", async ({ page }) => {
  await page.addInitScript(() => {
    const sent: { title: string; body?: string; silent?: boolean }[] = [];
    let focused = false;
    (window as unknown as { __sentNotices: typeof sent }).__sentNotices = sent;
    (window as unknown as { __setFocus: (v: boolean) => void }).__setFocus = (v: boolean) => { focused = v; };
    document.hasFocus = () => focused;
    Object.defineProperty(document, "visibilityState", { get: () => (focused ? "visible" : "hidden") });
    class FakeNotification {
      static permission = "granted";
      title: string;
      options: { body?: string; silent?: boolean };
      onclick: (() => void) | null = null;
      constructor(title: string, options: { body?: string; silent?: boolean } = {}) {
        this.title = title;
        this.options = options;
        sent.push({ title, body: options.body, silent: options.silent });
      }
      close() {}
    }
    (window as unknown as { Notification: typeof FakeNotification }).Notification = FakeNotification;
  });

  const nowSec = Math.floor(Date.now() / 1000);
  const ws = await mockP12(page, {
    projects: [{ id: "p1", name: "Masa", phase: "M3", status: "aktif", next_action: null, updated: "2026-11-15", workers: [] }],
    terminals: [
      { id: "t1", launch_id: "l1", project_id: "p1", profile: "claude", title: "A1", cwd: "C:\\p1", status: "running", started_at: nowSec - 60, last_activity_at: nowSec - 10 },
      { id: "t2", launch_id: "l2", project_id: "p1", profile: "claude", title: "A2", cwd: "C:\\p1", status: "running", started_at: nowSec - 60, last_activity_at: nowSec - 10 },
    ],
    agents: [
      { session_id: "a1", provider: "claude", state: "running", attention: false, confidence: "certain", project_id: "p1", terminal_id: "t1", subagents: 0, error_reason: null, started_at: nowSec - 60, updated_at: nowSec - 10 },
      { session_id: "a2", provider: "claude", state: "running", attention: false, confidence: "certain", project_id: "p1", terminal_id: "t2", subagents: 0, error_reason: null, started_at: nowSec - 60, updated_at: nowSec - 10 },
    ],
    settings: { notifications: true },
  });

  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { __sentNotices: unknown[] }).__sentNotices.length)).toBe(0);

  // Odaksızken a1 -> permission (1 sessiz bildirim), hızlı tekrar 60sn nedeniyle bastırılır, a2 -> error (bildirim yok)
  ws.push("agent.updated", { session_id: "a1", provider: "claude", state: "permission", attention: true, confidence: "certain", project_id: "p1", terminal_id: "t1", subagents: 0, error_reason: null, started_at: nowSec - 60, updated_at: nowSec });
  await expect.poll(() => page.evaluate(() => (window as unknown as { __sentNotices: { silent?: boolean }[] }).__sentNotices.length)).toBe(1);
  const firstNotice = await page.evaluate(() => (window as unknown as { __sentNotices: { silent?: boolean; body?: string }[] }).__sentNotices[0]);
  expect(firstNotice.silent).toBe(true);
  expect(firstNotice.body).toBe("İzin bekliyor");

  ws.push("agent.updated", { session_id: "a1", provider: "claude", state: "running", attention: false, confidence: "certain", project_id: "p1", terminal_id: "t1", subagents: 0, error_reason: null, started_at: nowSec - 60, updated_at: nowSec + 1 });
  ws.push("agent.updated", { session_id: "a1", provider: "claude", state: "your_turn", attention: true, confidence: "certain", project_id: "p1", terminal_id: "t1", subagents: 0, error_reason: null, started_at: nowSec - 60, updated_at: nowSec + 2 });
  ws.push("agent.updated", { session_id: "a2", provider: "claude", state: "error", attention: true, confidence: "certain", project_id: "p1", terminal_id: "t2", subagents: 0, error_reason: "hata", started_at: nowSec - 60, updated_at: nowSec + 2 });
  await page.waitForTimeout(100);
  expect(await page.evaluate(() => (window as unknown as { __sentNotices: unknown[] }).__sentNotices.length)).toBe(1);

  // Pencere odaktayken bildirim çıkmaz
  await page.evaluate(() => (window as unknown as { __setFocus: (v: boolean) => void }).__setFocus(true));
  ws.push("agent.updated", { session_id: "a2", provider: "claude", state: "permission", attention: true, confidence: "certain", project_id: "p1", terminal_id: "t2", subagents: 0, error_reason: null, started_at: nowSec - 60, updated_at: nowSec + 3 });
  await page.waitForTimeout(100);
  expect(await page.evaluate(() => (window as unknown as { __sentNotices: unknown[] }).__sentNotices.length)).toBe(1);

  // Ayardan bildirim kapatılınca odaksızken de çıkmaz
  await page.getByRole("navigation", { name: "Görünümler" }).getByRole("button", { name: "Ayarlar" }).click();
  await page.getByRole("radiogroup", { name: "Bildirimler" }).getByRole("radio", { name: "Kapalı" }).click();
  await page.evaluate(() => (window as unknown as { __setFocus: (v: boolean) => void }).__setFocus(false));
  ws.push("agent.updated", { session_id: "a2", provider: "claude", state: "your_turn", attention: true, confidence: "certain", project_id: "p1", terminal_id: "t2", subagents: 0, error_reason: null, started_at: nowSec - 60, updated_at: nowSec + 4 });
  await page.waitForTimeout(100);
  expect(await page.evaluate(() => (window as unknown as { __sentNotices: unknown[] }).__sentNotices.length)).toBe(1);
});

test("3 üst çubuk limit göstergesi: yok/bozuk gizli, bayat soluk ve eski ölçüm", async ({ page }) => {
  const topbarPill = page.getByRole("banner").getByRole("button", { name: /Limit durumu/ });

  await mockP12(page, { limit: null });
  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await expect(topbarPill).toHaveAttribute("data-empty", "true");
  await expect(topbarPill).toContainText("veri yok");

  await mockP12(page, { limit: { five_hour_pct: null, weekly_pct: null, measured_at: null, stale: false } });
  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await expect(topbarPill).toHaveAttribute("data-empty", "true");
  await expect(topbarPill).toContainText("veri yok");

  const staleSec = Math.floor(Date.now() / 1000) - 3600;
  await mockP12(page, { limit: { five_hour_pct: 61, weekly_pct: 28, measured_at: staleSec, stale: true } });
  await open(page);
  await expect(topbarPill).toBeVisible();
  await expect(topbarPill).toHaveAttribute("data-stale", "true");
  await expect(topbarPill).toContainText("eski ölçüm");
  await expect(topbarPill).toContainText("%61");
});

test("4 200 ajan 900/1920 taşmama, Şefler (bağlam şişiyor olabilir), Kökler/Profiller", async ({ page }) => {
  const nowSec = Math.floor(Date.now() / 1000);
  const agents = Array.from({ length: 200 }, (_, i) => ({
    session_id: `sess-${i.toString().padStart(3, "0")}`,
    provider: "claude",
    state: i === 0 ? "permission" : i === 1 ? "error" : i % 3 === 0 ? "tool" : i % 2 === 0 ? "running" : "ended",
    attention: i < 2,
    confidence: i % 5 === 0 ? "external" : "certain",
    project_id: i % 5 === 0 ? null : `proj-${i % 4}`,
    terminal_id: i % 5 === 0 ? null : `term-${i % 6}`,
    subagents: i % 7 === 0 ? 2 : 0,
    error_reason: i === 1 ? "exit code 1 on very long failing build command output" : null,
    started_at: nowSec - 600 - i,
    updated_at: nowSec - i,
  }));
  const projects = [
    { id: "yonetim", name: "Yönetim", phase: "M3", status: "aktif", next_action: "P12 inceleme", updated: "2026-11-15", workers: [{ text: "2026-11-15 17:00 · claude · Şef eşgüdüm", stale: true }] },
    { id: "proj-0", name: "Masa", phase: "M3", status: "aktif", next_action: "P12", updated: "2026-11-15", workers: [] },
    { id: "proj-1", name: "Ahbar", phase: "M1", status: "aktif", next_action: "RSS", updated: "2026-11-14", workers: [] },
    { id: "proj-2", name: "Fırsat", phase: "M2", status: "aktif", next_action: null, updated: "2026-11-13", workers: [] },
    { id: "proj-3", name: "Kitaplık", phase: "M1", status: "aktif", next_action: null, updated: "2026-11-12", workers: [] },
  ];
  const terminals = [
    { id: "term-chief", launch_id: "lc", project_id: null, profile: "claude", title: "Şef Oturumu", cwd: "C:\\vault", status: "running", started_at: nowSec - 3 * 3600, last_activity_at: nowSec - 10 },
    ...Array.from({ length: 6 }, (_, i) => ({
      id: `term-${i}`, launch_id: `l-${i}`, project_id: `proj-${i % 4}`, profile: "claude", title: `Ajan ${i}`, cwd: "C:\\code", status: "running", started_at: nowSec - 300, last_activity_at: nowSec - i * 10,
    })),
  ];

  await mockP12(page, {
    projects,
    terminals,
    agents,
    attention: [{ session_id: "sess-000", project_id: "proj-0", terminal_id: "term-0", state: "permission", since: nowSec - 30 }],
    tasks: [
      { id: "t1", section: "M3", title: "P12 Ajan UI ve bildirim", project: "Masa", status: "açık", model: "gemini" },
      { id: "t2", section: "M2", title: "Eski tamamlanan iş", project: "Masa", status: "bitti", model: "claude" },
    ],
    limit: { five_hour_pct: 38, weekly_pct: 22, measured_at: nowSec - 120, stale: false },
    vault_root: "C:\\Users\\kullanici\\Documents\\vault",
    code_root: "C:\\Users\\kullanici\\Documents\\code",
    profiles: [
      { name: "claude", label: "Claude Code" },
      { name: "agy", label: "Antigravity" },
      { name: "pwsh", label: "PowerShell" },
    ],
  });

  await page.setViewportSize({ width: 900, height: 700 });
  await open(page);
  // P26: bitmiş oturumlar katlı "Bitenler (N)" altında; ana listede yalnız canlılar
  const ended = agents.filter((a) => a.state === "ended").length;
  await expect(page.getByRole("region", { name: "Ajan şeridi" }).getByRole("listitem")).toHaveCount(200 - ended);
  await expect(page.getByRole("button", { name: `Bitenler (${ended})` })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await shot(page, "p12-1-ana-900");

  await page.setViewportSize({ width: 1920, height: 1080 });
  await expect(page.getByRole("region", { name: "Ajan şeridi" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await shot(page, "p12-2-ana-1920");

  // Şefler görünümü + 2 saat üstü uyarısı + tam görev panosu
  await page.getByRole("navigation", { name: "Görünümler" }).getByRole("button", { name: "Şefler" }).click();
  await expect(page.getByRole("heading", { name: "Şefler", level: 1 })).toBeVisible();
  await expect(page.getByText("bağlam şişiyor olabilir").first()).toBeVisible();
  // P26: görev panosu yalnız açık görevleri gösterir; bitenler sayılmaz
  const board = page.getByRole("region", { name: "Görev panosu" });
  await expect(board).toContainText("P12 Ajan UI ve bildirim");
  await expect(board).not.toContainText("Eski tamamlanan iş");
  await expect(board).toContainText("1 açık");
  await shot(page, "p12-3-sefler");

  // Ayarlar görünümü: Snapshot'tan gelen kök yollar ve profiller
  await page.getByRole("navigation", { name: "Görünümler" }).getByRole("button", { name: "Ayarlar" }).click();
  await page.getByRole("tab", { name: "Gelişmiş ve günlükler" }).click();
  const section = page.getByRole("region", { name: "Kökler ve profiller" });
  await expect(section).toContainText("C:\\Users\\kullanici\\Documents\\vault");
  await expect(section).toContainText("C:\\Users\\kullanici\\Documents\\code");
  await expect(section).toContainText("Claude Code");
  await expect(section).toContainText("Antigravity");
  await shot(page, "p12-4-ayarlar");
});

test("5 görev (b): palet art arda Enter'da komutu iki kez çalıştırmaz", async ({ page }) => {
  const ws = await mockP12(page);
  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();

  await page.keyboard.press("Control+KeyK");
  const input = page.getByRole("combobox", { name: "Komut ara" });
  await expect(input).toBeVisible();
  await input.fill("Claude başlat · şef olarak");

  // Aynı olay döngüsünde iki ardışık Enter gönderilir; ran.current koruması olmadan iki terminal açılır.
  await input.evaluate((el) => {
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  });

  await expect(input).toHaveCount(0);
  await page.waitForTimeout(100);
  expect(ws.terminalOpens).toHaveLength(1);
});
