// @vitest-environment jsdom
// Dil değişimi pencereyi yeniler: sırada istem varken önce sorulur, yoksa yazılan istemler sessizce giderdi.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ choose: vi.fn() }));
vi.mock("../../lib/dil", async (asil) => ({ ...await asil<typeof import("../../lib/dil")>(), chooseLang: m.choose }));
const { PreferencesSection } = await import("./PreferencesSection");
const { usePromptQueue } = await import("../../terminal/promptQueue");
const { uiLang } = await import("../../lib/dil");
const { useLimitWait } = await import("../../terminal/limitWait");
afterEach(() => { cleanup(); m.choose.mockClear(); usePromptQueue.setState({ queues: {} }); useLimitWait.setState({ waits: {} }); });

const oteki = uiLang() === "en" ? "Türkçe" : "English";
const sec = (name: string | RegExp) => fireEvent.click(screen.getByText(name));

it("sırada istem varken dil onaysız değişmez", () => {
  usePromptQueue.setState({ queues: { t1: { items: [{ id: 1, text: "a" }, { id: 2, text: "b" }], sessionId: null, turns: 0, held: null, editing: null } } });
  render(createElement(PreferencesSection, { part: "gorunum" }));
  sec(oteki);
  expect(m.choose).not.toHaveBeenCalled();
  expect(screen.getByRole("alert").textContent).toMatch(/2 (istem|queued)/);
  sec(/^(Vazgeç|Cancel)$/);
  expect(screen.queryByRole("alert")).toBeNull();
  sec(oteki);
  sec(/^(Yine de değiştir|Change anyway)$/);
  expect(m.choose).toHaveBeenCalledTimes(1);
});

it("sıra boşken dil hemen değişir", () => {
  render(createElement(PreferencesSection, { part: "gorunum" }));
  sec(oteki);
  expect(m.choose).toHaveBeenCalledTimes(1);
});

it("limitin sıfırlanmasını bekleyen oturum varken de sorulur", () => {
  useLimitWait.setState({ waits: { t1: { problem: null } as never } });
  render(createElement(PreferencesSection, { part: "gorunum" }));
  sec(oteki);
  expect(m.choose).not.toHaveBeenCalled();
  expect(screen.getByRole("alert").textContent).toMatch(/1 (oturum|session)/);
});
