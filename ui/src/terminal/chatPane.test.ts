// @vitest-environment jsdom
// Sohbet görünümü: istem hemen görünür ve dökümde gelince çiftlenmez, terminale gidip gelince konuşma kaybolmaz,
// bütün taramadan önce yalnız açık oturum okunur, izin yanıtı ve araç adımları.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ rows: [] as Record<string, unknown>[], calls: [] as string[], read: true, choice: null as unknown, answered: [] as unknown[] }));
vi.mock("./termPool", () => ({
  pinTermInstance: () => undefined, sendPromptToTerminal: async () => "sent", interruptTerminal: () => true, hasOnlyImage: () => false,
  screenChoice: () => m.choice, answerChoice: async (...a: unknown[]) => { m.answered.push(a); return "sent"; },
}));
vi.mock("../app/connection", () => ({ client: { request: vi.fn(async (cmd: string, p: Record<string, unknown>) => {
  if (cmd === "sohbet.ingest") { m.calls.push(p.id ? "tek" : "tam"); return { started: false, already_running: false, read: m.read }; }
  if (cmd === "sohbet.get") { const from = p.offset as number; return { messages: m.rows.slice(from, from + (p.limit as number)), total: m.rows.length }; }
  throw Object.assign(new Error("yok"), { code: "bad_request" });
}) } }));

import type { Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { ChatPane } from "./ChatPane";
import { forgetTerminal, saveKept } from "./chatView";

let n = 0;
let sid = "";
const row = (over: Record<string, unknown>) => { m.rows.push({ idx: m.rows.length, role: "assistant", kind: "text", ts: 1_700_000_000_000, ...over }); };
const agent = (state: string) => useStore.setState({ agents: [{ session_id: sid, provider: "claude", state, turns_done: 1, terminal_id: "t1", started_at: 1, updated_at: ++n } as Agent] });
const wait = (ms = 20) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const open = async () => { const r = render(createElement(ChatPane, { terminalId: "t1", onShowTerminal: () => undefined })); await wait(); return r; };

beforeEach(() => {
  sid = `s${++n}`;
  m.rows = []; m.calls = []; m.read = true; m.choice = null; m.answered = [];
  useStore.setState({ loaded: true, settings: {}, terminals: [{ id: "t1", status: "running" } as Terminal] });
  agent("your_turn");
});
afterEach(() => { cleanup(); forgetTerminal("t1"); saveKept(`claude:${sid}`, null); });

it("gönderilen istem hemen görünür; dökümdeki satırı gelince tek kalır", async () => {
  row({ role: "user", text: "eski istem" });
  row({ text: "eski yanıt" });
  await open();
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "yeni istem" } });
  fireEvent.keyDown(screen.getByRole("combobox"), { key: "Enter" });
  await wait();
  expect(screen.getAllByText("yeni istem")).toHaveLength(1);
  expect(document.querySelector("[data-pending]")).toBeTruthy();
  row({ role: "user", text: "yeni istem" });
  agent("running");
  await wait();
  expect(screen.getAllByText("yeni istem")).toHaveLength(1);
  expect(document.querySelector("[data-pending]")).toBeNull();
  expect(screen.getByRole("button", { name: /^(?:Durdur|Stop)$/ })).toBeTruthy();
});

it("yalnız açık oturum okunur; arşiv onu tanımıyorsa tam tarama istenir", async () => {
  row({ text: "a" });
  await open();
  expect(m.calls).toEqual(["tek"]);
  m.read = false;
  agent("running");
  await wait();
  expect(m.calls).toEqual(["tek", "tek", "tam"]);
});

it("terminale gidip gelince konuşma bellekten açılır, yalnız yeni satır eklenir", async () => {
  row({ text: "birinci" });
  const first = await open();
  first.unmount();
  row({ text: "ikinci" });
  render(createElement(ChatPane, { terminalId: "t1", onShowTerminal: () => undefined }));
  expect(screen.getByText("birinci")).toBeTruthy(); // istek dönmeden
  await wait();
  expect(screen.getAllByText("birinci")).toHaveLength(1);
  expect(screen.getAllByText("ikinci")).toHaveLength(1);
});

it("izin: terminaldeki seçenekler olduğu gibi; kart belirir belirmez basılamaz, sonra seçilen gider", async () => {
  row({ kind: "tool_call", tool_name: "Bash", tool_input_json: JSON.stringify({ command: "git push\ngit push --tags" }) });
  m.choice = { question: "Do you want to proceed?", options: ["Yes", "No (esc)"], selected: 0, context: null, key: "k1" };
  agent("permission");
  await open();
  const card = screen.getByRole("group", { name: /İzin isteği|Permission request/ });
  expect(card.textContent).toContain("git push --tags"); // komutun tamamı görünür
  const no = within(card).getByRole("button", { name: /No \(esc\)/ }) as HTMLButtonElement;
  expect(no.disabled).toBe(true);
  fireEvent.click(no);
  expect(m.answered).toEqual([]);
  await wait(560);
  fireEvent.click(no);
  fireEvent.click(no);
  await wait();
  expect(m.answered).toEqual([["t1", "k1", 1]]);
});

it("izin sorusu okunamıyorsa düğme çıkmaz, terminale yönlendirir", async () => {
  row({ text: "a" });
  agent("permission");
  await open();
  const card = screen.getByRole("group", { name: /İzin isteği|Permission request/ });
  expect(within(card).getAllByRole("button")).toHaveLength(1);
  expect(card.textContent).toMatch(/terminalde ver|in the terminal/);
});

it("dosya değişikliği kapalıyken de görünür, tıklayınca farkı açılır; hata sayılır", async () => {
  row({ kind: "tool_call", tool_name: "Edit", tool_input_json: JSON.stringify({ file_path: "C:\\kod\\a.ts", old_string: "eski", new_string: "yeni" }) });
  row({ kind: "tool_result", role: "tool", tool_output_text: "ok" });
  row({ kind: "tool_call", tool_name: "Bash", tool_input_json: JSON.stringify({ command: "npm test" }) });
  row({ kind: "tool_result", role: "tool", tool_output_text: "Exit code 1\nboom" });
  await open();
  expect(screen.getByText(/1 hata|1 failed/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /a\.ts/ }));
  const kinds = [...document.querySelectorAll(".chat-diff-line")].map((x) => x.getAttribute("data-kind"));
  expect(kinds).toEqual(["del", "add"]);
});
