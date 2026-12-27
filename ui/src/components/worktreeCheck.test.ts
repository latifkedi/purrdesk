// @vitest-environment jsdom
// Birleştirmeden önceki kontrol komutu: kaydetme, çalıştırma, düşünce uyarma, pencere yeniden açılınca sonuç.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { WorktreeCheckResult, WorktreeInfo } from "../lib/protocol.gen";
import { useStore } from "../lib/store";

const m = vi.hoisted(() => ({ check: vi.fn(), set: vi.fn() }));
vi.mock("../app/actions", async (importOriginal) => ({
  ...await importOriginal<typeof import("../app/actions")>(),
  worktreeFiles: vi.fn(async () => ({ project_id: "p1", worktree_id: "w1", scope: "work", files: [], truncated: false })),
  worktreeOverview: vi.fn(async () => ({ project_id: "p1", available: true, base_branch: "master", items: [{ info: w, ahead: 2, behind: 0 }] })),
  checkWorktree: m.check, setSetting: m.set,
}));

import { WorktreeDiffDialog } from "./WorktreeDiff";

const w: WorktreeInfo = {
  id: "w1", path: "C:\\kod\\x", branch: "özellik/x", detached: false, is_main: false, missing: false, prunable: false, locked: false,
  lock_reason: null, changed: 0, commit: null, merged: false, terminals: [], removable: false, blocked_reason: null,
};
const done = (over: Partial<WorktreeCheckResult>): WorktreeCheckResult => ({ state: "done", command: "npm test", ok: true, exit_code: 0, duration_ms: 5000, output: "", finished_at: 1, ...over });
const show = () => render(createElement(WorktreeDiffDialog, { projectId: "p1", w, onClose: () => undefined }));

beforeEach(() => {
  m.check.mockResolvedValue({ state: "idle" });
  m.set.mockImplementation(async (k: string, v: never) => { useStore.setState((s) => ({ settings: { ...s.settings, [k]: v } })); });
  useStore.setState({ settings: { worktree_checks: { p2: "cargo test" } }, terminals: [], agents: [] });
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.clearAllMocks(); });

it("komut proje başına kaydedilir, öteki projeninki durur; sonra elle çalıştırılır", async () => {
  show();
  fireEvent.click(await screen.findByText("Birleştirmeden önce çalışacak kontrol ekle"));
  fireEvent.change(screen.getByLabelText("Birleştirmeden önce çalışacak komut"), { target: { value: "  npm test " } });
  fireEvent.click(screen.getByText("Kaydet"));
  const go = await screen.findByText("Kontrolü çalıştır");
  expect(m.set).toHaveBeenCalledWith("worktree_checks", { p1: "npm test", p2: "cargo test" });
  expect(m.check.mock.calls.map((c) => c[2])).toEqual(["status"]); // kaydetmek çalıştırmaz
  m.check.mockResolvedValue(done({}));
  fireEvent.click(go);
  expect(await screen.findByText("Kontrol geçti (5 sn).")).toBeTruthy();
  expect(m.check).toHaveBeenLastCalledWith("p1", "w1", "run", "npm test");
});

it("yeniden açılan pencere süren koşuyu izler; düşerse çıktı görünür ve birleştirme onayı uyarır", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  useStore.setState({ settings: { worktree_checks: { p1: "npm test" } } });
  m.check.mockResolvedValue({ state: "running", command: "npm test" });
  show();
  expect(await screen.findByText("Kontrolü durdur")).toBeTruthy();
  m.check.mockResolvedValue(done({ ok: false, exit_code: 1, duration_ms: 65000, output: "3 test düştü" }));
  await act(() => vi.advanceTimersByTimeAsync(1600));
  expect(await screen.findByText("Kontrol başarısız (çıkış kodu 1, 1 dk 5 sn).")).toBeTruthy();
  expect(screen.getByText("3 test düştü")).toBeTruthy();
  const n = m.check.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(m.check.mock.calls.length).toBe(n); // biten koşu yoklanmaz
  fireEvent.click(await screen.findByText("master dalına birleştir"));
  expect(screen.getByText("Son kontrol başarısız oldu.")).toBeTruthy();
});

it("komut boş kaydedilirse kaldırılır; durdurma isteği gider", async () => {
  useStore.setState({ settings: { worktree_checks: { p1: "npm test" } } });
  m.check.mockResolvedValue({ state: "running", command: "npm test" });
  show();
  fireEvent.click(await screen.findByText("Kontrolü durdur"));
  await waitFor(() => expect(m.check).toHaveBeenCalledWith("p1", "w1", "stop", null));
  cleanup();
  m.check.mockResolvedValue({ state: "idle" });
  show();
  fireEvent.click(await screen.findByText("Komutu değiştir"));
  fireEvent.change(screen.getByLabelText("Birleştirmeden önce çalışacak komut"), { target: { value: "" } });
  fireEvent.click(screen.getByText("Kaydet"));
  await waitFor(() => expect(m.set).toHaveBeenCalledWith("worktree_checks", {}));
});
