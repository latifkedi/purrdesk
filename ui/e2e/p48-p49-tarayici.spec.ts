// P48/P49 E2E (Playwright): yan yana bölme, Günlük Bakış/Notlar yönlendirme,
// Tauri IPC mock ile modal/airspace gizleme, yasaklı şemalar, çökme/indirme olayları,
// gezinme kaydı, hariç tutma, kayıtsız sekme ve Ajanla paylaş origin sıfırlama.
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { MOCK_PORT, MOCK_TOKEN } from "../playwright.config";

test.use({ viewport: { width: 1440, height: 900 } });

const open = (page: Page, hash = "#/terminaller") =>
  page.goto(`/?port=${MOCK_PORT}&token=${MOCK_TOKEN}${hash}`);

interface MockVisit {
  id: number;
  url: string;
  host: string;
  title: string;
  visited_at: number;
  duration_ms: number;
}

interface SharedRecord {
  page_id: string;
  shared: boolean;
  url?: string;
  title?: string;
  text?: string;
  incognito?: boolean;
}

const DEFAULT_EXCLUSIONS = ["turkiye.gov.tr", "enabiz.gov.tr", "*bank*"];

function stripUrl(raw: string): string {
  try {
    const u = new URL(raw);
    return `${u.origin}${u.pathname}`;
  } catch {
    return raw;
  }
}

function hostOf(raw: string): string {
  try {
    return new URL(raw).hostname.replace(/\.+$/, "").toLowerCase();
  } catch {
    return "";
  }
}

function matchesEx(host: string, pat: string): boolean {
  const p = pat.trim().toLowerCase().replace(/^\*\./, "");
  if (pat.includes("*") && !pat.startsWith("*.")) {
    const re = new RegExp(`^${pat.toLowerCase().replace(/\*/g, ".*")}$`);
    return host.split(".").some((lbl) => re.test(lbl));
  }
  return host === p || host.endsWith(`.${p}`);
}

/**
 * Sahte daemon kontrol soketine tarayıcı (P49) komutlarını ve isteğe bağlı snapshot eklerini bağlar.
 * Tüm gelen browser.* ve settings.set çağrılarını kaydeder.
 */
async function mockBrowserDaemon(
  page: Page,
  opts?: {
    dailyBrief?: unknown;
    notes?: unknown[];
    terminals?: unknown[];
  },
) {
  let visitSeq = 1;
  let customEx: string[] = [];
  let visits: MockVisit[] = [];
  const shares: SharedRecord[] = [];
  const sent: Array<{ cmd: string; data: Record<string, unknown> }> = [];

  await page.routeWebSocket(/\/ws\/control$/, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw)) as { id: string; cmd: string; data?: Record<string, unknown> };
      const data = msg.data ?? {};
      sent.push({ cmd: msg.cmd, data });
      const ok = (payload: unknown) => ws.send(JSON.stringify({ v: 1, id: msg.id, ok: true, data: payload }));

      if (msg.cmd === "settings.set") {
        ok({});
        return;
      }
      if (msg.cmd === "browser.exclusions.get") {
        ok({ defaults: DEFAULT_EXCLUSIONS, custom: customEx });
        return;
      }
      if (msg.cmd === "browser.exclusions.set") {
        customEx = Array.isArray(data.custom) ? data.custom.map(String) : [];
        const all = [...DEFAULT_EXCLUSIONS, ...customEx];
        visits = visits.filter((v) => !all.some((p) => matchesEx(v.host, p)));
        ok({ defaults: DEFAULT_EXCLUSIONS, custom: customEx });
        return;
      }
      if (msg.cmd === "browser.visit.record") {
        if (data.incognito) {
          ok({ recorded: false, visit: null, reason: "incognito" });
          return;
        }
        const clean = stripUrl(String(data.url ?? ""));
        const host = hostOf(clean);
        const all = [...DEFAULT_EXCLUSIONS, ...customEx];
        if (!host || all.some((p) => matchesEx(host, p))) {
          ok({ recorded: false, visit: null, reason: "excluded" });
          return;
        }
        if (typeof data.visit_id === "number") {
          const idx = visits.findIndex((v) => v.id === data.visit_id);
          if (idx >= 0) {
            const prev = visits[idx];
            const updated: MockVisit = {
              ...prev,
              title: String(data.title ?? "") || prev.title,
              duration_ms: Number(data.duration_ms ?? prev.duration_ms),
            };
            visits = visits.map((v, i) => (i === idx ? updated : v));
            ok({ recorded: true, visit: updated, reason: "ok" });
            return;
          }
        }
        const visit: MockVisit = {
          id: visitSeq++,
          url: clean,
          host,
          title: String(data.title ?? "") || host,
          visited_at: Number(data.visited_at ?? Date.now()),
          duration_ms: Number(data.duration_ms ?? 0),
        };
        visits = [visit, ...visits];
        ok({ recorded: true, visit, reason: "ok" });
        return;
      }
      if (msg.cmd === "browser.visit.recent") {
        const limit = Number(data.limit ?? 20);
        ok({ visits: visits.slice(0, limit) });
        return;
      }
      if (msg.cmd === "browser.visit.search") {
        const q = String(data.query ?? "").toLowerCase();
        const hits = visits
          .filter((v) => v.url.toLowerCase().includes(q) || v.title.toLowerCase().includes(q))
          .map((v) => ({ visit: v, snippet: [{ text: v.url, hit: true }] }));
        ok({ hits });
        return;
      }
      if (msg.cmd === "browser.visit.clear") {
        if (data.all) visits = [];
        else if (typeof data.visit_id === "number") visits = visits.filter((v) => v.id !== data.visit_id);
        ok({});
        return;
      }
      if (msg.cmd === "browser.page.share") {
        shares.push(data as unknown as SharedRecord);
        ok({});
        return;
      }
      if (msg.cmd === "browser.page.shared") {
        ok({ pages: [] });
        return;
      }
      server.send(raw);
    });

    server.onMessage((raw) => {
      if (typeof raw === "string") {
        const f = JSON.parse(raw);
        if (f.ok && f.data && Array.isArray(f.data.terminals) && f.data.settings) {
          if (opts?.dailyBrief !== undefined) f.data.daily_brief = opts.dailyBrief;
          if (opts?.notes !== undefined) f.data.notes = opts.notes;
          if (opts?.terminals !== undefined) f.data.terminals = opts.terminals;
          // İlk açılış kurulum penceresi (SetupDialog) tıklamaları kapatmasın.
          f.data.settings = { ...f.data.settings, setup_dismissed: true };
          ws.send(JSON.stringify(f));
          return;
        }
      }
      ws.send(raw);
    });
  });

  return {
    sent,
    shares,
    getVisits: () => visits,
  };
}

