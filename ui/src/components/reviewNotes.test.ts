// @vitest-environment jsdom
// İnceleme notları: satır numarasından not, tek istem, doğru ajan; ajan meşgulse ya da ulaşılamazsa notlar kaybolmaz.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
const m = vi.hoisted(() => ({ files: vi.fn(), diff: vi.fn(), overview: vi.fn(), send: vi.fn(), queue: vi.fn(), direct: vi.fn(), commit: vi.fn() }));
vi.mock("../app/actions", () => ({ worktreeFiles: m.files, worktreeDiff: m.diff, worktreeOverview: m.overview, mergeWorktree: vi.fn(), commitWorktree: m.commit }));
vi.mock("../terminal/termPool", () => ({ sendPromptAnywhere: m.send }));
vi.mock("../terminal/promptQueue", () => ({ enqueuePrompt: m.queue, noteDirectSend: m.direct }));
import type { Agent, Terminal, WorktreeInfo } from "../lib/protocol.gen";
import { parseDiff } from "../lib/diff";
import { conflictPrompt } from "../lib/worktrees";
import { lineTarget, makeNote, reviewPrompt, writeNotes } from "../lib/reviewNotes";
import { useStore } from "../lib/store";
import { agentIn, sendToAgent } from "../terminal/agentSend";
import { noteTerminalInput, resetTerminalInput } from "../terminal/terminalInput";
import { WorktreeDiffDialog } from "./WorktreeDiff";

const w = { id: "w1", path: "C:/k/w1", branch: "is", detached: false, is_main: false, missing: false, prunable: false, locked: false, changed: 1, merged: false, terminals: [] } as unknown as WorktreeInfo;
const term = (id: string, over: Partial<Terminal> = {}) => ({ id, status: "running", worktree_id: "w1", ...over }) as Terminal;
const agent = (terminal_id: string, over: Partial<Agent> = {}) => ({ session_id: `s-${terminal_id}`, terminal_id, provider: "claude", state: "your_turn", updated_at: 1, ...over }) as Agent;
const DIFF = "@@ -4,2 +4,2 @@\n ortak\n-eski satır\n+yeni satır\n";

beforeEach(() => {
  writeNotes(w.path, []);
  m.files.mockResolvedValue({ files: [{ path: "src/a.ts", status: "M", additions: 1, deletions: 1, binary: false }], truncated: false });
  m.diff.mockResolvedValue({ path: "src/a.ts", scope: "work", diff: DIFF, truncated: false, binary: false });
  m.overview.mockResolvedValue({ base_branch: "master", items: [] });
  useStore.setState({ terminals: [term("t1")], agents: [agent("t1")], settings: {} });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });
const show = () => render(createElement(WorktreeDiffDialog, { projectId: "p1", w, onClose: () => undefined }));
const addOnNewLine = async (text: string) => {
  const cell = (await screen.findByText("yeni satır")).parentElement!.querySelectorAll(".wtd-no")[1];
  fireEvent.click(cell);
  fireEvent.change(screen.getByLabelText("Ajana not"), { target: { value: text } });
  fireEvent.click(screen.getByText("Not ekle"));
};

it("satır hedefi: eklenen ve silinen satırın kendi numarası, başlığa not yok", () => {
  const rows = parseDiff(DIFF);
  expect(rows.map((r) => lineTarget("a", r))).toEqual([
    null,
    { path: "a", line: 4, removed: false, code: "ortak" },
    { path: "a", line: 5, removed: true, code: "eski satır" },
    { path: "a", line: 5, removed: false, code: "yeni satır" },
  ]);
  expect(reviewPrompt([makeNote({ path: "a", line: 5, removed: true, code: "x" }, " geri\n koy "), makeNote({ path: "b", line: null, removed: false, code: "" }, "test ekle")]))
    .toBe("Değişikliklerini inceledim. Şu notlara göre düzelt:\n- a:5 (silinen satır) «x»: geri koy\n- b: test ekle");
});

