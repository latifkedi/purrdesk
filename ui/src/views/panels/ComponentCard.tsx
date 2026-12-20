// "Sistem Bileşenleri" (Rutinler sayfasının altında; v3 öncesi #/paneller, U7): yan süreçler (ör. Asistan). Durum, port, Başlat/Durdur/Yeniden başlat.
// "Acil Durdur (Bileşenler)" yalnız bileşen süreçlerini öldürür; terminallere ve ajanlara dokunmaz.
// Ana ekranda yalnız çökme rozeti görünür (ComponentCrashBadge).
import { OctagonX } from "lucide-react";
import { useState } from "react";
import { client } from "../../app/connection";
import { Button, Dot, Icon } from "../../components/ui";
import {
  COMPONENT_STATUS, canStartComponent, canStopComponent, componentDetail, crashedComponents, hasLiveComponent,
} from "../../lib/components";
import { useStore } from "../../lib/store";
import { useNow } from "../../lib/useNow";
import { t } from "../../lib/dil";

type Cmd = "component.start" | "component.stop" | "component.restart";

export function ComponentCard() {
  const components = useStore((s) => s.components);
  const now = useNow();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message || t("İşlem başarısız", "Action failed"));
    } finally {
      setBusy(false);
    }
  };
  const act = (cmd: Cmd, name: string) => void run(() => client.request(cmd, { name }));

  return (
    <section className="group" aria-label={t("Sistem bileşenleri", "System components")}>
      <div className="group-head">
        <h2 className="section-title">{t("Sistem Bileşenleri", "System components")}</h2>
        {hasLiveComponent(components) && (
          <button type="button" className="btn" data-variant="danger" disabled={busy}
            title={t("Yalnız bileşen süreçlerini öldürür; terminallere dokunmaz", "Only stops component processes; terminals are not touched")}
            onClick={() => void run(() => client.request("component.emergency_stop", {}))}>
            <Icon as={OctagonX} /> Acil Durdur (Bileşenler)
          </button>
        )}
      </div>
      {components.length === 0 ? (
        <p className="meta faint">Tanımlı bileşen yok (masa.local.toml içinde [components.&lt;ad&gt;]).</p>
      ) : (
        <ul className="comp-list" aria-label={t("Bileşen listesi", "Component list")}>
          {components.map((c) => {
            const l = COMPONENT_STATUS[c.status];
            const name = c.label || c.name;
            const detail = componentDetail(c, now);
            return (
              <li key={c.name} className="comp-item" data-status={c.status}>
                <span className="comp-info">
                  <span className="row">
                    <Dot tone={l.tone} pulse={l.pulse} shape={l.shape} />
                    <span className="comp-label">{name}</span>
                    <span className="meta">{l.text}</span>
                  </span>
                  {detail && <span className="meta faint">{detail}</span>}
                  {c.last_error && c.status !== "running" && <span className="meta comp-error">{c.last_error}</span>}
                </span>
                <span className="comp-actions">
                  {canStartComponent(c) && (
                    <Button disabled={busy} aria-label={`${name} başlat`} onClick={() => act("component.start", c.name)}>{t("Başlat", "Start")}</Button>
                  )}
                  {canStopComponent(c) && (
                    <Button variant="ghost" disabled={busy} aria-label={`${name} durdur`} onClick={() => act("component.stop", c.name)}>Durdur</Button>
                  )}
                  {c.enabled && (
                    <Button variant="ghost" disabled={busy} aria-label={`${name} yeniden başlat`} onClick={() => act("component.restart", c.name)}>{t("Yeniden başlat", "Restart")}</Button>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {error && <p className="meta comp-error" role="alert">{error}</p>}
    </section>
  );
}

/** Ana ekran: yalnız bir bileşen çökmüşse görünür; Paneller sayfasına götürür. Çökme yoksa hiçbir şey çizmez. */
export function ComponentCrashBadge() {
  const components = useStore((s) => s.components);
  const go = useStore((s) => s.go);
  const bad = crashedComponents(components);
  if (bad.length === 0) return null;
  const names = bad.map((c) => c.label || c.name).join(", ");
  return (
    <button type="button" className="comp-badge" onClick={() => go("routines")}
      aria-label={`Bileşen sorunu: ${names}. Paneller sayfasını aç`}>
      <Dot tone="red" shape="square" />
      <span>Bileşen çöktü: {names}</span>
    </button>
  );
}
