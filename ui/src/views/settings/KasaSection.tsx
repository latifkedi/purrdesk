// Ayarlar > Kasa (W2-H): Masa'nın kendi şifreli kasası. Şifre ekranda gösterilmez; "Şifreyi kopyala" daemon'un
// panoya yazmasıdır ve süre dolunca pano kendiliğinden temizlenir. Site başına ilk kopyalamada onay sorulur.
// Denetim 1 K1: onay, silme, ayar, kurulum ve hatırlanan kilit Masa kabuğunun yerel Windows onay penceresinden geçer.
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  cleanPath, importSummary, kasaApprove, kasaChangePassword, kasaCopy, kasaDelete, kasaDeleteSource, kasaErrorText,
  kasaForgetDevice, kasaImport, kasaList, kasaLock, kasaRevoke, kasaSettings, kasaSetup, kasaStatus, kasaUnlock,
  kasaUnlockRemembered, locksAtText,
} from "../../app/actions/kasaActions";
import { PathInput } from "../../components/PathInput";
import { EmptyState, Input, restoreDialogFocus } from "../../components/ui";
import type { KasaEntry, KasaEntryList, KasaStatus } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { TR } from "../../metin/tr";
import { t } from "../../lib/dil";

export const KASA_SEARCH_DEBOUNCE_MS = 180;

type Run = (fn: () => Promise<unknown>, fallback: string) => Promise<boolean>;

