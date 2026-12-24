// P34: worktree görünümü (silme onayı, engelli satır, eski daemon yedeği) ve başlatma şablonları.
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
const wt = (id: string, over: Record<string, unknown> = {}) => ({
  id, path: `C:\\code\\masa\\.claude\\worktrees\\${id}`, branch: `paket/${id}`, detached: false, is_main: false,
  missing: false, prunable: false, locked: false, lock_reason: null, changed: 0,
  commit: { hash: "abc1234", subject: "Bitmiş iş", ts: now - 3_600_000 }, merged: true, terminals: [],
  removable: true, blocked_reason: null, ...over,
});
const LIST = [
  wt("main", { path: "C:\\code\\masa", branch: "master", is_main: true, removable: false }),
  wt("bitti"),
  wt("surer", { merged: false, removable: false, blocked_reason: "Birleşmemiş dal: önce birleştirin", changed: 3 }),
  wt("kilitli", { locked: true, removable: false, blocked_reason: "Kilitli worktree" }),
  wt("terminalli", { terminals: ["t1"], removable: false, blocked_reason: "İçinde çalışan terminal var" }),
];
const TPLS = [
  { id: "denetci", label: "Denetçi", profile: "claude", where: "project", prompt: "Denetle: {proje}", builtin: true },
  { id: "sef", label: "Şef notu", profile: "claude", where: "chief", prompt: "", builtin: true },
];
const term = (id: string) => ({
  id, launch_id: `l-${id}`, project_id: "masa", profile: "claude", title: `claude ${id}`, cwd: "C:\\code\\masa",
  status: "running", started_at: now, last_activity_at: now, account_id: null, account_label: null, worktree_id: null,
  limit_reached: false,
});

interface Opts { legacy?: boolean; removeFails?: boolean; noTerminals?: boolean }

async function mockDaemon(page: Page, opts: Opts = {}) {
  const calls: { cmd: string; data: Record<string, unknown> }[] = [];
  let items = [...LIST];
  let tpls = [...TPLS];
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      calls.push({ cmd: req.cmd, data: req.data });
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      const fail = (code: string, message: string) =>
        ws.send(JSON.stringify({ v: 1, id: req.id, ok: false, error: { code, message } }));
      switch (req.cmd) {
        case "hello": reply({ protocol_version: 1, daemon_version: "0.1.0-p34" }); break;
        case "snapshot":
          reply({
            projects: [{ id: "masa", name: "Masa", folder: "C:\\code\\masa", workers: [] }],
            terminals: opts.noTerminals ? [] : [term("t1")], agents: [], attention: [], limit: null, settings: {}, accounts: [], tasks: [],
            profiles: [{ name: "claude", label: "Claude Code", first_prompt: true }],
          });
          break;
        case "project.get":
          reply({ project: { id: "masa", name: "Masa", workers: [] }, handoff: {}, decisions: [],
            git: { branch: "master", detached: false, ahead: 0, behind: 0, changed: 0,
              worktrees: [{ id: "bitti", path: LIST[1]!.path, branch: "paket/bitti" }] } });
          break;
        case "worktree.list":
          if (opts.legacy) fail("unknown_command", "bilinmeyen komut");
          else reply({ project_id: "masa", available: true, items, truncated: false });
          break;
        case "worktree.remove":
          if (opts.removeFails) { fail("refused", "Birleşmemiş dal silinemez"); break; }
          items = items.filter((w) => w.id !== req.data.worktree_id);
          reply({ removed: true, branch_deleted: true, message: "Worktree ve dal silindi" });
          break;
        case "template.list": reply({ items: tpls }); break;
        case "template.save":
          tpls = [...tpls, { id: "yeni-sablon", label: String(req.data.label), profile: String(req.data.profile),
            where: String(req.data.where), prompt: String(req.data.prompt ?? ""), builtin: false }];
          reply({ items: tpls });
          break;
        case "template.delete": tpls = tpls.filter((t) => t.id !== req.data.id); reply({ items: tpls }); break;
        case "template.launch": reply(term("n1")); break;
        default: reply({});
      }
    });
  });
  return calls;
}

const open = (page: Page, hash = "#/proje/masa") => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);

