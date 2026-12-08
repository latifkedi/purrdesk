// P24: tek başlatma düğmesi (ana ekran = sol çubuk = proje sayfası), hesap oku, Codex, daemon başlatma hatası ekranı.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

const ACCOUNTS = [
  { id: "claude-ana", label: "Ana", tool: "claude", order: 1, uses_home_config: true, launch_default: false, logged_in: true },
  { id: "hesap2", label: "Okul", tool: "claude", order: 2, uses_home_config: false, launch_default: true, logged_in: null },
  { id: "codex-ana", label: "Ana", tool: "codex", order: 1, uses_home_config: true, launch_default: true, logged_in: true },
];

async function mockDaemon(page: Page, codexAvailable = true) {
  const opens: Record<string, unknown>[] = [];
  const profiles = [
    { name: "pwsh", label: "PowerShell" }, { name: "claude", label: "Claude Code" }, { name: "agy", label: "Antigravity" },
    { name: "codex", label: "Codex", available: codexAvailable }, { name: "codex-giris", label: "Codex (giriş)", available: codexAvailable },
  ];
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      switch (req.cmd) {
        case "hello":
          reply({ protocol_version: 1, daemon_version: "0.1.0-p24" });
          break;
        case "snapshot":
          reply({
            projects: [{ id: "masa", name: "Masa", folder: "C:\\code\\masa", workers: [] }],
            terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {}, accounts: ACCOUNTS, profiles,
          });
          break;
        case "terminal.open": {
          opens.push(req.data);
          reply({
            id: `t${opens.length}`, launch_id: `l${opens.length}`, project_id: req.data.project_id ?? null, profile: req.data.profile,
            title: String(req.data.profile), cwd: "C:\\code", status: "running", started_at: 1, last_activity_at: 1,
            account_id: req.data.account_id ?? null, account_label: null, worktree_id: null, limit_reached: false,
          });
          break;
        }
        default:
          reply({});
      }
    });
  });
  return opens;
}

test("P24: ana ekran ve sol çubuk aynı davranır; tek tık varsayılan hesap, ok ile hesap seçimi", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const opens = await mockDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  const box = page.getByRole("region", { name: "Ajan başlat" });
  const claude = box.getByRole("button", { name: /^Claude/ }).first();
  await expect(claude).toContainText("Okul");
  await expect(box.getByRole("combobox", { name: "Başlatma hedefi" })).toHaveValue("");
  await expect(box.getByRole("button", { name: /^Codex/ })).toBeEnabled();
  await expect(box.getByRole("button", { name: "Codex hesabı seç" })).toHaveCount(0); // tek hesap
  await shot(page, "p24-1-ana-ekran");

  // Ok: hesap listesi; seçilen hesapla hemen başlatır (varsayılan değişmez)
  await box.getByRole("button", { name: "Claude hesabı seç" }).click();
  const menu = box.getByRole("menu", { name: "Claude hesabı" });
  await expect(menu.getByRole("menuitem")).toHaveCount(2);
  await shot(page, "p24-2-baslatici-hesap-menusu");
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(box.getByRole("button", { name: "Claude hesabı seç" })).toBeFocused(); // Esc odağı düğmeye döndürür
  await page.keyboard.press("Enter"); // klavyeyle aç
  await expect(menu).toBeVisible();
  await page.keyboard.press("Tab"); // menü öğesine, sonra menü dışına: kapanır
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  await expect(menu).toHaveCount(0);
  await box.getByRole("button", { name: "Claude hesabı seç" }).click();
  await menu.getByRole("menuitem", { name: /Ana/ }).click();
  await expect.poll(() => opens.length).toBe(1);
  expect(opens[0]).toEqual({ profile: "claude", project_id: null, account_id: "claude-ana" });

  // P26: sol çubukta tek "Yeni terminal"; terminal sayfasında "+ Yeni" menüsünü açar; tek tık varsayılan (Okul)
  await page.getByRole("navigation").getByRole("button", { name: "Yeni terminal" }).click();
  const newMenu = page.getByRole("dialog", { name: "Yeni terminal" });
  await expect(newMenu).toBeVisible();
  await expect(newMenu.getByRole("textbox", { name: "Hedef ara" })).toBeFocused();
  await shot(page, "p26-1-yeni-menusu");
  await newMenu.getByRole("button", { name: /^Claude/ }).first().click();
  await expect.poll(() => opens.length).toBe(2);
  expect(opens[1]).toEqual({ profile: "claude", project_id: null, account_id: "hesap2" });

  // Codex: hesabın CODEX_HOME'u daemon'da; arayüz hesap kimliğini yollar
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  await page.getByRole("region", { name: "Ajan başlat" }).getByRole("button", { name: /^Codex/ }).click();
  await expect.poll(() => opens.length).toBe(3);
  expect(opens[2]).toEqual({ profile: "codex", project_id: null, account_id: "codex-ana" });
});

test("P24: codex PATH'te yoksa Codex düğmesi pasif; dar ekranda başlatıcı taşmaz", async ({ page }) => {
  await mockDaemon(page, false);
  await page.setViewportSize({ width: 420, height: 900 });
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/`);
  const box = page.getByRole("region", { name: "Ajan başlat" });
  const codex = box.getByRole("button", { name: /^Codex/ });
  await expect(codex).toBeDisabled();
  await expect(codex).toHaveAttribute("title", /bulunamadı \(PATH\)/);
  await box.scrollIntoViewIfNeeded();
  const overflow = await box.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return [...el.querySelectorAll("*")].some((c) => c.getBoundingClientRect().right > r.right + 1);
  });
  expect(overflow, "başlatıcı 420px'te taşıyor").toBe(false);
  await shot(page, "p24-3-baslatici-dar");
});

test("P24: daemon başlamazsa neden, stderr kuyruğu, günlük yolu ve Tekrar dene görünür", async ({ page }) => {
  await page.addInitScript(() => {
    let calls = 0;
    (window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = {
      invoke: (cmd: string) => {
        if (cmd !== "daemon_info") return Promise.reject(new Error("izin yok"));
        calls += 1;
        (window as unknown as { __calls: number }).__calls = calls;
        return Promise.reject({
          reason: "Daemon açılamadı: Python paketi eksik ya da .venv bozuk (kur.cmd'yi yeniden çalıştır). Çıkış kodu 1.",
          log_path: "C:\\Users\\kullanici\\masa\\data\\logs\\daemon-start.log",
          tail: ["Traceback (most recent call last):", '  File "<frozen runpy>", line 198, in _run_module_as_main',
            "ModuleNotFoundError: No module named 'uvicorn'"],
        });
      },
    };
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/#/");
  const alert = page.getByRole("alert");
  await expect(alert.getByRole("heading", { name: "Purrdesk başlatılamadı" })).toBeVisible();
  await expect(alert).toContainText("Python paketi eksik");
  await expect(alert).toContainText("No module named 'uvicorn'");
  await expect(alert).toContainText("kullanici");
  await shot(page, "p24-4-daemon-baslatilamadi");
  const before = await page.evaluate(() => (window as unknown as { __calls: number }).__calls);
  await alert.getByRole("button", { name: "Tekrar dene" }).click();
  await expect.poll(() => page.evaluate(() => (window as unknown as { __calls: number }).__calls)).toBeGreaterThan(before);
  await page.setViewportSize({ width: 420, height: 800 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  expect(overflow, "hata ekranı 420px'te yatay taşıyor").toBe(false);
});
