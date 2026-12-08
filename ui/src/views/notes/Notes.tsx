// Notlar sekmesi (P21 + Paket C medya): link, metin ve resim/video ekleri; ajanlar tools/notlar.py ile okur.
// Metin yalnız React metni olarak basılır (HTML yok); linkler güvenli open_url yolundan açılır.
import { useEffect, useMemo, useRef, useState } from "react";
import { Paperclip, Trash, Undo2 } from "lucide-react";
import { addNote, attachNoteMedia, deleteNote, detachNoteMedia, openBrowserUrl, setNoteStatus } from "../../app/actions";
import { Button, Dot, EmptyState, Icon, Kbd, Segmented } from "../../components/ui";
import { ago } from "../../lib/format";
import type { Tone } from "../../lib/format";
import { ALLOWED_MEDIA_ACCEPT, uploadNoteMedia, validateDraftFile } from "../../lib/noteMedia";
import { draftError, MAX_NOTE_BYTES, NOTE_STATUS_LABEL, NOTE_STATUSES, splitLinks, visibleNotes } from "../../lib/notes";
import type { NoteFilter } from "../../lib/notes";
import type { Note, NoteMedia, NoteMediaRef, NoteStatus } from "../../lib/protocol.gen";
import type { ConnState } from "../../lib/socket";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { createDraftItem, DraftMediaList, MediaLightbox, NoteMediaTile } from "./NoteMediaParts";
import type { DraftMediaItem } from "./NoteMediaParts";

const UNDO_MS = 5000;
const LONG_CHARS = 600;
const LONG_LINES = 8;
// "İşleniyor" Masa'nın kendi işi: mor accent (kehribar yalnız "sıra sende" demek, P25 §1.4). Nabız yok.
const STATUS_TONE: Record<NoteStatus, Tone> = { acik: "green", isleniyor: "accent", bitti: "gray", arsiv: "gray" };
const SOURCE_LABEL: Record<Note["source"], string> = { masa: "Purrdesk", cli: "ajan", telegram: "Telegram" };

interface PendingDetach {
  key: string;
  noteId: number;
  sha256: string;
}

/** Not metni: düz metin + güvenli linkler (düğme; `href` yok, `window.open` yok). Güvensiz adres düz yazılır. */
export function NoteText({ text, onOpen = openBrowserUrl }: { text: string; onOpen?(url: string): unknown }) {
  return (
    <p className="note-text">
      {splitLinks(text).map((part, i) => {
        if (part.kind === "text") return <span key={i}>{part.value}</span>;
        if (!part.href) return <span key={i} className="note-link-off">{part.value}</span>;
        const href = part.href;
        return (
          <button key={i} type="button" className="note-link" title={`Tarayıcıda aç: ${href}`} onClick={() => void onOpen(href)}>
            {part.value}
          </button>
        );
      })}
    </p>
  );
}

