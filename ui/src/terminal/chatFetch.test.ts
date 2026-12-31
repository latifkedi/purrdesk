// Sohbet görünümü: sayfa boşluğu, paralel araç çıktısı, kesilen tur ve terminale yazma.
import { describe, expect, it } from "vitest";
import type { SohbetMessage } from "../lib/protocol.gen";
import { fetchNew, fetchOlder, stateAfterInterrupt, toChatItems } from "./chatView";
import { TermSocket } from "./termSocket";

const msg = (over: Partial<SohbetMessage>): SohbetMessage => ({ idx: 0, role: "assistant", kind: "text", text: "x", ...over });
/** Sahte arşiv: `cap` tek yanıtın 4 MB bütçesiyle kısalmasını taklit eder. */
const archive = (n: number, cap = Infinity) => {
  const all = Array.from({ length: n }, (_, idx) => msg({ idx }));
  return async (offset: number, limit: number) => ({ messages: all.slice(offset, offset + Math.min(limit, cap)), total: n });
};
const idx = (l: SohbetMessage[]) => l.map((m) => m.idx);

describe("sohbet dökümü sayfaları", () => {
  it("iki yoklama arasında 200'den çok mesaj gelirse hiçbiri atlanmaz", async () => {
    const d = await fetchNew(archive(700), 250);
    expect(d.first).toBeNull();
    expect(d.next).toBe(700);
    expect(idx(d.messages)).toEqual(Array.from({ length: 450 }, (_, i) => 250 + i));
  });
  it("yanıt bütçeden kısa gelirse ilk açılış ve eski sayfa boşluk bırakmaz", async () => {
    const d = await fetchNew(archive(500, 30), 0);
    expect([d.first, d.next, d.messages.length]).toEqual([300, 500, 200]);
    expect((await fetchOlder(archive(500, 30), 100, 300)).length).toBe(200);
  });
  it("arşiv baştan yazılıp kısaldıysa son sayfadan yeniden kurulur", async () => {
    const d = await fetchNew(archive(40), 90);
    expect([d.first, d.next, d.messages.length]).toEqual([0, 40, 40]);
  });
  it("yeni mesaj yoksa boş döner", async () => {
    expect(await fetchNew(archive(10), 10)).toEqual({ messages: [], first: null, next: 10 });
    expect(await fetchNew(archive(0), 0)).toEqual({ messages: [], first: 0, next: 0 });
  });
});

describe("sohbet görünümü durumu", () => {
  it("sonuç, arşivin yazdığı çağrıya gider: sıra başka olsa da, araya mesaj girse de", () => {
    const call = (idx: number, command: string) => msg({ idx, kind: "tool_call", tool_name: "Bash", tool_input_json: JSON.stringify({ command }) });
    const done = (idx: number, of: number | null, out: string) => msg({ idx, role: "tool", kind: "tool_result", tool_output_text: out, tool_input_json: of === null ? null : `{"call": ${of}}` });
    const items = toChatItems([call(0, "yavaş"), call(1, "hızlı"), done(2, 1, "Exit code 1\nhızlı"), msg({ idx: 3, role: "assistant", text: "Bu arada" }), done(4, 0, "yavaş")]);
    expect(items[0]).toMatchObject({ calls: [{ summary: "yavaş", output: "yavaş" }, { summary: "hızlı", output: "Exit code 1\nhızlı" }] });
    // Çağrısı yüklenmemiş sayfada kalan sonuç başka çağrıya yazılmaz; önceki turun açık çağrısı da sonrakinin sonucunu almaz.
    const own = toChatItems([msg({ idx: 0, role: "user", text: "<bash-input>ls</bash-input>" }), msg({ idx: 1, role: "user", text: "<bash-stdout>\u001b[1ma.txt\u001b[0m\nb.txt</bash-stdout><bash-stderr></bash-stderr>" }),
      msg({ idx: 2, role: "user", text: "<local-command-stdout>Unknown command: /yok</local-command-stdout>" })]);
    expect(own).toMatchObject([{ kind: "user", text: "! ls" }, { kind: "assistant", text: "```\na.txt\nb.txt\n```" }, { kind: "assistant", text: "Unknown command: /yok" }]);
    expect(toChatItems([call(10, "a"), done(11, 3, "eski")])[0]).toMatchObject({ calls: [{ summary: "a" }] });
    expect((toChatItems([call(10, "a"), done(11, 3, "eski")])[0] as { calls: { output?: string }[] }).calls[0].output).toBeUndefined();
    const two = toChatItems([call(0, "kesilen"), msg({ idx: 1, role: "user", text: "başka" }), call(2, "b"), done(3, null, "b")]);
    expect(two[2]).toMatchObject({ calls: [{ summary: "b", output: "b" }] });
  });

  it("paralel araç çağrılarında çıktılar kendi çağrısına gider", () => {
    const items = toChatItems([
      msg({ idx: 0, kind: "tool_call", tool_name: "Read" }), msg({ idx: 1, kind: "tool_call", tool_name: "Grep" }),
      msg({ idx: 2, kind: "tool_result", tool_output_text: "dosya" }), msg({ idx: 3, kind: "tool_result", tool_output_text: "eşleşme" }),
    ]);
    const g = items[0];
    expect(g.kind === "tools" && g.calls.map((c) => [c.name, c.output])).toEqual([["Read", "dosya"], ["Grep", "eşleşme"]]);
  });
  it("kullanıcı turu kesince 'çalışıyor' takılı kalmaz", () => {
    const cut = toChatItems([msg({ idx: 0, role: "user", text: "[Request interrupted by user]" })]);
    expect(stateAfterInterrupt("busy", cut)).toBe("ready");
    expect(stateAfterInterrupt("permission", cut)).toBe("permission");
    expect(stateAfterInterrupt("busy", toChatItems([msg({ idx: 0 })]))).toBe("busy");
  });
  it("soket bağlı değilken yazma false döner (taslak silinmez)", () => {
    const none = () => undefined;
    const s = new TermSocket("t", async () => null, { onData: none, onReset: none, onState: none, onExit: none, onInputTrouble: none }, { cols: 80, rows: 24 });
    expect(s.write("merhaba")).toBe(false);
    s.dispose();
  });
});
