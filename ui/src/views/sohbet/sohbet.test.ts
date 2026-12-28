// 0.5.0 Sohbet Geçmişi: yardımcılar, liste/arama satırı, okuyucu kartları, silme onayı, boş durum ve yönlendirme.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { hashToRoute, routeToHash } from "../../lib/route";
import {
  chatTitle, combineTruncated, formatBytes, formatCost, formatTokens, mergeMessages, messagePageStart, prevPageAdvance, prevPageRequest,
  sinceDays, sohbetCopy, splitCodeBlocks, tightensLimit,
} from "../../lib/sohbet";
import type { SohbetHit, SohbetMessage, SohbetSessionSummary } from "../../lib/protocol.gen";
import { DeleteConfirm, HitRow, MessageCard, SessionRow, Sohbet, SohbetEmpty, providerBadge } from "./Sohbet";

const TR = sohbetCopy("tr");
const EN = sohbetCopy("en");

const session: SohbetSessionSummary = {
  id: "claude:11111111-2222-3333-4444-555555555555", provider: "claude", account_id: "hesap2", project: "masa",
  title: "Islak zemin testi", started_at: 1794380400000, ended_at: 1794384000000, message_count: 12,
  tool_count: 3, tokens_input: 1500, tokens_output: 320, cost_estimate: 0.01, source_kind: "file",
  hidden: false, deleted: false,
};

const msg = (over: Partial<SohbetMessage>): SohbetMessage => ({
  idx: 0, role: "assistant", kind: "text", ts: 1794380400000, text: "", tool_name: null,
  tool_input_json: null, tool_output_text: null, tokens: null, ...over,
});