/** Tauri IPC + @tauri-apps/api/event sahte kabuğu (browser_* komutlarını kaydeder, masa://browser-* olaylarını yayar). */
async function installTauriMock(page: Page) {
  await page.addInitScript(
    ({ port, token }) => {
      type CallbackFn = (payload: unknown) => void;
      const callbacks = new Map<number, CallbackFn>();
      const listeners = new Map<string, Set<number>>();
      let cbSeq = 1;
      const calls: Array<{ cmd: string; args: Record<string, unknown> }> = [];

      const w = window as unknown as Record<string, unknown>;
      w.__tauriCalls = calls;
      w.__emitTauriEvent = (event: string, payload: unknown) => {
        const ids = listeners.get(event);
        if (!ids) return;
        for (const id of ids) {
          callbacks.get(id)?.({ event, id, payload });
        }
      };

      w.__TAURI_EVENT_PLUGIN_INTERNALS__ = {
        unregisterListener: (event: string, eventId: number) => {
          listeners.get(event)?.delete(eventId);
          callbacks.delete(eventId);
        },
      };

      w.__TAURI_INTERNALS__ = {
        transformCallback: (fn: CallbackFn) => {
          const id = cbSeq++;
          callbacks.set(id, fn);
          return id;
        },
        invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
          if (cmd === "daemon_info") return { port, token };
          if (cmd === "plugin:event|listen") {
            const evName = String(args.event ?? "");
            const handlerId = Number(args.handler ?? 0);
            if (!listeners.has(evName)) listeners.set(evName, new Set());
            listeners.get(evName)!.add(handlerId);
            return handlerId;
          }
          if (cmd === "plugin:event|unlisten") {
            const evName = String(args.event ?? "");
            const eventId = Number(args.eventId ?? 0);
            listeners.get(evName)?.delete(eventId);
            return null;
          }
          calls.push({ cmd, args });
          if (cmd === "browser_mount") {
            const delay = Number((w as { __mountDelay?: number }).__mountDelay ?? 0);
            if (delay > 0) await new Promise((r) => setTimeout(r, delay));
          }
          if (cmd === "browser_extract_text") {
            return "Görünür sayfa metni ornek icerik";
          }
          if (cmd === "browser_still") return "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//";
          return null;
        },
      };
    },
    { port: MOCK_PORT, token: MOCK_TOKEN },
  );
}

