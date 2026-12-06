// P10: ana ekran proje kartları/açık görevler, proje çalışma alanı (320px bağlam + Ctrl+B + terminal),
// ayarlar, komut paleti, ui_state geri yükleme, XSS koruması ve tüm uç durumlar.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

const SHOTS = process.env.MASA_SHOTS ?? "e2e/__screenshots__";
const open = (page: Page, hash = "#/") => page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);
const shot = async (page: Page, name: string) => {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(250);
  await page.screenshot({ path: `${SHOTS}/${name}.png` });
};

interface MockOptions {
  projects?: unknown[];
  terminals?: unknown[];
  agents?: unknown[];
  tasks?: unknown[];
  attention?: unknown[];
  settings?: Record<string, unknown>;
  safe_mode?: boolean;
  details?: Record<string, unknown>;
  detailError?: string;
}

/** Sahte kontrol + terminal soketi kurar; settings.set, project.get, terminal.open, daemon.shutdown kayıtlarını döner. */
async function mockMasa(page: Page, opts: MockOptions = {}) {
  await page.unrouteAll({ behavior: "ignoreErrors" });
  const settingsSets: { key: string; value: unknown }[] = [];
  const terminalOpens: Record<string, unknown>[] = [];
  const shutdowns: Record<string, unknown>[] = [];
  let termSeq = 0;

  const baseSnap = () => ({
    projects: opts.projects ?? [],
    terminals: opts.terminals ?? [],
    agents: opts.agents ?? [],
    tasks: opts.tasks ?? [],
    attention: opts.attention ?? [],
    limit: { five_hour_pct: 32, weekly_pct: 18, measured_at: Math.floor(Date.now() / 1000), stale: false },
    settings: opts.settings ?? {},
    safe_mode: opts.safe_mode ?? false,
  });

  await page.routeWebSocket(/\/ws\/term\//, (ws) => {
    const id = /\/ws\/term\/([^?]+)/.exec(ws.url())?.[1] ?? "term";
    ws.onMessage((raw) => {
      if (typeof raw !== "string") return;
      const msg = JSON.parse(raw);
      if (msg.type === "attach") {
        ws.send(Buffer.from(`\x1bcMasa çalışma alanı · oturum ${id} ğüşiöç\r\nPS C:\\code\\masa> `));
      }
    });
  });

  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (ok: boolean, data: unknown) =>
        ws.send(JSON.stringify({ v: 1, id: req.id, ok, ...(ok ? { data } : { error: data }) }));

      switch (req.cmd) {
        case "hello":
          reply(true, { protocol_version: 1, daemon_version: "0.1.0-p10" });
          break;
        case "snapshot":
          reply(true, baseSnap());
          break;
        case "project.get": {
          if (opts.detailError) {
            reply(false, { code: "daemon_error", message: opts.detailError });
            break;
          }
          const pid = String(req.data?.project_id ?? "");
          const detail = opts.details?.[pid];
          if (detail) reply(true, detail);
          else {
            const p = (opts.projects as { id: string }[] | undefined)?.find((x) => x.id === pid);
            reply(true, { project: p, handoff: null, decisions: [], git: null });
          }
          break;
        }
        case "terminal.open": {
          terminalOpens.push(req.data ?? {});
          const tid = `t-new-${++termSeq}`;
          const nowSec = Math.floor(Date.now() / 1000);
          reply(true, {
            id: tid,
            launch_id: `l-${termSeq}`,
            title: `${String(req.data?.profile ?? "claude")} · ${String(req.data?.project_id ?? "Şef")}`,
            profile: req.data?.profile ?? "claude",
            project_id: req.data?.project_id ?? null,
            cwd: "C:\\code\\masa",
            status: "running",
            exit_code: null,
            started_at: nowSec,
            last_activity_at: nowSec,
          });
          break;
        }
        case "terminal.close":
          reply(true, {});
          break;
        case "settings.set":
          settingsSets.push(req.data as { key: string; value: unknown });
          reply(true, {});
          break;
        case "daemon.shutdown":
          shutdowns.push(req.data ?? {});
          reply(true, {});
          break;
        default:
          reply(true, {});
      }
    });
  });

  return { settingsSets, terminalOpens, shutdowns };
}

