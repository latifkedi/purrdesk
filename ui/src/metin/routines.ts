// 0.6.0 / #12: Rutinler (zamanlanmış otomasyonlar) TR/EN arayüz metinleri.
import { uiLang } from "../lib/dil";

export interface RoutinesCopy {
  readonly baslik: string;
  readonly altBaslik: string;
  readonly yeni: string;
  readonly duzenle: string;
  readonly kaydet: string;
  readonly vazgec: string;
  readonly sil: string;
  readonly silOnay: string;
  readonly ad: string;
  readonly adYer: string;
  readonly aciklama: string;
  readonly aciklamaYer: string;
  readonly zamanlama: string;
  readonly aralik: string;
  readonly cron: string;
  readonly tek: string;
  readonly saatte: string;
  readonly saatEtiket: string;
  readonly gunEtiket: string;
  readonly gunler: readonly string[];
  readonly herGun: string;
  readonly haftaIci: string;
  readonly haftaSonu: string;
  readonly aralikDeger: string;
  readonly aralikBirim: string;
  readonly birimler: { readonly 1: string; readonly 60: string; readonly 3600: string; readonly 86400: string };
  readonly bosOlamaz: (alan: string) => string;
  readonly gecSaat: string;
  readonly cronIfade: string;
  readonly cronIpucu: string;
  readonly tekZaman: string;
  readonly tur: string;
  readonly komut: string;
  readonly ajan: string;
  readonly komutAdi: string;
  readonly komutYer: string;
  readonly argumanlar: string;
  readonly argumanIpucu: string;
  readonly profil: string;
  readonly hesap: string;
  readonly hesapVarsayilan: string;
  readonly hesapSilinmis: string;
  readonly salt: string;
  readonly duzenler: string;
  readonly ajanNotDuzenler: string;
  readonly ajanNot: string;
  readonly ajanYok: string;
  readonly ajanKlasor: string;
  readonly istem: string;
  readonly istemYer: string;
  readonly calismaDizini: string;
  readonly calismaDiziniIpucu: string;
  readonly zamanAsimi: string;
  readonly enFazlaHata: string;
  readonly etkin: string;
  readonly pasif: string;
  readonly ac: string;
  readonly kapa: string;
  readonly simdiCalistir: string;
  readonly durdur: string;
  readonly durdurIpucu: string;
  readonly hataDurdur: string;
  readonly calisiyor: string;
  readonly gecmis: string;
  readonly gecmisYok: string;
  readonly gecmisKapat: string;
  readonly cikti: string;
  readonly yanit: string;
  readonly surdur: string;
  readonly surdurIpucu: string;
  readonly surdurErken: string;
  readonly hataSurdur: string;
  readonly kopyala: string;
  readonly kopyalandi: string;
  readonly kopyalanamadi: string;
  readonly hata: string;
  readonly sonCalisma: string;
  readonly hicCalismadi: string;
  readonly sonraki: string;
  readonly planliDegil: string;
  readonly killSwitch: string;
  readonly killSwitchAcik: string;
  readonly killSwitchKapali: string;
  readonly killSwitchAciklama: string;
  readonly killSwitchDurdur: string;
  readonly killSwitchKapat: string;
  readonly bosBaslik: string;
  readonly bosIpucu: string;
  readonly yukleniyor: string;
  readonly hataYukle: string;
  readonly hataKaydet: string;
  readonly gecBos: string;
  readonly gecAralik: string;
  readonly gecZaman: string;
  readonly gecGecmis: string;
  readonly gecZamanAsimi: string;
  readonly gecHata: string;
  readonly hataCalistir: string;
  readonly hataSil: string;
  readonly hataBilinmeyen: string;
  readonly saniye: (n: number) => string;
  readonly dakika: (n: number) => string;
  readonly saat: (n: number) => string;
  readonly gun: (n: number) => string;
  readonly durumlar: {
    readonly running: string;
    readonly ok: string;
    readonly error: string;
    readonly timeout: string;
    readonly cancelled: string;
    readonly overlap: string;
  };
  readonly tetikleme: { readonly schedule: string; readonly manual: string };
  readonly sureMs: (ms: number) => string;
  readonly cikisKodu: (code: number) => string;
  readonly dil: string;
}

