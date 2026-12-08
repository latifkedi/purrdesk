// Ayarlar > Tercihler: tema, bildirimler, hareketi azaltma, otomatik geri yükleme ve eşik geçişi.
import { useState } from "react";
import { openImporter, openTanisma, setSetting } from "../../app/actions";
import { Button, Segmented } from "../../components/ui";
import { readLocalTanismaStatus, resolveTanismaStatus } from "../../onboarding/logic";
import { requestIntroReplay, requestTourStart } from "../../onboarding/controller";
import { RESTORE_AUTO_KEY, SWITCH_RUNNING_KEY } from "../../lib/p27";
import { useStore } from "../../lib/store";
import { FONT_SIZES, FONT_SIZE_KEY, GLASS_KEY, THEME_KEY, chooseTheme, parseFontSize, parseThemePref, readLocalTheme } from "../../lib/theme";
import { TR } from "../../metin/tr";
import type { ThemePref } from "../../lib/theme";
import { CONFIRM_CLOSE_KEY, isConfirmCloseEnabled } from "../../terminal/closeGuard";

/** `gorunum`: tema, yazı boyutu, hareket, cam; `genel`: bildirim, geri yükleme, geçiş, rehber. */
export function PreferencesSection({ part = "genel" }: { part?: "genel" | "gorunum" }) {
  const settings = useStore((s) => s.settings);
  const safeMode = useStore((s) => s.safeMode);
  const tanismaStatus = useStore((s) => s.tanismaStatus);
  const [saveError, setSaveError] = useState("");
  let localStore: Storage | undefined;
  try { localStore = window.localStorage; } catch { localStore = undefined; }
  const currentTanismaStatus = resolveTanismaStatus(settings, tanismaStatus, readLocalTanismaStatus(localStore));

  const notifications = settings["notifications"] !== false;
  const reduceMotion = settings["reduce_motion"] === true;
  const themePref = parseThemePref(settings[THEME_KEY]) ?? readLocalTheme();

  const onTheme = (pref: ThemePref) => {
    chooseTheme(pref); // hemen uygula; daemon ayarı kalıcı kaynak
    setSaveError("");
    setSetting(THEME_KEY, pref).catch((e: Error) => setSaveError(e.message || "Ayar kaydedilemedi"));
  };

  const updateBool = (key: string, next: boolean) => {
    setSaveError("");
    setSetting(key, next).catch((e: Error) => setSaveError(e.message || "Ayar kaydedilemedi"));
  };

  return (
    <>
      {part === "genel" && safeMode && (
        <section className="warn-box" role="alert" aria-label="Veritabanı güvenli kip uyarısı">
          <strong>Güvenli kip etkin</strong>
          <span className="meta">Veritabanı açılamadığı için geçici bellek içi kip etkin.</span>
          <span className="meta faint">Ayarlar geçici bellekte tutulur; disk kalıcılığı veritabanı onarılana dek kapalıdır.</span>
        </section>
      )}

      {saveError && (
        <div className="warn-box" role="alert">
          <strong>Ayar kaydedilemedi</strong>
          <span className="meta error-text">{saveError}</span>
        </div>
      )}

      {part === "gorunum" ? (
      <section className="box" aria-label="Görünüm">
        <h2 className="section-label">Görünüm</h2>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">Tema</span>
            <span className="meta">Sistem, işletim sisteminin açık/koyu ayarını izler.</span>
          </div>
          <Segmented label="Tema" value={themePref}
            options={[{ id: "system", label: "Sistem" }, { id: "light", label: "Açık" }, { id: "dark", label: "Koyu" }]}
            onChange={(v) => onTheme(v as ThemePref)} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{TR.ayarlar.yaziBoyutu}</span>
            <span className="meta">{TR.ayarlar.yaziBoyutuAciklama}</span>
          </div>
          <Segmented label={TR.ayarlar.yaziBoyutu} value={String(parseFontSize(settings[FONT_SIZE_KEY]))}
            options={FONT_SIZES.map((n) => ({ id: String(n), label: `${n} px` }))}
            onChange={(v) => { setSaveError(""); setSetting(FONT_SIZE_KEY, Number(v)).catch((e: Error) => setSaveError(e.message || "Ayar kaydedilemedi")); }} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">Hareketi azalt</span>
            <span className="meta">{TR.ayarlar.hareketAciklama}</span>
          </div>
          <Segmented label="Hareketi azalt" value={reduceMotion ? "azalt" : "normal"}
            options={[{ id: "normal", label: "Normal" }, { id: "azalt", label: "Azalt" }]}
            onChange={(v) => updateBool("reduce_motion", v === "azalt")} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{TR.ayarlar.cam}</span>
            <span className="meta">{TR.ayarlar.camAciklama}</span>
          </div>
          <Segmented label={TR.ayarlar.cam} value={settings[GLASS_KEY] === false ? "kapali" : "acik"}
            options={[{ id: "acik", label: "Açık" }, { id: "kapali", label: "Kapalı" }]}
            onChange={(v) => updateBool(GLASS_KEY, v === "acik")} />
        </div>
      </section>
      ) : (
      <section className="box" aria-label="Tercihler">
        <h2 className="section-label">Tercihler</h2>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">Bildirimler</span>
            <span className="meta">İzin veya sıra sende bekleyen ajanlar için pencere odakta değilken sessiz masaüstü bildirimi gönder.</span>
          </div>
          <Segmented label="Bildirimler" value={notifications ? "acik" : "kapali"}
            options={[{ id: "acik", label: "Açık" }, { id: "kapali", label: "Kapalı" }]}
            onChange={(v) => updateBool("notifications", v === "acik")} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">Açılışta otomatik geri yükle</span>
            <span className="meta">Purrdesk açılınca son terminal düzenini sormadan geri yükler (Claude oturumları kaldığı konuşmadan).</span>
          </div>
          <Segmented label="Açılışta otomatik geri yükle" value={settings[RESTORE_AUTO_KEY] === true ? "acik" : "kapali"}
            options={[{ id: "kapali", label: "Kapalı" }, { id: "acik", label: "Açık" }]}
            onChange={(v) => updateBool(RESTORE_AUTO_KEY, v === "acik")} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">Kullanım eşiği aşılınca çalışan terminali de geçir</span>
            <span className="meta">Hesap eşiği aşınca çalışan Claude terminali sıradaki hesaba taşınır; yalnız ajan boştayken (sıra sende), iş ortasında kesilmez.</span>
          </div>
          <Segmented label="Çalışan terminali de geçir" value={settings[SWITCH_RUNNING_KEY] === true ? "acik" : "kapali"}
            options={[{ id: "kapali", label: "Kapalı" }, { id: "acik", label: "Açık" }]}
            onChange={(v) => updateBool(SWITCH_RUNNING_KEY, v === "acik")} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{TR.terminal.kapatOnayAyar}</span>
            <span className="meta">{TR.terminal.kapatOnayAyarAciklama}</span>
          </div>
          <Segmented label={TR.terminal.kapatOnayAyar} value={isConfirmCloseEnabled(settings) ? "acik" : "kapali"}
            options={[{ id: "acik", label: TR.terminal.ayarAcik }, { id: "kapali", label: TR.terminal.ayarKapali }]}
            onChange={(v) => updateBool(CONFIRM_CLOSE_KEY, v === "acik")} />
        </div>
        <div className="setting-row" data-testid="ayarlar-tanisma" role="group" aria-labelledby="ayarlar-tanisma-baslik">
          <div className="setting-copy">
            <span className="launch-name" id="ayarlar-tanisma-baslik">{TR.tanisma.ayarlarBolumBaslik}</span>
            <span className="meta">{TR.tanisma.ayarlarBolumAciklama}</span>
            <span className="meta faint" data-testid="ayarlar-tanisma-durum" role="status">{TR.tanisma.durum[currentTanismaStatus]}</span>
          </div>
          <div className="row">
            <Button variant="primary" data-testid="ayarlar-tanisma-surdur" onClick={() => openTanisma({ intent: "resume" })}>{TR.tanisma.ayarlarSurdur}</Button>
            <Button data-testid="ayarlar-tanisma-bastan" onClick={() => openTanisma({ intent: "restart" })}>{TR.tanisma.ayarlarBastan}</Button>
            {currentTanismaStatus !== "baslamadi" && (
              <Button data-testid="ayarlar-tanisma-gozden" onClick={() => openTanisma({ intent: "review" })}>{TR.tanisma.ayarlarGozdenGecir}</Button>
            )}
          </div>
        </div>
        <div className="setting-row" data-testid="ayarlar-icerial">
          <div className="setting-copy">
            <span className="launch-name">{TR.icerial.ayarlarBaslik}</span>
            <span className="meta">{TR.icerial.ayarlarAciklama}</span>
          </div>
          <Button onClick={openImporter}>{TR.icerial.ayarlarDugme}</Button>
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">Rehber</span>
            <span className="meta">Purrdesk'in ana bölümlerini adım adım gösteren kısa turu yeniden başlatır; açılış tanıtımını yeniden oynatır.</span>
          </div>
          <div className="row">
            <Button onClick={requestTourStart}>Rehberi yeniden başlat</Button>
            <Button onClick={requestIntroReplay}>Tanıtımı yeniden oynat</Button>
          </div>
        </div>
      </section>
      )}
    </>
  );
}