function useRunner(): { busy: boolean; error: string; note: string; setNote: (s: string) => void; run: Run } {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const run: Run = useCallback(async (fn, fallback) => {
    setError("");
    setBusy(true);
    try {
      await fn();
      return true;
    } catch (e) {
      setError(kasaErrorText(e, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, note, setNote, run };
}

export function validateKasaSetup(pw: string, pw2: string): { valid: boolean; error: string } {
  if (pw.length > 0 && pw.length < 8) {
    return { valid: false, error: t("Ana parola en az 8 karakter olmalı.", "The master password must be at least 8 characters.") };
  }
  if (pw2.length > 0 && pw !== pw2) {
    return { valid: false, error: t("Parolalar aynı değil.", "The passwords do not match.") };
  }
  return { valid: pw.length >= 8 && pw === pw2, error: "" };
}

export function KasaSetupForm({
  r,
  initialPw = "",
  initialPw2 = "",
}: {
  r: ReturnType<typeof useRunner>;
  initialPw?: string;
  initialPw2?: string;
}) {
  const [pw, setPw] = useState(initialPw);
  const [pw2, setPw2] = useState(initialPw2);
  const pwId = useId();
  const pw2Id = useId();
  const errId = useId();
  const check = validateKasaSetup(pw, pw2);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!check.valid) return;
    void r.run(() => kasaSetup(pw, 15), t("Kasa kurulamadı", "Could not set up the password safe")).then((ok) => { if (ok) { setPw(""); setPw2(""); } });
  };
  return (
    <form className="setting-row kasa-setup-form" aria-label={t("Kasa kur", "Set up password safe")} onSubmit={submit}>
      <div className="setting-copy">
        <span className="launch-name">{t("Kasa kur", "Set up password safe")}</span>
        <span className="meta">{t("Ana parola en az 8 karakter. Unutulursa kasa açılamaz: kurtarma yok.", "The master password is at least 8 characters. If you forget it, the password safe cannot be opened: there is no recovery.")}</span>
      </div>
      <div className="kasa-setup-fields">
        <div className="kasa-field">
          <label className="meta kasa-field-label" htmlFor={pwId}>{t("Ana parola", "Master password")}</label>
          <Input id={pwId} type="password" placeholder={t("Ana parola", "Master password")} aria-label={t("Ana parola", "Master password")}
            aria-invalid={pw.length > 0 && pw.length < 8 ? true : undefined}
            aria-describedby={check.error ? errId : undefined}
            autoComplete="new-password" value={pw} disabled={r.busy}
            onChange={(e) => setPw(e.target.value)} />
        </div>
        <div className="kasa-field">
          <label className="meta kasa-field-label" htmlFor={pw2Id}>{t("Ana parola (tekrar)", "Master password (again)")}</label>
          <Input id={pw2Id} type="password" placeholder={t("Ana parola (tekrar)", "Master password (again)")} aria-label={t("Ana parola (tekrar)", "Master password (again)")}
            aria-invalid={pw2.length > 0 && pw !== pw2 ? true : undefined}
            aria-describedby={check.error ? errId : undefined}
            autoComplete="new-password" value={pw2} disabled={r.busy}
            onChange={(e) => setPw2(e.target.value)} />
        </div>
        <button type="submit" className="btn" data-variant="primary" disabled={r.busy || !check.valid}>{t("Kur", "Set up")}</button>
      </div>
      {check.error && <span id={errId} className="meta error-text kasa-form-err" role="alert">{check.error}</span>}
    </form>
  );
}

function UnlockForm({ st, r }: { st: KasaStatus; r: ReturnType<typeof useRunner> }) {
  const [pw, setPw] = useState("");
  const [remember, setRemember] = useState(false);
  const waitS = Math.ceil((st.retry_after_ms ?? 0) / 1000);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const value = pw;
    setPw("");
    void r.run(() => kasaUnlock(value, remember), t("Kasa açılamadı", "Could not unlock the password safe"));
  };
  return (
    <>
    <form className="setting-row" aria-label={t("Kasayı aç", "Unlock password safe")} onSubmit={submit}>
      <div className="setting-copy">
        <span className="launch-name">{t("Kasa kilitli", "The password safe is locked")}</span>
        <span className="meta">{waitS > 0 ? t(`Çok fazla yanlış deneme: ${waitS} sn bekleyin.`, `Too many wrong attempts: wait ${waitS} s.`) : t("Ana parolayla açın.", "Unlock with the master password.")}</span>
      </div>
      <div className="row">
        <Input type="password" placeholder={t("Ana parola", "Master password")} aria-label={t("Ana parola", "Master password")} autoComplete="current-password" value={pw} disabled={r.busy}
          onChange={(e) => setPw(e.target.value)} />
        <label className="meta row" title={t("Anahtar bu Windows kullanıcısına bağlı (DPAPI) saklanır; kasa dosyası yine taşınabilir kalır.", "The key is stored bound to this Windows user (DPAPI); the password safe file stays portable.")}>
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> {t("Bu PC'de hatırla", "Remember on this PC")}
        </label>
        <button type="submit" className="btn" data-variant="primary" disabled={r.busy || !pw}>{t("Aç", "Unlock")}</button>
        {st.remembered && (
          <button type="button" className="btn" disabled={r.busy}
            onClick={() => void r.run(kasaUnlockRemembered, t("Hatırlanan kilit açılamadı", "Could not use the remembered unlock"))}>{t("Parolasız aç (bu PC)", "Unlock without password (this PC)")}</button>
        )}
      </div>
    </form>
    {remember && (
      <p className="meta error-text" role="note">
        {t("Uyarı: \"Bu PC'de hatırla\" açıkken aynı Windows kullanıcısıyla çalışan programlar (terminaldeki ajanlar dahil) kasayı açabilir. Yalnız güvendiğiniz bilgisayarda açın.", "Warning: while \"Remember on this PC\" is on, programs running as the same Windows user (including agents in terminals) can open the password safe. Only turn it on for a computer you trust.")}
      </p>
    )}
    </>
  );
}

function EntryRow({ e, onChanged, r }: { e: KasaEntry; onChanged: () => void; r: ReturnType<typeof useRunner> }) {
  const doCopy = async (field: "password" | "username") => {
    const res = await kasaCopy(e.id, field);
    r.setNote(`${field === "password" ? t("Şifre", "Password") : t("Kullanıcı adı", "Username")} ${t("panoya kopyalandı;", "copied to the clipboard;")} ${t(`${res.clear_after_s} sn sonra silinir.`, `cleared in ${res.clear_after_s} s.`)}`);
  };
  const copy = (field: "password" | "username") => void r.run(() => doCopy(field), t("Kopyalanamadı", "Could not copy"));
  // İlk kullanım onayı kabuğun yerel onay penceresinde sorulur; onaylanınca hemen kopyalanır.
  const approveAndCopy = () => void r.run(async () => {
    await kasaApprove(e.site);
    onChanged();
    await doCopy("password");
  }, t("Onaylanamadı", "Could not approve"));
  return (
    <li className="account-row" data-testid={`kasa-${e.id}`}>
      <div className="account-head">
        <span className="account-name">{e.name}</span>
        {e.approved && <span className="account-chip" title={t("Bu site için kopyalama onaylı", "Copying approved for this site")}>{t("Onaylı", "Approved")}</span>}
      </div>
      <div className="account-sub meta faint">
        {e.host && <span className="mono">{e.host}</span>}
        {e.username && <><span aria-hidden="true">·</span><span>{e.username}</span></>}
        {e.folder && <><span aria-hidden="true">·</span><span>{e.folder}</span></>}
      </div>
      <div className="row">
        <button type="button" className="btn" disabled={r.busy}
          title={e.approved ? undefined : t("İlk kullanım: Purrdesk onay penceresi açılır", "First use: Purrdesk opens a confirmation window")}
          onClick={() => (e.approved ? copy("password") : approveAndCopy())}>{t("Şifreyi kopyala", "Copy password")}</button>
        {e.username && <button type="button" className="btn" data-variant="ghost" disabled={r.busy} onClick={() => copy("username")}>{t("Kullanıcı adını kopyala", "Copy username")}</button>}
        {e.approved && (
          <button type="button" className="btn" data-variant="ghost" disabled={r.busy}
            onClick={() => void r.run(async () => { await kasaRevoke(e.site); onChanged(); }, t("Onay kaldırılamadı", "Could not remove the approval"))}>{t("Onayı kaldır", "Remove approval")}</button>
        )}
        <button type="button" className="btn" data-variant="ghost" disabled={r.busy}
          onClick={() => void r.run(async () => { await kasaDelete(e.id, e.name); onChanged(); }, t("Silinemedi", "Could not delete"))}>{t("Sil", "Delete")}</button>
      </div>
    </li>
  );
}

/** Son içe aktarılan dosyanın yolu: kasa kilitlenince ya da sekme değişince "güvenli sil" önerisi kaybolmasın, açık şifreler diskte unutulmasın. */
let importedSource = "";

function ImportRow({ st, r, onDone }: { st: KasaStatus; r: ReturnType<typeof useRunner>; onDone: () => void }) {
  const [path, setPath] = useState("");
  const [exportPw, setExportPw] = useState("");
  const [last, setLast] = useState(importedSource);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const p = cleanPath(path);
    const pw = exportPw;
    setExportPw("");
    void r.run(async () => {
      const res = await kasaImport(p, pw || undefined);
      importedSource = p;
      setLast(p);
      setPath("");
      r.setNote(`${t("İçe aktarıldı", "Imported")}: ${importSummary(res)}.`);
      onDone();
    }, t("İçe aktarılamadı", "Could not import"));
  };
  return (
    <>
      <form className="setting-row" aria-label={TR.kasa.iceAktarBaslik} onSubmit={submit}>
        <div className="setting-copy">
          <span className="launch-name">{TR.kasa.iceAktarBaslik}</span>
          <span className="meta">{TR.kasa.iceAktarAciklama}</span>
        </div>
        <div className="row">
          <PathInput kind="file" aria-label={TR.kasa.iceAktarYolEtiket} placeholder={TR.kasa.iceAktarYolYer} value={path}
            disabled={r.busy} onChange={setPath} />
          <Input type="password" aria-label={TR.kasa.iceAktarParolaEtiket} placeholder={TR.kasa.iceAktarParolaYer}
            autoComplete="off" value={exportPw} disabled={r.busy} onChange={(e) => setExportPw(e.target.value)} />
          <button type="submit" className="btn" disabled={r.busy || !cleanPath(path)}>{TR.kasa.iceAktarDugme}</button>
        </div>
      </form>
      {st.source_pending && last && (
        <div className="setting-row" role="group" aria-label={TR.kasa.guvenliSilBaslik}>
          <div className="setting-copy">
            <span className="launch-name">{TR.kasa.guvenliSilBaslik}</span>
            <span className="meta">{TR.kasa.guvenliSilAciklama}</span>
            <span className="meta mono">{last}</span>
          </div>
          <button type="button" className="btn" data-variant="danger" disabled={r.busy}
            onClick={() => void r.run(async () => {
              await kasaDeleteSource(last);
              importedSource = "";
              setLast("");
              r.setNote(TR.kasa.guvenliSilindi);
            }, t("Dosya silinemedi", "Could not delete the file"))}>
            {TR.kasa.guvenliSilDugme}
          </button>
        </div>
      )}
    </>
  );
}

