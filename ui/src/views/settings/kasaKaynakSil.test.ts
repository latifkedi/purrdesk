// @vitest-environment jsdom
// İçe aktarılan şifre dosyasını silme önerisi: kasa kilitlenip açılınca kaybolmaz, arayüz dilinde yazılır.
import { act, createElement } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { KasaStatus } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";

const eylem = vi.hoisted(() => ({
  kasaImport: vi.fn(async () => ({ added: 1, secure_delete_hint: "DAEMON-HAM-METIN" })),
  kasaDeleteSource: vi.fn(async () => undefined),
}));
vi.mock("../../app/actions/kasaActions", async (orig) => ({
  ...(await orig<Record<string, unknown>>()), ...eylem,
  kasaList: async () => ({ entries: [], total: 0, approvals: [] }),
  kasaStatus: async () => null,
}));

const { KasaSection } = await import("./KasaSection");

const st = (patch: Partial<KasaStatus> = {}): KasaStatus => ({
  exists: true, unlocked: true, entry_count: 1, remembered: false, idle_minutes: 15, clipboard_seconds: 20,
  locks_at: 1_000_000, retry_after_ms: 0, recovered: false, rollback: false, source_pending: true, ...patch,
});
const flush = () => act(async () => { await Promise.resolve(); });
afterEach(() => cleanup());

it("kilitlenip açılan kasada silme önerisi durur ve aynı dosyayı siler", async () => {
  useStore.setState({ kasa: st({ source_pending: false }), conn: "online" });
  render(createElement(KasaSection));
  fireEvent.change(screen.getByLabelText("Dışa aktarım dosyasının yolu"), { target: { value: "D:/bw.json" } });
  fireEvent.click(screen.getByRole("button", { name: "İçe aktar" }));
  await flush();
  act(() => useStore.setState({ kasa: st() }));
  expect(screen.getByText("D:/bw.json")).toBeTruthy();
  expect(screen.queryByText("DAEMON-HAM-METIN")).toBeNull();

  act(() => useStore.setState({ kasa: st({ unlocked: false }) }));
  expect(screen.queryByText("D:/bw.json")).toBeNull();
  act(() => useStore.setState({ kasa: st() }));
  expect(screen.getByText("D:/bw.json")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Dosyayı güvenli sil" }));
  await flush();
  expect(eylem.kasaDeleteSource).toHaveBeenCalledWith("D:/bw.json");
  cleanup();
  render(createElement(KasaSection));
  expect(screen.queryByText("D:/bw.json")).toBeNull();
});
