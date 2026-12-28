// Ajan terminalinin sohbet görünümü gerçek Edge'de: uzun konuşmanın açılışı, yanıt gelirken kaydırma, bölme genişliği.
// Süreler "SOHBET" satırında günlüğe yazılır; sınırlar geniştir, yalnız kaba gerilemeyi yakalar.
import { expect, test } from "@playwright/test";
import type { Page, WebSocketRoute } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const now = Date.now();
interface Row { idx: number; role: string; kind: string; ts: number; text?: string; tool_name?: string; tool_input_json?: string; tool_output_text?: string }

/** 5 satırlık turlar: istem, okuma + çıktı, dosya değişikliği + çıktı, tablolu ve kodlu yanıt. */
function history(turns: number): Row[] {
  const rows: Row[] = [];
  const add = (r: Omit<Row, "idx" | "ts">) => rows.push({ ...r, idx: rows.length, ts: now - (turns * 6 - rows.length) * 1000 });
  for (let i = 0; i < turns; i++) {
    add({ role: "user", kind: "text", text: `İstem ${i}: bölme ayracını düzelt` });
    add({ role: "assistant", kind: "tool_call", tool_name: "Edit", tool_input_json: JSON.stringify({ file_path: `C:\\kod\\d${i}.ts`, old_string: "const a = 1;", new_string: "const a = 2;\nconst b = 3;" }) });
    add({ role: "tool", kind: "tool_result", tool_output_text: "ok" });
    add({ role: "assistant", kind: "tool_call", tool_name: "Bash", tool_input_json: '{"command":"npm test"}' });
    add({ role: "tool", kind: "tool_result", tool_output_text: "Tests 12 passed" });
    add({ role: "assistant", kind: "text", text: `Yanıt ${i}\n\n- madde **bir**\n- madde \`iki\`\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n\`\`\`ts\nconst x = ${i};\nconst y = x + 1;\n\`\`\`` });
  }
  return rows;
}

async function mock(page: Page, rows: Row[], state = "running") {
  const agent = { session_id: "s1", provider: "claude", state, attention: false, confidence: "certain", project_id: "p1", terminal_id: "t1", subagents: 0,
    error_reason: null, started_at: now / 1000 - 600, updated_at: now / 1000 };
  let push: (state: string) => void = () => undefined;
  let seq = 0;
  await page.routeWebSocket(/\/ws\/control$/, (ws: WebSocketRoute) => {
    push = (next) => { Object.assign(agent, { state: next, attention: next === "permission", updated_at: Date.now() / 1000 }); ws.send(JSON.stringify({ v: 1, seq: ++seq, event: "agent.updated", data: agent })); };
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      if (req.cmd === "hello") reply({ protocol_version: 1, daemon_version: "0.1.0-sohbet" });
      else if (req.cmd === "snapshot") {
        reply({
          projects: [{ id: "p1", name: "Alfa", folder: "C:\\kod\\p1", status: "aktif", workers: [] }], tasks: [], limit: null,
          settings: { experimental_chat_view: true, setup_dismissed: true, ilk_acilis_goruldu: true, tur_goruldu: true, tanisma_davet_goruldu: true }, accounts: [],
          account_switch: { auto: false, threshold_pct: 95, caps: {} }, attention: [], profiles: [{ name: "claude", label: "Claude Code" }],
          terminals: [{ id: "t1", launch_id: "l1", project_id: "p1", profile: "claude", title: "Ajan", cwd: "C:\\kod\\p1", status: "running",
            started_at: now / 1000 - 600, last_activity_at: now / 1000, account_id: null, account_label: null, worktree_id: null, limit_reached: false }],
          agents: [agent],
        });
      } else if (req.cmd === "sohbet.ingest") reply({ started: false, already_running: false, read: true });
      else if (req.cmd === "sohbet.get") {
        const { offset = 0, limit = 200 } = req.data;
        reply({ session: { id: "claude:s1", provider: "claude" }, messages: rows.slice(offset, offset + limit), total: rows.length, more: offset + limit < rows.length });
      } else reply({});
    });
  });
  await page.routeWebSocket(/\/ws\/term\//, (ws) => { ws.onMessage(() => undefined); });
  await page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}#/terminaller`);
  await page.locator(".pane-chat-toggle").first().click({ timeout: 20_000 });
  return { state: (next: string) => push(next) };
}
const gap = (page: Page) => page.locator(".chat-list").evaluate((el) => Math.round(el.scrollHeight - el.scrollTop - el.clientHeight));

