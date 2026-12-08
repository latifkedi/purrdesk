// Paket A: Ayarlar > Sürüm (derleme anı bilgisi, daemon sürümü, panoya kopyalama; Tauri'siz çökmez).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BUILD, UNKNOWN, copyText, formatBuildDate, versionText } from "./buildInfo";
import { VersionRowView } from "../views/settings/Settings";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("derleme bilgisi", () => {
  it("vite define ile gömülür: sürüm tauri.conf.json'dan, commit kısa hash ya da bilinmiyor", () => {
    expect(BUILD.version).toMatch(/^\d+\.\d+\.\d+/);
    expect(BUILD.commit === UNKNOWN || /^[0-9a-f]{4,40}$/.test(BUILD.commit)).toBe(true);
    expect(Number.isNaN(new Date(BUILD.date).getTime())).toBe(false);
  });
  it("tarih biçimi; bozuk tarih olduğu gibi kalır", () => {
    expect(formatBuildDate(new Date(2026, 10, 24, 9, 5).toISOString())).toBe("24.11.2026 09:05");
    expect(formatBuildDate(UNKNOWN)).toBe(UNKNOWN);
    expect(formatBuildDate("çöp")).toBe("çöp");
  });
  it("kopyalanan metin daemon bağlantı yokken de anlamlı", () => {
    const b = { version: "0.1.0", commit: "abc1234", date: UNKNOWN };
    expect(versionText(b, null)).toBe("Purrdesk 0.1.0 (abc1234) · derleme bilinmiyor · daemon bağlantı yok");
    expect(versionText(b, { daemon: "0.1.0", protocol: 1 })).toContain("daemon 0.1.0 · protokol 1");
  });
});

describe("panoya kopyalama", () => {
  it("Clipboard API varsa onu kullanır", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    await expect(copyText("x")).resolves.toBe(true);
    expect(writeText).toHaveBeenCalledWith("x");
  });
  it("Clipboard yok ve document yok (Tauri'siz, düğümde): çökmez, false döner", async () => {
    vi.stubGlobal("navigator", {});
    await expect(copyText("x")).resolves.toBe(false);
  });
  it("Clipboard reddederse yedek yol denenir, o da yoksa false", async () => {
    vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockRejectedValue(new Error("izin yok")) } });
    await expect(copyText("x")).resolves.toBe(false);
  });
});

describe("Ayarlar sürüm satırı", () => {
  it("bağlanmadan önce daemon 'bağlantı yok', bağlanınca sürüm ve protokol", () => {
    expect(renderToStaticMarkup(createElement(VersionRowView, { daemon: null }))).toContain("bağlantı yok");
    const html = renderToStaticMarkup(createElement(VersionRowView, { daemon: { daemon: "0.1.0", protocol: 1 } }));
    expect(html).toContain("0.1.0 · protokol 1");
    expect(html).toContain(BUILD.version);
    expect(html).toContain("Kopyala");
  });
});