function NoteCard({
  note,
  now,
  port,
  conn,
  hiddenMediaKeys,
  onDelete,
  onDetachMedia,
  onOpenImage,
}: {
  note: Note;
  now: number;
  port: number | null;
  conn: ConnState;
  hiddenMediaKeys: ReadonlySet<string>;
  onDelete(id: number): void;
  onDetachMedia(noteId: number, sha256: string): void;
  onOpenImage(media: NoteMedia, url: string): void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const long = note.text.length > LONG_CHARS || note.text.split("\n").length > LONG_LINES;
  const visibleMedia = (note.media ?? []).filter((m) => !hiddenMediaKeys.has(`${note.id}:${m.sha256}`));

  const change = (status: NoteStatus) => {
    setError("");
    setNoteStatus(note.id, status).catch((e: Error) => setError(e.message || "Durum değiştirilemedi"));
  };

  const attachFiles = async (files: File[]) => {
    if (files.length === 0 || uploading) return;
    setError("");
    for (const f of files) {
      const bad = validateDraftFile(f);
      if (bad) {
        setError(bad);
        return;
      }
    }
    setUploading(true);
    try {
      for (const f of files) {
        const up = await uploadNoteMedia(f);
        await attachNoteMedia(note.id, up.sha256, up.original_name);
      }
    } catch (e) {
      setError((e as Error).message || "Medya eklenemedi");
    } finally {
      setUploading(false);
    }
  };

  return (
    <article
      className="note-card"
      role="listitem"
      aria-label={`Not ${note.id}`}
      data-status={note.status}
      data-drag={dragging}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        const dropped = Array.from(e.dataTransfer.files);
        if (dropped.length > 0) void attachFiles(dropped);
      }}
    >
      <div className="note-head">
        <Dot tone={STATUS_TONE[note.status]} />
        <span className="note-status">{NOTE_STATUS_LABEL[note.status]}</span>
        {note.kind === "link" && <span className="note-tag">link</span>}
        {note.project && <span className="note-tag" title={note.project}>{note.project}</span>}
        {note.source !== "masa" && <span className="meta faint">{SOURCE_LABEL[note.source]}</span>}
        <span className="meta mono faint" title={new Date(note.created_at).toLocaleString("tr-TR")}>#{note.id} · {ago(note.created_at, now)}</span>
        <span className="note-spacer" />
        <input
          ref={fileRef}
          type="file"
          className="sr-only"
          accept={ALLOWED_MEDIA_ACCEPT}
          multiple
          aria-label={`Not ${note.id} medya seç`}
          onChange={(e) => {
            const list = Array.from(e.target.files ?? []);
            e.target.value = "";
            if (list.length > 0) void attachFiles(list);
          }}
        />
        <Button
          variant="ghost"
          disabled={uploading}
          aria-label={`Not ${note.id} medya yükle`}
          title="Resim veya video yükle"
          onClick={() => fileRef.current?.click()}
        >
          <Icon as={Paperclip} size={14} />
        </Button>
        <select className="select" aria-label={`Not ${note.id} durumu`} value={note.status}
          onChange={(e) => change(e.target.value as NoteStatus)}>
          {NOTE_STATUSES.map((s) => <option key={s} value={s}>{NOTE_STATUS_LABEL[s]}</option>)}
        </select>
        <Button variant="ghost" aria-label={`Not ${note.id} sil`} title="Sil (5 sn içinde geri alınabilir)" onClick={() => onDelete(note.id)}>
          <Icon as={Trash} size={14} />
        </Button>
      </div>
      {note.text && (
        <div className="note-body" data-clamped={long && !expanded}>
          <NoteText text={note.text} />
        </div>
      )}
      {long && (
        <button type="button" className="note-more" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {expanded ? "Daralt" : "Devamını göster"}
        </button>
      )}
      {visibleMedia.length > 0 && (
        <div className="note-media-grid" role="list" aria-label={`Not ${note.id} medyaları`}>
          {visibleMedia.map((m) => (
            <NoteMediaTile
              key={m.sha256}
              media={m}
              port={port}
              conn={conn}
              onOpenImage={onOpenImage}
              onDetach={(sha) => onDetachMedia(note.id, sha)}
            />
          ))}
        </div>
      )}
      {note.agent_note && <p className="meta note-agent"><b>Ajan:</b> {note.agent_note}</p>}
      {uploading && <span className="meta faint" role="status">Medya yükleniyor…</span>}
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </article>
  );
}

