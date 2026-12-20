// P25b: bileşen hareketi denetimi — terminal kapsayıcısı efektsiz, liste girişi CSS animasyonu (tıklamayı yutan
// View Transitions yok), hızlı çift tıklamada bayat değer okunmaz.
import { readFileSync, readdirSync } from "node:fs";
import { describe, expect, it } from "vitest";

const designDir = new URL("../design/", import.meta.url);
const css = readdirSync(designDir).filter((f) => f.endsWith(".css"))
  .map((f) => readFileSync(new URL(f, designDir), "utf8").replace(/\/\*[\s\S]*?\*\//g, "")).join("\n");

/** xterm'in WebGL katmanı: kapsayıcısında ve atalarında transform/filter/animasyon yok (P25 §1.5, §4 performans). */
const XTERM_CHAIN = ["app", "main", "view", "term-page", "term-region", "pane-grid", "pane", "xterm-box", "xterm-host",
  "xterm-stage", "proj-page", "proj-workspace", "proj-term", "proj-term-stage"];
const FORBIDDEN = /(^|;|\s)(transform|filter|backdrop-filter|perspective|will-change|translate|scale|rotate|animation(-name)?|view-transition-name)\s*:/;

/** Basit kural ayrıştırıcı: @media/@supports içini de düzleştirir (iç içe blokların gövdesi ayrı kural olur). */
function rules(text: string): { selector: string; body: string }[] {
  const out: { selector: string; body: string }[] = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  for (const m of text.matchAll(re)) out.push({ selector: m[1].trim(), body: m[2] });
  return out;
}
/** Seçicinin hedef öğesi (son bileşik) zincirdeki bir sınıfı mı? Sözde öğe (::before) hedefi değiştirir. */
function targetsChain(selector: string): string | null {
  for (const part of selector.split(",")) {
    const last = part.trim().split(/\s+|>|\+|~/).filter(Boolean).pop() ?? "";
    if (/::/.test(last)) continue;
    const classes = [...last.matchAll(/\.([a-zA-Z0-9_-]+)/g)].map((m) => m[1]);
    const hit = classes.find((c) => XTERM_CHAIN.includes(c));
    if (hit) return hit;
  }
  return null;
}

describe("P25b terminal kapsayıcısı (grep testi)", () => {
  it("xterm kapsayıcısı ve ataları transform/filter/animasyon almaz", () => {
    const bad: string[] = [];
    for (const r of rules(css)) {
      if (r.selector.startsWith("@")) continue;
      const hit = targetsChain(r.selector);
      if (hit && FORBIDDEN.test(r.body)) bad.push(`${r.selector} { ${r.body.trim()} }`);
    }
    expect(bad).toEqual([]);
  });

  it("ayrıştırıcı gerçekten yakalar (kendi kendini sınama)", () => {
    expect(targetsChain(".term-region[data-live='true']")).toBe("term-region");
    expect(targetsChain(".view-enter")).toBeNull();
    expect(targetsChain(".pane:hover .pane-close")).toBeNull();
    expect(FORBIDDEN.test(" transform: none;")).toBe(true);
    expect(FORBIDDEN.test(" transition: box-shadow 1s;")).toBe(false);
  });

  it("v3: etkin bölme üst kenarda mürekkep çizgisiyle, pasif bölme örtüyle ayrışır (çerçeve zıplaması yok)", () => {
    expect(css).toMatch(/\.pane\[data-focus="true"\]::after\s*\{\s*transform: scaleX\(1\);/);
    expect(css).toMatch(/\.pane:not\(\[data-focus="true"\]\)::before\s*\{\s*opacity: 0\.38;/);
    expect(css).not.toMatch(/\.pane\[data-focus="true"\]\s*\{\s*box-shadow/);
  });
});

describe("P25b hareket CSS", () => {
  it("hareketi azalt Ayarlar yolunda da görünüm geçişi animasyonsuz", () => {
    expect(css).toMatch(/:root\[data-reduce-motion="true"\]::view-transition-group\(\*\)/);
  });

  it("dikkat satırı: 18 px başlık, vurgulu eğri, kehribar kenar; kademe en fazla 6", () => {
    expect(css).toMatch(/\.agent-row\[data-attn\] \.agent-name \{\s*font-size: var\(--fs-title\)/);
    expect(css).toMatch(/animation: attn-in var\(--dur-emphasis\) var\(--ease-emph\) both/);
    expect(css).toMatch(/color-mix\(in srgb, var\(--attn\) 40%, transparent\)/);
    for (const m of css.matchAll(/animation-delay:([^;]+);/g)) expect(m[1]).toMatch(/min\(/);
  });

  it("kaymalar hareketi azalt'ta sıfırlanan token'larla (sabit px kayma yok)", () => {
    for (const name of ["attn-in", "list-in", "pop-in", "view-in"]) {
      const body = css.match(new RegExp(`@keyframes ${name}\\s*\\{([\\s\\S]*?\\})\\s*\\}`))?.[1] ?? "";
      expect(body, name).not.toBe("");
      expect(body, name).not.toMatch(/translate[XY]?\(\s*-?\d/);
    }
  });

  it("ana ekran ışığı yalnız ana ekranda; başlık 20 px", () => {
    expect(css).toMatch(/\.view:has\(> \.home-pad\)/);
    expect(css).toMatch(/\.page-title-home \{ font-size: var\(--fs-page-home\)/);
  });

  it("not 'işleniyor' tonu kehribar değil (accent nokta tanımlı)", () => {
    expect(css).toMatch(/\.dot\[data-tone="accent"\] \{ background: var\(--accent-text\); \}/);
  });
});

describe("P25b liste hareketi", () => {
  it("liste girişi CSS animasyonu: view-transition yok, 50+ öğede kapalı, kayma token'ı", () => {
    expect(css).not.toMatch(/view-transition-name/);
    expect(css).toMatch(/\.list-motion:not\(:has\(> :nth-child\(51\)\)\) > \* \{ animation: list-in var\(--dur-view\) var\(--ease-out\) both; \}/);
    expect(css).toMatch(/@keyframes list-in \{ from \{ opacity: 0; transform: translateY\(var\(--view-shift\)\); \}/);
  });

  it("store ve görünümler motion yardımcısına bağlı değil (olaylar ve tıklamalar geçişsiz)", () => {
    for (const f of ["./store.ts", "../app/actions.ts", "../views/home/Home.tsx", "../views/home/HomeStrips.tsx",
      "../views/projects/Projects.tsx"]) {
      expect(readFileSync(new URL(f, import.meta.url), "utf8")).not.toMatch(/lib\/motion|\.\/motion|listTransition/);
    }
  });

  it("açma/kapama düğmeleri işlevsel güncelleme kullanır (hızlı çift tıklama bayat değeri okumaz)", () => {
    const dir = new URL("../views/", import.meta.url);
    const read = (f: string) => readFileSync(new URL(f, dir), "utf8");
    expect(read("home/HomeStrips.tsx")).toContain("setShowFinished((v) => !v)");
    expect(read("home/Home.tsx")).toContain("setExpandedId((cur) =>");
    expect(read("projects/Projects.tsx")).toContain("setExpandedId((cur) =>");
  });

  it("hareketi azalt: kök geçişi dahil animasyon yok", () => {
    expect(css).toMatch(/\[data-reduce-motion="true"\]::view-transition-group\(\*\)/);
  });
});