test.use({ viewport: { width: 1440, height: 900 } });

test("1 ana ekran + proje alanı: 320px sütun sırası, satır içi terminal, worktree, Ctrl+B, klavye", async ({ page }) => {
  const nowSec = Math.floor(Date.now() / 1000);
  const projects = [
    {
      id: "asistan",
      name: "Asistan",
      phase: "M1 çekirdek",
      status: "aktif",
      next_action: "Adaptif model seçici",
      updated: "2026-11-14",
      workers: [{ text: "2026-11-14 08:00 · claude · Bayat worker", stale: true }],
    },
    {
      id: "masa",
      name: "Masa",
      phase: "M2 projeler",
      status: "aktif",
      next_action: "P10 arayüzünü kapat",
      updated: "2026-11-13",
      workers: [{ text: "2026-11-14 19:10 · agy · P10 ana ekran", stale: false }],
    },
    {
      id: "eski-not",
      name: "Arşiv Deneme",
      phase: "arşiv",
      status: "beklemede",
      next_action: null,
      updated: "2025-01-10",
      workers: [],
    },
  ];
  const details = {
    masa: {
      project: projects[1],
      handoff: {
        active_goal: "P10 ana ekran, proje çalışma alanı ve ayarlar paketini teslim etmek.",
        last_step: "ProjectPage ve Settings bileşenleri yazıldı.",
        next_step: "E2E senaryoları ve görsel doğrulamayı tamamla.",
        open_question: "Snapshot içine vault_root eklensin mi?",
        raw: null,
      },
      decisions: [
        "K1: Tek renk kaynağı tokens.css",
        "K2: Yalnız 127.0.0.1 bağlantı",
        "K18: Projeler sayfasında 50 sayfalama",
        "K19: Sol sütun 320 px + Ctrl+B",
        "K20: Ayarlar tercihleri daemon ayarlarına yazılır",
        "K21: Eskiyen 6. karar listeden düşmez, yalnız son 5 gösterilir",
      ],
      git: {
        branch: "paket/p10-ana",
        ahead: 3,
        behind: 0,
        changed: 5,
        detached: false,
        worktrees: [
          { id: "wt-p10", path: "C:\\code\\masa\\.claude\\worktrees\\p10-ana", branch: "paket/p10-ana" },
        ],
      },
    },
  };
  const mock = await mockMasa(page, {
    projects,
    details,
    terminals: [
      {
        id: "t-masa-1",
        launch_id: "l-1",
        title: "Claude · Masa",
        profile: "claude",
        project_id: "masa",
        cwd: "C:\\code\\masa",
        status: "running",
        exit_code: null,
        started_at: nowSec,
        last_activity_at: nowSec,
      },
    ],
    agents: [
      {
        session_id: "ag-1",
        provider: "claude",
        terminal_id: "t-masa-1",
        project_id: "masa",
        state: "running",
        attention: true,
        confidence: "certain",
        subagents: 0,
        error_reason: null,
        started_at: nowSec,
        updated_at: nowSec,
      },
    ],
    tasks: [
      { id: "t1", project: "Masa", title: "P10 arayüzünü kapat", path: null, model: null, status: "açık", started: "19:00" },
      { id: "t2", project: "Masa", title: "Kapalı görev görünmemeli", path: null, model: null, status: "bitti", started: "18:00" },
    ],
    attention: [
      { session_id: "ag-1", project_id: "masa", terminal_id: "t-masa-1", state: "your_turn", since: nowSec },
    ],
  });

  await open(page);
  await expect(page.getByRole("heading", { name: "Ana ekran", level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Ajan şeridi" })).toBeVisible();

  const cardsRegion = page.getByRole("region", { name: "Proje kartları" });
  await cardsRegion.getByRole("button", { name: /^Masa\b/ }).click();
  await expect(cardsRegion.getByRole("button", { name: "Masa projesini aç" })).toBeVisible();
  await expect(cardsRegion).toContainText("eski (>2sa)");

  const tasksRegion = page.getByRole("region", { name: "Açık görevler" });
  await expect(tasksRegion).toContainText("P10 arayüzünü kapat");
  await expect(tasksRegion).not.toContainText("Kapalı görev görünmemeli");
  await shot(page, "p10-1-ana-ekran");

  // Ana ekrandan Masa projesine geç
  await cardsRegion.getByRole("button", { name: "Masa projesini aç" }).click();
  await expect(page.getByRole("heading", { name: "Masa", level: 1 })).toBeVisible();

  // Sol sütun sırası: Devir özeti -> Git durumu -> Son kararlar + 340px genişlik (v0.3 --aside-w)
  const aside = page.getByRole("complementary", { name: "Proje bağlamı" });
  await expect(aside).toBeVisible();
  const asideBox = await aside.boundingBox();
  expect(Math.round(asideBox!.width)).toBe(340);
  const headings = await aside.locator("h2.section-label").allTextContents();
  expect(headings).toEqual(["Devir özeti", "Git durumu", "Son kararlar"]);
  await expect(aside.getByRole("region", { name: "Son kararlar" }).locator(".dec-item")).toHaveCount(5);
  await expect(aside).not.toContainText("K1: Tek renk");
  await expect(page.locator(".proj-term .xterm")).toBeVisible();
  await shot(page, "p10-2-proje-alani");

  // Worktree terminal açma (proje çalışma alanında kalır)
  await aside.getByRole("button", { name: "paket/p10-ana için terminal aç" }).click();
  await expect.poll(() => mock.terminalOpens.length).toBe(1);
  expect(mock.terminalOpens[0]).toEqual({ profile: "claude", project_id: "masa", worktree_id: "wt-p10" });
  await expect(page).toHaveURL(/#\/proje\/masa/);

  // Ctrl+B sol bağlam sütununu gizler, tekrar basınca geri açar (terminal odaktayken de)
  await page.locator(".proj-term .xterm-box:not([hidden]) .xterm-host").click({ position: { x: 40, y: 40 } });
  await page.keyboard.press("Control+b");
  await expect(aside).toHaveCount(0);
  await shot(page, "p10-3-proje-ctrl-b");
  await page.keyboard.press("Control+b");
  await expect(aside).toBeVisible();

  // Klavye paleti: Ctrl+K, Home/End, Devir notunu göster
  await page.keyboard.press("Control+k");
  const palInput = page.getByRole("combobox", { name: "Komut ara" });
  await expect(palInput).toBeFocused();
  await page.keyboard.press("End");
  await page.keyboard.press("Home");
  await palInput.fill("Devir notunu");
  await expect(page.getByRole("option").first()).toContainText("Devir notunu göster");
  await page.keyboard.press("Enter");
  await expect(aside).toBeVisible();
});

test("2 boş durumlar: proje yok, git yok, devir yok", async ({ page }) => {
  await mockMasa(page, {
    projects: [
      { id: "yalniz", name: "Yalın Proje", phase: null, status: null, next_action: null, updated: null, workers: [] },
    ],
  });
  await open(page, "#/proje/yalniz");
  await expect(page.getByRole("heading", { name: "Yalın Proje", level: 1 })).toBeVisible();
  await expect(page.getByText("Devir notu yok")).toBeVisible();
  await expect(page.getByText("Git bilgisi yok")).toBeVisible();
  await expect(page.getByText("Karar kaydı yok")).toBeVisible();
  await expect(page.getByText("Açık terminal yok")).toBeVisible();
  await shot(page, "p10-5-bos-durum");

  // 0 proje durumu
  await mockMasa(page, { projects: [], tasks: [] });
  await open(page, "#/");
  await expect(page.getByRole("region", { name: "Proje kartları" }).getByText("Henüz proje yok")).toBeVisible();
  await expect(page.getByRole("region", { name: "Açık görevler" }).getByText("Açık görev yok")).toBeVisible();
});

test("3 uç noktalar: 300 proje, uzun ad/devir, devir hatası, XSS koruması, 900/1920 taşma yok", async ({ page }) => {
  const xssName = `<img id="xss-proj" src="x" onerror="window.__xss=1"> Çok Uzun Proje Başlığı `.repeat(3);
  const longHandoff = `<b id="xss-handoff">kalın</b> ` + "Uzun devir özeti metni. ".repeat(30);
  const projects = Array.from({ length: 300 }, (_, i) => ({
    id: `p-${i}`,
    name: i === 0 ? xssName : `Proje ${String(i + 1).padStart(3, "0")}`,
    phase: i === 0 ? `<script>window.__xss=2</script>Faz` : "M1",
    status: "aktif",
    next_action: i === 0 ? `<svg id="xss-svg" onload="window.__xss=3"></svg> Sıradaki` : `Görev ${i + 1}`,
    updated: i < 40 ? "2026-11-14" : "2025-02-01",
    workers: i === 0 ? [{ text: `<em id="xss-worker">ajan</em> · 2sa eski`, stale: true }] : [],
  }));

  let shouldFailGet = true;
  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    ws.onMessage((raw) => {
      const req = JSON.parse(String(raw));
      const reply = (ok: boolean, data: unknown) =>
        ws.send(JSON.stringify({ v: 1, id: req.id, ok, ...(ok ? { data } : { error: data }) }));
      if (req.cmd === "hello") reply(true, { protocol_version: 1, daemon_version: "0.1.0-p10" });
      else if (req.cmd === "snapshot") reply(true, { projects, terminals: [], agents: [], tasks: [], attention: [], limit: null, settings: {} });
      else if (req.cmd === "project.get") {
        if (shouldFailGet) {
          reply(false, { code: "io_error", message: "Devir dosyası okunamadı" });
        } else {
          reply(true, {
            project: projects[0],
            handoff: { active_goal: longHandoff, last_step: null, next_step: null, open_question: null, raw: null },
            decisions: [`<u id="xss-dec">K99</u> Metin düğümü kararı`],
            git: { branch: `<i id="xss-git">dal</i>`, ahead: 1, behind: 0, changed: 2, detached: false, worktrees: [] },
          });
        }
      } else reply(true, {});
    });
  });

  // 1920 px Ana ekran -> Projeler (300 proje, ilk 5 + Tümünü gör + sayfalama + arama + taşma)
  await page.setViewportSize({ width: 1920, height: 1080 });
  await open(page, "#/projeler");
  await expect(page.getByText("5 / 300 proje")).toBeVisible();
  await page.getByRole("button", { name: "Tümünü gör (300)" }).click();
  await expect(page.getByText("50 / 300 proje")).toBeVisible();
  await expect(page.getByRole("button", { name: /Daha fazla göster/ })).toBeVisible();
  await shot(page, "p10-6-300-proje-uzun");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);

  await page.getByRole("searchbox", { name: "Proje ara" }).fill("Proje 299");
  await page.getByRole("region", { name: "Proje listesi" }).getByRole("button", { name: /^Proje 299\b/ }).click();
  await expect(page.getByRole("button", { name: "Proje 299 projesini aç" })).toBeVisible();
  await page.getByRole("searchbox", { name: "Proje ara" }).fill("");

  // XSS kontrolü (DOM'da etiket oluşmamalı)
  expect(await page.locator("#xss-proj, #xss-svg, #xss-worker").count()).toBe(0);
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();

  // 900 px Proje çalışma alanı: hata + yeniden dene + uzun devir daralt/genişlet + taşma
  await page.setViewportSize({ width: 900, height: 700 });
  await open(page, "#/proje/p-0");
  await expect(page.getByText("Devir dosyası okunamadı")).toBeVisible();
  shouldFailGet = false;
  await page.getByRole("button", { name: "Yeniden dene" }).click();
  await expect(page.getByRole("button", { name: "Tamamını gör" })).toBeVisible();
  await page.getByRole("button", { name: "Tamamını gör" }).click();
  await expect(page.getByRole("button", { name: "Daralt" })).toBeVisible();

  expect(await page.locator("#xss-proj, #xss-handoff, #xss-dec, #xss-git, #xss-worker").count()).toBe(0);
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
});

test("4 ayarlar: safe_mode uyarısı, bildirim/hareket ayarları, çıkış onayı, ui_state geri yükleme", async ({ page }) => {
  const projects = [{ id: "masa", name: "Masa", phase: "M2", status: "aktif", next_action: null, updated: "2026-11-14", workers: [] }];
  const mock = await mockMasa(page, {
    projects,
    safe_mode: true,
    settings: {
      notifications: true,
      reduce_motion: false,
      ui_state: { view: "project", projectId: "masa", panelId: null },
    },
  });

  // İlk açılışta hash yoksa kayıtlı ui_state projesini geri yükler
  await open(page, "");
  await expect(page.getByRole("heading", { name: "Masa", level: 1 })).toBeVisible();

  // Kenar çubuğundan Ayarlar sayfasına geç
  await page.getByRole("navigation", { name: "Görünümler" }).getByRole("button", { name: "Ayarlar" }).click();
  await expect(page.getByRole("heading", { name: "Ayarlar", level: 1 })).toBeVisible();
  await expect(page.getByRole("alert", { name: "Veritabanı güvenli kip uyarısı" })).toContainText("geçici bellek içi kip etkin");
  await page.getByRole("tab", { name: "Gelişmiş ve günlükler" }).click();
  await expect(page.getByRole("button", { name: "Günlük klasörünü aç" })).toBeDisabled();
  await page.getByRole("tab", { name: "Görünüm" }).click();

  await page.getByRole("radiogroup", { name: "Hareketi azalt" }).getByRole("radio", { name: "Azalt" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-reduce-motion", "true");
  await page.getByRole("tab", { name: "Genel" }).click();
  await page.getByRole("radiogroup", { name: "Bildirimler" }).getByRole("radio", { name: "Kapalı" }).click();

  await expect.poll(() => mock.settingsSets.some((s) => s.key === "reduce_motion" && s.value === true)).toBe(true);
  await expect.poll(() => mock.settingsSets.some((s) => s.key === "notifications" && s.value === false)).toBe(true);
  await shot(page, "p10-4-ayarlar");

  // P22: 800 px ve altında "Hesap ekle" kutusu taşmaz, düğme alta iner
  await page.getByRole("tab", { name: "Ajanlar ve hesaplar" }).click();
  for (const width of [800, 600]) {
    await page.setViewportSize({ width, height: 800 });
    const form = page.getByRole("form", { name: "Hesap ekle" });
    await form.scrollIntoViewIfNeeded();
    const overflow = await form.evaluate((el) => {
      const box = el.closest(".box")!.getBoundingClientRect();
      return [...el.querySelectorAll("*")].some((c) => c.getBoundingClientRect().right > box.right + 1);
    });
    expect(overflow, `Hesap ekle taşıyor (${width}px)`).toBe(false);
  }
  await shot(page, "p22-hesap-ekle-dar");
  await page.setViewportSize({ width: 1440, height: 900 });

  // Çıkış onayı
  await page.getByRole("tab", { name: "Gelişmiş ve günlükler" }).click();
  await page.getByRole("button", { name: "Çık ve terminalleri kapat" }).click();
  await page.getByRole("button", { name: "Evet, kapat" }).click();
  await expect.poll(() => mock.shutdowns.length).toBe(1);
  expect(mock.shutdowns[0]).toEqual({ kill_terminals: true });
});
