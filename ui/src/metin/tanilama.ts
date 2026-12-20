// 0.5.0 Ayarlar > Tanılama metinleri (TR + EN). Arayüzün tek dil ayarı yok: Windows dili Türkçe ise TR, değilse EN.
import { readLangPref, resolveLang } from "../lib/dil";

export interface TanilamaCopy {
  readonly baslik: string;
  readonly aciklama: string;
  readonly ozetBaslik: string;
  readonly acilis: string;
  readonly bellek: string;
  readonly cpu: string;
  readonly dbBoyutu: string;
  readonly gunlukBoyutu: string;
  readonly toplamOlay: string;
  readonly hata: string;
  readonly uyari: string;
  readonly bagliIstek: string;
  readonly calismaSuresi: string;
  readonly olaylarBaslik: string;
  readonly seviye: string;
  readonly tumSeviyeler: string;
  readonly kategori: string;
  readonly kategoriYer: string;
  readonly aramaEtiketi: string;
  readonly aramaYeri: string;
  readonly yalnizHatalar: string;
  readonly yalnizYavas: string;
  readonly uygula: string;
  readonly yenile: string;
  readonly canli: string;
  readonly sutunZaman: string;
  readonly sutunSeviye: string;
  readonly sutunKaynak: string;
  readonly sutunSure: string;
  readonly sutunSonuc: string;
  readonly sutunMesaj: string;
  readonly detayAc: string;
  readonly detayKapat: string;
  readonly yavasBaslik: string;
  readonly komutAdi: string;
  readonly adet: string;
  readonly p95: string;
  readonly maks: string;
  readonly hataSayisi: string;
  readonly komutYok: string;
  readonly yavasYok: string;
  readonly paketBaslik: string;
  readonly paketAciklama: string;
  readonly disaAktar: string;
  readonly disaAktariliyor: string;
  readonly disaAktarildi: (yol: string, bayt: string) => string;
  readonly temizle: string;
  readonly temizleOnay: string;
  readonly temizleEvet: string;
  readonly temizleVazgec: string;
  readonly temizlendi: (n: number) => string;
  readonly gunlukKlasoruAc: string;
  readonly gunlukKlasoruAciklamasi: string;
  readonly yukleniyor: string;
  readonly hataYukleme: string;
  readonly hataIslem: string;
  readonly bos: string;
  readonly onceki: string;
  readonly sonraki: string;
  readonly sayfa: (baslangic: number, toplam: number) => string;
  readonly evet: string;
  readonly hayir: string;
  readonly kaynakKabuk: string;
  readonly kaynakOlaylar: string;
  readonly seviyeEtiketleri: {
    readonly ERROR: string;
    readonly WARNING: string;
    readonly INFO: string;
    readonly DEBUG: string;
  };
}

export const TR_TANILAMA: TanilamaCopy = {
  baslik: "Tanılama",
  aciklama: "Daemon olayları, komut süreleri ve hata kayıtları. Günlükler sır süzgecinden geçer; şifre, token ve sayfa metni tutulmaz.",
  ozetBaslik: "Özet",
  acilis: "Daemon açılışı",
  bellek: "Bellek",
  cpu: "CPU",
  dbBoyutu: "Veritabanı",
  gunlukBoyutu: "Günlükler",
  toplamOlay: "Toplam olay",
  hata: "Hata",
  uyari: "Uyarı",
  bagliIstek: "Bağlı istemci",
  calismaSuresi: "Çalışma süresi",
  olaylarBaslik: "Olaylar",
  seviye: "Seviye",
  tumSeviyeler: "Tümü",
  kategori: "Kategori",
  kategoriYer: "ör. command, auth, report",
  aramaEtiketi: "Olaylarda ara",
  aramaYeri: "Mesaj, komut ya da hata sınıfı",
  yalnizHatalar: "Yalnız hatalar",
  yalnizYavas: "Yalnız yavaş işlemler",
  uygula: "Filtrele",
  yenile: "Yenile",
  canli: "Canlı",
  sutunZaman: "Zaman",
  sutunSeviye: "Seviye",
  sutunKaynak: "Kategori / ad",
  sutunSure: "Süre",
  sutunSonuc: "Sonuç",
  sutunMesaj: "Mesaj",
  detayAc: "Ayrıntıyı aç",
  detayKapat: "Ayrıntıyı kapat",
  yavasBaslik: "Yavaş işlemler (komut başına)",
  komutAdi: "Komut",
  adet: "Adet",
  p95: "p95",
  maks: "En yavaş",
  hataSayisi: "Hata",
  komutYok: "Henüz komut ölçümü yok.",
  yavasYok: "Eşik üstü yavaş işlem yok.",
  paketBaslik: "Tanılama paketi",
  paketAciklama: "Özet, son olaylar, dosya boyutları ve ortam bilgisini JSON olarak data/raporlar altına yazar. Sırlar ve kişisel yollar ayıklanır.",
  disaAktar: "Tanılama paketini dışa aktar",
  disaAktariliyor: "Dışa aktarılıyor…",
  disaAktarildi: (yol, bayt) => `Paket yazıldı: ${yol} (${bayt})`,
  temizle: "Temizle",
  temizleOnay: "Tüm tanılama olayları silinsin mi?",
  temizleEvet: "Evet, temizle",
  temizleVazgec: "Vazgeç",
  temizlendi: (n) => `${n} olay silindi.`,
  gunlukKlasoruAc: "Günlük klasörünü aç",
  gunlukKlasoruAciklamasi: "Daemon ve kabuk günlüklerini Gezginde aç.",
  yukleniyor: "Tanılama verileri yükleniyor…",
  hataYukleme: "Tanılama verileri yüklenemedi.",
  hataIslem: "İşlem tamamlanamadı.",
  bos: "Bu süzgeçle eşleşen olay yok.",
  onceki: "Önceki",
  sonraki: "Sonraki",
  sayfa: (baslangic, toplam) => `${baslangic} / ${toplam}`,
  evet: "Evet",
  hayir: "Hayır",
  kaynakKabuk: "Kabuk günlüğü",
  kaynakOlaylar: "Olaylar",
  seviyeEtiketleri: { ERROR: "Hata", WARNING: "Uyarı", INFO: "Bilgi", DEBUG: "Hata ayıklama" },
};

