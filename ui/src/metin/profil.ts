// Başlatma profillerinin adı: daemon TR ad verir (wiring.py `_PROFILE_LABELS`); EN karşılıkları burada.
import { uiLang, type Lang } from "../lib/dil";
import type { ProfileSummary } from "../lib/protocol.gen";

const EN: Record<string, string> = {
  "Claude (devam)": "Claude (continue)",
  "Claude (başka hesapta sürdür)": "Claude (resume on another account)",
  "Claude (ilk mesaj)": "Claude (first message)",
  "Claude (dosya düzenler)": "Claude (edits files)",
  "Claude (plan, sürdür)": "Claude (plan, resume)",
  "Codex (giriş)": "Codex (sign-in)",
  "Codex (sürdür)": "Codex (resume)",
  "OpenCode (ilk mesaj)": "OpenCode (first message)",
  "OpenCode (giriş)": "OpenCode (sign-in)",
};

/** Bilinmeyen (kullanıcının tanımladığı) profil kendi adıyla görünür. */
export function profileLabel(p: Pick<ProfileSummary, "name" | "label">, lang: Lang = uiLang()): string {
  const label = p.label || p.name;
  return lang === "en" ? EN[label] ?? label : label;
}
