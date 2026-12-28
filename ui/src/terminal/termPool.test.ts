// @vitest-environment jsdom
// Terminal havuzu: terminal store'dan silinince soket/örnek bırakılır ve sohbet verisi temizlenir.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Agent } from "../lib/protocol.gen";
import type { Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { openChatPanes, readDraft, rememberPrompt, saveDraft } from "./chatView";

interface FakeSocket {
  id: string;
  writes: string[];
  writeResult: boolean;
  disposed: boolean;
  connection: number;
  handlers: { onState?: (s: string, d?: string) => void };
}

const sockets: FakeSocket[] = [];
let typed: (d: string) => void = () => undefined;
let screen: string[] = [];

let pressKey: (e: KeyboardEvent) => boolean = () => true;
vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    cols = 80;
    rows = 24;
    options: Record<string, unknown> = {};
    unicode = { activeVersion: "" };
    modes = { sendFocusMode: false };
    parser = { registerCsiHandler() {}, registerDcsHandler() {}, registerOscHandler() {} };
    buffer = { active: { viewportY: 0, baseY: 0, getLine: (y: number) => ({ translateToString: () => screen[y] ?? "" }) } };
    loadAddon() {}
    open() {}
    refresh() {}
    dispose() {}
    onData(fn: (d: string) => void) { typed = fn; }
    onBinary() {}
    onResize() {}
    attachCustomKeyEventHandler(fn: (e: KeyboardEvent) => boolean) { pressKey = fn; }
    hasSelection() { return false; }
    reset() {}
    write(_d: string, cb?: () => void) { cb?.(); }
    scrollToBottom() {}
    scrollToLine() {}
  },
}));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class { proposeDimensions() { return null; } fit() {} } }));
vi.mock("@xterm/addon-unicode11", () => ({ Unicode11Addon: class {} }));
vi.mock("@xterm/addon-web-links", () => ({ WebLinksAddon: class {} }));
vi.mock("@xterm/addon-webgl", () => ({ WebglAddon: class { dispose() {} } }));
vi.mock("../app/actions", () => ({ openBrowserUrl: vi.fn(async () => true) }));
vi.mock("./termSocket", () => ({
  TermSocket: class implements FakeSocket {
    writes: string[] = [];
    writeResult = true;
    disposed = false;
    connection = 1;
    constructor(public id: string, _getInfo: unknown, public handlers: FakeSocket["handlers"]) {
      sockets.push(this);
    }
    start() {}
    dispose() { this.disposed = true; }
    reattach() {}
    resize() {}
    write(text: string) { this.writes.push(text); return this.writeResult; }
    type(text: string) { this.write(text); }
    writeBinary() {}
  },
}));

const {
  acquireTermInstance, disposeTermInstance, ENTER_DELAY_MS, interruptTerminal, pinTermInstance, pruneTermPool, releaseTermInstance,
  answerChoice, hasOnlyImage, pasteImageToTerminal, pollChoice, screenChoice, sendPromptAnywhere, sendPromptToTerminal,
} = await import("./termPool");

const term = (id: string): Terminal => ({
  id, launch_id: "l", project_id: null, profile: "pwsh", title: id, cwd: "C:/x",
  status: "running", started_at: 0, last_activity_at: 0,
});

beforeEach(() => {
  sockets.length = 0;
  screen = [];
  useStore.setState({ terminals: [] });
  document.body.innerHTML = "";
});

