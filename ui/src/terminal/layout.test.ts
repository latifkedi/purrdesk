import { describe, expect, it } from "vitest";
import type { Layout } from "./layout";
import {
  addPane, clampName, currentLayout, cycleFocus, focusPane, isPagePane, LAYOUT_KEY, MAX_ID, MAX_NAME, MAX_PANES,
  nearestTerminalId, pageIdOf, paneIdForPage, parseLayout, reconcile, removePane, renameTab,
  stripEphemeralPanes, tabDisplayLabels,
} from "./layout";

const tabOf = (...panes: string[]): Layout["tabs"][number] => ({ id: `tab-${panes[0]}`, name: "", dir: "cols", panes, focus: panes[0] });

describe("clampName", () => {
  it("kırpar, denetim karakterini atar, uzun adı keser", () => {
    expect(clampName("  merhaba\n\t ")).toBe("merhaba");
    expect(clampName("x".repeat(100))).toHaveLength(MAX_NAME);
    expect(clampName("<img src=x onerror=1>")).toBe("<img src=x onerror=1>"); // metin olarak saklanır, HTML basılmaz
    expect(clampName("   ")).toBe("");
  });
});

describe("parseLayout", () => {
  it("bozuk kayıt çökertmez", () => {
    for (const bad of [null, undefined, 5, "x", [], {}, { tabs: "x" }, { tabs: [null, 3, {}, { id: 1 }, { id: "a", panes: [] }, { id: "b", panes: [1, ""] }] }]) {
      expect(parseLayout(bad)).toEqual({ tabs: [] });
    }
  });
  it("yinelenen sekme ve terminali atar, bölme sayısını sınırlar, kötü alanları düzeltir", () => {
    const l = parseLayout({ tabs: [
      { id: "a", name: 7, dir: "zig", panes: ["t1", "t2", "t1", "t3", "t4", "t5", "t6"], focus: "yok" },
      { id: "a", panes: ["t9"] },
      { id: "b", panes: ["t2", "t7"] },
    ] });
    expect(l.tabs).toHaveLength(2);
    expect(l.tabs[0]).toEqual({ id: "a", name: "", dir: "cols", panes: ["t1", "t2", "t3", "t4"], focus: "t1" });
    expect(l.tabs[1].panes).toEqual(["t7"]);
  });
});

describe("reconcile", () => {
  it("olmayan terminali sessizce atar, boş sekmeyi kapatır, yeni terminale sekme verir", () => {
    const l = reconcile({ tabs: [tabOf("a", "b"), tabOf("c")] }, ["b", "d"]);
    expect(l.tabs.map((t) => t.panes)).toEqual([["b"], ["d"]]);
    expect(l.tabs[0].focus).toBe("b");
  });
  it("currentLayout: ayar yoksa her terminal bir sekme", () => {
    expect(currentLayout({}, ["x", "y"]).tabs.map((t) => t.panes)).toEqual([["x"], ["y"]]);
    expect(currentLayout({ [LAYOUT_KEY]: "bozuk" }, ["x"]).tabs).toHaveLength(1);
  });
});

