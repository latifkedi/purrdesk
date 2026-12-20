// Bağlantı yok / sürüm uyuşmazlığı ekranları: boş pencere asla kalmaz (plan §4.2 madde 5).
import { useEffect, useState } from "react";
import { client } from "../app/connection";
import { insideTauri, openLogs } from "../lib/daemon";
import { PROTOCOL_VERSION } from "../lib/protocol.gen";
import { STARTUP_SLOW_MS } from "../lib/startup";
import { useStore } from "../lib/store";
import { Button, Dot } from "./ui";

export function ConnectingScreen({ starting = false }: { starting?: boolean }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!starting) return;
    const t = setTimeout(() => setSlow(true), STARTUP_SLOW_MS);
    return () => clearTimeout(t);
  }, [starting]);
  return (
    <div className="fullpage boot" role="status" aria-busy="true">
      <span className="boot-brand" aria-hidden="true">
        {Array.from("Purrdesk", (ch, i) => <span key={i} style={{ "--i": i } as React.CSSProperties}>{ch}</span>)}
      </span>
      <div className="boot-text">
        <p>{starting ? "Purrdesk başlatılıyor…" : "Bağlanıyor"}</p>
        {/* P25 §4: bağlantı beklerken tek ortam hareketi; ekran kalkınca (bağlanınca) döngü de biter */}
        <span className="boot-line" data-testid="boot-line" />
      </div>
      {starting && slow && <p className="meta">İlk açılışta hazırlık biraz sürebilir.</p>}
    </div>
  );
}

export function OfflineScreen() {
  const conn = useStore((s) => s.conn);
  const startError = useStore((s) => s.startError);
  const [logFailed, setLogFailed] = useState(false);
  const unauthorized = conn === "unauthorized";
  const failed = !unauthorized && startError;
  return (
    <div className="fullpage" role="alert">
      <Dot tone="red" />
      <h1 className="page-title">{unauthorized ? "Kimlik doğrulanamadı" : failed ? "Purrdesk başlatılamadı" : "Daemon çalışmıyor"}</h1>
      <p className="start-reason">
        {unauthorized
          ? "Daemon token'ı kabul etmedi. Purrdesk yeniden başlatılınca düzelir."
          : failed
            ? startError.reason
            : "Purrdesk'in arka plan servisine ulaşılamıyor. Otomatik olarak yeniden deniyorum."}
      </p>
      {failed && startError.tail.length > 0 && (
        <pre className="start-tail" aria-label="Hata çıktısının son satırları">{startError.tail.join("\n")}</pre>
      )}
      {failed && startError.logPath && <p className="meta start-log">Günlük: <span className="mono">{startError.logPath}</span></p>}
      <div className="row">
        <Button variant="primary" onClick={() => client.retryNow()}>Tekrar dene</Button>
        <Button disabled={!insideTauri()} onClick={async () => setLogFailed(!(await openLogs()))}>Günlüğü aç</Button>
      </div>
      {logFailed && <p className="meta">Günlük açılamadı.</p>}
    </div>
  );
}

export function MismatchScreen() {
  const detail = useStore((s) => s.connDetail);
  return (
    <div className="fullpage" role="alert">
      <Dot tone="red" />
      <h1 className="page-title">Sürüm uyuşmuyor</h1>
      <p>Arayüz protokol {PROTOCOL_VERSION} bekliyor. {detail && `Daemon: ${detail}.`} Purrdesk'i güncelleyip yeniden başlat.</p>
      <Button variant="primary" onClick={() => client.retryNow()}>Tekrar dene</Button>
    </div>
  );
}
