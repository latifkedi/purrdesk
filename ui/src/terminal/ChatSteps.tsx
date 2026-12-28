// Sohbet görünümünde araç adımları: tek satırlık anlatım, dosya değişikliği farkı, komut çıktısı ve hata durumu.
import { memo, useMemo, useState } from "react";
import { Bot, Check, ChevronRight, CircleHelp, CircleSlash, Copy, FilePen, FileText, Globe, ListChecks, LoaderCircle, Search, SquareTerminal, Wrench, X } from "lucide-react";
import { Icon } from "../components/ui";
import { RichText } from "../components/RichText";
import { copyText } from "../lib/buildInfo";
import { shown } from "../lib/diff";
import { t } from "../lib/dil";
import { editView, groupText, outputState, stepKind, stepName } from "./toolSteps";
import type { FileEdit, StepKind } from "./toolSteps";
import { shortPath } from "./chatView";
import type { ChatItem, ToolCall } from "./chatView";

const ICONS: Record<StepKind, typeof Wrench> = {
  ask: CircleHelp, read: FileText, edit: FilePen, cmd: SquareTerminal, search: Search, web: Globe, agent: Bot, plan: ListChecks, other: Wrench,
};
const DIFF_FOLD = 40;
const OUT_FOLD = 14;

export function EditDiff({ edit, startOpen = false }: { edit: FileEdit; startOpen?: boolean }) {
  const [open, setOpen] = useState(startOpen);
  const [all, setAll] = useState(false);
  const view = useMemo(() => editView(edit), [edit]);
  const rows = all ? view.rows : view.rows.slice(0, DIFF_FOLD);
  const what = edit.mode === "delete" ? t("silindi", "deleted") : edit.mode === "new" ? t("yazıldı", "written") : "";
  return (
    <div className="chat-edit" data-open={open || undefined}>
      <button type="button" className="chat-edit-head" aria-expanded={open} disabled={!view.rows.length} title={edit.path} onClick={() => setOpen((v) => !v)}>
        <Icon as={FilePen} size={13} />
        <span className="chat-edit-path mono"><bdi>{shortPath(edit.path)}</bdi></span>
        {what && <span className="meta faint">{what}</span>}
        {view.add > 0 && <span className="chat-plus mono">+{view.add}</span>}
        {view.del > 0 && <span className="chat-minus mono">−{view.del}</span>}
        {view.rows.length > 0 && <span className="chat-tools-chev"><Icon as={ChevronRight} size={13} /></span>}
      </button>
      {open && (
        <div className="chat-diff" role="region" aria-label={t(`${shortPath(edit.path)} değişikliği`, `Change in ${shortPath(edit.path)}`)} tabIndex={0}>
          <div className="chat-diff-body">
            {rows.map((r, i) => (
              <span key={i} className="chat-diff-line" data-kind={r.kind}>
                <i aria-hidden={r.kind === "ctx" || undefined}>{r.kind === "add" ? "+" : r.kind === "del" ? "−" : " "}</i>{r.kind === "gap" ? "⋯" : shown(r.text) || " "}
              </span>
            ))}
          </div>
          {view.rows.length > DIFF_FOLD && (
            <button type="button" className="chat-more" aria-expanded={all} onClick={() => setAll((v) => !v)}>
              {all ? t("Kısalt", "Show less") : t(`Tümünü göster (${view.rows.length} satır)`, `Show all (${view.rows.length} lines)`)}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function Output({ text, tail, rich }: { text: string; tail: boolean; rich: boolean }) {
  const [all, setAll] = useState(false);
  const [copied, setCopied] = useState(false);
  const lines = useMemo(() => text.replace(/\s+$/, "").split("\n"), [text]);
  const long = lines.length > OUT_FOLD + 3;
  // Hatada işe yarayan kısım sondadır: katlıyken son satırlar görünür.
  const part = !long || all ? lines : tail ? lines.slice(-OUT_FOLD) : lines.slice(0, OUT_FOLD);
  return (
    <div className="chat-tool-out" data-all={all || undefined}>
      <button type="button" className="chat-out-copy" aria-label={t("Çıktıyı kopyala", "Copy output")} title={copied ? t("Kopyalandı", "Copied") : t("Çıktıyı kopyala", "Copy output")}
        onClick={() => void copyText(text).then((ok) => { setCopied(ok); if (ok) setTimeout(() => setCopied(false), 1400); })}>
        <Icon as={copied ? Check : Copy} size={12} />
      </button>
      {rich
        ? <div className="chat-out-rich"><RichText text={part.join("\n")} /></div>
        : <pre tabIndex={0}>{long && !all && tail ? "…\n" : ""}{part.map((l) => shown(l)).join("\n")}</pre>}
      {long && (
        <button type="button" className="chat-more" aria-expanded={all} onClick={() => setAll((v) => !v)}>
          {all ? t("Kısalt", "Show less") : t(`Tümünü göster (${lines.length} satır)`, `Show all (${lines.length} lines)`)}
        </button>
      )}
    </div>
  );
}

function StepMark({ call, live }: { call: ToolCall; live: boolean }) {
  const st = outputState(call.output);
  if (st === "error") return <span className="chat-step-mark" data-st="error" role="img" aria-label={t("hata", "error")}><Icon as={X} size={12} /></span>;
  if (st === "denied") return <span className="chat-step-mark" data-st="denied" role="img" aria-label={t("izin verilmedi", "not allowed")}><Icon as={CircleSlash} size={12} /></span>;
  if (st === "none") return live ? <span className="chat-step-mark" data-st="live" role="img" aria-label={t("sürüyor", "running")}><Icon as={LoaderCircle} size={12} /></span> : <span className="chat-step-mark" />;
  return <span className="chat-step-mark" data-st="ok" role="img" aria-label={t("tamam", "done")}><Icon as={Check} size={12} /></span>;
}

function Step({ call, live }: { call: ToolCall; live: boolean }) {
  const st = outputState(call.output);
  const [open, setOpen] = useState(false);
  // Başarılı dosya değişikliğinde aracın "dosya güncellendi" çıktısı yeni bir şey söylemez; fark zaten görünür.
  const out = call.output && !(call.edits && st === "ok") ? call.output : "";
  return (
    <li className="chat-step" data-st={st}>
      <button type="button" className="chat-step-head" aria-expanded={out ? open : undefined} disabled={!out} onClick={() => setOpen((v) => !v)} title={call.summary || undefined}>
        <StepMark call={call} live={live} />
        <b className="mono">{stepName(call.name)}</b>
        <span className="chat-step-sum mono" >{call.edits ? "" : call.summary}</span>
        {out && <span className="chat-tools-chev" data-open={open || undefined}><Icon as={ChevronRight} size={12} /></span>}
      </button>
      {call.edits?.map((e, i) => <EditDiff key={i} edit={e} />)}
      {open && out && <Output text={out} tail={st === "error"} rich={st === "ok" && stepKind(call.name) === "agent"} />}
    </li>
  );
}

/** live: konuşmanın son öğesi ve ajan çalışıyor: süren adım kapalıyken de görünür. */
export const Tools = memo(function Tools({ item, live, hit, find }: { item: Extract<ChatItem, { kind: "tools" }>; live: boolean; hit: boolean; find: boolean }) {
  const [open, setOpen] = useState<boolean | null>(null);
  const shownOpen = open ?? find;
  const failed = item.calls.filter((c) => outputState(c.output) === "error").length;
  const denied = item.calls.filter((c) => outputState(c.output) === "denied").length;
  const kinds = [...new Set(item.calls.map((c) => (c.edits ? "edit" : stepKind(c.name))))];
  const running = live ? item.calls.find((c) => c.output === undefined) : undefined;
  const edits = item.calls.flatMap((c) => (c.edits && outputState(c.output) !== "error" && outputState(c.output) !== "denied" ? c.edits : []));
  return (
    <div className="chat-tools" data-idx={item.idx} data-hit={hit || undefined} data-open={shownOpen || undefined}>
      <button type="button" className="chat-tools-head" aria-expanded={shownOpen} onClick={() => setOpen(!shownOpen)}>
        <Icon as={kinds.length === 1 ? ICONS[kinds[0]] : Wrench} size={13} />
        <span className="chat-tools-text">{groupText(item.calls)}</span>
        {failed > 0 && <span className="chat-tools-bad">{t(`${failed} hata`, `${failed} failed`)}</span>}
        {denied > 0 && <span className="chat-tools-no">{t("izin verilmedi", "not allowed")}</span>}
        <span className="chat-tools-chev"><Icon as={ChevronRight} size={13} /></span>
      </button>
      {shownOpen ? (
        <ol className="chat-tools-list">{item.calls.map((c, i) => <Step key={i} call={c} live={live} />)}</ol>
      ) : (
        <>
          {edits.length > 0 && <div className="chat-edits">{edits.map((e, i) => <EditDiff key={i} edit={e} />)}</div>}
          {running && !running.edits && (
            <p className="chat-tools-now"><StepMark call={running} live /><b className="mono">{stepName(running.name)}</b> <span className="mono">{running.summary}</span></p>
          )}
        </>
      )}
    </div>
  );
});