describe("termPool temizliği", () => {
  it("park edilmiş örnek budanınca eski soket kapatılır, yeniden alınca yeni soket açılır", () => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    acquireTermInstance("t1", host, false);
    expect(sockets).toHaveLength(1);
    releaseTermInstance("t1", host);
    pruneTermPool(new Set());
    expect(sockets[0].disposed).toBe(true);
    acquireTermInstance("t1", host, false);
    expect(sockets).toHaveLength(2);
    expect(sockets[1].disposed).toBe(false);
    disposeTermInstance("t1");
  });

  it("terminal store'dan silinince örnek bırakılır ve taslak/istem/sohbet bölmesi temizlenir", () => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    useStore.setState({ terminals: [term("t9")] });
    acquireTermInstance("t9", host, false);
    saveDraft("t9", "yarım istem");
    rememberPrompt("t9", "gönderilen istem");
    openChatPanes.add("t9");

    useStore.setState({ terminals: [] });

    expect(sockets[0].disposed).toBe(true);
    expect(readDraft("t9")).toBe("");
    expect(openChatPanes.has("t9")).toBe(false);
  });

  const hazirla = (id: string) => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    acquireTermInstance(id, host, false).state = "online";
    return host;
  };

  it("ekranda olmayan terminale görünmeden bağlanıp gönderir; iş bitince budanabilir", async () => {
    vi.useFakeTimers();
    await expect(sendPromptAnywhere("t7", "istem")).resolves.toBe("failed"); // böyle bir terminal yok
    useStore.setState({ terminals: [term("t7")] });
    const sent = sendPromptAnywhere("t7", "istem");
    expect(sockets).toHaveLength(1);
    pruneTermPool(new Set()); // görünüm değişince arada kopmaz
    expect(sockets[0].disposed).toBe(false);
    sockets[0].handlers.onState!("online");
    await vi.runAllTimersAsync();
    await expect(sent).resolves.toBe("sent");
    expect(sockets[0].writes).toEqual(["istem", "\r"]);
    pruneTermPool(new Set());
    expect(sockets[0].disposed).toBe(true);
    const late = sendPromptAnywhere("t7", "bağlanamıyor");
    await vi.runAllTimersAsync();
    await expect(late).resolves.toBe("failed");
    vi.useRealTimers();
  });

  it("sohbet istemi: Enter gövdeden ayrı ve gecikmeli yazılır; arada ikinci gönderim ve yazma giremez", async () => {
    vi.useFakeTimers();
    hazirla("t2");
    const uzun = "a".repeat(3000);
    const ilk = sendPromptToTerminal("t2", uzun);
    expect(sockets[0].writes).toEqual([uzun]);
    await expect(sendPromptToTerminal("t2", "ikinci")).resolves.toBe("failed");
    typed("d");
    interruptTerminal("t2");
    expect(sockets[0].writes).toEqual([uzun]);
    await vi.advanceTimersByTimeAsync(ENTER_DELAY_MS);
    await expect(ilk).resolves.toBe("sent");
    expect(sockets[0].writes).toEqual([uzun, "\r", "d", "\x1b"]);
    void sendPromptToTerminal("t2", "satır 1\nsatır 2");
    expect(sockets[0].writes.at(-1)).toBe("\x1b[200~satır 1\nsatır 2\x1b[201~");
    await vi.advanceTimersByTimeAsync(ENTER_DELAY_MS);
    disposeTermInstance("t2");
    vi.useRealTimers();
  });

  it("gövde yazılamazsa failed; Enter yazılamaz, soket yenilenir ya da terminal kapanırsa no-enter", async () => {
    vi.useFakeTimers();
    hazirla("t3");
    sockets[0].writeResult = false;
    await expect(sendPromptToTerminal("t3", "kopuk")).resolves.toBe("failed");
    for (const boz of [() => { sockets[0].writeResult = false; }, () => { sockets[0].connection++; }, () => disposeTermInstance("t3")]) {
      sockets[0].writeResult = true;
      sockets[0].writes.length = 0;
      const sonuc = sendPromptToTerminal("t3", "istem");
      boz();
      await vi.advanceTimersByTimeAsync(ENTER_DELAY_MS);
      await expect(sonuc).resolves.toBe("no-enter");
      expect(sockets[0].writes.filter((w) => w === "\r").length).toBeLessThanOrEqual(boz.toString().includes("writeResult") ? 1 : 0);
    }
    vi.useRealTimers();
  });

  it("Enter'ı gitmeyen istem ekranda duruyorsa yeniden gönderimde yalnız Enter yazılır, başka istem üstüne eklenmez", async () => {
    vi.useFakeTimers();
    hazirla("t5");
    const s = sockets[0];
    const gonder = async (metin: string) => {
      const sonuc = sendPromptToTerminal("t5", metin);
      await vi.advanceTimersByTimeAsync(ENTER_DELAY_MS);
      return sonuc;
    };
    const kopar = async () => {
      const sonuc = sendPromptToTerminal("t5", "testleri çalıştır");
      s.connection++;
      await vi.advanceTimersByTimeAsync(ENTER_DELAY_MS);
      await expect(sonuc).resolves.toBe("no-enter");
    };
    await kopar();
    screen = ["│ > testleri çalış │", "│ tır              │"];
    await expect(gonder("başka istem")).resolves.toBe("blocked");
    await expect(gonder("testleri çalıştır")).resolves.toBe("sent");
    expect(s.writes).toEqual(["testleri çalıştır", "\r"]);

    // Metin ekranda yoksa (gövde hiç ulaşmadı ya da silindi) istem baştan yazılır.
    screen = [];
    await kopar();
    s.writes.length = 0;
    await expect(gonder("testleri çalıştır")).resolves.toBe("sent");
    expect(s.writes).toEqual(["testleri çalıştır", "\r"]);

    // Kullanıcı Enter'a kendisi bastıysa kalan metin sayılmaz.
    await kopar();
    screen = ["> testleri çalıştır"];
    typed("\r");
    s.writes.length = 0;
    await expect(gonder("başka istem")).resolves.toBe("sent");
    expect(s.writes).toEqual(["başka istem", "\r"]);

    // Esc ile silindi ama aynı metin eski bir mesajda duruyor: yalnız Enter yazmak istemi kaybederdi.
    screen = ["● testleri çalıştır", "> "];
    await kopar();
    screen = ["● testleri çalıştır", "> testleri çalıştır"];
    await expect(gonder("başka istem")).resolves.toBe("blocked");
    s.writes.length = 0;
    interruptTerminal("t5");
    screen = ["● testleri çalıştır", "> "];
    await expect(gonder("testleri çalıştır")).resolves.toBe("sent");
    expect(s.writes).toEqual(["\x1b", "testleri çalıştır", "\r"]);

    // Esc'e rağmen metin hâlâ duruyorsa ikinci kez yazılmaz.
    await kopar();
    screen = ["● testleri çalıştır", "> testleri çalıştır"];
    typed("\x1b");
    s.writes.length = 0;
    await expect(gonder("testleri çalıştır")).resolves.toBe("sent");
    expect(s.writes).toEqual(["\r"]);
    disposeTermInstance("t5");
    vi.useRealTimers();
  });

  it("kuyruğu olan ya da gönderimi süren terminal budanmaz", async () => {
    vi.useFakeTimers();
    const host = hazirla("t4");
    releaseTermInstance("t4", host);
    pinTermInstance("t4", true);
    pruneTermPool(new Set());
    expect(sockets[0].disposed).toBe(false);
    pinTermInstance("t4", false);
    const sonuc = sendPromptToTerminal("t4", "istem");
    pruneTermPool(new Set());
    expect(sockets[0].disposed).toBe(false);
    await vi.advanceTimersByTimeAsync(ENTER_DELAY_MS);
    await expect(sonuc).resolves.toBe("sent");
    pruneTermPool(new Set());
    expect(sockets[0].disposed).toBe(true);
    vi.useRealTimers();
  });

  it("panodaki görsel yalnız Claude terminaline Alt+V olarak gider; metin olağan yapışır", () => {
    const pano = (types: string[], items: { kind: string; type: string }[]) => ({ types, items }) as unknown as DataTransfer;
    const gorsel = pano(["Files"], [{ kind: "file", type: "image/png" }]);
    expect(hasOnlyImage(gorsel)).toBe(true);
    expect(hasOnlyImage(pano(["text/plain", "Files"], [{ kind: "file", type: "image/png" }]))).toBe(false);
    expect(hasOnlyImage(pano(["Files"], [{ kind: "file", type: "application/pdf" }]))).toBe(false);
    expect(hasOnlyImage(null)).toBe(false);
    const paste = (host: HTMLElement, data: DataTransfer) => {
      const e = new Event("paste", { bubbles: true, cancelable: true });
      Object.defineProperty(e, "clipboardData", { value: data });
      host.querySelector(".xterm-stage")!.dispatchEvent(e);
      return e.defaultPrevented;
    };
    useStore.setState({ terminals: [{ ...term("t6"), profile: "claude-surdur" }, term("t7")] });
    const claude = hazirla("t6"), kabuk = hazirla("t7");
    expect(paste(claude, gorsel)).toBe(true);
    expect(sockets[0].writes).toEqual(["\x1bv"]);
    expect(paste(claude, pano(["text/plain"], []))).toBe(false);
    expect(paste(kabuk, gorsel)).toBe(false);
    expect(pasteImageToTerminal("t6")).toBe(true);
    expect(pasteImageToTerminal("t7")).toBe(false);
    expect(sockets[1].writes).toEqual([]);
    disposeTermInstance("t6");
    disposeTermInstance("t7");
  });

  it("Shift+Enter ajan terminalinde yeni satırdır; kabukta ve ajan çıkınca olağan Enter kalır", () => {
    const key = (init: KeyboardEventInit, type = "keydown") => pressKey(new KeyboardEvent(type, { key: "Enter", cancelable: true, ...init }));
    useStore.setState({ terminals: [{ ...term("t8"), profile: "claude" }, term("t9")], agents: [] });
    hazirla("t8");
    expect(key({ shiftKey: true })).toBe(false);
    expect(key({ shiftKey: true }, "keyup")).toBe(false);
    expect(sockets[0].writes).toEqual(["\x1b\r"]);
    expect(key({})).toBe(true);
    useStore.setState({ agents: [{ session_id: "s", provider: "claude", terminal_id: "t8", state: "ended", updated_at: 1 } as Agent] });
    expect(key({ shiftKey: true })).toBe(true);
    hazirla("t9");
    expect(key({ shiftKey: true })).toBe(true);
    useStore.setState({ agents: [{ session_id: "s", provider: "codex", terminal_id: "t9", state: "your_turn", updated_at: 1 } as Agent] });
    expect(key({ shiftKey: true })).toBe(false);
    expect(sockets[1].writes).toEqual(["\x1b\r"]);
    disposeTermInstance("t8");
    disposeTermInstance("t9");
  });
});

