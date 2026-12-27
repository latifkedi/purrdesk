// Launch.tsx unavailableShort ve LaunchButton: profil yok vs kurulu değil metin ayrımı.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Launcher } from "../Launch";
import { AGENTS, LaunchButton, unavailableShort } from "../Launch";
import { useStore } from "../../lib/store";

const noopLauncher: Launcher = {
  launch: async () => null,
  login: async () => true,
  error: "",
  busy: null,
};

function syncStore(patch: Record<string, unknown>) {
  useStore.setState(patch);
  Object.assign(useStore.getInitialState(), useStore.getState());
}

describe("unavailableShort", () => {
  it("profil listede yoksa 'tanımlı değil · Purrdesk'i güncelle' döner", () => {
    expect(unavailableShort("opencode", [])).toBe("OpenCode profili tanımlı değil · Purrdesk'i güncelle");
    expect(unavailableShort("codex", [{ name: "claude", label: "Claude" }]))
      .toBe("Codex profili tanımlı değil · Purrdesk'i güncelle");
  });

  it("profil listede var ama available=false ise 'kurulu değil · kurup Purrdesk'i yeniden başlat' döner", () => {
    expect(unavailableShort("opencode", [{ name: "opencode", label: "OpenCode", available: false }]))
      .toBe("OpenCode kurulu değil · kurup Purrdesk'i yeniden başlat");
    expect(unavailableShort("codex", [{ name: "codex", label: "Codex", available: false }]))
      .toBe("Codex kurulu değil · kurup Purrdesk'i yeniden başlat");
  });
});

describe("LaunchButton profil durumu", () => {
  const oc = AGENTS.find((a) => a.profile === "opencode")!;
  const codex = AGENTS.find((a) => a.profile === "codex")!;
  const claude = AGENTS.find((a) => a.profile === "claude")!;

  it("profil listede yokken LaunchButton 'tanımlı değil' gösterir", () => {
    syncStore({ accounts: [], selectedAccounts: {}, profiles: [] });
    const htmlOc = renderToStaticMarkup(createElement(LaunchButton, {
      agent: oc, target: { kind: "chief" }, launcher: noopLauncher, variant: "card",
    }));
    expect(htmlOc).toContain("OpenCode profili tanımlı değil · Purrdesk&#x27;i güncelle");
    expect(htmlOc).toContain("disabled");

    const htmlCodex = renderToStaticMarkup(createElement(LaunchButton, {
      agent: codex, target: { kind: "chief" }, launcher: noopLauncher, variant: "card",
    }));
    expect(htmlCodex).toContain("Codex profili tanımlı değil · Purrdesk&#x27;i güncelle");

    const htmlClaude = renderToStaticMarkup(createElement(LaunchButton, {
      agent: claude, target: { kind: "chief" }, launcher: noopLauncher, variant: "card",
    }));
    expect(htmlClaude).not.toContain("disabled");
  });

  it("profil listede ama available=false iken LaunchButton 'kurulu değil' gösterir", () => {
    syncStore({
      accounts: [],
      selectedAccounts: {},
      profiles: [
        { name: "opencode", label: "OpenCode", available: false },
        { name: "codex", label: "Codex", available: false },
      ],
    });
    const htmlOc = renderToStaticMarkup(createElement(LaunchButton, {
      agent: oc, target: { kind: "chief" }, launcher: noopLauncher, variant: "card",
    }));
    expect(htmlOc).toContain("OpenCode kurulu değil · kurup Purrdesk&#x27;i yeniden başlat");

    const htmlCodex = renderToStaticMarkup(createElement(LaunchButton, {
      agent: codex, target: { kind: "chief" }, launcher: noopLauncher, variant: "card",
    }));
    expect(htmlCodex).toContain("Codex kurulu değil · kurup Purrdesk&#x27;i yeniden başlat");
  });
});
