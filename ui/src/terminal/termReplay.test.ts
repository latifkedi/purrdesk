// @vitest-environment jsdom
// Yeniden oynatma (replay): tampondaki eski sorgular yanıtlanmaz, canlı sorgular yanıtlanır, kullanıcının yazdığı kaybolmaz.
// Gerçek xterm ayrıştırıcısı kullanılır; yalnız soket sahtedir.
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { TermHandlers } from "./termSocket";

interface FakeSocket { handlers: TermHandlers; writes: string[]; reattached: number; size: { cols: number; rows: number } }
const sockets: FakeSocket[] = [];

vi.mock("@xterm/addon-webgl", () => ({ WebglAddon: class { activate() {} dispose() {} } }));
vi.mock("../app/actions", () => ({ openBrowserUrl: vi.fn(async () => true) }));
vi.mock("./termSocket", () => ({
  TermSocket: class implements FakeSocket {
    writes: string[] = [];
    reattached = 0;
    connection = 1;
    constructor(_id: string, _getInfo: unknown, public handlers: TermHandlers, public size: { cols: number; rows: number }) { sockets.push(this); }
    start() {}
    dispose() {}
    reattach() { this.reattached++; }
    resize() {}
    write(text: string) { this.writes.push(text); return true; }
    type(text: string) { this.write(text); }
    writeBinary() {}
  },
}));

beforeAll(() => {
  window.matchMedia ??= ((query: string) => ({
    matches: false, media: query, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  })) as unknown as typeof window.matchMedia;
  // jsdom'da 2B tuval yok; xterm'in kaydırma cetveli (overviewRuler.width) yalnız dikdörtgen çizer.
  HTMLCanvasElement.prototype.getContext = (() => ({ clearRect() {}, fillRect() {} })) as never;
});

const { acquireTermInstance, disposeTermInstance, pruneTermPool, releaseTermInstance, restoreScrollAndRefresh, setTermVisible } = await import("./termPool");
const { clearUnsentInput, hasUnsentInput } = await import("./terminalInput");
const { useStore } = await import("../lib/store");
const enc = (s: string) => new TextEncoder().encode(s);
const RESET = "\x1bc";

/** xterm'in kendiliğinden yanıtladığı sorgular. */
const QUERIES: [string, string][] = [
  ["DA1", "\x1b[c"], ["DA2", "\x1b[>c"], ["DSR durum", "\x1b[5n"], ["CPR", "\x1b[6n"], ["DECXCPR", "\x1b[?6n"],
  ["DECRQM", "\x1b[?2026$p"], ["ANSI RQM", "\x1b[4$p"], ["DECRQSS", "\x1bP$qm\x1b\\"],
];
/** Rengi yalnız açılmış (temalı) terminal yanıtlar; replay'de ona da ulaşmamalı. */
const OSC_QUERIES = ["\x1b]4;1;?\x07", "\x1b]10;?\x07", "\x1b]11;?\x1b\\", "\x1b]12;?\x07"];

function open(id: string) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const inst = acquireTermInstance(id, host, false);
  const sock = sockets[sockets.length - 1];
  const settled = () => new Promise<void>((r) => setTimeout(() => inst.term.write("", r), 5));
  // jsdom'da harf yüksekliği 0 olduğu için xterm'in piksel tabanlı kaydırması işlemez; satır tabanlı çekirdeği kullanılır.
  // Gerçek kaydırma e2e'de (terminal.spec "okunan yer") denenir.
  const core = (inst.term as unknown as { _core: { _bufferService: { scrollLines(n: number): void } } })._core._bufferService;
  inst.term.scrollToLine = (y) => core.scrollLines(y - inst.term.buffer.active.viewportY);
  inst.term.scrollToBottom = () => inst.term.scrollToLine(inst.term.buffer.active.baseY);
  return { inst, sock, h: sock.handlers, settled };
}

beforeEach(() => {
  for (const id of ["t1", "t2"]) disposeTermInstance(id);
  sockets.length = 0;
  document.body.innerHTML = "";
});

