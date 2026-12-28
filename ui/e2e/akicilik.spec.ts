// Akıcılık ölçümü (tasarım v6): gerçek Edge'de sayfa geçişi, uzun liste ve boşta yük. Sayılar "AKICILIK" satırlarında
// günlüğe yazılır; sınırlar bilerek geniştir (paylaşılan CI makinesi), yalnız kaba gerilemeyi yakalar:
// boşta sürekli yerleşim hesabı, terminal sayfasında durmayan hareket, geçişte uzun donma.
import { expect, test } from "@playwright/test";
import type { CDPSession, Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const nowSec = Math.floor(Date.now() / 1000);
const agent = (id: string, state: string, project: string, terminal: string | null) => ({
  session_id: id, provider: "claude", state, attention: state === "permission", confidence: "certain", project_id: project,
  terminal_id: terminal, subagents: 0, error_reason: null, started_at: nowSec - 600, updated_at: nowSec - 20,
});
const PROJECTS = Array.from({ length: 200 }, (_, i) => ({
  id: `p${i}`, name: `Proje ${i}`, folder: `C:\\kod\\p${i}`, phase: `Faz ${i % 5}`, status: "aktif", next_action: "Sıradaki adımın kısa açıklaması",
  updated: "2026-11-16", workers: [],
}));

async function mock(page: Page) {
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (data: unknown) => ws.send(JSON.stringify({ v: 1, id: req.id, ok: true, data }));
      if (req.cmd === "hello") reply({ protocol_version: 1, daemon_version: "0.1.0-akicilik" });
      else if (req.cmd === "snapshot") {
        reply({
          projects: PROJECTS, tasks: [], limit: null, settings: {}, accounts: [], account_switch: { auto: false, threshold_pct: 95, caps: {} },
          terminals: [{ id: "t1", launch_id: "l1", project_id: "p1", profile: "claude", title: "Çalışan ajan", cwd: "C:\\kod\\p1", status: "running",
            started_at: nowSec - 600, last_activity_at: nowSec - 30, account_id: null, account_label: null, worktree_id: null, limit_reached: false }],
          agents: [agent("s1", "running", "p1", "t1"), agent("s2", "permission", "p2", null), agent("s3", "running", "p3", null)],
          attention: [{ session_id: "s2", project_id: "p2", terminal_id: null, state: "permission", since: nowSec - 120 }],
          profiles: [{ name: "claude", label: "Claude Code" }],
        });
      } else reply({});
    });
  });
  await page.routeWebSocket(/\/ws\/term\//, (ws) => { ws.onMessage(() => undefined); });
}

const open = (page: Page, hash = "#/") => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);

