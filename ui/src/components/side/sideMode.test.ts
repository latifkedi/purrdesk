// v0.3 sol panel: üç durum, Ctrl+B geçişi, kalıcılık; Worktree sekmesinin kaldırılması ve Görünüm ayarları.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { hashToRoute, routeToHash } from "../../lib/route";
import { FONT_SIZE_KEY, GLASS_KEY, parseFontSize } from "../../lib/theme";
import { inTerminal } from "../../app/useShortcuts";
import { nextOnToggle, parseSideMode, SIDE_MODE_KEY, useSideMode } from "./sideMode";

describe("sol panel durumu", () => {
  it("yalnız üç geçerli değer; bozuk değer yok sayılır", () => {
    expect(parseSideMode("full")).toBe("full");
    expect(parseSideMode("rail")).toBe("rail");
    expect(parseSideMode("hidden")).toBe("hidden");
    for (const bad of ["", "gizli", null, 1, {}]) expect(parseSideMode(bad)).toBeNull();
  });

  it("Ctrl+B gizler; yeniden basınca son görünür duruma (tam ya da ikon) döner", () => {
    expect(nextOnToggle("full", "full")).toBe("hidden");
    expect(nextOnToggle("rail", "rail")).toBe("hidden");
    expect(nextOnToggle("hidden", "rail")).toBe("rail");
    expect(nextOnToggle("hidden", "full")).toBe("full");
  });

  it("depo: ikon → gizle → göster ikon olarak döner; depolama yoksa çökmez", () => {
    const s = useSideMode.getState();
    s.setMode("rail");
    s.toggleHidden();
    expect(useSideMode.getState().mode).toBe("hidden");
    useSideMode.getState().toggleHidden();
    expect(useSideMode.getState().mode).toBe("rail");
    useSideMode.getState().toggleRail();
    expect(useSideMode.getState().mode).toBe("full");
    expect(SIDE_MODE_KEY).toBe("masa.side");
  });

  it("terminal odaktayken Ctrl+B uygulamaya değil terminale kalır (hedef .xterm içinde mi)", () => {
    expect(inTerminal(null)).toBe(false);
    expect(inTerminal({} as EventTarget)).toBe(false);
  });

  it("yerleşim üç durumu ve dar pencerede ikon görünümünü tanımlar; gizli panel odak almaz", () => {
    const layout = readFileSync(new URL("../../design/layout.css", import.meta.url), "utf8");
    expect(layout).toMatch(/\.app\[data-side="rail"\]\s*\{\s*--sw: var\(--side-w-narrow\)/);
    expect(layout).toMatch(/\.app\[data-side="hidden"\]\s*\{\s*--sw: 0px/);
    expect(layout).toMatch(/@media \(max-width: 980px\)\s*\{\s*\.app\[data-side="full"\]/);
    expect(layout).toMatch(/transition: grid-template-columns var\(--dur-side\)/);
    const shell = readFileSync(new URL("../Shell.tsx", import.meta.url), "utf8");
    expect(shell).toMatch(/inert=\{hidden \|\| undefined\}/);
    expect(shell).not.toMatch(/worktree/i);
  });
});

describe("Worktree sekmesi kalktı (madde 9)", () => {
  it("eski #/worktree bağlantıları proje sayfasına ya da Projelere düşer", () => {
    expect(hashToRoute("#/worktree")).toEqual({ view: "projects" });
    expect(hashToRoute("#/worktree/alfa%20proje")).toEqual({ view: "project", projectId: "alfa proje" });
  });
  it("ayarlar sekmesi adreste taşınır; temel adres değişmez", () => {
    expect(hashToRoute("#/ayarlar/gorunum")).toEqual({ view: "settings", sub: "gorunum" });
    expect(routeToHash({ view: "settings", sub: "haber" })).toBe("#/ayarlar");
  });
});

describe("Görünüm ayarları", () => {
  it("yazı boyutu yalnız 14/15/16; geçersiz değer 15", () => {
    expect(parseFontSize(14)).toBe(14);
    expect(parseFontSize("16")).toBe(16);
    for (const bad of [13, 17, "x", null, undefined]) expect(parseFontSize(bad)).toBe(15);
    expect(FONT_SIZE_KEY).toBe("ui_font_size");
    expect(GLASS_KEY).toBe("ui_glass");
  });
});
