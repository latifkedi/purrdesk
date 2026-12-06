import { describe, expect, it } from "vitest";
import { backoffDelay } from "./socket";
import { isStarting, STARTUP_GRACE_MS } from "./startup";

describe("isStarting", () => {
  it("Tauri'de ilk saniyelerde daemon yok -> hata değil başlatılıyor", () => {
    expect(isStarting("offline", false, 2_000, true)).toBe(true);
    expect(isStarting("connecting", false, 0, true)).toBe(true);
  });
  it("süre dolunca gerçek hata ekranı", () => {
    expect(isStarting("offline", false, STARTUP_GRACE_MS, true)).toBe(false);
  });
  it("tarayıcıda (geliştirme/test) hata hemen görünür", () => {
    expect(isStarting("offline", false, 1_000, false)).toBe(false);
  });
  it("kimlik/sürüm hataları beklenmez", () => {
    expect(isStarting("unauthorized", false, 1_000, true)).toBe(false);
    expect(isStarting("mismatch", false, 1_000, true)).toBe(false);
  });
  it("bir kez bağlanıldıysa sonraki kopma başlatılıyor sayılmaz", () => {
    expect(isStarting("offline", true, 1_000, true)).toBe(false);
    expect(isStarting("connecting", true, 1_000, true)).toBe(false);
  });
  it("yeniden deneme geri çekilir ve 5 sn'de durur (30 sn'de ~8 deneme)", () => {
    let t = 0, n = 0;
    while (t < 30_000) { t += backoffDelay(n++); }
    expect(n).toBeGreaterThanOrEqual(7);
    expect(backoffDelay(50)).toBe(5000);
  });
});
