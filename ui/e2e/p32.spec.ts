// P32: terminalde Ctrl+F (canlı tampon, Türkçe i/İ), "Kayıtta ara" (disk), "Dünkü çıktı" görüntüleyici (ANSI renkli,
// salt okunur), gizli terminalde kayıt düğmeleri kapalı, kayıt durdu uyarısı.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

test.use({ viewport: { width: 1440, height: 900 } });

const now = Date.now();
const dayStart = new Date(new Date(now).getFullYear(), new Date(now).getMonth(), new Date(now).getDate() - 1).getTime();
const YDAY = dayStart + 14 * 3600_000; // dün 14:00
const term = (id: string, hidden: boolean) => ({
  id, launch_id: `l-${id}`, project_id: "masa", profile: "pwsh", title: hidden ? "gizli pwsh" : "pwsh 1", cwd: "C:\\code\\masa",
  status: "running", started_at: now, last_activity_at: now, account_id: null, account_label: null, worktree_id: null,
  limit_reached: false, hidden,
});
const LIVE = Array.from({ length: 120 }, (_, i) => (i === 10 ? "Rapor: İSTANBUL şubesi" : i === 90 ? "istanbul yolu ılık" : `satir ${i} sıradan çıktı`)).join("\r\n") + "\r\n";
const OLD = "\x1b[31mKIRMIZI-HATA\x1b[0m dünkü derleme bitti\r\n\x1b[32mYESIL-TAMAM\x1b[0m testler geçti\r\nİstanbul'dan çıkış kaydı\r\n";

async function mockDaemon(page: Page, ids: string[] = ["t1"], hiddenIds: string[] = []) {
  const calls: { cmd: string; data: Record<string, unknown> }[] = [];
  let push: ((event: string, data: unknown) => void) | null = null;
  await page.routeWebSocket(/\/ws\/term\//, (ws) => {
    ws.onMessage((raw) => { if (typeof raw === "string" && raw.includes("attach")) ws.send(Buffer.from(LIVE, "utf-8")); });
  });
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    push = (event, data) => ws.send(JSON.stringify({ v: 1, seq: 1, event, data }));
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      calls.push({ cmd: req.cmd, data: req.data });
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      switch (req.cmd) {
        case "hello": reply({ protocol_version: 1, daemon_version: "0.1.0-p32" }); break;
        case "snapshot":
          reply({
            projects: [{ id: "masa", name: "Masa", folder: "C:\\code\\masa", workers: [] }],
            terminals: ids.map((id) => term(id, hiddenIds.includes(id))), agents: [], tasks: [], attention: [], limit: null, settings: {},
            accounts: [], profiles: [{ name: "pwsh", label: "PowerShell" }],
          });
          break;
        case "termlog.search":
          reply({ hits: [{ terminal_id: "old1", seq: 4, start_ms: YDAY, line: "İstanbul'dan çıkış kaydı" }] });
          break;
        case "termlog.list":
          reply({ state: "ok", dropped: 0, recordings: [
            { terminal_id: "old1", project_id: "masa", profile: "pwsh", cwd: "C:\\code\\masa", title: "pwsh dünkü", started_ms: YDAY - 3600_000,
              last_ms: YDAY + 600_000, segments: 2, disk_bytes: 4096, live: false },
            { terminal_id: "old0", project_id: "masa", profile: "pwsh", cwd: "C:\\code\\masa", title: "eski hafta", started_ms: YDAY - 6 * 86400_000,
              last_ms: YDAY - 6 * 86400_000 + 1000, segments: 1, disk_bytes: 100, live: false }] });
          break;
        case "termlog.segments":
          reply({ segments: [{ seq: 3, start_ms: YDAY, end_ms: YDAY + 59_000, disk_bytes: 2048 }, { seq: 4, start_ms: YDAY + 60_000, end_ms: YDAY + 119_000, disk_bytes: 2048 }] });
          break;
        case "termlog.read":
          reply({ data_b64: Buffer.from(OLD, "utf-8").toString("base64"), offset: 0, next_offset: null, total: Buffer.byteLength(OLD) });
          break;
        default: reply({});
      }
    });
  });
  return { calls, push: (e: string, d: unknown) => push?.(e, d) };
}

const selection = (page: Page) => page.evaluate(() => {
  const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
  const reg = (window as unknown as { __masaTerms?: Map<string, { getSelection(): string }> }).__masaTerms;
  return reg?.get(id ?? "")?.getSelection() ?? "";
});
const liveText = (page: Page) => page.evaluate(() => {
  const id = document.querySelector<HTMLElement>(".xterm-box:not([hidden])")?.dataset.term;
  const reg = (window as unknown as { __masaTerms?: Map<string, { buffer: { active: { length: number; getLine(i: number): { translateToString(t: boolean): string } | undefined } } }> }).__masaTerms;
  const b = reg?.get(id ?? "")?.buffer.active;
  if (!b) return "";
  const out: string[] = [];
  for (let i = 0; i < b.length; i++) out.push(b.getLine(i)?.translateToString(true) ?? "");
  return out.join("\n");
});

