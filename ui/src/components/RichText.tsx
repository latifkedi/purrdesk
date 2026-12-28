// v4: ajan mesajları için ortak biçimli metin (sohbet görünümü ve Sohbet Geçmişi). Kod çitleri dil başlığı ve
// Kopyala düğmesiyle; geri kalanı küçük güvenli Markdown okuyucusundan (terminal/chatMarkdown) geçer. HTML yorumlanmaz.
import { memo, useMemo, useState } from "react";
import { Check, Copy } from "lucide-react";
import { Icon } from "./ui";
import { splitCodeBlocks } from "../lib/sohbet";
import { copyText } from "../lib/buildInfo";
import { t } from "../lib/dil";
import { parseBlocks, parseInline, taskItem } from "../terminal/chatMarkdown";
import type { Block } from "../terminal/chatMarkdown";
import { tintCode } from "../terminal/codeTint";

/** Bağlantı uygulama penceresini götürmez: terminaldeki gibi iç tarayıcıda açılır. Adres üstüne gelince görünür. */
function openLink(e: React.MouseEvent, href: string) {
  e.preventDefault();
  void import("../app/actions").then((m) => m.openBrowserUrl(href, { preferSplit: true })).catch(() => undefined);
}

function Rich({ text }: { text: string }) {
  return (
    <>
      {parseInline(text).map((p, i) => {
        if (p.kind === "code") return <code key={i} className="chat-inline-code">{p.value}</code>;
        if (p.kind === "link") return <a key={i} className="chat-link" href={p.href} title={p.href} onClick={(e) => openLink(e, p.href)} onAuxClick={(e) => openLink(e, p.href)}>{p.value}</a>;
        if (p.kind === "text") return <span key={i}>{p.value}</span>;
        // Kalın içindeki `kod` ve bağlantı da okunur.
        const Tag = p.kind === "bold" ? "strong" : p.kind === "em" ? "em" : "del";
        return <Tag key={i}>{/[`*_~[]|https?:/.test(p.value) ? <Rich text={p.value} /> : p.value}</Tag>;
      })}
    </>
  );
}

/** Bu kadar satırdan uzun kod katlı gelir; tamamı tek tıkla açılır. */
export const CODE_FOLD = 24;

export function CodeBlock({ lang, value, label }: { lang: string; value: string; label?: string }) {
  const [copied, setCopied] = useState<"" | "ok" | "fail">("");
  const [open, setOpen] = useState(false);
  const name = label ?? t("kod", "code");
  const lines = useMemo(() => value.split("\n"), [value]);
  const long = lines.length > CODE_FOLD + 4;
  const isDiff = /^(?:diff|patch)$/i.test(lang);
  const body = long && !open ? lines.slice(0, CODE_FOLD) : lines;
  const text = body.join("\n");
  const tint = useMemo(() => (isDiff ? [] : tintCode(lang, text)), [isDiff, lang, text]);
  // Clipboard API reddederse (odak/izin) gizli textarea yedeği denenir; ikisi de olmazsa kullanıcıya söylenir.
  const copy = () => {
    void copyText(value).then((ok) => {
      setCopied(ok ? "ok" : "fail");
      setTimeout(() => setCopied(""), 1400);
    });
  };
  return (
    <div className="chat-code" data-folded={(long && !open) || undefined}>
      <div className="chat-code-head">
        <span className="mono">{lang || name}</span>
        <button type="button" className="chat-code-copy" onClick={copy} aria-label={t("Kodu kopyala", "Copy code")}>
          <Icon as={copied === "ok" ? Check : Copy} size={13} />{copied === "ok" ? t("Kopyalandı", "Copied") : copied === "fail" ? t("Kopyalanamadı", "Copy failed") : t("Kopyala", "Copy")}
        </button>
      </div>
      <pre aria-label={lang ? `${name}: ${lang}` : name}>
        <code>{isDiff
          ? body.map((l, i) => <span key={i} className="chat-diff-line" data-kind={/^\+(?!\+\+ )/.test(l) ? "add" : /^-(?!-- )/.test(l) ? "del" : l.startsWith("@@") ? "gap" : "ctx"}>{l || " "}</span>)
          : tint.map((x, i) => (x.kind ? <span key={i} data-tint={x.kind}>{x.value}</span> : x.value))}</code>
      </pre>
      {long && (
        <button type="button" className="chat-more" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? t("Kısalt", "Show less") : t(`Tümünü göster (${lines.length} satır)`, `Show all (${lines.length} lines)`)}
        </button>
      )}
    </div>
  );
}

function List({ block }: { block: Extract<Block, { kind: "ul" | "ol" }> }) {
  const items = block.items.map((it, n) => {
    const task = block.kind === "ul" ? taskItem(it) : null;
    return (
      <li key={n} data-task={task ? (task.done ? "done" : "open") : undefined}>
        {task && <span className="chat-task" role="img" aria-label={task.done ? t("tamam", "done") : t("açık", "open")}>{task.done && <Icon as={Check} size={11} />}</span>}
        <Rich text={task ? task.text : it} />
        {block.sub?.[n] && <Blocks blocks={block.sub[n]} />}
      </li>
    );
  });
  return block.kind === "ul" ? <ul className="chat-list-ul">{items}</ul> : <ol className="chat-list-ol" start={block.start}>{items}</ol>;
}

function Blocks({ blocks }: { blocks: readonly Block[] }) {
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.kind) {
          case "h": return <p key={i} className="chat-h" role="heading" aria-level={Math.min(6, b.level + 2)} data-level={b.level}><Rich text={b.text} /></p>;
          case "ul": case "ol": return <List key={i} block={b} />;
          case "quote": return <blockquote key={i} className="chat-quote"><Rich text={b.text} /></blockquote>;
          case "hr": return <hr key={i} className="chat-hr" />;
          case "table": return (
            <div key={i} className="chat-table" tabIndex={0} role="region" aria-label={t("Tablo", "Table")}>
              <table>
                <thead><tr>{b.head.map((c, n) => <th key={n} data-align={b.align[n] ?? undefined}><Rich text={c} /></th>)}</tr></thead>
                <tbody>{b.rows.map((r, k) => <tr key={k}>{r.map((c, n) => <td key={n} data-align={b.align[n] ?? undefined}><Rich text={c} /></td>)}</tr>)}</tbody>
              </table>
            </div>
          );
          default: return <p key={i} className="chat-text"><Rich text={b.text} /></p>;
        }
      })}
    </>
  );
}

export const RichText = memo(function RichText({ text, codeLabel }: { text: string; codeLabel?: string }) {
  const blocks = useMemo(() => splitCodeBlocks(text).map((b) => (
    b.kind === "code" ? b : { ...b, parsed: parseBlocks(b.value) }
  )), [text]);
  return (
    <>
      {blocks.map((b, i) => b.kind === "code"
        ? <CodeBlock key={i} lang={b.lang} value={b.value} label={codeLabel} />
        : <Blocks key={i} blocks={b.parsed} />)}
    </>
  );
});
