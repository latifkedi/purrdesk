// Paket A: açık görevler tek satır (proje · başlık · durum · zaman), ayrıntı katlı, eski/bayat ayrı grup.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { isClosedTaskStatus, isOldTask, taskStartedMs, taskWhen } from "../lib/format";
import { isNextActionStale } from "../lib/projects";
import type { Project, Task } from "../lib/protocol.gen";
import { TaskSummaryContent } from "./side/SideSections";
import { TaskBoard, TaskRow, splitTasks } from "./TaskBoard";

const NOW = new Date(2026, 10, 24, 10, 0).getTime();
const task = (over: Partial<Task>): Task => ({ id: "t", project: "Masa", title: "iş", status: "çalışıyor", ...over });

describe("görev zamanı ve eskilik", () => {
  it("ISO başlangıcı kısa biçime çevirir, tanınmayanı olduğu gibi bırakır", () => {
    expect(taskWhen("2026-11-24 08:10")).toBe("24.11 08:10");
    expect(taskWhen("2026-11-24")).toBe("24.11");
    expect(taskWhen("18:00")).toBe("18:00");
    expect(taskWhen("~2026-11-20")).toBe("~20.11");
    expect(taskWhen(null)).toBe("");
    expect(taskStartedMs("bozuk")).toBeNull();
    // Saat dilimi eki (Z / ±HH:MM / ±HHMM) yerel gün yerine gerçek UTC/ofset anı olarak ayrıştırılır
    expect(taskStartedMs("2026-11-24T08:10:00Z")).toBe(Date.UTC(2026, 10, 24, 8, 10, 0));
    expect(taskStartedMs("2026-11-24T11:10+03:00")).toBe(Date.UTC(2026, 10, 24, 8, 10, 0));
    expect(taskStartedMs("2026-11-24 03:10:00-0500")).toBe(Date.UTC(2026, 10, 24, 8, 10, 0));
    expect(taskWhen("2026-11-24T08:10:00Z")).toBe("24.11 08:10");
  });
  it("bayat ya da 3 günden eski görev eski sayılır; tarihsiz görev güncel kalır", () => {
    expect(isOldTask(task({ status: "bayat", started: "2026-11-24 09:00" }), NOW)).toBe(true);
    expect(isOldTask(task({ status: "test bekliyor", started: "2026-11-07 15:35" }), NOW)).toBe(true);
    expect(isOldTask(task({ started: "2026-11-23 15:27" }), NOW)).toBe(false);
    expect(isOldTask(task({ started: "18:00" }), NOW)).toBe(false);
    expect(isOldTask(task({ status: "sırada", started: "~2026-11-10" }), NOW)).toBe(true); // tarihsiz madde tabanla eskir
    const { fresh, old } = splitTasks([task({ id: "a" }), task({ id: "b", status: "bayat" })], NOW);
    expect([fresh.map((t) => t.id), old.map((t) => t.id)]).toEqual([["a"], ["b"]]);
  });
  it("Türkçe büyük harf kapanış (BİTTİ, MÜHÜR) kapalıdır; tamamlanıyor / tamam değil açıktır", () => {
    for (const s of ["BİTTİ", "bitti (push)", "İptal", "MÜHÜRLENDİ", "Birleşti abc"]) expect(isClosedTaskStatus(s)).toBe(true);
    for (const s of ["Tamamlanıyor", "tamam değil", "çalışıyor", "test bekliyor", ""]) expect(isClosedTaskStatus(s)).toBe(false);
  });
});

