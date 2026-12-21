import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RichText } from "./RichText";

const html = (text: string) => renderToStaticMarkup(createElement(RichText, { text }));

describe("RichText", () => {
  it("HTML'i yorumlamaz, metin olarak kaçışlar", () => {
    const out = html("<img src=x onerror=alert(1)> **kalın** `<b>`");
    expect(out).not.toContain("<img");
    expect(out).toContain("&lt;img");
    expect(out).toContain("<strong>kalın</strong>");
    expect(out).toContain("&lt;b&gt;");
  });

  it("kod çiti dil başlığı ve kopyala düğmesiyle çıkar, içerik kaçışlıdır", () => {
    const out = html("Önce:\n```ts\nconst a = '<x>';\n```\nSonra");
    expect(out).toContain('class="chat-code"');
    expect(out).toContain(">ts<");
    expect(out).toContain("&lt;x&gt;");
    expect(out).toContain("chat-code-copy");
  });

  it("listeler ve başlıklar", () => {
    const out = html("# Başlık\n- bir\n- iki\n1. ilk\n2. ikinci");
    expect(out).toContain("<ul");
    expect(out).toContain("<ol");
    expect(out).toContain('data-level="1"');
  });
});
