// P27: oturum geri yükleme kartı (uyarılar, yaş, kısmi hata, otomatik), bağlam rozeti, Mühürle ve kapat → Temiz başlat,
// Ayarlar'daki iki yeni anahtar.
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

const now = Date.now();
const term = (id: string, profile: string, over: Record<string, unknown> = {}) => ({
  id, launch_id: `l-${id}`, project_id: "masa", profile, title: `${profile} ${id}`, cwd: "C:\\code\\masa", status: "running",
  started_at: now, last_activity_at: now, account_id: profile.startsWith("claude") ? "claude-ana" : null,
  account_label: profile.startsWith("claude") ? "Ana" : null, worktree_id: null, limit_reached: false, ...over,
});
const OFFER = {
  saved_at: now - 8 * 86400_000, clean: false, items: [
    { key: "o1", profile: "claude", project_id: "masa", title: "Masa işi", cwd: "C:\\code\\masa", resume: true, account_id: "claude-ana", account_label: "Ana" },
    { key: "o2", profile: "pwsh", project_id: "masa", title: "Kabuk", cwd: "C:\\code\\masa", resume: false, note: "hesap silinmiş; varsayılan ortamla açılacak" },
    { key: "o3", profile: "pwsh", project_id: "eski", title: "Eski", cwd: "C:\\code\\eski", resume: false, problem: "klasör silinmiş" },
  ],
};

interface Opts { restore?: unknown; settings?: Record<string, unknown>; terminals?: unknown[]; agents?: unknown[] }

async function mockDaemon(page: Page, opts: Opts = {}) {
  const calls: { cmd: string; data: Record<string, unknown> }[] = [];
  const sock: { ws: WebSocketRoute | null; seq: number } = { ws: null, seq: 0 };
  let n = 0;
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    sock.ws = ws;
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      calls.push({ cmd: req.cmd, data: req.data });
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      switch (req.cmd) {
        case "hello": reply({ protocol_version: 1, daemon_version: "0.1.0-p27" }); break;
        case "snapshot":
          reply({
            projects: [{ id: "masa", name: "Masa", folder: "C:\\code\\masa", workers: [] }],
            terminals: opts.terminals ?? [], agents: opts.agents ?? [], tasks: [], attention: [], limit: null,
            settings: opts.settings ?? {}, accounts: [], restore: opts.restore ?? null,
            profiles: [{ name: "pwsh", label: "PowerShell" }, { name: "claude", label: "Claude Code" }],
          });
          break;
        case "restore.run":
          reply({
            opened: [{ key: "o1", terminal: term("r1", "claude-surdur", { title: "Masa işi" }), note: null },
              { key: "o2", terminal: term("r2", "pwsh", { title: "Kabuk" }), note: "hesap silinmiş; varsayılan ortamla açılacak" }],
            failed: [{ key: "o3", reason: "klasör silinmiş" }],
            layout: { tabs: [{ id: "tab-r-r1", name: "", dir: "cols", panes: ["r1", "r2"], focus: "r1" }] },
          });
          break;
        case "terminal.seal": reply(term("t1", "claude", { seal: "sent" })); break;
        case "terminal.seal_cancel": reply(term("t1", "claude", { seal: null })); break;
        case "terminal.open":
          n += 1;
          reply(term(`n${n}`, String(req.data.profile), { account_id: req.data.account_id ?? null }));
          break;
        default: reply({});
      }
    });
  });
  const emit = (event: string, data: unknown) => {
    sock.seq += 1;
    sock.ws?.send(JSON.stringify({ v: 1, seq: sock.seq, event, data }));
  };
  return { calls, emit };
}

test("P27: son düzen kartı uyarı ve yaşı gösterir, tek tıkla geri yükler, kısmi hata listelenir", async ({ page }) => {
  const { calls } = await mockDaemon(page, { restore: OFFER });
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  const card = page.getByRole("region", { name: "Son düzeni geri yükle" });
  await expect(card).toContainText("Son düzen: 3 terminal");
  await expect(card).toContainText("8 gün önce");
  await expect(card).toContainText("beklenmedik kapanış");
  await card.getByRole("button", { name: "2 uyarı" }).click();
  await expect(card).toContainText("Eski: klasör silinmiş");
  await expect(card).toContainText("hesap silinmiş");
  await shot(page, "p27-1-geri-yukle-karti");
  await card.getByRole("button", { name: "Son düzeni geri yükle (2 terminal)" }).click();
  await expect(page.getByRole("tab", { name: /Masa işi/ })).toBeVisible();
  await expect(page.locator(".pane")).toHaveCount(2); // kayıtlı bölme düzeni geri geldi
  await expect(page.getByRole("banner")).toContainText("Açılamadı: Eski: klasör silinmiş");
  await expect(page.getByRole("region", { name: "Son düzeni geri yükle" })).toHaveCount(0);
  expect(calls.filter((c) => c.cmd === "restore.run")).toHaveLength(1);
  const saved = calls.filter((c) => c.cmd === "settings.set" && c.data.key === "terminal_layout").at(-1);
  expect(JSON.stringify(saved?.data.value)).toContain("tab-r-r1");
});