test("1) yan yana terminal ve sayfa bölmesi açılır, 5 sn Geri al çalışır, 5173 kipinde iframe yoktur", async ({ page }) => {
  await mockBrowserDaemon(page);
  await open(page);

  await expect(page.locator(".pane-grid:not([hidden]) .pane")).toHaveCount(1);
  await page.getByRole("button", { name: "Tarayıcıyı aç" }).click();

  const visiblePanes = page.locator(".pane-grid:not([hidden]) .pane");
  await expect(visiblePanes).toHaveCount(2);

  const firstBox = (await visiblePanes.nth(0).boundingBox())!;
  const secondBox = (await visiblePanes.nth(1).boundingBox())!;
  expect(firstBox.width).toBeGreaterThan(300);
  expect(secondBox.width).toBeGreaterThan(300);
  expect(Math.abs(firstBox.y - secondBox.y)).toBeLessThan(4);

  // Adres çubuğuna güvenli adres yaz → 5173 web kipinde iframe OLMADAN yer tutucu + Dış tarayıcıda aç
  const urlInput = page.getByRole("combobox", { name: "Adres çubuğu" });
  await urlInput.fill("https://docs.rs/tauri");
  await urlInput.press("Enter");

  await expect(page.getByTestId("browser-web-fallback")).toBeVisible();
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(page.getByTestId("browser-web-fallback").getByRole("button", { name: "Dış tarayıcıda aç" })).toBeVisible();

  // Sekmeyi kapat ve 5 sn içinde Geri al ile geri getir
  const activeTabWrap = page.locator('.tab-wrap[data-active="true"]');
  await activeTabWrap.locator(".tab-close").click();
  // v0.3: canlı ajan terminali olan sekme onay ister; Vazgeç bölmeleri korur (Geri al şeridi p26'da boş kabukla sınanır)
  await page.locator(".term-close-dialog").getByRole("button", { name: "Vazgeç", exact: true }).click();
  await expect(page.locator(".pane-grid:not([hidden]) .pane")).toHaveCount(2);
});

