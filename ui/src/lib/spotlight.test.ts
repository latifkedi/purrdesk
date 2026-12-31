// v3 imleç ışığı: konum hesabı ve dinleyicinin kurulup sökülmesi.
import { describe, expect, it, vi } from "vitest";
import { SPOT_SELECTOR, spotPosition, startSpotlight } from "./spotlight";

describe("imleç ışığı", () => {
  it("konumu kartın sol üst köşesine göre tam piksel verir", () => {
    expect(spotPosition({ left: 100, top: 40 }, 160.4, 90.6)).toEqual({ mx: "60px", my: "51px" });
  });

  it("yalnız kart sınıflarını hedefler", () => {
    expect(SPOT_SELECTOR.split(",").map((s) => s.trim())).toEqual([".home-card", ".box", ".card", ".launch-box", ".usage-card", ".strip-slot"]);
  });

  it("belgeye tek dinleyici ekler ve söker", () => {
    const add = vi.fn();
    const remove = vi.fn();
    const doc = { addEventListener: add, removeEventListener: remove, documentElement: { dataset: {} } } as unknown as Document;
    const stop = startSpotlight(doc);
    expect(add).toHaveBeenCalledWith("pointermove", expect.any(Function), { passive: true });
    stop();
    expect(remove).toHaveBeenCalledWith("pointermove", add.mock.calls[0][1]);
  });
});
