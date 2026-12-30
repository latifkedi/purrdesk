// Ayarlar > Tarayıcı: ana sayfa, sayfa değişince paylaşım davranışı ve ajan tarayıcı işlem izni (varsayılan kapalı).
import { useState } from "react";
import type { FormEvent } from "react";
import {
  abortAgentBrowserAction, BROWSER_AGENT_CONTROL_KEY, BROWSER_HOMEPAGE_KEY, BROWSER_NEW_TAB_KEY, BROWSER_SHARE_AUTO_OFF_KEY,
  DEFAULT_BROWSER_HOMEPAGE, getBrowserAgentControlEnabled, getBrowserHomepage, getNewTabStartPage, getShareAutoOffOnNav, setSetting,
} from "../../app/actions";
import { BROWSER_SEARCH_ENGINE_KEY, getSearchEngine, SEARCH_ENGINES } from "../../browser/search";
import { normalizeAddressInput } from "../../browser/url";
import { Input, Segmented } from "../../components/ui";
import { useStore } from "../../lib/store";
import { TR } from "../../metin/tr";
import { t } from "../../lib/dil";

export function BrowserSection() {
  const settings = useStore((s) => s.settings);
  const currentHomepage = getBrowserHomepage(settings);
  const autoOffOnNav = getShareAutoOffOnNav(settings);
  const agentControl = getBrowserAgentControlEnabled(settings);

  const [homepageDraft, setHomepageDraft] = useState(currentHomepage);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const saveHomepage = async (raw: string) => {
    setError("");
    setNote("");
    const norm = normalizeAddressInput(raw);
    if (!norm.ok) {
      setError(norm.error);
      return;
    }
    setBusy(true);
    try {
      await setSetting(BROWSER_HOMEPAGE_KEY, norm.url);
      setHomepageDraft(norm.url);
      setNote(TR.tarayici.anaSayfaKaydedildi);
    } catch (e) {
      setError((e as Error).message || t("Ayar kaydedilemedi.", "Could not save the setting."));
    } finally {
      setBusy(false);
    }
  };

  const toggleSetting = async (key: string, next: boolean | string) => {
    setError("");
    setNote("");
    setBusy(true);
    try {
      if (key === BROWSER_AGENT_CONTROL_KEY && !next) {
        abortAgentBrowserAction("izin kapatıldı");
      }
      await setSetting(key, next);
    } catch (e) {
      setError((e as Error).message || t("Ayar kaydedilemedi.", "Could not save the setting."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="box" aria-label={TR.tarayici.ayarlarBaslik}>
      <h2 className="section-label">{TR.tarayici.ayarlarBaslik}</h2>

      <form
        className="setting-row"
        aria-label={TR.tarayici.anaSayfaBaslik}
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          void saveHomepage(homepageDraft);
        }}
      >
        <div className="setting-copy">
          <span className="launch-name">{TR.tarayici.anaSayfaBaslik}</span>
          <span className="meta">{TR.tarayici.anaSayfaAciklama}</span>
        </div>
        <div className="row">
          <Input
            aria-label={TR.tarayici.anaSayfaBaslik}
            value={homepageDraft}
            disabled={busy}
            placeholder={DEFAULT_BROWSER_HOMEPAGE}
            onChange={(e) => {
              setHomepageDraft(e.target.value);
              if (error) setError("");
            }}
          />
          <button type="submit" className="btn" data-variant="default" disabled={busy || !homepageDraft.trim()}>
            {TR.tarayici.anaSayfaKaydet}
          </button>
          {currentHomepage !== DEFAULT_BROWSER_HOMEPAGE && (
            <button
              type="button"
              className="btn"
              data-variant="ghost"
              disabled={busy}
              onClick={() => void saveHomepage(DEFAULT_BROWSER_HOMEPAGE)}
            >
              {TR.tarayici.anaSayfaSifirla}
            </button>
          )}
        </div>
      </form>

      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{t("Yeni sekmede açılan", "New tab opens")}</span>
          <span className="meta">{t("Başlangıç sayfası son gezdiğin siteleri ve kapanan sekmeleri gösterir; internete bağlanmaz.", "The start page shows your recent sites and closed tabs; it doesn't go online.")}</span>
        </div>
        <Segmented<"home" | "start">
          label={t("Yeni sekmede açılan", "New tab opens")}
          value={getNewTabStartPage(settings) ? "start" : "home"}
          onChange={(v) => void toggleSetting(BROWSER_NEW_TAB_KEY, v)}
          options={[{ id: "home", label: TR.tarayici.anaSayfaBaslik }, { id: "start", label: t("Başlangıç sayfası", "Start page") }]}
        />
      </div>

      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{t("Arama motoru", "Search engine")}</span>
          <span className="meta">{t("Adres çubuğuna adres yerine kelime yazınca burada aranır.", "Words typed in the address bar are searched here.")}</span>
        </div>
        <Segmented
          label={t("Arama motoru", "Search engine")}
          value={getSearchEngine(settings).id}
          onChange={(v) => void toggleSetting(BROWSER_SEARCH_ENGINE_KEY, v)}
          options={SEARCH_ENGINES.map((e) => ({ id: e.id, label: e.label }))}
        />
      </div>

      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{TR.tarayici.paylasimDavranisiBaslik}</span>
          <span className="meta">{TR.tarayici.paylasimDavranisiAciklama}</span>
        </div>
        <label className="row meta">
          <input
            type="checkbox"
            aria-label={TR.tarayici.paylasimDavranisiBaslik}
            checked={autoOffOnNav}
            disabled={busy}
            onChange={(e) => void toggleSetting(BROWSER_SHARE_AUTO_OFF_KEY, e.target.checked)}
          />
          <span>{autoOffOnNav ? t("Açık", "On") : t("Kapalı", "Off")}</span>
        </label>
      </div>

      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{TR.tarayici.ajanIslemIzniBaslik}</span>
          <span className="meta">{TR.tarayici.ajanIslemIzniAciklama}</span>
        </div>
        <label className="row meta">
          <input
            type="checkbox"
            aria-label={TR.tarayici.ajanIslemIzniBaslik}
            checked={agentControl}
            disabled={busy}
            onChange={(e) => void toggleSetting(BROWSER_AGENT_CONTROL_KEY, e.target.checked)}
          />
          <span>{agentControl ? t("Açık", "On") : t("Kapalı", "Off")}</span>
        </label>
      </div>

      {note && !error && <span className="meta" role="status">{note}</span>}
      {error && <span className="meta error-text" role="alert">{error}</span>}
    </section>
  );
}