describe("sohbet yardımcıları", () => {
  it("TR/EN metinler ve biçimleme", () => {
    expect(TR.baslik).toBe("Sohbet Geçmişi");
    expect(EN.baslik).toBe("Chat History");
    expect(EN.silOnay("X")).toContain("Delete");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(2 * 1024 ** 3)).toBe("2.00 GB");
    expect(formatTokens(1500)).toBe("1.5K");
    expect(formatTokens(2_500_000)).toBe("2.50M");
    expect(formatCost(0.0012)).toBe("$0.0012");
    expect(formatCost(null)).toBe("");
    const now = 1_000_000_000;
    expect(sinceDays(0, now)).toBeUndefined();
    // sınır daralınca eski sohbet silinir: yalnız o zaman sorulur
    expect([[0, 30], [30, 7], [30, 60], [30, 0], [0, 0]].map(([a, b]) => tightensLimit(a, b))).toEqual([true, true, false, false, false]);
    expect(sinceDays(7, now)).toBe(now - 7 * 86_400_000);
  });

  it("kod bloklarını ayırır; kapanmamış çitin (süren yanıt) kalanı koddur, satır içindeki ``` çit değildir", () => {
    const blocks = splitCodeBlocks("önce\n```ts\nconst x = 1;\n```\nsonra");
    expect(blocks).toEqual([
      { kind: "text", value: "önce" },
      { kind: "code", lang: "ts", value: "const x = 1;" },
      { kind: "text", value: "sonra" },
    ]);
    expect(splitCodeBlocks("```py\nprint(1)")).toEqual([{ kind: "code", lang: "py", value: "print(1)" }]);
    expect(splitCodeBlocks("1. adım:\n   ```sh\n   ls\n     -la\n   ```")).toEqual([
      { kind: "text", value: "1. adım:" }, { kind: "code", lang: "sh", value: "ls\n  -la" },
    ]);
    expect(splitCodeBlocks("````md\n```ts\nx\n```\n````")).toEqual([{ kind: "code", lang: "md", value: "```ts\nx\n```" }]);
    expect(splitCodeBlocks("üç ``` işareti")).toEqual([{ kind: "text", value: "üç ``` işareti" }]);
  });

  it("sohbet yönlendirmesi", () => {
    expect(routeToHash({ view: "sohbet" })).toBe("#/sohbet");
    expect(hashToRoute("#/sohbet")).toEqual({ view: "sohbet" });
  });

  it("B14: agy rozeti her zaman Antigravity; EN etiketler ve başlık", () => {
    expect(providerBadge("agy")).toBe("Antigravity");
    expect(providerBadge("agy")).toBe("Antigravity");
    expect(providerBadge("agy")).not.toContain("desteklenmiyor");
    expect(chatTitle({ title: null }, EN)).toBe("Untitled session");
    expect(chatTitle({ title: "<command-name>/x</command-name> konu" }, EN)).toBe("/x konu");
    const html = renderToStaticMarkup(createElement(MessageCard, {
      m: msg({ role: "user", kind: "text", text: "```js\nx\n```" }), copy: EN,
    }));
    expect(html).toContain("User");
    expect(html).toContain('aria-label="code: js"');
    const call = renderToStaticMarkup(createElement(MessageCard, {
      m: msg({ kind: "tool_call", tool_name: null, tool_input_json: null }), copy: EN,
    }));
    expect(call).toContain("Tool call");
    expect(call).toContain(">tool<");
  });

  it("B9: mesaj sayfası başlangıcı ve birleştirme duplike üretmez", () => {
    expect(messagePageStart(0)).toBe(0);
    expect(messagePageStart(50)).toBe(0);
    expect(messagePageStart(250)).toBe(200);
    expect(messagePageStart(399)).toBe(200);
    const prev = [msg({ idx: 1 }), msg({ idx: 2 })];
    const next = [msg({ idx: 2, text: "güncel" }), msg({ idx: 3 })];
    const merged = mergeMessages(prev, next);
    expect(merged.map((m) => m.idx)).toEqual([1, 2, 3]);
    expect(merged[1].text).toBe("güncel");
  });

  it("Y9: 4 MB bütçe kırpmasında önceki sayfa boşluğu kapanır, buton kaybolmaz", () => {
    expect(prevPageRequest(0, null)).toBeNull();
    const r1 = prevPageRequest(200, null);
    expect(r1).toEqual({ offset: 0, limit: 200 });
    // sunucu bütçe nedeniyle 8 mesaj döndürdü: [0..7] geldi, [8..199] boşluk
    const a1 = prevPageAdvance(200, null, 0, 200, 8);
    expect(a1.end).toBe(200);
    expect(a1.gap).toEqual({ next: 8, end: 200, prevStart: 0 });
    expect(prevPageRequest(a1.end, a1.gap)).toEqual({ offset: 8, limit: 192 });
    // boşluk tamamen dolunca sınır 0'a iner, Önceki mesajlar kapanır
    const a2 = prevPageAdvance(a1.end, a1.gap, 8, 192, 192);
    expect(a2).toEqual({ end: 0, gap: null });
    expect(prevPageRequest(a2.end, a2.gap)).toBeNull();
    // tam sayfa gelirse boşluk yok, sınır doğrudan istek offset'ine iner
    const a3 = prevPageAdvance(400, null, 200, 200, 200);
    expect(a3).toEqual({ end: 200, gap: null });
    // T3-5: sayfa yanıtlarındaki truncated bayrağı birleşir
    expect(combineTruncated(false, false)).toBe(false);
    expect(combineTruncated(true, false)).toBe(true);
    expect(combineTruncated(undefined, true)).toBe(true);
  });
});