export const EN_TANILAMA: TanilamaCopy = {
  baslik: "Diagnostics",
  aciklama: "Daemon events, command timings and error records. Logs pass a secret filter; passwords, tokens and page text are never stored.",
  ozetBaslik: "Summary",
  acilis: "Daemon startup",
  bellek: "Memory",
  cpu: "CPU",
  dbBoyutu: "Database",
  gunlukBoyutu: "Logs",
  toplamOlay: "Total events",
  hata: "Errors",
  uyari: "Warnings",
  bagliIstek: "Connected clients",
  calismaSuresi: "Uptime",
  olaylarBaslik: "Events",
  seviye: "Level",
  tumSeviyeler: "All",
  kategori: "Category",
  kategoriYer: "e.g. command, auth, report",
  aramaEtiketi: "Search events",
  aramaYeri: "Message, command or error class",
  yalnizHatalar: "Errors only",
  yalnizYavas: "Slow operations only",
  uygula: "Filter",
  yenile: "Refresh",
  canli: "Live",
  sutunZaman: "Time",
  sutunSeviye: "Level",
  sutunKaynak: "Category / name",
  sutunSure: "Duration",
  sutunSonuc: "Result",
  sutunMesaj: "Message",
  detayAc: "Show details",
  detayKapat: "Hide details",
  yavasBaslik: "Slow operations (per command)",
  komutAdi: "Command",
  adet: "Count",
  p95: "p95",
  maks: "Max",
  hataSayisi: "Errors",
  komutYok: "No command measurements yet.",
  yavasYok: "No operations above the slow threshold.",
  paketBaslik: "Diagnostic bundle",
  paketAciklama: "Writes a JSON bundle with summary, recent events, file sizes and environment to data/raporlar. Secrets and personal paths are stripped.",
  disaAktar: "Export diagnostic bundle",
  disaAktariliyor: "Exporting…",
  disaAktarildi: (yol, bayt) => `Bundle written: ${yol} (${bayt})`,
  temizle: "Clear",
  temizleOnay: "Delete all diagnostic events?",
  temizleEvet: "Yes, clear",
  temizleVazgec: "Cancel",
  temizlendi: (n) => `${n} events deleted.`,
  gunlukKlasoruAc: "Open logs folder",
  gunlukKlasoruAciklamasi: "Open daemon and shell logs in Explorer.",
  yukleniyor: "Loading diagnostics…",
  hataYukleme: "Could not load diagnostics.",
  hataIslem: "Operation failed.",
  bos: "No events match this filter.",
  onceki: "Previous",
  sonraki: "Next",
  sayfa: (baslangic, toplam) => `${baslangic} / ${toplam}`,
  evet: "Yes",
  hayir: "No",
  kaynakKabuk: "Shell log",
  kaynakOlaylar: "Events",
  seviyeEtiketleri: { ERROR: "Error", WARNING: "Warning", INFO: "Info", DEBUG: "Debug" },
};

/** Windows/arayüz dili Türkçe ise TR, değilse EN (kasa.ts ile aynı kural). */
export function tanilamaLang(): "tr" | "en" {
  const pref = readLangPref();
  if (pref) return resolveLang(pref);
  const nav = typeof navigator === "undefined" ? "" : navigator.language || "";
  if (!nav) return "tr";
  return nav.toLowerCase().startsWith("tr") ? "tr" : "en";
}

export function tanilamaCopy(lang: "tr" | "en" = tanilamaLang()): TanilamaCopy {
  return lang === "tr" ? TR_TANILAMA : EN_TANILAMA;
}
