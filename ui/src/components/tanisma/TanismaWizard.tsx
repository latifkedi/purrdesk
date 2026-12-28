// v0.4 P3: Tanışma Sihirbazı UI (TR + EN, Hızlı 6 ↔ Tam 50, atla/ara ver/sürdür, E3/E4 gizlilik).
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { uiLang } from "../../lib/dil";
import { Lock, ShieldAlert, ShieldCheck, Sparkles } from "lucide-react";
import { closeTanisma, fetchTanisma, finishTanisma, openTanismaDismissWarning, saveTanismaDraft } from "../../app/actions/tanismaActions";
import { openSetupAtVault } from "../../app/actions/setupActions";
import { shouldWarnOnTanismaClose } from "../../onboarding/logic";
import { DismissWarningDialog } from "./DismissWarningDialog";
import { openImporter } from "../../app/actions/importerActions";
import type {
  TanismaFinishParams,
  TanismaFinishResult,
  TanismaGetResult,
  TanismaQuestion,
  TanismaSaveDraftParams,
  TanismaSaveDraftResult,
} from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { tanismaCopy } from "../../metin/en";
import { Button, Dialog, Icon, Input, radioGroupKeyDown, Segmented } from "../ui";
import {
  categoryProgressList,
  clampIndex,
  computeProgress,
  formatMultiAnswer,
  mapIndexOnModeSwitch,
  MAX_ANSWER_BYTES,
  parseMultiAnswer,
  toggleMultiOption,
  translateAnswers,
  utf8ByteLength,
  visibleQuestions,
  WARN_ANSWER_BYTES,
} from "./tanismaLogic";
import type { TanismaLang, TanismaMode } from "./tanismaLogic";
import "./tanisma.css";

export interface TanismaWizardProps {
  data: TanismaGetResult;
  onChangeLang(lang: TanismaLang): Promise<void>;
  onSaveDraft(params: TanismaSaveDraftParams): Promise<{ data: TanismaSaveDraftResult | null; error: string | null }>;
  onFinish(params: TanismaFinishParams): Promise<{ data: TanismaFinishResult | null; error: string | null }>;
  onClose(): void;
  /** v0.4 P5: Ayarlar'dan "cevapları gözden geçir" ile açılışta doğrudan özet aşaması. */
  initialStage?: "questions" | "review";
}

type Stage = "questions" | "review" | "done";

/** Çoklu seçim sorusunun ek not alanı. Kaydedilen değer kırpılır; ham metin burada tutulur, yoksa yazarken
 *  sondaki boşluk her tuşta silinip "merhaba dünya" "merhabadünya" oluyordu. */
export function MultiEkNot({ label, custom, onCustomChange }: {
  label: string;
  custom: string;
  onCustomChange: (raw: string) => void;
}) {
  const [ham, setHam] = useState(custom);
  // Dışarıdan değişirse (taslak yüklendi, seçenek değişti) kaydedilen değer esas alınır.
  const gosterilen = ham.trim() === custom.trim() ? ham : custom;
  return (
    <Input
      aria-label={label}
      placeholder={label}
      value={gosterilen}
      onChange={(e) => {
        setHam(e.target.value);
        onCustomChange(e.target.value);
      }}
    />
  );
}

