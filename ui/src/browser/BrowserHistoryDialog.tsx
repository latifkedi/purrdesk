// P49 tarayıcı geçmişi ve hariç tutma yönetimi diyaloğu.
// Arama (FTS5), tek/tüm kayıt silme, varsayılan (silinemez) ve özel hariç tutma listesi düzenleme.
import { ExternalLink, Plus, Trash, X } from "lucide-react";
import { useEffect, useState } from "react";
import {
  clearBrowserVisits, openBrowserPage, refreshBrowserExclusions, saveBrowserExclusions,
} from "../app/actions";
import { client } from "../app/connection";
import { Snippet } from "../components/History";
import { Button, Dialog, EmptyState, Icon, Segmented } from "../components/ui";
import { ago } from "../lib/format";
import type { BrowserVisit, BrowserVisitHit } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import { useNow } from "../lib/useNow";
import { TR } from "../metin/tr";
import { DEFAULT_EXCLUSION_PATTERNS, normalizeExclusionPatternInput } from "./url";

type DialogTab = "history" | "exclusions";
const SEARCH_DEBOUNCE_MS = 180;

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
            setError(e.message || "Geçmiş okunamadı");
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
            setError(e.message || "Arama yapılamadı");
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
      setError((e as Error).message || "Kayıt silinemedi");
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
      setError((e as Error).message || "Geçmiş temizlenemedi");
    }
  };

  const onOpenVisit = (url: string) => {
    openBrowserPage(url, { newTab: true });
    onClose();
  };

  const defaults = exclusions?.defaults ?? [...DEFAULT_EXCLUSION_PATTERNS];
  const custom = exclusions?.custom ?? [];

  const onAddExclusion = async () => {
    setExError("");
    const norm = normalizeExclusionPatternInput(patternDraft);
    if (!norm) {
      setExError("Geçerli bir alan adı yaz (ör. ornek.com veya *.ornek.com).");
      return;
    }
    if (custom.includes(norm) || defaults.includes(norm)) {
      setExError("Bu alan adı zaten listede.");
      return;
    }
    setExBusy(true);
    try {
      await saveBrowserExclusions([...custom, norm]);
      setPatternDraft("");
    } catch (e) {
      setExError((e as Error).message || "Hariç tutma kaydedilemedi");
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
      setExError((e as Error).message || "Hariç tutma güncellenemedi");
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
          label="Geçmiş görünümü"
          value={tab}
          onChange={setTab}
          options={[
            { id: "history", label: TR.tarayici.gecmisSekme },
            { id: "exclusions", label: TR.tarayici.haricSekme },
          ]}
        />
        <span className="term-bar-spacer" />
        <Button variant="ghost" aria-label="Kapat" onClick={onClose}>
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
                  Vazgeç
                </Button>
              </div>
            )}
          </div>

          {error && <p className="meta error-text" role="alert">{error}</p>}

          {loading ? (
            <div className="skeleton" aria-busy="true" aria-label="Geçmiş yükleniyor"><i /><i /><i /></div>
          ) : rows.length === 0 ? (
            <EmptyState title={TR.tarayici.gecmisBos} hint={TR.tarayici.gecmisBosIpucu} />
          ) : (
            <ul className="browser-hist-list" role="list" aria-label="Gezinme kayıtları">
              {rows.map(({ visit, snippet }) => (
                <li key={visit.id} className="browser-hist-row">
                  <button
                    type="button"
                    className="browser-hist-item"
                    onClick={() => onOpenVisit(visit.url)}
                  >
                    <span className="browser-hist-main">
                      <span className="browser-hist-title">{visit.title || visit.host}</span>
                      <span className="meta faint mono browser-hist-url" title={visit.url}>{visit.url}</span>
                      {snippet && snippet.length > 0 && <Snippet parts={snippet} />}
                    </span>
                    <span className="meta faint">{ago(visit.visited_at, now)}</span>
                    <Icon as={ExternalLink} size={13} />
                  </button>
                  <Button
                    variant="ghost"
                    aria-label={`${visit.title || visit.host} kaydını sil`}
                    title="Kaydı sil"
                    onClick={() => void onDeleteOne(visit.id)}
                  >
                    <Icon as={Trash} size={13} />
                  </Button>
                </li>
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
              aria-label="Hariç tutulacak alan adı"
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
              <span className="meta faint">Henüz özel alan adı eklenmedi.</span>
            ) : (
              <ul className="browser-ex-chips" role="list" aria-label="Özel hariç tutulan alan adları">
                {custom.map((pat) => (
                  <li key={pat} className="browser-ex-chip">
                    <span className="mono">{pat}</span>
                    <button
                      type="button"
                      className="browser-ex-remove"
                      disabled={exBusy}
                      aria-label={`${pat} kalıbını kaldır`}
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
            <ul className="browser-ex-chips" role="list" aria-label="Varsayılan hariç tutulan alan adları">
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
