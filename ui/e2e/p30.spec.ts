// P30: önerili yazma (fark önizleme → onay → yazıldı; çakışmada "dosya değişti" + güncel fark) ve gizli oturum.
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
const OLD = "2026-11-16 01:00 · claude · eski iş";
// görev 3 günden eskiyse "eski" bölümüne düşer: başlangıç her koşuda bir saat önce (sabit tarih zamanla kırılıyordu)
const RECENT = ((d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:00`)(new Date(Date.now() - 3_600_000));
const SHA1 = "a".repeat(64), SHA2 = "b".repeat(64), SHA3 = "c".repeat(64);
const term = (id: string, over: Record<string, unknown> = {}) => ({
  id, launch_id: `l-${id}`, project_id: "masa", profile: "claude", title: `claude ${id}`, cwd: "C:\\code\\masa",
  status: "running", started_at: now, last_activity_at: now, account_id: null, account_label: null, worktree_id: null,
  limit_reached: false, ...over,
});
const diff = (text: string) => [
  { op: "hunk", text: "@@ -6,3 +6,2 @@" }, { op: "ctx", text: "## Şu an çalışan" }, { op: "del", text },
  { op: "ctx", text: "" },
];

interface Opts { conflictFirst?: boolean; terminals?: unknown[] }

async function mockDaemon(page: Page, opts: Opts = {}) {
  const calls: { cmd: string; data: Record<string, unknown> }[] = [];
  let applies = 0;
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      calls.push({ cmd: req.cmd, data: req.data });
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      switch (req.cmd) {
        case "hello": reply({ protocol_version: 1, daemon_version: "0.1.0-p30" }); break;
        case "snapshot":
          reply({
            projects: [{ id: "masa", name: "Masa", folder: "C:\\code\\masa",
              workers: [{ text: OLD, stale: true }] }],
            terminals: opts.terminals ?? [], agents: [], attention: [], limit: null, settings: {}, accounts: [],
            tasks: [{ id: "g1", project: "Masa", title: "P30 yazıcı", status: "çalışıyor", model: "opus", started: RECENT }],
            profiles: [{ name: "pwsh", label: "PowerShell" }, { name: "claude", label: "Claude Code" }],
          });
          break;
        case "project.get":
          reply({ project: { id: "masa", name: "Masa", workers: [{ text: OLD, stale: true }] },
            handoff: { next_step: "P30 arayüzü" }, decisions: [] });
          break;
        case "vault.propose":
          reply({ kind: req.data.kind, path: "projeler/Masa/Masa.md", sha256: SHA1, truncated: false,
            diff: req.data.kind === "handoff.next_step"
              ? [{ op: "del", text: "- **Sıradaki Adım:** P30 arayüzü" }, { op: "add", text: `- **Sıradaki Adım:** ${req.data.value}` }]
              : diff(`- ${OLD}`) });
          break;
        case "vault.apply":
          applies += 1;
          if (opts.conflictFirst && applies === 1) {
            reply({ status: "conflict", sha256: SHA2, message: "dosya siz bakarken değişti", proposal: {
              kind: req.data.kind, path: "projeler/Masa/Masa.md", sha256: SHA2, truncated: false,
              diff: [...diff(`- ${OLD}`), { op: "ctx", text: "Ada elle ekledi" }] } });
          } else reply({ status: "written", sha256: SHA3 });
          break;
        case "terminal.open": reply(term("n1", { hidden: req.data.hidden === true })); break;
        case "terminal.set_hidden": reply(term(String(req.data.id), { hidden: req.data.hidden })); break;
        default: reply({});
      }
    });
  });
  return calls;
}

const open = (page: Page, hash: string) => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);

test("P30: bayat çalışan satırı — fark önizleme, onayla, yazıldı", async ({ page }) => {
  const calls = await mockDaemon(page);
  await open(page, "#/proje/masa");
  await page.getByRole("button", { name: `Sil: ${OLD}` }).click();
  const dlg = page.getByRole("dialog", { name: "Bayat çalışan satırını sil" });
  await expect(dlg.getByLabel("Fark önizlemesi")).toContainText(OLD);
  await expect(dlg).toContainText("projeler/Masa/Masa.md");
  expect(calls.some((c) => c.cmd === "vault.apply")).toBe(false); // önizleme yazmaz
  await shot(page, "p30-1-fark-onizleme");
  await dlg.getByRole("button", { name: "Onayla ve yaz" }).click();
  await expect(dlg).toContainText("Vault'a yazıldı.");
  const apply = calls.find((c) => c.cmd === "vault.apply")!;
  expect(apply.data).toEqual({ kind: "worker.remove", project_id: "masa", target: OLD, base_sha256: SHA1 });
  await dlg.getByRole("button", { name: "Kapat" }).click();
  await expect(dlg).toHaveCount(0);
});

test("P30: çakışmada ezmez, 'dosya değişti' ve güncel farkla yeniden onay", async ({ page }) => {
  const calls = await mockDaemon(page, { conflictFirst: true });
  await open(page, "#/proje/masa");
  await page.getByRole("button", { name: `Sil: ${OLD}` }).click();
  const dlg = page.getByRole("dialog", { name: "Bayat çalışan satırını sil" });
  await dlg.getByRole("button", { name: "Onayla ve yaz" }).click();
  await expect(dlg.getByRole("alert")).toContainText("Dosya değişti");
  await expect(dlg.getByLabel("Fark önizlemesi")).toContainText("Ada elle ekledi");
  await shot(page, "p30-2-cakisma");
  await dlg.getByRole("button", { name: "Onayla ve yaz" }).click();
  await expect(dlg).toContainText("Vault'a yazıldı.");
  const applies = calls.filter((c) => c.cmd === "vault.apply").map((c) => c.data.base_sha256);
  expect(applies).toEqual([SHA1, SHA2]);
});

test("P30: sıradaki adım düzenleme ve görev durumu önizlemeyle", async ({ page }) => {
  const calls = await mockDaemon(page);
  await open(page, "#/proje/masa");
  await page.getByRole("button", { name: "Düzenle" }).click();
  await page.getByLabel("Yeni sıradaki adım").fill("P30 denetimi");
  await page.getByRole("button", { name: "Farkı göster" }).click();
  const dlg = page.getByRole("dialog", { name: "Sıradaki adımı düzenle" });
  await expect(dlg).toContainText("P30 denetimi");
  await dlg.getByRole("button", { name: "Vazgeç" }).click();
  expect(calls.some((c) => c.cmd === "vault.apply")).toBe(false);

  await open(page, "#/panel/tasks");
  await page.getByLabel("Durum: P30 yazıcı").selectOption("test bekliyor");
  await page.getByRole("button", { name: "Durumu değiştir" }).click();
  const d2 = page.getByRole("dialog", { name: "Görev durumunu değiştir" });
  await expect(d2.getByLabel("Fark önizlemesi")).toBeVisible();
  await shot(page, "p30-3-gorev-durumu");
  await d2.getByRole("button", { name: "Onayla ve yaz" }).click();
  await expect(d2).toContainText("Vault'a yazıldı.");
  expect(calls.find((c) => c.cmd === "vault.apply")?.data).toMatchObject({ kind: "task.status", target: "g1", value: "test bekliyor" });
});

test("P30: gizli oturum — başlatma anahtarı, sekme rozeti, terminal anahtarı", async ({ page }) => {
  const calls = await mockDaemon(page, { terminals: [term("t1", { hidden: true, title: "gizli iş" })] });
  await open(page, "#/terminaller/t1");
  await expect(page.getByRole("tab", { name: /gizli iş/ })).toContainText("gizli");
  await shot(page, "p30-4-gizli-rozet");
  await page.getByRole("button", { name: "Gizliliği kaldır" }).click();
  await expect.poll(() => calls.find((c) => c.cmd === "terminal.set_hidden")?.data).toEqual({ id: "t1", hidden: false });
  await expect(page.getByRole("button", { name: "Gizli yap" })).toBeVisible();
});

test("P30: başlatma panelinde 'Gizli oturum' terminal.open'a gider", async ({ page }) => {
  const calls = await mockDaemon(page);
  await open(page, "#/terminaller");
  await page.getByLabel("Gizli oturum").check();
  await page.locator(".term-hold").getByRole("button", { name: /Claude/ }).first().click();
  await expect.poll(() => calls.find((c) => c.cmd === "terminal.open")?.data.hidden).toBe(true);
});
