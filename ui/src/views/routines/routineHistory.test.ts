// @vitest-environment jsdom
// Rutin geçmişi: okunurken ya da okunamadığında "henüz çalışmadı" denmez.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("../../app/connection", () => ({ client: { request: m.request } }));
vi.mock("../../app/actions", () => ({ setSetting: vi.fn(() => Promise.resolve()) }));
vi.mock("../panels/ComponentCard", () => ({ ComponentCard: () => null }));
const { Routines } = await import("./Routines");
const flush = () => act(async () => { await vi.advanceTimersByTimeAsync(10); });
beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

it("geçmiş okunamazsa \"henüz çalışmadı\" yerine hata yazar; okununca düzelir", async () => {
  const r = { id: "r1", name: "A", description: "", schedule: "cron", interval_s: null, cron: "0 9 * * *", run_at: null, action: "command", command: "git", args: [], profile: null, prompt: null, cwd: null, timeout_s: 60, enabled: true, failure_count: 0, max_failures: 3, next_run_at: null, last_run_at: 1, last_status: "ok", last_error: null, running: false, created_at: 1, updated_at: 2 };
  let fail: (e: Error) => void = () => undefined;
  let bozuk = true;
  m.request.mockImplementation((cmd: string) => cmd !== "routines.runs" ? Promise.resolve({ routines: [r], kill_switch: false })
    : bozuk ? new Promise((_, no) => { fail = no; }) : Promise.resolve({ runs: [] }));
  render(createElement(Routines));
  await flush();
  fireEvent.click(screen.getByRole("button", { name: "Geçmiş: A" }));
  await flush();
  expect(screen.queryByText("Henüz çalışma geçmişi yok.")).toBeNull();
  await act(async () => fail(new Error("Bağlantı yok")));
  expect(screen.queryByText("Henüz çalışma geçmişi yok.")).toBeNull();
  expect(screen.getByRole("alert").textContent).toContain("Bağlantı yok");
  bozuk = false;
  await act(async () => { await vi.advanceTimersByTimeAsync(2600); });
  expect(screen.getByText("Henüz çalışma geçmişi yok.")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});
