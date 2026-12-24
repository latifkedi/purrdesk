import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ControlClient } from "./socket";

class SahteSoket {
  static OPEN = 1;
  readyState = 1;
  onopen?: () => void;
  onmessage?: () => void;
  onclose?: () => void;
  send = vi.fn();
  close = vi.fn();
}

beforeEach(() => { vi.useFakeTimers(); vi.stubGlobal("WebSocket", SahteSoket); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it("büyük dosya okuyan işlerde 10 saniyede yanıt gelmedi denmez; öteki komutlarda sınır aynı", async () => {
  const client = new ControlClient(async () => ({ port: 1, token: "x" }) as never, { onState: vi.fn(), onSnapshot: vi.fn(), onEvent: vi.fn() });
  client.start();
  await vi.advanceTimersByTimeAsync(0);
  const kisa = vi.fn();
  const uzun = vi.fn();
  client.request("sohbet.durum", {}).catch(kisa);
  client.request("sohbet.export", { id: "claude:1", format: "md", out_dir: "" } as never).catch(uzun);
  await vi.advanceTimersByTimeAsync(10_001);
  expect(kisa).toHaveBeenCalledOnce();
  expect(uzun).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(110_000);
  expect(uzun).toHaveBeenCalledOnce();
  client.stop();
});
