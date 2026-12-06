// arkadas-ui: sihirbazın 5. adımına (araclar) gerçekten ulaşılır; 900/720 px'te eylem çubuğu görünür; Kur sihirbazı kapatmaz;
// bitiş ekranı --managed modda tepsiden Çık demez, odak kaybolsa da Esc kapatır; EN seçimi adım ve düğmeleri İngilizce yapar.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOT = process.env.MASA_SHOTS_ARKADAS ?? "";

interface SentCmd {
  id: string;
  cmd: string;
  data: Record<string, unknown>;
}

function setupWizardWs(page: Page, opts?: { managedRestart?: boolean }) {
  const sent: SentCmd[] = [];
  const managed = opts?.managedRestart ?? true;
  const tools = [
    { target: "claude", state: "eski", version: "1.0.0", path: "C:/bin/claude.exe", note: null, manual_url: "https://example.test/claude" },
    { target: "agy", state: "yok", version: null, path: null, note: null, manual_url: "https://example.test/agy" },
  ];
  const baseConfig = {
    vault_root: "D:/yok-vault",
    vault_ok: false,
    code_root: "D:/Kod",
    code_ok: true,
    accounts: 0,
    local_file: false,
    restart_needed: false,
  };
  let busy: string | null = null;
  let last: Array<{ target: string; phase: string; message: string }> = [];

  void page.routeWebSocket(/\/ws\/control$/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw)) as SentCmd;
      sent.push(req);
      if (req.cmd === "setup.status") {
        ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data: { tools, config: baseConfig, busy, last } }));
        return;
      }
      if (req.cmd === "setup.wizard_status") {
        ws.send(JSON.stringify({
          v: 1,
          id: req.id,
          ok: true,
          data: {
            completed: false,
            current_step: "dil",
            lang: "tr",
            user_name: "",
            vault_root: "",
            code_root: "D:/Kod",
            selected_tools: ["claude", "agy"],
            skill_profile: "yazilim",
            detected_tools: [
              { target: "claude", state: "eski", version: "1.0.0", path: "C:/bin/claude.exe", manual_url: "https://example.test/claude" },
              { target: "agy", state: "yok", version: null, path: null, manual_url: "https://example.test/agy" },
              { target: "codex", state: "yok", version: null, path: null, manual_url: "https://example.test/codex" },
              { target: "gemini", state: "yok", version: null, path: null, manual_url: "https://example.test/gemini" },
              { target: "obsidian", state: "yok", version: null, path: null, manual_url: "https://example.test/obsidian" },
            ],
          },
        }));
        return;
      }
      if (req.cmd === "setup.inspect_vault") {
        const path = String(req.data.path ?? "D:/YeniVault");
        ws.send(JSON.stringify({
          v: 1,
          id: req.id,
          ok: true,
          data: { path, mode: "yeni_iskelet", can_write: true, has_skills: false, is_onedrive: false },
        }));
        return;
      }
      if (req.cmd === "setup.install") {
        const target = String(req.data.target ?? "agy");
        busy = target;
        last = [{ target, phase: "kuruluyor", message: "Kuruluyor (test)" }];
        ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data: { tools, config: baseConfig, busy, last } }));
        ws.send(JSON.stringify({ v: 1, event: "setup.progress", data: { target, phase: "kuruluyor", message: "Kuruluyor (test)" } }));
        setTimeout(() => {
          busy = null;
          last = [{ target, phase: "bitti", message: "Kuruldu" }];
          ws.send(JSON.stringify({ v: 1, event: "setup.progress", data: { target, phase: "bitti", message: "Kuruldu" } }));
        }, 120);
        return;
      }
      if (req.cmd === "setup.wizard_submit") {
        const cfg = { ...baseConfig, vault_ok: true, local_file: true, restart_needed: !managed };
        ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data: { tools, config: cfg, busy: null, last } }));
        return;
      }
      server.send(raw);
    });
    server.onMessage((m) => {
      const msg = JSON.parse(String(m));
      if (msg?.data?.settings && "setup_dismissed" in msg.data.settings) {
        delete msg.data.settings.setup_dismissed;
        ws.send(JSON.stringify(msg));
      } else {
        ws.send(m);
      }
    });
  });

  return sent;
}

