// Kullanıcı başına port: dış bağlantı denetimi sabit 8770'in yanında bağlı daemon'un gerçek portunu da reddeder.
import { afterEach, describe, expect, it } from "vitest";
import { getDaemonInfo, isSafeHttpUrl } from "./daemon";

afterEach(() => {
  delete (globalThis as { window?: unknown }).window;
});

describe("gerçek daemon portu", () => {
  it("daemon_info'dan gelen port dış adreste reddedilir; eski 8770 hep reddedilir", async () => {
    expect(isSafeHttpUrl("https://example.com:38517/")).toBe(true);
    (globalThis as { window?: unknown }).window = {
      __TAURI_INTERNALS__: { invoke: async () => ({ port: 38517, token: "t" }) },
    };
    expect(await getDaemonInfo()).toEqual({ port: 38517, token: "t" });
    expect(isSafeHttpUrl("https://example.com:38517/")).toBe(false);
    expect(isSafeHttpUrl("https://example.com:38518/")).toBe(true);
    expect(isSafeHttpUrl("https://example.com:8770/")).toBe(false);
  });
});
