// Ayarlar görünümü (v0.3): sekmeli düzen (tarayıcı ayarları Genel sekmesinde). Genel · Görünüm · Ajanlar ve hesaplar · Kasa · Gelişmiş ve günlükler.
// Sekme adresi #/ayarlar/<sekme> olarak replaceState ile yazılır (geri düğmesi geçmişi kirletmez).
import { useEffect, useState } from "react";
import { TabBar } from "../../components/ui";
import { useStore } from "../../lib/store";
import { TR } from "../../metin/tr";
import { AccountsSection } from "./AccountsSection";
import { AppLogsSection, confirmQuitApplication, VersionRow, VersionRowView } from "./AppLogsSection";
import { BrowserSection } from "./BrowserSection";
import { KasaSection } from "./KasaSection";
import { PreferencesSection } from "./PreferencesSection";
import { SwitchSection } from "./SwitchSection";
import { SystemSection } from "./SystemSection";

export { confirmQuitApplication, VersionRow, VersionRowView };

export const SETTINGS_TABS = [
  { id: "genel", label: TR.ayarlar.genel },
  { id: "gorunum", label: TR.ayarlar.gorunum },
  { id: "hesaplar", label: TR.ayarlar.ajanlar },
  { id: "kasa", label: TR.ayarlar.kasa },
  { id: "gelismis", label: TR.ayarlar.gelismis },
] as const;
export type SettingsTabId = (typeof SETTINGS_TABS)[number]["id"];

export function parseSettingsTab(v: unknown): SettingsTabId {
  return SETTINGS_TABS.some((t) => t.id === v) ? (v as SettingsTabId) : "genel";
}

function initialTab(): SettingsTabId {
  try {
    const m = /^#\/ayarlar\/([^/?#]+)/.exec(window.location.hash);
    return parseSettingsTab(m ? decodeURIComponent(m[1]) : null);
  } catch {
    return "genel";
  }
}

/** `tab`: başlangıç sekmesi (verilmezse adres, o da yoksa Genel). */
export function Settings({ tab: first }: { tab?: SettingsTabId }) {
  const accountCount = useStore((s) => s.accounts.length);
  const [tab, setTab] = useState<SettingsTabId>(() => first ?? initialTab());

  useEffect(() => {
    const sync = () => {
      if (window.location.hash.startsWith("#/ayarlar")) setTab(initialTab());
    };
    window.addEventListener("popstate", sync);
    window.addEventListener("hashchange", sync);
    return () => {
      window.removeEventListener("popstate", sync);
      window.removeEventListener("hashchange", sync);
    };
  }, []);

  const select = (id: string) => {
    const next = parseSettingsTab(id);
    setTab(next);
    try { window.history.replaceState(window.history.state, "", `#/ayarlar/${next}`); } catch { /* adres yazılamadı: sekme yine değişir */ }
  };

  return (
    <div className="view-pad settings-pad" data-tour="settings-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">{TR.ayarlar.baslik}</h1>
          <p className="meta">{TR.ayarlar.aciklama}</p>
        </div>
      </div>

      <TabBar tabs={[...SETTINGS_TABS]} active={tab} onSelect={select} label={TR.ayarlar.sekmeler} />

      <div className="settings-body" role="tabpanel" aria-label={SETTINGS_TABS.find((t) => t.id === tab)?.label}>
        {tab === "genel" && (
          <>
            <PreferencesSection part="genel" />
            <BrowserSection />
          </>
        )}
        {tab === "gorunum" && <PreferencesSection part="gorunum" />}
        {tab === "hesaplar" && (
          <>
            <AccountsSection />
            {accountCount > 1 && <SwitchSection />}
          </>
        )}
        {tab === "kasa" && <KasaSection />}
        {tab === "gelismis" && (
          <>
            <SystemSection />
            <AppLogsSection />
          </>
        )}
      </div>
    </div>
  );
}