/** Eylem sürerken kare aralıklarını toplar (ms). */
async function frames(page: Page, act: () => Promise<void>, ms: number) {
  await page.evaluate(() => {
    const w = window as unknown as { __k: number[]; __dur: boolean };
    w.__k = []; w.__dur = false;
    let last = performance.now();
    const tick = (t: number) => { w.__k.push(t - last); last = t; if (!w.__dur) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
  });
  await act();
  await page.waitForTimeout(ms);
  const k = await page.evaluate(() => { const w = window as unknown as { __k: number[]; __dur: boolean }; w.__dur = true; return w.__k.slice(1); });
  const s = [...k].sort((a, b) => a - b);
  const at = (p: number) => Math.round((s[Math.min(s.length - 1, Math.floor(s.length * p))] ?? 0) * 10) / 10;
  return { kare: k.length, orta: at(0.5), p95: at(0.95), enUzun: at(1), "50ms+": k.filter((x) => x > 50).length };
}

/** Boşta geçen sürede ana iş parçacığının payı (%), yerleşim ve biçim hesabı sayısı. */
async function idle(cdp: CDPSession, page: Page, ms: number) {
  const read = async () => Object.fromEntries((await cdp.send("Performance.getMetrics")).metrics.map((m) => [m.name, m.value]));
  const a = await read();
  await page.waitForTimeout(ms);
  const b = await read();
  const sec = b.Timestamp - a.Timestamp;
  return {
    yuk: Math.round(((b.TaskDuration - a.TaskDuration) / sec) * 1000) / 10,
    yerlesim: Math.round((b.LayoutCount - a.LayoutCount) / sec * 10) / 10,
    bicim: Math.round((b.RecalcStyleCount - a.RecalcStyleCount) / sec * 10) / 10,
  };
}

/** Bir geçişin ana iş parçacığı dökümü (ms): betik, biçim hesabı, yerleşim ve toplam. */
async function parts(cdp: CDPSession, act: () => Promise<void>) {
  const read = async () => Object.fromEntries((await cdp.send("Performance.getMetrics")).metrics.map((m) => [m.name, m.value]));
  const a = await read();
  await act();
  const b = await read();
  const ms = (k: string) => Math.round((b[k] - a[k]) * 1000);
  return { betik: ms("ScriptDuration"), bicim: ms("RecalcStyleDuration"), yerlesim: ms("LayoutDuration"), toplam: ms("TaskDuration") };
}

const log = (ad: string, v: unknown) => console.log(`AKICILIK ${ad} ${JSON.stringify(v)}`);

test("Akıcılık: sayfa geçişi ve uzun liste (tam hız ve 4 kat yavaş işlemci)", async ({ page }) => {
  await mock(page);
  await open(page);
  await expect(page.getByRole("region", { name: "Ajan şeridi" })).toBeVisible();
  await page.waitForTimeout(1500);
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Performance.enable");
  for (const rate of [1, 4]) {
    await cdp.send("Emulation.setCPUThrottlingRate", { rate });
    const git = (hash: string) => async () => { await page.evaluate((h) => { window.location.hash = h; }, hash); };
    const projeler = await frames(page, git("#/projeler"), 1400);
    log(`${rate}x ana→projeler`, projeler);
    const tumu = page.getByRole("button", { name: /Tümünü gör/ });
    if (await tumu.isVisible()) await tumu.click();
    await page.waitForTimeout(600);
    log(`${rate}x 50 satır kaydırma`, await frames(page, async () => {
      await page.mouse.move(700, 500);
      for (let i = 0; i < 12; i += 1) { await page.mouse.wheel(0, 240); await page.waitForTimeout(40); }
    }, 300));
    let ana = { kare: 0, orta: 0, p95: 0, enUzun: 0, "50ms+": 0 };
    log(`${rate}x projeler→ana dökümü`, await parts(cdp, async () => { ana = await frames(page, git("#/"), 1800); }));
    log(`${rate}x projeler→ana`, ana);
    if (rate === 1) { // GEÇİCİ-PROFİL
      await git("#/projeler")(); await page.waitForTimeout(1200);
      await cdp.send("Profiler.enable"); await cdp.send("Profiler.start");
      await git("#/")(); await page.waitForTimeout(900);
      const { profile } = await cdp.send("Profiler.stop");
      const self = new Map<string, number>();
      const by = new Map(profile.nodes.map((n) => [n.id, n]));
      (profile.samples ?? []).forEach((id, i) => {
        const n = by.get(id)!; const k = `${n.callFrame.functionName || "?"}@${n.callFrame.url.split("/").pop()?.split("?")[0]}:${n.callFrame.lineNumber}`;
        self.set(k, (self.get(k) ?? 0) + (profile.timeDeltas?.[i] ?? 0) / 1000);
      });
      log("profil", [...self].sort((x, y) => y[1] - x[1]).slice(0, 25).map(([k, v]) => `${k}=${Math.round(v)}`));
      await page.waitForTimeout(500);
    }
    log(`${rate}x imleç kartlar üstünde`, await frames(page, async () => {
      for (let i = 0; i < 30; i += 1) { await page.mouse.move(400 + i * 24, 300 + (i % 6) * 60); await page.waitForTimeout(16); }
    }, 200));
    // Sınır yalnız tam hızda: yavaşlatılmış ölçüm geliştirme derlemesinde ve paylaşılan makinede çok oynar, bilgi amaçlıdır.
    if (rate === 1) {
      expect(ana.kare).toBeGreaterThan(30);
      expect(ana.enUzun).toBeLessThan(700);
    }
  }
});

test("Akıcılık: boşta yük; terminal sayfasında kendiliğinden süren hareket yok", async ({ page }) => {
  await mock(page);
  await open(page);
  await expect(page.locator(".canli").first()).toBeVisible();
  await page.waitForTimeout(3000); // girişler bitsin; çalışan ajanın çubukları sürüyor
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Performance.enable");
  const ana = await idle(cdp, page, 5000);
  log("boşta ana ekran, çalışan ajan var", ana);
  await page.evaluate(() => { document.documentElement.dataset.reduceMotion = "true"; });
  await page.waitForTimeout(500);
  log("boşta ana ekran, hareket azaltılmış", await idle(cdp, page, 5000));
  await page.evaluate(() => { delete document.documentElement.dataset.reduceMotion; });
  // Canlı işaretler yalnız transform/opacity: yerleşim hesabı tetiklemez.
  expect(ana.yerlesim).toBeLessThan(5);

  await page.evaluate(() => { window.location.hash = "#/terminaller"; });
  await expect(page.getByRole("tab", { name: /Çalışan ajan/ })).toBeVisible();
  await page.waitForTimeout(2500);
  log("boşta terminal sayfası", await idle(cdp, page, 5000));
  const suren = await page.evaluate(() => document.getAnimations()
    // Kaydırmaya bağlı hareketler (üst çubuğun zemini) sayılmaz: kaydırılmadıkça oynamazlar.
    .filter((a) => a.playState === "running" && a.timeline instanceof DocumentTimeline)
    .map((a) => { const e = a.effect as KeyframeEffect | null; return `${(e?.target as HTMLElement | null)?.className ?? "?"}${e?.pseudoElement ?? ""}`; }));
  log("terminal sayfasında süren hareketler", suren);
  expect(suren).toEqual([]);
});
