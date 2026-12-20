// v3: İngilizce dil seçeneği. Kayıt yoksa Türkçe; "en" seçilince TR vekili İngilizce döndürür.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LANG_KEY, applyDocumentLang, chooseLang, resolveLang, t, uiLang } from "./dil";
import { TR, TR_METIN } from "../metin/tr";
import { TR_EN } from "../metin/tr.en";
import { kasaLang } from "../metin/kasa";
import { tanilamaLang } from "../metin/tanilama";

const mem = new Map<string, string>();
const fakeStorage = {
  getItem: (k: string) => mem.get(k) ?? null,
  setItem: (k: string, v: string) => { mem.set(k, v); },
  removeItem: (k: string) => { mem.delete(k); },
};
beforeEach(() => {
  vi.stubGlobal("window", { localStorage: fakeStorage, location: { reload: () => {} } });
  vi.stubGlobal("document", { documentElement: { lang: "tr" } });
});
afterEach(() => { mem.delete(LANG_KEY); vi.unstubAllGlobals(); });

describe("arayüz dili", () => {
  it("kayıt yoksa Türkçe (eski davranış)", () => {
    expect(uiLang()).toBe("tr");
    expect(TR.ayarlar.baslik).toBe("Ayarlar");
    expect(t("Kapat", "Close")).toBe("Kapat");
  });

  it("English seçilince metinler İngilizce, html lang en", () => {
    const reload = vi.fn();
    expect(chooseLang("en", reload)).toBe(true);
    expect(reload).toHaveBeenCalledOnce();
    expect(uiLang()).toBe("en");
    expect(TR.ayarlar.baslik).toBe("Settings");
    expect(TR.terminal.seciliBilgi(2)).toBe("2 tabs selected");
    expect(t("Kapat", "Close")).toBe("Close");
    expect(applyDocumentLang()).toBe("en");
    expect(document.documentElement.lang).toBe("en");
    expect(kasaLang()).toBe("en");
    expect(tanilamaLang()).toBe("en");
  });

  it("aynı dil yeniden seçilince pencere yenilenmez", () => {
    const reload = vi.fn();
    expect(chooseLang("tr", reload)).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it("sistem tercihi işletim sistemi dilini izler", () => {
    expect(["tr", "en"]).toContain(resolveLang("system"));
    expect(resolveLang(null)).toBe("tr");
  });

  it("İngilizce karşılık her bölümü kapsar ve vault veri sözcükleri Türkçe kalır", () => {
    for (const k of Object.keys(TR_METIN)) expect(TR_EN).toHaveProperty(k);
    expect(TR_EN.yazma.durumlar).toEqual(TR_METIN.yazma.durumlar);
    expect(TR_EN.tanisma).toBeTruthy();
  });
});
