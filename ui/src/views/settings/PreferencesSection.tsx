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
import { chooseLang, readLangPref, t } from "../../lib/dil";
import { CHAT_VIEW_KEY, chatViewEnabled } from "../../terminal/chatView";
import type { LangPref } from "../../lib/dil";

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
  const [langPref, setLangPref] = useState<LangPref>(() => readLangPref() ?? "tr");

  const onTheme = (pref: ThemePref) => {
    chooseTheme(pref); // hemen uygula; daemon ayarı kalıcı kaynak
    setSaveError("");
    setSetting(THEME_KEY, pref).catch((e: Error) => setSaveError(e.message || t("Ayar kaydedilemedi", "Could not save the setting")));
  };

  const updateBool = (key: string, next: boolean) => {
    setSaveError("");
    setSetting(key, next).catch((e: Error) => setSaveError(e.message || t("Ayar kaydedilemedi", "Could not save the setting")));
  };

  return (
    <>
      {part === "genel" && safeMode && (
        <section className="warn-box" role="alert" aria-label={t("Veritabanı güvenli kip uyarısı", "Database safe mode warning")}>
          <strong>{t("Güvenli kip etkin", "Safe mode is on")}</strong>
          <span className="meta">{t("Veritabanı açılamadığı için geçici bellek içi kip etkin.", "The database could not be opened, so a temporary in-memory mode is on.")}</span>
          <span className="meta faint">{t("Ayarlar geçici bellekte tutulur; disk kalıcılığı veritabanı onarılana dek kapalıdır.", "Settings are kept in memory; saving to disk is off until the database is repaired.")}</span>
        </section>
      )}

      {saveError && (
        <div className="warn-box" role="alert">
          <strong>{t("Ayar kaydedilemedi", "Could not save the setting")}</strong>
          <span className="meta error-text">{saveError}</span>
        </div>
      )}

      {part === "gorunum" ? (
      <section className="box" aria-label={TR.ayarlar.gorunum}>
        <h2 className="section-label">{TR.ayarlar.gorunum}</h2>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{TR.ayarlar.dil} / Language</span>
            <span className="meta">{TR.ayarlar.dilAciklama}</span>
          </div>
          <Segmented label="Dil / Language" value={langPref}
            options={[{ id: "tr", label: "Türkçe" }, { id: "en", label: "English" }, { id: "system", label: TR.ayarlar.dilSistem }]}
            onChange={(v) => { setLangPref(v as LangPref); chooseLang(v as LangPref); }} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{TR.ayarlar.tema}</span>
            <span className="meta">{TR.ayarlar.temaAciklama}</span>
          </div>
          <Segmented label={TR.ayarlar.tema} value={themePref}
            options={[{ id: "system", label: t("Sistem", "System") }, { id: "light", label: t("Açık", "Light") }, { id: "dark", label: t("Koyu", "Dark") }]}
            onChange={(v) => onTheme(v as ThemePref)} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{TR.ayarlar.yaziBoyutu}</span>
            <span className="meta">{TR.ayarlar.yaziBoyutuAciklama}</span>
          </div>
          <Segmented label={TR.ayarlar.yaziBoyutu} value={String(parseFontSize(settings[FONT_SIZE_KEY]))}
            options={FONT_SIZES.map((n) => ({ id: String(n), label: `${n} px` }))}
            onChange={(v) => { setSaveError(""); setSetting(FONT_SIZE_KEY, Number(v)).catch((e: Error) => setSaveError(e.message || t("Ayar kaydedilemedi", "Could not save the setting"))); }} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{TR.ayarlar.hareket}</span>
            <span className="meta">{TR.ayarlar.hareketAciklama}</span>
          </div>
          <Segmented label={TR.ayarlar.hareket} value={reduceMotion ? "azalt" : "normal"}
            options={[{ id: "normal", label: "Normal" }, { id: "azalt", label: t("Azalt", "Reduce") }]}
            onChange={(v) => updateBool("reduce_motion", v === "azalt")} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{TR.ayarlar.cam}</span>
            <span className="meta">{TR.ayarlar.camAciklama}</span>
          </div>
          <Segmented label={TR.ayarlar.cam} value={settings[GLASS_KEY] === false ? "kapali" : "acik"}
            options={[{ id: "acik", label: t("Açık", "On") }, { id: "kapali", label: t("Kapalı", "Off") }]}
            onChange={(v) => updateBool(GLASS_KEY, v === "acik")} />
        </div>
      </section>
      ) : (
      <section className="box" aria-label={t("Tercihler", "Preferences")}>
        <h2 className="section-label">{t("Tercihler", "Preferences")}</h2>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{t("Bildirimler", "Notifications")}</span>
            <span className="meta">{t("İzin veya sıra sende bekleyen ajanlar için pencere odakta değilken sessiz masaüstü bildirimi gönder.", "Send a quiet desktop notification for agents waiting on you while the window is not focused.")}</span>
          </div>
          <Segmented label={t("Bildirimler", "Notifications")} value={notifications ? "acik" : "kapali"}
            options={[{ id: "acik", label: t("Açık", "On") }, { id: "kapali", label: t("Kapalı", "Off") }]}
            onChange={(v) => updateBool("notifications", v === "acik")} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{t("Açılışta otomatik geri yükle", "Restore automatically at startup")}</span>
            <span className="meta">{t("Purrdesk açılınca son terminal düzenini sormadan geri yükler (Claude oturumları kaldığı konuşmadan).", "When Purrdesk opens, the last terminal layout is restored without asking (Claude sessions resume their conversation).")}</span>
          </div>
          <Segmented label={t("Açılışta otomatik geri yükle", "Restore automatically at startup")} value={settings[RESTORE_AUTO_KEY] === true ? "acik" : "kapali"}
            options={[{ id: "kapali", label: t("Kapalı", "Off") }, { id: "acik", label: t("Açık", "On") }]}
            onChange={(v) => updateBool(RESTORE_AUTO_KEY, v === "acik")} />
        </div>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{t("Kullanım eşiği aşılınca çalışan terminali de geçir", "Move running terminals too when the usage threshold is passed")}</span>
            <span className="meta">{t("Hesap eşiği aşınca çalışan Claude terminali sıradaki hesaba taşınır; yalnız ajan boştayken (sıra sende), iş ortasında kesilmez.", "When an account passes its threshold, the running Claude terminal moves to the next account; only while the agent is idle, never mid-task.")}</span>
          </div>
          <Segmented label={t("Çalışan terminali de geçir", "Move running terminals too")} value={settings[SWITCH_RUNNING_KEY] === true ? "acik" : "kapali"}
            options={[{ id: "kapali", label: t("Kapalı", "Off") }, { id: "acik", label: t("Açık", "On") }]}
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
        <div className="setting-row" data-testid="ayarlar-sohbet-gorunumu">
          <div className="setting-copy">
            <span className="launch-name">{t("Sohbet görünümü (deneysel)", "Chat view (experimental)")}</span>
            <span className="meta">{t("Açınca her terminal bölmesinde bir sohbet düğmesi çıkar: Claude ya da Codex oturumu, Claude Desktop gibi baloncuklarla gösterilir ve istem oradan yazılır. Eski terminal görünümü değişmez, tek tıkla geri dönülür.", "Adds a chat button to each terminal pane: a Claude or Codex session is shown as bubbles, like Claude Desktop, and you can type the prompt there. The classic terminal view stays as it is, one click away.")}</span>
          </div>
          <Segmented label={t("Sohbet görünümü (deneysel)", "Chat view (experimental)")} value={chatViewEnabled(settings) ? "acik" : "kapali"}
            options={[{ id: "kapali", label: t("Kapalı", "Off") }, { id: "acik", label: t("Açık", "On") }]}
            onChange={(v) => updateBool(CHAT_VIEW_KEY, v === "acik")} />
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
            <span className="launch-name">{t("Rehber", "Guide")}</span>
            <span className="meta">{t("Purrdesk'in ana bölümlerini adım adım gösteren kısa turu yeniden başlatır; açılış tanıtımını yeniden oynatır.", "Restarts the short tour of Purrdesk's main sections and replays the intro.")}</span>
          </div>
          <div className="row">
            <Button onClick={requestTourStart}>{t("Rehberi yeniden başlat", "Restart the guide")}</Button>
            <Button onClick={requestIntroReplay}>{t("Tanıtımı yeniden oynat", "Replay the intro")}</Button>
          </div>
        </div>
      </section>
      )}
    </>
  );
}
