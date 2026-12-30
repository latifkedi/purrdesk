// P49 tarayıcı geçmişi ve hariç tutma yönetimi diyaloğu.
// Arama (FTS5), tek/tüm kayıt silme, varsayılan (silinemez) ve özel hariç tutma listesi düzenleme.
import { Plus, Trash, X } from "lucide-react";
import { Fragment, useEffect, useState } from "react";
import {
  clearBrowserVisits, openBrowserVisit, refreshBrowserExclusions, saveBrowserExclusions,
} from "../app/actions";
import { client } from "../app/connection";
import { Snippet } from "../components/History";
import { Button, Dialog, EmptyState, Icon, Segmented } from "../components/ui";
import { ago } from "../lib/format";
import type { BrowserVisit, BrowserVisitHit } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import { TR } from "../metin/tr";
import { SiteIcon } from "./SiteIcon";
import { shortUrl } from "./suggest";
import { DEFAULT_EXCLUSION_PATTERNS, normalizeExclusionPatternInput } from "./url";
import { t } from "../lib/dil";

type DialogTab = "history" | "exclusions";
const SEARCH_DEBOUNCE_MS = 180;

const two = (n: number) => String(n).padStart(2, "0");
const clockOf = (at: number) => { const d = new Date(at); return `${two(d.getHours())}:${two(d.getMinutes())}`; };
/** Geçmişteki gün başlığı: Bugün, Dün ya da tarih. */
export function historyDay(at: number, now: number): string {
  const d = new Date(at);
  const start = new Date(now);
  start.setHours(0, 0, 0, 0);
  if (at >= start.getTime()) return t("Bugün", "Today");
  start.setDate(start.getDate() - 1);
  if (at >= start.getTime()) return t("Dün", "Yesterday");
  return d.toLocaleDateString(t("tr-TR", "en-GB"), { day: "numeric", month: "long", weekday: "long", ...(d.getFullYear() === start.getFullYear() ? {} : { year: "numeric" }) });
}

export function BrowserHistoryDialog() {
  const open = useStore((s) => s.browserHistoryOpen);
  const close = () => useStore.getState().set({ browserHistoryOpen: false });
  return (
    <Dialog open={open} onClose={close} title={TR.tarayici.gecmisBaslik} className="browser-hist-dialog">
      {open && <BrowserHistoryBody onClose={close} />}
    </Dialog>
  );
}

