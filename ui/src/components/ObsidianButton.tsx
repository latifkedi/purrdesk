// "Obsidian'da aç" düğmesi (proje sayfası ve yan panel). Vault adı = vault klasör adı; kabuk `obsidian://` adresini
// kendisi üretir. Obsidian kurulu değilse düğmenin altında anlaşılır mesaj + indirme sayfası bağlantısı çıkar.
import { BookOpen } from "lucide-react";
import { useState } from "react";
import { openExternalUrl, openObsidian } from "../lib/daemon";
import { OBSIDIAN_DOWNLOAD_URL, obsidianErrorText, vaultFolderName } from "../lib/obsidian";
import { useStore } from "../lib/store";
import { Icon } from "./ui";

interface Props {
  /** Vault içi not adı (yoksa vault kökü açılır). */
  note?: string | null;
  label?: string;
  /** Yan panel için: ikon + etiket `side-btn` biçiminde. */
  variant?: "side" | "button";
}

export function ObsidianButton({ note, label = "Obsidian'da aç", variant = "button" }: Props) {
  const vaultRoot = useStore((s) => s.vaultRoot);
  const [problem, setProblem] = useState<{ text: string; missing: boolean } | null>(null);
  const vault = vaultFolderName(vaultRoot);
  const disabled = !vault;
  const title = disabled ? "Vault klasörü tanımlı değil" : note ? `${note} notunu Obsidian'da aç` : "Vault'u Obsidian'da aç";
  const onClick = async () => {
    setProblem(null);
    const err = await openObsidian(vault, note);
    if (!err) return;
    const p = obsidianErrorText(err);
    // Yan panelde (dar modda etiket/yer yok) iletiyi üst çubuktaki bildirim gösterir; indirme adresi iletide yazar.
    if (variant === "side") useStore.getState().set({ notice: p.missing ? `${p.text} (${OBSIDIAN_DOWNLOAD_URL})` : p.text });
    else setProblem(p);
  };
  return (
    <>
      {variant === "side" ? (
        <button type="button" className="side-btn" title={title} aria-label={label} disabled={disabled} onClick={() => void onClick()}>
          <Icon as={BookOpen} /><span className="side-label">{label}</span>
        </button>
      ) : (
        <button type="button" className="btn" title={title} disabled={disabled} onClick={() => void onClick()}>
          <Icon as={BookOpen} size={14} />{label}
        </button>
      )}
      {problem && (
        <span className="obsidian-problem meta" role="alert">
          <span className="error-text">{problem.text}</span>
          {problem.missing && (
            <button type="button" className="btn" data-variant="ghost" onClick={() => void openExternalUrl(OBSIDIAN_DOWNLOAD_URL)}>
              İndirme sayfası
            </button>
          )}
        </span>
      )}
    </>
  );
}
