// P33: kota göstergesi: her değerin yanında kesinlik etiketi (resmî / ölçülen / tahmini), kaynak yoksa "bilinmiyor".
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

const popShot = async (page: Page, pop: ReturnType<Page["locator"]>, name: string) => {
  const b = await pop.boundingBox();
  if (!b) return;
  await page.screenshot({ path: `${SHOTS}/${name}.png`, clip: { x: Math.max(0, b.x - 12), y: 0, width: b.width + 24, height: b.y + b.height + 12 } });
};

const now = Date.now();
const ACCOUNTS = [
  { id: "claude-ada", label: "Ana", tool: "claude", order: 1, uses_home_config: false, launch_default: true, logged_in: true,
    email: "ana@example.com", usage: { five_hour_pct: 31, weekly_pct: 0, five_hour_resets_at: now + 3600_000, weekly_resets_at: null,
      five_hour_certainty: "official", weekly_certainty: "estimated", measured_at: now - 60_000, stale: false } },
  { id: "claude-ana", label: "Deniz", tool: "claude", order: 2, uses_home_config: true, launch_default: false, logged_in: true,
    email: "deniz@example.com", usage: { five_hour_pct: 84, weekly_pct: null, five_hour_certainty: "measured",
      weekly_certainty: null, measured_at: now - 60_000, stale: false } },
  { id: "hesap3", label: "Hesap B", tool: "claude", order: 3, uses_home_config: false, launch_default: false, logged_in: true,
    email: null, usage: null },
];

test("P33: etiketler, bilinmiyor, Antigravity son hata ve havuz (olayla canlı güncellenir)", async ({ page }) => {
  let push: (event: string, data: unknown) => void = () => undefined;
  let seq = 100;
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    push = (event, data) => ws.send(JSON.stringify({ v: 1, seq: (seq += 1), event, data }));
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      if (req.cmd === "hello") reply({ protocol_version: 1, daemon_version: "0.1.0-p33" });
      else if (req.cmd === "snapshot") {
        reply({
          projects: [], terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {}, accounts: ACCOUNTS,
          account_switch: { auto: false, threshold_pct: 95, caps: {} }, profiles: [{ name: "pwsh", label: "PowerShell" }],
          quota: { antigravity_last_error_at: null, pool: null },
        });
      } else reply({});
    });
  });
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  const pill = page.getByRole("banner").getByRole("button", { name: /Limit durumu \(Ana\)/ });
  await expect(pill).toContainText("%31");
  await expect(pill).toContainText("resmî");
  await expect(pill).toContainText("tahmini");
  await pill.hover();
  const pop = page.getByRole("dialog", { name: "Hesap limitleri" });
  await expect(pop.getByRole("row", { name: /Deniz/ })).toContainText("ölçülen");
  await expect(pop.getByRole("row", { name: /Deniz/ })).toContainText("bilinmiyor"); // hafta verisi yok
  await expect(pop.getByRole("row", { name: /Hesap B/ })).toContainText("veri yok");
  const extra = pop.getByTestId("quota-extra");
  await expect(extra).toContainText("Antigravity");
  await expect(extra).toContainText("bilinmiyor"); // kayıt yok
  await expect(extra).toContainText("Ücretsiz havuz");
  await popShot(page, pop, "p33-1-kota-etiketleri");

  push("quota.updated", { antigravity_last_error_at: now, pool: { label: "Evren", pct: 42, measured_at: now, certainty: "measured" } });
  await expect(extra).toContainText("Evren");
  await expect(extra).toContainText("%42");
  await expect(extra).not.toContainText("bilinmiyor");
  await popShot(page, pop, "p33-2-havuz-ve-agy-hata");
  await page.keyboard.press("Escape");

  await page.getByRole("navigation").getByRole("button", { name: "Ayarlar" }).click();
  await page.getByRole("tab", { name: "Ajanlar ve hesaplar" }).click();
  const row = page.getByTestId("hesap-claude-ada");
  await expect(row).toContainText("resmî");
  await expect(row).toContainText("tahmini");
  await shot(page, "p33-3-ayarlar-hesap");
});
