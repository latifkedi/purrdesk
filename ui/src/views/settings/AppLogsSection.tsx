// Ayarlar > Uygulama ve günlükler: sürüm satırı, güncelleme denetimi, günlük klasörü ve güvenli çıkış.
import { useState } from "react";
import { quitAndCloseTerminals } from "../../app/actions";
import {
  checkAppUpdate,
  installAppUpdate,
  setAutoUpdateCheck,
  setUpdaterChannel,
} from "../../app/actions/updaterActions";
import { Segmented } from "../../components/ui";
import { BUILD, copyText, formatBuildDate, versionText } from "../../lib/buildInfo";
import { cancelQuitAll, insideTauri, openLogs, quitApp } from "../../lib/daemon";
import { useStore } from "../../lib/store";
import {
  UPDATER_CHANNEL_KEY,
  isAutoUpdateEnabled,
  parseUpdaterChannel,
} from "../../lib/updater";
import type { UpdateCheckResult, UpdaterChannel } from "../../lib/updater";
import { TR } from "../../metin/tr";
import { t } from "../../lib/dil";

/** Önce daemon + terminalleri kapatır, ardından Tauri kabuğundan çıkar (daemon erişilemezse yine çıkar). */
export async function confirmQuitApplication(): Promise<void> {
  await quitAndCloseTerminals().catch(() => undefined);
  await quitApp();
}

/** Sürüm satırı: uygulama sürümü, commit, derleme tarihi, daemon/protokol sürümü; tıklayınca panoya kopyalar. */
export function VersionRow() {
  return <VersionRowView daemon={useStore((s) => s.daemonVersion)} />;
}

export function VersionRowView({ daemon }: { daemon: { daemon: string; protocol: number } | null }) {
  const [copied, setCopied] = useState<"" | "ok" | "fail">("");
  const text = versionText(BUILD, daemon);
  const onCopy = async () => setCopied((await copyText(text)) ? "ok" : "fail");
  return (
    <div className="setting-row">
      <div className="setting-copy">
        <span className="launch-name">{t("Sürüm", "Version")}</span>
        <dl className="version-list">
          <dt>Uygulama</dt><dd className="mono">{BUILD.version}</dd>
          <dt>Commit</dt><dd className="mono">{BUILD.commit}</dd>
          <dt>Derleme</dt><dd className="mono">{formatBuildDate(BUILD.date)}</dd>
          <dt>Daemon</dt><dd className="mono">{daemon ? `${daemon.daemon} · protokol ${daemon.protocol}` : t("bağlantı yok", "not connected")}</dd>
        </dl>
      </div>
      <button type="button" className="btn" onClick={() => void onCopy()} aria-label={`Sürüm bilgisini kopyala: ${text}`}>
        {copied === "ok" ? t("Kopyalandı", "Copied") : copied === "fail" ? t("Kopyalanamadı", "Could not copy") : "Kopyala"}
      </button>
    </div>
  );
}

