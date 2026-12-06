import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { WorkerText } from "../components/ui";
import { workerParts } from "./projects";

const NOW = new Date(2026, 10, 17, 16, 0).getTime();

describe("şef şeridi satır ayrıştırma", () => {
  it("bugünün satırında yalnız saat gösterir", () => {
    expect(workerParts("2026-11-17 09:30 · şef · Masa (Faz 2)", NOW)).toEqual({ time: "09:30", rest: "şef · Masa (Faz 2)" });
  });
  it("başka günün satırında gün.ay ekler", () => {
    expect(workerParts("2026-11-16 23:05 · şef-2 · projeler: hepsi", NOW).time).toBe("16.11 23:05");
  });
  it("damgasız metni olduğu gibi bırakır", () => {
    expect(workerParts("  codex · iş  ", NOW)).toEqual({ time: "", rest: "codex · iş" });
  });
  it("yalnız damga varsa boş artık döner", () => {
    expect(workerParts("2026-11-17 09:30", NOW)).toEqual({ time: "09:30", rest: "" });
  });
  it("başındaki boşluğa, geçersiz damgaya ve yapışık rakama dayanıklı", () => {
    expect(workerParts("  2026-11-17 09:30 · şef", NOW)).toEqual({ time: "09:30", rest: "şef" });
    expect(workerParts("2026-13-45 99:99 · x", NOW).time).toBe("");
    expect(workerParts("2026-11-17 09:305 x", NOW).time).toBe("");
    expect(workerParts("", NOW)).toEqual({ time: "", rest: "" });
  });
  it("yalnız damga varsa metin iki kez yazılmaz", () => {
    const html = renderToStaticMarkup(createElement(WorkerText, { text: "2026-11-17 09:30", now: NOW }));
    expect(html.match(/>[^<]*09:30</g)).toEqual([">09:30<"]);
    expect(html).not.toContain(">2026-11-17");
  });
  it("başka yılda yılı gösterir, gece yarısı 00:00 kalır", () => {
    expect(workerParts("2025-11-17 00:00 · şef", NOW).time).toBe("17.11.2025 00:00");
    expect(workerParts("2026-11-17 00:00 · عربى 🚀 şğı", NOW)).toEqual({ time: "00:00", rest: "عربى 🚀 şğı" });
  });
});
