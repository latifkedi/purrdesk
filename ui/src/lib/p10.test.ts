import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { hasLiveWorker, hasStaleWorker, sortProjects } from "./projects";
import type { Project } from "./protocol.gen";
import { readUiState, toUiState, UI_STATE_KEY } from "./route";

const mkProject = (id: string, over: Partial<Project> = {}): Project => ({
  id,
  name: id,
  status: "aktif",
  phase: null,
  next_action: null,
  updated: "2026-11-12",
  folder: null,
  workers: [],
  ...over,
});

const NOW = Date.parse("2026-11-14T12:00:00Z");

describe("sortProjects", () => {
  it("boş listeyi ve 300 projeyi hatasız sıralar", () => {
    expect(sortProjects([], {}, NOW)).toEqual([]);
    const many = Array.from({ length: 300 }, (_, i) =>
      mkProject(`p-${String(i).padStart(3, "0")}`, {
        updated: i % 2 === 0 ? "2026-11-13" : "2026-10-01",
        status: i % 5 === 0 ? "fikir" : "aktif",
        workers: i === 299 ? [{ text: "claude · x", stale: false }] : [],
      }),
    );
    const out = sortProjects(many, {}, NOW);
    expect(out).toHaveLength(300);
    expect(out[0].id).toBe("p-299");
  });

  it("etkinleri önce, canlı çalışanları en başa, sonra güncellenene göre sıralar", () => {
    const items = [
      mkProject("pasif-yeni", { status: "pasif", updated: "2026-11-14" }),
      mkProject("aktif-eski", { updated: "2026-11-05" }),
      mkProject("aktif-canli", { updated: "2026-11-01", workers: [{ text: "agy · iş", stale: false }] }),
      mkProject("aktif-bayat", { updated: "2026-11-13", workers: [{ text: "eski · iş", stale: true }] }),
    ];
    const ids = sortProjects(items, {}, NOW).map((p) => p.id);
    expect(ids).toEqual(["aktif-canli", "aktif-bayat", "aktif-eski", "pasif-yeni"]);
  });

  it("bayat ve canlı çalışan yardımcılarını doğru ayırır", () => {
    const p = mkProject("x", {
      workers: [
        { text: "eski", stale: true },
        { text: "yeni", stale: false },
      ],
    });
    expect(hasLiveWorker(p)).toBe(true);
    expect(hasStaleWorker(p)).toBe(true);
    expect(hasLiveWorker(mkProject("y", { workers: [{ text: "eski", stale: true }] }))).toBe(false);
  });
});

describe("ui_state kalıcılığı", () => {
  it("geçerli proje ve görünümü geri yükler", () => {
    const saved = toUiState({ view: "project", projectId: "masa", panelId: null });
    expect(readUiState({ [UI_STATE_KEY]: saved }, ["masa", "diger"])).toEqual({
      view: "project",
      projectId: "masa",
      panelId: null,
    });
  });

  it("silinmiş proje durumunda Projeler listesine düşer", () => {
    const res = readUiState({ [UI_STATE_KEY]: { view: "project", projectId: "yok", panelId: null } }, ["masa"]);
    expect(res).toEqual({ view: "projects" });
  });

  it("bozuk ya da bilinmeyen veriyi yoksayar", () => {
    expect(readUiState({}, ["masa"])).toBeNull();
    expect(readUiState({ [UI_STATE_KEY]: "bozuk" }, ["masa"])).toBeNull();
    expect(readUiState({ [UI_STATE_KEY]: { view: "bilinmeyen" } }, ["masa"])).toBeNull();
    expect(readUiState({ [UI_STATE_KEY]: { view: "panel", panelId: "" } }, ["masa"])).toEqual({ view: "home" });
  });
});

describe("tasarım ve güvenlik kısıtları", () => {
  it("tokens.css dışında sabit renk/gölge/html-injection yoktur", () => {
    const srcRoot = new URL("../", import.meta.url);
    const cssText = readFileSync(new URL("./design/views.css", srcRoot), "utf8");
    expect(cssText).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(cssText).not.toMatch(/\brgb\(/i);
    expect(cssText).not.toMatch(/linear-gradient|backdrop-filter/i);

    const viewFiles: URL[] = [];
    const walk = (dir: URL) => {
      for (const ent of readdirSync(dir, { withFileTypes: true })) {
        const next = new URL(`${ent.name}${ent.isDirectory() ? "/" : ""}`, dir);
        if (ent.isDirectory()) walk(next);
        else if (ent.name.endsWith(".tsx")) viewFiles.push(next);
      }
    };
    walk(new URL("./views/", srcRoot));
    walk(new URL("./components/", srcRoot));
    for (const file of viewFiles) {
      const code = readFileSync(file, "utf8");
      expect(code).not.toMatch(/dangerouslySetInnerHTML|\.innerHTML\b/);
    }
  });
});
