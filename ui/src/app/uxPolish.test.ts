// Paket 3 + Paket 1 IPC uyumu: UX akışları, çalışma yüzeyi, Paket D cilası ve cancel_quit_all testleri.
import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DataPanel, Note, Project, SetupStatus, Terminal } from "../lib/protocol.gen";
import { SETUP_DISMISSED_KEY } from "../lib/setup";
import { useStore } from "../lib/store";
import type { Store } from "../lib/store";
import { isWeatherWaiting, WEATHER_PENDING_TIMEOUT_MS } from "../lib/weather";
import { cancelQuitAll } from "../lib/daemon";
import { TemplateManagerBody, useTemplateStore } from "../components/Templates";
import { handleQuitEvent } from "./useQuitListener";

const calls: Array<{ method: string; params: Record<string, unknown> }> = [];
let seq = 0;

vi.mock("./connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      if (method === "terminal.open" || method === "template.launch") {
        const id = `t-new-${++seq}`;
        return Promise.resolve({
          id, launch_id: "l", project_id: (params.project_id as string | null) ?? null,
          profile: String(params.profile ?? "claude"), title: id, cwd: "C:/code/masa",
          status: "running", started_at: 1, last_activity_at: 1,
        } satisfies Terminal);
      }
      return Promise.resolve({});
    }),
  },
}));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));

const { dismissSetup, launchTemplate, openTerminal } = await import("./actions");
const { LaunchPanel, NewMenu } = await import("../components/Launch");
const { LimitPill } = await import("../components/LimitPill");
const { NoteDialog } = await import("../components/NoteDialog");
const { SetupDialog } = await import("../components/SetupDialog");
const { QuitDialog } = await import("../components/QuitDialog");
const { TopBar } = await import("../components/Shell");
const { Home } = await import("../views/home/Home");
const { DataPanels } = await import("../views/home/DataPanels");
const { Notes } = await import("../views/notes/Notes");
const { LimitPage } = await import("../views/panel/LimitPage");
const { PanelPage } = await import("../views/panel/PanelPage");

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

const mkProj = (id: string): Project => ({
  id, name: "Masa", status: "aktif", phase: null, next_action: null, updated: "2026-11-25", folder: "C:/code/masa", workers: [],
});

const mkPanel = (name: string, data: unknown, o: Partial<DataPanel> = {}): DataPanel => ({
  name, title: name === "hava" ? "Hava" : name === "piyasa" ? "Piyasa" : "Haberler",
  privacy: "E0", interval_s: 1800, stale_after_s: 5400, stale: false, generated_at: 1000,
  last_error: null, last_error_at: null, problem: null, data: data as DataPanel["data"], ...o,
});

const HAVA = { location: "İzmir", timezone: "Europe/Istanbul", current: { temp: 14, code: 1, wind: 5 }, days: [] };
const PIYASA = { items: [{ key: "USDTRY", label: "USD/TRY", value: 35, change_pct: 0.2, spark: [], stale: false }] };
const BRIEF = {
  generated_at: "2026-11-25T08:00:00+03:00",
  expires_at: "2099-01-01T00:00:00+03:00",
  stale: false,
  markets: [{ key: "USDTRY", label: "USD/TRY", value: 35, change_pct: 0.2, as_of: "", stale: false }],
  news: [{ title: "Haber", source: "Kaynak", url: "https://example.org/1", published_at: "" }],
};