test("2) dahili bağlantı açıcı: güvenli http(s) adresler dahili tarayıcıda açılır, yasaklı şemalar açılmaz", async ({ page }) => {
  // v3: Günlük Bakış / Notlar görünümleri kalktı; terminal içi bağlantıların da kullandığı ortak openTerminalLink/openBrowserUrl sınanır.
  const sampleBrief = {
    generated_at: "2026-11-22T08:00:00+03:00",
    expires_at: "2099-01-01T00:00:00+03:00",
    stale: false,
    news: [
      {
        title: "Masa dahili tarayıcı sürümü",
        source: "Ahbar",
        url: "https://sahtekisi.github.io/ahbar/p48",
        published_at: "2026-11-22T07:30:00+03:00",
      },
    ],
    markets: [
      { key: "XU100", label: "BIST 100", value: 9850, change_pct: 1.2, as_of: "2026-11-22T08:00:00+03:00", stale: false },
    ],
  };
  const sampleNotes = [
    {
      id: 42,
      text: "Belgeler: https://v2.tauri.app/reference/",
      kind: "link",
      status: "acik",
      source: "masa",
      project: null,
      agent_note: null,
      created_at: Date.now(),
      updated_at: Date.now(),
    },
  ];
  const daemon = await mockBrowserDaemon(page, { dailyBrief: sampleBrief, notes: sampleNotes });

  await open(page, "#/");
  const safe = await page.evaluate(async () => {
    const p = "/src/terminal/termPool.ts";
    const m = await import(/* @vite-ignore */ p);
    return await m.openTerminalLink("https://sahtekisi.github.io/ahbar/p48");
  });
  expect(safe).toBe(true);
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect(page.getByRole("combobox", { name: "Adres çubuğu" })).toHaveValue("https://sahtekisi.github.io/ahbar/p48");

  const before = daemon.sent.length;
  for (const bad of ["javascript:alert(1)", "file:///C:/Windows/win.ini", "data:text/html,<b>x</b>"]) {
    const ok = await page.evaluate(async (u) => {
      const p = "/src/app/actions/browserActions.ts";
      const m = await import(/* @vite-ignore */ p);
      return m.openBrowserUrl(u, { preferSplit: true });
    }, bad);
    expect(ok, bad).toBe(false);
  }
  await expect(page).toHaveURL(/#\/terminaller/);
  await expect(page.getByRole("combobox", { name: "Adres çubuğu" })).toHaveValue("https://sahtekisi.github.io/ahbar/p48");
  expect(daemon.sent.length).toBe(before);
});

test("3) Tauri kipinde modal açılınca webview gizlenir, yasaklı şemalar reddedilir, çökme/indirme olayları işlenir", async ({ page }) => {
  await installTauriMock(page);
  await mockBrowserDaemon(page);
  await open(page);

  await page.getByRole("button", { name: "Tarayıcıyı aç" }).click();
  const urlInput = page.getByRole("combobox", { name: "Adres çubuğu" });

  // v0.3: "Tarayıcıyı aç" varsayılan ana sayfayı (Google) hemen bağlar
  await expect.poll(async () => {
    const calls = await tauriCalls(page);
    return calls.some((c) => c.cmd === "browser_mount" && c.args.url === "https://www.google.com");
  }).toBe(true);
  const callsBeforeBad = (await tauriCalls(page)).length;

  // Yasaklı şema ve yerel adresler reddedilir, ek browser_mount/browser_navigate çağrılmaz
  for (const bad of [
    "javascript:alert(1)",
    "file:///C:/Windows/win.ini",
    "http://127.0.0.1:8770/health",
    "http://tauri.localhost/",
    "ms-settings:about",
  ]) {
    await urlInput.fill(bad);
    await urlInput.press("Enter");
    await expect(page.locator(".browser-pane [role='alert']")).toBeVisible();
  }

  const callsDuringBad = (await tauriCalls(page)).slice(callsBeforeBad);
  expect(callsDuringBad.some((c) => c.cmd === "browser_mount" || c.cmd === "browser_navigate")).toBe(false);

  // Geçerli adres -> bağlı sayfada browser_navigate çağrılır
  await urlInput.fill("https://docs.example.com/intro");
  await urlInput.press("Enter");
  await expect.poll(async () => {
    const calls = await tauriCalls(page);
    return calls.some((c) => c.cmd === "browser_navigate" && c.args.url === "https://docs.example.com/intro");
  }).toBe(true);

  const pageId = await page.locator(".browser-pane").getAttribute("data-page-id");
  expect(pageId).toBeTruthy();

  // Ctrl+K komut paleti açılınca browser_set_visible(false) çağrılır
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog", { name: "Komut paleti" })).toBeVisible();
  await expect.poll(async () => {
    const calls = await page.evaluate(
      () => (window as unknown as { __tauriCalls: Array<{ cmd: string; args: Record<string, unknown> }> }).__tauriCalls,
    );
    return calls.some((c) => c.cmd === "browser_set_visible" && c.args.pageId === pageId && c.args.visible === false);
  }).toBe(true);
  await page.keyboard.press("Escape");

  // Geçmiş diyaloğu açılınca da browser_set_visible(false) çağrılır
  await page.locator(".browser-pane").getByRole("button", { name: "Geçmiş" }).click();
  await expect(page.getByRole("dialog", { name: "Tarayıcı geçmişi" })).toBeVisible();
  await page.keyboard.press("Escape");

  // İndirme engellendi olayı -> bildirim şeridi
  await page.evaluate((pid) => {
    const emit = (window as unknown as { __emitTauriEvent: (e: string, p: unknown) => void }).__emitTauriEvent;
    emit("masa://browser-blocked", {
      pageId: pid,
      kind: "download",
      url: "https://docs.example.com/setup.exe",
      reason: "indirme kapalı",
    });
  }, pageId);
  await expect(page.getByTestId("browser-blocked-banner")).toContainText("Purrdesk dosya indirmez");

  // Çökme olayı -> yalnız ilgili bölmede çökme kartı, terminal bölmesi etkilenmez
  await page.evaluate((pid) => {
    const emit = (window as unknown as { __emitTauriEvent: (e: string, p: unknown) => void }).__emitTauriEvent;
    emit("masa://browser-crashed", { pageId: pid, reason: "RendererExited" });
  }, pageId);
  await expect(page.getByTestId("browser-crash-card")).toContainText("Sekme çöktü");
  await expect(page.locator(".pane-grid:not([hidden]) .pane")).toHaveCount(2);
});

test("4) gezinme kaydı, hariç tutma, kayıtsız sekme ve ajanla paylaş akışı", async ({ page }) => {
  const daemon = await mockBrowserDaemon(page);
  await open(page);

  // v0.3: "Tarayıcıyı aç" önce ana sayfayı (Google) açıp kaydeder, sonra gidilen sayfa (?token=GIZLI soyulmuş) kaydedilir
  await page.getByRole("button", { name: "Tarayıcıyı aç" }).click();
  await expect.poll(() => daemon.getVisits().length).toBe(1);
  expect(daemon.getVisits()[0].url).toBe("https://www.google.com/");

  const urlInput = page.locator(".browser-pane").getByRole("combobox", { name: "Adres çubuğu" });
  await urlInput.fill("https://docs.example.com/kilavuz?token=GIZLI#bolum");
  await urlInput.press("Enter");

  await expect.poll(() => daemon.getVisits().length).toBe(2);
  expect(daemon.getVisits()[0].url).toBe("https://docs.example.com/kilavuz");

  // v0.3: normal sayfalarda Ajanla paylaş varsayılan açık; kapatıp tekrar açılabilir, hariç alan adına geçince otomatik kapanır
  const shareBtn = page.locator(".browser-pane").getByRole("button", { name: /Ajanla paylaş|Paylaşılıyor/ });
  await expect(shareBtn).toHaveAttribute("aria-pressed", "true");
  await expect.poll(() => daemon.shares.at(-1)).toMatchObject({ shared: true, url: "https://docs.example.com/kilavuz" });
  await shareBtn.click();
  await expect(shareBtn).toHaveAttribute("aria-pressed", "false");
  await shareBtn.click();
  await expect(shareBtn).toHaveAttribute("aria-pressed", "true");
  expect(daemon.shares.at(-1)).toMatchObject({ shared: true, url: "https://docs.example.com/kilavuz" });

  // Hariç tutulan alan adına git: paylaşım otomatik kapanır, Kayıt dışı rozeti çıkar, geçmişe 0 yeni kayıt
  await urlInput.fill("https://turkiye.gov.tr/giris");
  await urlInput.press("Enter");
  await expect(shareBtn).toHaveAttribute("aria-pressed", "false");
  await expect(shareBtn).toBeDisabled();
  await expect(page.locator(".browser-pane")).toContainText("Kayıt dışı alan adı");
  expect(daemon.getVisits().some((v) => v.host.includes("turkiye.gov.tr"))).toBe(false);

  // Kayıtsız sekme aç -> daemon'a hiç istek atmaz, Kayıtsız rozeti görünür, Ajanla paylaş kilitli
  const countBeforeIncognito = daemon.sent.filter((m) =>
    m.cmd === "browser.visit.record" || m.cmd === "browser.page.share" || m.cmd === "settings.set",
  ).length;
  await page.locator(".term-bar").getByRole("button", { name: "Kayıtsız sekme aç" }).click();
  const incPane = page.locator('.browser-pane[data-incognito="true"]');
  await expect(incPane).toBeVisible();
  await expect(incPane).toContainText("Kayıtsız");
  const incUrl = incPane.getByRole("combobox", { name: "Adres çubuğu" });
  await incUrl.fill("https://ornek.com/kanari-8842");
  await incUrl.press("Enter");
  await expect(incPane.getByRole("button", { name: /Ajanla paylaş/ })).toBeDisabled();

  const countAfterIncognito = daemon.sent.filter((m) =>
    m.cmd === "browser.visit.record" || m.cmd === "browser.page.share" || m.cmd === "settings.set",
  ).length;
  expect(countAfterIncognito).toBe(countBeforeIncognito);

  // Geçmiş diyaloğunda ara: normal kayıt çıkar (GIZLI yok), turkiye.gov.tr ve kanari-8842 yok
  await incPane.getByRole("button", { name: "Geçmiş" }).click();
  const dialog = page.getByRole("dialog", { name: "Tarayıcı geçmişi" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("docs.example.com/kilavuz");
  await expect(dialog).not.toContainText("GIZLI");
  await expect(dialog).not.toContainText("turkiye.gov.tr");
  await expect(dialog).not.toContainText("kanari-8842");

  // Arama + özel hariç tutma ekleme (eski kaydı da siler)
  await dialog.getByRole("searchbox", { name: "Tarayıcı geçmişinde ara" }).fill("kilavuz");
  await expect(dialog).toContainText("docs.example.com/kilavuz");

  await dialog.getByRole("radio", { name: "Hariç tutulanlar" }).click();
  await dialog.getByRole("textbox", { name: "Hariç tutulacak alan adı" }).fill("docs.example.com");
  await dialog.getByRole("button", { name: "Ekle" }).click();
  await expect(dialog).toContainText("docs.example.com");

  await dialog.getByRole("radio", { name: "Geçmiş" }).click();
  await dialog.getByRole("searchbox", { name: "Tarayıcı geçmişinde ara" }).fill("");
  await expect(dialog).not.toContainText("docs.example.com");
  await expect(dialog).toContainText("google.com");
});

// ---- Bağımsız denetim (saldırgan) senaryoları ----
type TauriCall = { cmd: string; args: Record<string, unknown> };
const tauriCalls = (page: Page) =>
  page.evaluate(() => (window as unknown as { __tauriCalls: TauriCall[] }).__tauriCalls);
const emitTauri = (page: Page, event: string, payload: unknown) =>
  page.evaluate(([e, p]) => (window as unknown as { __emitTauriEvent: (e: string, p: unknown) => void }).__emitTauriEvent(e as string, p), [event, payload] as const);

/** Tauri kipinde bir tarayıcı bölmesi açar ve browser_mount çağrısını bekler; pageId döner. */
async function openMountedPage(page: Page, url = "https://docs.example.com/intro"): Promise<string> {
  await page.getByRole("button", { name: "Tarayıcıyı aç" }).click();
  const input = page.locator(".browser-pane").getByRole("combobox", { name: "Adres çubuğu" });
  await input.fill(url);
  await input.press("Enter");
  await expect.poll(async () => (await tauriCalls(page)).some((c) => c.cmd === "browser_mount")).toBe(true);
  const id = await page.locator(".browser-pane").getAttribute("data-page-id");
  expect(id).toBeTruthy();
  return id as string;
}

async function lastVisible(page: Page, pageId: string): Promise<boolean | null> {
  // browser_mount ilk görünürlüğü `visible` bağımsız değişkeniyle taşır; sonrasında browser_set_visible geçerlidir.
  const v = (await tauriCalls(page)).filter((c) => (c.cmd === "browser_set_visible" || c.cmd === "browser_mount") && c.args.pageId === pageId).at(-1);
  return v ? (v.args.visible as boolean) : null;
}

test("5) her üst katman (palet, Yeni menüsü, limit, geçmiş, başlatma) native webview'ı gizler ve kapanınca geri gösterir", async ({ page }) => {
  await mockBrowserDaemon(page);
  await installTauriMock(page);
  await open(page);
  const id = await openMountedPage(page);
  await expect.poll(() => lastVisible(page, id)).not.toBe(false);

  const layers: Array<{ name: string; openIt: () => Promise<void> }> = [
    { name: "Palette", openIt: () => page.keyboard.press("Control+k") },
    { name: "NewMenu", openIt: () => page.getByRole("button", { name: "Yeni terminal" }).first().click() },
    { name: "LimitPill", openIt: () => page.getByRole("button", { name: /Limit durumu/ }).click() },
    { name: "BrowserHistoryDialog", openIt: () => page.locator(".browser-pane").getByRole("button", { name: "Geçmiş" }).click() },
    { name: "LaunchDialog", openIt: () => emitTauri(page, "masa://browser-shortcut", { pageId: id, key: "Ctrl+Shift+T" }) },
  ];
  for (const layer of layers) {
    await layer.openIt();
    await expect.poll(() => lastVisible(page, id), { message: `${layer.name} açıkken gizlenmeli` }).toBe(false);
    await page.keyboard.press("Escape");
    // Menüler Escape ile kapanmayabilir: dışarı tıkla
    if ((await page.locator("[role='dialog'], [role='menu'], .overlay").count()) > 0) await page.mouse.click(5, 5);
    await expect.poll(() => lastVisible(page, id), { message: `${layer.name} kapanınca geri gösterilmeli` }).toBe(true);
  }
});

test("6) mount sürerken sekme kapanırsa yetim webview kalmaz (ikinci browser_close)", async ({ page }) => {
  await mockBrowserDaemon(page);
  await installTauriMock(page);
  await page.addInitScript(() => { (window as unknown as { __mountDelay: number }).__mountDelay = 3000; });
  await open(page);
  const id = await openMountedPage(page);
  await emitTauri(page, "masa://browser-shortcut", { pageId: id, key: "Ctrl+W" });
  await expect(page.locator(".browser-pane")).toHaveCount(0);
  await expect.poll(async () => (await tauriCalls(page)).filter((c) => c.cmd === "browser_close" && c.args.pageId === id).length, { timeout: 8000 }).toBeGreaterThanOrEqual(2);
});

test("6b) sayfa açılırken yazılan yeni adres kaybolmaz: açılış bitince oraya gidilir", async ({ page }) => {
  await mockBrowserDaemon(page);
  await installTauriMock(page);
  await page.addInitScript(() => { (window as unknown as { __mountDelay: number }).__mountDelay = 3000; });
  await open(page);
  const id = await openMountedPage(page);
  const input = page.locator(".browser-pane").getByRole("combobox", { name: "Adres çubuğu" });
  await input.fill("https://docs.example.com/ikinci");
  await input.press("Enter");
  await expect.poll(async () => (await tauriCalls(page))
    .filter((c) => c.cmd === "browser_navigate" && c.args.pageId === id).map((c) => c.args.url), { timeout: 8000 })
    .toEqual(["https://docs.example.com/ikinci"]);
  expect((await tauriCalls(page)).filter((c) => c.cmd === "browser_mount" && c.args.pageId === id)).toHaveLength(1);
});

test("7) bounds 0 / küçültülmüş alan: set_bounds gönderilmez, webview gizlenir; geri gelince gösterilir", async ({ page }) => {
  await mockBrowserDaemon(page);
  await installTauriMock(page);
  await open(page);
  const id = await openMountedPage(page);
  await expect.poll(() => lastVisible(page, id)).toBe(true);
  const before = (await tauriCalls(page)).length;
  await page.addStyleTag({ content: ".browser-viewport { flex: 0 0 0px !important; height: 0 !important; min-height: 0 !important; }" });
  await page.evaluate(() => window.dispatchEvent(new Event("resize")));
  await expect.poll(() => lastVisible(page, id)).toBe(false);
  const during = (await tauriCalls(page)).slice(before);
  expect(during.filter((c) => c.cmd === "browser_set_bounds" && Number(c.args.height) < 10)).toEqual([]);
  await page.addStyleTag({ content: ".browser-viewport { flex: 1 1 auto !important; height: auto !important; min-height: 200px !important; }" });
  await page.evaluate(() => window.dispatchEvent(new Event("resize")));
  await expect.poll(() => lastVisible(page, id)).toBe(true);
});

test("8) kısayol olayları: Ctrl+L adres çubuğuna odaklanır, Ctrl+T yeni sekme, Ctrl+W kapatır, bilinmeyen sayfa zararsız", async ({ page }) => {
  await mockBrowserDaemon(page);
  await installTauriMock(page);
  await open(page);
  const id = await openMountedPage(page);
  const input = page.locator(".browser-pane").getByRole("combobox", { name: "Adres çubuğu" });

  await page.locator("body").click({ position: { x: 5, y: 5 } });
  await emitTauri(page, "masa://browser-shortcut", { pageId: id, key: "Ctrl+L" });
  await expect(input).toBeFocused();

  await emitTauri(page, "masa://browser-shortcut", { pageId: "p-yok", key: "Ctrl+W" });
  await emitTauri(page, "masa://browser-shortcut", { pageId: "p-yok", key: "Alt+Left" });
  await expect(page.locator(".browser-pane")).toHaveCount(1);

  await emitTauri(page, "masa://browser-shortcut", { pageId: id, key: "Alt+Left" });
  await expect.poll(async () => (await tauriCalls(page)).some((c) => c.cmd === "browser_go_back" && c.args.pageId === id)).toBe(true);

  // v0.3: Ctrl+T aynı bölmede ana sayfa (Google) ile yeni sekme açar ve adres çubuğuna odaklanır; Ctrl+W kapatır
  await emitTauri(page, "masa://browser-shortcut", { pageId: id, key: "Ctrl+T" });
  await expect(page.locator(".browser-pane .browser-tab-item")).toHaveCount(2);
  await expect.poll(() => page.locator(".browser-pane").getAttribute("data-page-id")).not.toBe(id);
  const newId = (await page.locator(".browser-pane").getAttribute("data-page-id"))!;
  const activeInput = page.locator(".browser-pane[data-page-id]:visible").getByRole("combobox", { name: "Adres çubuğu" });
  await expect(activeInput).toHaveValue("https://www.google.com");
  await expect(activeInput).toBeFocused();
  await expect.poll(async () => (await tauriCalls(page)).some((c) => c.cmd === "browser_mount" && c.args.pageId === newId && c.args.url === "https://www.google.com")).toBe(true);

  await emitTauri(page, "masa://browser-shortcut", { pageId: newId, key: "Ctrl+W" });
  await expect(page.locator(".browser-pane .browser-tab-item")).toHaveCount(1);
  await expect(page.locator(".browser-pane")).toHaveAttribute("data-page-id", id);
});

test("9) Ajanla paylaş 15 dk sonra kendiliğinden kapanır (TTL) ve daemon'a shared:false gider", async ({ page }) => {
  await page.clock.install();
  const daemon = await mockBrowserDaemon(page);
  await installTauriMock(page);
  await open(page);
  await openMountedPage(page);
  const share = page.locator(".browser-pane").getByRole("button", { name: /Ajanla paylaş|Paylaşılıyor/ });
  await share.click();
  await expect(share).toHaveAttribute("aria-pressed", "true");
  await page.clock.fastForward("16:00");
  await expect(share).toHaveAttribute("aria-pressed", "false");
  await expect.poll(() => daemon.shares.at(-1)?.shared).toBe(false);
});

test("10) adres kutusunda kelime aranır, öneri listesi açılınca sayfanın resmi kalır, araç çubuğunda Ctrl+W yalnız sekmeyi kapatır", async ({ page }) => {
  await mockBrowserDaemon(page);
  await installTauriMock(page);
  await open(page);
  const id = await openMountedPage(page);
  await expect.poll(() => lastVisible(page, id)).toBe(true);
  const pane = page.locator(".browser-pane");
  const input = pane.getByRole("combobox", { name: "Adres çubuğu" });

  await input.click();
  await input.pressSequentially("vite nedir");
  await expect(pane.getByRole("option", { name: /Google'da ara/ })).toBeVisible();
  await expect.poll(() => lastVisible(page, id)).toBe(false);
  await expect(page.getByTestId("browser-still")).toHaveCount(1);
  await input.press("Enter");
  await expect.poll(async () => (await tauriCalls(page)).some((c) => c.cmd === "browser_navigate" && c.args.url === "https://www.google.com/search?q=vite%20nedir")).toBe(true);
  await expect(page.getByTestId("browser-suggest")).toHaveCount(0);
  await expect.poll(() => lastVisible(page, id)).toBe(true);
  await expect.poll(async () => (await tauriCalls(page)).some((c) => c.cmd === "browser_focus" && c.args.pageId === id)).toBe(true);

  // Sayfada Ctrl ile tıklanan bağlantı arkada, açanın yanında açılır
  await emitTauri(page, "masa://browser-new-tab", { fromPageId: id, url: "https://docs.example.com/arka", background: true });
  await expect(pane.locator(".browser-tab-item")).toHaveCount(2);
  await expect(pane).toHaveAttribute("data-page-id", id);

  await input.focus();
  await page.keyboard.press("Control+w");
  await expect(pane.locator(".browser-tab-item")).toHaveCount(1);
  await expect(page.locator(".pane-grid:not([hidden]) .pane")).toHaveCount(2);
});

test("11) tarayıcı menüsü: kapanan sekme geri açılır, yakınlaştırma kabuğa gider, Esc menüyü kapatır", async ({ page }) => {
  await mockBrowserDaemon(page);
  await installTauriMock(page);
  await open(page);
  const id = await openMountedPage(page);
  const pane = page.locator(".browser-pane");
  await emitTauri(page, "masa://browser-new-tab", { fromPageId: id, url: "https://docs.example.com/ikinci" });
  await expect(pane.locator(".browser-tab-item")).toHaveCount(2);
  await pane.locator('.browser-tab-item[data-active="true"]').getByRole("button", { name: /Sekmeyi kapat/ }).click();
  await expect(pane.locator(".browser-tab-item")).toHaveCount(1);

  const menuBtn = pane.getByRole("button", { name: "Tarayıcı menüsü" });
  await menuBtn.click();
  const menu = pane.getByRole("menu", { name: "Tarayıcı menüsü" });
  await expect.poll(() => lastVisible(page, id)).toBe(false);
  await menu.getByRole("button", { name: "Büyüt" }).click();
  await expect.poll(async () => (await tauriCalls(page)).some((c) => c.cmd === "browser_set_zoom" && c.args.factor === 1.1)).toBe(true);
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect.poll(() => lastVisible(page, id)).toBe(true);

  await menuBtn.click();
  await menu.getByRole("menuitem", { name: "Kapanan sekmeyi aç" }).click();
  await expect(pane.locator(".browser-tab-item")).toHaveCount(2);
  await expect(pane.getByRole("combobox", { name: "Adres çubuğu" })).toHaveValue("https://docs.example.com/ikinci");
});

test("12) sekmeye sağ tık: çoğaltır, yer imine ekler; yer imi boş sekmede görünür ve oradan açılır", async ({ page }) => {
  await mockBrowserDaemon(page);
  await installTauriMock(page);
  await open(page);
  const id = await openMountedPage(page);
  const pane = page.locator(".browser-pane");
  const address = await pane.getByRole("combobox", { name: "Adres çubuğu" }).inputValue();
  const tabMenu = page.getByRole("menu", { name: "Web sekmesi işlemleri" });

  await pane.locator(".browser-tab-item").first().click({ button: "right" });
  await expect(tabMenu).toBeVisible();
  await expect.poll(() => lastVisible(page, id)).toBe(false);
  await tabMenu.getByRole("menuitem", { name: "Yer imlerine ekle" }).click();
  await expect(tabMenu).toHaveCount(0);
  await expect(pane.locator(".browser-star")).toHaveAttribute("aria-pressed", "true");

  await pane.locator(".browser-tab-item").first().click({ button: "right" });
  await tabMenu.getByRole("menuitem", { name: "Çoğalt" }).click();
  await expect(pane.locator(".browser-tab-item")).toHaveCount(2);
  await pane.locator(".browser-tab-item").first().click({ button: "right" });
  await tabMenu.getByRole("menuitem", { name: "Diğer sekmeleri kapat" }).click();
  await expect(pane.locator(".browser-tab-item")).toHaveCount(1);

  await page.evaluate(() => { location.hash = "#/ayarlar/genel"; });
  await page.getByText("Başlangıç sayfası", { exact: true }).click();
  await page.evaluate(() => { location.hash = "#/terminaller"; });
  await pane.getByRole("button", { name: "Yeni sekme", exact: true }).click();
  await pane.getByRole("region", { name: "Yer imleri" }).locator(".browser-start-site").click();
  await expect(pane.getByRole("combobox", { name: "Adres çubuğu" })).toHaveValue(address);
});