function BrowserHistoryBody({ onClose }: { onClose(): void }) {
  const exclusions = useStore((s) => s.browserExclusions);
  const now = useNow();

  const [tab, setTab] = useState<DialogTab>("history");
  const [query, setQuery] = useState("");
  const [visits, setVisits] = useState<BrowserVisit[]>([]);
  const [hits, setHits] = useState<BrowserVisitHit[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [confirmClear, setConfirmClear] = useState(false);

  const [patternDraft, setPatternDraft] = useState("");
  const [exError, setExError] = useState("");
  const [exBusy, setExBusy] = useState(false);

  const loadHistory = (q: string, cancelled: () => boolean) => {
    setLoading(true);
    setError("");
    const trimmed = q.trim();
    if (!trimmed) {
      client.request("browser.visit.recent", { limit: 50 })
        .then((res) => {
          if (cancelled()) return;
          setVisits(res.visits ?? []);
          setHits([]);
          setLoading(false);
        })
        .catch((e: Error) => {
          if (!cancelled()) {
            setError(e.message || t("Geçmiş okunamadı", "Could not read history"));
            setLoading(false);
          }
        });
    } else {
      client.request("browser.visit.search", { query: trimmed, limit: 50 })
        .then((res) => {
          if (cancelled()) return;
          setHits(res.hits ?? []);
          setVisits([]);
          setLoading(false);
        })
        .catch((e: Error) => {
          if (!cancelled()) {
            setError(e.message || t("Arama yapılamadı", "Could not search"));
            setLoading(false);
          }
        });
    }
  };

  useEffect(() => {
    void refreshBrowserExclusions();
  }, []);

  useEffect(() => {
    if (tab !== "history") return;
    let cancelled = false;
    const delay = query.trim() ? SEARCH_DEBOUNCE_MS : 0;
    const t = setTimeout(() => loadHistory(query, () => cancelled), delay);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [query, tab]);

  const onDeleteOne = async (visitId: number) => {
    setError("");
    try {
      await clearBrowserVisits({ visit_id: visitId });
      setVisits((cur) => cur.filter((v) => v.id !== visitId));
      setHits((cur) => cur.filter((h) => h.visit.id !== visitId));
    } catch (e) {
      setError((e as Error).message || t("Kayıt silinemedi", "Could not delete the entry"));
    }
  };

  const onClearAll = async () => {
    setError("");
    try {
      await clearBrowserVisits({ all: true });
      setVisits([]);
      setHits([]);
      setConfirmClear(false);
    } catch (e) {
      setError((e as Error).message || t("Geçmiş temizlenemedi", "Could not clear history"));
    }
  };

  const onOpenVisit = (url: string) => {
    openBrowserVisit(url);
    onClose();
  };

  const defaults = exclusions?.defaults ?? [...DEFAULT_EXCLUSION_PATTERNS];
  const custom = exclusions?.custom ?? [];

  const onAddExclusion = async () => {
    setExError("");
    const norm = normalizeExclusionPatternInput(patternDraft);
    if (!norm) {
      setExError(t("Geçerli bir alan adı yaz (ör. ornek.com veya *.ornek.com).", "Type a valid domain (e.g. example.com or *.example.com)."));
      return;
    }
    if (custom.includes(norm) || defaults.includes(norm)) {
      setExError(t("Bu alan adı zaten listede.", "This domain is already on the list."));
      return;
    }
    setExBusy(true);
    try {
      // Liste okunamadıysa boş sanılıp üstüne yazılırdı: önce okunur, yine okunamazsa eklenmez.
      const saved = exclusions ?? (await refreshBrowserExclusions());
      if (!saved) throw new Error(t("Kayıtlı liste okunamadı; biraz sonra yeniden dene.", "The saved list could not be read; try again in a moment."));
      if (!saved.custom.includes(norm)) await saveBrowserExclusions([...saved.custom, norm]);
      setPatternDraft("");
    } catch (e) {
      setExError((e as Error).message || t("Hariç tutma kaydedilemedi", "Could not save the exclusion"));
    } finally {
      setExBusy(false);
    }
  };

  const onRemoveExclusion = async (pattern: string) => {
    setExError("");
    setExBusy(true);
    try {
      await saveBrowserExclusions(custom.filter((c) => c !== pattern));
    } catch (e) {
      setExError((e as Error).message || t("Hariç tutma güncellenemedi", "Could not update the exclusion"));
    } finally {
      setExBusy(false);
    }
  };

  const searching = query.trim().length > 0;
  const rows = searching
    ? hits.map((h) => ({ visit: h.visit, snippet: h.snippet }))
    : visits.map((v) => ({ visit: v, snippet: null }));

  return (
    <div className="browser-hist-body">
      <div className="browser-hist-top">
        <Segmented<DialogTab>
          label={t("Geçmiş görünümü", "History view")}
          value={tab}
          onChange={setTab}
          options={[
            { id: "history", label: TR.tarayici.gecmisSekme },
            { id: "exclusions", label: TR.tarayici.haricSekme },
          ]}
        />
        <span className="term-bar-spacer" />
        <Button variant="ghost" aria-label={t("Kapat", "Close")} onClick={onClose}>
          <Icon as={X} size={14} />
        </Button>
      </div>

      {tab === "history" ? (
        <>
          <div className="browser-hist-search">
            <input
              type="search"
              className="input"
              aria-label={TR.tarayici.gecmisAra}
              placeholder={TR.tarayici.gecmisAraYer}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            {!confirmClear ? (
              <Button
                variant="ghost"
                disabled={rows.length === 0 && !searching}
                onClick={() => setConfirmClear(true)}
              >
                <Icon as={Trash} size={14} />
                {TR.tarayici.gecmisTemizle}
              </Button>
            ) : (
              <div className="row">
                <Button variant="primary" onClick={() => void onClearAll()}>
                  {TR.tarayici.gecmisTemizleOnay}
                </Button>
                <Button variant="ghost" onClick={() => setConfirmClear(false)}>
                  {t("Vazgeç", "Cancel")}
                </Button>
              </div>
            )}
          </div>

          {error && <p className="meta error-text" role="alert">{error}</p>}

          {loading ? (
            <div className="skeleton" aria-busy="true" aria-label={t("Geçmiş yükleniyor", "Loading history")}><i /><i /><i /></div>
          ) : rows.length === 0 ? (
            <EmptyState title={TR.tarayici.gecmisBos} hint={TR.tarayici.gecmisBosIpucu} />
          ) : (
            <ul className="browser-hist-list" role="list" aria-label={t("Gezinme kayıtları", "Browsing records")}>
              {rows.map(({ visit, snippet }, i) => (
                <Fragment key={visit.id}>
                {!searching && (i === 0 || historyDay(rows[i - 1].visit.visited_at, now) !== historyDay(visit.visited_at, now)) && (
                  <li className="browser-hist-day" role="presentation">{historyDay(visit.visited_at, now)}</li>
                )}
                <li className="browser-hist-row">
                  <button
                    type="button"
                    className="browser-hist-item"
                    onClick={() => onOpenVisit(visit.url)}
                  >
                    <span className="browser-hist-icon"><SiteIcon url={visit.url} size={16} letter /></span>
                    <span className="browser-hist-main">
                      <span className="browser-hist-title">{visit.title || visit.host}</span>
                      <span className="meta faint mono browser-hist-url" title={visit.url}>{shortUrl(visit.url)}</span>
                      {snippet && snippet.length > 0 && <Snippet parts={snippet} />}
                    </span>
                    <span className="meta faint" title={ago(visit.visited_at, now)}>{searching ? ago(visit.visited_at, now) : clockOf(visit.visited_at)}</span>
                  </button>
                  <Button
                    variant="ghost"
                    aria-label={t(`${visit.title || visit.host} kaydını sil`, `Delete ${visit.title || visit.host} from history`)}
                    title={t("Kaydı sil", "Delete entry")}
                    onClick={() => void onDeleteOne(visit.id)}
                  >
                    <Icon as={Trash} size={13} />
                  </Button>
                </li>
                </Fragment>
              ))}
            </ul>
          )}
        </>
      ) : (
        <div className="browser-ex-wrap">
          <p className="meta">{TR.tarayici.haricBilgi}</p>
          <form
            className="browser-ex-form"
            onSubmit={(e) => {
              e.preventDefault();
              void onAddExclusion();
            }}
          >
            <input
              type="text"
              className="input"
              aria-label={t("Hariç tutulacak alan adı", "Domain to exclude")}
              placeholder={TR.tarayici.haricEkleYer}
              value={patternDraft}
              onChange={(e) => {
                setPatternDraft(e.target.value);
                if (exError) setExError("");
              }}
            />
            <Button variant="primary" type="submit" disabled={exBusy || !patternDraft.trim()}>
              <Icon as={Plus} size={14} />
              {TR.tarayici.haricEkle}
            </Button>
          </form>
          {exError && <p className="meta error-text" role="alert">{exError}</p>}

          <div className="browser-ex-section">
            <h3 className="section-label">{TR.tarayici.haricOzel} ({custom.length})</h3>
            {custom.length === 0 ? (
              <span className="meta faint">{t("Henüz özel alan adı eklenmedi.", "No custom domains added yet.")}</span>
            ) : (
              <ul className="browser-ex-chips" role="list" aria-label={t("Özel hariç tutulan alan adları", "Custom excluded domains")}>
                {custom.map((pat) => (
                  <li key={pat} className="browser-ex-chip">
                    <span className="mono">{pat}</span>
                    <button
                      type="button"
                      className="browser-ex-remove"
                      disabled={exBusy}
                      aria-label={t(`${pat} kalıbını kaldır`, `Remove pattern ${pat}`)}
                      onClick={() => void onRemoveExclusion(pat)}
                    >
                      <Icon as={X} size={12} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="browser-ex-section">
            <h3 className="section-label">{TR.tarayici.haricVarsayilan} ({defaults.length})</h3>
            <ul className="browser-ex-chips" role="list" aria-label={t("Varsayılan hariç tutulan alan adları", "Default excluded domains")}>
              {defaults.map((pat) => (
                <li key={pat} className="browser-ex-chip" data-locked="true">
                  <span className="mono">{pat}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}