beforeEach(() => {
  calls.length = 0;
  seq = 0;
  vi.stubGlobal("window", {
    location: { hash: "#/" },
    history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() },
    addEventListener: vi.fn(),
  });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
  syncStore({
    projects: [mkProj("masa")],
    terminals: [],
    agents: [],
    attention: [],
    tasks: [],
    notes: [],
    panels: [],
    accounts: [],
    profiles: [{ name: "claude", label: "Claude" }],
    selectedAccounts: {},
    settings: {},
    limit: null,
    quota: null,
    dailyBrief: null,
    setup: null,
    setupOpen: false,
    noteOpen: false,
    launchOpen: false,
    quitConfirmOpen: false,
    weatherPending: null,
    weatherPendingAt: null,
    view: "home",
    projectId: null,
    panelId: null,
    terminalId: null,
  } as Partial<Store>);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Paket 3: proje sayfasından terminal açma yerinde kalır", () => {
  it("view=project ve aynı projede openTerminal #/terminaller'e atmaz, terminalId güncellenir ve launchOpen kapanır", async () => {
    syncStore({ view: "project", projectId: "masa", launchOpen: true } as Partial<Store>);
    const t = await openTerminal("claude", { kind: "project", projectId: "masa" });
    expect(useStore.getState().view).toBe("project");
    expect(useStore.getState().terminalId).toBe(t.id);
    expect(useStore.getState().launchOpen).toBe(false);
  });

  it("view=project ama şef hedeflenirse #/terminaller'e geçer; şablonda aynı projede kalır", async () => {
    syncStore({ view: "project", projectId: "masa" } as Partial<Store>);
    await openTerminal("claude", { kind: "chief" });
    expect(useStore.getState().view).toBe("terminals");

    syncStore({ view: "project", projectId: "masa", launchOpen: true } as Partial<Store>);
    const tpl = { id: "tpl1", label: "Test", profile: "claude", where: "project" as const, prompt: "", builtin: true };
    const t2 = await launchTemplate(tpl, { kind: "project", projectId: "masa" });
    expect(useStore.getState().view).toBe("project");
    expect(useStore.getState().terminalId).toBe(t2.id);
  });
});

describe("Paket 3: + Yeni menüsünde Gizli oturum anahtarı ve LimitPill boş durumu", () => {
  it("NewMenu ve LaunchPanel Gizli oturum kutusunu Şablonlar bölümünün üstünde/ayrı sunar", () => {
    const syncTemplates = (next: { items: typeof items; loaded: boolean; failed: boolean }) => {
      useTemplateStore.setState(next);
      Object.assign(useTemplateStore.getInitialState(), useTemplateStore.getState());
    };
    const items = [{ id: "tpl1", label: "Hızlı Şef", profile: "claude", where: "chief" as const, prompt: "", builtin: true }];
    syncTemplates({ loaded: true, failed: false, items });
    syncStore({ launchOpen: true, launchTarget: { kind: "chief" } } as Partial<Store>);

    const menuHtml = renderToStaticMarkup(createElement(NewMenu));
    expect(menuHtml).toContain("Gizli oturum");
    expect(menuHtml).toContain('type="checkbox"');
    expect(menuHtml).toContain("Hızlı Şef");
    expect(menuHtml.indexOf("Gizli oturum")).toBeLessThan(menuHtml.indexOf("Başlatma şablonları"));

    const panelHtml = renderToStaticMarkup(createElement(LaunchPanel));
    expect(panelHtml).toContain("Gizli oturum");
    expect(panelHtml).toContain("Hızlı Şef");
    expect(panelHtml.indexOf("Gizli oturum")).toBeLessThan(panelHtml.indexOf("Başlatma şablonları"));

    syncTemplates({ items: [], loaded: false, failed: false });
  });

  it("LimitPill veri yokken kaybolmaz; nötr düğme gösterir", () => {
    const html = renderToStaticMarkup(createElement(LimitPill));
    expect(html).toContain('class="limit-pill"');
    expect(html).toContain('data-empty="true"');
    expect(html).toContain("Limit");
    expect(html).toContain("veri yok");
  });
});

