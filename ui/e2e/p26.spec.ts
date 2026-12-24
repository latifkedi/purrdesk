// P26: terminal sayfası tek satır çubuk + "+ Yeni" menüsü (Ctrl+Shift+T), sekme kapatmada 5 sn Geri al,
// limit göstergesinde tüm hesaplar (e-posta, 5s, hafta, veri yok), Ayarlar'da e-posta ve otomatik geçiş.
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
const ACCOUNTS = [
  { id: "claude-ada", label: "Ana", tool: "claude", order: 1, uses_home_config: false, launch_default: true, logged_in: true,
    email: "ana@example.com", usage: { five_hour_pct: 12, weekly_pct: 40, five_hour_resets_at: now + 3600_000,
      weekly_resets_at: now + 86400_000, measured_at: now - 120_000, stale: false } },
  { id: "claude-ana", label: "Deniz", tool: "claude", order: 2, uses_home_config: true, launch_default: false, logged_in: true,
    email: "deniz@example.com", usage: { five_hour_pct: 84, weekly_pct: 12, measured_at: now - 60_000, stale: false } },
  { id: "hesap3", label: "Hesap B", tool: "claude", order: 3, uses_home_config: false, launch_default: false, logged_in: false,
    email: null, usage: null },
];

async function mockDaemon(page: Page) {
  const calls: { cmd: string; data: Record<string, unknown> }[] = [];
  let n = 0;
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      calls.push({ cmd: req.cmd, data: req.data });
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      switch (req.cmd) {
        case "hello":
          reply({ protocol_version: 1, daemon_version: "0.1.0-p26" });
          break;
        case "snapshot":
          reply({
            projects: [{ id: "masa", name: "Masa", folder: "C:\\code\\masa", workers: [] }],
            terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {}, accounts: ACCOUNTS,
            account_switch: { auto: false, threshold_pct: 95, caps: {} },
            profiles: [{ name: "pwsh", label: "PowerShell" }, { name: "claude", label: "Claude Code" }],
          });
          break;
        case "terminal.open":
          n += 1;
          reply({
            id: `t${n}`, launch_id: `l${n}`, project_id: req.data.project_id ?? null, profile: req.data.profile,
            title: `${req.data.profile} ${n}`, cwd: "C:\\code\\yonetim", status: "running", started_at: now, last_activity_at: now,
            account_id: req.data.account_id ?? null, account_label: null, worktree_id: null, limit_reached: false,
          });
          break;
        case "account.list":
          reply({ accounts: ACCOUNTS, switch: { auto: false, threshold_pct: 95, caps: {} } });
          break;
        case "account.set_switch":
          reply({ accounts: ACCOUNTS, switch: req.data });
          break;
        default:
          reply({});
      }
    });
  });
  return calls;
}

test("P26: terminal çubuğu tek satır, + Yeni menüsü Ctrl+Shift+T ile açılır, sekme kapatma geri alınır", async ({ page }) => {
  const calls = await mockDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  await page.getByRole("region", { name: "Hızlı başlat ve kota" }).getByRole("button", { name: /^PowerShell/ }).click();
  await expect(page.getByRole("tab", { name: /pwsh 1/ })).toBeVisible();

  const bar = page.locator(".term-bar");
  const box = await bar.boundingBox();
  expect(box?.height ?? 999).toBeLessThanOrEqual(46); // v5 tek satır yüksekliği (ince.css --term-bar min-height 46px; eskiden ~270 px)
  await expect(page.getByRole("button", { name: "Yan yana böl" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Alt alta böl" })).toBeVisible();

  await page.keyboard.press("Control+Shift+KeyT");
  const menu = page.getByRole("dialog", { name: "Yeni terminal" });
  await expect(menu).toBeVisible();
  await menu.getByRole("textbox", { name: "Hedef ara" }).fill("mas");
  await menu.getByRole("radio", { name: "Masa" }).click();
  await menu.getByRole("button", { name: "Claude hesabı seç" }).click();
  await expect(menu.getByRole("group", { name: "Claude hesapları" })).toContainText("deniz@example.com");
  await expect(menu.getByRole("group", { name: "Claude hesapları" })).toContainText("giriş gerekli");
  await shot(page, "p26-2-yeni-menu-hesaplar");
  await menu.getByRole("button", { name: /Deniz/ }).click();
  await expect.poll(() => calls.filter((c) => c.cmd === "terminal.open").length).toBe(2);
  expect(calls.filter((c) => c.cmd === "terminal.open")[1].data).toEqual({ profile: "claude", project_id: "masa", account_id: "claude-ana" });
  await expect(menu).toHaveCount(0);

  // sekme kapat → 5 sn içinde Geri al
  // v0.3: canlı ajan (claude) onay ister; geri alma şeridi boş kabuk (pwsh) kapatınca çıkar
  await page.getByRole("button", { name: /pwsh 1 sekmesini kapat/ }).click();
  await expect(page.getByRole("tab", { name: /pwsh 1/ })).toHaveCount(0);
  await expect(page.getByRole("status").filter({ hasText: "kapatılıyor" })).toBeVisible();
  await page.getByRole("button", { name: "Geri al" }).click();
  await expect(page.getByRole("tab", { name: /pwsh 1/ })).toBeVisible();
  expect(calls.some((c) => c.cmd === "terminal.close")).toBe(false);
  await shot(page, "p26-3-terminal-cubugu");
});

test("P26: limit göstergesi tüm hesapları listeler; Ayarlar'da e-posta ve otomatik geçiş kaydı", async ({ page }) => {
  const calls = await mockDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  const pill = page.getByRole("banner").getByRole("button", { name: /Limit durumu \(Ana\)/ });
  await expect(pill).toContainText("%12");
  await pill.click();
  const pop = page.getByRole("dialog", { name: "Hesap limitleri" });
  await expect(pop).toContainText("deniz@example.com");
  await expect(pop).toContainText("%84");
  await expect(pop.getByRole("row", { name: /Hesap B/ })).toContainText("veri yok");
  await shot(page, "p26-4-limit-listesi");
  await page.keyboard.press("Escape");

  await page.getByRole("navigation").getByRole("button", { name: "Ayarlar" }).click();
  await page.getByRole("tab", { name: "Ajanlar ve hesaplar" }).click();
  const row = page.getByTestId("hesap-claude-ana");
  await expect(row).toContainText("Deniz");
  await expect(row).toContainText("deniz@example.com");
  await expect(row).not.toContainText("ana hesap");
  const sw = page.getByRole("region", { name: "Otomatik hesap geçişi" });
  const saved = () => calls.filter((c) => c.cmd === "account.set_switch").map((c) => c.data as { auto: boolean });
  await sw.getByRole("switch", { name: "Otomatik geçiş" }).click();
  await expect.poll(() => saved().map((d) => d.auto)).toEqual([true]); // anahtar Kaydet beklemez
  await sw.getByRole("textbox", { name: "Geçiş eşiği yüzde" }).fill("90");
  await sw.getByRole("textbox", { name: "Deniz tavanı yüzde" }).fill("50");
  await sw.getByRole("button", { name: "Kaydet" }).click();
  await expect.poll(() => saved().at(-1)).toEqual({
    auto: true, threshold_pct: 90, caps: { "claude-ana": 50 },
  });
  await sw.getByRole("textbox", { name: "Geçiş eşiği yüzde" }).fill("150");
  await expect(sw.getByRole("button", { name: "Kaydet" })).toBeDisabled();
  await shot(page, "p26-5-ayarlar-hesaplar");
});