describe("bölme işlemleri", () => {
  it("addPane: yeni terminal odaklanır, ayrı sekmesi varsa oradan alınır, üst sınır", () => {
    let l: Layout = { tabs: [tabOf("a"), tabOf("b")] };
    l = addPane(l, "tab-a", "b", "rows");
    expect(l.tabs).toHaveLength(1);
    expect(l.tabs[0]).toMatchObject({ panes: ["a", "b"], dir: "rows", focus: "b" });
    for (const id of ["c", "d", "e"]) l = addPane(l, "tab-a", id, "cols");
    expect(l.tabs[0].panes).toHaveLength(MAX_PANES);
    expect(addPane(l, "tab-a", "f", "cols")).toBe(l);
    expect(addPane(l, "yok", "f", "cols")).toBe(l);
  });
  it("removePane: sekme kalır, son bölme kapanınca sekme kapanır, odak kayar", () => {
    let l: Layout = { tabs: [{ ...tabOf("a", "b"), focus: "b" }] };
    l = removePane(l, "b");
    expect(l.tabs).toHaveLength(1);
    expect(l.tabs[0]).toMatchObject({ panes: ["a"], focus: "a" });
    expect(removePane(l, "a").tabs).toHaveLength(0);
  });
  it("focusPane ve cycleFocus", () => {
    const l = { tabs: [tabOf("a", "b", "c")] };
    expect(focusPane(l, "tab-a", "c").tabs[0].focus).toBe("c");
    expect(focusPane(l, "tab-a", "x")).toBe(l);
    expect(cycleFocus(l, "tab-a", -1).tabs[0].focus).toBe("c");
    expect(cycleFocus({ tabs: [tabOf("a")] }, "tab-a", 1).tabs[0].focus).toBe("a");
  });
  it("renameTab: boş ad eskisini korur, uzun ad kırpılır", () => {
    let l = renameTab({ tabs: [tabOf("a")] }, "tab-a", "Derleme");
    expect(l.tabs[0].name).toBe("Derleme");
    expect(renameTab(l, "tab-a", "   ")).toBe(l);
    l = renameTab(l, "tab-a", "u".repeat(200));
    expect(l.tabs[0].name).toHaveLength(MAX_NAME);
  });
});

describe("P6b inceleme sınırları", () => {
  it("parseLayout: sekme sayısını, kimlik ve ad uzunluğunu sınırlar", () => {
    const many = Array.from({ length: 500 }, (_, i) => ({ id: `s${i}`, panes: [`p${i}`] }));
    expect(parseLayout({ tabs: many }).tabs).toHaveLength(64);
    expect(parseLayout({ tabs: [{ id: "i".repeat(MAX_ID + 1), panes: ["ok"] }] }).tabs).toEqual([]);
    const l = parseLayout({ tabs: [{ id: "i".repeat(MAX_ID), panes: ["p".repeat(MAX_ID + 1), "ok"] }] });
    expect(l.tabs[0].panes).toEqual(["ok"]);
  });
  it("addPane: sekmede zaten olan terminali ikinci kez eklemez (düzen, yön, odak aynen kalır)", () => {
    const l: Layout = { tabs: [{ ...tabOf("a", "b"), dir: "rows", focus: "a" }] };
    expect(addPane(l, "tab-a", "b", "cols")).toBe(l); // koruma yoksa strip+ekleme yeni nesne, yön cols, odak b olur
    const full: Layout = { tabs: [{ ...tabOf("a", "b", "c", "d"), dir: "rows", focus: "a" }] };
    expect(full.tabs[0].panes).toHaveLength(MAX_PANES);
    expect(addPane(full, "tab-a", "d", "cols")).toBe(full);
  });
});

describe("nearestTerminalId ve tabDisplayLabels", () => {
  it("kapanan bölmenin yerine aynı sekmedeki en yakın komşuyu seçer", () => {
    const l: Layout = { tabs: [{ id: "t1", name: "", dir: "cols", panes: ["a", "b", "c"], focus: "b" }] };
    expect(nearestTerminalId(l, "b", ["a", "c"])).toBe("c");
    expect(nearestTerminalId(l, "c", ["a", "b"])).toBe("b");
    expect(nearestTerminalId(l, "a", ["b", "c"])).toBe("b");
  });

  it("kapanan sekmenin yerine en yakın sekmenin odağına düşer", () => {
    const l: Layout = { tabs: [tabOf("a"), tabOf("b"), tabOf("c")] };
    expect(nearestTerminalId(l, "b", ["a", "c"])).toBe("c");
    expect(nearestTerminalId(l, "c", ["a", "b"])).toBe("b");
    expect(nearestTerminalId(l, "a", ["b", "c"])).toBe("b");
    expect(nearestTerminalId(l, "a", [])).toBeNull();
  });

  it("aynı adlı sekmelere klasör adı ve gerekirse sıra no ekler", () => {
    const tabs = [tabOf("t1"), tabOf("t2"), tabOf("t3"), tabOf("t4")];
    const terms = [
      { id: "t1", title: "claude", cwd: "C:\\code\\masa" },
      { id: "t2", title: "claude", cwd: "C:\\vault\\ornek-vault" },
      { id: "t3", title: "claude", cwd: "C:\\code\\masa" },
      { id: "t4", title: "pwsh", cwd: "C:\\code\\masa" },
    ];
    const labels = tabDisplayLabels(tabs, terms);
    expect(labels.get("tab-t1")).toBe("claude · masa #1");
    expect(labels.get("tab-t2")).toBe("claude · ornek-vault");
    expect(labels.get("tab-t3")).toBe("claude · masa #2");
    expect(labels.get("tab-t4")).toBe("pwsh");
  });
});

