// v0.4 P4: Veri Kaynakları Rehberi (13 kaynak TR+EN) ve 5 Yerel Ayrıştırıcı UI bileşeni.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { uiLang } from "../../lib/dil";
import { Database, ExternalLink, FileCheck2, Lock, ShieldAlert, ShieldCheck } from "lucide-react";
import {
  closeImporter,
  commitImportData,
  fetchImportSources,
  previewImportData,
} from "../../app/actions/importerActions";
import type {
  IcerialCommitParams,
  IcerialCommitResult,
  IcerialGuideSource,
  IcerialPreviewParams,
  IcerialPreviewResult,
  IcerialSourcesResult,
} from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { icerialCopy } from "../../metin/en";
import { PathInput } from "../PathInput";
import { Button, Dialog, Icon, Input, Segmented } from "../ui";
import {
  canCommitPreview,
  countByParser,
  filterSources,
  formatBytes,
  isHttpUrl,
  requiresSenderForMessages,
} from "./importerLogic";
import type { IcerialLang, ImporterFilter } from "./importerLogic";
import "./importer.css";

export interface ImportGuideViewProps {
  data: IcerialSourcesResult;
  onChangeLang(lang: IcerialLang): Promise<void>;
  onPreview(params: IcerialPreviewParams): Promise<{ data: IcerialPreviewResult | null; error: string | null }>;
  onCommit(params: IcerialCommitParams): Promise<{ data: IcerialCommitResult | null; error: string | null }>;
  onClose(): void;
}