export function AppLogsSection() {
  const terminalCount = useStore((s) => s.terminals.length);
  const settings = useStore((s) => s.settings);
  const [confirmQuit, setConfirmQuit] = useState(false);
  const [quitting, setQuitting] = useState(false);
  const [logError, setLogError] = useState("");
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [installingUpdate, setInstallingUpdate] = useState(false);
  const [updateResult, setUpdateResult] = useState<UpdateCheckResult | null>(null);
  const [updateNotice, setUpdateNotice] = useState("");
  const [updateError, setUpdateError] = useState("");
  const tauri = insideTauri();
  const autoCheck = isAutoUpdateEnabled(settings);
  const channel = parseUpdaterChannel(settings[UPDATER_CHANNEL_KEY]);
  const uText = TR.guncelleme;

  const onCheckUpdates = async () => {
    setCheckingUpdate(true);
    setUpdateError("");
    setUpdateNotice("");
    try {
      const res = await checkAppUpdate(channel);
      setUpdateResult(res);
      if (!res.configured) {
        setUpdateNotice(res.reason || uText.yapilandirilmadi);
      } else if (res.available && res.version) {
        setUpdateNotice(uText.yeniSurum(res.version));
      } else {
        setUpdateNotice(uText.guncel(res.current_version || BUILD.version));
      }
    } catch (e) {
      setUpdateError((e as Error).message || uText.hata);
    } finally {
      setCheckingUpdate(false);
    }
  };

  const onInstallUpdate = async () => {
    setInstallingUpdate(true);
    setUpdateError("");
    try {
      const res = await installAppUpdate(channel);
      if (res.installed && res.version) {
        setUpdateNotice(uText.kurulumBasladi(res.version));
      }
    } catch (e) {
      setUpdateError((e as Error).message || uText.kurulumHatasi);
    } finally {
      setInstallingUpdate(false);
    }
  };

  const onToggleAutoCheck = (next: boolean) => {
    setUpdateError("");
    setAutoUpdateCheck(next).catch((e: Error) => setUpdateError(e.message || uText.ayarKaydedilemedi));
  };

  const onChangeChannel = (next: UpdaterChannel) => {
    setUpdateError("");
    setUpdaterChannel(next).catch((e: Error) => setUpdateError(e.message || uText.ayarKaydedilemedi));
  };

  const onOpenLogs = async () => {
    setLogError("");
    try {
      await openLogs();
    } catch (e) {
      setLogError((e as Error).message || t("Günlük klasörü açılamadı", "Could not open the log folder"));
    }
  };

  const onConfirmQuit = async () => {
    setQuitting(true);
    try {
      await confirmQuitApplication();
    } finally {
      setQuitting(false);
    }
  };

  return (
    <section className="box" aria-label={t("Uygulama ve günlükler", "App and logs")}>
      <h2 className="section-label">{t("Uygulama ve günlükler", "App and logs")}</h2>
      <VersionRow />
      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{uText.baslik}</span>
          <span className="meta">{tauri ? (updateNotice || uText.aciklama) : uText.tauriGerekli}</span>
        </div>
        <div className="row">
          {updateResult?.available && updateResult.version && (
            <button type="button" className="btn" data-variant="primary" disabled={!tauri || installingUpdate} onClick={() => void onInstallUpdate()}>
              {installingUpdate ? uText.kuruluyor : uText.indirVeKur}
            </button>
          )}
          <button type="button" className="btn" disabled={!tauri || checkingUpdate || installingUpdate} onClick={() => void onCheckUpdates()}>
            {checkingUpdate ? uText.denetleniyor : uText.denetle}
          </button>
        </div>
      </div>
      {updateError && <span className="meta error-text" role="alert">{updateError}</span>}

      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{uText.otomatikBaslik}</span>
          <span className="meta">{uText.otomatikAciklama}</span>
        </div>
        <Segmented
          label={uText.otomatikBaslik}
          value={autoCheck ? "acik" : "kapali"}
          options={[{ id: "acik", label: uText.acik }, { id: "kapali", label: uText.kapali }]}
          onChange={(v) => onToggleAutoCheck(v === "acik")}
        />
      </div>

      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{uText.kanalBaslik}</span>
          <span className="meta">{uText.kanalAciklama}</span>
        </div>
        <Segmented
          label={uText.kanalBaslik}
          value={channel}
          options={[{ id: "stable", label: uText.kanalKararli }, { id: "preview", label: uText.kanalOnizleme }]}
          onChange={(v) => onChangeChannel(v as UpdaterChannel)}
        />
      </div>

      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{t("Günlük klasörü", "Log folder")}</span>
          <span className="meta">{tauri ? t("Daemon ve kabuk günlüklerini Gezginde aç.", "Open the daemon and shell logs in Explorer.") : t("Yalnız masaüstü (Tauri) kabuğunda etkin.", "Only active in the desktop (Tauri) shell.")}</span>
        </div>
        <button type="button" className="btn" disabled={!tauri} onClick={() => void onOpenLogs()}>
          Günlük klasörünü aç
        </button>
      </div>
      {logError && <span className="meta error-text" role="alert">{logError}</span>}

      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">{t("Çıkış ve terminal temizliği", "Quit and terminal cleanup")}</span>
          <span className="meta">Açık {terminalCount} terminali ve daemon sürecini güvenli şekilde kapatır.</span>
        </div>
        {!confirmQuit ? (
          <button type="button" className="btn" data-variant="danger" onClick={() => setConfirmQuit(true)}>
            Çık ve terminalleri kapat
          </button>
        ) : (
          <div className="row">
            <button type="button" className="btn" data-variant="ghost" disabled={quitting} onClick={() => { setConfirmQuit(false); void cancelQuitAll(); }}>
              Vazgeç
            </button>
            <button type="button" className="btn" data-variant="danger" disabled={quitting} onClick={() => void onConfirmQuit()}>
              {quitting ? t("Kapatılıyor…", "Closing…") : "Evet, kapat"}
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
