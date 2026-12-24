import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { LAYOUT_KEY, MAX_PANES } from "../terminal/layout";

const calls: Array<{ method: string; params: Record<string, unknown> }> = [];
let seq = 0;
let release: Array<() => void> = [];
let closeHandler: ((id: string) => Promise<unknown>) | null = null;
let rpcOverride: ((method: string, params: Record<string, unknown>) => Promise<unknown> | null) | null = null;
vi.mock("./connection", () => ({
  client: {
    request: vi.fn((method: string, params: Record<string, unknown>) => {
      calls.push({ method, params });
      const custom = rpcOverride?.(method, params);
      if (custom) return custom;
      if (method === "terminal.open") {
        const id = `n${++seq}`;
        return new Promise((res) => {
          release.push(() => res(mk(id)));
        });
      }
      if (method === "terminal.close" && closeHandler) {
        return closeHandler(String(params.id));
      }
      return Promise.resolve({});
    }),
  },
}));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));
const {
  cancelSeal, cancelSetup, closeTerminal, commitLayout, dismissRestore, dismissSetup,
  focusPaneAction, focusTerminalAction, liveLayout, restoreLayout, splitTab,
} = await import("./actions");
const { runCleanStart, toggleTerminalHidden } = await import("../views/terminals/Terminals");

const mk = (id: string): Terminal => ({ id, launch_id: "l", project_id: null, profile: "pwsh", title: id, cwd: "c", status: "running", started_at: 0, last_activity_at: 0 });
const flush = () => new Promise((r) => setTimeout(r, 0));
const opens = () => calls.filter((c) => c.method === "terminal.open").length;

beforeEach(() => {
  calls.length = 0; seq = 0; release = []; closeHandler = null; rpcOverride = null;
  useStore.setState({ terminals: [mk("a")], settings: {}, terminalId: "a", notice: "", recentTabs: [], view: "terminals", setup: null, setupOpen: false, restore: null });
});

describe("splitTab yarışı", () => {
  it("uçuştaki bölme varken ikinci çağrı yeni terminal açmaz", async () => {
    const p1 = splitTab("tab-a", "cols");
    const p2 = splitTab("tab-a", "cols");
    const p3 = splitTab("tab-a", "cols");
    await flush();
    expect(opens()).toBe(1);
    release.forEach((r) => r());
    await Promise.all([p1, p2, p3]);
    expect(useStore.getState().terminals).toHaveLength(2);
  });
  it("sürdürülmüş oturumu bölünce aynı konuşma ikinci kez açılmaz; worktree ve gizlilik korunur", async () => {
    useStore.setState({ profiles: [], terminals: [{ ...mk("a"), profile: "claude-surdur", project_id: "p1", worktree_id: "w1", hidden: true }] });
    const p = splitTab("tab-a", "cols");
    await flush();
    expect(calls.find((c) => c.method === "terminal.open")?.params).toMatchObject({ profile: "claude", project_id: "p1", worktree_id: "w1", hidden: true });
    release[0]();
    await p;
  });
  it("tarayıcı bölmesi odaktayken de böler: sekmedeki terminali, yoksa tarayıcıyı çoğaltır", async () => {
    const page = { id: "b1", url: "", title: "", incognito: false, excluded: false } as never;
    const tab = (panes: string[]) => ({ [LAYOUT_KEY]: { tabs: [{ id: "T", name: "", dir: "cols", panes, focus: "page:b1" }] } });
    useStore.setState({ profiles: [], terminals: [{ ...mk("a"), project_id: "p1" }], browserPages: [page], settings: tab(["a", "page:b1"]), terminalId: "page:b1" });
    const p = splitTab("T", "cols");
    await flush();
    expect(calls.find((c) => c.method === "terminal.open")?.params).toMatchObject({ profile: "pwsh", project_id: "p1" });
    release[0]();
    await p;
    expect(liveLayout().tabs[0].panes).toEqual(["a", "page:b1", "n1"]);

    useStore.setState({ terminals: [], browserPages: [page], settings: tab(["page:b1"]), terminalId: "page:b1" });
    await splitTab("T", "rows");
    expect(opens()).toBe(1);
    expect(liveLayout().tabs).toMatchObject([{ id: "T", dir: "rows" }]);
    expect(liveLayout().tabs[0].panes).toHaveLength(2);
    useStore.setState({ browserPages: [] });
  });
  it("await sonrası sınır aşılmışsa fazla terminali kapatır, yetim sekme yok", async () => {
    const p = splitTab("tab-a", "cols");
    await flush();
    // Bu sırada başka yoldan sekme dolar
    const full = { tabs: [{ id: "tab-a", name: "", dir: "cols", panes: ["a", "x1", "x2", "x3"], focus: "a" }] };
    useStore.setState({ terminals: ["a", "x1", "x2", "x3"].map(mk), settings: { [LAYOUT_KEY]: full } });
    release[0]();
    await p;
    expect(calls.some((c) => c.method === "terminal.close" && c.params.id === "n1")).toBe(true);
    const ids = useStore.getState().terminals.map((t) => t.id);
    expect(ids).not.toContain("n1");
    expect(ids.length).toBeLessThanOrEqual(MAX_PANES);
  });
});