function NoteForm() {
  const [text, setText] = useState("");
  const [drafts, setDrafts] = useState<DraftMediaItem[]>([]);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const bytes = useMemo(() => new TextEncoder().encode(text).length, [text]);

  const queueFiles = (incoming: File[]) => {
    if (incoming.length === 0) return;
    setError("");
    const accepted: DraftMediaItem[] = [];
    for (const file of incoming) {
      const bad = validateDraftFile(file);
      if (bad) {
        setError(bad);
        continue;
      }
      accepted.push(createDraftItem(file));
    }
    if (accepted.length > 0) setDrafts((prev) => [...prev, ...accepted]);
  };

  const submit = async () => {
    if (busy) return;
    const bad = draftError(text, drafts.length);
    if (bad) { setError(bad); return; }
    setBusy(true);
    setError("");
    try {
      const refs: NoteMediaRef[] = [];
      const seen = new Set<string>();
      for (const item of drafts) {
        const uploaded = await uploadNoteMedia(item.file);
        if (!seen.has(uploaded.sha256)) {
          seen.add(uploaded.sha256);
          refs.push({ sha256: uploaded.sha256, original_name: uploaded.original_name });
        }
      }
      await addNote(text, refs);
      setText("");
      setDrafts([]);
    } catch (e) {
      setError((e as Error).message || "Not eklenemedi");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="note-form"
      data-drag={dragging}
      onSubmit={(e) => { e.preventDefault(); void submit(); }}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        const dropped = Array.from(e.dataTransfer.files);
        if (dropped.length > 0) queueFiles(dropped);
      }}
    >
      <textarea
        className="input note-input"
        aria-label="Not metni"
        rows={4}
        value={text}
        placeholder="Link, serbest metin ya da resim/video bırak (yapıştır veya sürükle)…"
        onChange={(e) => { setText(e.target.value); if (error) setError(""); }}
        onPaste={(e) => {
          const items = Array.from(e.clipboardData?.items ?? []);
          const files: File[] = [];
          for (const it of items) {
            if (it.kind === "file") {
              const f = it.getAsFile();
              if (f) files.push(f);
            }
          }
          if (files.length > 0) {
            queueFiles(files);
            if (!e.clipboardData.getData("text/plain")) e.preventDefault();
          }
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void submit(); }
        }}
      />
      <DraftMediaList
        items={drafts}
        disabled={busy}
        onRemove={(id) => setDrafts((prev) => prev.filter((x) => x.id !== id))}
      />
      <div className="note-form-row">
        <input
          ref={fileRef}
          type="file"
          className="sr-only"
          accept={ALLOWED_MEDIA_ACCEPT}
          multiple
          aria-label="Medya dosyası seç"
          onChange={(e) => {
            const list = Array.from(e.target.files ?? []);
            e.target.value = "";
            queueFiles(list);
          }}
        />
        <Button
          variant="ghost"
          disabled={busy}
          onClick={() => fileRef.current?.click()}
          title="PNG, JPEG, GIF, WEBP, MP4 veya WEBM seç"
        >
          <Icon as={Paperclip} size={14} />Medya seç
        </Button>
        {error ? <span className="meta error-text" role="alert">{error}</span>
          : <span className="meta faint" data-over={bytes > MAX_NOTE_BYTES}>{bytes > 0 ? `${Math.ceil(bytes / 1024)} / 16 KiB` : ""}</span>}
        <span className="note-spacer" />
        <Kbd>Ctrl+Enter</Kbd>
        <Button variant="primary" type="submit" disabled={busy || (!text.trim() && drafts.length === 0)}>
          {busy && drafts.length > 0 ? "Yükleniyor…" : "Ekle"}
        </Button>
      </div>
    </form>
  );
}