it("notlar tek istemle gider; pencere kapanıp açılınca durur", async () => {
  show();
  await addOnNewLine("adı değiştir");
  cleanup();
  show();
  fireEvent.click(await screen.findByText("Dosyaya not"));
  fireEvent.change(screen.getByLabelText("Ajana not"), { target: { value: "test ekle" } });
  fireEvent.click(screen.getByText("Not ekle"));
  m.send.mockResolvedValueOnce("failed");
  fireEvent.click(screen.getByText("2 notu ajana gönder"));
  expect((await screen.findByRole("alert")).textContent).toContain("Terminale ulaşılamadı");
  m.send.mockResolvedValueOnce("sent");
  fireEvent.click(screen.getByText("2 notu ajana gönder"));
  expect(await screen.findByText("Notlar ajana gönderildi.")).toBeTruthy();
  expect(m.send).toHaveBeenLastCalledWith("t1", expect.stringContaining("- src/a.ts:5 «yeni satır»: adı değiştir\n- src/a.ts: test ekle"));
  await waitFor(() => expect(screen.queryByText(/notu ajana gönder/)).toBeNull());
});

it("ajan meşgulken: sohbet görünümü kapalıysa yazılmaz, açıksa sıraya girer", async () => {
  useStore.setState({ agents: [agent("t1", { state: "running" })] });
  show();
  await addOnNewLine("x");
  fireEvent.click(screen.getByText("1 notu ajana gönder"));
  expect((await screen.findByRole("alert")).textContent).toContain("Ajan şu an çalışıyor");
  expect(m.queue).not.toHaveBeenCalled();
  act(() => useStore.setState({ settings: { experimental_chat_view: true } }));
  m.queue.mockReturnValueOnce(true);
  fireEvent.click(screen.getByText("1 notu ajana gönder"));
  expect(await screen.findByText("Ajan çalışıyor; notlar sıraya alındı.")).toBeTruthy();
  expect(m.queue).toHaveBeenCalledWith("t1", expect.stringContaining("yeni satır"));
  expect(m.send).not.toHaveBeenCalled();
});

it("ajan seçimi: yalnız bu klasördeki süren oturum, en son hareket eden", () => {
  const terms = [term("t1"), term("t2"), term("t3", { worktree_id: "baska" }), term("t4", { status: "exited" }), term("t5", { worktree_id: null })];
  const agents = [agent("t1"), agent("t2", { updated_at: 5 }), agent("t3", { updated_at: 9 }), agent("t4", { updated_at: 9 }), agent("t5", { updated_at: 7 })];
  expect(agentIn(w, terms, agents)?.terminal_id).toBe("t2");
  // Pencere bir terminalden açıldıysa notlar oradaki ajana gider; orada süren ajan yoksa ötekine
  expect(agentIn(w, terms, agents, "t1")?.terminal_id).toBe("t1");
  expect(agentIn(w, terms, agents, "t4")?.terminal_id).toBe("t2");
  expect(agentIn({ id: "ana", is_main: true, terminals: ["t5"] }, terms, agents)?.terminal_id).toBe("t5");
  expect(agentIn(w, terms, [agent("t1", { state: "ended" })])).toBeNull();
});

it("çakışma istemi ajana gider; ajan meşgulse nedenini söyler ve düğme kalır", async () => {
  m.overview.mockResolvedValue({ base_branch: "master", items: [{ info: { ...w, changed: 0 }, ahead: 1, behind: 1, conflicts: ["src/a.ts"] }] });
  show();
  m.send.mockResolvedValueOnce("sent");
  fireEvent.click(await screen.findByText("Çakışmayı ajana çözdür"));
  expect(await screen.findByText("Ajana gönderildi.")).toBeTruthy();
  expect(m.send).toHaveBeenCalledWith("t1", expect.stringMatching(/git merge master.*src\/a\.ts/));
  act(() => useStore.setState({ agents: [agent("t1", { state: "running" })] }));
  fireEvent.click(screen.getByText("Çakışmayı ajana çözdür"));
  expect((await screen.findByRole("alert")).textContent).toContain("Ajan şu an çalışıyor");
  expect(m.send).toHaveBeenCalledTimes(1);
});

it("commit kancası reddederse nedeni ajana gider; başka ret nedeninde düğme çıkmaz", async () => {
  show();
  const commit = async (result: object) => {
    m.commit.mockResolvedValueOnce(result);
    fireEvent.change(await screen.findByLabelText("Commit mesajı"), { target: { value: "iş" } });
    fireEvent.click(screen.getByText("1 dosyayı commit'le"));
    await screen.findByRole("alert");
  };
  await commit({ state: "refused", reason: "failed", detail: "lint: 2 hata" });
  m.send.mockResolvedValueOnce("sent");
  fireEvent.click(await screen.findByText("Ajana düzelttir"));
  expect(await screen.findByText("Ajana gönderildi.")).toBeTruthy();
  expect(m.send).toHaveBeenCalledWith("t1", expect.stringContaining("lint: 2 hata"));
  await commit({ state: "refused", reason: "locked" });
  await waitFor(() => expect(screen.queryByText("Ajana düzelttir")).toBeNull());
});

