// P29: Ctrl+K paletinde 'Geçmiş' bölümü (vurgulu parça), tur penceresi ve Devam et; proje sayfasında Geçmiş sekmesi.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

const now = Date.now();
const SID = "11111111-2222-3333-4444-555555555555";
const SESSION = { id: SID, provider: "claude", account: "h2", project: "masa", title: "Islak zemin testini yaz",
  turns: 2, last_ctx_tokens: 1000, started: now - 3600_000, ended: now - 600_000 };

async function mockDaemon(page: Page) {
  const calls: { cmd: string; data: Record<string, unknown> }[] = [];
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      calls.push({ cmd: req.cmd, data: req.data });
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      switch (req.cmd) {
        case "hello":
          reply({ protocol_version: 1, daemon_version: "0.1.0-p29" });
          break;
        case "snapshot":
          reply({
            projects: [{ id: "masa", name: "Masa", folder: "C:\\code\\masa", workers: [] }],
            terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {},
            accounts: [{ id: "h2", label: "Hesap 2", tool: "claude", order: 1, uses_home_config: false,
              launch_default: true, logged_in: true, email: null, usage: null }],
            profiles: [{ name: "pwsh", label: "PowerShell" }, { name: "claude", label: "Claude Code" }],
          });
          break;
        case "history.search":
          reply({
            hits: [{ session_id: SID, seq: 0, ts: now - 3600_000, title: SESSION.title, project: "masa", account: "h2",
              provider: "claude", snippet: [{ text: "<b>", hit: false }, { text: "Islak", hit: true }, { text: " zemin testini yaz", hit: false }] }],
            more: false, indexing: false,
          });
          break;
        case "history.sessions":
          reply({ sessions: [SESSION], more: false, indexing: true });
          break;
        case "history.session":
          reply({ session: SESSION, turns: [
            { seq: 0, ts: now - 3600_000, prompt: "Islak zemin testini yaz", tools: ["Read", "Edit"], files: ["a.py", "b.py"], reply_head: "Test eklendi." },
            { seq: 1, ts: now - 600_000, prompt: "<script>alert(1)</script>", tools: [], files: [], reply_head: "Tamam." },
          ] });
          break;
        case "history.continue":
          reply({ id: "t1", launch_id: "l1", project_id: "masa", profile: "claude-surdur", title: "↺ Islak zemin",
            cwd: "C:\\code\\masa", status: "running", started_at: now, last_activity_at: now, account_id: "h2",
            account_label: "Hesap 2", worktree_id: null, limit_reached: false });
          break;
        default:
          reply({});
      }
    });
  });
  return calls;
}

test("P29: palette Geçmiş bölümü, tur penceresi ve Devam et", async ({ page }) => {
  const calls = await mockDaemon(page);
  page.on("dialog", () => { throw new Error("betik çalıştı"); });
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  await expect(page.getByRole("banner")).toBeVisible();
  await page.keyboard.press("Control+KeyK");
  const input = page.getByRole("combobox", { name: "Komut ara" });
  await input.fill("ISLAK");
  const hit = page.getByRole("option", { name: /Islak zemin testini yaz/ });
  await expect(hit).toBeVisible();
  await expect(page.locator(".palette-section")).toHaveText("Geçmiş");
  await expect(hit.locator("mark")).toHaveText("Islak");
  await expect(hit).toContainText("<b>"); // HTML yorumlanmaz, düz metin
  expect(calls.find((c) => c.cmd === "history.search")?.data).toEqual({ query: "ISLAK", limit: 8 });
  await shot(page, "p29-1-palet-gecmis");
  await hit.click();
  const dlg = page.getByRole("dialog", { name: "Oturum geçmişi" });
  await expect(dlg).toContainText("Test eklendi.");
  await expect(dlg).toContainText("<script>alert(1)</script>");
  await expect(dlg).toContainText("Hesap 2");
  await shot(page, "p29-2-tur-penceresi");
  await dlg.getByRole("button", { name: "Devam et" }).click();
  await expect.poll(() => calls.find((c) => c.cmd === "history.continue")?.data).toEqual({ id: SID });
  await expect(dlg).toHaveCount(0);
  await expect(page.getByRole("tab", { name: /Islak zemin/ })).toBeVisible();
});

test("P29: tek karakterde geçmiş araması yapılmaz", async ({ page }) => {
  const calls = await mockDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  await expect(page.getByRole("banner")).toBeVisible();
  await page.keyboard.press("Control+KeyK");
  await page.getByRole("combobox", { name: "Komut ara" }).fill("a");
  await page.waitForTimeout(400);
  expect(calls.some((c) => c.cmd === "history.search")).toBe(false);
});

test("P29: proje sayfasında Geçmiş sekmesi", async ({ page }) => {
  const calls = await mockDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/proje/masa`);
  await page.getByRole("tab", { name: "Geçmiş" }).click();
  const list = page.getByRole("region", { name: "Oturum geçmişi" });
  await expect(list).toContainText("Islak zemin testini yaz");
  await expect(list).toContainText("dizinleniyor");
  expect(calls.find((c) => c.cmd === "history.sessions")?.data).toEqual({ project: "masa", offset: 0, limit: 30 });
  await shot(page, "p29-3-proje-gecmis");
  await list.getByRole("button", { name: /Islak zemin/ }).click();
  await expect(page.getByRole("dialog", { name: "Oturum geçmişi" })).toContainText("a.py, b.py");
  await page.keyboard.press("Escape");
  await page.getByRole("tab", { name: "Çalışma alanı" }).click();
  await expect(page.getByRole("region", { name: "Proje terminalleri" })).toBeVisible();
});