describe("TaskBoard", () => {
  it("satır proje, kısa başlık, durum ve zamanı gösterir; ayrıntı kapalıyken basılmaz", () => {
    const html = renderToStaticMarkup(createElement(TaskRow, {
      task: task({ title: "kısa başlık", started: "2026-11-24 08:10", details: ["A · executor opus · çalışıyor", "abc1234 hash"] }),
      now: NOW,
    }));
    expect(html).toContain("Masa");
    expect(html).toContain("kısa başlık");
    expect(html).toContain("24.11 08:10");
    expect(html).toContain('aria-label="Ayrıntıyı göster"');
    expect(html).not.toContain("executor opus");
    expect(html).not.toContain("abc1234");
  });
  it("ayrıntısız görevde aç/kapa düğmesi yok; vault metni HTML olarak yorumlanmaz", () => {
    const html = renderToStaticMarkup(createElement(TaskRow, { task: task({ title: "<img src=x onerror=alert(1)>" }), now: NOW }));
    expect(html).not.toContain("Ayrıntıyı");
    expect(html).not.toContain("<img");
  });
  it("eski görevler katlı grupta sayılır, güncel liste üstte; boş listede boş durum", () => {
    const tasks = [task({ id: "a", title: "güncel" }), task({ id: "b", title: "eskimiş", status: "bayat" })];
    const html = renderToStaticMarkup(createElement(TaskBoard, { tasks, now: NOW, empty: "BOS" }));
    expect(html).toContain("güncel");
    expect(html).not.toContain("eskimiş");
    expect(html).toContain("Eski ve bayat görevler (1)");
    expect(renderToStaticMarkup(createElement(TaskBoard, { tasks: [], now: NOW, empty: "BOS" }))).toBe("BOS");
  });
  it("cap aşılınca tüm görevler düğmesi çıkar", () => {
    const tasks = Array.from({ length: 5 }, (_, i) => task({ id: `t${i}`, title: `g${i}` }));
    const html = renderToStaticMarkup(createElement(TaskBoard, { tasks, now: NOW, empty: "", cap: 2, onMore: () => undefined }));
    expect(html).toContain("Tüm görevler (5)");
    expect(html).not.toContain("g3");
  });
});

describe("arkadas-hata(6): yan panel görev sayacı ve Sıradaki bayatlık tutarlılığı", () => {
  it("22 eski/bayat görev varken yan panel 0 açık görev · 22 eski gösterir (Görev panosuyla aynı)", () => {
    const stale22 = Array.from({ length: 22 }, (_, i) => task({ id: `old-${i}`, started: "2026-10-01 09:00" }));
    const html = renderToStaticMarkup(createElement(TaskSummaryContent, {
      tasks: stale22,
      attentionCount: 0,
      now: NOW,
      onOpenTasks: () => {},
      onOpenAttention: () => {},
    }));
    expect(html).toContain('data-zero="true">0</span> açık görev');
    expect(html).toContain("22 eski");
    expect(html).not.toContain(">22</span> açık görev");

    const boardHtml = renderToStaticMarkup(createElement(TaskBoard, { tasks: stale22, now: NOW, empty: "BOS" }));
    expect(boardHtml).toContain("Güncel açık görev yok");
    expect(boardHtml).toContain("Eski ve bayat görevler (22)");
  });

  it("0 görev ve karışık (güncel + eski + kapalı) görevde yan panel yalnız güncel açıkları sayar", () => {
    const emptyHtml = renderToStaticMarkup(createElement(TaskSummaryContent, {
      tasks: [],
      attentionCount: 0,
      now: NOW,
      onOpenTasks: () => {},
      onOpenAttention: () => {},
    }));
    expect(emptyHtml).toContain('data-zero="true">0</span> açık görev');
    expect(emptyHtml).not.toContain("eski");

    const mixed = [
      task({ id: "f1", started: "2026-11-24 09:00" }),
      task({ id: "f2", started: "2026-11-23 12:00" }),
      task({ id: "o1", status: "bayat", started: "2026-11-24 09:00" }),
      task({ id: "c1", status: "BİTTİ", started: "2026-11-24 09:00" }),
    ];
    const mixedHtml = renderToStaticMarkup(createElement(TaskSummaryContent, {
      tasks: mixed,
      attentionCount: 1,
      now: NOW,
      onOpenTasks: () => {},
      onOpenAttention: () => {},
    }));
    expect(mixedHtml).toContain('data-zero="false">2</span> açık görev');
    expect(mixedHtml).toContain("1 eski");
  });

  it("isNextActionStale 3 günden eski ve canlı çalışansız projeyi bayat sayar, günceli ve canlı çalışanı tutar", () => {
    const proj = (over: Partial<Project>): Project => ({
      id: "p1", name: "Ornek", status: "aktif", phase: "", next_action: "Yapılacak", updated: "2026-11-24",
      folder: "C:/kod/ornek", workers: [], ...over,
    });
    expect(isNextActionStale(proj({ updated: "2026-11-24" }), NOW)).toBe(false);
    expect(isNextActionStale(proj({ updated: "2026-11-22" }), NOW)).toBe(false);
    expect(isNextActionStale(proj({ updated: "2026-11-10" }), NOW)).toBe(true);
    expect(isNextActionStale(proj({ updated: "2026-09-01" }), NOW)).toBe(true);
    expect(isNextActionStale(proj({ updated: "2026-09-01", workers: [{ text: "2026-11-24 09:30 · ajan · iş", stale: false }] }), NOW)).toBe(false);
    expect(isNextActionStale(proj({ updated: null }), NOW)).toBe(false);
  });
});
