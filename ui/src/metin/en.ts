// v0.4 P3: English UI strings for the Onboarding (Tanışma) Wizard.
import { TR_METIN as TR } from "./tr";

export interface TanismaCopy {
  readonly baslik: string;
  readonly altBaslik: string;
  readonly dilEtiket: string;
  readonly kipEtiket: string;
  readonly kipHizli: (n: number) => string;
  readonly kipTam: (n: number) => string;
  readonly gizlilikBaslik: string;
  readonly gizlilikAciklama: string;
  readonly e4Rozet: string;
  readonly e4Aciklama: string;
  readonly e3Aciklama: string;
  readonly hizliRozet: string;
  readonly ilerleme: (simdiki: number, toplam: number) => string;
  readonly cevapSayisi: (n: number, toplam: number) => string;
  readonly atlananSayisi: (n: number) => string;
  readonly kategoriEtiket: string;
  readonly yanitYer: string;
  readonly ekNotYer: string;
  readonly cokluIpucu: string;
  readonly tekliIpucu: string;
  readonly baytSayac: (n: number, maks: number) => string;
  readonly baytUyari: string;
  readonly geri: string;
  readonly atla: string;
  readonly ileri: string;
  readonly araVer: string;
  readonly ozeteGec: string;
  readonly tamaGec: (n: number) => string;
  readonly sorularaDon: string;
  readonly ozetBaslik: string;
  readonly ozetAciklama: (profilYol: string, ozelYol: string) => string;
  readonly ozetBosBilgi: string;
  readonly ozetVaultYok: string;
  readonly ozetE3Sayi: (n: number) => string;
  readonly ozetE4Sayi: (n: number) => string;
  readonly onizlemeBaslik: string;
  readonly onizlemeKopyala: string;
  readonly onizlemeKopyalandi: string;
  readonly bitir: string;
  readonly bitirYerel: string;
  readonly kaydediliyor: string;
  readonly taslakKaydedildi: string;
  readonly tamamBaslik: string;
  readonly kapat: string;
  readonly yenidenDuzenle: string;
  readonly veriRehberiAc: string;
  readonly yukleniyor: string;
  readonly hataYukleme: string;
  /** saha(e): yükleme hatasında yeniden dene düğmesi. */
  readonly tekrarDene: string;
  /** saha(a): tamamlanmış ama bu vault'a henüz yazılmamış cevaplar. */
  readonly aktarilmadi: string;
  /** Denetim: DPAPI çalışmadı; hassas (E4) cevaplar şifrelenemedi (yenisi yazılmadı, eskiler korundu). */
  readonly e4Uyari: string;
  /** saha(b): E3/E4 gizlilik düzeylerinin tek satır sade tanımı. */
  readonly terimE3E4: string;
  readonly hataKayit: string;
  readonly hataBitir: string;
  readonly ayarlarBaslik: string;
  readonly ayarlarAciklama: string;
  readonly ayarlarDugme: string;
  readonly ayarlarBolumBaslik: string;
  readonly ayarlarBolumAciklama: string;
  readonly ayarlarSurdur: string;
  readonly ayarlarBastan: string;
  readonly ayarlarGozdenGecir: string;
  readonly ayarlarDuzenle: string;
  readonly simdiDegil: string;
  readonly vaultYonlendirBaslik: string;
  readonly vaultYonlendirAciklama: string;
  readonly vaultYonlendirDugme: string;
  readonly uyariBaslik: string;
  readonly uyariAciklama: string;
  readonly uyariMaddeler: readonly string[];
  readonly uyariDon: string;
  readonly uyariKapat: string;
  readonly devamKartBaslik: string;
  readonly devamKartAciklama: string;
  readonly devamKartDugme: string;
  readonly davetKartBaslik: string;
  readonly davetKartAciklama: string;
  readonly davetKartBaslat: string;
  readonly davetKartVeri: string;
  readonly durum: {
    readonly baslamadi: string;
    readonly devam_ediyor: string;
    readonly tamamlandi: string;
    readonly reddedildi: string;
  };
}