test("P34: worktree listesi rozetler, engelli satırda Sil kapalı, onayla silinir", async ({ page }) => {
  const calls = await mockDaemon(page);
  await open(page);
  const sec = page.getByRole("group", { name: "Worktree'ler" });
  await expect(sec).toContainText("paket/bitti");
  await expect(sec).toContainText("birleşmemiş");
  await expect(sec).toContainText("kilitli");
  await expect(sec).toContainText("ana klasör");
  await expect(page.getByRole("button", { name: "paket/surer worktree'sini sil" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "paket/kilitli worktree'sini sil" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "paket/terminalli worktree'sini sil" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "master worktree'sini sil" })).toHaveCount(0);
  await shot(page, "p34-1-worktree-liste");
  await page.getByRole("button", { name: "paket/bitti worktree'sini sil" }).click();
  const dlg = page.getByRole("dialog", { name: "Worktree'yi sil" });
  await expect(dlg).toContainText("Zorla silme yok");
  expect(calls.some((c) => c.cmd === "worktree.remove")).toBe(false); // onaydan önce silmez
  await shot(page, "p34-2-silme-onayi");
  await dlg.getByRole("button", { name: "Sil", exact: true }).click();
  await expect(dlg).toHaveCount(0);
  await expect(sec.getByText("Worktree ve dal silindi")).toBeVisible();
  await expect(sec).not.toContainText("paket/bitti");
  expect(calls.find((c) => c.cmd === "worktree.remove")?.data).toEqual({ project_id: "masa", worktree_id: "bitti" });
});

test("P34: daemon silmeyi reddederse hata gösterilir, pencere açık kalır", async ({ page }) => {
  await mockDaemon(page, { removeFails: true });
  await open(page);
  await page.getByRole("button", { name: "paket/bitti worktree'sini sil" }).click();
  const dlg = page.getByRole("dialog", { name: "Worktree'yi sil" });
  await dlg.getByRole("button", { name: "Sil", exact: true }).click();
  await expect(dlg.getByRole("alert")).toContainText("Birleşmemiş dal silinemez");
});

test("P34: eski daemon (worktree.list yok) yalın listeye düşer", async ({ page }) => {
  await mockDaemon(page, { legacy: true });
  await open(page);
  await expect(page.getByText("Çalışma ağaçları (1)")).toBeVisible();
  await expect(page.getByRole("group", { name: "Worktree'ler" })).toHaveCount(0);
});

test("P34: şablon düğmesi template.launch gönderir; yeni şablon ekle/sil", async ({ page }) => {
  const calls = await mockDaemon(page, { noTerminals: true });
  await open(page, "#/terminaller");
  await expect(page.getByRole("button", { name: "Şef notu" })).toBeVisible(); // varsayılan hedef şef
  await page.getByRole("radio", { name: "Bir projede aç" }).click();
  await page.getByRole("checkbox", { name: "Gizli oturum" }).first().check(); // gizli seçim şablona da geçer
  await page.getByRole("button", { name: "Denetçi" }).first().click();

  await expect.poll(() => calls.find((c) => c.cmd === "template.launch")?.data).toMatchObject({ template_id: "denetci", project_id: "masa", hidden: true });
  await open(page, "#/terminaller"); // başlatma terminal görünümüne geçirir; düzenleme penceresi için boş sayfaya dön
  await page.getByRole("button", { name: "Şablonları düzenle" }).first().click();
  const dlg = page.getByRole("dialog", { name: "Başlatma şablonları" });
  await expect(dlg).toContainText("hazır");
  await expect(dlg.getByRole("button", { name: "Denetçi şablonunu sil" })).toHaveCount(0); // hazır silinemez
  await dlg.getByLabel("Şablon adı").fill("Kendi şablonum");
  await dlg.getByLabel("İlk mesaj").fill("Merhaba {proje}");
  await dlg.getByRole("button", { name: "Ekle" }).click();
  await expect(dlg.getByRole("list", { name: "Şablon listesi" })).toContainText("Kendi şablonum");
  expect(calls.find((c) => c.cmd === "template.save")?.data).toMatchObject({ label: "Kendi şablonum", where: "project", prompt: "Merhaba {proje}" });
  await shot(page, "p34-3-sablonlar");
  await dlg.getByRole("button", { name: "Kendi şablonum şablonunu sil" }).click();
  await expect(dlg.getByRole("list", { name: "Şablon listesi" })).not.toContainText("Kendi şablonum");
});
