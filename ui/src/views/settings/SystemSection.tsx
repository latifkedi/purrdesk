// Ayarlar > Kurulum ve salt-okunur kök/profil özeti.
import { useStore } from "../../lib/store";

const KNOWN_PROFILES = [
  { id: "claude", label: "Claude Code", note: "Ajan oturumu" },
  { id: "agy", label: "Antigravity", note: "Ajan oturumu" },
  { id: "codex", label: "Codex", note: "Ajan oturumu" },
  { id: "pwsh", label: "PowerShell", note: "Kabuk" },
] as const;

export function SystemSection() {
  const vaultRoot = useStore((s) => s.vaultRoot);
  const codeRoot = useStore((s) => s.codeRoot);
  const profiles = useStore((s) => s.profiles);

  return (
    <>
      <section className="box" aria-label="Kurulum">
        <h2 className="section-label">Kurulum</h2>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">Claude Code ve Antigravity</span>
            <span className="meta">Kurulu mu bak, eksikleri onayınla kur ya da güncelle.</span>
          </div>
          <button type="button" className="btn" onClick={() => useStore.getState().set({ setupOpen: true })}>Kurulumu aç</button>
        </div>
      </section>

      <section className="box" aria-label="Kökler ve profiller">
        <h2 className="section-label">Kökler ve profiller</h2>
        <p className="meta faint">
          Kök yollar ve profil listesi daemon yapılandırmasından okunur; burada yalnız salt-okunur özet gösterilir.
        </p>
        <dl className="kv">
          <div className="kv-pair">
            <dt>Vault kökü</dt>
            <dd className="mono">{vaultRoot || "Tanımlı değil"}</dd>
          </div>
          <div className="kv-pair">
            <dt>Kod kökü</dt>
            <dd className="mono">{codeRoot || "Tanımlı değil"}</dd>
          </div>
          {(profiles.length > 0
            ? profiles.map((p) => ({ name: p.name, label: p.label, note: "Profil" }))
            : KNOWN_PROFILES.map((p) => ({ name: p.id, label: p.label, note: p.note }))
          ).map((p) => (
            <div key={p.name} className="kv-pair">
              <dt className="mono">{p.name}</dt>
              <dd>{p.label} <span className="meta faint">· {p.note}</span></dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  );
}