describe("replay sırasında otomatik yanıt", () => {
  it.each(QUERIES)("%s: replay'de yanıtlanmaz, canlıda yanıtlanır", async (_ad, q) => {
    const { sock, h, settled } = open("t1");
    h.onData(enc(`${RESET}once${q}sonra`), true);
    await settled();
    expect(sock.writes).toEqual([]);
    h.onData(enc(q), false);
    await settled();
    expect(sock.writes).toHaveLength(1);
  });

  it("OSC renk sorguları replay'de yanıtlanmaz, canlıda yanıtlanır; replay'deki renk ayarı yine uygulanır", async () => {
    const { sock, h, settled, inst } = open("t1");
    const seen: string[] = [];
    inst.term.parser.registerOscHandler(11, (d) => { seen.push(d); return false; });
    h.onData(enc(RESET + OSC_QUERIES.join("") + "\x1b]11;rgb:11/22/33\x07"), true);
    await settled();
    expect(sock.writes).toEqual([]);
    expect(seen).toContain("rgb:11/22/33");
    h.onData(enc(OSC_QUERIES.join("")), false);
    await settled();
    expect(sock.writes.filter((w) => w.includes("rgb:"))).toHaveLength(4);
  });

  it("replay ile hemen ardından gelen canlı çıktı tek yazmada birleşmez: yalnız canlı sorgu yanıtlanır", async () => {
    const { sock, h, settled } = open("t1");
    h.onData(enc(`${RESET}\x1b[c`), true);
    h.onData(enc("\x1b[6n"), false);
    h.onData(enc("\x1b[c"), false);
    await settled();
    expect(sock.writes).toEqual(["\x1b[1;1R", "\x1b[?1;2c"]);
  });

  it("replay sürerken yazılan tuşlar kaybolmaz ve sırası bozulmaz", async () => {
    const { inst, sock, h, settled } = open("t1");
    h.onData(enc(`${RESET}${"x\x1b[c\x1b[6n".repeat(2000)}`), true);
    inst.term.input("a");
    inst.term.input("\x1b[A");
    inst.term.input("ş");
    await settled();
    expect(sock.writes).toEqual(["a", "\x1b[A", "ş"]);
  });

  it("yeniden bağlanma ve resync: her replay sessiz, aradaki canlı sorgu yanıtlı", async () => {
    const { sock, h, settled } = open("t1");
    h.onData(enc(`${RESET}\x1b[c`), true);
    h.onData(enc("\x1b[c"), false);
    await settled();
    expect(sock.writes).toHaveLength(1);
    h.onReset();
    h.onData(enc(`${RESET}\x1b[c\x1b[c`), true);
    await settled();
    expect(sock.writes).toHaveLength(1);
    h.onData(enc(`${RESET}\x1b[c`), true);
    h.onData(enc("\x1b[5n"), false);
    await settled();
    expect(sock.writes.slice(1)).toEqual(["\x1b[0n"]);
  });

  it("bir bölmenin replay'i öbür bölmenin canlı sorgusunu susturmaz", async () => {
    const a = open("t1");
    const b = open("t2");
    a.h.onData(enc(`${RESET}${"\x1b[c".repeat(500)}`), true);
    b.h.onData(enc("\x1b[c"), false);
    await a.settled();
    await b.settled();
    expect(a.sock.writes).toEqual([]);
    expect(b.sock.writes).toEqual(["\x1b[?1;2c"]);
  });

  it("odak bildirimi replay'de yazılmaz; kip açık kaldıysa güncel durum bir kez, kapandıysa hiç bildirilmez", async () => {
    const { sock, h, settled } = open("t1");
    h.onData(enc(`${RESET}\x1b[?1004h\x1b[?1004l\x1b[?1004h`), true);
    await settled();
    expect(sock.writes).toEqual(["\x1b[O"]);
    h.onData(enc(`${RESET}\x1b[?1004h\x1b[?1004l`), true);
    await settled();
    expect(sock.writes).toEqual(["\x1b[O"]);
  });
});

describe("daralma", () => {
  it("imlecin bulunduğu sarılmış satır da yeniden sarılır: ConPTY boyut değişince yeniden çizmez", async () => {
    const { inst, h, settled } = open("t1");
    inst.term.resize(60, 10);
    const prompt = `PS C:\\${"abcdefghij".repeat(5)}> `;
    h.onData(enc(prompt), false);
    await settled();
    inst.term.resize(30, 10);
    const b = inst.term.buffer.active;
    const text = Array.from({ length: b.length }, (_, i) => b.getLine(i)?.translateToString(true) ?? "").join("");
    expect(text.trimEnd()).toBe(prompt.trimEnd());
  });
});

