// Ayarlar > Kurulum ve salt-okunur kök/profil özeti.
import { useStore } from "../../lib/store";
import { t } from "../../lib/dil";
import { profileLabel } from "../../metin/profil";

const KNOWN_PROFILES = [
  { id: "claude", label: "Claude Code", note: t("Ajan oturumu", "Agent session") },
  { id: "agy", label: "Antigravity", note: t("Ajan oturumu", "Agent session") },
  { id: "codex", label: "Codex", note: t("Ajan oturumu", "Agent session") },
  { id: "opencode", label: "OpenCode", note: t("Ajan oturumu (terminalde)", "Agent session (in terminal)") },
  { id: "pwsh", label: "PowerShell", note: t("Kabuk", "Shell") },
] as const;

export function SystemSection() {
  const vaultRoot = useStore((s) => s.vaultRoot);
  const codeRoot = useStore((s) => s.codeRoot);
  const profiles = useStore((s) => s.profiles);

  return (
    <>
      <section className="box" aria-label={t("Kurulum", "Setup")}>
        <h2 className="section-label">{t("Kurulum", "Setup")}</h2>
        <div className="setting-row">
          <div className="setting-copy">
            <span className="launch-name">{t("Claude Code ve Antigravity", "Claude Code and Antigravity")}</span>
            <span className="meta">{t("Kurulu mu bak, eksikleri onayınla kur ya da güncelle.", "Check what is installed; install or update missing parts with your approval.")}</span>
          </div>
          <button type="button" className="btn" onClick={() => useStore.getState().set({ setupOpen: true })}>{t("Kurulumu aç", "Open setup")}</button>
        </div>
      </section>

      <section className="box" aria-label={t("Kökler ve profiller", "Roots and profiles")}>
        <h2 className="section-label">{t("Kökler ve profiller", "Roots and profiles")}</h2>
        <p className="meta faint">
          {t("Kök yollar ve profil listesi daemon yapılandırmasından okunur; burada yalnız salt-okunur özet gösterilir.", "Root paths and the profile list come from the daemon configuration; this is a read-only summary.")}
        </p>
        <dl className="kv">
          <div className="kv-pair">
            <dt>{t("Vault kökü", "Vault root")}</dt>
            <dd className="mono">{vaultRoot || t("Tanımlı değil", "Not set")}</dd>
          </div>
          <div className="kv-pair">
            <dt>{t("Kod kökü", "Code root")}</dt>
            <dd className="mono">{codeRoot || t("Tanımlı değil", "Not set")}</dd>
          </div>
          {(profiles.length > 0
            ? profiles.map((p) => ({ name: p.name, label: profileLabel(p), note: t("Profil", "Profile") }))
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