export const EN: { readonly tanisma: TanismaCopy } = {
  tanisma: {
    baslik: "Onboarding Wizard",
    altBaslik: "Optional local questions so agents understand how you work. Skip any question or pause and resume anytime.",
    dilEtiket: "Wizard language",
    kipEtiket: "Question scope",
    kipHizli: (n: number) => `Quick Start (${n} questions)`,
    kipTam: (n: number) => `Full Onboarding (${n} questions)`,
    gizlilikBaslik: "100% local and protected",
    gizlilikAciklama: "Your answers stay strictly in your local vault folder. The summary profile defaults to E3 (allow_external_ai: false), and optional Category 8 sensitive answers go only to ozel/tanisma-cevaplari.md (E4).",
    e4Rozet: "Optional · E4 Private",
    e3Aciklama: "This answer is written to your profile note (E3); it is not sent to external AI.",
    e4Aciklama: "Written only to your local ozel/tanisma-cevaplari.md (E4) file — never copied to the summary profile or external AI.",
    hizliRozet: "Quick Start",
    ilerleme: (simdiki: number, toplam: number) => `Question ${simdiki} / ${toplam}`,
    cevapSayisi: (n: number, toplam: number) => `${n} / ${toplam} answered`,
    atlananSayisi: (n: number) => `${n} skipped`,
    kategoriEtiket: "Categories",
    yanitYer: "Write your answer here (optional)…",
    ekNotYer: "Add an optional custom note…",
    cokluIpucu: "You can pick multiple options.",
    tekliIpucu: "Pick an option or write your own answer below.",
    baytSayac: (n: number, maks: number) => `${n} / ${maks} bytes`,
    baytUyari: "Up to 4 KiB (4096 UTF-8 bytes) per question; extra text is safely truncated.",
    geri: "Back",
    atla: "Skip",
    ileri: "Next",
    araVer: "Pause & save",
    ozeteGec: "Review & save",
    tamaGec: (n: number) => `Explore all ${n} questions`,
    sorularaDon: "Back to questions",
    ozetBaslik: "Review before saving",
    ozetAciklama: (profilYol: string, ozelYol: string) =>
      `When you confirm, the summary profile is atomically saved to ${profilYol} (E3, allow_external_ai: false), and full/sensitive answers go to ${ozelYol} (E4).`,
    ozetBosBilgi: "You can finish with zero answers too — a clean starter profile template is written and you can fill it in anytime from Settings.",
    ozetVaultYok: "No vault folder is selected yet. Your answers are saved locally as a draft and will transfer once a vault is configured.",
    ozetE3Sayi: (n: number) => `Summary profile (E3): ${n} answered`,
    ozetE4Sayi: (n: number) => `Private file (E4): ${n} sensitive answered`,
    onizlemeBaslik: "Profile preview",
    onizlemeKopyala: "Copy preview",
    onizlemeKopyalandi: "Preview copied to clipboard.",
    bitir: "Save to Vault & Finish",
    bitirYerel: "Save Locally & Finish",
    kaydediliyor: "Saving…",
    taslakKaydedildi: "Draft saved locally.",
    tamamBaslik: "Onboarding complete",
    kapat: "Close",
    yenidenDuzenle: "Edit answers",
    veriRehberiAc: "Open Data Sources Guide",
    yukleniyor: "Loading onboarding questions…",
    hataYukleme: "Could not load onboarding questions.",
    tekrarDene: "Try again",
    aktarilmadi: "Your answers are not in this vault yet. Go to the summary and press Finish to write them (only the profile note and ozel/tanisma-cevaplari.md).",
    e4Uyari: "Windows encryption (DPAPI) is not working, so your most private (E4) answers could not be encrypted. New E4 answers are not saved to disk; older ones are kept unencrypted in the draft as before.",
    terimE3E4: "Privacy levels: E3 = personal note, stays on this computer and is never sent to outside AI services. E4 = most private, kept only in the ozel/ folder; agents do not read it by default.",
    hataKayit: "Could not save draft.",
    hataBitir: "Could not save answers.",
    ayarlarBaslik: "Onboarding Wizard",
    ayarlarAciklama: "Helps agents learn your preferences in a local profile note (E3/E4). Pause and resume anytime.",
    ayarlarDugme: "Open Onboarding Wizard",
    ayarlarBolumBaslik: "Onboarding & Data Import",
    ayarlarBolumAciklama: "If you skipped onboarding on first launch or want to update it later, you can reopen the Onboarding Wizard and 13-source Data Guide here anytime.",
    ayarlarSurdur: "Resume where you left off",
    ayarlarBastan: "Start over",
    ayarlarGozdenGecir: "Review answers",
    ayarlarDuzenle: "Edit questions",
    simdiDegil: "Not now",
    vaultYonlendirBaslik: "Vault folder not configured yet",
    vaultYonlendirAciklama: "Your answers stay saved as a local draft for now; to write your profile note (00-ozet/About me.md) directly into a vault, you can configure your vault folder first.",
    vaultYonlendirDugme: "Go to vault setup",
    uyariBaslik: "Continue without onboarding?",
    uyariAciklama: "The Onboarding Wizard is completely optional. If you close it now, agents won't know your working style, priorities, or local preferences automatically and will give more general responses. Your choice is saved and won't be asked again on startup.",
    uyariMaddeler: [
      "Your local profile note (00-ozet/About me.md) remains a clean starter template.",
      "Any answers you already entered stay saved locally as a draft.",
      "You can reopen the Onboarding Wizard and Data Sources Guide anytime from Settings → General.",
    ],
    uyariDon: "Return to Wizard",
    uyariKapat: "Continue (Close)",
    devamKartBaslik: "Onboarding Wizard in progress",
    devamKartAciklama: "Resume from where you left off or import your data sources locally. Always available under Settings → General.",
    devamKartDugme: "Resume onboarding",
    davetKartBaslik: "New: Onboarding Wizard & Data Sources Guide",
    davetKartAciklama: "Optional 50-question local onboarding and a 13-source local data import guide are now available. Completely optional — reopen anytime from Settings → General.",
    davetKartBaslat: "Start onboarding",
    davetKartVeri: "Open Data Guide",
    durum: {
      baslamadi: "Not started",
      devam_ediyor: "In progress (resumable)",
      tamamlandi: "Completed",
      reddedildi: "Skipped for now (reopen anytime)",
    },
  },
};