describe("P48/P49 page:<id> bölme düzeni ve gizlilik süzgeci", () => {
  it("isPagePane / pageIdOf / paneIdForPage doğru ayrıştırır", () => {
    expect(paneIdForPage("p1")).toBe("page:p1");
    expect(isPagePane("page:p1")).toBe(true);
    expect(isPagePane("page:")).toBe(false);
    expect(isPagePane("t1")).toBe(false);
    expect(pageIdOf("page:p1")).toBe("p1");
    expect(pageIdOf("t1")).toBeNull();
  });

  it("reconcile, addPane ve removePane page:<id> bölmelerini terminallerle yan yana/alt alta (en çok 4) korur", () => {
    let l: Layout = { tabs: [tabOf("t1")] };
    l = addPane(l, "tab-t1", "page:p1", "cols");
    expect(l.tabs).toHaveLength(1);
    expect(l.tabs[0]).toMatchObject({ dir: "cols", panes: ["t1", "page:p1"], focus: "page:p1" });

    l = addPane(l, "tab-t1", "page:p2", "rows");
    l = addPane(l, "tab-t1", "t2", "rows");
    expect(l.tabs[0].panes).toEqual(["t1", "page:p1", "page:p2", "t2"]);
    // 5. bölme reddedilir (MAX_PANES = 4)
    expect(addPane(l, "tab-t1", "page:p3", "cols")).toBe(l);

    // reconcile: canlı terminal + page:<id> korunur, kapanan düşer, yeni page sekme alır
    const rec = reconcile(l, ["t1", "page:p1", "page:p9"]);
    expect(rec.tabs.map((t) => t.panes)).toEqual([["t1", "page:p1"], ["page:p9"]]);

    // removePane: sayfa bölmesi kapanınca terminal kalır
    const afterRemove = removePane(rec, "page:p1");
    expect(afterRemove.tabs[0]).toMatchObject({ panes: ["t1"], focus: "t1" });
  });

  it("tabDisplayLabels page:<id> sekmeleri için başlık, alan adı veya Kayıtsız etiketi üretir", () => {
    const tabs = [tabOf("page:p1"), tabOf("page:p2"), tabOf("page:p3"), tabOf("t1", "page:p4")];
    const terms = [{ id: "t1", title: "claude", cwd: "C:\\code\\masa" }];
    const pages = [
      { id: "p1", title: "Tauri Belgeleri", url: "https://v2.tauri.app/docs" },
      { id: "p2", title: "", url: "https://docs.rs/wry" },
      { id: "p3", title: "", url: "", incognito: true },
      { id: "p4", title: "Yan Sayfa", url: "https://example.com" },
    ];
    const labels = tabDisplayLabels(tabs, terms, pages);
    expect(labels.get("tab-page:p1")).toBe("Tauri Belgeleri");
    expect(labels.get("tab-page:p2")).toBe("docs.rs");
    expect(labels.get("tab-page:p3")).toBe("Kayıtsız sekme");
    expect(labels.get("tab-t1")).toBe("claude");
  });

  it("stripEphemeralPanes incognito/excluded sekmeleri settings'ten çıkarır", () => {
    const l: Layout = {
      tabs: [
        { id: "tab-t1", name: "", dir: "cols", panes: ["t1", "page:p-inc", "page:p-ok"], focus: "page:p-inc" },
        { id: "tab-page:p-ex", name: "", dir: "cols", panes: ["page:p-ex"], focus: "page:p-ex" },
      ],
    };
    const stripped = stripEphemeralPanes(l, new Set(["page:p-inc", "page:p-ex"]));
    expect(stripped.tabs).toEqual([
      { id: "tab-t1", name: "", dir: "cols", panes: ["t1", "page:p-ok"], focus: "t1" },
    ]);

  });
});