test("P27: Yoksay kaydı siler; otomatik geri yükleme açıksa sormadan bir kez çalışır", async ({ page }) => {
  const { calls } = await mockDaemon(page, { restore: OFFER });
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  await page.getByRole("region", { name: "Son düzeni geri yükle" }).getByRole("button", { name: "Yoksay" }).click();
  await expect(page.getByRole("region", { name: "Son düzeni geri yükle" })).toHaveCount(0);
  expect(calls.some((c) => c.cmd === "restore.dismiss")).toBe(true);
  expect(calls.some((c) => c.cmd === "restore.run")).toBe(false);

  const page2 = await page.context().newPage();
  const auto = await mockDaemon(page2, { restore: OFFER, settings: { restore_auto: true } });
  await page2.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  await expect(page2.getByRole("tab", { name: /Masa işi/ })).toBeVisible();
  expect(auto.calls.filter((c) => c.cmd === "restore.run")).toHaveLength(1);
});

test("P27: bağlam rozeti, Mühürle ve kapat → Vazgeç; mühürlenince Temiz başlat; Claude dışında düğme yok", async ({ page }) => {
  const agents = [{ session_id: "s1", provider: "claude", state: "your_turn", attention: false, confidence: "certain",
    project_id: "masa", terminal_id: "t1", subagents: 0, started_at: now, updated_at: now, context_pct: 88, context_approx: true }];
  const { calls, emit } = await mockDaemon(page, { terminals: [term("t1", "claude"), term("t2", "pwsh")], agents });
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  await expect(page.getByRole("region", { name: "Ajan şeridi" }).locator(".ctx-badge")).toHaveText("~%88");
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/terminaller/t1`);
  const tab = page.getByRole("tab", { name: /claude t1/ });
  await expect(tab.locator(".ctx-badge")).toHaveAttribute("data-level", "high");
  const status = page.locator(".term-status");
  await status.getByRole("button", { name: "Mühürle ve kapat" }).click();
  await expect(status).toContainText("devir notu yazılıyor");
  expect(calls.find((c) => c.cmd === "terminal.seal")?.data).toEqual({ id: "t1" });
  await shot(page, "p27-2-muhur");
  await status.getByRole("button", { name: "Vazgeç" }).click();
  await expect(status.getByRole("button", { name: "Mühürle ve kapat" })).toBeVisible();
  expect(calls.some((c) => c.cmd === "terminal.seal_cancel")).toBe(true);

  emit("terminal.updated", term("t1", "claude", { seal: "done" }));
  emit("terminal.exited", { id: "t1", exit_code: null });
  await status.getByRole("button", { name: "Temiz başlat" }).click();
  await expect.poll(() => calls.filter((c) => c.cmd === "terminal.open").length).toBe(1);
  expect(calls.find((c) => c.cmd === "terminal.open")?.data).toEqual({ profile: "claude", project_id: "masa", account_id: "claude-ana" });
  await expect.poll(() => calls.some((c) => c.cmd === "terminal.close" && c.data.id === "t1")).toBe(true);

  await page.getByRole("tab", { name: /pwsh t2/ }).click();
  await expect(status.getByRole("button", { name: "Mühürle ve kapat" })).toHaveCount(0);
});

test("P27: Ayarlar'da otomatik geri yükleme ve çalışan terminali geçirme anahtarları kaydedilir", async ({ page }) => {
  const { calls } = await mockDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  await page.getByRole("navigation").getByRole("button", { name: "Ayarlar" }).click();
  await page.getByRole("radiogroup", { name: "Açılışta otomatik geri yükle" }).getByRole("radio", { name: "Açık" }).click();
  await page.getByRole("radiogroup", { name: "Çalışan terminali de geçir" }).getByRole("radio", { name: "Açık" }).click();
  await expect.poll(() => calls.filter((c) => c.cmd === "settings.set").map((c) => [c.data.key, c.data.value]))
    .toEqual(expect.arrayContaining([["restore_auto", true], ["account_switch_running", true]]));
});
