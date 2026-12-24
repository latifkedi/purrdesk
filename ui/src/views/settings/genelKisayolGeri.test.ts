// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({ request: vi.fn(), invokeShell: vi.fn(() => Promise.resolve()) }));
vi.mock("../../app/connection", () => ({ client: { request: m.request } }));
vi.mock("../../lib/daemon", async (orig) => ({ ...(await orig<object>()), insideTauri: () => true, invokeShell: m.invokeShell }));

import { ShortcutsSection } from "./ShortcutsSection";

afterEach(cleanup);

it("ayar kaydedilemezse genel kısayol da eski hâline döner", async () => {
  m.request.mockRejectedValue(new Error("diske yazılamadı"));
  render(createElement(ShortcutsSection));
  fireEvent.change(screen.getByLabelText("Genel kısayol"), { target: { value: "Win+Alt+P" } });
  expect(await screen.findByText("diske yazılamadı")).toBeTruthy();
  expect(m.invokeShell.mock.calls).toEqual([["genel_kisayol", { combo: "Win+Alt+P" }], ["genel_kisayol", { combo: null }]]);
});
