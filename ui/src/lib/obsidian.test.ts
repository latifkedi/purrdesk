import { describe, expect, it } from "vitest";
import { obsidianErrorText, projectNote, projectNoteName, safeCardPath, vaultFolderName } from "./obsidian";

describe("obsidian yardımcıları", () => {
  it("vault klasör adı: Türkçe, boşluklu, sondaki ayraçlı", () => {
    expect(vaultFolderName("C:\\Notlar\\Çağrı Defteri")).toBe("Çağrı Defteri");
    expect(vaultFolderName("C:/Notlar/Şifreli Kasa/")).toBe("Şifreli Kasa");
    expect(vaultFolderName("D:\\")).toBe("");
    expect(vaultFolderName("")).toBe("");
    expect(vaultFolderName(undefined)).toBe("");
  });
  it("kart adı yol ayırıcı içeremez", () => {
    expect(projectNoteName(" Masa ")).toBe("Masa");
    expect(projectNoteName("Ornek Studyo")).toBe("Ornek Studyo");
    expect(projectNoteName("a/b")).toBeNull();
    expect(projectNoteName("a\\b")).toBeNull();
    expect(projectNoteName("")).toBeNull();
  });
  it("kart yolu protokolden: Türkçe/boşluklu yol kullanılır, süzgeçten geçmeyen yolda not adına düşer", () => {
    expect(projectNote({ name: "Masa", card_path: "projeler/Masa/Masa" })).toBe("projeler/Masa/Masa");
    expect(projectNote({ name: "Şef Masası", card_path: "projeler/Şef Masası/Şef Masası" })).toBe("projeler/Şef Masası/Şef Masası");
    expect(projectNote({ name: "Masa" })).toBe("Masa"); // eski daemon: alan yok
    expect(projectNote({ name: "Masa", card_path: null })).toBe("Masa");
    for (const bad of ["ozel/x", "projeler/Özel/x", "a/.depolar/b", "../x", "a/../b", "/mutlak", "C:/x", "a\\b",
      "a//b", "a/ b", "ozel./x", "a\u0000b", "x".repeat(501)]) {
      expect(safeCardPath(bad)).toBeNull();
      expect(projectNote({ name: "Masa", card_path: bad })).toBe("Masa");
    }
    expect(safeCardPath("projeler/ozel-notlar/x")).toBe("projeler/ozel-notlar/x");
  });
  it("kurulu değil hatası indirme önerir", () => {
    expect(obsidianErrorText("OBSIDIAN_YOK").missing).toBe(true);
    expect(obsidianErrorText("Geçersiz not yolu")).toEqual({ text: "Geçersiz not yolu", missing: false });
  });
});
