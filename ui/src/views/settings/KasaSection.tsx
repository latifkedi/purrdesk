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
import { EmptyState, Input, restoreDialogFocus } from "../../components/ui";
import type { KasaEntry, KasaEntryList, KasaStatus } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { TR } from "../../metin/tr";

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
    return { valid: false, error: "Ana parola en az 8 karakter olmalı." };
  }
  if (pw2.length > 0 && pw !== pw2) {
    return { valid: false, error: "Parolalar aynı değil." };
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
    void r.run(() => kasaSetup(pw, 15), "Kasa kurulamadı").then((ok) => { if (ok) { setPw(""); setPw2(""); } });
  };
  return (
    <form className="setting-row kasa-setup-form" aria-label="Kasa kur" onSubmit={submit}>
      <div className="setting-copy">
        <span className="launch-name">Kasa kur</span>
        <span className="meta">Ana parola en az 8 karakter. Unutulursa kasa açılamaz: kurtarma yok.</span>
      </div>
      <div className="kasa-setup-fields">
        <div className="kasa-field">
          <label className="meta kasa-field-label" htmlFor={pwId}>Ana parola</label>
          <Input id={pwId} type="password" placeholder="Ana parola" aria-label="Ana parola"
            aria-invalid={pw.length > 0 && pw.length < 8 ? true : undefined}
            aria-describedby={check.error ? errId : undefined}
            autoComplete="new-password" value={pw} disabled={r.busy}
            onChange={(e) => setPw(e.target.value)} />
        </div>
        <div className="kasa-field">
          <label className="meta kasa-field-label" htmlFor={pw2Id}>Ana parola (tekrar)</label>
          <Input id={pw2Id} type="password" placeholder="Ana parola (tekrar)" aria-label="Ana parola (tekrar)"
            aria-invalid={pw2.length > 0 && pw !== pw2 ? true : undefined}
            aria-describedby={check.error ? errId : undefined}
            autoComplete="new-password" value={pw2} disabled={r.busy}
            onChange={(e) => setPw2(e.target.value)} />
        </div>
        <button type="submit" className="btn" data-variant="primary" disabled={r.busy || !check.valid}>Kur</button>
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
    void r.run(() => kasaUnlock(value, remember), "Kasa açılamadı");
  };
  return (
    <>
    <form className="setting-row" aria-label="Kasayı aç" onSubmit={submit}>
      <div className="setting-copy">
        <span className="launch-name">Kasa kilitli</span>
        <span className="meta">{waitS > 0 ? `Çok fazla yanlış deneme: ${waitS} sn bekleyin.` : "Ana parolayla açın."}</span>
      </div>
      <div className="row">
        <Input type="password" placeholder="Ana parola" aria-label="Ana parola" autoComplete="current-password" value={pw} disabled={r.busy}
          onChange={(e) => setPw(e.target.value)} />
        <label className="meta row" title="Anahtar bu Windows kullanıcısına bağlı (DPAPI) saklanır; kasa dosyası yine taşınabilir kalır.">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Bu PC'de hatırla
        </label>
        <button type="submit" className="btn" data-variant="primary" disabled={r.busy || !pw}>Aç</button>
        {st.remembered && (
          <button type="button" className="btn" disabled={r.busy}
            onClick={() => void r.run(kasaUnlockRemembered, "Hatırlanan kilit açılamadı")}>Parolasız aç (bu PC)</button>
        )}
      </div>
    </form>
    {remember && (
      <p className="meta error-text" role="note">
        Uyarı: &quot;Bu PC&apos;de hatırla&quot; açıkken aynı Windows kullanıcısıyla çalışan programlar (terminaldeki ajanlar dahil)
        kasayı açabilir. Yalnız güvendiğiniz bilgisayarda açın.
      </p>
    )}
    </>
  );
}