export function Notes() {
  const notes = useStore((s) => s.notes);
  const conn = useStore((s) => s.conn);
  const daemonPort = useStore((s) => s.daemonPort);
  const now = useNow();
  const [filter, setFilter] = useState<NoteFilter>("acik");
  const [pending, setPending] = useState<number[]>([]);
  const [pendingDetaches, setPendingDetaches] = useState<PendingDetach[]>([]);
  const [deleteError, setDeleteError] = useState("");
  const [lightbox, setLightbox] = useState<{ media: NoteMedia; url: string } | null>(null);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());
  const detachTimers = useRef(new Map<string, { timer: ReturnType<typeof setTimeout>; noteId: number; sha256: string }>());

  const commit = (id: number) => {
    timers.current.delete(id);
    setPending((p) => p.filter((x) => x !== id));
    deleteNote(id).catch((e: Error) => setDeleteError(e.message || "Not silinemedi"));
  };
  const remove = (id: number) => {
    if (timers.current.has(id)) return;
    setDeleteError("");
    setPending((p) => [...p, id]);
    timers.current.set(id, setTimeout(() => commit(id), UNDO_MS));
  };

  const commitDetach = (key: string, noteId: number, sha256: string) => {
    detachTimers.current.delete(key);
    setPendingDetaches((p) => p.filter((x) => x.key !== key));
    detachNoteMedia(noteId, sha256).catch((e: Error) => setDeleteError(e.message || "Ek kaldırılamadı"));
  };
  const removeMedia = (noteId: number, sha256: string) => {
    const key = `${noteId}:${sha256}`;
    if (detachTimers.current.has(key)) return;
    setDeleteError("");
    setPendingDetaches((p) => [...p, { key, noteId, sha256 }]);
    const timer = setTimeout(() => commitDetach(key, noteId, sha256), UNDO_MS);
    detachTimers.current.set(key, { timer, noteId, sha256 });
  };

  const undo = () => {
    for (const t of timers.current.values()) clearTimeout(t);
    timers.current.clear();
    for (const entry of detachTimers.current.values()) clearTimeout(entry.timer);
    detachTimers.current.clear();
    setPending([]);
    setPendingDetaches([]);
  };

  // Sayfadan çıkılırsa bekleyen silmeler ve ek kaldırmalar hemen uygulanır (geri alma penceresi sayfaya bağlı).
  useEffect(() => () => {
    const left = [...timers.current.entries()];
    timers.current.clear();
    for (const [id, t] of left) {
      clearTimeout(t);
      deleteNote(id).catch(() => undefined);
    }
    const leftMedia = [...detachTimers.current.values()];
    detachTimers.current.clear();
    for (const entry of leftMedia) {
      clearTimeout(entry.timer);
      detachNoteMedia(entry.noteId, entry.sha256).catch(() => undefined);
    }
  }, []);

  const hidden = useMemo(() => new Set(pending), [pending]);
  const hiddenMediaKeys = useMemo(() => new Set(pendingDetaches.map((d) => d.key)), [pendingDetaches]);
  const shown = useMemo(() => visibleNotes(notes, filter, hidden), [notes, filter, hidden]);
  const total = notes.length - pending.filter((id) => notes.some((n) => n.id === id)).length;

  const undoMessage = (() => {
    if (pending.length > 0 && pendingDetaches.length > 0) {
      return `${pending.length} not ve ${pendingDetaches.length} ek silindi.`;
    }
    if (pending.length > 0) return pending.length === 1 ? "Not silindi." : `${pending.length} not silindi.`;
    if (pendingDetaches.length > 0) {
      return pendingDetaches.length === 1 ? "Ek kaldırıldı." : `${pendingDetaches.length} ek kaldırıldı.`;
    }
    return "";
  })();

  return (
    <div className="view-pad notes-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">Notlar</h1>
          <p className="meta" title="Ajanlar bu kuyruğu tools/notlar.py ile okur.">
            Ajan kuyruğuna link, metin veya resim/video bırak; ajanlar &quot;notlara bak&quot; deyince buradan okuyup işler.
          </p>
        </div>
        <Button variant="ghost" onClick={() => useStore.getState().set({ noteOpen: true })}
          title="Vault inbox dosyasına tek satırlık hızlı not ekle">
          Vault inbox&apos;a hızlı not
        </Button>
      </div>

      <section className="box" aria-label="Not ekle">
        <NoteForm />
      </section>

      <section className="box" aria-label="Not listesi">
        <div className="group-head">
          <h2 className="section-label">{filter === "acik" ? "Açık notlar" : "Tüm notlar"}</h2>
          <span className="meta faint">{shown.length} / {total}</span>
          <span className="note-spacer" />
          <Segmented<NoteFilter> label="Not filtresi" value={filter} onChange={setFilter}
            options={[{ id: "acik", label: "Açık" }, { id: "tumu", label: "Tümü" }]} />
        </div>
        {undoMessage && (
          <div className="note-undo" role="status">
            <span>{undoMessage}</span>
            <Button variant="ghost" onClick={undo}><Icon as={Undo2} size={14} />Geri al</Button>
          </div>
        )}
        {deleteError && <span className="meta error-text" role="alert">Silinemedi: {deleteError}</span>}
        {shown.length === 0 ? (
          <EmptyState title={filter === "acik" ? "Açık not yok" : "Not yok"}
            hint={filter === "acik" && total > 0 ? "Bitmiş ve arşivlenmiş notlar Tümü'nde." : "Yukarıdan link, metin ya da medya ekleyebilirsin."} />
        ) : (
          <div className="note-list list-motion" role="list" aria-label="Notlar">
            {shown.map((n) => (
              <NoteCard
                key={n.id}
                note={n}
                now={now}
                port={daemonPort}
                conn={conn}
                hiddenMediaKeys={hiddenMediaKeys}
                onDelete={remove}
                onDetachMedia={removeMedia}
                onOpenImage={(media, url) => setLightbox({ media, url })}
              />
            ))}
          </div>
        )}
      </section>

      <MediaLightbox item={lightbox} onClose={() => setLightbox(null)} />
    </div>
  );
}