describe("Paket 3: Ana ekran DailyBrief / PanelsGlance tekleştirme", () => {
  it("canlı piyasa/haber paneli varken DailyBrief tekrar çizilmez; yalnız PanelsGlance kalır", () => {
    syncStore({ dailyBrief: BRIEF, panels: [mkPanel("piyasa", PIYASA), mkPanel("hava", HAVA)] } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(Home));
    expect(html).toContain("Panellerden özet");
    expect(html).not.toContain('aria-label="Günlük bakış"');
  });

  it("veri paneli yokken eski daemon dailyBrief kartı geri dönüş olarak görünür", () => {
    syncStore({ dailyBrief: BRIEF, panels: [] } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(Home));
    expect(html).toContain('aria-label="Günlük bakış"');
  });
});

describe("Paket 3: SetupDialog restart_needed", () => {
  const stRestart: SetupStatus = {
    tools: [{ target: "claude", state: "yok", version: null, path: null, note: null, manual_url: "https://example.test" }],
    busy: null,
    last: [],
    config: { vault_root: "C:/v", vault_ok: true, code_root: "C:/c", code_ok: true, accounts: 0, local_file: true, restart_needed: true },
  };

  it("restart_needed iken buton 'Kapat' yazar ve dismissSetup SETUP_DISMISSED_KEY yazmaz", async () => {
    syncStore({ setupOpen: true, setup: stRestart } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(SetupDialog));
    expect(html).toContain(">Kapat</button>");
    expect(html).not.toContain(">Atla</button>");

    await dismissSetup();
    expect(useStore.getState().setupOpen).toBe(false);
    expect(calls.some((c) => c.method === "settings.set" && c.params.key === SETUP_DISMISSED_KEY)).toBe(false);
  });

  it("normal durumda dismissSetup SETUP_DISMISSED_KEY yazar", async () => {
    syncStore({ setupOpen: true, setup: { ...stRestart, config: { ...stRestart.config!, restart_needed: false } } } as Partial<Store>);
    await dismissSetup();
    expect(calls.some((c) => c.method === "settings.set" && c.params.key === SETUP_DISMISSED_KEY)).toBe(true);
  });

  it("sihirbaz tamamlandıktan sonra completed:true ile bayat restart_needed olsa da SETUP_DISMISSED_KEY yazılır", async () => {
    syncStore({ setupOpen: true, setup: stRestart } as Partial<Store>);
    await dismissSetup({ completed: true });
    expect(calls.some((c) => c.method === "settings.set" && c.params.key === SETUP_DISMISSED_KEY)).toBe(true);
  });

  it("applySnapshot yeniden bağlanmada snapshotSeq sayacını artırır ve otomatik yeniden başlatma metni Çık istemez", async () => {
    const { applySnapshot, emptyServerData } = await import("../lib/store");
    const { kurulumCopy } = await import("../metin/kurulum");
    const snap = { projects: [], terminals: [], agents: [], tasks: [], attention: [], settings: {} };
    const s1 = applySnapshot(emptyServerData(), snap);
    const s2 = applySnapshot(s1, snap);
    expect(s1.snapshotSeq).toBe(1);
    expect(s2.snapshotSeq).toBe(2);
    expect(kurulumCopy("tr").bitti.govdeOto).not.toContain("tepsi");
    expect(kurulumCopy("en").bitti.govdeOto).not.toContain("Quit");
  });
});

