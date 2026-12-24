// Biten terminalin yerine yenisi: aynı bölme, aynı araç/klasör/hesap; Claude oturumu varsa kimliğiyle sürdürülür.
import { beforeEach, expect, it, vi } from "vitest";
const request = vi.hoisted(() => vi.fn());
vi.mock("../app/connection", () => ({ client: { request } }));
import { cleanStart, reopenTerminal, resumableSession } from "../app/actions";
import type { Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { onChatPanesChange, openChatPanes, readDraft, saveDraft } from "./chatView";
import { currentLayout, LAYOUT_KEY, replacePane } from "./layout";

const term = (id: string, over: Partial<Terminal> = {}) => ({
  id, profile: "claude", project_id: "p1", worktree_id: "w1", account_id: "h1", title: id, status: "running", hidden: false, cwd: "C:/a", ...over,
}) as Terminal;
const layout = { tabs: [{ id: "s1", name: "İş", dir: "rows" as const, panes: ["a", "x"], focus: "x" }, { id: "s2", name: "", dir: "cols" as const, panes: ["b"], focus: "b" }] };

beforeEach(() => {
  request.mockReset();
  useStore.setState({
    terminals: [term("a"), term("x", { status: "exited", profile: "claude-surdur" }), term("b")], browserPages: [], terminalId: "x", profiles: [],
    agents: [{ session_id: "eski", terminal_id: "x", updated_at: 1 }, { session_id: "son", terminal_id: "x", updated_at: 2 }] as Agent[],
    settings: { [LAYOUT_KEY]: layout },
  });
  request.mockImplementation(async (cmd: string) => (cmd === "terminal.open" || cmd === "history.continue" ? term("yeni") : {}));
});
const tabs = () => { const s = useStore.getState(); return currentLayout(s.settings, s.terminals.map((t) => t.id)).tabs; };

it("aynı bölmede, aynı ayarlarla yeniden açar; sekme adı ve sırası kalır", async () => {
  await reopenTerminal("x", false);
  expect(request).toHaveBeenCalledWith("terminal.open", { profile: "claude", project_id: "p1", worktree_id: "w1", account_id: "h1" });
  expect(tabs()).toEqual([{ ...layout.tabs[0], panes: ["a", "yeni"], focus: "yeni" }, layout.tabs[1]]);
  expect(useStore.getState().terminalId).toBe("yeni");
  expect(request).toHaveBeenCalledWith("terminal.close", { id: "x", force: false });
});

it("sürdürme en son oturumun kimliğiyle; gizli terminalde ve kabukta sunulmaz", async () => {
  expect(resumableSession("x")).toBe("son");
  await reopenTerminal("x", true);
  expect(request).toHaveBeenCalledWith("history.continue", { id: "son" });
  useStore.setState({ terminals: [term("x", { hidden: true }), term("y", { profile: "pwsh" })] });
  expect(resumableSession("x")).toBeNull();
  expect(resumableSession("y")).toBeNull();
});

it("yarım istem ve sohbet görünümü yeni terminale geçer", async () => {
  saveDraft("x", "yarım istem");
  openChatPanes.add("x");
  const seen = vi.fn();
  const off = onChatPanesChange(seen);
  await reopenTerminal("x", true);
  off();
  expect(readDraft("yeni")).toBe("yarım istem");
  expect(openChatPanes.has("yeni")).toBe(true);
  expect(seen).toHaveBeenCalledOnce();
  openChatPanes.clear();
});

it("açılamazsa eski bölme yerinde kalır; çift tıklama ikinci terminal açmaz", async () => {
  request.mockRejectedValueOnce(new Error("olmadı"));
  await expect(reopenTerminal("x", false)).rejects.toThrow("olmadı");
  expect(tabs()[0].panes).toEqual(["a", "x"]);
  await Promise.all([reopenTerminal("x", false), reopenTerminal("x", false)]);
  expect(request.mock.calls.filter((c) => c[0] === "terminal.open")).toHaveLength(2);
});

it("replacePane: bilinmeyen kimlik düzeni değiştirmez", () => {
  expect(replacePane(layout, "yok", "z")).toBe(layout);
});

it("temiz başlatma gizliliği ve plan modunu korur, aynı bölmede açılır", async () => {
  useStore.setState({ terminals: [term("a"), term("x", { status: "exited", seal: "done", hidden: true, profile: "claude-plan-surdur" }), term("b")] });
  await cleanStart("x");
  expect(request).toHaveBeenCalledWith("terminal.open", { profile: "claude-plan-ilk", project_id: "p1", worktree_id: "w1", account_id: "h1", hidden: true });
  expect(tabs()[0].panes).toEqual(["a", "yeni"]);
});
