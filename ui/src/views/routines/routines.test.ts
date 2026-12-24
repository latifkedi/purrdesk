// 0.6.0 / #12: Rutinler yardımcıları, TR/EN metinler, yönlendirme ve görünüm iskeleti.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import {
  actionLabel, cronToDayTime, dayTimeToCron, formatArgs, fromDatetimeLocal, parseArgs, runStatusLabel, scheduleLabel, sortRoutines, splitInterval, statusTone,
  summarizeOutput, toDatetimeLocal,
} from "../../lib/routines";
import type { Routine, RoutineRun } from "../../lib/protocol.gen";
import { hashToRoute, readUiState, routeToHash, UI_STATE_KEY } from "../../lib/route";
import { routineHataText } from "../../metin/daemon";
import { ROUTINES_EN, ROUTINES_TR, routinesCopy } from "../../metin/routines";

vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({ routines: [], kill_switch: false })) } }));
vi.mock("../../app/actions", () => ({ continueHistory: vi.fn(), setSetting: vi.fn(() => Promise.resolve()) }));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));
const { Routines, RunHistory } = await import("./Routines");

const routine = (over: Partial<Routine> = {}): Routine => ({
  id: "r-1", name: "Günlük rapor", description: "kısa", schedule: "interval", interval_s: 3600, cron: null, run_at: null,
  action: "command", command: "python", args: ["-V"], profile: null, prompt: null, cwd: null, timeout_s: 60,
  enabled: true, failure_count: 0, max_failures: 3, next_run_at: 1000, last_run_at: null, last_status: null,
  last_error: null, running: false, created_at: 1, updated_at: 1, ...over,
});
const run = (over: Partial<RoutineRun> = {}): RoutineRun => ({
  id: "run-1", routine_id: "r-1", trigger: "manual", status: "ok", started_at: 1000, finished_at: 2000,
  exit_code: 0, duration_ms: 1000, output_summary: "selam", error: null, ...over,
});

describe("rutin yardımcıları", () => {
  it("argümanlar satır satır korunur, boş satırlar atlanır", () => {
    expect(parseArgs("  a b \r\n\r\n-c\nprint(1)")).toEqual(["  a b ", "-c", "print(1)"]);
    expect(formatArgs(["-c", "x"])).toBe("-c\nx");
    expect(parseArgs("")).toEqual([]);
  });

  it("zamanlama/aksiyon etiketleri TR ve EN metinleri kullanır", () => {
    expect(scheduleLabel(routine(), ROUTINES_TR)).toContain("Aralık");
    expect(scheduleLabel(routine({ schedule: "cron", cron: "0 9 1 * *", interval_s: null }), ROUTINES_EN)).toContain("0 9 1 * *");
    expect(scheduleLabel(routine({ schedule: "cron", cron: "5 9 * * 1-5", interval_s: null }), ROUTINES_TR)).toBe("Hafta içi 09:05");
    expect(scheduleLabel(routine({ schedule: "cron", cron: "0 21 * * 0,3", interval_s: null }), ROUTINES_EN)).toBe("Wed, Sun 21:00");
    expect(actionLabel(routine(), ROUTINES_TR)).toBe("Komut · python -V");
    expect(actionLabel(routine({ action: "agent", profile: "claude-ilk", command: null, args: [] }), ROUTINES_EN)).toBe("Agent · Claude Code");
    expect(runStatusLabel("timeout", ROUTINES_TR)).toBe("Zaman aşımı");
    expect(runStatusLabel(null, ROUTINES_EN)).toBe("Never run");
  });

  it("belirli saat ↔ cron dönüşümü; karmaşık ifade cron olarak kalır; aralık en büyük birime bölünür", () => {
    expect(cronToDayTime("30 8 * * *")).toEqual({ time: "08:30", days: [1, 2, 3, 4, 5, 6, 7] });
    expect(cronToDayTime(" 0  9 * * 5-7 ")).toEqual({ time: "09:00", days: [5, 6, 7] });
    for (const c of ["*/5 * * * *", "0 9 1 * *", "0 9 * 1 *", "0 24 * * *", "60 1 * * *", "0 9 * * 5-1", "0 9 * * 1-3-5", "0 9 * * */2", "", null]) expect(cronToDayTime(c), String(c)).toBeNull();
    for (const c of ["30 8 * * *", "0 21 * * 1,3,0", "5 0 * * 6"]) expect(dayTimeToCron(cronToDayTime(c)!)).toBe(c);
    expect(dayTimeToCron({ time: "", days: [1] })).toBeNull();
    expect(dayTimeToCron({ time: "09:00", days: [] })).toBeNull();
    expect([90, 60, 7200, 172800].map((s) => Object.values(splitInterval(s)))).toEqual([[90, 1], [1, 60], [2, 3600], [2, 86400]]);
  });

  it("durum tonu çalışan/başarılı/hata/pasif ayrımı yapar", () => {
    expect(statusTone(routine({ running: true }))).toBe("accent");
    expect(statusTone(routine({ last_status: "ok" }))).toBe("green");
    expect(statusTone(routine({ last_status: "error" }))).toBe("red");
    expect(statusTone(routine({ enabled: false, last_status: "ok" }))).toBe("gray");
  });

  it("datetime-local dönüşümü ve kısa çıktı özeti", () => {
    const ms = fromDatetimeLocal("2026-12-16T09:30");
    expect(ms).not.toBeNull();
    expect(toDatetimeLocal(ms)).toBe("2026-12-16T09:30");
    expect(fromDatetimeLocal("")).toBeNull();
    expect(fromDatetimeLocal("bozuk")).toBeNull();
    expect(summarizeOutput("a\n  b   c")).toBe("a b c");
    expect(summarizeOutput("x".repeat(30), 10)).toHaveLength(10);
  });

  it("liste sıralaması etkin ve yeni oluşturulanı öne alır; çalışma sırayı bozmaz", () => {
    const list = [routine({ id: "a", enabled: false, created_at: 5 }), routine({ id: "b", created_at: 3, updated_at: 99 }), routine({ id: "c", created_at: 9 })];
    expect(sortRoutines(list).map((r) => r.id)).toEqual(["c", "b", "a"]);
  });

  it("TR/EN sözlükleri eksiksiz ve dil seçici çalışır", () => {
    expect(Object.keys(ROUTINES_TR).sort()).toEqual(Object.keys(ROUTINES_EN).sort());
    expect(routinesCopy("en-GB").baslik).toBe("Routines");
    expect(routinesCopy("tr-TR").baslik).toBe("Rutinler");
    expect(ROUTINES_TR.simdiCalistir).toBe("Şimdi Çalıştır");
  });
});

