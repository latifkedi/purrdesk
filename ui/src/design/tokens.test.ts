// Token denetimi (v3 "Mürekkep"): nötr siyah-beyaz palet, mor/mavi yok, iki seviyeli sınır, hareket kuralları, pencere zemini.
import { readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";

const designDir = new URL("./", import.meta.url);
const tokens = readFileSync(new URL("tokens.css", designDir), "utf8");
const cssFiles = readdirSync(designDir).filter((f) => f.endsWith(".css"));
const read = (f: string) => readFileSync(new URL(f, designDir), "utf8");

const hex = (name: string): string => {
  const m = tokens.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`));
  if (!m) throw new Error(`hex token yok: --${name}`);
  return m[1].toLowerCase();
};
const has = (name: string) => new RegExp(`--${name}:`).test(tokens);

function luminance(h: string): number {
  const ch = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
}
const contrast = (a: string, b: string) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};
const hue = (h: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  return { r, g, b };
};

// Nötr: kanallar arası fark en çok 2 (gri rampada renk eğilimi yok).
const neutral = (h: string) => {
  const { r, g, b } = hue(h);
  return Math.max(r, g, b) - Math.min(r, g, b) <= 2;
};
// Mor/mavi: mavi kanal hem kırmızıyı hem yeşili belirgin aşıyorsa (yapay zekâ ürünlerinde sık görülen renk ailesi).
const blueish = (h: string) => {
  const { r, g, b } = hue(h);
  return b - Math.max(r, g) > 24;
};

describe("v3 Mürekkep palet", () => {
  it("zemin katmanları nötr gri rampada ve koyudan açığa sıralı", () => {
    expect(hex("bg")).toBe("#070707");
    const ramp = ["bg-side", "bg", "surface", "raised", "overlay"].map(hex);
    for (const h of ramp) expect(neutral(h), h).toBe(true);
    for (let i = 1; i < ramp.length; i++) expect(luminance(ramp[i]), ramp[i]).toBeGreaterThanOrEqual(luminance(ramp[i - 1]));
  });

  it("açık tema da nötr: kâğıt beyazı yüzeyler", () => {
    const light = tokens.slice(tokens.indexOf(':root[data-theme="light"]'));
    for (const n of ["bg", "bg-side", "surface", "raised", "overlay", "text", "text-2", "text-3"]) {
      const m = light.match(new RegExp(`--${n}:\\s*(#[0-9a-fA-F]{6})\\s*;`));
      expect(m, n).not.toBeNull();
      expect(neutral(m![1].toLowerCase()), n).toBe(true);
    }
  });

  it("tanımlı hiçbir renk token'ı mor/mavi değil (terminal ANSI paleti hariç: program çıktısının anlamı)", () => {
    for (const m of tokens.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) {
      if (m[1].startsWith("ansi-")) continue;
      expect(blueish(m[2].toLowerCase()), m[1]).toBe(false);
    }
  });

  it("--line-strong zemin, yüzey ve yükseltide en az 3:1", () => {
    for (const bg of ["bg", "surface", "raised"]) expect(contrast(hex("line-strong"), hex(bg)), bg).toBeGreaterThanOrEqual(3);
  });

  it("iki seviyeli sınır: --line-strong --line'dan belirgin", () => {
    expect(luminance(hex("line-strong"))).toBeGreaterThan(luminance(hex("line")));
  });

  it("vurgu ters mürekkep: nötr dolgu, birincil düğme yazısı 4.5:1, degrade/parıltı yok", () => {
    for (const n of ["accent", "accent-hover", "accent-text", "on-accent"]) expect(neutral(hex(n)), n).toBe(true);
    expect(contrast(hex("on-accent"), hex("accent"))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(hex("on-accent"), hex("accent-hover"))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(hex("accent-text"), hex("surface"))).toBeGreaterThanOrEqual(4.5);
    expect(tokens).toMatch(/--shadow-accent:\s*none;/);
    expect(tokens).toMatch(/--bg-paint:\s*var\(--bg\);/);
  });

  it("dikkat kehribar ve eski --dot-violet adı ona bağlı (alias)", () => {
    const { r, g, b } = hue(hex("attn"));
    expect(r).toBeGreaterThan(g);
    expect(g).toBeGreaterThan(b);
    expect(tokens).toMatch(/--dot-attn:\s*var\(--attn\)/);
    expect(tokens).toMatch(/--dot-violet:\s*var\(--dot-attn\)/);
    expect(tokens).toMatch(/--attn-text:\s*var\(--attn\)/);
    expect(contrast(hex("attn"), hex("surface"))).toBeGreaterThanOrEqual(4.5);
  });

  it("durum renkleri birbirinden ve vurgudan ayrı (bir renk tek anlam)", () => {
    const set = ["dot-green", "attn", "dot-red", "dot-gray", "accent"].map(hex);
    expect(new Set(set).size).toBe(set.length);
  });

  it("bileşenlerin kullandığı eski token adları hâlâ tanımlı", () => {
    for (const n of ["accent", "accent-hover", "accent-text", "on-accent", "attn-text", "dot-green", "dot-violet", "dot-red", "dot-gray",
      "ease", "dur-hover", "dur-view", "dur-window", "view-shift", "stagger", "pulse-dur"]) expect(has(n), n).toBe(true);
  });

  it("v0.3 tipografi: gövde 15 px, en küçük 13 px (yalnız üst veri), rem tabanlı ve yazı boyutu ayarına bağlı", () => {
    const rem = (n: string) => Number(tokens.match(new RegExp(`--${n}:\\s*([\\d.]+)rem;`))?.[1]) * 16;
    expect(rem("fs-body")).toBe(15);
    expect(rem("fs-meta")).toBe(13);
    for (const n of ["fs-card", "fs-title", "fs-page", "fs-page-home", "fs-stat"]) expect(rem(n), n).toBeGreaterThan(rem("fs-body"));
    expect(rem("fs-page-home")).toBeGreaterThan(rem("fs-page"));
    expect(tokens).toMatch(/:root\[data-font-size="14"\]\s*\{\s*--ui-scale:/);
    expect(tokens).toMatch(/:root\[data-font-size="16"\]\s*\{\s*--ui-scale:/);
    expect(read("base.css")).toMatch(/html\s*\{[^}]*font-size:\s*calc\(16px \* var\(--ui-scale\)\)/);
  });

  it("anlam renkleri: yeşil çalışıyor, kehribar dikkat, kum kişisel katman; hepsi yüzeyde 4.5:1", () => {
    for (const n of ["ok-text", "attn", "rose", "danger-text", "accent-text"]) {
      expect(contrast(hex(n), hex("surface")), n).toBeGreaterThanOrEqual(4.5);
      expect(contrast(hex(n), hex("raised")), n).toBeGreaterThanOrEqual(4.5);
    }
    const g = hue(hex("ok-text"));
    expect(g.g).toBeGreaterThan(g.r);
    expect(contrast(hex("on-attn"), hex("attn"))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(hex("on-attn-fill"), hex("attn-fill"))).toBeGreaterThanOrEqual(4.5);
  });

  it("cam yalnız token'da ve kapatılabilir; desteklenmezse opak karşılık", () => {
    expect(tokens).toMatch(/:root\[data-glass="off"\]\s*\{[^}]*--glass-blur:\s*none/);
    expect(tokens).toMatch(/@supports not \(\(backdrop-filter/);
  });
});

describe("pencere zemini", () => {
  it("tauri.conf.json backgroundColor = --bg", () => {
    const conf = JSON.parse(readFileSync(new URL("../../../shell/src-tauri/tauri.conf.json", import.meta.url), "utf8")) as {
      app: { windows: { backgroundColor?: string }[] };
    };
    expect(conf.app.windows[0].backgroundColor?.toLowerCase()).toBe(hex("bg"));
  });
});

describe("P25 hareket", () => {
  it("§4 süre ve eğri token'ları", () => {
    const want: Record<string, string> = {
      "dur-press": "80ms", "dur-hover": "120ms", "dur-view": "200ms", "dur-window": "240ms", "dur-exit": "160ms", "dur-emphasis": "320ms",
      stagger: "36ms", "ease-out": "cubic-bezier(0.22, 1, 0.36, 1)", "ease-emph": "cubic-bezier(0.05, 0.7, 0.1, 1)",
      "ease-in": "cubic-bezier(0.4, 0, 1, 1)", "ease-std": "cubic-bezier(0.2, 0, 0, 1)",
    };
    const root = tokens.slice(0, tokens.indexOf(":root[data-reduce-motion"));
    for (const [k, v] of Object.entries(want)) expect(root, k).toContain(`--${k}: ${v};`);
  });

  it("`infinite` yalnız açılış bekleme çizgisinde", () => {
    for (const f of cssFiles) {
      const css = read(f).replace(/\/\*[\s\S]*?\*\//g, "");
      for (const m of css.matchAll(/[^{}]*\{[^{}]*\binfinite\b[^{}]*\}/g)) expect(m[0], f).toMatch(/\.boot-line/);
    }
    expect(cssFiles.map(read).join("\n")).not.toMatch(/@keyframes\s+pulse\b/);
  });

  it("dikkat nabzı 3 vuruş ve durur", () => {
    expect(tokens).toMatch(/--ping-count:\s*3;/);
    expect(read("components.css")).toMatch(/attn-ping var\(--ping-dur\) var\(--ease-out\) var\(--ping-count\)/);
  });

  it("hareketi azalt: sıfır değil 120 ms solma, kayma/ölçek yok (iki yolda da aynı)", () => {
    const blocks = [
      tokens.match(/:root\[data-reduce-motion="true"\]\s*\{([^}]*)\}/)?.[1] ?? "",
      tokens.match(/@media \(prefers-reduced-motion: reduce\)\s*\{\s*:root\s*\{([^}]*)\}/)?.[1] ?? "",
    ];
    for (const b of blocks) {
      for (const d of ["dur-hover", "dur-view", "dur-window", "dur-exit", "dur-emphasis"]) expect(b, d).toMatch(new RegExp(`--${d}:\\s*120ms`));
      expect(b).toMatch(/--view-shift:\s*0px/);
      expect(b).toMatch(/--press-scale:\s*1;/);
      expect(b).toMatch(/--ping-count:\s*0;/);
    }
    const base = read("base.css");
    expect(base).toMatch(/:root\[data-reduce-motion="true"\] \*[\s\S]*transition-property: opacity/);
  });

  it("basma geri bildirimi .btn ve başlat düğmelerinde", () => {
    const c = read("components.css");
    expect(c).toMatch(/\.btn:active:not\(:disabled\), \.launch-btn:active:not\(:disabled\)[^{]*\{\s*scale: var\(--press-scale\)/);
    expect(tokens).toMatch(/--press-scale:\s*0\.98;/);
  });
});

describe("açık tema (paket A)", () => {
  const block = tokens.match(/:root\[data-theme="light"\]\s*\{([^}]*)\}/)?.[1] ?? "";
  const light = (name: string): string => {
    const m = block.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`));
    if (!m) throw new Error(`açık temada hex token yok: --${name}`);
    return m[1].toLowerCase();
  };
  const grounds = ["bg", "bg-side", "surface", "raised", "overlay"];

  it("aynı token adları: açık bloktaki her ad koyu temada da tanımlı, color-scheme light", () => {
    const names = [...block.matchAll(/--([\w-]+):/g)].map((m) => m[1]);
    expect(names.length).toBeGreaterThan(40);
    const root = tokens.slice(0, tokens.indexOf(':root[data-theme="light"]'));
    for (const n of names) expect(root, n).toMatch(new RegExp(`--${n}:`));
    expect(block).toMatch(/color-scheme:\s*light/);
    expect(tokens).toMatch(/:root\s*\{\s*color-scheme:\s*dark;\s*\}/);
  });

  it("metin tüm zeminlerde en az 4.5:1 (WCAG AA)", () => {
    for (const t of ["text", "text-2", "text-3", "text-strong", "accent-text", "danger-text", "attn", "ok-text"]) {
      for (const g of grounds) expect(contrast(light(t), light(g)), `${t}/${g}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("dolgulu düğme yazısı 4.5:1", () => {
    expect(contrast(light("on-attn-fill"), light("attn-fill"))).toBeGreaterThanOrEqual(4.5);
    for (const f of ["accent", "accent-hover", "danger"]) expect(contrast(light("on-accent"), light(f)), f).toBeGreaterThanOrEqual(4.5);
  });

  it("sınırlar ve durum noktaları en az 3:1", () => {
    for (const g of ["bg", "bg-side", "surface", "raised"]) expect(contrast(light("line"), light(g)), g).toBeGreaterThanOrEqual(3);
    for (const g of grounds) expect(contrast(light("line-strong"), light(g)), g).toBeGreaterThanOrEqual(3);
    for (const d of ["dot-green", "dot-red", "dot-gray", "attn"]) {
      for (const g of ["bg", "surface", "raised"]) expect(contrast(light(d), light(g)), `${d}/${g}`).toBeGreaterThanOrEqual(3);
    }
    expect(luminance(light("line-strong"))).toBeLessThan(luminance(light("line")));
  });

  it("terminal: yazı ve 16 ANSI rengi terminal zemininde 4.5:1", () => {
    expect(contrast(light("term-fg"), light("terminal-bg"))).toBeGreaterThanOrEqual(4.5);
    for (const c of ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]) {
      for (const n of [`ansi-${c}`, `ansi-bright-${c}`]) expect(contrast(light(n), light("terminal-bg")), n).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("durum renkleri birbirinden ve vurgudan ayrı", () => {
    const set = ["dot-green", "attn", "dot-red", "dot-gray", "accent"].map(light);
    expect(new Set(set).size).toBe(set.length);
  });
});

describe("etkin gezinme öğesi ve yumuşak açık tema (paket D)", () => {
  const block = tokens.match(/:root\[data-theme="light"\]\s*\{([^}]*)\}/)?.[1] ?? "";
  const light = (name: string): string => {
    const m = block.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`));
    if (!m) throw new Error(`açık temada hex token yok: --${name}`);
    return m[1].toLowerCase();
  };
  it("vurgu çizgisi yan çubukta ve etkin dolguda en az 3:1; etkin metin 4.5:1 (iki tema)", () => {
    for (const [get, theme] of [[hex, "koyu"], [light, "açık"]] as const) {
      for (const g of ["bg-side", "nav-active-bg"]) expect(contrast(get("nav-active-bar"), get(g)), `${theme} bar/${g}`).toBeGreaterThanOrEqual(3);
      expect(contrast(get("text-strong"), get("nav-active-bg")), `${theme} metin`).toBeGreaterThanOrEqual(4.5);
    }
  });
  it("açık tema zemini kâğıt beyazı ama saf #ffffff değil (v3: beyaz ağırlıklı, parlamasız)", () => {
    for (const g of ["bg", "bg-side", "surface", "raised", "overlay", "terminal-bg"]) {
      expect(light(g), g).not.toBe("#ffffff");
      expect(luminance(light(g)), g).toBeLessThan(0.985); // saf beyaz 1.0
    }
    expect(luminance(light("surface"))).toBeGreaterThan(luminance(light("bg")));
  });
  it("etkin sayfa stili ağırlık + çizgi taşır (yalnız renge dayanmaz)", () => {
    const layout = read("layout.css");
    expect(layout).toMatch(/\.side-btn\[aria-current="page"\]\s*\{[^}]*font-weight/);
    expect(layout).toMatch(/\.side-btn\[aria-current="page"\]::after\s*\{[^}]*--nav-active-bar/);
  });
});

describe("Purrdesk Tasarım v2 (Orca temeli ve WCAG AA)", () => {
  const block = tokens.match(/:root\[data-theme="light"\]\s*\{([^}]*)\}/)?.[1] ?? "";
  const light = (name: string): string => {
    const m = block.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`));
    if (!m) throw new Error(`açık temada hex token yok: --${name}`);
    return m[1].toLowerCase();
  };

  it("nötr kabuk, güvenlik yüzeyi, bildirim, küçük tipografi ve 3 kademeli yükselti token'ları tanımlıdır", () => {
    for (const n of [
      "shell-frame", "pane-header", "shell-card-radius", "divider-grab-reach",
      "security-bg", "security-fg", "security-border",
      "notice-surface", "notice-border", "notice-description",
      "dot-unread", "fs-2xs", "fs-3xs",
      "elevation-hairline", "shadow-xs", "shadow-floating",
    ]) {
      expect(has(n), n).toBe(true);
    }
    expect(tokens).toMatch(/\.theme-transition-disabled\b/);
  });

  it("güvenlik yüzeyi ve okunmamış durum noktası iki temada da WCAG AA kontrastını sağlar", () => {
    for (const [get, theme] of [[hex, "koyu"], [light, "açık"]] as const) {
      expect(contrast(get("security-fg"), get("security-bg")), `${theme} security fg/bg`).toBeGreaterThanOrEqual(4.5);
      expect(contrast(get("security-border"), get("security-bg")), `${theme} security border/bg`).toBeGreaterThanOrEqual(3);
      for (const g of ["bg", "surface", "raised"]) {
        expect(contrast(get("dot-unread"), get(g)), `${theme} dot-unread/${g}`).toBeGreaterThanOrEqual(3);
      }
      const distinct = ["dot-green", "attn", "dot-unread", "dot-red", "dot-gray", "accent"].map(get);
      expect(new Set(distinct).size, `${theme} 6 renk ayrımı`).toBe(distinct.length);
    }
  });

  it("layout.css 1px dikişli kabuk + split-divider ±7px tutma alanı taşır, side/topbar blur içermez", () => {
    const layout = read("layout.css");
    const sideBlock = layout.match(/\.side\s*\{[^}]*\}/)?.[0] ?? "";
    const topbarBlock = layout.match(/\.topbar\s*\{[^}]*\}/)?.[0] ?? "";
    expect(sideBlock).not.toMatch(/backdrop-filter/);
    expect(topbarBlock).not.toMatch(/backdrop-filter/);
    expect(sideBlock).toContain("--shell-frame");
    expect(layout).toMatch(/\.split-divider::before\s*\{[^}]*--divider-grab-reach/);
  });

  it("components.css 4 durumlu gösterge, steps() shimmer, inset odak halkası ve ghost kapat/iptal kuralı taşır", () => {
    const comp = read("components.css");
    expect(comp).toContain('[data-state="working"]');
    expect(comp).toContain('[data-state="needs-you"]');
    expect(comp).toContain('[data-state="unread"]');
    expect(comp).toContain('[data-state="error"]');
    expect(comp).toMatch(/steps\(8,\s*end\)/);
    expect(comp).toContain("outline-offset: -2px");
    expect(comp).toContain('.btn[data-variant="ghost"][data-role="cancel"]');
    expect(comp).toMatch(/\.overlay\s*\{[^}]*backdrop-filter:\s*var\(--glass-blur\)/);
  });
});

describe("v3 imza katmanı (murekkep.css)", () => {
  const css = read("murekkep.css").replace(/\/\*[\s\S]*?\*\//g, "");
  it("yalnız token kullanır: sabit renk, rgb ve degrade dolgu yok", () => {
    expect(css).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(css).not.toMatch(/\brgb\(/i);
    expect(css).not.toMatch(/background:\s*linear-gradient/i);
  });
  it("her animasyonun hareketi azalt karşılığı var", () => {
    expect(css).toMatch(/:root\[data-reduce-motion="true"\] \.home-hero \.focus-card/);
    expect(css).toMatch(/:root\[data-reduce-motion="true"\] \.boot-brand > span/);
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\)/);
  });
  it("gezinme göstergesi yalnız transform ile kayar", () => {
    expect(css).toMatch(/\.side-nav-ind\s*\{[^}]*transform: translateY\(var\(--ind-y/);
    expect(css).not.toMatch(/transition:[^;]*\b(top|left|width|height)\b/);
  });
});

describe("v7 kontrast katmanı (kontrast.css)", () => {
  const css = read("kontrast.css").replace(/\/\*[\s\S]*?\*\//g, "");
  it("yalnız token kullanır, sonsuz animasyon ve düzen animasyonu yok", () => {
    expect(css).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(css).not.toMatch(/\brgb\(/i);
    expect(css).not.toMatch(/\binfinite\b/);
    expect(css).not.toMatch(/transition:[^;]*\b(top|left|width|height)\b/);
  });
  it("her yeni hareketin hareketi azalt karşılığı var", () => {
    for (const sel of ["\\.main:has\\(\\.home-hero\\)::after", "\\.home-card", "\\.chat-msg\\[data-role=\"user\"\\]\\[data-new\\]"]) {
      expect(css).toMatch(new RegExp(`:root\\[data-reduce-motion="true"\\] ${sel}`));
      expect(css).toMatch(new RegExp(`@media \\(prefers-reduced-motion: reduce\\) \\{ ${sel}`));
    }
  });
  it("kullanıcının mesajı ajanınkinden ters zeminle ayrılır; araç çıktısı kullanıcı sayılmaz", () => {
    expect(css).toMatch(/\.chat-msg\[data-role="user"\] \.chat-bubble, \.sohbet-msg\[data-role="user"\]:not\(\[data-kind="tool_result"\][^{]*\{[^}]*background: var\(--accent\); color: var\(--on-accent\)/);
  });
});