it("terminalde yarım yazı varken istem ona eklenmez; ikinci basış gönderir", async () => {
  resetTerminalInput();
  m.send.mockResolvedValue("sent");
  noteTerminalInput("t1", "yarım");
  expect(await sendToAgent(agent("t1"), "istem")).toBe("draft");
  expect(m.send).not.toHaveBeenCalled();
  expect(await sendToAgent(agent("t1"), "istem")).toBe("sent");
  noteTerminalInput("t1", "yarım");
  expect(await sendToAgent(agent("t1"), "istem")).toBe("draft"); // her yeni gönderim yeniden sorar
  noteTerminalInput("t1", "\r");
  expect(await sendToAgent(agent("t1"), "istem")).toBe("sent");
});

it("pencere açıkken ajan bir tur bitirirse yenileme önerilir; liste kendiliğinden değişmez", async () => {
  useStore.setState({ agents: [agent("t1", { turns_done: 1 })] });
  show();
  const button = await screen.findByRole("button", { name: "Yenile" });
  await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
  const read = m.files.mock.calls.length;
  act(() => useStore.setState({ agents: [agent("t1", { state: "running", turns_done: 1 })] }));
  expect(screen.queryByText("Ajan bitirdi, yenile")).toBeNull();
  act(() => useStore.setState({ agents: [agent("t1", { turns_done: 2 })] }));
  expect(m.files.mock.calls.length).toBe(read);
  fireEvent.click(screen.getByText("Ajan bitirdi, yenile"));
  await waitFor(() => expect(m.files.mock.calls.length).toBe(read + 1));
  expect(await screen.findByRole("button", { name: "Yenile" })).toBeTruthy();
});

it("yarım kalmış birleştirmede çakışan dosyalar ajana gider; uzun liste kısalır", async () => {
  m.files.mockResolvedValue({ files: [{ path: "a.ts", status: "U", additions: 1, deletions: 1, binary: false }, { path: "b.ts", status: "M", additions: 1, deletions: 1, binary: false }], truncated: false });
  show();
  m.send.mockResolvedValueOnce("sent");
  fireEvent.click(await screen.findByText("Çakışmayı ajana çözdür"));
  await screen.findByText("Ajana gönderildi.");
  const prompt = m.send.mock.calls[0][1] as string;
  expect(prompt).toContain("çöz: a.ts. Testleri");
  expect(prompt).not.toContain("b.ts");
  expect(conflictPrompt("main", Array.from({ length: 42 }, (_, i) => `d${i}`))).toContain("d39 ve 2 dosya daha.");
});

it("yazılıp eklenmemiş not pencere kapanıp açılınca durur; eklenince silinir", async () => {
  show();
  fireEvent.click(await screen.findByText("Dosyaya not"));
  fireEvent.change(screen.getByLabelText("Ajana not"), { target: { value: "yarım not" } });
  cleanup();
  show();
  fireEvent.click(await screen.findByText("Dosyaya not"));
  expect((screen.getByLabelText("Ajana not") as HTMLInputElement).value).toBe("yarım not");
  fireEvent.click(screen.getByText("Not ekle"));
  cleanup();
  show();
  fireEvent.click(await screen.findByText("Dosyaya not"));
  expect((screen.getByLabelText("Ajana not") as HTMLInputElement).value).toBe("");
});

it("notlar gönderilirken eklenen yeni not silinmez", async () => {
  show();
  await addOnNewLine("ilk");
  let done: (r: string) => void = () => undefined;
  m.send.mockImplementationOnce(() => new Promise((r) => { done = r; }));
  fireEvent.click(screen.getByText("1 notu ajana gönder"));
  await addOnNewLine("ikinci");
  await act(async () => done("sent"));
  expect(m.send.mock.calls[0][1]).not.toContain("ikinci");
  expect(screen.queryByText("ilk")).toBeNull();
  expect(screen.getByText("ikinci")).toBeTruthy();
});
