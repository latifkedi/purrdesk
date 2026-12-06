// Bulgu 1: klasörsüz proje kartı (ör. Örnek Proje / Sample Project) uyarı + şef terminaline yönlendirme.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { type Store, useStore } from "../../lib/store";

vi.mock("../../app/connection", () => ({
  client: { request: vi.fn(() => Promise.resolve({})) },
}));
vi.mock("../../terminal/TerminalView", () => ({ TerminalView: () => null }));

const { ProjectPage } = await import("./ProjectPage");

const syncStore = (patch: Partial<Store>) => {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
};

beforeEach(() => {
  vi.stubGlobal("window", {
    location: { hash: "#/proje/ornek-proje" },
    history: { state: { i: 0 }, pushState: vi.fn(), replaceState: vi.fn(), back: vi.fn() },
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  });
  vi.stubGlobal("document", { documentElement: { dataset: {} } });
});

describe("ProjectPage klasörsüz proje kartı", () => {
  it("klasör yoksa LaunchPanel yerine uyarı ve şef terminaline yönlendirme gösterir", () => {
    syncStore({
      view: "project",
      projectId: "ornek-proje",
      terminals: [],
      projects: [{ id: "ornek-proje", name: "Ornek Proje", folder: null, workers: [] }],
      profiles: [{ name: "pwsh", label: "PowerShell" }, { name: "claude", label: "Claude" }],
    });
    const html = renderToStaticMarkup(createElement(ProjectPage));
    expect(html).toContain('data-testid="proje-klasor-yok"');
    expect(html).toContain("Bu proje kartında klasör tanımlı değil");
    expect(html).toContain("Şef terminaline git");
    expect(html).not.toContain("launch-buttons");
  });

  it("klasör tanımlıysa normal LaunchPanel çizer", () => {
    syncStore({
      view: "project",
      projectId: "masa",
      terminals: [],
      projects: [{ id: "masa", name: "Masa", folder: "code/masa", workers: [] }],
      profiles: [{ name: "pwsh", label: "PowerShell" }, { name: "claude", label: "Claude" }],
    });
    const html = renderToStaticMarkup(createElement(ProjectPage));
    expect(html).not.toContain('data-testid="proje-klasor-yok"');
    expect(html).toContain("launch-buttons");
  });
});
