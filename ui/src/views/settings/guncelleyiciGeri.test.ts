// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const act = vi.hoisted(() => ({
  checkAppUpdate: vi.fn(), installAppUpdate: vi.fn(), setAutoUpdateCheck: vi.fn(() => Promise.resolve()), setUpdaterChannel: vi.fn(() => Promise.resolve()),
}));
vi.mock("../../app/actions/updaterActions", () => act);
vi.mock("../../app/connection", () => ({ client: { request: vi.fn(() => Promise.resolve({})) } }));
vi.mock("../../lib/daemon", async (orig) => ({ ...(await orig<object>()), insideTauri: () => true }));

import { TR } from "../../metin/tr";
import { usePromptQueue } from "../../terminal/promptQueue";
import { AppLogsSection } from "./AppLogsSection";

const T = TR.guncelleme;
beforeEach(() => {
  act.installAppUpdate.mockClear();
  act.checkAppUpdate.mockResolvedValue({ configured: true, available: true, current_version: "0.7.4", version: "0.7.5", channel: "stable" });
  act.installAppUpdate.mockResolvedValue({ installed: false, version: null, daemon_stopped: false });
});
afterEach(cleanup);

async function bul() {
  render(createElement(AppLogsSection));
  fireEvent.click(screen.getByText(T.denetle));
  return screen.findByText(T.indirVeKur);
}

it("kurulacak sürüm kalmamışsa düğme bunu söyler", async () => {
  fireEvent.click(await bul());
  expect(await screen.findByText(T.kurulacakYok)).toBeTruthy();
  expect(screen.queryByText(T.indirVeKur)).toBeNull();
});

it("kanal değişince önceki kanalın sürümü kurulamaz", async () => {
  await bul();
  fireEvent.click(screen.getByText(T.kanalOnizleme));
  expect(screen.queryByText(T.indirVeKur)).toBeNull();
  expect(act.setUpdaterChannel).toHaveBeenCalledWith("preview");
});

it("bekleyen istem varken kurulum önce sorar", async () => {
  usePromptQueue.setState({ queues: { t1: { items: [{ id: 1, text: "a" }], sessionId: null, turns: 0, held: null, editing: null } } });
  try {
    fireEvent.click(await bul());
    const onay = await screen.findByText("Yine de kur");
    expect(screen.getByText("Sırada bekleyen 1 istem silinir.")).toBeTruthy();
    expect(act.installAppUpdate).not.toHaveBeenCalled();
    fireEvent.click(onay);
    expect(act.installAppUpdate).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(T.kurulacakYok)).toBeTruthy();
  } finally {
    usePromptQueue.setState({ queues: {} });
  }
});