describe("Paket 3: Hava şehir yenileme hatada takılı kalmaz ve hızlı iki seçimde erken kapanmaz", () => {
  it("isWeatherWaiting hedef şehir gelince, yeni hata oluşunca veya üst süre dolunca false döner; ilk şehrin geç yanıtında beklemede kalır", () => {
    const base = { targetCity: "Çankaya", lastError: null, lastErrorAt: null, generatedAt: 1000 };
    // Bekleme sürüyor
    expect(isWeatherWaiting("Çankaya", 1500, "İzmir", { last_error: null, last_error_at: null, generated_at: 1000 }, base, 1600)).toBe(true);
    // Hızlı iki şehir seçiminde ilk şehrin (Ankara) geç gelen yanıtı generated_at'i güncellese de Çankaya beklenmeye devam eder
    expect(isWeatherWaiting("Çankaya", 1500, "Ankara", { last_error: null, last_error_at: null, generated_at: 1700 }, base, 1800)).toBe(true);
    // Yeni hata geldiğinde bekleme biter
    expect(isWeatherWaiting("Çankaya", 1500, "İzmir", { last_error: "ağ yok", last_error_at: 1600, generated_at: 1000 }, base, 1800)).toBe(false);
    // Hedef şehir geldiğinde bekleme biter
    expect(isWeatherWaiting("Çankaya", 1500, "Çankaya", { last_error: null, last_error_at: null, generated_at: 1900 }, base, 2000)).toBe(false);
    // Üst süre aşımı dolduğunda sonsuza dek takılı kalmaz
    expect(isWeatherWaiting("Çankaya", 1500, "Ankara", { last_error: null, last_error_at: null, generated_at: 1700 }, base, 1500 + WEATHER_PENDING_TIMEOUT_MS)).toBe(false);
  });

  it("HavaCard panelde last_error varken 'yenileniyor' göstermeyi bırakır", () => {
    const now = Date.now();
    syncStore({
      panels: [mkPanel("hava", HAVA, { last_error: "ağ zaman aşımı", last_error_at: now - 100 })],
      weatherPending: "Çankaya",
      weatherPendingAt: now - 500,
    } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(DataPanels));
    expect(html).not.toContain("Çankaya için yenileniyor");
    expect(html).toContain("ağ zaman aşımı");
  });
});

describe("Paket 3: Inbox / Notlar ayrımı ve geliştirici ayrıntıları", () => {
  it("NoteDialog Vault inbox başlığını taşır; #/panel/inbox canlı görünür (Henüz bağlı değil yok)", () => {
    const note: Note = {
      id: 1, text: "Test ajan notu", kind: "metin", status: "acik", source: "masa",
      project: null, agent_note: null, created_at: Date.now(), updated_at: Date.now(),
    };
    syncStore({ noteOpen: true, panelId: "inbox", notes: [note] } as Partial<Store>);
    const dlg = renderToStaticMarkup(createElement(NoteDialog));
    expect(dlg).toContain("Hızlı not (Vault inbox)");
    expect(dlg).toContain("Notlar&#x27;a git");

    const panel = renderToStaticMarkup(createElement(PanelPage));
    expect(panel).not.toContain("Henüz bağlı değil");
    expect(panel).toContain("Vault inbox");
    expect(panel).toContain("Test ajan notu");
  });

  it("LimitPage teknik alanları details içine alır; Notes tools/notlar.py'yi yalnız tooltip'te tutar; TopBar palette-trigger ve kısayol rozetini çizer", () => {
    syncStore({ quota: { antigravity_last_error_at: null, pool: null, pool_configured: true } } as Partial<Store>);
    const limHtml = renderToStaticMarkup(createElement(LimitPage));
    expect(limHtml).toContain("<details");
    expect(limHtml).toContain("Yapılandırma ayrıntısı");

    const notesHtml = renderToStaticMarkup(createElement(Notes));
    expect(notesHtml).not.toContain(">tools/notlar.py<");
    expect(notesHtml).toContain('title="Ajanlar bu kuyruğu tools/notlar.py ile okur."');

    const topHtml = renderToStaticMarkup(createElement(TopBar));
    expect(topHtml).toContain('class="btn palette-trigger"');
    expect(topHtml).toContain('aria-label="Komut paletini aç"');
    expect(topHtml).toContain('class="kbd"');
  });
});