test("uzun konuşma alttan açılır; yanıt gelirken altta kalır, yukarıdayken yer kımıldamaz", async ({ page }) => {
  test.setTimeout(90_000);
  const rows = history(400);
  const t0 = Date.now();
  await mock(page, rows);
  await expect(page.getByText("Yanıt 399")).toBeVisible({ timeout: 20_000 });
  const acilis = Date.now() - t0;
  expect(await gap(page)).toBeLessThan(4);
  // Altta: yeni yanıt gelince liste kendiliğinden iner.
  rows.push({ idx: rows.length, role: "assistant", kind: "text", ts: Date.now(), text: "Canlı yanıt bir\n\nikinci paragraf" });
  await expect(page.getByText("Canlı yanıt bir")).toBeInViewport({ timeout: 10_000 });
  expect(await gap(page)).toBeLessThan(4);
  // Eski sayfalar başa eklenince okunan yer kaymaz.
  const list = page.locator(".chat-list");
  await list.evaluate((el) => { el.scrollTop = 0; });
  const older = page.getByRole("button", { name: /Daha eski mesajlar/ });
  const mark = page.locator('.chat-msg[data-role="user"]').first();
  const before = await mark.textContent();
  const label = before!.split(":")[0];
  await older.click();
  await expect.poll(() => page.locator('.chat-msg[data-role="user"]').first().textContent()).not.toBe(before);
  await expect(page.locator('.chat-msg[data-role="user"]', { hasText: `${label}:` })).toBeInViewport();
  // Sonraki tıklamalarda düğme görünsün diye liste yeniden başa kayar; yalnız uzun liste kurulur.
  for (let i = 0; i < 4; i++) { const n = await page.locator(".chat-msg").count(); await older.click(); await expect.poll(() => page.locator(".chat-msg").count()).toBeGreaterThan(n); }
  // Yukarıdayken gelen yanıt yeri kımıldatmaz; düğme sayıyı söyler ve alta indirir.
  await list.evaluate((el) => { el.scrollTop = Math.round(el.scrollHeight / 2); });
  await page.waitForTimeout(300);
  const at = await list.evaluate((el) => el.scrollTop);
  const cost = await page.evaluate(() => new Promise<number[]>((res) => {
    const k: number[] = []; let last = performance.now(); const end = last + 4000;
    const tick = (t: number) => { k.push(t - last); last = t; if (t < end) requestAnimationFrame(tick); else res(k); };
    requestAnimationFrame(tick);
  }));
  rows.push({ idx: rows.length, role: "assistant", kind: "text", ts: Date.now(), text: "Canlı yanıt iki" });
  const jump = page.locator(".chat-jump");
  await expect(jump).toHaveText(/1 yeni/, { timeout: 10_000 });
  expect(Math.abs(await list.evaluate((el) => el.scrollTop) - at)).toBeLessThan(3);
  await jump.click();
  await expect(page.getByText("Canlı yanıt iki")).toBeInViewport({ timeout: 10_000 });
  await expect(jump).toHaveCount(0);
  const s = [...cost].sort((a, b) => a - b);
  console.log(`SOHBET ${JSON.stringify({ satir: rows.length, balon: await page.locator(".chat-msg").count(), acilis, kareOrta: Math.round(s[Math.floor(s.length / 2)] * 10) / 10, kareP95: Math.round(s[Math.floor(s.length * 0.95)] * 10) / 10, enUzun: Math.round(s[s.length - 1]) })}`);
  expect(s[Math.floor(s.length * 0.95)]).toBeLessThan(80);
});

test("terminale gidip gelince okunan yer ve yarım istem durur; büyüyen yazı kutusu son satırı örtmez", async ({ page }) => {
  await mock(page, history(20), "your_turn");
  await expect(page.getByText("Yanıt 19")).toBeVisible({ timeout: 20_000 });
  const box = page.getByRole("combobox", { name: "İstem" });
  await box.fill("bir\niki\nüç\ndört\nbeş\naltı");
  await expect.poll(() => gap(page)).toBeLessThan(4);
  const list = page.locator(".chat-list");
  await list.evaluate((el) => { el.scrollTop = 500; });
  await expect(page.locator(".chat-jump")).toHaveText(/En alta/);
  const at = await list.evaluate((el) => el.scrollTop);
  await page.getByRole("button", { name: "Terminale dön" }).click();
  await expect(page.locator(".chat-pane")).toHaveCount(0);
  await page.locator(".pane-chat-toggle").first().click();
  await expect(page.getByText("Yanıt 19")).toBeAttached();
  expect(Math.abs(await list.evaluate((el) => el.scrollTop) - at)).toBeLessThan(3);
  await expect(box).toHaveValue("bir\niki\nüç\ndört\nbeş\naltı");
});

