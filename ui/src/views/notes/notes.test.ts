// P21 Notlar: bağlantı ayrıştırma, güvenli işleme (XSS), filtre/sıra, taslak denetimi, depo olayları, yönlendirme.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { draftError, MAX_NOTE_BYTES, splitLinks, upsertNote, visibleNotes } from "../../lib/notes";
import type { Note, Snapshot } from "../../lib/protocol.gen";
import { hashToRoute, readUiState, routeToHash } from "../../lib/route";
import { applyEvent, applySnapshot, emptyServerData } from "../../lib/store";
import { NoteText } from "./Notes";

const note = (id: number, over: Partial<Note> = {}): Note => ({
  id, text: `not ${id}`, kind: "metin", status: "acik", source: "masa", project: null, agent_note: null,
  created_at: 1000 + id, updated_at: 1000 + id, ...over,
});
const html = (text: string) => renderToStaticMarkup(createElement(NoteText, { text, onOpen: () => undefined }));

describe("splitLinks", () => {
  it("yalnız http(s) adreslerini ayırır, sondaki noktalama linke girmez", () => {
    expect(splitLinks("bak: https://ornek.com/a?b=1). sonra")).toEqual([
      { kind: "text", value: "bak: " },
      { kind: "link", value: "https://ornek.com/a?b=1", href: "https://ornek.com/a?b=1" },
      { kind: "text", value: "). sonra" },
    ]);
    expect(splitLinks("javascript:alert(1) file:///C:/x data:text/html,<b>x</b>")).toEqual([
      { kind: "text", value: "javascript:alert(1) file:///C:/x data:text/html,<b>x</b>" },
    ]);
    expect(splitLinks("HTTP://A.COM ve http://b.com")).toHaveLength(3);
  });

  it("kimlik bilgili ya da bozuk adres link görünür ama tıklanamaz", () => {
    const [part] = splitLinks("http://kul:sifre@example.com/x");
    expect(part).toEqual({ kind: "link", value: "http://kul:sifre@example.com/x", href: null });
  });
});

describe("NoteText (bileşen)", () => {
  it("metin HTML olarak işlenmez; link düğmedir, href ve window.open yok", () => {
    const out = html('<script>alert("x")</script><img src=x onerror=alert(1)> https://ornek.com/ok');
    expect(out).not.toContain("<script");
    expect(out).not.toContain("<img");
    expect(out).toContain("&lt;script&gt;");
    expect(out).toContain('<button type="button" class="note-link"');
    expect(out).not.toMatch(/href=/);
    expect(out.match(/<button/g)).toHaveLength(1);
  });

  it("javascript: / data: / kimlik bilgili adres tıklanamaz", () => {
    const out = html("javascript:alert(1) data:text/html,x http://a:b@example.com");
    expect(out).not.toContain("<button");
    expect(out).toContain('class="note-link-off"');
  });

  it("Türkçe, emoji ve satır sonları korunur", () => {
    const out = html("Çağrı ığüşöç İ 🧥👍🏽\nikinci satır");
    expect(out).toContain("Çağrı ığüşöç İ 🧥👍🏽\nikinci satır");
  });
});

describe("visibleNotes", () => {
  const list = [note(1, { status: "bitti" }), note(3), note(2, { status: "isleniyor" }), note(4, { status: "arsiv" })];
  it("Açık = açık + işleniyor, en yeni üstte; Tümü hepsi", () => {
    expect(visibleNotes(list, "acik").map((n) => n.id)).toEqual([3, 2]);
    expect(visibleNotes(list, "tumu").map((n) => n.id)).toEqual([4, 3, 2, 1]);
  });
  it("geri alma bekleyen (gizli) notlar görünmez, aynı zamanda id ile sıralanır", () => {
    const same = [note(5, { created_at: 9 }), note(6, { created_at: 9 })];
    expect(visibleNotes(same, "tumu").map((n) => n.id)).toEqual([6, 5]);
    expect(visibleNotes(list, "tumu", new Set([3, 4])).map((n) => n.id)).toEqual([2, 1]);
  });
});

describe("draftError", () => {
  it("boş, yalnız boşluk ve 16 KiB üstü (bayt) reddedilir; medya varsa boş metin geçer", () => {
    expect(draftError("")).toBeTruthy();
    expect(draftError(" \r\n\t ")).toBeTruthy();
    expect(draftError("", 1)).toBeNull();
    expect(draftError("a".repeat(MAX_NOTE_BYTES))).toBeNull();
    expect(draftError("a".repeat(MAX_NOTE_BYTES + 1))).toMatch(/uzun/);
    expect(draftError("ğ".repeat(MAX_NOTE_BYTES / 2 + 1))).toMatch(/uzun/);
    expect(draftError("  " + "a".repeat(MAX_NOTE_BYTES) + "  \r\n")).toBeNull(); // kırpılan boşluk sayılmaz
  });
});

describe("depo", () => {
  it("note.changed ekler (üste) ya da günceller; note.deleted kaldırır", () => {
    let s = { ...emptyServerData(), notes: [note(1)] };
    s = applyEvent(s, "note.changed", note(2));
    expect(s.notes.map((n) => n.id)).toEqual([2, 1]);
    s = applyEvent(s, "note.changed", note(1, { status: "bitti" }));
    expect(s.notes.find((n) => n.id === 1)?.status).toBe("bitti");
    s = applyEvent(s, "note.deleted", { id: 2 });
    expect(s.notes.map((n) => n.id)).toEqual([1]);
    expect(applyEvent(s, "note.deleted", { id: 99 }).notes).toHaveLength(1); // olmayan kimlik zararsız
    expect(upsertNote(s.notes, note(1, { text: "yeni" }))[0].text).toBe("yeni");
  });

  it("snapshot notları yazar; eski daemon notes göndermezse liste boşalır", () => {
    const snap = { projects: [], terminals: [], agents: [], tasks: [], attention: [], settings: {} } as unknown as Snapshot;
    const s = { ...emptyServerData(), notes: [note(1)] };
    expect(applySnapshot(s, { ...snap, notes: [note(7)] }).notes.map((n) => n.id)).toEqual([7]);
    expect(applySnapshot(s, snap).notes).toEqual([]);
  });
});

describe("yönlendirme", () => {
  it("#/notlar ↔ notes; kayıtlı arayüz durumu notes'u kabul eder", () => {
    expect(routeToHash({ view: "notes" })).toBe("#/notlar");
    expect(hashToRoute("#/notlar")).toEqual({ view: "notes" });
    expect(readUiState({ ui_state: { view: "notes" } }, [])?.view).toBe("notes");
  });
});