describe("Paket 1 uyumu: cancelQuitAll IPC ve tepsi quit_all yarış koruması", () => {
  it("Tauri ortamında invoke('cancel_quit_all') çağırır; Tauri dışında güvenli no-op", async () => {
    await expect(cancelQuitAll()).resolves.toBeUndefined();

    const invoke = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("window", { __TAURI_INTERNALS__: { invoke } });
    await cancelQuitAll();
    expect(invoke).toHaveBeenCalledWith("cancel_quit_all");
  });

  it("handleQuitEvent açık terminal varken QuitDialog açar ve 5 sn kör çıkışı HEMEN cancel_quit_all ile iptal eder", async () => {
    const invoke = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("window", { __TAURI_INTERNALS__: { invoke } });
    syncStore({
      terminals: [{
        id: "t1", launch_id: "l1", project_id: "masa", profile: "claude", title: "term-1",
        cwd: "C:/code/masa", status: "running", started_at: 1, last_activity_at: 1,
      }],
      quitConfirmOpen: false,
    } as Partial<Store>);

    handleQuitEvent();
    await Promise.resolve();

    expect(useStore.getState().quitConfirmOpen).toBe(true);
    expect(invoke).toHaveBeenCalledWith("cancel_quit_all");
    expect(calls.some((c) => c.method === "daemon.shutdown")).toBe(false);
    expect(invoke).not.toHaveBeenCalledWith("quit_app");
  });

  it("handleQuitEvent açık terminal yokken diyalog açmadan daemon.shutdown ve quit_app çağırır", async () => {
    const invoke = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("window", { __TAURI_INTERNALS__: { invoke } });
    syncStore({ terminals: [], quitConfirmOpen: false } as Partial<Store>);

    handleQuitEvent();
    await new Promise((r) => setTimeout(r, 0));

    expect(useStore.getState().quitConfirmOpen).toBe(false);
    expect(invoke).not.toHaveBeenCalledWith("cancel_quit_all");
    expect(calls.some((c) => c.method === "daemon.shutdown" && c.params.kill_terminals === true)).toBe(true);
    expect(invoke).toHaveBeenCalledWith("quit_app");
  });

  it("QuitDialog açıkken onay ve Vazgeç düğmelerini gösterir", () => {
    syncStore({ quitConfirmOpen: true } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(QuitDialog));
    expect(html).toContain("Çık ve terminalleri kapat");
    expect(html).toContain("Vazgeç");
    expect(html).toContain("Evet, kapat");
  });
});

describe("arkadas-hata(3): Dialog portal + üst katman ve Başlatma şablonları boş durumu", () => {
  it("Dialog createPortal ile body'ye bağlanır ve .overlay/.dialog en üst katman z-index + opak yüzeye sahiptir", () => {
    const uiSrc = readFileSync(new URL("../components/ui.tsx", import.meta.url), "utf8");
    expect(uiSrc).toContain("createPortal");
    expect(uiSrc).toContain("document.body");
    const css = readFileSync(new URL("../design/components.css", import.meta.url), "utf8");
    expect(css).toMatch(/\.overlay\s*\{[^}]*z-index:\s*90/);
    expect(css).toMatch(/\.dialog\s*\{[^}]*z-index:\s*91/);
    expect(css).toMatch(/\.dialog\s*\{[^}]*background:\s*var\(--overlay\)/);
  });

  it("TemplateManagerBody boşken açıklayıcı metin ve Yeni şablon ekle düğmesi gösterir", () => {
    const html = renderToStaticMarkup(createElement(TemplateManagerBody, {
      items: [],
      profiles: [{ name: "claude", label: "Claude", available: true, first_prompt: true }],
      onClose: () => {},
    }));
    expect(html).toContain("Henüz başlatma şablonu yok");
    expect(html).toContain("tek tıkla terminal açmanı sağlar");
    expect(html).toContain("Yeni şablon ekle");
    expect(html).toContain("tpl-empty");
  });
});

