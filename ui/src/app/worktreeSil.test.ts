import { afterEach, beforeEach, expect, it, vi } from "vitest";

const request = vi.hoisted(() => vi.fn());
vi.mock("./connection", () => ({ client: { request } }));
vi.mock("../terminal/TerminalView", () => ({ TerminalView: () => null }));

import { CREATE_POLL_MS, removeWorktree } from "./actions/terminalActions";

beforeEach(() => { vi.useFakeTimers(); request.mockReset(); });
afterEach(() => { vi.useRealTimers(); });

it("uzun süren silmede sonucu alana kadar aynı isteği yineler", async () => {
  const running = { state: "running", removed: false, branch_deleted: false, message: "" };
  const done = { state: "done", removed: true, branch_deleted: true, message: "Worktree ve dal silindi" };
  request.mockResolvedValueOnce(running).mockResolvedValueOnce(running).mockResolvedValueOnce(done);
  const res = removeWorktree("alfa", "w1");
  await vi.advanceTimersByTimeAsync(CREATE_POLL_MS * 2);
  expect(await res).toEqual(done);
  expect(request.mock.calls).toEqual(Array(3).fill(["worktree.remove", { project_id: "alfa", worktree_id: "w1" }]));
});
