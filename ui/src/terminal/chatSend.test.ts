// @vitest-environment jsdom
// Sohbet kutusundan doğrudan gönderim: giden metin ikinci kez gitmez, sonradan yazılan kaybolmaz.
import { createElement } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ sent: [] as string[], finish: [] as (() => void)[] }));
vi.mock("./termPool", () => ({
  pollChoice: () => ({ choice: null, locked: false }), screenAsks: () => false, screenDialog: () => false,
  pinTermInstance: () => undefined,
  sendPromptToTerminal: (_tid: string, text: string) => new Promise((res) => { m.sent.push(text); m.finish.push(() => res("sent")); }),
  interruptTerminal: () => true,
  hasOnlyImage: () => true,
  pasteImageToTerminal: (tid: string) => { noteTerminalInput(tid, "\x1bv"); return true; },
}));
vi.mock("../app/connection", () => ({ client: { request: vi.fn(async () => { throw new Error("yok"); }) } }));

import type { Agent, Terminal } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { ChatPane } from "./ChatPane";
import { forgetTerminal, readDraft } from "./chatView";
import { noteTerminalInput, resetTerminalInput } from "./terminalInput";

const open = () => {
  render(createElement(ChatPane, { terminalId: "t1", onShowTerminal: () => undefined }));
  return screen.getByRole("combobox") as HTMLTextAreaElement;
};
const type = (box: HTMLTextAreaElement, value: string) => fireEvent.change(box, { target: { value } });
const enter = (box: HTMLTextAreaElement) => fireEvent.keyDown(box, { key: "Enter" });
/** Enter terminale yazıldı (ya da yazılamadı): gönderim biter. */
const finish = () => act(async () => { m.finish.shift()?.(); await new Promise((r) => setTimeout(r, 5)); });

beforeEach(() => {
  m.sent.length = m.finish.length = 0;
  useStore.setState({
    loaded: true, settings: {}, terminals: [{ id: "t1", status: "running" } as Terminal],
    agents: [{ session_id: "s1", provider: "claude", state: "your_turn", turns_done: 1, terminal_id: "t1", started_at: 1, updated_at: 1 } as Agent],
  });
});
afterEach(() => { cleanup(); forgetTerminal("t1"); resetTerminalInput(); });

it("Enter'ın hemen ardından yazılan metin kutuda kalır, giden istem onunla yeniden gitmez", async () => {
  const box = open();
  type(box, "testleri koş");
  enter(box);
  type(box, "testleri koş sonra");
  await finish();
  expect(box.value).toBe("sonra");
  expect(readDraft("t1")).toBe("sonra");
});

it("ilk gönderim sürerken ikinci Enter yalnız yeni metni gönderir", async () => {
  const box = open();
  type(box, "bir");
  enter(box);
  type(box, "bir\niki");
  enter(box);
  await finish();
  await finish();
  expect(m.sent).toEqual(["bir", "iki"]);
  expect(box.value).toBe("");
});

it("terminalde yarım yazı varken istem ona sessizce eklenmez; ikinci Enter onaydır", () => {
  noteTerminalInput("t1", "yarım");
  const box = open();
  type(box, "testleri koş");
  enter(box);
  expect(m.sent).toEqual([]);
  expect(box.value).toBe("testleri koş");
  expect(screen.getByText(/göndermediğin metin|unsent text/)).toBeTruthy();
  enter(box);
  expect(m.sent).toEqual(["testleri koş"]);
});

it("sohbetten eklenen görsel yarım yazı sayılmaz: istem ilk Enter'da gider", () => {
  const box = open();
  fireEvent.paste(box);
  type(box, "buna bak");
  enter(box);
  expect(m.sent).toEqual(["buna bak"]);
});
