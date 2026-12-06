// Ayarlar > Otomatik hesap geçişi (P26): limit dolunca sıradaki hesaba geçiş, eşik ve hesap başı tavan.
import { useState } from "react";
import { setAccountSwitch } from "../../app/actions";
import { Input, Segmented } from "../../components/ui";
import { useStore } from "../../lib/store";

export function SwitchSection() {
  const accounts = useStore((s) => s.accounts);
  const current = useStore((s) => s.accountSwitch);
  const [auto, setAuto] = useState(current?.auto ?? false);
  const [threshold, setThreshold] = useState(String(current?.threshold_pct ?? 95));
  const [caps, setCaps] = useState<Record<string, string>>(
    () => Object.fromEntries(Object.entries(current?.caps ?? {}).map(([k, v]) => [k, String(v)])));
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");
  const legal = (v: string) => /^\d{1,3}$/.test(v) && Number(v) >= 1 && Number(v) <= 100;
  const capsOk = Object.values(caps).every((v) => v === "" || legal(v));
  const ok = legal(threshold) && capsOk;

  const save = async () => {
    setError("");
    setMsg("");
    setBusy(true);
    try {
      const clean = Object.fromEntries(Object.entries(caps).filter(([, v]) => v !== "").map(([k, v]) => [k, Number(v)]));
      await setAccountSwitch({ auto, threshold_pct: Number(threshold), caps: clean });
      setMsg("Kaydedildi");
    } catch (e) {
      setError((e as Error).message || "Geçiş ayarı kaydedilemedi");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="box" aria-label="Otomatik hesap geçişi">
      <h2 className="section-label">Otomatik hesap geçişi</h2>
      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">Limit dolunca sıradaki hesaba otomatik geç</span>
          <span className="meta">
            Açıkken: eşiği aşan hesapla başlatma sıradaki uygun hesaba gider; çalışan terminalde limit iletisi görülünce
            onay beklemeden yeni hesapta sürdürülür (konuşma taşınır, olmazsa devir mesajıyla). Dolu, girişsiz ya da
            aynı zincirde denenmiş hesaba geçilmez; uygun hesap yoksa yalnız bildirim.
          </span>
        </div>
        <Segmented label="Otomatik geçiş" value={auto ? "acik" : "kapali"}
          options={[{ id: "acik", label: "Açık" }, { id: "kapali", label: "Kapalı" }]} onChange={(v) => setAuto(v === "acik")} />
      </div>
      <div className="setting-row">
        <div className="setting-copy">
          <span className="launch-name">Eşik (%)</span>
          <span className="meta">5 saatlik ya da haftalık kullanımdan büyüğü bu değere ulaşınca hesap dolu sayılır.</span>
        </div>
        <Input aria-label="Geçiş eşiği yüzde" inputMode="numeric" className="input input-narrow" value={threshold}
          onChange={(e) => setThreshold(e.target.value.trim())} aria-invalid={!legal(threshold)} />
      </div>
      <div className="setting-copy">
        <span className="launch-name">Hesap başı tavan (%)</span>
        <span className="meta">Bir hesabı eşikten önce bırakmak için (ör. arkadaşının hesabında %50). Boş = eşik.</span>
      </div>
      <ul className="cap-list">
        {accounts.map((a) => (
          <li key={a.id} className="row">
            <span className="cap-name">{a.label}{a.email ? <span className="meta faint"> · {a.email}</span> : null}</span>
            <Input aria-label={`${a.label} tavanı yüzde`} inputMode="numeric" className="input input-narrow" placeholder="eşik"
              value={caps[a.id] ?? ""} aria-invalid={caps[a.id] ? !legal(caps[a.id]) : undefined}
              onChange={(e) => setCaps({ ...caps, [a.id]: e.target.value.trim() })} />
          </li>
        ))}
      </ul>
      <div className="row">
        <button type="button" className="btn" data-variant="primary" disabled={busy || !ok} onClick={() => void save()}>
          {busy ? "Kaydediliyor…" : "Kaydet"}
        </button>
        {!ok && <span className="meta error-text">Yüzdeler 1-100 arası tam sayı olmalı.</span>}
        {msg && <span className="meta" role="status">{msg}</span>}
        {error && <span className="meta error-text" role="alert">{error}</span>}
      </div>
    </section>
  );
}
