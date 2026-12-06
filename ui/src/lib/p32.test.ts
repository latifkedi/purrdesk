// P32: terminalde arama (Türkçe katlama, sarma), gün aralığı, base64, Ctrl+F tuşu, kayıt durdu bildirimi.
import { describe, expect, it } from "vitest";
import { terminalKey } from "../terminal/keys";
import { gotoMatch, searchBuffer } from "../terminal/find";
import { applyEvent, emptyServerData, useStore } from "./store";
import {
  b64ToBytes, dayLabel, dayRange, findMatches, foldTr, recordingInRange, segmentInRange, segmentLabel, stepIndex, yesterday,
} from "./termlog";

describe("arama", () => {
  it("Türkçe i/İ/I/ı ve büyük-küçük harf duyarsız", () => {
    const lines = ["İstanbul'da hava", "ISPARTA ılık", "ıspanak", "hiçbiri"];
    expect(findMatches(lines, "istanbul")).toEqual([{ line: 0, col: 0, len: 8 }]);
    expect(findMatches(lines, "ısparta").map((m) => m.line)).toEqual([1]);
    expect(findMatches(lines, "ISPAN").map((m) => m.line)).toEqual([2]);
    expect(findMatches(lines, "yok")).toEqual([]);
    expect(foldTr("İIıi")).toBe("iiii");
  });

  it("aynı satırda birden çok eşleşme, sütun doğru, boş/boşluk sorgu eşleşmez, üst sınır", () => {
    expect(findMatches(["aa aa aa"], "aa")).toEqual([
      { line: 0, col: 0, len: 2 }, { line: 0, col: 3, len: 2 }, { line: 0, col: 6, len: 2 }]);
    expect(findMatches(["abc"], "")).toEqual([]);
    expect(findMatches(["abc"], "   ")).toEqual([]);
    expect(findMatches(Array(50).fill("x"), "x", 7)).toHaveLength(7);
    // regex özel karakterleri düz metindir
    expect(findMatches(["a.b*c", "axbbc"], "a.b*c")).toEqual([{ line: 0, col: 0, len: 5 }]);
  });

  it("stepIndex sarar ve boşta -1 verir", () => {
    expect(stepIndex(-1, 3, 1)).toBe(0);
    expect(stepIndex(-1, 3, -1)).toBe(2);
    expect(stepIndex(2, 3, 1)).toBe(0);
    expect(stepIndex(0, 3, -1)).toBe(2);
    expect(stepIndex(0, 0, 1)).toBe(-1);
  });

  it("xterm tamponunu satır satır arar ve eşleşmeyi seçer", () => {
    const rows = ["", "birinci ÇIKTI", "ikinci çıktı", ""];
    const term = { buffer: { active: { length: rows.length, getLine: (i: number) => ({ translateToString: () => rows[i] }) } } };
    const m = searchBuffer(term, "çıktı");
    expect(m).toHaveLength(2);
    const calls: unknown[] = [];
    gotoMatch({ select: (...a: unknown[]) => calls.push(a), scrollToLine: (n: number) => calls.push(n), rows: 10 }, m[1]);
    expect(calls).toEqual([[7, 2, 5], 0]);
  });
});

describe("gün aralığı", () => {
  it("dün: yerel gece yarısından ertesi güne; ay başı ve yıl başı", () => {
    const now = new Date(2026, 10, 17, 9, 30).getTime();
    const [a, b] = yesterday(now);
    expect(new Date(a).getDate()).toBe(16);
    expect(new Date(a).getHours()).toBe(0);
    expect(b).toBe(new Date(2026, 10, 17).getTime());
    const jan1 = new Date(2027, 0, 1, 0, 5).getTime();
    expect(dayLabel(yesterday(jan1))).toBe("31.12.2026");
    expect(dayRange(now, 0)[0]).toBe(b);
    // yaz saati geçişi günü 23/25 saatlik olabilir: aralık yine ardışık günlerin başlangıcı
    const [s, e] = dayRange(new Date(2026, 2, 30, 12).getTime(), 1);
    expect(new Date(s).getDate()).toBe(29);
    expect(new Date(e).getDate()).toBe(30);
  });

  it("kayıt ve parça gün aralığıyla kesişir (gece yarısını aşan dahil)", () => {
    const day: [number, number] = [1000, 2000];
    expect(recordingInRange({ started_ms: 500, last_ms: 1500 }, day)).toBe(true);
    expect(recordingInRange({ started_ms: 1500, last_ms: 2500 }, day)).toBe(true);
    expect(recordingInRange({ started_ms: 2000, last_ms: 3000 }, day)).toBe(false);
    expect(recordingInRange({ started_ms: 0, last_ms: 999 }, day)).toBe(false);
    expect(segmentInRange({ start_ms: 1990, end_ms: 2100 }, day)).toBe(true);
    expect(segmentInRange({ start_ms: 2000, end_ms: 2100 }, day)).toBe(false);
  });

  it("parça etiketi KB ve saat gösterir", () => {
    const t = new Date(2026, 10, 17, 14, 3, 10).getTime();
    expect(segmentLabel({ start_ms: t, end_ms: t + 59_000, disk_bytes: 120 * 1024 })).toBe("14:03:10–14:04:09 · 120 KB");
    expect(segmentLabel({ start_ms: t, end_ms: t, disk_bytes: 3 })).toContain("1 KB");
  });
});

describe("base64 ve tuş", () => {
  it("UTF-8 baytlarını bozmadan çözer", () => {
    const bytes = Array.from(b64ToBytes(btoa(String.fromCharCode(0xc3, 0xa7, 0x00, 0xff))));
    expect(bytes).toEqual([0xc3, 0xa7, 0, 0xff]);
    expect(new TextDecoder().decode(b64ToBytes("w6fEn8Sxw7bFn8O8"))).toBe("çğıöşü");
  });

  it("Ctrl+F bulma çubuğunu açar; Ctrl+Shift+F ve düz f terminale gider", () => {
    const k = (key: string, shiftKey = false, ctrlKey = true) => ({ key, ctrlKey, shiftKey, altKey: false, metaKey: false });
    expect(terminalKey(k("f"), false)).toBe("find");
    expect(terminalKey(k("F"), false)).toBe("find");
    expect(terminalKey(k("f", true), false)).toBe("term");
    expect(terminalKey(k("f", false, false), false)).toBe("term");
  });
});

describe("kayıt durdu bildirimi", () => {
  it("termlog.state failed bir kez uyarı yazar; ok uyarı yazmaz", () => {
    useStore.setState({ notice: "" });
    useStore.getState().pushEvent("termlog.state", { state: "ok", dropped: 0 });
    expect(useStore.getState().notice).toBe("");
    useStore.getState().pushEvent("termlog.state", { state: "failed", message: "disk dolu", dropped: 3 });
    expect(useStore.getState().notice).toContain("Terminal kaydı durdu");
    expect(useStore.getState().notice).toContain("disk dolu");
    expect(applyEvent(emptyServerData(), "termlog.state", { state: "failed", dropped: 0 })).toBeTruthy();
  });
});