describe("arkadas-hata(5): SetupDialog kurulu rozeti, alt hizalı açıklamalar ve opak örtü", () => {
  it("kurulu araçta pasif onay kutusu yerine 'Kurulu ✓' rozeti ve alt satırda açıklama gösterir", () => {
    const allInstalled: SetupStatus = {
      tools: [
        { target: "claude", state: "kurulu", version: "2.1.0", path: "C:/bin/claude", note: null, manual_url: "https://example.test/claude" },
        { target: "agy", state: "kurulu", version: "1.5.0", path: "C:/bin/agy", note: null, manual_url: "https://example.test/agy" },
      ],
      busy: null,
      last: [],
      config: { vault_root: "C:/v", vault_ok: true, code_root: "C:/c", code_ok: true, accounts: 1, local_file: true, restart_needed: false },
    };
    syncStore({ setupOpen: true, setup: allInstalled } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(SetupDialog));
    expect(html).toContain("Kurulu ✓");
    expect(html).not.toContain('type="checkbox"');
    expect(html).toContain("setup-tool-row");
    expect(html).toContain("setup-tool-meta");
    expect(html).toContain("setup-tool-hint");
    expect(html).toContain(">Kapat</button>");
    expect(html).not.toContain(">Kur</button>");
  });

  it("kurulu olmayan araçta tıklanabilir (disabled olmayan) onay kutusu gösterir", () => {
    const missing: SetupStatus = {
      tools: [
        { target: "claude", state: "kurulu", version: "2.1.0", path: "C:/bin/claude", note: null, manual_url: "https://example.test/claude" },
        { target: "agy", state: "yok", version: null, path: null, note: null, manual_url: "https://example.test/agy" },
      ],
      busy: null,
      last: [],
      config: { vault_root: "C:/v", vault_ok: true, code_root: "C:/c", code_ok: true, accounts: 1, local_file: true, restart_needed: false },
    };
    syncStore({ setupOpen: true, setup: missing } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(SetupDialog));
    expect(html).toContain("kurulu-rozet-claude");
    expect(html).toContain('aria-label="Antigravity (agy) kur"');
    expect(html).not.toMatch(/aria-label="Antigravity \(agy\) kur"[^>]*disabled/);
    expect(html).toContain(">Kur</button>");
  });
});

describe("arkadas-tur3(4): #/paneller/tasks başlığı bayat görevleri güncel sayıdan ayırır", () => {
  it("PanelPage tasks görünümü güncel ve eski görev sayılarını yan panel/pano ile aynı kuralla ayırır", () => {
    const today = new Date();
    const freshDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")} 09:00`;
    syncStore({
      panelId: "tasks",
      tasks: [
        { id: "f1", project: "Masa", title: "Güncel iş", status: "açık", started: freshDate, editable: true },
        { id: "o1", project: "Masa", title: "Eski iş", status: "açık", started: "2020-01-01 09:00", editable: true },
        { id: "o2", project: "Masa", title: "Bayat iş", status: "bayat", started: freshDate, editable: true },
        { id: "c1", project: "Masa", title: "Biten iş", status: "BİTTİ", started: freshDate, editable: true },
      ],
    } as Partial<Store>);
    const html = renderToStaticMarkup(createElement(PanelPage));
    expect(html).toContain('<h2 class="section-label">Açık görevler</h2><span class="meta faint">1 · 2 eski</span>');
    expect(html).toContain("1 biten görev gizli");

    // Yalnız eski/bayat görev varken başlık 0 · 2 eski gösterir (2 değil)
    syncStore({
      panelId: "tasks",
      tasks: [
        { id: "o1", project: "Masa", title: "Eski iş", status: "açık", started: "2020-01-01 09:00", editable: true },
        { id: "o2", project: "Masa", title: "Bayat iş", status: "bayat", started: freshDate, editable: true },
      ],
    } as Partial<Store>);
    const staleHtml = renderToStaticMarkup(createElement(PanelPage));
    expect(staleHtml).toContain('<h2 class="section-label">Açık görevler</h2><span class="meta faint">0 · 2 eski</span>');
  });
});