export function ImportGuideView({
  data,
  onChangeLang,
  onPreview,
  onCommit,
  onClose,
}: ImportGuideViewProps) {
  const lang: IcerialLang = data.lang ?? uiLang();
  const copy = icerialCopy(lang);
  const [filter, setFilter] = useState<ImporterFilter>("all");
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string>(() => data.sources[0]?.id ?? "bookmarks");
  const [filePath, setFilePath] = useState("");
  const [rawDirOverride, setRawDirOverride] = useState<string>(data.raw_data_dir || "");
  const [selectedSender, setSelectedSender] = useState("");
  const [selectedChat, setSelectedChat] = useState("");
  const [includeMessages, setIncludeMessages] = useState(false);
  const [writeToVault, setWriteToVault] = useState(true);
  const [confirmRecognized, setConfirmRecognized] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<IcerialPreviewResult | null>(null);
  const [commitResult, setCommitResult] = useState<IcerialCommitResult | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const counts = useMemo(() => countByParser(data.sources), [data.sources]);
  const filtered = useMemo(
    () => filterSources(data.sources, filter, query),
    [data.sources, filter, query],
  );
  // Dosya yazıldıysa kaynak sabittir: arama/filtre onu listeden düşürünce dosya başka kaynağın kaydına yazılmasın.
  const hasFile = filePath !== "";
  const activeSource: IcerialGuideSource | undefined = useMemo(
    () => filtered.find((s) => s.id === selectedId)
      ?? (hasFile ? data.sources.find((s) => s.id === selectedId) : undefined) ?? filtered[0] ?? data.sources[0],
    [filtered, selectedId, data.sources, hasFile],
  );

  // Kaynak ya da dosya değişince süren önizleme bırakılır: geç gelen yanıt yeni seçimin önizlemesi sanılmasın.
  const previewSeq = useRef(0);
  const previewing = useRef(false);
  const dropPreview = () => {
    previewSeq.current += 1;
    if (previewing.current) {
      previewing.current = false;
      setBusy(false);
    }
    setPreview(null);
  };

  const selectSource = (id: string) => {
    setSelectedId(id);
    dropPreview();
    setCommitResult(null);
    setError(null);
    setSelectedSender("");
    setSelectedChat("");
    setIncludeMessages(false);
    setConfirmRecognized(false);
  };

  const runPreview = useCallback(
    async (overrides?: { sender?: string; chat?: string; includeMsgs?: boolean }) => {
      if (!activeSource) return;
      const trimmedPath = filePath.trim();
      if (!trimmedPath) return;
      const seq = ++previewSeq.current;
      previewing.current = true;
      setBusy(true);
      setError(null);
      setCommitResult(null);
      const sender = overrides?.sender ?? selectedSender;
      const chat = overrides?.chat ?? selectedChat;
      const inc = overrides?.includeMsgs ?? includeMessages;
      const res = await onPreview({
        source_id: activeSource.id,
        file_path: trimmedPath,
        lang,
        raw_data_dir: rawDirOverride.trim() || undefined,
        selected_sender: sender.trim() || undefined,
        selected_chat: chat.trim() || undefined,
        include_messages: inc,
      });
      if (!mounted.current || seq !== previewSeq.current) return;
      previewing.current = false;
      setBusy(false);
      if (res.error || !res.data) {
        setError(res.error || copy.hataOnizleme);
        setPreview(null);
        return;
      }
      setPreview(res.data);
    },
    [activeSource, copy.hataOnizleme, filePath, includeMessages, lang, onPreview, rawDirOverride, selectedChat, selectedSender],
  );

  const runCommit = async () => {
    if (!activeSource || !preview || !canCommitPreview(preview, writeToVault, confirmRecognized, busy)) return;
    setBusy(true);
    setError(null);
    const res = await onCommit({
      source_id: activeSource.id,
      file_path: filePath.trim(),
      lang,
      raw_data_dir: rawDirOverride.trim() || undefined,
      selected_sender: selectedSender.trim() || undefined,
      selected_chat: selectedChat.trim() || undefined,
      include_messages: includeMessages,
      write_to_vault: writeToVault,
      confirm_vault_write: confirmRecognized || preview.vault_mode !== "taninan_vault",
    });
    if (!mounted.current) return;
    setBusy(false);
    if (res.error || !res.data) {
      setError(res.error || copy.hataKayit);
      return;
    }
    setCommitResult(res.data);
  };

  const handleLangSwitch = async (next: IcerialLang) => {
    if (next === lang || busy) return;
    setPreview(null);
    setCommitResult(null);
    await onChangeLang(next);
  };

  /** Gönderen, sohbet ve vault onayı önceki dosyaya aitti: yeni dosyaya taşınmaz. */
  const changeFile = (path: string) => {
    if (activeSource) setSelectedId(activeSource.id); // dosya, o an ekranda duran kaynağındır
    setFilePath(path);
    dropPreview();
    setCommitResult(null);
    setError(null);
    setSelectedSender("");
    setSelectedChat("");
    setIncludeMessages(false);
    setConfirmRecognized(false);
  };

  const isChatSource = activeSource?.id === "whatsapp" || activeSource?.id === "telegram";
  const senderRequiredForMsgs = activeSource ? requiresSenderForMessages(activeSource.id, selectedSender) : false;

  return (
    <div className="importer-root" data-testid="icerial-rehber">
      <div className="dialog-body importer-body">
        <span className="meta">{copy.altBaslik}</span>

        <div className="importer-toolbar">
          <Segmented
            label={copy.filtreEtiket}
            value={filter}
            options={[
              { id: "all", label: copy.filtreTumu(counts.all) },
              { id: "parser", label: copy.filtreAyristirici(counts.parser) },
              { id: "guide", label: copy.filtreRehber(counts.guide) },
            ]}
            onChange={(v) => setFilter(v as ImporterFilter)}
          />
          <Segmented
            label={copy.dilEtiket}
            value={lang}
            options={[{ id: "tr", label: "TR" }, { id: "en", label: "EN" }]}
            onChange={(v) => void handleLangSwitch(v as IcerialLang)}
          />
        </div>

        <div className="importer-privacy" data-testid="icerial-gizlilik">
          <span className="importer-privacy-head">
            <Icon as={ShieldCheck} size={15} />
            {copy.gizlilikBaslik}
          </span>
          <span className="meta">{copy.gizlilikAciklama}</span>
        </div>

        <div className="importer-layout">
          <aside className="importer-sidebar" aria-label={copy.filtreEtiket}>
            <Input
              aria-label={copy.aramaYer}
              placeholder={copy.aramaYer}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <div className="importer-list" role="listbox" aria-label={copy.baslik}>
              {filtered.map((src) => (
                <button
                  key={src.id}
                  type="button"
                  role="option"
                  aria-selected={activeSource?.id === src.id}
                  className="importer-source-btn"
                  data-active={activeSource?.id === src.id}
                  data-testid={`icerial-kaynak-${src.id}`}
                  onClick={() => selectSource(src.id)}
                >
                  <span className="importer-source-name">{src.name}</span>
                  <div className="importer-source-tags">
                    <span className={src.has_parser ? "importer-badge importer-badge-parser" : "importer-badge"}>
                      {src.has_parser ? copy.ayristiriciRozet : copy.rehberRozet}
                    </span>
                    {src.default_sensitivity === "E4" && (
                      <span className="importer-badge importer-badge-e4">
                        <Icon as={Lock} size={11} />
                        E4
                      </span>
                    )}
                  </div>
                </button>
              ))}
            </div>
          </aside>

          {activeSource && (
            <section className="importer-detail" data-testid="icerial-detay">
              <div className="importer-badges">
                <span className={activeSource.has_parser ? "importer-badge importer-badge-parser" : "importer-badge"}>
                  <Icon as={Database} size={12} />
                  {activeSource.has_parser ? copy.ayristiriciRozet : copy.rehberRozet}
                </span>
                <span className={activeSource.default_sensitivity === "E4" ? "importer-badge importer-badge-e4" : "importer-badge"}>
                  <Icon as={activeSource.default_sensitivity === "E4" ? ShieldAlert : ShieldCheck} size={12} />
                  {activeSource.default_sensitivity === "E4" ? copy.e4Rozet : copy.e3Rozet}
                </span>
                <span className="importer-badge">
                  {copy.zorlukEtiket}: {copy.zorluk[activeSource.difficulty]}
                </span>
              </div>

              <h3 className="importer-title">{activeSource.name}</h3>

              <div className="importer-meta-grid">
                <div className="importer-meta-cell">
                  <span className="meta faint">{copy.sureEtiket}</span>
                  <span className="meta">{activeSource.expected_duration}</span>
                </div>
                <div className="importer-meta-cell">
                  <span className="meta faint">{copy.bicimEtiket}</span>
                  <span className="meta mono">{activeSource.formats.join(", ")}</span>
                </div>
                <div className="importer-meta-cell">
                  <span className="meta faint">{copy.enDegerliEtiket}</span>
                  <span className="meta">{activeSource.best_data}</span>
                </div>
              </div>

              <div className="importer-field">
                <span className="meta faint">{copy.resmiBaglanti}</span>
                <div className="importer-url-row">
                  {[activeSource.official_url, ...(activeSource.secondary_urls ?? [])].map((url) =>
                    isHttpUrl(url) ? (
                      <a
                        key={url}
                        className="importer-url-chip"
                        href={url}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        <Icon as={ExternalLink} size={12} />
                        {url}
                      </a>
                    ) : (
                      <span key={url} className="importer-url-chip">{url}</span>
                    ),
                  )}
                </div>
              </div>

              <div className="importer-field">
                <span className="launch-name">{copy.adimlarBaslik}</span>
                <ol className="importer-steps">
                  {activeSource.steps.map((step, i) => (
                    <li key={i}>{step}</li>
                  ))}
                </ol>
              </div>

              <div className="importer-warn" role="note">
                {activeSource.privacy_note}
              </div>

              <div className="importer-panel" data-testid="icerial-yerel-panel">
                <span className="launch-name">{copy.yerelIslemBaslik}</span>

                <label className="importer-field">
                  <span className="meta">{copy.dosyaYoluEtiket}</span>
                  <PathInput kind="file"
                    data-testid="icerial-dosya-yolu"
                    placeholder={copy.dosyaYoluYer}
                    value={filePath}
                    onChange={changeFile}
                  />
                </label>

                <label className="importer-field">
                  <span className="meta">{copy.hamVeriKlasorEtiket}</span>
                  <PathInput
                    data-testid="icerial-ham-veri-yolu"
                    value={rawDirOverride}
                    onChange={setRawDirOverride}
                  />
                </label>

                {preview && activeSource.id === "whatsapp" && (preview.available_senders?.length ?? 0) > 0 && (
                  <label className="importer-field">
                    <span className="meta">{copy.gondericiEtiket}</span>
                    <select
                      className="importer-select"
                      value={selectedSender}
                      onChange={(e) => {
                        const next = e.target.value;
                        setSelectedSender(next);
                        if (!next) setIncludeMessages(false);
                        void runPreview({ sender: next, includeMsgs: next ? includeMessages : false });
                      }}
                    >
                      <option value="">{copy.gondericiSecilmedi}</option>
                      {preview.available_senders?.map((s) => (
                        <option key={s.id} value={s.id}>{s.label} ({s.count})</option>
                      ))}
                    </select>
                  </label>
                )}

                {preview && activeSource.id === "telegram" && (preview.available_chats?.length ?? 0) > 1 && (
                  <label className="importer-field">
                    <span className="meta">{copy.sohbetEtiket}</span>
                    <select
                      className="importer-select"
                      value={selectedChat}
                      onChange={(e) => {
                        const next = e.target.value;
                        setSelectedChat(next);
                        void runPreview({ chat: next });
                      }}
                    >
                      {preview.available_chats?.map((c) => (
                        <option key={c.id} value={c.id}>{c.label} ({c.count})</option>
                      ))}
                    </select>
                  </label>
                )}

                {preview && isChatSource && (
                  <label className="importer-check">
                    <input
                      type="checkbox"
                      checked={includeMessages}
                      disabled={senderRequiredForMsgs || busy}
                      onChange={(e) => {
                        const next = e.target.checked;
                        setIncludeMessages(next);
                        void runPreview({ includeMsgs: next });
                      }}
                    />
                    <span>{copy.mesajDahilEt}</span>
                  </label>
                )}

                <div className="importer-toolbar">
                  <Button
                    variant="default"
                    disabled={busy || !filePath.trim()}
                    onClick={() => void runPreview()}
                  >
                    {busy ? copy.onizleniyor : copy.onizle}
                  </Button>
                </div>

                {preview && (
                  <div className="stack" data-testid="icerial-onizleme-kutu">
                    <span className="launch-name">{copy.onizlemeBaslik}</span>
                    <span className="meta mono">
                      {copy.onizlemeMeta(preview.file_name, formatBytes(preview.file_size_bytes), preview.target_vault_rel)}
                    </span>
                    {preview.already_imported && (
                      <div className="importer-warn" role="status">{copy.yinelenenUyari}</div>
                    )}
                    {(preview.warnings ?? []).map((w, i) => (
                      <span key={i} className="meta">{w}</span>
                    ))}
                    <pre className="importer-preview" data-testid="icerial-onizleme">{preview.markdown_preview}</pre>

                    {preview.vault_ready && (
                      <label className="importer-check">
                        <input
                          type="checkbox"
                          checked={writeToVault}
                          onChange={(e) => setWriteToVault(e.target.checked)}
                        />
                        <span>{copy.vaultaYaz}</span>
                      </label>
                    )}

                    {writeToVault && preview.vault_ready && preview.vault_mode === "taninan_vault" && (
                      <label className="importer-check">
                        <input
                          type="checkbox"
                          checked={confirmRecognized}
                          onChange={(e) => setConfirmRecognized(e.target.checked)}
                        />
                        <span>{copy.taninanOnay}</span>
                      </label>
                    )}

                    <div className="importer-toolbar">
                      <Button
                        variant="primary"
                        disabled={!canCommitPreview(preview, writeToVault, confirmRecognized, busy)}
                        onClick={() => void runCommit()}
                      >
                        {busy ? copy.kaydediliyor : copy.kaydet}
                      </Button>
                    </div>
                  </div>
                )}

                {commitResult && (
                  <div className="importer-privacy" role="status" data-testid="icerial-sonuc">
                    <span className="importer-privacy-head">
                      <Icon as={FileCheck2} size={15} />
                      {copy.tamamBaslik}
                    </span>
                    <span className="meta">{commitResult.message}</span>
                    <span className="meta mono">{copy.hamYolEtiket}: {commitResult.raw_archive_path}</span>
                    {commitResult.vault_note_rel && (
                      <span className="meta mono">{copy.vaultYolEtiket}: {commitResult.vault_note_rel}</span>
                    )}
                    <div>
                      <Button variant="ghost" onClick={() => changeFile("")}>{copy.yeniIslem}</Button>
                    </div>
                  </div>
                )}

                {error && <span className="meta error-text" role="alert">{error}</span>}
              </div>
            </section>
          )}
        </div>
      </div>

      <div className="importer-actions">
        <span className="meta mono">{data.raw_data_dir}</span>
        <Button variant="primary" onClick={onClose}>{copy.kapat}</Button>
      </div>
    </div>
  );
}