describe("yönlendirme ve görünüm", () => {
  it("#/rutinler ↔ routines; kayıtlı durum routines kabul edilir", () => {
    expect(routeToHash({ view: "routines" })).toBe("#/rutinler");
    expect(hashToRoute("#/rutinler")).toEqual({ view: "routines" });
    expect(readUiState({ [UI_STATE_KEY]: { view: "routines" } }, [])?.view).toBe("routines");
    expect(routeToHash({ view: "routines" })).not.toBe("#/sohbet");
  });

  it("görünüm başlık, acil durdurma ve boş/oluşturma iskeletini basar", () => {
    vi.stubGlobal("window", { location: { hash: "#/rutinler" }, history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() }, addEventListener: vi.fn() });
    vi.stubGlobal("document", { documentElement: { dataset: {}, lang: "tr" }, visibilityState: "visible" });
    const html = renderToStaticMarkup(createElement(Routines));
    expect(html).toContain("Rutinler");
    expect(html).toContain("Yeni rutin");
    expect(html).toContain("Acil durdurma");
    expect(html).toContain("Rutinler yükleniyor");
    const history = renderToStaticMarkup(createElement(RunHistory, { runs: [run({ status: "error", error: "çıkış kodu 2", output_summary: "hata çıktısı", exit_code: 2 })], copy: ROUTINES_TR }));
    expect(history).toContain("Hata");
    expect(history).toContain("çıkış kodu 2");
    expect(history).toContain("hata çıktısı");
    const stopped = renderToStaticMarkup(createElement(RunHistory, { runs: [run({ status: "cancelled", error: "kullanıcı durdurdu" })], copy: ROUTINES_TR }));
    expect(stopped).toContain("Durduruldu");
    expect(stopped).not.toContain("error-text");
    expect(routineHataText("komut PATH'te bulunamadı", "en")).toBe("the command was not found on PATH");
    const answer = renderToStaticMarkup(createElement(RunHistory, { runs: [run({ status: "ok", output_summary: "## Özet\n- **bir**\n- iki" })], copy: ROUTINES_TR, agent: true }));
    expect(answer).toContain("<strong>bir</strong>");
    expect(answer).toContain("Kopyala");
    expect(answer).not.toContain("Terminalde sürdür");
    expect(renderToStaticMarkup(createElement(RunHistory, { runs: [run({ status: "ok", output_summary: "tamam", session_id: "550e8400-e29b-41d4-a716-446655440000" })], copy: ROUTINES_TR, agent: true }))).toContain("Terminalde sürdür");
    expect(answer).not.toContain("**bir**");
    expect(renderToStaticMarkup(createElement(RunHistory, { runs: [], copy: ROUTINES_EN }))).toContain("No run history yet.");
  });
});