describe("izin yanıtı (answerChoice)", () => {
  const box = (cmd: string, mark: number, second = "Yes, and don't ask again") => [
    "─".repeat(40), " Bash command", `   ${cmd}`, " Do you want to proceed?",
    ...["Yes", second, "No, and tell Claude what to do differently (esc)"].map((o, i) => ` ${i === mark ? "❯" : " "} ${i + 1}. ${o}`), "", " Esc to cancel",
  ];
  const setup = (react: (key: string) => void) => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    useStore.setState({ terminals: [term("p1")], agents: [{ session_id: "s", provider: "claude", state: "permission", terminal_id: "p1", updated_at: 1 } as never] });
    acquireTermInstance("p1", host, true);
    const sock = sockets[sockets.length - 1];
    sock.handlers.onState!("online");
    const live = sock as unknown as { write(t: string): boolean };
    const write = live.write.bind(sock);
    live.write = (t: string) => { const ok = write(t); react(t); return ok; };
    return sock;
  };
  afterEach(() => disposeTermInstance("p1"));

  it("oklarla gidip işareti gördükten sonra Enter yazar", async () => {
    let at = 0;
    screen = box("git push", at);
    const sock = setup((k) => { if (k.endsWith("B")) screen = box("git push", ++at); });
    const c = screenChoice("p1")!;
    expect(c.options).toHaveLength(3);
    expect(await answerChoice("p1", c.key, 2)).toBe("sent");
    expect(sock.writes).toEqual(["\x1b[B", "\x1b[B", "\r"]);
  });

  it("arada başka komut sorulursa Enter yazılmaz", async () => {
    screen = box("npm test", 0);
    const sock = setup((k) => { if (k.endsWith("B")) screen = box("rm -rf .", 1); });
    expect(await answerChoice("p1", screenChoice("p1")!.key, 1)).toBe("changed");
    expect(sock.writes).toEqual(["\x1b[B"]);
    // Kart eski soruyu gösterirken basılan düğme de aynı biçimde durur.
    expect(await answerChoice("p1", "eski", 0)).toBe("changed");
    expect(sock.writes).toHaveLength(1);
  });

  it("işaret kımıldamazsa ya da izin durumu bittiyse onay gitmez", async () => {
    screen = box("npm test", 0);
    const sock = setup(() => undefined);
    const key = screenChoice("p1")!.key;
    expect(await answerChoice("p1", key, 1)).toBe("failed");
    useStore.setState({ agents: [{ session_id: "s", provider: "claude", state: "running", terminal_id: "p1", updated_at: 2 } as never] });
    expect(await answerChoice("p1", key, 0)).toBe("changed");
    expect(sock.writes).not.toContain("\r");
  });

  it("yanıt işlenirken aynı soruya ikinci Enter gitmez; sıradaki soru ayrıca sorulur", async () => {
    screen = box("npm test", 0);
    const sock = setup(() => undefined); // ajan yavaş: Enter'dan sonra ekran bir süre aynı kalır
    const key = screenChoice("p1")!.key;
    const [a, b] = await Promise.all([answerChoice("p1", key, 0), answerChoice("p1", key, 0)]); // çift tıklama
    expect([a, b]).toEqual(["sent", "failed"]);
    expect(pollChoice("p1")).toMatchObject({ locked: true });
    expect(await answerChoice("p1", key, 0)).toBe("failed");
    expect(sock.writes).toEqual(["\r"]);
    screen = [];                                  // yarım çizim: tek boş okuma kilidi açmaz
    pollChoice("p1");
    screen = box("npm test", 0);
    expect(pollChoice("p1").locked).toBe(true);
    screen = box("rm -rf build", 0);              // sıradaki soru
    expect(pollChoice("p1").locked).toBe(false);
    expect(await answerChoice("p1", key, 0)).toBe("changed");
    expect(sock.writes).toEqual(["\r"]);
  });

  it("çizim sürerken onay yazılmaz: Enter'dan hemen önce ekran değişirse durur", async () => {
    screen = box("npm test", 0);
    const sock = setup(() => undefined);
    const key = screenChoice("p1")!.key;
    const going = answerChoice("p1", key, 0);
    setTimeout(() => { screen = box("npm test", 0).slice(0, 5); }, 40);
    expect(await going).toBe("changed");
    expect(sock.writes).toEqual([]);
  });
});
