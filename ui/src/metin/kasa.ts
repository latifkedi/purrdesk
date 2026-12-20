// saha(c): kasa girdi korumasının red nedenleri (TR + EN). Kabuk (kasa.rs) iletiyi `[kasa-girdi:<neden>]` etiketiyle
// başlatır; arayüz etiketi okuyup sade metni seçer. Güvenlik kuralı değişmez, yalnız ileti açıklanır.
import { readLangPref, resolveLang } from "../lib/dil";
export type KasaGirdiNeden = "kanca" | "enjekte" | "rdp" | "yok";
type Lang = "tr" | "en";

const TR: Record<KasaGirdiNeden, (kod: string) => string> = {
  kanca: (kod) =>
    `Kasa girdi koruması kurulamadı${kod ? ` (Windows hata kodu ${kod})` : ""}. Windows, Purrdesk'in fare/klavye denetimine izin vermedi; çoğunlukla antivirüs ya da kurumsal güvenlik yazılımı (EDR) engeller. Güvenlik için hassas kasa işlemleri kapalı: güvenlik yazılımında Purrdesk'e izin ver, sonra Purrdesk'i yeniden başlat.`,
  enjekte: () =>
    "Son tıklama ya da tuş otomatik (enjekte) girdi olarak geldi: ekran klavyesi, makro, uzaktan kumanda aracı ya da bir ajan olabilir. Güvenlik için kabul edilmez; işlemi fiziksel fare ya da klavyeyle yeniden yap.",
  rdp: () =>
    "Uzak masaüstü (RDP) oturumu algılandı ve gerçek fare/klavye girdisi görülmedi. Uzak bağlantıdan gelen girdi gerçek sayılmayabilir; kasa işlemini bilgisayarın başında yap.",
  yok: () => "Bu işlem için fare ya da klavyeyle onay gerekli (otomatik girdi kabul edilmez).",
};

const EN: Record<KasaGirdiNeden, (kod: string) => string> = {
  kanca: (kod) =>
    `The password safe's input guard could not start${kod ? ` (Windows error ${kod})` : ""}. Windows blocked Purrdesk's mouse/keyboard check; this is usually antivirus or corporate security software (EDR). For safety, sensitive password safe actions are off: allow Purrdesk in your security software, then restart Purrdesk.`,
  enjekte: () =>
    "The last click or key press arrived as automated (injected) input: an on-screen keyboard, a macro, a remote control tool or an agent. It is not accepted for safety; repeat the action with your physical mouse or keyboard.",
  rdp: () =>
    "A Remote Desktop (RDP) session was detected and no real mouse/keyboard input was seen. Input over a remote connection may not count as real; do password safe actions at the computer itself.",
  yok: () => "This action needs confirmation with your mouse or keyboard (automated input is not accepted).",
};

const ETIKET = /^\[kasa-girdi:(kanca|enjekte|rdp|yok)\]/;

/** Ayarlar > Görünüm > Dil seçildiyse o; seçilmediyse eski kural: Windows dili Türkçe ise TR, değilse EN. */
export function kasaLang(): Lang {
  const pref = readLangPref();
  if (pref) return resolveLang(pref);
  const nav = typeof navigator === "undefined" ? "" : navigator.language || "";
  return nav.toLowerCase().startsWith("tr") ? "tr" : "en";
}

/** Etiketli kabuk iletisini sade metne çevirir; etiket yoksa null. */
export function kasaGirdiText(raw: string, lang: Lang = kasaLang()): string | null {
  const m = ETIKET.exec(raw.trim());
  if (!m) return null;
  const kod = /0x[0-9A-F]{8}/i.exec(raw)?.[0] ?? "";
  return (lang === "en" ? EN : TR)[m[1] as KasaGirdiNeden](kod);
}