describe("odak ve seçili terminal", () => {
  const two = () => {
    useStore.setState({
      terminals: ["a", "b"].map(mk),
      settings: { [LAYOUT_KEY]: { tabs: [{ id: "tab-a", name: "", dir: "cols", panes: ["a", "b"], focus: "a" }] } },
      terminalId: "a",
    });
  };
  it("bölme odaklanınca store.terminalId eşitlenir", () => {
    two();
    focusPaneAction("tab-a", "b");
    expect(useStore.getState().terminalId).toBe("b");
  });
  it("odaktaki bölme kapanınca terminalId kalan bölmeye geçer", async () => {
    two();
    await closeTerminal("a");
    expect(useStore.getState().terminalId).toBe("b");
  });
  it("focusTerminalAction terminal.focus komutunu yollar; dikkatli aynı bölmede focusPaneAction da yollar", () => {
    two();
    focusTerminalAction("b");
    expect(calls.some((c) => c.method === "terminal.focus" && c.params.id === "b")).toBe(true);
    calls.length = 0;
    useStore.setState({ agents: [] });
    focusPaneAction("tab-a", "a");
    expect(calls.some((c) => c.method === "terminal.focus")).toBe(false);
    useStore.setState({
      agents: [{
        session_id: "s1", provider: "claude", state: "permission", attention: true,
        confidence: "certain", project_id: null, terminal_id: "a", subagents: 0,
        error_reason: null, started_at: 0, updated_at: 0,
      }],
    });
    focusPaneAction("tab-a", "a");
    expect(calls.some((c) => c.method === "terminal.focus" && c.params.id === "a")).toBe(true);
  });
});

describe("iyimser kapatma ve son-aktif terminal seçimi", () => {
  it("closeTerminal sekmeyi daemon yanıtından önce hemen kaldırır ve en yakın komşuyu seçer", async () => {
    let finishClose: () => void = () => undefined;
    closeHandler = () => new Promise((res) => { finishClose = () => res({}); });
    useStore.setState({
      terminals: ["a", "b", "c"].map(mk),
      settings: {
        [LAYOUT_KEY]: {
          tabs: [
            { id: "ta", name: "", dir: "cols", panes: ["a"], focus: "a" },
            { id: "tb", name: "", dir: "cols", panes: ["b"], focus: "b" },
            { id: "tc", name: "", dir: "cols", panes: ["c"], focus: "c" },
          ],
        },
      },
      terminalId: "b",
    });

    const p = closeTerminal("b");
    // Await henüz tamamlanmadan arayüzden kalkmış olmalı
    expect(useStore.getState().terminals.map((t) => t.id)).toEqual(["a", "c"]);
    expect(useStore.getState().terminalId).toBe("c");
    finishClose();
    await p;
    expect(useStore.getState().notice).toBe("");
  });

  it("closeTerminal hata verirse sekmeyi geri getirmez, yalnız bildirim gösterir", async () => {
    closeHandler = () => Promise.reject(Object.assign(new Error("kapanamadı"), { code: "internal" }));
    useStore.setState({ terminals: ["a", "b"].map(mk), terminalId: "a" });
    await closeTerminal("a");
    expect(useStore.getState().terminals.map((t) => t.id)).toEqual(["b"]);
    expect(useStore.getState().notice).toBe("kapanamadı");
  });

  it("closeTerminal not_found alırsa bildirim üretmez", async () => {
    closeHandler = () => Promise.reject(Object.assign(new Error("yok"), { code: "not_found" }));
    useStore.setState({ terminals: ["a"].map(mk), terminalId: "a" });
    await closeTerminal("a");
    expect(useStore.getState().terminals).toEqual([]);
    expect(useStore.getState().terminalId).toBeNull();
    expect(useStore.getState().notice).toBe("");
  });

  it("başka görünümden terminallere dönünce son aktif sekme ve bölme korunur; kapanmışsa komşuya düşer", () => {
    useStore.setState({
      terminals: ["a", "b", "c"].map(mk),
      settings: {
        [LAYOUT_KEY]: {
          tabs: [
            { id: "ta", name: "", dir: "cols", panes: ["a"], focus: "a" },
            { id: "tb", name: "", dir: "cols", panes: ["b", "c"], focus: "b" },
          ],
        },
      },
      view: "terminals",
      terminalId: "c",
    });

    const s = useStore.getState();
    s.go("home");
    expect(useStore.getState().view).toBe("home");
    expect(useStore.getState().terminalId).toBe("c");

    s.go("terminals");
    expect(useStore.getState().terminalId).toBe("c");
    const layout = useStore.getState().settings[LAYOUT_KEY] as { tabs: Array<{ id: string; focus: string }> };
    expect(layout.tabs.find((t) => t.id === "tb")?.focus).toBe("c");

    // Şimdi "c" ana ekrandayken kapansın; terminallere dönünce en yakın komşu "b" seçilsin
    s.go("home");
    useStore.setState({ terminals: ["a", "b"].map(mk) });
    s.go("terminals");
    expect(useStore.getState().terminalId).toBe("b");
  });
});