test("dar pencerede sohbet yana taşmaz", async ({ page }) => {
  await page.setViewportSize({ width: 760, height: 700 });
  await mock(page, history(6));
  await expect(page.getByText("Yanıt 5")).toBeVisible({ timeout: 20_000 });
  const wide = await page.locator(".chat-pane").evaluate((el) => [el, ...el.querySelectorAll(".chat-list, .chat-composer, .chat-status, .chat-pane-head")].filter((x) => x.scrollWidth > x.clientWidth + 1).map((x) => x.className));
  expect(wide).toEqual([]);
});

test("izin kartı açılınca sohbet yukarı kayar: son satırlar kartın üstünde okunur", async ({ page }) => {
  const rows = history(20);
  const agent = await mock(page, rows);
  await expect(page.getByText("Yanıt 19")).toBeVisible({ timeout: 20_000 });
  rows.push({ idx: rows.length, role: "assistant", kind: "text", ts: Date.now(), text: "Son söz: göndermeden önce soruyorum." });
  await expect(page.getByText("Son söz")).toBeVisible({ timeout: 10_000 });
  agent.state("permission");
  const card = page.getByRole("group", { name: "İzin isteği" });
  await expect(card).toBeVisible({ timeout: 10_000 });
  await page.waitForTimeout(400);
  expect(await gap(page)).toBeLessThan(4);
  const last = (await page.getByText("Son söz").boundingBox())!;
  const top = (await card.boundingBox())!.y;
  expect(last.y + last.height).toBeLessThanOrEqual(top);
  // Kart kapanınca da son satır altta kalır.
  agent.state("running");
  await expect(card).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(await gap(page)).toBeLessThan(4);
});

test("çok uzun konuşma: binlerce balonla kaydırma akar, alta dönünce eski sayfalar bellekten düşer", async ({ page }) => {
  test.setTimeout(150_000);
  const rows = history(2000);
  rows[rows.length - 2].tool_output_text = Array.from({ length: 1500 }, (_, i) => `satır ${i} çıktı`).join("\n");
  await mock(page, rows);
  await expect(page.getByText("Yanıt 1999")).toBeVisible({ timeout: 20_000 });
  const list = page.locator(".chat-list");
  const older = page.getByRole("button", { name: /Daha eski mesajlar/ });
  await list.evaluate((el) => { el.scrollTop = 0; });
  for (let i = 0; i < 24; i++) { const n = await page.locator(".chat-msg").count(); await older.click(); await expect.poll(() => page.locator(".chat-msg").count()).toBeGreaterThan(n); }
  const many = await page.locator(".chat-msg").count();
  expect(many).toBeGreaterThan(1500);
  // Bütün konuşma boyunca kaydırırken kare süreleri.
  const cost = await list.evaluate((el) => new Promise<number[]>((res) => {
    const k: number[] = []; let last = performance.now(); const start = last; const top = el.scrollHeight - el.clientHeight - 400;
    const tick = (t: number) => { k.push(t - last); last = t; el.scrollTop = top * Math.min(1, (t - start) / 4000); if (t - start < 4000) requestAnimationFrame(tick); else res(k); };
    requestAnimationFrame(tick);
  }));
  const heap = () => page.evaluate(() => Math.round(((performance as unknown as { memory?: { usedJSHeapSize: number } }).memory?.usedJSHeapSize ?? 0) / 1e6));
  const once = await heap();
  await page.locator(".chat-jump").click();
  await expect.poll(() => page.locator(".chat-msg").count(), { timeout: 30_000 }).toBeLessThan(400);
  expect(await gap(page)).toBeLessThan(4);
  await expect(page.getByText("Yanıt 1999")).toBeVisible();
  await expect(older).toHaveCount(1);
  // Düşen sayfa düğmeyle, atlamadan geri gelir.
  await list.evaluate((el) => { el.scrollTop = 0; });
  const first = Number(/İstem (\d+)/.exec((await page.locator('.chat-msg[data-role="user"]').first().textContent())!)![1]);
  await older.click();
  await expect(page.getByText(`İstem ${first - 1}:`)).toHaveCount(1);
  const s = [...cost].sort((a, b) => a - b);
  console.log(`SOHBET-UZUN ${JSON.stringify({ satir: rows.length, balon: many, kareOrta: Math.round(s[Math.floor(s.length / 2)] * 10) / 10, kareP95: Math.round(s[Math.floor(s.length * 0.95)] * 10) / 10, enUzun: Math.round(s[s.length - 1]), yiginMB: once, sonraMB: await heap() })}`);
  expect(s[Math.floor(s.length * 0.95)]).toBeLessThan(120);
});
