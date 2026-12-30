import { afterEach, describe, expect, it } from "vitest";
import { faviconFor, forgetFavicons, isFaviconData, rememberFavicon } from "./favicons";
import { getSearchEngine, isLoopbackUrl, isSearchInput, resolveAddressInput } from "./search";
import { buildSuggestions, shortUrl } from "./suggest";

describe("adres çubuğu: arama mı adres mi", () => {
  it.each([
    ["vite nedir", true], ["react", true], ["3.14", true], ["1,5 kaç eder", true], ["?ornek.com", true], ["site:github.com tauri", true],
    ["C++ vector", true], ["not: süt al", true],
    ["ornek.com", false], ["ornek.com/yol?x=1", false], ["https://ornek.com", false], ["ornek.com:8080", false], ["localhost", false],
    ["localhost:5173/x", false], ["127.0.0.1", false], ["[::1]", false], ["javascript:alert(1)", false], ["ms-settings:about", false],
    ["file:///C:/a.txt", false], ["C:\\Users\\a b", false], ["/etc/passwd", false], ["ali:gizli@ornek.com", false], ["", false], ["?", false],
  ])("%s → %s", (raw, want) => expect(isSearchInput(raw)).toBe(want));

  it("arama seçili motora gider; yerel yol ve kimlik bilgisi hiçbir zaman arama adresine dönüşmez", () => {
    expect(resolveAddressInput("ağaç & çiçek", {})).toEqual({ ok: true, url: "https://www.google.com/search?q=a%C4%9Fa%C3%A7%20%26%20%C3%A7i%C3%A7ek" });
    expect(resolveAddressInput("? ornek.com", { browser_search_engine: "duckduckgo" })).toEqual({ ok: true, url: "https://duckduckgo.com/?q=ornek.com" });
    expect(getSearchEngine({ browser_search_engine: "uydurma" }).id).toBe("google");
    for (const bad of ["C:\\Users\\ozel notlar", "ozel/gunluk notlar.md", "ali:gizli@ornek.com", "file:///x y", "javascript:alert(1)"]) {
      const res = resolveAddressInput(bad, {});
      expect(res.ok, bad).toBe(false);
    }
    expect(resolveAddressInput("ornek.com", {})).toEqual({ ok: true, url: "https://ornek.com" });
  });

  it("bu bilgisayarın adresleri tanınır", () => {
    for (const u of ["http://localhost:5173/", "localhost:3000", "http://127.0.0.1:8000", "http://[::1]:80", "http://0.0.0.0:4000"]) expect(isLoopbackUrl(u), u).toBe(true);
    for (const u of ["https://localhost.ornek.com", "ornek.com", "http://192.168.1.1"]) expect(isLoopbackUrl(u), u).toBe(false);
  });
});

describe("öneriler", () => {
  const tabs = [{ id: "p1", url: "https://react.dev/x", title: "useMemo – React" }, { id: "p2", url: "https://github.com/a", title: "Depo" }];
  const visits = [
    { url: "https://react.dev/reference", title: "React Reference" }, { url: "https://docs.rs/tauri", title: "tauri - Rust" },
    { url: "https://www.ege.edu.tr/duyurular", title: "Işık ve Çözüm Duyuruları" }, { url: "https://react.dev/x", title: "useMemo – React" },
  ];
  it("kelimede ilk satır arama, sonra açık sekme, sonra geçmiş; aynı adres bir kez", () => {
    const out = buildSuggestions("react", tabs, visits, "p2");
    expect(out.map((s) => s.kind)).toEqual(["search", "tab", "visit"]);
    expect(out[1]).toMatchObject({ tabId: "p1" });
    expect(out[2]).toMatchObject({ url: "https://react.dev/reference" });
  });
  it("adreste ilk satır adrese git; bulunduğun sekme önerilmez; aynı adres tekrar etmez", () => {
    expect(buildSuggestions("docs.rs/tauri", tabs, visits, "p2").map((s) => s.kind)).toEqual(["go"]);
    expect(buildSuggestions("github", tabs, visits, "p2").map((s) => s.kind)).toEqual(["search"]);
  });
  it("Türkçe harfler ve birden çok kelime eşleşir; eşleşmeyen kelime satırı düşürür", () => {
    expect(buildSuggestions("isik cozum", [], visits).some((s) => s.kind === "visit" && s.url.includes("ege.edu.tr"))).toBe(true);
    expect(buildSuggestions("isik yok", [], visits).map((s) => s.kind)).toEqual(["search"]);
    expect(buildSuggestions("  ", tabs, visits)).toEqual([]);
  });
  it("kısa gösterim", () => expect(shortUrl("https://www.ornek.com/")).toBe("ornek.com"));
});

describe("site simgeleri", () => {
  afterEach(forgetFavicons);
  it("yalnız PNG veri adresi kabul edilir; alan adına göre hatırlanır", () => {
    const png = "data:image/png;base64,iVBORw0KGgphYmM=";
    for (const bad of ["https://ornek.com/f.png", "data:image/svg+xml;base64,AAAA", "javascript:1", "", null, `${png}" onerror="x`]) expect(isFaviconData(bad)).toBe(false);
    rememberFavicon("https://ornek.com/a", png);
    rememberFavicon("https://kotu.com", "https://kotu.com/f.png");
    expect(faviconFor("https://ornek.com/b?x=1")).toBe(png);
    expect(faviconFor("https://kotu.com")).toBeNull();
  });
});