export interface IcerialCopy {
  readonly baslik: string;
  readonly altBaslik: string;
  readonly dilEtiket: string;
  readonly filtreEtiket: string;
  readonly filtreTumu: (n: number) => string;
  readonly filtreAyristirici: (n: number) => string;
  readonly filtreRehber: (n: number) => string;
  readonly aramaYer: string;
  readonly gizlilikBaslik: string;
  readonly gizlilikAciklama: string;
  readonly ayristiriciRozet: string;
  readonly rehberRozet: string;
  readonly e3Rozet: string;
  readonly e4Rozet: string;
  readonly sureEtiket: string;
  readonly bicimEtiket: string;
  readonly enDegerliEtiket: string;
  readonly yapiEtiket: string;
  readonly zorlukEtiket: string;
  readonly zorluk: { readonly kolay: string; readonly orta: string; readonly zor: string };
  readonly resmiBaglanti: string;
  readonly adimlarBaslik: string;
  readonly yerelIslemBaslik: string;
  readonly dosyaYoluEtiket: string;
  readonly dosyaYoluYer: string;
  readonly hamVeriKlasorEtiket: string;
  readonly gondericiEtiket: string;
  readonly gondericiSecilmedi: string;
  readonly sohbetEtiket: string;
  readonly mesajDahilEt: string;
  readonly vaultaYaz: string;
  readonly taninanOnay: string;
  readonly onizle: string;
  readonly onizleniyor: string;
  readonly kaydet: string;
  readonly kaydediliyor: string;
  readonly onizlemeBaslik: string;
  readonly onizlemeMeta: (dosya: string, boyut: string, hedef: string) => string;
  readonly yinelenenUyari: string;
  readonly tamamBaslik: string;
  readonly hamYolEtiket: string;
  readonly vaultYolEtiket: string;
  readonly yeniIslem: string;
  readonly kapat: string;
  readonly yukleniyor: string;
  readonly hataYukleme: string;
  readonly hataOnizleme: string;
  readonly hataKayit: string;
  readonly ayarlarBaslik: string;
  readonly ayarlarAciklama: string;
  readonly ayarlarDugme: string;
}

