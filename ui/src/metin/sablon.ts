// 0.5.0 rol/izin şablonları: rol rozeti, rol ipucu ve eksik profil uyarısı (TR + EN). Mevcut kasa/tarayıcı
// deseni: arayüzün tek dil ayarı yok; Windows dili Türkçe ise TR, değilse EN.
import type { LaunchTemplate, ProfileSummary } from "../lib/protocol.gen";
import { kasaLang } from "./kasa";
import { profileLabel } from "./profil";

export type SablonRol = NonNullable<LaunchTemplate["role"]>;
type Lang = "tr" | "en";

export const SABLON_ROLLER: readonly SablonRol[] = ["plan", "uygula", "incele"];

const ROL_TR: Record<SablonRol, string> = { plan: "Plan", uygula: "Uygula", incele: "İncele" };
const ROL_EN: Record<SablonRol, string> = { plan: "Plan", uygula: "Apply", incele: "Review" };

const ROL_IPUCU_TR: Record<SablonRol, string> = {
  plan: "Salt-okunur plan modu: dosyaları değiştirmez",
  uygula: "Değişiklik yapar (onaylı plan)",
  incele: "Plan modunda inceler",
};
const ROL_IPUCU_EN: Record<SablonRol, string> = {
  plan: "Read-only plan mode: makes no file changes",
  uygula: "Makes changes (approved plan)",
  incele: "Reviews in plan mode",
};

export function sablonRolEtiket(role: SablonRol, lang: Lang = kasaLang()): string {
  return (lang === "en" ? ROL_EN : ROL_TR)[role];
}

export function sablonRolIpucu(role: SablonRol, lang: Lang = kasaLang()): string {
  return (lang === "en" ? ROL_IPUCU_EN : ROL_IPUCU_TR)[role];
}

export function sablonRolYok(lang: Lang = kasaLang()): string {
  return lang === "en" ? "No role" : "Rol yok";
}

export function sablonPlanProfiliYok(lang: Lang = kasaLang()): string {
  return lang === "en"
    ? "This role requires a plan-mode profile (none available)"
    : "Bu rol plan modlu bir profil gerektirir (uygun profil yok)";
}

export function sablonPaletHint(lang: Lang = kasaLang()): string {
  return lang === "en" ? "template" : "şablon";
}

export function sablonSefKlasoru(lang: Lang = kasaLang()): string {
  return lang === "en" ? "Chief folder" : "Şef klasörü";
}

export function sablonGirisGerekli(label: string, lang: Lang = kasaLang()): string {
  return lang === "en" ? `${label}: not signed in` : `${label}: giriş yapılmamış`;
}

/** plan/incele rolleri yalnız plan modlu profillerle eşleşir; uygula/rolsüz tüm profilleri kullanır. */
export function sablonRolPlanGerektirir(role?: SablonRol | "" | null): boolean {
  return role === "plan" || role === "incele";
}

export function sablonUygunProfiller<T extends Pick<ProfileSummary, "plan_mode">>(
  role: SablonRol | "" | null | undefined,
  profiles: readonly T[],
): T[] {
  return sablonRolPlanGerektirir(role) ? profiles.filter((p) => p.plan_mode === true) : [...profiles];
}

/** Şablonun profili bu daemon'da yoksa, komutu PATH'te değilse ya da plan/incele rolüne rağmen plan modu
 * değilse kısa engel ipucu; değilse null. */
export function sablonProfilEngeli(
  profile: string,
  profiles: readonly ProfileSummary[],
  lang: Lang = kasaLang(),
  role?: SablonRol | null,
): string | null {
  if (profiles.length === 0) return null; // profil özeti henüz gelmedi / eski daemon: engelleme uydurma
  const p = profiles.find((x) => x.name === profile);
  if (!p) {
    return lang === "en"
      ? `Profile "${profile}" is not defined in this version`
      : `"${profile}" profili bu sürümde tanımlı değil`;
  }
  if (p.available === false) {
    const name = profileLabel(p, lang);
    return lang === "en"
      ? `${name} command not found (PATH)`
      : `${name} komutu bulunamadı (PATH)`;
  }
  if (sablonRolPlanGerektirir(role) && p.plan_mode !== true) {
    return lang === "en"
      ? "This role requires a plan-mode profile"
      : "Bu rol plan modlu bir profil gerektirir";
  }
  return null;
}

/** Yerleşik şablonun seçili dildeki adı; kullanıcı şablonlarında kendi metni olduğu gibi kalır. */
export function sablonEtiket(tpl: Pick<LaunchTemplate, "label" | "label_en">, lang: Lang = kasaLang()): string {
  return lang === "en" && tpl.label_en ? tpl.label_en : tpl.label;
}

/** Yerleşik şablonun seçili dildeki istemi; kullanıcı şablonlarında kendi metni olduğu gibi kalır. */
export function sablonIstem(tpl: Pick<LaunchTemplate, "prompt" | "prompt_en">, lang: Lang = kasaLang()): string {
  return lang === "en" && tpl.prompt_en ? tpl.prompt_en : (tpl.prompt ?? "");
}

/** Ekran okuyucu ve başlık için şablonun tam etiketi: "[Plan] Projeyi planla… — ipucu". */
export function sablonBaslik(tpl: LaunchTemplate, blocked: string | null, lang: Lang = kasaLang()): string {
  const role = tpl.role ? `[${sablonRolEtiket(tpl.role, lang)}] ` : "";
  const label = sablonEtiket(tpl, lang);
  const hint = blocked ?? (sablonIstem(tpl, lang) || "");
  return hint ? `${role}${label} — ${hint}` : `${role}${label}`;
}