/** Uygulama düzeyi Veri Kaynakları Rehberi ve Yerel İçe Aktarma diyaloğu. */
export function ImportGuideDialog() {
  const open = useStore((s) => s.importerOpen);
  const [data, setData] = useState<IcerialSourcesResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const load = useCallback(async (lang?: IcerialLang) => {
    setLoading(true);
    setLoadError(null);
    const res = await fetchImportSources(lang);
    if (!mounted.current) return;
    setLoading(false);
    if (res.error || !res.data) {
      setLoadError(res.error || icerialCopy(lang ?? uiLang()).hataYukleme);
      return;
    }
    setData(res.data);
  }, []);

  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => { void load(); }, 0);
    return () => clearTimeout(t);
  }, [open, load]);

  const lang: IcerialLang = data?.lang ?? uiLang();
  const copy = icerialCopy(lang);

  return (
    <Dialog open={open} onClose={closeImporter} title={copy.baslik} className="importer-dialog">
      {loading && !data && (
        <div className="dialog-body">
          <span className="meta" role="status">{copy.yukleniyor}</span>
        </div>
      )}
      {loadError && !data && (
        <>
          <div className="dialog-body">
            <span className="meta error-text" role="alert">{loadError}</span>
          </div>
          <div className="dialog-actions">
            <Button variant="primary" onClick={closeImporter}>{copy.kapat}</Button>
          </div>
        </>
      )}
      {data && (
        <ImportGuideView
          data={data}
          onChangeLang={(next) => load(next)}
          onPreview={previewImportData}
          onCommit={commitImportData}
          onClose={closeImporter}
        />
      )}
    </Dialog>
  );
}
