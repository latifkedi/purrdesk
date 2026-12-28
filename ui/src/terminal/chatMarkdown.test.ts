// Sohbet görünümü Markdown okuyucusu: bloklar ve satır içi biçim; HTML yorumlanmaz.
import { describe, expect, it } from "vitest";
import { parseBlocks, parseInline, taskItem } from "./chatMarkdown";

describe("parseBlocks", () => {
  it("başlık, liste, sıralı liste, alıntı ve paragrafı ayırır", () => {
    const b = parseBlocks("# Özet\nİlk satır\nikinci satır\n\n- bir\n- iki\n  devam\n1. ilk\n2) ikinci\n> not");
    expect(b).toEqual([
      { kind: "h", level: 1, text: "Özet" },
      { kind: "p", text: "İlk satır\nikinci satır" },
      { kind: "ul", items: ["bir", "iki devam"] },
      { kind: "ol", items: ["ilk", "ikinci"], start: 1 },
      { kind: "quote", text: "not" },
    ]);
  });
  it("boş metin boş liste verir", () => {
    expect(parseBlocks("\n\n")).toEqual([]);
  });
});

describe("parseInline", () => {
  it("kod ve kalın parçaları ayırır, HTML'i düz metin bırakır", () => {
    expect(parseInline("a `x<b>` **çok** <img src=x>")).toEqual([
      { kind: "text", value: "a " },
      { kind: "code", value: "x<b>" },
      { kind: "text", value: " " },
      { kind: "bold", value: "çok" },
      { kind: "text", value: " <img src=x>" },
    ]);
  });
  it("kapanmamış işaret düz metin kalır", () => {
    expect(parseInline("`açık **yarım")).toEqual([{ kind: "text", value: "`açık **yarım" }]);
  });
});

describe("geniş biçimler", () => {
  it("iç içe liste, sıra numarası ve boş satırdan sonra süren madde", () => {
    expect(parseBlocks("1. bir\n   - alt a\n   - alt b\n     - derin\n\n   devamı\n2. iki")).toEqual([{
      kind: "ol", start: 1, items: ["bir", "iki"],
      sub: { 0: [{ kind: "ul", items: ["alt a", "alt b"], sub: { 1: [{ kind: "ul", items: ["derin\ndevamı"] }] } }] },
    }]);
    expect(parseBlocks("- a\n- b\n1. c")).toMatchObject([{ kind: "ul", items: ["a", "b"] }, { kind: "ol", items: ["c"] }]);
  });
  it("tablo: hizalama, eksik hücre, `|` içeren kod; tek sütunlu ya da çizgisiz metin tablo değildir", () => {
    expect(parseBlocks("| Ad | Değer |\n|---|--:|\n| `a|b` | 1 |\n| x |\nson")).toEqual([
      { kind: "table", head: ["Ad", "Değer"], align: [null, "right"], rows: [["`a|b`", "1"], ["x", ""]] },
      { kind: "p", text: "son" },
    ]);
    expect(parseBlocks("a | b\nc | d")).toEqual([{ kind: "p", text: "a | b\nc | d" }]);
  });
  it("ayraç, dördüncü düzey başlık ve görev kutusu", () => {
    expect(parseBlocks("#### Alt\n---\n- [x] bitti")).toEqual([{ kind: "h", level: 4, text: "Alt" }, { kind: "hr" }, { kind: "ul", items: ["[x] bitti"] }]);
    expect(taskItem("[x] bitti")).toEqual({ done: true, text: "bitti" });
    expect(taskItem("[ ] açık")).toEqual({ done: false, text: "açık" });
    expect(taskItem("[link](x)")).toBeNull();
  });
  it("satır içi: bağlantı yalnız http(s), adres sonundaki noktalama dışarıda; dosya adı ve yol eğik olmaz", () => {
    expect(parseInline("bak https://ornek.com/a_b. ve [belge](https://ornek.com/x)")).toEqual([
      { kind: "text", value: "bak " }, { kind: "link", value: "https://ornek.com/a_b", href: "https://ornek.com/a_b" },
      { kind: "text", value: ". ve " }, { kind: "link", value: "belge", href: "https://ornek.com/x" },
    ]);
    expect(parseInline("[kötü](javascript:alert(1))")).toEqual([{ kind: "text", value: "[kötü](javascript:alert(1))" }]);
    for (const plain of ["my_long_name.py ve a_b_c", "src/**/*.ts ve lib/**/*.js", "2 * 3 * 4", "C:\\kod\\_ozel_\\a"]) expect(parseInline(plain)).toEqual([{ kind: "text", value: plain }]);
    expect(parseInline("*eğik* ~~eski~~ **`kod` kalın**").map((p) => p.kind)).toEqual(["em", "text", "strike", "text", "bold"]);
  });
});
