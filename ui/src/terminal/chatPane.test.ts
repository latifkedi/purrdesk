// @vitest-environment jsdom
// Sohbet görünümü: istem hemen görünür ve dökümde gelince çiftlenmez, terminale gidip gelince konuşma kaybolmaz,
// bütün taramadan önce yalnız açık oturum okunur, izin yanıtı ve araç adımları.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ rows: [] as Record<string, unknown>[], calls: [] as string[], priv: false, asks: false, dialog: false, sent: [] as string[], choice: null as unknown, locked: false, answered: [] as unknown[] }));
vi.mock("./termPool", () => ({
  pinTermInstance: () => undefined, sendPromptToTerminal: async (_id: string, text: string) => { m.sent.push(text); return "sent"; }, screenAsks: () => m.asks || m.dialog, screenDialog: () => m.dialog, interruptTerminal: () => true, hasOnlyImage: () => false,
  pollChoice: () => ({ choice: m.choice, locked: m.locked }), answerChoice: async (...a: unknown[]) => { m.answered.push(a); return "sent"; },
}));
vi.mock("../app/connection", () => ({ client: { request: vi.fn(async (cmd: string, p: Record<string, unknown>) => {
  m.calls.push(cmd);
  if (cmd === "sohbet.canli") {
    if (m.priv) return { found: false, private: true, messages: [], total: 0, more: false };
    const from = p.offset as number;
    return { found: m.rows.length > 0, private: false, messages: m.rows.slice(from, from + (p.limit as number)), total: m.rows.length, more: false };
  }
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
  m.rows = []; m.calls = []; m.priv = false; m.asks = false; m.dialog = false; m.sent = []; m.choice = null; m.locked = false; m.answered = [];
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

it("konuşma ajanın kendi dosyasından okunur: arşiv kapalıyken de görünür, tarama istenmez", async () => {
  useStore.setState({ settings: { sohbet_arsiv_acik: false } });
  row({ text: "arşivsiz yanıt" });
  await open();
  expect(screen.getByText("arşivsiz yanıt")).toBeTruthy();
  expect(new Set(m.calls)).toEqual(new Set(["sohbet.canli"]));
});

it("ilk istemden önce dosya yoktur: boş ekran yerine yazılabilir kutu", async () => {
  await open();
  expect(screen.getByText(/henüz mesaj yok|No messages in this session/)).toBeTruthy();
  expect((screen.getByRole("combobox") as HTMLTextAreaElement).disabled).toBe(false);
});

it("özel klasördeki konuşma gösterilmez, nedeni yazar", async () => {
  m.priv = true;
  await open();
  expect(screen.getByText(/Bu klasör özel|This folder is private/)).toBeTruthy();
});

it("oturumu henüz bilinmeyen Claude'a yazılabilir; açılış sorusu ekrandayken istem gitmez", async () => {
  useStore.setState({ agents: [], terminals: [{ id: "t1", status: "running", agent: "claude" } as Terminal] });
  await open();
  const input = screen.getByRole("combobox") as HTMLTextAreaElement;
  expect(input.disabled).toBe(false);
  m.asks = true;
  fireEvent.change(input, { target: { value: "merhaba" } });
  fireEvent.keyDown(input, { key: "Enter" });
  await wait();
  expect(m.sent).toEqual([]);
  expect(screen.getByText(/önce onu yanıtla|answer it first/)).toBeTruthy();
  m.asks = false;
  fireEvent.keyDown(input, { key: "Enter" });
  await wait();
  expect(m.sent).toEqual(["merhaba"]);
  expect(screen.getByText("merhaba")).toBeTruthy(); // oturum tanınana dek de konuşmada görünür
  row({ role: "user", text: "merhaba" });
  row({ text: "selam" });
  agent("your_turn");
  await wait();
  expect(screen.getAllByText("merhaba")).toHaveLength(1);
  expect(screen.getByText("selam")).toBeTruthy();
});

it("ajan yoksa nedeni ve ne yapılacağı yazar; düğme Claude'u aynı terminalde açar", async () => {
  useStore.setState({ agents: [] });
  await open();
  expect((screen.getByRole("combobox") as HTMLTextAreaElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: /^(?:Claude'u aç|Open Claude)$/ }));
  await wait();
  expect(m.sent).toEqual(["claude"]);
});

it("biten oturumda istem kabuğa gitmez; yeni açılan ajan bir süre sonra yazılabilir olur", async () => {
  useStore.setState({ terminals: [{ id: "t1", status: "running", agent: "claude" } as Terminal],
    agents: [{ session_id: sid, provider: "claude", state: "interrupted", turns_done: 1, terminal_id: "t1", started_at: 1, updated_at: Date.now() - 7900 } as Agent] });
  await open();
  const input = () => screen.getByRole("combobox") as HTMLTextAreaElement;
  expect(input().disabled).toBe(true); // süreç listesi henüz eski olabilir
  await wait(200);
  expect(input().disabled).toBe(false);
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
  m.choice = { question: "Do you want to proceed?", options: ["Yes", "No (esc)"], selected: 0, context: ["git push", "git push --tags"], key: "k1" };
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
  expect(m.answered).toEqual([["t1", "k1", 1, false]]);
});

it("izin: isteğin kendisi ekranda görünmüyorsa ya da yanıt işleniyorsa onay düğmesi basılamaz", async () => {
  row({ kind: "tool_call", tool_name: "Bash", tool_input_json: JSON.stringify({ command: "git push" }) });
  m.choice = { question: "Do you want to proceed?", options: ["Yes", "No (esc)"], selected: 0, context: null, key: "k1" };
  agent("permission");
  await open();
  const card = () => screen.getByRole("group", { name: /İzin isteği|Permission request/ });
  expect(within(card()).queryByRole("button", { name: /Yes/ })).toBeNull();
  expect(card().textContent).toMatch(/sığmıyor|does not fit/);
  m.choice = { question: "Do you want to proceed?", options: ["Yes", "No (esc)"], selected: 0, context: ["git push"], key: "k2" };
  m.locked = true;
  await wait(500);
  await wait(600);
  const yes = within(card()).getByRole("button", { name: /Yes/ }) as HTMLButtonElement;
  expect(yes.disabled).toBe(true);
  fireEvent.click(yes);
  expect(m.answered).toEqual([]);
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

it("ajanın kendi sorusu (AskUserQuestion) çalışırken de yanıtlanır; yazı isteyen seçenek terminale götürür", async () => {
  row({ kind: "tool_call", tool_name: "AskUserQuestion", tool_input_json: JSON.stringify({ questions: [{ question: "Hangi veritabanı?", options: [] }] }) });
  agent("tool");
  const toTerminal = vi.fn();
  render(createElement(ChatPane, { terminalId: "t1", onShowTerminal: toTerminal }));
  await wait();
  expect(screen.queryByRole("group", { name: /Ajanın sorusu|Question from/ })).toBeNull(); // ekranda soru okunmadan kart yok
  expect(screen.getAllByText(/Hangi veritabanı\?/).length).toBeGreaterThan(0);
  m.choice = { question: "Hangi veritabanı?", options: ["SQLite", "Type something."], selected: 0, context: null, key: "k2" };
  await wait(500);
  await wait(600); // act içindeki durum değişikliği çıkışta çizilir: basılabilirlik süresi ondan sonra başlar
  const card = screen.getByRole("group", { name: /Ajanın sorusu|Question from/ });
  fireEvent.click(within(card).getByRole("button", { name: /Type something/ }));
  expect(toTerminal).toHaveBeenCalledTimes(1);
  expect(m.answered).toEqual([]);
  fireEvent.click(within(card).getByRole("button", { name: /SQLite/ }));
  await wait();
  expect(m.answered).toEqual([["t1", "k2", 0, true]]);
});

it("arama konuşmayı süzmez, eşleşmeler arasında gezer", async () => {
  row({ role: "user", text: "ayraç bozuk" });
  row({ text: "bakıyorum" });
  row({ text: "AYRAÇ düzeldi" });
  await open();
  fireEvent.click(screen.getByRole("button", { name: /Sohbette ara|Search the chat/ }));
  const box = screen.getByRole("searchbox");
  fireEvent.change(box, { target: { value: "ayraç" } });
  const hit = () => document.querySelector("[data-hit]")?.getAttribute("data-idx");
  expect(document.querySelectorAll(".chat-msg")).toHaveLength(3);
  expect(hit()).toBe("2"); // en yenisinden başlar
  fireEvent.keyDown(box, { key: "Enter" });
  expect(hit()).toBe("0");
  fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
  expect(hit()).toBe("2");
  fireEvent.change(box, { target: { value: "yokböyle" } });
  expect(hit()).toBeUndefined();
  expect(screen.getByText(/eşleşme yok|no matches/)).toBeTruthy();
});

it("onaya sunulan plan okunur metin olarak görünür", async () => {
  row({ kind: "tool_call", tool_name: "ExitPlanMode", tool_input_json: JSON.stringify({ plan: "## Plan\n1. Önce **test**" }) });
  await open();
  expect(screen.getByRole("heading", { name: "Plan" })).toBeTruthy();
  expect(screen.getByText("test").tagName).toBe("STRONG");
});

it("ajan boştayken terminalde açık pencere sohbette belli olur; okunan seçenekler buradan yanıtlanır", async () => {
  row({ text: "yanıt" });
  m.dialog = true;
  await open();
  await wait(1000);
  expect(screen.getByText(/açık bir sorusu ya da penceresi|has a question or window open/)).toBeTruthy();
  m.choice = { question: "Hangi renk olsun?", options: ["Siyah", "Beyaz"], selected: 0, context: null, seen: "", key: "renk" };
  await wait(450);
  await wait(550);
  fireEvent.click(screen.getByRole("button", { name: /Beyaz/ }));
  expect(m.answered).toEqual([["t1", "renk", 1, true]]);
  m.dialog = false;
  await wait(450);
  expect(screen.queryByText("Hangi renk olsun?")).toBeNull(); // ekranda kalan eski liste soru sayılmaz
});

it("yeni açılan Claude terminalinde ajan görünene kadar 'ajan yok' denmez", async () => {
  useStore.setState({ agents: [], terminals: [{ id: "t1", status: "running", profile: "claude", started_at: Date.now() } as Terminal] });
  await open();
  expect(screen.getByText(/Ajan açılıyor|agent is starting/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Claude'u aç|Open Claude/ })).toBeNull();
  cleanup();
  useStore.setState({ terminals: [{ id: "t1", status: "running", profile: "claude", started_at: Date.now() - 60_000 } as Terminal] });
  await open();
  expect(screen.getByRole("button", { name: /Claude'u aç|Open Claude/ })).toBeTruthy();
});
