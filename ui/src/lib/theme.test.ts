// Paket A: tema seçimi (Sistem / Açık / Koyu), kalıcılık, canlı sistem izleme, açılışta FOUC önleme.
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { afterEach, describe, expect, it, vi } from "vitest";
import { THEME_EVENT, THEME_LOCAL_KEY, applyTheme, chooseTheme, hexToRgba, parseThemePref, readLocalTheme, resolveTheme, writeLocalTheme } from "./theme";

function fakeDom(prefersLight: boolean, stored: string | null = null, opts: { storageThrows?: boolean } = {}) {
  const store = new Map<string, string>(stored === null ? [] : [[THEME_LOCAL_KEY, stored]]);
  const events: string[] = [];
  const listeners: (() => void)[] = [];
  const mq = {
    matches: prefersLight,
    addEventListener: (_: string, f: () => void) => listeners.push(f),
    removeEventListener: () => undefined,
  };
  const root = { dataset: {} as Record<string, string>, setAttribute(k: string, v: string) { this.dataset[k.replace("data-", "")] = v; } };
  const localStorage = {
    getItem: (k: string) => { if (opts.storageThrows) throw new Error("erişim yok"); return store.get(k) ?? null; },
    setItem: (k: string, v: string) => { if (opts.storageThrows) throw new Error("erişim yok"); store.set(k, v); },
  };
  const window = { matchMedia: () => mq, dispatchEvent: (e: Event) => events.push(e.type), localStorage };
  vi.stubGlobal("window", window);
  vi.stubGlobal("document", { documentElement: root });
  vi.stubGlobal("localStorage", localStorage);
  return { root, store, events, mq, listeners, window };
}

afterEach(() => vi.unstubAllGlobals());

describe("tema seçimi", () => {
  it("tercih ayrıştırma ve çözümleme", () => {
    expect(parseThemePref("light")).toBe("light");
    expect(parseThemePref("Açık")).toBeNull();
    expect(parseThemePref(undefined)).toBeNull();
    expect(resolveTheme("system", true)).toBe("light");
    expect(resolveTheme("system", false)).toBe("dark");
    expect(resolveTheme("dark", true)).toBe("dark");
  });

  it("seçim hemen uygulanır, saklanır ve terminale olay gider; aynı temada olay tekrarlanmaz", () => {
    const d = fakeDom(false);
    chooseTheme("light");
    expect(d.root.dataset.theme).toBe("light");
    expect(d.store.get(THEME_LOCAL_KEY)).toBe("light");
    expect(d.events).toEqual([THEME_EVENT]);
    applyTheme("light");
    expect(d.events).toHaveLength(1);
    chooseTheme("system"); // sistem koyu
    expect(d.root.dataset.theme).toBe("dark");
    expect(readLocalTheme()).toBe("system");
  });

  it("localStorage bozuk değer ya da erişim hatası: sistem varsayılır, yazma çökmez", () => {
    fakeDom(true, "mor");
    expect(readLocalTheme()).toBe("system");
    const d = fakeDom(true, null, { storageThrows: true });
    expect(readLocalTheme()).toBe("system");
    expect(() => writeLocalTheme("dark")).not.toThrow();
    chooseTheme("dark");
    expect(d.root.dataset.theme).toBe("dark");
  });

  it("Tauri'de pencere teması ve zemini seçimle eşlenir; açılışta tema.js koymuş olsa da; reddedilen çağrı çökertmez", async () => {
    const d = fakeDom(false);
    const calls: [string, unknown][] = [];
    const invoke = (cmd: string, args?: unknown) => {
      calls.push([cmd, args]);
      return cmd.endsWith("set_theme") ? Promise.reject(new Error("izin yok")) : Promise.resolve(null);
    };
    Object.assign(d.window, { __TAURI_INTERNALS__: { invoke } });
    vi.stubGlobal("getComputedStyle", () => ({ getPropertyValue: () => (d.root.dataset.theme === "light" ? " #f5f5f5" : "#070707") }));
    d.root.dataset.theme = "light"; // tema.js
    applyTheme("light");
    applyTheme("light"); // ikinci kez çağrı yok
    applyTheme("dark");
    await Promise.resolve();
    expect(calls).toEqual([
      ["plugin:window|set_theme", { label: "main", value: "light" }],
      ["plugin:window|set_background_color", { label: "main", value: [245, 245, 245, 255] }],
      ["plugin:window|set_theme", { label: "main", value: "dark" }],
      ["plugin:window|set_background_color", { label: "main", value: [7, 7, 7, 255] }],
    ]);
    expect(hexToRgba("var(--x)")).toBeNull();
  });

  it("DOM yokken (düğüm, Tauri'siz araç) çökmez", () => {
    expect(() => applyTheme("light")).not.toThrow();
    expect(readLocalTheme()).toBe("system");
  });
});

describe("açılış betiği (public/tema.js) ilk boyamadan önce temayı koyar", () => {
  const src = readFileSync(new URL("../../public/tema.js", import.meta.url), "utf8");
  const run = (prefersLight: boolean, stored: string | null, storageThrows = false) => {
    const d = fakeDom(prefersLight, stored, { storageThrows });
    runInNewContext(src, { window: d.window, document: { documentElement: d.root } });
    return d.root.dataset.theme;
  };
  it("saklı tercih, yoksa sistem; bozuk değer ve erişim hatası sistem", () => {
    expect(run(false, "light")).toBe("light");
    expect(run(true, "dark")).toBe("dark");
    expect(run(true, null)).toBe("light");
    expect(run(false, "system")).toBe("dark");
    expect(run(true, "<script>")).toBe("light");
    expect(run(true, null, true)).toBe("light");
  });
  it("index.html betiği modülden önce, CSP'ye uygun ayrı dosya olarak yükler; zemin temaya göre", () => {
    const html = readFileSync(new URL("../../index.html", import.meta.url), "utf8");
    expect(html.indexOf('<script src="/tema.js"></script>')).toBeGreaterThan(-1);
    expect(html.indexOf("/tema.js")).toBeLessThan(html.indexOf("/src/main.tsx"));
    const tokens = readFileSync(new URL("../design/tokens.css", import.meta.url), "utf8");
    expect(tokens).toMatch(/--bg: #070707;/);
    // ilk boyama zemini açık temanın --bg token'ıyla aynı (v3 "Mürekkep": nötr kâğıt beyazı)
    const lightBg = /:root\[data-theme="light"\]\s*\{[^}]*--bg: (#[0-9a-f]{6});/.exec(tokens)?.[1];
    expect(lightBg).toBe("#f5f5f5");
    expect(html).toContain(`html[data-theme="light"] body{background:${lightBg}}`);
    expect(src).toContain(THEME_LOCAL_KEY);
  });
});

describe("v3 mürekkep dökülmesi", () => {
  it("daire yarıçapı en uzak köşeye ulaşır", async () => {
    const { inkRadius } = await import("./theme");
    expect(inkRadius(0, 0, 300, 400)).toBe(500);
    expect(inkRadius(150, 200, 300, 400)).toBe(250);
    expect(inkRadius(290, 10, 300, 400)).toBe(Math.ceil(Math.hypot(290, 390)));
  });
});