export const EN_ICERIAL: IcerialCopy = {
  baslik: "Data Sources Guide & Local Importer",
  altBaslik: "Step-by-step local export guide for 13 sources and 5 local parsers. No network calls or cloud OAuth.",
  dilEtiket: "Guide language",
  filtreEtiket: "Source filter",
  filtreTumu: (n: number) => `All (${n})`,
  filtreAyristirici: (n: number) => `Local parser (${n})`,
  filtreRehber: (n: number) => `Guide only (${n})`,
  aramaYer: "Search sources (YouTube, WhatsApp, LinkedIn…)",
  gizlilikBaslik: "100% local — raw files never enter the vault",
  gizlilikAciklama: "Raw exports stay in your external raw-data folder with a SHA-256 manifest. Only your approved Markdown summary (E3 / chats E4, allow_external_ai: false) is written to the vault.",
  ayristiriciRozet: "Local parser",
  rehberRozet: "Guide + Raw archive (v0.5)",
  e3Rozet: "E3 · 03-kaynaklar/",
  e4Rozet: "E4 · ozel/ only",
  sureEtiket: "Expected duration",
  bicimEtiket: "Formats",
  enDegerliEtiket: "Most valuable data",
  yapiEtiket: "File structure",
  zorlukEtiket: "Difficulty",
  zorluk: { kolay: "Easy", orta: "Medium", zor: "Hard" },
  resmiBaglanti: "Official export URL",
  adimlarBaslik: "Step-by-step export",
  yerelIslemBaslik: "Local preview & import",
  dosyaYoluEtiket: "Full local path of exported file",
  dosyaYoluYer: "D:\\Downloads\\bookmarks.html or export.zip",
  hamVeriKlasorEtiket: "Raw data folder (outside vault)",
  gondericiEtiket: "Your own sender name (exclude third-party messages)",
  gondericiSecilmedi: "Not selected (aggregate stats only)",
  sohbetEtiket: "Chat to summarize",
  mesajDahilEt: "Include selected excerpts (E4 · ozel/ — off by default, stats only)",
  vaultaYaz: "Write approved summary note to local vault",
  taninanOnay: "I explicitly confirm writing a new summary note into my existing recognized vault",
  onizle: "Local preview (0 writes)",
  onizleniyor: "Parsing…",
  kaydet: "Confirm & save",
  kaydediliyor: "Saving…",
  onizlemeBaslik: "Vault summary note preview",
  onizlemeMeta: (dosya: string, boyut: string, hedef: string) => `${dosya} (${boyut}) → ${hedef}`,
  yinelenenUyari: "Already imported with identical options (idempotent).",
  tamamBaslik: "Import complete",
  hamYolEtiket: "Raw archive (outside vault)",
  vaultYolEtiket: "Vault summary note",
  yeniIslem: "Choose another file",
  kapat: "Close",
  yukleniyor: "Loading data sources guide…",
  hataYukleme: "Could not load data sources guide.",
  hataOnizleme: "Could not generate local preview.",
  hataKayit: "Could not complete import.",
  ayarlarBaslik: "Data Sources & Local Importer",
  ayarlarAciklama: "Step-by-step export guide for 13 sources and 5 local parsers (Bookmarks, YouTube, LinkedIn, Telegram, WhatsApp).",
  ayarlarDugme: "Open Data Guide",
};

export function tanismaCopy(lang: "tr" | "en"): TanismaCopy {
  return lang === "en" ? EN.tanisma : TR.tanisma;
}

export function icerialCopy(lang: "tr" | "en"): IcerialCopy {
  return lang === "en" ? EN_ICERIAL : TR.icerial;
}