describe("sohbet listesi ve arama satırı", () => {
  it("oturum satırı sağlayıcı rozeti, başlık, proje, tarih ve mesaj sayısı gösterir", () => {
    const html = renderToStaticMarkup(createElement(SessionRow, { s: session, copy: TR, active: true, onSelect: () => undefined }));
    expect(html).toContain("Claude");
    expect(html).toContain("Islak zemin testi");
    expect(html).toContain("masa");
    expect(html).toContain("12 mesaj");
    expect(html).toContain('aria-current="true"');
  });

  it("arama satırı vurgulu parçayı mark içinde basar", () => {
    const hit: SohbetHit = {
      session_id: session.id, idx: 3, ts: 1794380400000, role: "user", kind: "text", title: null, project: "masa",
      provider: "codex", account_id: null,
      snippet: [{ text: "Islak", hit: true }, { text: " zemin", hit: false }],
    };
    const html = renderToStaticMarkup(createElement(HitRow, { hit, copy: EN, onSelect: () => undefined }));
    expect(html).toContain("Codex");
    expect(html).toContain("<mark>Islak</mark>");
    expect(html).toContain("zemin");
    expect(html).toContain("Untitled session");
  });
});

describe("sohbet okuyucu", () => {
  it("metin ve kod bloğu güvenli basılır", () => {
    const html = renderToStaticMarkup(createElement(MessageCard, {
      m: msg({ text: "Merhaba\n```js\nconst a = 1 < 2;\n```\n<script>alert(1)</script>" }), copy: TR,
    }));
    expect(html).toContain("<pre");
    expect(html.replace(/<\/?span[^>]*>/g, "")).toContain("const a = 1 &lt; 2;");
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
  });

  it("araç çağrısı, araç sonucu ve düşünme katlanabilir bloklardır", () => {
    const call = renderToStaticMarkup(createElement(MessageCard, {
      m: msg({ idx: 1, kind: "tool_call", tool_name: "Read", tool_input_json: '{"file_path":"a.py"}', tokens: 120 }), copy: TR,
    }));
    expect(call).toContain("<details");
    expect(call).toContain("Read");
    expect(call).toContain("Araç çağrısı");
    expect(call).toContain("120 token");
    expect(call).toContain("file_path");
    const result = renderToStaticMarkup(createElement(MessageCard, {
      m: msg({ idx: 2, role: "tool", kind: "tool_result", tool_name: "Read", tool_output_text: "çıktı metni" }), copy: EN,
    }));
    expect(result).toContain("Tool result");
    expect(result).toContain("çıktı metni");
    const think = renderToStaticMarkup(createElement(MessageCard, {
      m: msg({ idx: 3, kind: "thinking", text: "plan" }), copy: EN,
    }));
    expect(think).toContain("Thinking");
    expect(think).toContain("plan");
  });

  it("silme onayı başlık ve uyarıyı basar", () => {
    const html = renderToStaticMarkup(createElement(DeleteConfirm, {
      open: true, title: "Islak zemin testi", copy: TR, busy: false, error: "hata mesajı",
      onCancel: () => undefined, onConfirm: () => undefined,
    }));
    expect(html).toContain("Sohbeti sil");
    expect(html).toContain("Islak zemin testi");
    expect(html).toContain("geri alınamaz");
    expect(html).toContain("hata mesajı");
    expect(renderToStaticMarkup(createElement(DeleteConfirm, {
      open: false, title: "x", copy: TR, busy: false, error: "", onCancel: () => undefined, onConfirm: () => undefined,
    }))).toBe("");
  });
});

describe("sohbet boş durum", () => {
  it("boş bileşen başlık ve ipucu verir", () => {
    const html = renderToStaticMarkup(createElement(SohbetEmpty, { title: TR.bosBaslik, hint: TR.bosIpucu }));
    expect(html).toContain("Henüz arşivde sohbet yok");
    expect(html).toContain("Şimdi tara");
  });

  it("görünüm başlık, arama ve boş liste durumunu çizer", () => {
    const html = renderToStaticMarkup(createElement(Sohbet));
    expect(html).toContain("Sohbet Geçmişi");
    expect(html).toContain("Sohbetlerde ara");
    expect(html).toContain("Henüz arşivde sohbet yok");
    expect(html).toContain("Bir sohbet seç");
    expect(html).not.toContain('role="status"');
  });
});