function QuestionInput({
  question,
  value,
  lang,
  onChange,
}: {
  question: TanismaQuestion;
  value: string;
  lang: TanismaLang;
  onChange(next: string): void;
}) {
  const copy = tanismaCopy(lang);
  const options = question.secenekler ?? [];

  if (question.tip === "single" && options.length > 0) {
    // Seçenek ve ek not birlikte saklanır (çoklu seçimle aynı biçim); not yazmak seçimi silmez.
    const parsed = parseMultiAnswer(value, options);
    return (
      <div className="stack">
        <span className="meta">{copy.tekliIpucu}</span>
        <div className="tanisma-options" role="radiogroup" aria-label={question.soru} onKeyDown={radioGroupKeyDown}>
          {options.map((opt, i) => {
            const active = parsed.selected.includes(opt);
            return (
              <button
                key={opt}
                type="button"
                role="radio"
                aria-checked={active}
                className="tanisma-option"
                tabIndex={active || (parsed.selected.length === 0 && i === 0) ? 0 : -1}
                onClick={() => onChange(formatMultiAnswer(active ? [] : [opt], parsed.custom))}
              >
                {opt}
              </button>
            );
          })}
        </div>
        <MultiEkNot
          label={copy.ekNotYer}
          custom={parsed.custom}
          onCustomChange={(raw) => onChange(formatMultiAnswer(parsed.selected, raw))}
        />
      </div>
    );
  }

  if (question.tip === "multi" && options.length > 0) {
    const parsed = parseMultiAnswer(value, options);
    return (
      <div className="stack">
        <span className="meta">{copy.cokluIpucu}</span>
        <div className="tanisma-options" role="group" aria-label={question.soru}>
          {options.map((opt) => {
            const active = parsed.selected.includes(opt);
            return (
              <button
                key={opt}
                type="button"
                aria-pressed={active}
                className="tanisma-option"
                onClick={() => onChange(toggleMultiOption(value, opt, options))}
              >
                {opt}
              </button>
            );
          })}
        </div>
        <MultiEkNot
          label={copy.ekNotYer}
          custom={parsed.custom}
          onCustomChange={(raw) => onChange(formatMultiAnswer(parsed.selected, raw))}
        />
      </div>
    );
  }

  if (question.tip === "textarea") {
    return (
      <textarea
        className="input tanisma-textarea"
        aria-label={question.soru}
        placeholder={copy.yanitYer}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }

  return (
    <Input
      aria-label={question.soru}
      placeholder={copy.yanitYer}
      value={value}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

export function TanismaWizard({ data, onChangeLang, onSaveDraft, onFinish, onClose, initialStage = "questions" }: TanismaWizardProps) {
  const lang: TanismaLang = data.state.lang ?? uiLang();
  const [mode, setMode] = useState<TanismaMode>(data.state.mode ?? "hizli");
  const [index, setIndex] = useState<number>(() => {
    const list = visibleQuestions(data.questions, data.state.mode ?? "hizli");
    return clampIndex(data.state.current_index ?? 0, list.length);
  });
  const [answers, setAnswers] = useState<Record<string, string>>(() => ({ ...(data.state.answers ?? {}) }));
  const [skipped, setSkipped] = useState<string[]>(() => [...(data.state.skipped ?? [])]);
  const [previewOverride, setPreviewOverride] = useState<string | null>(null);
  const [stage, setStage] = useState<Stage>(initialStage);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [e4Warn, setE4Warn] = useState<boolean | null>(null);
  const [finishResult, setFinishResult] = useState<TanismaFinishResult | null>(null);
  const [copied, setCopied] = useState(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  // Dil değişince soru bankası yenilenir: seçili seçenekleri yeni dile taşı ve taslağı yeniden yaz.
  const [bank, setBank] = useState({ lang, questions: data.questions });
  const [translated, setTranslated] = useState(false);
  if (bank.lang !== lang) {
    setBank({ lang, questions: data.questions });
    setAnswers((prev) => translateAnswers(prev, bank.questions, data.questions));
    setTranslated(true);
  }

  const preview = previewOverride ?? data.profile_preview ?? "";

  const copy = tanismaCopy(lang);
  const viewQuestions = useMemo(() => visibleQuestions(data.questions, mode), [data.questions, mode]);
  const safeIdx = clampIndex(index, viewQuestions.length);
  const current = viewQuestions[safeIdx];
  const currentCat = useMemo(
    () => data.categories.find((c) => c.id === current?.kategori) ?? data.categories[0],
    [data.categories, current],
  );
  const progress = useMemo(
    () => computeProgress(data.questions, mode, safeIdx, answers, skipped),
    [data.questions, mode, safeIdx, answers, skipped],
  );
  const catProgress = useMemo(
    () => categoryProgressList(data.categories, data.questions, answers),
    [data.categories, data.questions, answers],
  );

  const lastSaved = useRef(JSON.stringify([data.state.answers ?? {}, data.state.skipped ?? []]));

  const persistDraft = useCallback(
    async (next: { lang?: TanismaLang; mode?: TanismaMode; index?: number; answers?: Record<string, string>; skipped?: string[] }) => {
      setSaving(true);
      setError(null);
      const res = await onSaveDraft({
        lang: next.lang ?? lang,
        mode: next.mode ?? mode,
        current_index: next.index ?? safeIdx,
        answers: next.answers ?? answers,
        skipped: next.skipped ?? skipped,
      });
      if (!mounted.current) return false;
      setSaving(false);
      if (res.error) {
        setError(res.error);
        return false;
      }
      lastSaved.current = JSON.stringify([next.answers ?? answers, next.skipped ?? skipped]);
      if (res.data?.profile_preview !== undefined) setPreviewOverride(res.data.profile_preview);
      if (res.data?.state) setE4Warn(!!res.data.state.e4_uyari);
      return true;
    },
    [answers, lang, mode, onSaveDraft, safeIdx, skipped],
  );

  // Çökme/pencere kapanması koruması: cevaplar yazıldıktan kısa süre sonra sessizce daemon taslağına yazılır
  // (cevaplar yalnız yerel daemon'a gider; tarayıcı depolamasına yazılmaz: E4 gizliliği).
  useEffect(() => {
    if (stage !== "questions") return;
    const key = JSON.stringify([answers, skipped]);
    if (key === lastSaved.current) return;
    const t = setTimeout(() => {
      void onSaveDraft({ lang, mode, current_index: safeIdx, answers, skipped }).then((r) => {
        if (!r.error) lastSaved.current = key;
      });
    }, 1200);
    return () => clearTimeout(t);
  }, [answers, skipped, stage, lang, mode, safeIdx, onSaveDraft]);

  useEffect(() => {
    if (!translated) return;
    const t = setTimeout(() => {
      setTranslated(false);
      void persistDraft({});
    }, 0);
    return () => clearTimeout(t);
  }, [translated, persistDraft]);

  // Pencere 1,2 sn dolmadan kapanırsa bekleyen taslak yine yazılır. Reddetmeyle kapanışta yazılmaz:
  // daemon taslak kaydında "reddedildi" durumunu "devam ediyor"a çevirir.
  const flush = useRef<() => void>(() => {});
  const statusAtMount = useRef(useStore.getState().tanismaStatus);
  useEffect(() => {
    flush.current = () => {
      if (stage !== "questions" || JSON.stringify([answers, skipped]) === lastSaved.current) return;
      if (useStore.getState().tanismaStatus === "reddedildi" && statusAtMount.current !== "reddedildi") return;
      void onSaveDraft({ lang, mode, current_index: safeIdx, answers, skipped });
    };
  });
  useEffect(() => () => flush.current(), []);

  const handleAnswerChange = (qid: string, val: string) => {
    // Silinen cevap "" olarak gider: daemon yalnız gönderilen anahtarları günceller, eksik anahtar eski cevabı korur.
    setAnswers((prev) => ({ ...prev, [qid]: val }));
    if (val.trim()) {
      setSkipped((prev) => prev.filter((id) => id !== qid));
    }
    setNotice(null);
  };

  const handleLangSwitch = async (nextLang: TanismaLang) => {
    if (nextLang === lang || saving) return;
    setPreviewOverride(null);
    await persistDraft({ lang: nextLang });
    await onChangeLang(nextLang);
  };

  const handleModeSwitch = async (nextMode: TanismaMode) => {
    if (nextMode === mode || saving) return;
    const mapped = mapIndexOnModeSwitch(data.questions, mode, nextMode, safeIdx);
    setMode(nextMode);
    setIndex(mapped);
    setStage("questions");
    await persistDraft({ mode: nextMode, index: mapped });
  };

  const goToIndex = async (nextIdx: number) => {
    const clamped = clampIndex(nextIdx, viewQuestions.length);
    setIndex(clamped);
    await persistDraft({ index: clamped });
  };

  const handleSkip = async () => {
    if (!current) return;
    const nextAnswers = { ...answers, [current.id]: "" };
    const nextSkipped = skipped.includes(current.id) ? skipped : [...skipped, current.id];
    setAnswers(nextAnswers);
    setSkipped(nextSkipped);
    if (safeIdx + 1 < viewQuestions.length) {
      const nextIdx = safeIdx + 1;
      setIndex(nextIdx);
      await persistDraft({ index: nextIdx, answers: nextAnswers, skipped: nextSkipped });
    } else {
      await persistDraft({ index: safeIdx, answers: nextAnswers, skipped: nextSkipped });
      if (mounted.current) setStage("review");
    }
  };

  const handleNext = async () => {
    if (safeIdx + 1 < viewQuestions.length) {
      await goToIndex(safeIdx + 1);
    } else {
      await persistDraft({ index: safeIdx });
      if (mounted.current) setStage("review");
    }
  };

  const handlePause = async () => {
    const ok = await persistDraft({ index: safeIdx });
    if (ok && mounted.current) {
      setNotice(copy.taslakKaydedildi);
      onClose();
    }
  };

  const handleGoVault = async () => {
    const ok = await persistDraft({ index: safeIdx });
    if (!ok || !mounted.current) return;
    onClose();
    openSetupAtVault(lang);
  };

  const handleOpenReview = async () => {
    await persistDraft({ index: safeIdx });
    if (mounted.current) setStage("review");
  };

  const handleFinish = async () => {
    if (saving) return;
    setSaving(true);
    setError(null);
    const res = await onFinish({ lang, mode, answers, skipped });
    if (!mounted.current) return;
    setSaving(false);
    if (res.error || !res.data) {
      setError(res.error || copy.hataBitir);
      return;
    }
    lastSaved.current = JSON.stringify([answers, skipped]);
    setFinishResult(res.data);
    setPreviewOverride(res.data.profile_preview ?? preview);
    setStage("done");
  };

  const handleCopyPreview = async () => {
    try {
      await navigator.clipboard.writeText(preview);
      setCopied(true);
      setTimeout(() => { if (mounted.current) setCopied(false); }, 2500);
    } catch {
      // Pano erişimi kapalıysa sessizce geç
    }
  };

  const currentVal = current ? (answers[current.id] ?? "") : "";
  const byteCount = utf8ByteLength(currentVal);
  const byteOver = byteCount > MAX_ANSWER_BYTES;
  const profileRel = data.state.profile_rel_path || (lang === "en" ? "00-ozet/About me.md" : "00-ozet/Beni tanı.md");
  const privateRel = data.state.private_rel_path || "ozel/tanisma-cevaplari.md";

  return (
    <div className="tanisma-root" data-testid="tanisma-sihirbazi">
      <div className="dialog-body tanisma-body">
        <span className="meta">{copy.altBaslik}</span>

        <div className="tanisma-toolbar">
          <Segmented
            label={copy.kipEtiket}
            value={mode}
            options={[
              { id: "hizli", label: copy.kipHizli(data.state.quick_count ?? 6) },
              { id: "tam", label: copy.kipTam(data.state.total_count ?? data.questions.length) },
            ]}
            onChange={(v) => void handleModeSwitch(v as TanismaMode)}
          />
          <Segmented
            label={copy.dilEtiket}
            value={lang}
            options={[{ id: "tr", label: "TR" }, { id: "en", label: "EN" }]}
            onChange={(v) => void handleLangSwitch(v as TanismaLang)}
          />
        </div>

        <details className="tanisma-privacy" data-testid="tanisma-gizlilik">
          <summary className="tanisma-privacy-head">
            <Icon as={ShieldCheck} size={15} />
            <span>{copy.gizlilikBaslik}</span>
            <span className="tanisma-ayrinti">{copy.gizlilikAyrinti}</span>
          </summary>
          <span className="meta">{copy.gizlilikAciklama}</span>
          <span className="meta faint" data-testid="tanisma-terim-e3e4">{copy.terimE3E4}</span>
        </details>

        {data.state.status === "tamamlandi" && data.state.vault_ready && !data.state.vault_synced && stage !== "done" && (
          <div className="tanisma-e4-note" role="note" data-testid="tanisma-aktarilmadi">
            <span className="meta">{copy.aktarilmadi}</span>
          </div>
        )}

        {!data.state.vault_ready && stage !== "done" && (
          <div className="tanisma-e4-note" role="note" data-testid="tanisma-vault-yonlendir">
            <strong>{copy.vaultYonlendirBaslik}</strong>
            <span className="meta">{copy.vaultYonlendirAciklama}</span>
            <div>
              <Button variant="ghost" disabled={saving} onClick={() => void handleGoVault()}>{copy.vaultYonlendirDugme}</Button>
            </div>
          </div>
        )}

        {stage === "questions" && current && (
          <>
            <div className="tanisma-progress-wrap">
              <div className="tanisma-progress-meta">
                <span>{copy.ilerleme(progress.current, progress.total)}</span>
                <span>
                  {mode === "hizli"
                    ? copy.cevapSayisi(progress.answeredInView, progress.total)
                    : copy.cevapSayisi(progress.answeredTotal, progress.totalAll)}
                  {progress.skippedInView > 0 ? ` · ${copy.atlananSayisi(progress.skippedInView)}` : ""}
                </span>
              </div>
              <div
                className="tanisma-progress-track"
                role="progressbar"
                aria-valuenow={progress.current}
                aria-valuemin={1}
                aria-valuemax={Math.max(1, progress.total)}
                aria-label={copy.ilerleme(progress.current, progress.total)}
              >
                <div className="tanisma-progress-fill" style={{ width: `${progress.pct}%` }} />
              </div>
            </div>

            {mode === "tam" && (
              <div className="tanisma-cats" role="navigation" aria-label={copy.kategoriEtiket}>
                {catProgress.map((cp) => (
                  <button
                    key={cp.category.id}
                    type="button"
                    className="tanisma-cat-pill"
                    data-active={current.kategori === cp.category.id}
                    data-sensitive={cp.category.hassas_e4}
                    onClick={() => void goToIndex(cp.firstIndex)}
                  >
                    {cp.category.hassas_e4 && <Icon as={Lock} size={12} />}
                    <span>{cp.category.title}</span>
                    <span className="faint mono">{cp.answered}/{cp.total}</span>
                  </button>
                ))}
              </div>
            )}

            <section
              className="tanisma-card"
              data-sensitive={current.hassas_e4}
              data-testid="tanisma-soru-karti"
              onKeyDown={(e) => {
                if (e.key !== "Enter" || e.nativeEvent.isComposing || e.repeat || saving) return;
                const el = e.target as HTMLElement;
                const single = el.tagName === "INPUT";
                if (!single && !(el.tagName === "TEXTAREA" && (e.ctrlKey || e.metaKey))) return;
                e.preventDefault();
                void handleNext();
              }}
            >
              <div className="tanisma-badges">
                {currentCat && <span className="tanisma-badge">{currentCat.title}</span>}
                {current.hizli && (
                  <span className="tanisma-badge tanisma-badge-quick">
                    <Icon as={Sparkles} size={12} />
                    {copy.hizliRozet}
                  </span>
                )}
                {current.hassas_e4 && (
                  <span className="tanisma-badge tanisma-badge-e4" data-testid="tanisma-e4-rozet">
                    <Icon as={ShieldAlert} size={12} />
                    {copy.e4Rozet}
                  </span>
                )}
              </div>

              <h3 key={current.id} className="tanisma-question tanisma-gelis">{current.soru}</h3>
              {current.ipucu && <span className="meta">{current.ipucu}</span>}

              {current.hassas_e4 ? (
                <div className="tanisma-e4-note" role="note" data-testid="tanisma-e4-uyari">
                  {copy.e4Aciklama}
                </div>
              ) : (
                <div className="tanisma-e4-note" role="note" data-testid="tanisma-e3-uyari">
                  {copy.e3Aciklama}
                </div>
              )}

              <QuestionInput
                question={current}
                value={currentVal}
                lang={lang}
                onChange={(next) => handleAnswerChange(current.id, next)}
              />

              {(byteCount >= WARN_ANSWER_BYTES || byteOver) && (
                <div className="tanisma-byte-row" data-over={byteOver}>
                  <span>{byteOver ? copy.baytUyari : ""}</span>
                  <span className="mono">{copy.baytSayac(byteCount, MAX_ANSWER_BYTES)}</span>
                </div>
              )}
            </section>
          </>
        )}

        {stage === "review" && (
          <section className="tanisma-card" data-testid="tanisma-ozet">
            <h3 className="tanisma-question">{copy.ozetBaslik}</h3>
            <span className="meta">{copy.ozetAciklama(profileRel, privateRel)}</span>

            <div className="tanisma-summary-stats">
              <span className="tanisma-badge">{copy.ozetE3Sayi(progress.e3Answered)}</span>
              <span className="tanisma-badge tanisma-badge-e4">{copy.ozetE4Sayi(progress.e4Answered)}</span>
            </div>

            {progress.answeredTotal === 0 && <span className="meta">{copy.ozetBosBilgi}</span>}
            {!data.state.vault_ready && <div className="tanisma-e4-note" role="status">{copy.ozetVaultYok}</div>}

            {mode === "hizli" && (
              <div>
                <Button variant="ghost" onClick={() => void handleModeSwitch("tam")}>
                  {copy.tamaGec(data.state.total_count ?? data.questions.length)}
                </Button>
              </div>
            )}

            <div className="stack">
              <div className="tanisma-toolbar">
                <span className="launch-name">{copy.onizlemeBaslik}</span>
                <Button variant="ghost" onClick={() => void handleCopyPreview()}>
                  {copied ? copy.onizlemeKopyalandi : copy.onizlemeKopyala}
                </Button>
              </div>
              <pre className="tanisma-preview" data-testid="tanisma-onizleme">{preview}</pre>
            </div>
          </section>
        )}

        {stage === "done" && finishResult && (
          <section className="tanisma-card" data-testid="tanisma-tamam">
            <h3 className="tanisma-question">{copy.tamamBaslik}</h3>
            <span className="meta" role="status">{finishResult.message}</span>
            {!finishResult.state.vault_ready && (
              <div>
                <Button variant="default" onClick={() => { onClose(); openSetupAtVault(lang); }}>{copy.vaultYonlendirDugme}</Button>
              </div>
            )}
            {finishResult.profile_protected && (
              <div className="stack">
                <div className="tanisma-toolbar">
                  <span className="launch-name">{copy.onizlemeBaslik}</span>
                  <Button variant="ghost" onClick={() => void handleCopyPreview()}>
                    {copied ? copy.onizlemeKopyalandi : copy.onizlemeKopyala}
                  </Button>
                </div>
                <pre className="tanisma-preview">{preview}</pre>
              </div>
            )}
          </section>
        )}

        {error && <span className="meta error-text" role="alert">{error}</span>}
        {notice && !error && <span className="meta" role="status">{notice}</span>}
        {(e4Warn ?? data.state.e4_uyari) && (
          <span className="meta error-text" role="alert" data-testid="tanisma-e4-uyari">{copy.e4Uyari}</span>
        )}
      </div>

      <div className="tanisma-actions">
        {stage === "questions" && (
          <>
            <div className="tanisma-actions-group">
              <Button variant="ghost" disabled={saving} onClick={() => void handlePause()}>
                {copy.araVer}
              </Button>
              {safeIdx + 1 < viewQuestions.length && (
                <Button variant="ghost" disabled={saving} onClick={() => void handleOpenReview()}>
                  {copy.ozeteGec}
                </Button>
              )}
            </div>
            <div className="tanisma-actions-group">
              {safeIdx > 0 && (
                <Button variant="default" disabled={saving} onClick={() => void goToIndex(safeIdx - 1)}>
                  {copy.geri}
                </Button>
              )}
              <Button variant="ghost" disabled={saving} onClick={() => void handleSkip()}>
                {copy.atla}
              </Button>
              <Button variant="primary" disabled={saving} onClick={() => void handleNext()}>
                {safeIdx + 1 < viewQuestions.length ? copy.ileri : copy.ozeteGec}
              </Button>
            </div>
          </>
        )}

        {stage === "review" && (
          <>
            <Button variant="default" disabled={saving} onClick={() => setStage("questions")}>
              {copy.sorularaDon}
            </Button>
            <div className="tanisma-actions-group">
              <Button variant="ghost" disabled={saving} onClick={() => void handlePause()}>
                {copy.araVer}
              </Button>
              <Button variant="primary" disabled={saving} onClick={() => void handleFinish()}>
                {saving ? copy.kaydediliyor : data.state.vault_ready ? copy.bitir : copy.bitirYerel}
              </Button>
            </div>
          </>
        )}

        {stage === "done" && (
          <>
            <div className="tanisma-actions-group">
              <Button variant="ghost" onClick={() => setStage("questions")}>
                {copy.yenidenDuzenle}
              </Button>
              <Button variant="default" onClick={() => { onClose(); openImporter(); }}>
                {copy.veriRehberiAc}
              </Button>
            </div>
            <Button variant="primary" onClick={onClose}>
              {copy.kapat}
            </Button>
          </>
        )}
      </div>
    </div>
  );
}

/** Uygulama düzeyi diyalog sarmalayıcısı. Esc/X/dış tıklama: yarım kayıtta nötr reddetme uyarısı (P5). */
export function TanismaDialog() {
  const open = useStore((s) => s.tanismaOpen);
  const intent = useStore((s) => s.tanismaIntent);
  const status = useStore((s) => s.tanismaStatus);
  const autoOpened = useStore((s) => s.tanismaAutoOpened);
  const [data, setData] = useState<TanismaGetResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const load = useCallback(async (lang?: TanismaLang) => {
    setLoading(true);
    setLoadError(null);
    const res = await fetchTanisma(lang);
    if (!mounted.current) return;
    setLoading(false);
    if (res.error || !res.data) {
      setLoadError(res.error || tanismaCopy(lang ?? uiLang()).hataYukleme);
      return;
    }
    setData(res.data);
  }, []);

  const begin = useCallback(async () => {
    setData(null); // yeniden açılışta eski oturumun cevapları bir an bile görünmesin
    if (intent === "restart") {
      // Baştan başla: yalnız taslak (cevaplar/ilerleme) sıfırlanır; tamamlanmış kayıt durumu ve vault notu korunur.
      // Daemon kısmi birleştirir: boş nesne hiçbir şeyi silmez, her kayıtlı cevap "" ile gönderilmeli.
      setLoading(true);
      setLoadError(null);
      const saved = await fetchTanisma();
      let error = saved.error;
      if (!error) {
        const cleared = Object.fromEntries(Object.keys(saved.data?.state.answers ?? {}).map((k) => [k, ""]));
        error = (await saveTanismaDraft({ mode: "hizli", current_index: 0, answers: cleared, skipped: [] })).error;
      }
      if (error) { // silinmemiş cevaplar "baştan" diye açılmaz; Tekrar dene yeniden siler
        if (mounted.current) { setLoading(false); setLoadError(error); }
        return;
      }
      useStore.setState({ tanismaIntent: "resume" });
    }
    await load();
  }, [intent, load]);

  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => void begin(), 0);
    return () => clearTimeout(t);
  }, [open, begin]);

  // Yeniden açılışta eski içerik yüklemeyle değişince odak <body>'ye düşer; Esc/klavye çalışsın diye diyaloğa geri al.
  useLayoutEffect(() => {
    if (!open || !data) return;
    const el = document.querySelector<HTMLElement>(".tanisma-dialog");
    const active = document.activeElement;
    if (el && (!active || active === document.body)) {
      (el.querySelector<HTMLElement>("input:not([disabled]), textarea:not([disabled]), button:not([disabled])") ?? el).focus();
    }
  }, [open, data]);

  const lang: TanismaLang = data?.state.lang ?? uiLang();
  const copy = tanismaCopy(lang);
  const handleClose = () => {
    if (shouldWarnOnTanismaClose(status, autoOpened)) openTanismaDismissWarning();
    else closeTanisma();
  };

  return (
    <>
    <Dialog open={open} onClose={handleClose} title={copy.baslik} className="tanisma-dialog">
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
            <Button variant="default" disabled={loading} onClick={() => void begin()}>{copy.tekrarDene}</Button>
            <Button variant="primary" onClick={closeTanisma}>{copy.kapat}</Button>
          </div>
        </>
      )}
      {loadError && data && (
        <span className="meta error-text tanisma-load-error" role="alert" data-testid="tanisma-dil-hata">{loadError}</span>
      )}
      {data && (
        <TanismaWizard
          data={data}
          onChangeLang={(next) => load(next)}
          onSaveDraft={saveTanismaDraft}
          onFinish={finishTanisma}
          onClose={closeTanisma}
          initialStage={intent === "review" ? "review" : "questions"}
        />
      )}
    </Dialog>
    <DismissWarningDialog lang={lang} />
    </>
  );
}