function EntryRow({ e, onChanged, r }: { e: KasaEntry; onChanged: () => void; r: ReturnType<typeof useRunner> }) {
  const doCopy = async (field: "password" | "username") => {
    const res = await kasaCopy(e.id, field);
    r.setNote(`${field === "password" ? "Şifre" : "Kullanıcı adı"} panoya kopyalandı; ${res.clear_after_s} sn sonra silinir.`);
  };
  const copy = (field: "password" | "username") => void r.run(() => doCopy(field), "Kopyalanamadı");
  // İlk kullanım onayı kabuğun yerel onay penceresinde sorulur; onaylanınca hemen kopyalanır.
  const approveAndCopy = () => void r.run(async () => {
    await kasaApprove(e.site);
    onChanged();
    await doCopy("password");
  }, "Onaylanamadı");
  return (
    <li className="account-row" data-testid={`kasa-${e.id}`}>
      <div className="account-head">
        <span className="account-name">{e.name}</span>
        {e.approved && <span className="account-chip" title="Bu site için kopyalama onaylı">Onaylı</span>}
      </div>
      <div className="account-sub meta faint">
        {e.host && <span className="mono">{e.host}</span>}
        {e.username && <><span aria-hidden="true">·</span><span>{e.username}</span></>}
        {e.folder && <><span aria-hidden="true">·</span><span>{e.folder}</span></>}
      </div>
      <div className="row">
        <button type="button" className="btn" disabled={r.busy}
          title={e.approved ? undefined : "İlk kullanım: Purrdesk onay penceresi açılır"}
          onClick={() => (e.approved ? copy("password") : approveAndCopy())}>Şifreyi kopyala</button>
        {e.username && <button type="button" className="btn" data-variant="ghost" disabled={r.busy} onClick={() => copy("username")}>Kullanıcı adını kopyala</button>}
        {e.approved && (
          <button type="button" className="btn" data-variant="ghost" disabled={r.busy}
            onClick={() => void r.run(async () => { await kasaRevoke(e.site); onChanged(); }, "Onay kaldırılamadı")}>Onayı kaldır</button>
        )}
        <button type="button" className="btn" data-variant="ghost" disabled={r.busy}
          onClick={() => void r.run(async () => { await kasaDelete(e.id, e.name); onChanged(); }, "Silinemedi")}>Sil</button>
      </div>
    </li>
  );
}