export const ROUTINES_TR: RoutinesCopy = {
  baslik: "Rutinler",
  altBaslik: "Belirli saatte, düzenli aralıkla ya da bir kez çalışan ajan ve komut rutinleri. Tepsiden \"Çık\" desen de arka planda çalışmayı sürdürür. \"Çık ve terminalleri kapat\" dersen ya da bilgisayar kapalıysa durur; saati geçen rutin Purrdesk açılınca bir kez çalışır.",
  yeni: "Yeni rutin",
  duzenle: "Düzenle",
  kaydet: "Kaydet",
  vazgec: "Vazgeç",
  sil: "Sil",
  silOnay: "Bu rutin ve geçmişi silinsin mi?",
  ad: "Ad",
  adYer: "Örn. Günlük rapor",
  aciklama: "Açıklama",
  aciklamaYer: "Kısa açıklama (isteğe bağlı)",
  zamanlama: "Zamanlama",
  aralik: "Aralık",
  cron: "Cron (gelişmiş)",
  tek: "Tek seferlik",
  saatte: "Belirli saatte",
  saatEtiket: "Saat (yerel)",
  gunEtiket: "Günler",
  gunler: ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"],
  herGun: "Her gün",
  haftaIci: "Hafta içi",
  haftaSonu: "Hafta sonu",
  aralikDeger: "Ne sıklıkla",
  aralikBirim: "Birim",
  birimler: { 1: "saniyede bir", 60: "dakikada bir", 3600: "saatte bir", 86400: "günde bir" },
  bosOlamaz: (alan) => `${alan} boş olamaz`,
  gecSaat: "Saati ve en az bir günü seç",
  cronIfade: "Cron ifadesi (5 alan)",
  cronIpucu: "Örn. 0 9 * * 1-5 — hafta içi 09:00",
  tekZaman: "Çalışma zamanı (yerel saat)",
  tur: "Tür",
  komut: "Komut",
  ajan: "Ajan",
  komutAdi: "Komut",
  komutYer: "Tam yol ya da PATH'teki ad (kabuk kullanılmaz)",
  argumanlar: "Argümanlar (her satıra bir tane)",
  argumanIpucu: "Her satır ayrı bir argüman olarak geçilir",
  profil: "Profil",
  hesap: "Hesap",
  hesapVarsayilan: "Varsayılan hesap",
  hesapSilinmis: "Silinmiş hesap (başka birini seç)",
  salt: "dosya değiştirmez",
  duzenler: "dosyaları sormadan düzenler",
  ajanNotDuzenler: "Claude arkada, pencere açmadan çalışır ve seçtiğin klasördeki dosyaları sana sormadan değiştirir, taşır ya da silebilir. Başka komutlar gibi izin isteyen işleri yapmaz; yanıtı geçmişte görünür.",
  ajanNot: "Claude arkada, pencere açmadan çalışır. Senden izin isteyeceği işleri (dosya değiştirmek gibi) yapmaz; yanıtı geçmişte görünür.",
  ajanYok: "Rutinde kullanılabilecek ajan bulunamadı: Claude Code kurulu olmalı.",
  ajanKlasor: "Ajanın çalışacağı klasörü seç",
  istem: "İstem",
  istemYer: "Ajana ilk mesaj olarak verilecek istem",
  calismaDizini: "Çalışma dizini",
  calismaDiziniIpucu: "Boşsa kurulum kökü; ozel/ ve .depolar/ reddedilir",
  zamanAsimi: "Zaman aşımı (sn)",
  enFazlaHata: "En fazla ardışık hata",
  etkin: "Etkin",
  pasif: "Pasif",
  ac: "Aç",
  kapa: "Kapat",
  simdiCalistir: "Şimdi Çalıştır",
  durdur: "Durdur",
  durdurIpucu: "Süren çalışmayı keser; zamanlama sürer",
  hataDurdur: "Rutin durdurulamadı",
  calisiyor: "Çalışıyor",
  gecmis: "Geçmiş",
  gecmisYok: "Henüz çalışma geçmişi yok.",
  gecmisKapat: "Geçmişi kapat",
  cikti: "Çıktı özeti",
  yanit: "Yanıt",
  surdur: "Terminalde sürdür",
  surdurIpucu: "Bu konuşmayı aynı hesapla yeni bir terminalde sürdürür",
  surdurErken: "Bu oturum henüz geçmişe eklenmedi; bir dakika sonra yeniden dene.",
  hataSurdur: "Oturum sürdürülemedi",
  kopyala: "Kopyala",
  kopyalandi: "Kopyalandı",
  kopyalanamadi: "Kopyalanamadı",
  hata: "Hata",
  sonCalisma: "Son çalışma",
  hicCalismadi: "Henüz çalışmadı",
  sonraki: "Sonraki",
  planliDegil: "planlı değil",
  killSwitch: "Acil durdurma",
  killSwitchAcik: "Acil durdurma açık: hiçbir rutin çalışmaz.",
  killSwitchKapali: "Acil durdurma kapalı",
  killSwitchAciklama: "Açıkken çalışan rutinler hemen durdurulur ve yenileri başlatılmaz.",
  killSwitchDurdur: "Hepsini durdur",
  killSwitchKapat: "Acil durdurmayı kapat",
  bosBaslik: "Henüz rutin yok",
  bosIpucu: "Yeni rutin oluşturarak tekrarlayan komut veya ajan işlerini zamanla.",
  yukleniyor: "Rutinler yükleniyor",
  hataYukle: "Rutinler okunamadı",
  hataKaydet: "Rutin kaydedilemedi",
  gecBos: "Ad boş olamaz",
  gecAralik: "Aralık 1 ile 31.536.000 saniye arasında bir tam sayı olmalı",
  gecZaman: "Tek seferlik rutin için çalışma zamanını seç",
  gecGecmis: "Çalışma zamanı geçmişte kalmış, ileri bir saat seç",
  gecZamanAsimi: "Zaman aşımı 1 ile 86.400 saniye arasında olmalı",
  gecHata: "En fazla hata 1 ile 20 arasında olmalı",
  hataCalistir: "Rutin çalıştırılamadı",
  hataSil: "Rutin silinemedi",
  hataBilinmeyen: "Bilinmeyen hata",
  saniye: (n) => `${n} sn`,
  dakika: (n) => `${n} dk`,
  saat: (n) => `${n} sa`,
  gun: (n) => `${n} gün`,
  durumlar: {
    running: "Çalışıyor",
    ok: "Başarılı",
    error: "Hata",
    timeout: "Zaman aşımı",
    cancelled: "Durduruldu",
    overlap: "Çakışma engellendi",
  },
  tetikleme: { schedule: "Zamanlanmış", manual: "Elle" },
  sureMs: (ms) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toLocaleString("tr-TR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} sn`),
  cikisKodu: (code) => `Çıkış kodu ${code}`,
  dil: "tr",
};

export const ROUTINES_EN: RoutinesCopy = {
  baslik: "Routines",
  altBaslik: "Agent and command routines that run at a set time, on an interval, or once. They keep running in the background after you choose \"Quit\" in the tray. They stop with \"Quit and close terminals\" or while the computer is off; one that was missed runs once when you open Purrdesk.",
  yeni: "New routine",
  duzenle: "Edit",
  kaydet: "Save",
  vazgec: "Cancel",
  sil: "Delete",
  silOnay: "Delete this routine and its history?",
  ad: "Name",
  adYer: "e.g. Daily report",
  aciklama: "Description",
  aciklamaYer: "Short description (optional)",
  zamanlama: "Schedule",
  aralik: "Interval",
  cron: "Cron (advanced)",
  tek: "One-shot",
  saatte: "At a set time",
  saatEtiket: "Time (local)",
  gunEtiket: "Days",
  gunler: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
  herGun: "Every day",
  haftaIci: "Weekdays",
  haftaSonu: "Weekends",
  aralikDeger: "Every",
  aralikBirim: "Unit",
  birimler: { 1: "seconds", 60: "minutes", 3600: "hours", 86400: "days" },
  bosOlamaz: (alan) => `${alan} can't be empty`,
  gecSaat: "Pick a time and at least one day",
  cronIfade: "Cron expression (5 fields)",
  cronIpucu: "e.g. 0 9 * * 1-5 — weekdays at 09:00",
  tekZaman: "Run at (local time)",
  tur: "Type",
  komut: "Command",
  ajan: "Agent",
  komutAdi: "Command",
  komutYer: "Full path or name on PATH (no shell)",
  argumanlar: "Arguments (one per line)",
  argumanIpucu: "Each line is passed as a separate argument",
  profil: "Profile",
  hesap: "Account",
  hesapVarsayilan: "Default account",
  hesapSilinmis: "Deleted account (choose another)",
  salt: "doesn't change files",
  duzenler: "edits files without asking",
  ajanNotDuzenler: "Claude runs in the background, without a window, and can change, move or delete files in the chosen folder without asking you. It skips anything else that needs permission, such as other commands; its answer appears in the history.",
  ajanNot: "Claude runs in the background, without a window. It skips anything it would have to ask you about, such as changing files; its answer appears in the history.",
  ajanYok: "No agent can run in a routine: Claude Code must be installed.",
  ajanKlasor: "Choose the folder the agent will work in",
  istem: "Prompt",
  istemYer: "Prompt given to the agent as the first message",
  calismaDizini: "Working directory",
  calismaDiziniIpucu: "Install root when empty; ozel/ and .depolar/ are rejected",
  zamanAsimi: "Timeout (seconds)",
  enFazlaHata: "Max consecutive failures",
  etkin: "Enabled",
  pasif: "Disabled",
  ac: "Enable",
  kapa: "Disable",
  simdiCalistir: "Run Now",
  durdur: "Stop",
  durdurIpucu: "Stops the current run; the schedule stays on",
  hataDurdur: "Couldn't stop the routine",
  calisiyor: "Running",
  gecmis: "History",
  gecmisYok: "No run history yet.",
  gecmisKapat: "Hide history",
  cikti: "Output summary",
  yanit: "Answer",
  surdur: "Resume in terminal",
  surdurIpucu: "Resumes this conversation in a new terminal with the same account",
  surdurErken: "This session is not in the history yet; try again in a minute.",
  hataSurdur: "Could not resume the session",
  kopyala: "Copy",
  kopyalandi: "Copied",
  kopyalanamadi: "Copy failed",
  hata: "Error",
  sonCalisma: "Last run",
  hicCalismadi: "Never run",
  sonraki: "Next",
  planliDegil: "not scheduled",
  killSwitch: "Emergency stop",
  killSwitchAcik: "Emergency stop is on: no routine will run.",
  killSwitchKapali: "Emergency stop is off",
  killSwitchAciklama: "When on, running routines are stopped immediately and new runs are blocked.",
  killSwitchDurdur: "Stop all",
  killSwitchKapat: "Turn off emergency stop",
  bosBaslik: "No routines yet",
  bosIpucu: "Create a new routine to schedule repeating commands or agent work.",
  yukleniyor: "Loading routines",
  hataYukle: "Could not load routines",
  hataKaydet: "Could not save routine",
  gecBos: "Name can't be empty",
  gecAralik: "Interval must be a whole number from 1 to 31,536,000 seconds",
  gecZaman: "Pick a run time for a one-time routine",
  gecGecmis: "The run time is in the past, pick a later time",
  gecZamanAsimi: "Timeout must be from 1 to 86,400 seconds",
  gecHata: "Max failures must be from 1 to 20",
  hataCalistir: "Could not run routine",
  hataSil: "Could not delete routine",
  hataBilinmeyen: "Unknown error",
  saniye: (n) => `${n} sec`,
  dakika: (n) => `${n} min`,
  saat: (n) => `${n} hr`,
  gun: (n) => `${n} day${n === 1 ? "" : "s"}`,
  durumlar: {
    running: "Running",
    ok: "Succeeded",
    error: "Error",
    timeout: "Timed out",
    cancelled: "Stopped",
    overlap: "Overlap blocked",
  },
  tetikleme: { schedule: "Scheduled", manual: "Manual" },
  sureMs: (ms) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toLocaleString("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} sec`),
  cikisKodu: (code) => `Exit code ${code}`,
  dil: "en",
};

export function routinesCopy(lang?: string): RoutinesCopy {
  const l = lang ?? uiLang();
  return l.toLowerCase().startsWith("en") ? ROUTINES_EN : ROUTINES_TR;
}

// kısa takma adlar
export const RUTIN_TR = ROUTINES_TR;
export const RUTIN_EN = ROUTINES_EN;