async function advanceToAraclar(page: Page) {
  const dialog = page.getByRole("dialog", { name: "İlk kurulum" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByTestId("sihirbaz-adim-dil")).toBeVisible();
  await expect(dialog.getByTestId("sihirbaz-neden")).toContainText("Neden soruyoruz?");
  await expect(dialog.getByRole("button", { name: "Araç görünümü" })).toBeVisible();

  // Adım 1 (dil) -> Adım 2 (hitap) -> Adım 3 (vault)
  await dialog.getByRole("button", { name: "İleri" }).click();
  await expect(dialog.getByTestId("sihirbaz-adim-hitap")).toBeVisible();
  await dialog.getByRole("button", { name: "İleri" }).click();
  await expect(dialog.getByTestId("sihirbaz-adim-vault")).toBeVisible();

  // Adım 3 (vault): klasör yaz + Klasörü denetle -> İleri etkinleşir
  await expect(dialog.getByRole("button", { name: "İleri" })).toBeDisabled();
  await dialog.getByLabel("Vault yeri").fill("D:/YeniVault");
  await dialog.getByRole("button", { name: "Klasörü denetle" }).click();
  await expect(dialog.getByTestId("sihirbaz-vault-durum")).toContainText("Boş klasör");
  await expect(dialog.getByRole("button", { name: "İleri" })).toBeEnabled();

  // Adım 4 (kod) -> Adım 5 (araclar)
  await dialog.getByRole("button", { name: "İleri" }).click();
  await expect(dialog.getByTestId("sihirbaz-adim-kod")).toBeVisible();
  await dialog.getByRole("button", { name: "İleri" }).click();
  await expect(dialog.getByTestId("sihirbaz-adim-araclar")).toBeVisible();
  return dialog;
}

for (const h of [900, 720]) {
  test(`arkadas-ui: ${h} px yükseklikte Adım 5 (araclar) eylem çubuğu görünür ve Kur sihirbazı kapatmaz`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: h });
    const sent = setupWizardWs(page, { managedRestart: true });
    await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/ayarlar/gelismis`);
    const dialog = await advanceToAraclar(page);

    const nextBtn = dialog.getByRole("button", { name: "İleri" });
    const box = await nextBtn.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.y + box!.height).toBeLessThanOrEqual(h);

    // Adım 5'te Antigravity satırında "Kur" basınca kurulum başlar, ilerleme görünür ve sihirbaz KAPANMAZ
    const agyRow = dialog.getByTestId("sihirbaz-arac-agy");
    await agyRow.getByRole("button", { name: "Kur", exact: true }).click();
    await expect.poll(() => sent.some((c) => c.cmd === "setup.install" && c.data.target === "agy")).toBe(true);
    await expect(dialog.getByTestId("sihirbaz-adim-araclar")).toBeVisible();
    await expect(agyRow).toContainText("Kuruldu");
    // Kur -> busy -> Kuruldu geçişinde düğme DOM'dan kalkınca odak diyalog içinde korunur (rootRef bağlı)
    await expect(dialog.locator(":focus")).toHaveCount(1);

    if (SHOT && h === 900) await page.screenshot({ path: `${SHOT}/kurulum-adim5-900.png` });

    // Adım 6 (profil) -> Kur (submit) -> bitiş ekranı (--managed: tepsiden Çık istemez) -> Esc kapatır ve setup_dismissed yazar
    await nextBtn.click();
    await expect(dialog.getByTestId("sihirbaz-adim-profil")).toBeVisible();
    await dialog.getByRole("button", { name: "Kur", exact: true }).click();
    const done = dialog.getByTestId("sihirbaz-bitti");
    await expect(done).toBeVisible();
    await expect(done).not.toContainText("sistem tepsisindeki");

    // Odak geçişi sonrası Esc pencere düzeyinde de diyaloğu kapatır ve setup_dismissed kaydeder
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect.poll(() => sent.some((c) => c.cmd === "settings.set" && c.data.key === "setup_dismissed")).toBe(true);
  });
}

test("arkadas-ui: EN seçimi tüm adım başlıklarını ve düğmeleri İngilizce yapar; 420px genişlikte taşma yok", async ({ page }) => {
  await page.setViewportSize({ width: 420, height: 760 });
  setupWizardWs(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}`);
  const dialog = page.locator(".setup-dialog");
  await expect(page.getByRole("dialog", { name: "İlk kurulum" })).toBeVisible();

  await dialog.getByRole("radio", { name: /English \(EN\)/ }).click();
  await expect(page.getByRole("dialog", { name: "Initial setup" })).toBeVisible();
  await expect(dialog).toContainText("Step 1 / 6 · Language");
  await expect(dialog.getByRole("button", { name: "Next" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Skip" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Tool view" })).toBeVisible();

  await dialog.getByRole("button", { name: "Next" }).click();
  await expect(dialog).toContainText("Step 2 / 6 · Name");
  await dialog.getByRole("button", { name: "Next" }).click();
  await expect(dialog).toContainText("Step 3 / 6 · Vault location");
  await expect(dialog.getByRole("button", { name: "Check folder" })).toBeVisible();

  const dlgBox = await dialog.boundingBox();
  expect(dlgBox).not.toBeNull();
  expect(dlgBox!.x).toBeGreaterThanOrEqual(0);
  expect(dlgBox!.x + dlgBox!.width).toBeLessThanOrEqual(420);
  const dlgOverflow = await dialog.evaluate((el) => el.scrollWidth > el.clientWidth + 1);
  expect(dlgOverflow).toBe(false);
});
