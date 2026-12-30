// Boş sekmenin başlangıç sayfası: son gezilen siteler, kapanan sekmeler ve önceki oturum. Kayıtsız sekmede yalnız açıklama.
import { EyeOff, RotateCcw, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { navigateBrowserPage, reopenClosedBrowserTab, reopenLastSession, toggleBookmark } from "../app/actions";
import { client } from "../app/connection";
import { Icon } from "../components/ui";
import { t } from "../lib/dil";
import type { BrowserVisit } from "../lib/protocol.gen";
import { useStore } from "../lib/store";
import type { BrowserPageState } from "../lib/store";
import { TR } from "../metin/tr";
import { readBookmarks } from "./bookmarks";
import { lastSessionTabs } from "./closedTabs";
import { SiteIcon } from "./SiteIcon";
import { shortUrl } from "./suggest";
import { normalizeHost } from "./url";

const SITE_MAX = 8;

/** Aynı alan adı bir kez: en son ziyaret öne; en çok SITE_MAX. */
export function recentSites(visits: readonly Pick<BrowserVisit, "url" | "title">[]): { url: string; host: string; title: string }[] {
  const out = new Map<string, { url: string; host: string; title: string }>();
  for (const v of visits) {
    const host = normalizeHost(v.url).replace(/^www\./, "");
    if (host && !out.has(host)) out.set(host, { url: v.url, host, title: v.title });
    if (out.size >= SITE_MAX) break;
  }
  return [...out.values()];
}

export function BrowserStart({ page, paneId }: { page: BrowserPageState; paneId: string }) {
  const closed = useStore((s) => s.browserClosed);
  const [visits, setVisits] = useState<BrowserVisit[]>([]);
  const [last, setLast] = useState(lastSessionTabs);

  useEffect(() => {
    if (page.incognito) return;
    let gone = false;
    client.request("browser.visit.recent", { limit: 50 })
      .then((r) => { if (!gone) setVisits(r.visits ?? []); })
      .catch(() => undefined);
    return () => { gone = true; };
  }, [page.incognito]);

  const settings = useStore((s) => s.settings);
  const bookmarks = useMemo(() => readBookmarks(settings), [settings]);
  const sites = useMemo(() => recentSites(visits), [visits]);

  if (page.incognito) {
    return (
      <div className="browser-start" data-testid="browser-empty-card">
        <div className="browser-start-head">
          <span className="browser-start-mark"><Icon as={EyeOff} size={20} /></span>
          <h2>{TR.tarayici.kayitsizRozet}</h2>
          <p className="meta">{TR.tarayici.kayitsizIpucu}</p>
        </div>
      </div>
    );
  }
  const row = (x: { url: string; title: string }, run: () => void) => (
    <li key={x.url}>
      <button type="button" className="browser-start-row" onClick={run} title={x.url}>
        <SiteIcon url={x.url} letter /><span>{x.title || shortUrl(x.url)}</span><em>{shortUrl(x.url)}</em>
      </button>
    </li>
  );
  return (
    <div className="browser-start" data-testid="browser-empty-card">
      <div className="browser-start-head">
        <h2>{TR.tarayici.bosSekmeBaslik}</h2>
        <p className="meta">{TR.tarayici.bosSekmeAciklama}</p>
      </div>
      {bookmarks.length > 0 && (
        <section aria-label={t("Yer imleri", "Bookmarks")}>
          <h3>{t("Yer imleri", "Bookmarks")}</h3>
          <ul className="browser-start-sites">
            {bookmarks.map((x) => (
              <li key={x.url}>
                <button type="button" className="browser-start-site" title={`${x.title}\n${x.url}`} onClick={() => void navigateBrowserPage(page.id, x.url)}>
                  <span className="browser-start-tile"><SiteIcon url={x.url} size={20} letter /></span>
                  <span>{x.title || shortUrl(x.url)}</span>
                </button>
                <button type="button" className="browser-start-remove" aria-label={`${t("Yer imlerinden çıkar", "Remove bookmark")}: ${x.title || x.url}`}
                  title={t("Yer imlerinden çıkar", "Remove bookmark")} onClick={() => void toggleBookmark(x.url, x.title)}><Icon as={X} size={12} /></button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {sites.length > 0 && (
        <section aria-label={t("Son gezilen siteler", "Recent sites")}>
          <h3>{t("Son gezilen siteler", "Recent sites")}</h3>
          <ul className="browser-start-sites">
            {sites.map((x) => (
              <li key={x.host}>
                <button type="button" className="browser-start-site" title={x.title || x.url} onClick={() => void navigateBrowserPage(page.id, x.url)}>
                  <span className="browser-start-tile"><SiteIcon url={x.url} size={20} letter /></span>
                  <span>{x.host}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {closed.length > 0 ? (
        <section aria-label={t("Kapanan sekmeler", "Closed tabs")}>
          <h3>{t("Kapanan sekmeler", "Closed tabs")}</h3>
          <ul className="browser-start-list">{closed.slice(0, 4).map((x) => row(x, () => { reopenClosedBrowserTab(paneId, x.url); }))}</ul>
        </section>
      ) : last.length > 0 && (
        <section aria-label={t("Önceki oturum", "Previous session")}>
          <h3>{t("Önceki oturumda açıktı", "Open last time")}</h3>
          <ul className="browser-start-list">{last.slice(0, 4).map((x) => row(x, () => void navigateBrowserPage(page.id, x.url)))}</ul>
          {last.length > 1 && (
            <button type="button" className="btn" data-variant="ghost" onClick={() => {
              reopenLastSession(paneId);
              setLast([]);
            }}>
              <Icon as={RotateCcw} size={14} />{t(`${last.length} sekmenin hepsini aç`, `Open all ${last.length} tabs`)}
            </button>
          )}
        </section>
      )}
    </div>
  );
}