test("P32: Ctrl+F canlı arama, kayıtta ara, dünkü çıktı görüntüleyici", async ({ page }) => {
  const m = await mockDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/terminaller`);
  await expect.poll(() => liveText(page)).toContain("istanbul yolu");
  await page.locator(".xterm-box:not([hidden]) .xterm-host").click({ position: { x: 40, y: 40 } });
  await page.keyboard.press("Control+KeyF");
  const bar = page.getByRole("search");
  await expect(bar).toBeVisible();
  const input = bar.getByRole("textbox", { name: "Terminalde ara" });
  await expect(input).toBeFocused();
  await input.fill("istanbul"); // küçük harf: İSTANBUL ve istanbul eşleşir
  await expect(bar).toContainText("2/2"); // geriye doğru arama: en yeni eşleşmeden başlar
  await expect.poll(() => selection(page)).toBe("istanbul");
  await input.press("Enter"); // daha eskiye
  await expect(bar).toContainText("1/2");
  await expect.poll(() => selection(page)).toBe("İSTANBUL");
  await input.press("Enter"); // en eskiden sonra başa (en yeniye) sarar
  await expect(bar).toContainText("2/2");
  await input.press("Shift+Enter"); // daha yeniye: sarar
  await expect(bar).toContainText("1/2");
  await input.fill("yoksuz");
  await expect(bar).toContainText("eşleşme yok");
  await input.fill("istanbul");
  await shot(page, "p32-1-bulma-cubugu");
  await bar.getByRole("button", { name: "Kayıtta ara" }).click();
  expect(m.calls.find((c) => c.cmd === "termlog.search")?.data).toEqual({ query: "istanbul", terminal_id: "t1", limit: 30 });
  await bar.getByRole("listitem").first().click();
  const dlg = page.getByRole("dialog", { name: "Terminal kaydı" });
  await expect(dlg).toBeVisible();
  await expect(dlg.getByTestId("tlog-term")).toContainText("KIRMIZI-HATA");
  expect(m.calls.find((c) => c.cmd === "termlog.read")?.data).toMatchObject({ terminal_id: "old1", seq: 4, offset: 0 });
  await expect(dlg).toContainText("Salt okunur");
  await expect(dlg.getByRole("textbox", { name: "Terminalde ara" })).toHaveValue("istanbul"); // sorgu taşındı
  await expect(dlg).toContainText("1/1");
  await shot(page, "p32-2-kayit-goruntuleyici");
  // görüntüleyici girdi kabul etmez: yazı terminale/oturuma gitmez
  await page.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);
  await bar.getByRole("button", { name: "Dünkü çıktı" }).click();
  const day = page.getByRole("dialog", { name: "Terminal kaydı" });
  await expect(day.getByRole("list", { name: "Kayıtlar" }).getByRole("listitem")).toHaveCount(1); // 6 gün öncesi süzüldü
  expect(m.calls.filter((c) => c.cmd === "termlog.list").at(-1)?.data).toEqual({ project_id: "masa", profile: "pwsh" });
  await day.getByRole("button", { name: /pwsh dünkü/ }).click();
  await expect(day.getByTestId("tlog-term")).toContainText("dünkü derleme bitti");
  await expect(day.locator(".xterm-fg-1").first()).toHaveText("KIRMIZI-HATA"); // ANSI renk korunur
  await expect(day.locator(".xterm-fg-2").first()).toHaveText("YESIL-TAMAM");
  await expect(day.getByRole("combobox", { name: "Kayıt parçası" })).toBeVisible();
  await shot(page, "p32-3-dunku-cikti");
});

test("P32: gizli terminalde kayıt düğmeleri kapalı ve açıklama var", async ({ page }) => {
  const m = await mockDaemon(page, ["h1"], ["h1"]);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/terminaller`);
  await expect.poll(() => liveText(page)).toContain("istanbul yolu");
  await page.locator(".xterm-box:not([hidden]) .xterm-host").click({ position: { x: 40, y: 40 } });
  await page.keyboard.press("Control+KeyF");
  const bar = page.getByRole("search");
  await bar.getByRole("textbox", { name: "Terminalde ara" }).fill("istanbul");
  await expect(bar).toContainText("2/2"); // canlı tampon yine aranır
  await expect(bar.getByRole("button", { name: "Kayıtta ara" })).toBeDisabled();
  await expect(bar.getByRole("button", { name: "Dünkü çıktı" })).toBeDisabled();
  await expect(bar).toContainText("Gizli oturum: çıktı diske kaydedilmez.");
  await shot(page, "p32-4-gizli-oturum");
  await page.keyboard.press("Escape");
  await expect(bar).toHaveCount(0);
  expect(m.calls.some((c) => c.cmd.startsWith("termlog."))).toBe(false);
});

test("P32: kayıt durdu uyarısı bir kez, terminal çalışmaya devam eder", async ({ page }) => {
  const m = await mockDaemon(page);
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/terminaller`);
  await expect.poll(() => liveText(page)).toContain("istanbul yolu");
  m.push("termlog.state", { state: "failed", message: "terminal kaydı durdu: Disk dolu", dropped: 12 });
  await expect(page.getByText(/Terminal kaydı durdu/)).toBeVisible();
  await expect(page.locator(".xterm-box:not([hidden]) .xterm")).toBeVisible();
  await shot(page, "p32-5-kayit-durdu");
});