function SettingsRow({ st, r }: { st: KasaStatus; r: ReturnType<typeof useRunner> }) {
  const [idle, setIdle] = useState(String(st.idle_minutes));
  const [clip, setClip] = useState(String(st.clipboard_seconds));
  const [oldPw, setOldPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const idleN = Number(idle);
  const clipN = Number(clip);
  const valid = Number.isInteger(idleN) && idleN >= 1 && idleN <= 240 && Number.isInteger(clipN) && clipN >= 5 && clipN <= 120;
  return (
    <>
      <form className="setting-row" aria-label={t("Kasa ayarları", "Password safe settings")} onSubmit={(e) => {
        e.preventDefault();
        void r.run(() => kasaSettings(idleN, clipN), t("Ayar kaydedilemedi", "Could not save the setting")).then((ok) => { if (ok) r.setNote(t("Kasa ayarları kaydedildi.", "Password safe settings saved.")); });
      }}>
        <div className="setting-copy">
          <span className="launch-name">{t("Kilit ve pano", "Lock and clipboard")}</span>
          <span className="meta">{t("Boşta kalınca kilitlenme (1-240 dk) ve panonun temizlenme süresi (5-120 sn).", "Lock after idle time (1-240 min) and clipboard clear time (5-120 s).")}</span>
        </div>
        <div className="row">
          <Input aria-label={t("Boşta kilit (dakika)", "Idle lock (minutes)")} inputMode="numeric" value={idle} onChange={(e) => setIdle(e.target.value)} />
          <Input aria-label={t("Pano temizleme (saniye)", "Clear clipboard (seconds)")} inputMode="numeric" value={clip} onChange={(e) => setClip(e.target.value)} />
          <button type="submit" className="btn" disabled={r.busy || !valid}>{t("Kaydet", "Save")}</button>
        </div>
      </form>
      <form className="setting-row" aria-label={t("Ana parolayı değiştir", "Change master password")} onSubmit={(e) => {
        e.preventDefault();
        void r.run(() => kasaChangePassword(oldPw, newPw), t("Parola değiştirilemedi", "Could not change the password")).then((ok) => {
          setOldPw("");
          setNewPw("");
          if (ok) r.setNote(t("Ana parola değişti; bu PC'deki hatırlanan kilit silindi.", "Master password changed; the remembered unlock on this PC was removed."));
        });
      }}>
        <div className="setting-copy">
          <span className="launch-name">{t("Ana parolayı değiştir", "Change master password")}</span>
        </div>
        <div className="row">
          <Input type="password" placeholder={t("Mevcut parola", "Current password")} aria-label={t("Mevcut parola", "Current password")} autoComplete="current-password" value={oldPw} onChange={(e) => setOldPw(e.target.value)} />
          <Input type="password" placeholder={t("Yeni parola (en az 8 karakter)", "New password (at least 8 characters)")} aria-label={t("Yeni parola", "New password")} autoComplete="new-password" value={newPw} onChange={(e) => setNewPw(e.target.value)} />
          <button type="submit" className="btn" disabled={r.busy || !oldPw || newPw.length < 8}>{t("Değiştir", "Change")}</button>
        </div>
      </form>
      {st.remembered && (
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{t("Bu PC'de hatırlanıyor", "Remembered on this PC")}</span>
            <span className="meta">{t("Kilitlendikten sonra parolasız açılabilir. Kapatmak için unut.", "After locking it can be unlocked without a password. Forget it to turn this off.")}</span>
          </div>
          <button type="button" className="btn" disabled={r.busy} onClick={() => void r.run(kasaForgetDevice, t("Kaldırılamadı", "Could not remove"))}>{t("Unut", "Forget")}</button>
        </div>
      )}
    </>
  );
}

export function KasaSection() {
  const st = useStore((s) => s.kasa);
  const conn = useStore((s) => s.conn);
  const now = useNow();
  const r = useRunner();
  const [query, setQuery] = useState("");
  const [fetched, setList] = useState<KasaEntryList | null>(null);
  const unlocked = st?.unlocked === true;
  const list = unlocked ? fetched : null;  // kilitliyken eski liste gösterilmez
  const sectionRef = useRef<HTMLElement>(null);
  const kasaPhase = !st ? "none" : !st.exists ? "setup" : !unlocked ? "locked" : "unlocked";
  const entryCount = list?.entries.length ?? 0;
  const prevFocusKeyRef = useRef<string | null>(null);

  useEffect(() => {
    const nextKey = `${kasaPhase}:${entryCount}:${Boolean(st?.remembered)}`;
    const prevKey = prevFocusKeyRef.current;
    prevFocusKeyRef.current = nextKey;
    if (prevKey === null || prevKey === nextKey || typeof document === "undefined") return;
    const active = document.activeElement;
    if (!active || active === document.body) {
      restoreDialogFocus(sectionRef.current);
    }
  }, [kasaPhase, entryCount, st?.remembered]);

  useEffect(() => {
    if (conn === "online") void kasaStatus().catch(() => undefined);
  }, [conn]);

  const seqRef = useRef(0);
  const load = useCallback((q: string) => {
    const seq = ++seqRef.current;
    void kasaList(q)
      .then((res) => { if (seq === seqRef.current) setList(res); })
      .catch(() => { if (seq === seqRef.current) setList(null); });
  }, []);
  const refresh = useCallback(() => { load(query); }, [load, query]);

  // Sorgu değişince kısa bekle: her tuşta istek gitmesin, yalnız son isteğin yanıtı uygulansın.
  useEffect(() => {
    if (!unlocked) return;
    const timer = setTimeout(() => load(query), KASA_SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [unlocked, load, query, st?.entry_count]);
  useEffect(() => () => { seqRef.current += 1; }, []);

  // O4: kabuk liste belirtecini pencere görünür değilken vermez; pencere öne gelince yeniden dene
  useEffect(() => {
    if (!unlocked) return;
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [unlocked, refresh]);

  return (
    <section ref={sectionRef} className="box" aria-label={t("Kasa", "Password safe")}>
      <h2 className="section-label">{t("Kasa", "Password safe")}</h2>
      <p className="meta faint">
        {t("Şifreler bu bilgisayarda ana parolayla şifreli tek dosyada durur (Argon2id + AES-256-GCM); dosya başka PC'ye taşınabilir.", "Passwords are kept on this computer in one file encrypted with your master password (Argon2id + AES-256-GCM); the file can be moved to another PC.")}
        {" "}{t("Ajanlar şifreyi görmez, yalnız \"bu site için kayıt var mı\" bilgisini alır.", "Agents never see the password; they only learn whether there is an entry for the site.")}
      </p>
      {!st ? (
        <EmptyState title={t("Kasa durumu okunamadı", "Could not read the password safe status")} hint={t("Daemon bağlantısını bekleyin.", "Wait for the daemon connection.")} />
      ) : !st.exists ? (
        <KasaSetupForm r={r} />
      ) : !unlocked ? (
        <UnlockForm st={st} r={r} />
      ) : (
        <>
          <div className="setting-row">
            <div className="setting-copy">
              <span className="launch-name">{t(`Kasa açık · ${st.entry_count ?? 0} kayıt`, `Password safe unlocked · ${st.entry_count ?? 0} entries`)}</span>
              <span className="meta">{locksAtText(st.locks_at, now)}{st.recovered ? t(" · Ana dosya bozuktu, yedekten geri yüklendi.", " · The main file was damaged and was restored from backup.") : ""}</span>
              {st.rollback && (
                <span className="meta error-text" role="alert">
                  {t("Uyarı: kasa dosyası bu bilgisayarda bilinen son sürümden eski (geri alınmış ya da eski yedekten konmuş olabilir). Silinen kayıtlar ve kaldırılan onaylar geri gelmiş olabilir; kontrol edin.", "Warning: the password safe file is older than the last version this computer knows (it may have been rolled back or restored from an old backup). Deleted entries and removed approvals may be back; please check.")}
                </span>
              )}
            </div>
            <button type="button" className="btn" disabled={r.busy} onClick={() => void r.run(kasaLock, t("Kilitlenemedi", "Could not lock"))}>{t("Kilitle", "Lock")}</button>
          </div>
          <ImportRow st={st} r={r} onDone={refresh} />
          <div className="setting-row">
            <Input aria-label={t("Kasada ara", "Search the password safe")} placeholder={t("Site, ad ya da kullanıcı adı", "Site, name or username")} value={query} maxLength={128}
              onChange={(e) => setQuery(e.target.value)} />
          </div>
          {list && list.entries.length === 0 ? (
            <EmptyState title={query ? t("Eşleşen kayıt yok", "No matching entries") : t("Kasa boş", "The password safe is empty")} hint={query ? undefined : t("Bitwarden'dan içe aktararak başlayın.", "Start by importing from Bitwarden.")} />
          ) : (
            <ul className="account-list" aria-label={t("Kasa kayıtları", "Password safe entries")}>
              {list?.entries.map((e) => <EntryRow key={e.id} e={e} r={r} onChanged={refresh} />)}
            </ul>
          )}
          {list && list.total > list.entries.length && <p className="meta faint">{t(`İlk ${list.entries.length} / ${list.total} kayıt; aramayla daraltın.`, `First ${list.entries.length} of ${list.total} entries; narrow it down with search.`)}</p>}
          <SettingsRow key={`${st.idle_minutes}-${st.clipboard_seconds}`} st={st} r={r} />
        </>
      )}
      {r.note && !r.error && <span className="meta" role="status">{r.note}</span>}
      {r.error && <span className="meta error-text" role="alert">{r.error}</span>}
    </section>
  );
}