describe("okunan yer", () => {
  const satirlar = (from: number, to: number) => Array.from({ length: to - from }, (_, i) => `satır ${from + i}`).join("\r\n");
  const ilk = (inst: ReturnType<typeof open>["inst"]) => {
    const b = inst.term.buffer.active;
    return b.getLine(b.viewportY)?.translateToString(true);
  };

  it("sayfadan çıkıp dönünce yukarı kaydırılmış terminal aynı satırda açılır; arada çıkan satırlar onu kaydırmaz", async () => {
    const a = open("t1");
    a.h.onData(enc(RESET + satirlar(0, 200)), true);
    await a.settled();
    a.inst.term.scrollToLine(50);
    expect(ilk(a.inst)).toBe("satır 50");
    releaseTermInstance("t1", a.inst.stageEl.parentElement);
    pruneTermPool(new Set());

    const b = open("t1");
    expect(b.inst).not.toBe(a.inst);
    // Tamponun başı da kırpılmış olabilir: satır numarası değil metin bulunur.
    b.h.onData(enc(RESET + satirlar(20, 230)), true);
    await b.settled();
    expect(ilk(b.inst)).toBe("satır 50");
  });

  it("yeniden bağlanma ve resync okunan yeri korur; dipteki terminal dipte kalır", async () => {
    const { inst, h, settled } = open("t1");
    h.onData(enc(RESET + satirlar(0, 100)), true);
    await settled();
    inst.term.scrollToLine(10);
    h.onData(enc(RESET + satirlar(0, 120)), true);
    await settled();
    expect(ilk(inst)).toBe("satır 10");
    h.onReset();
    h.onData(enc(RESET + satirlar(0, 130)), true);
    await settled();
    expect(ilk(inst)).toBe("satır 10");
    inst.term.scrollToBottom();
    h.onData(enc(RESET + satirlar(0, 140)), true);
    await settled();
    expect(inst.term.buffer.active.viewportY).toBe(inst.term.buffer.active.baseY);
  });

  it("gizliyken tamponun başı kırpılsa da görünüm okunan satırda kalır", async () => {
    const { inst, h, settled } = open("t1");
    setTermVisible("t1", true);
    inst.term.options.scrollback = 100;
    h.onData(enc(RESET + satirlar(0, 200)), true);
    await settled();
    inst.term.scrollToLine(60);
    const okunan = ilk(inst);
    setTermVisible("t1", false);
    h.onData(enc("\r\n" + satirlar(200, 230)), false);
    await settled();
    setTermVisible("t1", true);
    restoreScrollAndRefresh(inst);
    expect(ilk(inst)).toBe(okunan);
  });
});

describe("xterm'in kendi yanıtı kullanıcı yazısı sayılmaz", () => {
  it.each(QUERIES)("%s yanıtı gönderilmemiş girdi bırakmaz", async (_ad, sorgu) => {
    const { sock, h, settled } = open("t1");
    clearUnsentInput("t1");
    h.onData(enc(sorgu), false);
    await settled();
    expect(sock.writes.length).toBeGreaterThan(0);
    expect(hasUnsentInput("t1")).toBe(false);
  });
});

describe("arka plandaki sekmenin boyutu", () => {
  it("sayfaya dönünce gizli sekme son boyutuyla bağlanır; bilinmiyorsa daemon'un açılış boyutuyla", () => {
    useStore.setState({ terminals: [{
      id: "t1", launch_id: "l", project_id: null, profile: "claude", title: "t1", cwd: "C:/x", status: "running", started_at: 0, last_activity_at: 0,
    }] });
    const { inst, sock } = open("t1");
    expect(sock.size).toEqual({ cols: 120, rows: 30 });
    inst.term.resize(173, 41);
    releaseTermInstance("t1", inst.stageEl.parentElement);
    pruneTermPool(new Set());
    expect(open("t1").sock.size).toEqual({ cols: 173, rows: 41 });
    useStore.setState({ terminals: [] });
  });
});