describe("kullanıcı aksiyonu hata görünürlüğü (yutulan hatalar kapatıldı)", () => {
  it("commitLayout settings.set başarısız olunca üst çubuk bildirimini yazar", async () => {
    rpcOverride = (method) => (method === "settings.set" ? Promise.reject(new Error("disk kilitli")) : null);
    commitLayout({ tabs: [{ id: "tab-a", name: "", dir: "cols", panes: ["a"], focus: "a" }] });
    await flush();
    expect(useStore.getState().notice).toBe("disk kilitli");
  });

  it("dismissRestore hata verirse Türkçe varsayılan veya daemon iletisini gösterir", async () => {
    rpcOverride = (method) => (method === "restore.dismiss" ? Promise.reject(new Error("")) : null);
    await dismissRestore();
    expect(useStore.getState().notice).toBe("Geri yükleme kapatma kaydedilemedi");
  });

  it("cancelSeal not_found dışında hatayı bildirir, not_found sessiz kalır", async () => {
    rpcOverride = (method) => (method === "terminal.seal_cancel" ? Promise.reject(Object.assign(new Error("zaten yok"), { code: "not_found" })) : null);
    await cancelSeal("a");
    expect(useStore.getState().notice).toBe("");

    rpcOverride = (method) => (method === "terminal.seal_cancel" ? Promise.reject(new Error("iptal reddedildi")) : null);
    await cancelSeal("a");
    expect(useStore.getState().notice).toBe("iptal reddedildi");
  });

  it("cancelSetup ve dismissSetup hata verince kullanıcıya bildirir", async () => {
    rpcOverride = (method) => (method === "setup.cancel" ? Promise.reject(new Error("süreç durdurulamadı")) : null);
    await cancelSetup();
    expect(useStore.getState().notice).toBe("süreç durdurulamadı");

    useStore.setState({ notice: "", setup: { tools: [], busy: null, last: [] }, setupOpen: true });
    rpcOverride = (method) => (method === "settings.set" ? Promise.reject(new Error("")) : null);
    await dismissSetup();
    expect(useStore.getState().notice).toBe("Kurulum tercihi kaydedilemedi");
  });

  it("toggleTerminalHidden hata verince gizli oturum hatasını üst çubukta gösterir", async () => {
    rpcOverride = (method) => (method === "terminal.set_hidden" ? Promise.reject(new Error("")) : null);
    await toggleTerminalHidden("a", true);
    expect(useStore.getState().notice).toBe("Gizli oturum açılamadı");

    await toggleTerminalHidden("a", false);
    expect(useStore.getState().notice).toBe("Gizli oturum kapatılamadı");

    rpcOverride = (method) => (method === "terminal.set_hidden" ? Promise.reject(new Error("kayıt hatası")) : null);
    await toggleTerminalHidden("a", true);
    expect(useStore.getState().notice).toBe("kayıt hatası");
  });

  it("runCleanStart yeni terminal açılamayınca hatayı yutmaz ve bildirir", async () => {
    rpcOverride = (method) => (method === "terminal.open" ? Promise.reject(new Error("profil bulunamadı")) : null);
    await runCleanStart("a");
    expect(useStore.getState().notice).toBe("profil bulunamadı");
  });

  it("restoreLayout boş res.layout gelse bile açılan terminali düzende tutar ve bilgi notunu gösterir", async () => {
    const openedTerm = { ...mk("restored-1"), profile: "claude", title: "Claude · Şef" };
    useStore.setState({ terminals: [], settings: {}, terminalId: null, notice: "" });
    rpcOverride = (method) => (method === "restore.run"
      ? Promise.resolve({
        opened: [{ key: "old-1", terminal: openedTerm, note: "önceki konuşma kaydı bulunamadı; Claude yeni oturumla açılacak" }],
        failed: [],
        layout: { tabs: [] },
      })
      : null);
    const out = await restoreLayout();
    expect(out).toEqual({ opened: 1, failed: [] });
    const layout = useStore.getState().settings[LAYOUT_KEY] as { tabs: Array<{ panes: string[] }> };
    expect(layout.tabs.flatMap((t) => t.panes)).toContain("restored-1");
    expect(useStore.getState().notice).toContain("Claude · Şef (önceki konuşma kaydı bulunamadı; Claude yeni oturumla açılacak)");
  });
});