function ImportRow({ st, r, onDone }: { st: KasaStatus; r: ReturnType<typeof useRunner>; onDone: () => void }) {
  const [path, setPath] = useState("");
  const [exportPw, setExportPw] = useState("");
  const [last, setLast] = useState("");
  const [deleteHint, setDeleteHint] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const p = cleanPath(path);
    const pw = exportPw;
    setExportPw("");
    void r.run(async () => {
      const res = await kasaImport(p, pw || undefined);
      setLast(p);
      setPath("");
      setDeleteHint(res.secure_delete_hint || TR.kasa.guvenliSilAciklama);
      r.setNote(`İçe aktarıldı: ${importSummary(res)}.`);
      onDone();
    }, "İçe aktarılamadı");
  };
  return (
    <>
      <form className="setting-row" aria-label={TR.kasa.iceAktarBaslik} onSubmit={submit}>
        <div className="setting-copy">
          <span className="launch-name">{TR.kasa.iceAktarBaslik}</span>
          <span className="meta">{TR.kasa.iceAktarAciklama}</span>
        </div>
        <div className="row">
          <Input aria-label={TR.kasa.iceAktarYolEtiket} placeholder={TR.kasa.iceAktarYolYer} value={path}
            disabled={r.busy} onChange={(e) => setPath(e.target.value)} />
          <Input type="password" aria-label={TR.kasa.iceAktarParolaEtiket} placeholder={TR.kasa.iceAktarParolaYer}
            autoComplete="off" value={exportPw} disabled={r.busy} onChange={(e) => setExportPw(e.target.value)} />
          <button type="submit" className="btn" disabled={r.busy || !cleanPath(path)}>{TR.kasa.iceAktarDugme}</button>
        </div>
      </form>
      {st.source_pending && last && (
        <div className="setting-row" role="group" aria-label={TR.kasa.guvenliSilBaslik}>
          <div className="setting-copy">
            <span className="launch-name">{TR.kasa.guvenliSilBaslik}</span>
            <span className="meta">{deleteHint || TR.kasa.guvenliSilAciklama}</span>
            <span className="meta mono">{last}</span>
          </div>
          <button type="button" className="btn" data-variant="danger" disabled={r.busy}
            onClick={() => void r.run(async () => {
              await kasaDeleteSource(last);
              setLast("");
              setDeleteHint("");
              r.setNote(TR.kasa.guvenliSilindi);
            }, "Dosya silinemedi")}>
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
      <form className="setting-row" aria-label="Kasa ayarları" onSubmit={(e) => {
        e.preventDefault();
        void r.run(() => kasaSettings(idleN, clipN), "Ayar kaydedilemedi").then((ok) => { if (ok) r.setNote("Kasa ayarları kaydedildi."); });
      }}>
        <div className="setting-copy">
          <span className="launch-name">Kilit ve pano</span>
          <span className="meta">Boşta kalınca kilitlenme (1-240 dk) ve panonun temizlenme süresi (5-120 sn).</span>
        </div>
        <div className="row">
          <Input aria-label="Boşta kilit (dakika)" inputMode="numeric" value={idle} onChange={(e) => setIdle(e.target.value)} />
          <Input aria-label="Pano temizleme (saniye)" inputMode="numeric" value={clip} onChange={(e) => setClip(e.target.value)} />
          <button type="submit" className="btn" disabled={r.busy || !valid}>Kaydet</button>
        </div>
      </form>
      <form className="setting-row" aria-label="Ana parolayı değiştir" onSubmit={(e) => {
        e.preventDefault();
        void r.run(() => kasaChangePassword(oldPw, newPw), "Parola değiştirilemedi").then((ok) => {
          setOldPw("");
          setNewPw("");
          if (ok) r.setNote("Ana parola değişti; bu PC'deki hatırlanan kilit silindi.");
        });
      }}>
        <div className="setting-copy">
          <span className="launch-name">Ana parolayı değiştir</span>
        </div>
        <div className="row">
          <Input type="password" placeholder="Mevcut parola" aria-label="Mevcut parola" autoComplete="current-password" value={oldPw} onChange={(e) => setOldPw(e.target.value)} />
          <Input type="password" placeholder="Yeni parola (en az 8 karakter)" aria-label="Yeni parola" autoComplete="new-password" value={newPw} onChange={(e) => setNewPw(e.target.value)} />
          <button type="submit" className="btn" disabled={r.busy || !oldPw || newPw.length < 8}>Değiştir</button>
        </div>
      </form>
      {st.remembered && (
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">Bu PC'de hatırlanıyor</span>
            <span className="meta">Kilitlendikten sonra parolasız açılabilir. Kapatmak için unut.</span>
          </div>
          <button type="button" className="btn" disabled={r.busy} onClick={() => void r.run(kasaForgetDevice, "Kaldırılamadı")}>Unut</button>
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

  const refresh = useCallback(() => {
    void kasaList(query).then(setList).catch(() => setList(null));
  }, [query]);

  useEffect(() => {
    if (unlocked) refresh();
  }, [unlocked, refresh, st?.entry_count]);

  // O4: kabuk liste belirtecini pencere görünür değilken vermez; pencere öne gelince yeniden dene
  useEffect(() => {
    if (!unlocked) return;
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [unlocked, refresh]);

  return (
    <section ref={sectionRef} className="box" aria-label="Kasa">
      <h2 className="section-label">Kasa</h2>
      <p className="meta faint">
        Şifreler bu bilgisayarda ana parolayla şifreli tek dosyada durur (Argon2id + AES-256-GCM); dosya başka PC'ye taşınabilir.
        Ajanlar şifreyi görmez, yalnız "bu site için kayıt var mı" bilgisini alır.
      </p>
      {!st ? (
        <EmptyState title="Kasa durumu okunamadı" hint="Daemon bağlantısını bekleyin." />
      ) : !st.exists ? (
        <KasaSetupForm r={r} />
      ) : !unlocked ? (
        <UnlockForm st={st} r={r} />
      ) : (
        <>
          <div className="setting-row">
            <div className="setting-copy">
              <span className="launch-name">Kasa açık · {st.entry_count ?? 0} kayıt</span>
              <span className="meta">{locksAtText(st.locks_at, now)}{st.recovered ? " · Ana dosya bozuktu, yedekten geri yüklendi." : ""}</span>
              {st.rollback && (
                <span className="meta error-text" role="alert">
                  Uyarı: kasa dosyası bu bilgisayarda bilinen son sürümden eski (geri alınmış ya da eski yedekten konmuş olabilir).
                  Silinen kayıtlar ve kaldırılan onaylar geri gelmiş olabilir; kontrol edin.
                </span>
              )}
            </div>
            <button type="button" className="btn" disabled={r.busy} onClick={() => void r.run(kasaLock, "Kilitlenemedi")}>Kilitle</button>
          </div>
          <ImportRow st={st} r={r} onDone={refresh} />
          <div className="setting-row">
            <Input aria-label="Kasada ara" placeholder="Site, ad ya da kullanıcı adı" value={query} maxLength={128}
              onChange={(e) => setQuery(e.target.value)} />
          </div>
          {list && list.entries.length === 0 ? (
            <EmptyState title={query ? "Eşleşen kayıt yok" : "Kasa boş"} hint={query ? undefined : "Bitwarden'dan içe aktararak başlayın."} />
          ) : (
            <ul className="account-list" aria-label="Kasa kayıtları">
              {list?.entries.map((e) => <EntryRow key={e.id} e={e} r={r} onChanged={refresh} />)}
            </ul>
          )}
          {list && list.total > list.entries.length && <p className="meta faint">İlk {list.entries.length} / {list.total} kayıt; aramayla daraltın.</p>}
          <SettingsRow key={`${st.idle_minutes}-${st.clipboard_seconds}`} st={st} r={r} />
        </>
      )}
      {r.note && !r.error && <span className="meta" role="status">{r.note}</span>}
      {r.error && <span className="meta error-text" role="alert">{r.error}</span>}
    </section>
  );
}
