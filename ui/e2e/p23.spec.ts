// P23: Ayarlar > AI hesapları: giriş rozeti, yeniden adlandırma, iki adımlı silme, varsayılan yapma, dar ekranda taşma yok.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

type Acc = {
  id: string; label: string; tool: "claude" | "agy" | "codex"; order: number;
  uses_home_config: boolean; launch_default: boolean; logged_in: boolean | null;
};

async function mockAccounts(page: Page) {
  let accounts: Acc[] = [
    { id: "claude-ana", label: "Ana", tool: "claude", order: 1, uses_home_config: true, launch_default: true, logged_in: true },
    { id: "hesap2", label: "Okul", tool: "claude", order: 2, uses_home_config: false, launch_default: false, logged_in: null },
    { id: "codex-ana", label: "Ana", tool: "codex", order: 1, uses_home_config: true, launch_default: true, logged_in: false },
  ];
  const cmds: { cmd: string; data: Record<string, unknown> }[] = [];
  const recompute = (tool: string, id: string) => {
    accounts = accounts.map((a) => (a.tool === tool ? { ...a, launch_default: a.id === id } : a));
  };

  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      cmds.push({ cmd: req.cmd, data: req.data ?? {} });
      const reply = (ok: boolean, data: unknown) =>
        ws.send(JSON.stringify({ v: 1, id: req.id, ok, ...(ok ? { data } : { error: data }) }));
      const id = String(req.data?.id ?? "");
      switch (req.cmd) {
        case "hello":
          reply(true, { protocol_version: 1, daemon_version: "0.1.0-p23" });
          break;
        case "snapshot":
          reply(true, { projects: [], terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {}, accounts });
          break;
        case "account.list":
          reply(true, { accounts });
          break;
        case "account.rename": {
          const label = String(req.data?.label ?? "").trim();
          if (accounts.some((a) => a.id !== id && a.tool === "claude" && a.label.toLocaleLowerCase("tr") === label.toLocaleLowerCase("tr"))) {
            reply(false, { code: "bad_request", message: `hesap adlandırılamadı: bu araçta '${label}' adlı bir hesap zaten var` });
            break;
          }
          accounts = accounts.map((a) => (a.id === id ? { ...a, label } : a));
          reply(true, { accounts });
          break;
        }
        case "account.remove":
          accounts = accounts.filter((a) => a.id !== id);
          reply(true, { accounts });
          break;
        case "account.set_default": {
          const acc = accounts.find((a) => a.id === id);
          if (acc) recompute(acc.tool, id);
          reply(true, { accounts });
          break;
        }
        default:
          reply(true, {});
      }
    });
  });
  return { cmds, list: () => accounts };
}

test("P23: hesap satırları — giriş rozeti, adlandır, varsayılan, iki adımlı silme", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const mock = await mockAccounts(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/ayarlar/hesaplar`);
  await expect(page.getByRole("heading", { name: "Ayarlar", level: 1 })).toBeVisible();
  const box = page.getByRole("region", { name: "AI hesapları" });

  const ana = box.getByTestId("hesap-claude-ana");
  const okul = box.getByTestId("hesap-hesap2");
  const codex = box.getByTestId("hesap-codex-ana");
  await expect(ana).toContainText("Girişli");
  await expect(okul).toContainText("Belirsiz");
  await expect(okul.getByRole("button", { name: "Girişi dene" })).toBeVisible();
  await expect(codex).toContainText("Giriş yok");
  // P24: kullanıcının adı önde, teknik kimlik ikincil; tek "Varsayılan" rozeti; "ana hesap" yalnız ipucu
  await expect(ana.locator(".account-name")).toHaveText("Ana");
  await expect(ana.locator(".account-sub")).toContainText("claude-ana");
  await expect(ana.locator(".account-chip")).toHaveText("Varsayılan");
  await expect(codex.locator(".account-chip")).toHaveCount(0); // codex tek hesap
  await expect(ana.getByRole("button", { name: "Sil" })).toHaveCount(0); // Ana silinemez
  await expect(codex.getByRole("button", { name: "Giriş yap" })).toBeVisible();
  await expect(box.getByRole("combobox", { name: "Araç" }).locator("option")).toHaveText(["Claude Code", "Codex"]);
  await expect.poll(() => mock.cmds.some((c) => c.cmd === "account.list")).toBe(true);
  await shot(page, "p23-1-hesaplar");

  // Yeniden adlandır: tekrar eden ad reddedilir, hata satırda görünür; sonra geçerli ad kaydedilir
  await okul.getByRole("button", { name: "Yeniden adlandır" }).click();
  const input = okul.getByRole("textbox", { name: "Yeni hesap adı" });
  await input.fill("ana");
  await okul.getByRole("button", { name: "Kaydet" }).click();
  await expect(okul.getByRole("alert")).toContainText("zaten var");
  await input.fill("İş");
  await okul.getByRole("button", { name: "Kaydet" }).click();
  await expect(okul).toContainText("İş");
  await expect(okul.getByRole("textbox")).toHaveCount(0);

  // Varsayılan yap
  await okul.getByRole("button", { name: "Varsayılan yap" }).click();
  await expect(okul.locator(".account-chip")).toHaveText("Varsayılan");
  await expect(ana.locator(".account-chip")).toHaveCount(0);
  await expect(okul.getByRole("button", { name: "Varsayılan yap" })).toHaveCount(0);
  await expect(ana.getByRole("button", { name: "Varsayılan yap" })).toBeVisible();

  // İki adımlı silme: ilk tık yalnız onay gösterir, Vazgeç iptal eder
  await okul.getByRole("button", { name: "Sil" }).click();
  await expect(okul.getByRole("group", { name: /silme onayı/ })).toBeVisible();
  expect(mock.cmds.some((c) => c.cmd === "account.remove")).toBe(false);
  await shot(page, "p23-2-silme-onayi");
  await okul.getByRole("button", { name: "Vazgeç" }).click();
  expect(mock.cmds.some((c) => c.cmd === "account.remove")).toBe(false);
  await okul.getByRole("button", { name: "Sil" }).click();
  await okul.getByRole("button", { name: "Evet, sil" }).click();
  await expect(box.getByTestId("hesap-hesap2")).toHaveCount(0);
  expect(mock.cmds.filter((c) => c.cmd === "account.remove").map((c) => c.data.id)).toEqual(["hesap2"]);

  // Dar pencerede hesap satırları kutudan taşmaz
  for (const width of [800, 420]) {
    await page.setViewportSize({ width, height: 900 });
    await codex.scrollIntoViewIfNeeded();
    const overflow = await box.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return [...el.querySelectorAll(".account-row *")].some((c) => c.getBoundingClientRect().right > r.right + 1);
    });
    expect(overflow, `hesap satırı taşıyor (${width}px)`).toBe(false);
  }
  await shot(page, "p23-3-hesaplar-dar");
});
