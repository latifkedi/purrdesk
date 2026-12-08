// Kurulum sihirbazı "Neden?" açıklamaları (TR + EN). Tanıtım kartları ve boş ana ekran bu pakette ertelendi.
// Plan: vault `Masa - kurulum ve tanıtım planı.md` §1 ve §3. Dil, sihirbazın Dil adımındaki seçimden ya da Tanışma dilinden gelir.
export type KurulumLang = "tr" | "en";

export interface StepCopy {
  neden: string;
  /** Seçime bağlı "Ne olacak" satırı (yoksa gösterilmez). */
  olacak?: string;
  /** "Atlanırsa" (yoksa gösterilmez). */
  atlanirsa?: string;
}

export interface KurulumCopy {
  baslik: string;
  adimlar: Record<"dil" | "hitap" | "vault" | "kod" | "araclar" | "profil", string>;
  adimSatiri(n: number, toplam: number, ad: string): string;
  neden: string;
  adimlarAria: string;
  dil: StepCopy & { trAciklama: string; enAciklama: string; baslik: string };
  hitap: StepCopy & { baslik: string; yer: string; dosyaNotu(dosya: string): string };
  vault: StepCopy & { baslik: string; aciklama: string; altNot: string; denetle: string; denetleniyor: string; yolYaz: string; altKlasor(ad: string): string };
  kod: StepCopy & {
    baslik: string; aciklama: string; tasimayiz: string; ara: string; araniyor: string; yolYaz: string; listeAciklama: string;
    tumunuSec: string; hicbiri: string; sayac(bulunan: number, secili: number): string; vaultaYazilmaz: string; kartYazilir: string;
  };
  araclar: StepCopy & {
    baslik: string; yalnizTerminal: string; talimatBaslik: string; talimatAlt: string; yalitimBaslik: string; yalitimAlt: string; ayrinti: string;
    kurulu: string; eski: string; dogrulanamadi: string; yok: string; kur: string; elleKur: string; iptal: string; obsidianBaslik: string; obsidianKurulu: string; obsidianYok: string;
  };
  profil: StepCopy & { baslik: string; profiller: Record<"minimal" | "yazilim" | "web" | "oyun", { ad: string; aciklama: string }> };
  /** saha(a): vault seçilmeden tamamlanan Tanışma cevaplarının aktarımı. */
  tanisma: { aktarBaslik: string; aktarAlt: string; otomatik: string };
  ozet: { baslik: string; vault(yol: string, yeni: boolean): string; kod(yol: string | null, n: number): string; talimat: string; yalitim: string; skill(ad: string): string; garanti: string };
  eylem: { atla: string; geri: string; ileri: string; bitir: string; kaydediliyor: string; araGorunum: string; bitirNeden: string };
  hata: { baslik: string; tekrar: string; korundu: string };
  bitti: { baslik: string; govde: string; govdeOto: string; yeniden: string; yenidenOto: string; devam: string };
}

const TR: KurulumCopy = {
  baslik: "İlk kurulum",
  adimlar: { dil: "Dil", hitap: "Hitap", vault: "Vault yeri", kod: "Kod klasörü", araclar: "Ajan araçları", profil: "Skill profili" },
  adimSatiri: (n, t, ad) => `Adım ${n} / ${t} · ${ad}`,
  neden: "Neden soruyoruz?",
  adimlarAria: "Kurulum adımları",
  dil: {
    baslik: "Vault hangi dilde kurulsun?",
    neden: "Hazır notların (rehber, talimat, örnek proje) dili. Uygulama dilini ayrıca Ayarlar'dan seçersin.",
    olacak: "Türkçe seçersen hazır notlar Türkçe, İngilizce seçersen İngilizce yazılır. Vault kurulduktan sonra şablon dili değişmez.",
    atlanirsa: "Seçmezsen Türkçe kurulur.",
    trAciklama: "Hazır notlar Türkçe yazılır (profil: 00-ozet/Beni tanı.md).",
    enAciklama: "Starter notes are written in English (profile: 00-ozet/About me.md).",
  },
  hitap: {
    baslik: "Sana nasıl hitap edelim?",
    neden: "Ajanların seninle konuşurken adını bilmesi için. Tek kullanım yeri bu.",
    olacak: "Ad yalnız bilgisayarındaki vault'ta bir not dosyasına yazılır; internete gitmez, uygulamada saklanmaz.",
    atlanirsa: "Boş bırakırsan ajan sana \"sen\" der.",
    yer: "Örn. Deniz",
    dosyaNotu: (d) => `Yazılacağı dosya: ${d} (gizlilik düzeyi E3 = kişisel not: bu bilgisayarda kalır, dış yapay zekâ servislerine gönderilmez).`,
  },
  vault: {
    baslik: "Notların nerede dursun?",
    neden: "Vault, notlarının ve ajanların hafızasının durduğu klasördür. Ajanlar her işten sonra buraya kısa not bırakır; yeni bir ajan (başka araç olsa bile) buradan okuyup kaldığın yerden devam eder.",
    aciklama: "Düz dosyalardır; Obsidian ya da herhangi bir editörle açıp okuyabilirsin, hafıza uygulamada değil sende durur.",
    altNot: "Önerilen: boş bir klasör. Dolu bir klasör seçersen dosyalarına dokunmayız.",
    olacak: "Boş klasörse iskelet kurulur (00-ozet, projeler, sistem, skills, örnek proje). Zaten vault ise dosyaları değişmez, bağlanır. Başka dosyalarla doluysa altında ayrı bir klasör açmayı öneririz.",
    atlanirsa: "Bu adım zorunlu: vault olmadan proje ve not görünmez.",
    denetle: "Klasörü denetle",
    denetleniyor: "Denetleniyor...",
    yolYaz: "Vault klasörünün tam yolunu yaz.",
    altKlasor: (ad) => `Altında '${ad}' klasörü oluşturulsun mu?`,
  },
  kod: {
    baslik: "Projelerin hangi klasörde duruyor?",
    neden: "Kod klasörü, ajanların çalışabileceği ana klasördür; güvenlik sınırındır. Yeni projeler varsayılan olarak burada açılır ve şef masası burada durur.",
    aciklama: "Projelerini taşımana gerek yok; Purrdesk onları yerinde tanır. Bu klasör yeni projelerin ve şef masasının yeri.",
    tasimayiz: "Mevcut projelerin taşınmaz, kopyalanmaz, silinmez.",
    olacak: "Purrdesk bu klasörü ajanların çalışma alanı kökü olarak kaydeder. \"Git projelerini bul\" altındaki projeleri listeler; seçtiklerin için vault'ta not kartı açılır, kod dosyalarına dokunulmaz.",
    atlanirsa: "Atlarsan ajanlar yalnız vault'ta çalışır. Sonra Ayarlar'dan ya da Projeler bölümünden eklersin.",
    ara: "Git projelerini bul",
    araniyor: "Taranıyor...",
    yolYaz: "Kod klasörünün tam yolunu yaz.",
    listeAciklama: "Bulunan her proje için not kartı açılır. Kod dosyaların olduğu gibi kalır.",
    tumunuSec: "Tümünü seç",
    hicbiri: "Hiçbirini seçme",
    sayac: (b, s) => `${b} bulundu, ${s} seçili`,
    vaultaYazilmaz: "Mevcut vault'a hiçbir dosya yazılmaz; bu liste yalnız bilgi içindir, kart eklenmez.",
    kartYazilir: "Kart açılacak projeleri seç (kartlar klasör: alanına yol yazar):",
  },
  araclar: {
    baslik: "Hangi ajan araçlarını kullanıyorsun?",
    neden: "Purrdesk Claude Code, Antigravity, Codex gibi yapay zekâ komut araçlarını tek pencerede çalıştırır ve izler. Kurulu olanı bulur, dokunmaz; eksik olanı yalnız sen \"Kur\" dersen indirir.",
    olacak: "İşaretlemek tek başına hiçbir şey indirmez. Kur'a basınca ilerleme bu pencerede görünür; sihirbaz kapanmaz, seçimlerin kaybolmaz.",
    atlanirsa: "\"Yalnız terminal\" dersen Purrdesk yine terminal olarak çalışır; araçları sonra kendin kurarsın.",
    yalnizTerminal: "Yalnız terminal (şimdilik ajan aracı kurma)",
    talimatBaslik: "Ajanlara vault kurallarını öğret",
    talimatAlt: "Genel talimat dosyası, aracın her oturumda ilk okuduğu kural dosyasıdır (Claude: ~/.claude/CLAUDE.md, Antigravity: ~/.gemini/GEMINI.md, Codex: ~/.codex/AGENTS.md). Sonuna işaretli küçük bir Purrdesk bloğu eklenir: önce devir notunu oku, bitince güncelle. Dosyanın geri kalanına dokunulmaz; yedeği alınır, istediğin zaman geri alınır.",
    yalitimBaslik: "Ajanlar gizli klasörlerime (ozel, .env, kasa) bakmasın",
    yalitimAlt: "Gizli klasör yasağı: Claude'un ayar dosyasına (~/.claude/settings.json, her hesap için) bu klasörleri okumayı yasaklayan bir liste eklenir. Özgün dosyanın yedeği alınır, kaldırınca eski haline döner. Yanlışlıkla açmayı engeller; tam yalıtım değildir, çünkü ajan terminalden okumayı yine deneyebilir.",
    ayrinti: "Ayrıntı",
    kurulu: "Kurulu",
    eski: "Eski sürüm",
    dogrulanamadi: "Doğrulanamadı (sürüm yanıt vermedi)",
    yok: "Kurulu değil",
    kur: "Kur",
    elleKur: "Elle kurulum",
    iptal: "İptal",
    obsidianBaslik: "Obsidian (isteğe bağlı)",
    obsidianKurulu: "Kurulu. Projelerin ve vault'un notlarını Purrdesk'ten Obsidian'da açabilirsin.",
    obsidianYok: "Vault notlarını görsel olarak açmak için. Kur'a basarsan winget ile kurulur (yoksa indirme sayfasını açarsın); çevrimdışıysan atla.",
  },
  profil: {
    baslik: "Ne tür işler yapıyorsun?",
    neden: "Skill, ajana önceden verilmiş hazır bir beceridir (ör. kodu incele, oturumu kapat). Hepsini yüklemek ajanı yavaşlatır ve kafasını karıştırır; sana uyan seti yüklüyoruz.",
    olacak: "Seçtiğin profildeki skill'ler vault'taki skills klasörüne konur ve araçlarına kısayolla bağlanır (kopya yok).",
    atlanirsa: "Sonra Ayarlar'dan profili değiştirebilirsin. Emin değilsen Yazılım ya da Minimal yeter.",
    profiller: {
      minimal: { ad: "Minimal", aciklama: "Yalnız oturum aç/kapat ve devir kuralları." },
      yazilim: { ad: "Yazılım", aciklama: "Kod yazma, test ve inceleme akışları." },
      web: { ad: "Web", aciklama: "Arayüz, API ve modern web projeleri." },
      oyun: { ad: "Oyun", aciklama: "Oyun motoru, sahne ve yayın kontrolü." },
    },
  },
  tanisma: {
    aktarBaslik: "Tanışma cevaplarımı bu vault'a da yaz",
    aktarAlt: "Yalnız 2 dosya yazılır: 00-ozet/Beni tanı.md (elle yazdığın profil notu varsa ona dokunulmaz) ve ozel/tanisma-cevaplari.md (eskisi varsa önce tarihli yedeği alınır). Vault'undaki başka hiçbir dosya değişmez.",
    otomatik: "Tanışma cevapların yeni vault'a aktarılacak (profil notu ve ozel/tanisma-cevaplari.md).",
  },
  ozet: {
    baslik: "Şunları yapacağız:",
    vault: (y, yeni) => (yeni ? `Vault: ${y || "?"} (yeni iskelet kurulacak)` : `Vault: ${y || "?"} (mevcut, dokunulmaz)`),
    kod: (y, n) => (y ? `Kod klasörü: ${y}${n > 0 ? ` · ${n} proje kartı` : ""}` : "Kod klasörü: yok (sonra eklenir)"),
    talimat: "Seçili araçların talimat dosyasına Purrdesk notu eklenecek",
    yalitim: "Gizli klasör yasağı eklenecek",
    skill: (a) => `Skill profili: ${a}`,
    garanti: "Hiçbir kod dosyan taşınmaz ya da silinmez.",
  },
  eylem: { atla: "Atla", geri: "Geri", ileri: "İleri", bitir: "Kur", kaydediliyor: "Kuruluyor...", araGorunum: "Araç görünümü", bitirNeden: "Önce Vault adımında klasörü denetle." },
  hata: { baslik: "Kurulum tamamlanamadı", tekrar: "Tekrar dene", korundu: "Seçimlerin korundu; düzeltip tekrar deneyebilirsin." },
  bitti: {
    baslik: "Kurulum tamamlandı",
    govde: "Vault ve ayarların kaydedildi. Klasör ayarları Purrdesk yeniden açılınca geçerli olur: sistem tepsisindeki Purrdesk simgesinden Çık de, sonra Purrdesk'i yeniden aç. Ardından kısa tanıtım seni bekliyor.",
    govdeOto: "Vault ve ayarların kaydedildi. Purrdesk birkaç saniye içinde yeni ayarlarla otomatik olarak yeniden bağlanır. Ardından kısa tanıtım seni bekliyor.",
    yeniden: "Yeniden açınca tanıtım kaldığı yerden sürer.",
    yenidenOto: "Yeniden bağlanınca yeni vault ve ayarların hemen etkin olur.",
    devam: "Tamam, devam et",
  },
};

const EN: KurulumCopy = {
  baslik: "Initial setup",
  adimlar: { dil: "Language", hitap: "Name", vault: "Vault location", kod: "Code folder", araclar: "Agent tools", profil: "Skill profile" },
  adimSatiri: (n, t, ad) => `Step ${n} / ${t} · ${ad}`,
  neden: "Why do we ask?",
  adimlarAria: "Setup steps",
  dil: {
    baslik: "Which language for your vault?",
    neden: "The language of the starter notes (guide, instructions, sample project). The app language is a separate setting.",
    olacak: "Pick Turkish and the starter notes are Turkish; pick English and they are English. The template language does not change once the vault exists.",
    atlanirsa: "If you skip, Turkish is used.",
    trAciklama: "Hazır notlar Türkçe yazılır (profil: 00-ozet/Beni tanı.md).",
    enAciklama: "Starter notes are written in English (profile: 00-ozet/About me.md).",
  },
  hitap: {
    baslik: "What should we call you?",
    neden: "So your agents know your name when they talk to you. That is the only use.",
    olacak: "The name is written only to a note file in the vault on your computer. It never leaves it and is not stored in the app.",
    atlanirsa: "Leave it empty and agents just say \"you\".",
    yer: "e.g. Sam",
    dosyaNotu: (d) => `Written to: ${d} (privacy level E3 = personal note: stays on this computer, never sent to outside AI services).`,
  },
  vault: {
    baslik: "Where should your notes live?",
    neden: "Your vault is the folder that holds your notes and your agents' memory. After each job, agents leave a short note here, so the next agent (even from a different tool) picks up where the last one stopped.",
    aciklama: "They are plain files; open them in Obsidian or any editor. The memory lives with you, not inside the app.",
    altNot: "Best: an empty folder. If you pick a folder with files, we do not touch them.",
    olacak: "Empty folder: a skeleton is created (00-ozet, projeler, sistem, skills, a sample project). Already a vault: nothing changes, it is just connected. Full of other files: we suggest a separate subfolder.",
    atlanirsa: "This step is required: without a vault no projects or notes show up.",
    denetle: "Check folder",
    denetleniyor: "Checking...",
    yolYaz: "Type the full path of the vault folder.",
    altKlasor: (ad) => `Create the '${ad}' folder inside it?`,
  },
  kod: {
    baslik: "Where do your projects live?",
    neden: "The code folder is the main folder your agents may work in; it is your safety boundary. New projects open here by default and the chief desk lives here.",
    aciklama: "You do not need to move your projects; Purrdesk recognizes them where they are. This folder is the home of new projects and the chief desk.",
    tasimayiz: "Your existing projects are never moved, copied or deleted.",
    olacak: "Purrdesk saves this folder as your agents' work area. \"Find git projects\" lists projects under it; each one you pick gets a note card in the vault, your code files are not touched.",
    atlanirsa: "If you skip, agents work only inside the vault. Add projects later from Settings or the Projects page.",
    ara: "Find git projects",
    araniyor: "Scanning...",
    yolYaz: "Type the full path of the code folder.",
    listeAciklama: "Each project found gets a note card. Your code files stay exactly as they are.",
    tumunuSec: "Select all",
    hicbiri: "Select none",
    sayac: (b, s) => `${b} found, ${s} selected`,
    vaultaYazilmaz: "Nothing is written to your existing vault; this list is for information, no cards are added.",
    kartYazilir: "Pick the projects to get a card (cards store the folder path):",
  },
  araclar: {
    baslik: "Which agent tools do you use?",
    neden: "Purrdesk runs AI command-line tools such as Claude Code, Antigravity and Codex in one window and keeps track of them. It finds what is installed and leaves it alone; it downloads a missing one only when you press Install.",
    olacak: "Ticking a box downloads nothing by itself. When you press Install, progress shows in this window; the wizard stays open and your choices are kept.",
    atlanirsa: "Choose \"Terminal only\" and Purrdesk still works as a terminal; you install the tools yourself later.",
    yalnizTerminal: "Terminal only (do not install agent tools for now)",
    talimatBaslik: "Teach your agents your vault rules",
    talimatAlt: "A global instruction file is the rules file a tool reads at the start of every session (Claude: ~/.claude/CLAUDE.md, Antigravity: ~/.gemini/GEMINI.md, Codex: ~/.codex/AGENTS.md). A small marked Purrdesk block is appended: read the handoff first, update it when done. The rest of the file is untouched; a backup is kept and it can be undone anytime.",
    yalitimBaslik: "Keep agents out of my private folders (ozel, .env, password safe)",
    yalitimAlt: "Private-folder block: a deny list for these folders is added to Claude's settings file (~/.claude/settings.json, for each account). The original file is backed up and restored when you remove it. It prevents accidental opens; it is not full isolation, because an agent can still try to read through the terminal.",
    ayrinti: "Details",
    kurulu: "Installed",
    eski: "Old version",
    dogrulanamadi: "Could not verify (no version reply)",
    yok: "Not installed",
    kur: "Install",
    elleKur: "Manual install",
    iptal: "Cancel",
    obsidianBaslik: "Obsidian (optional)",
    obsidianKurulu: "Installed. You can open your projects' and vault notes in Obsidian from Purrdesk.",
    obsidianYok: "To browse vault notes visually. Install uses winget (or opens the download page); skip it if you are offline.",
  },
  profil: {
    baslik: "What kind of work do you do?",
    neden: "A skill is a ready-made ability for your agent (for example: review code, close a session). Loading all of them would slow an agent down and confuse it; we install the set that fits you.",
    olacak: "The skills of the profile you pick are placed in the vault's skills folder and linked to your tools (shortcuts, no copies).",
    atlanirsa: "You can change the profile later in Settings. Not sure? Software or Minimal is fine.",
    profiller: {
      minimal: { ad: "Minimal", aciklama: "Just start/finish-session and handoff rules." },
      yazilim: { ad: "Software", aciklama: "Coding, tests and review flows." },
      web: { ad: "Web", aciklama: "Interfaces, APIs and modern web projects." },
      oyun: { ad: "Game", aciklama: "Engine, scenes and release checks." },
    },
  },
  tanisma: {
    aktarBaslik: "Also write my onboarding answers to this vault",
    aktarAlt: "Only 2 files are written: 00-ozet/About me.md (a profile note you wrote yourself is left untouched) and ozel/tanisma-cevaplari.md (an existing one gets a dated backup first). No other file in your vault changes.",
    otomatik: "Your onboarding answers will be moved into the new vault (profile note and ozel/tanisma-cevaplari.md).",
  },
  ozet: {
    baslik: "We will:",
    vault: (y, yeni) => (yeni ? `Vault: ${y || "?"} (new skeleton will be created)` : `Vault: ${y || "?"} (existing, untouched)`),
    kod: (y, n) => (y ? `Code folder: ${y}${n > 0 ? ` · ${n} project cards` : ""}` : "Code folder: none (add later)"),
    talimat: "Add a Purrdesk note to the selected tools' instruction files",
    yalitim: "Add the private-folder deny list",
    skill: (a) => `Skill profile: ${a}`,
    garanti: "Nothing in your code is moved or deleted.",
  },
  eylem: { atla: "Skip", geri: "Back", ileri: "Next", bitir: "Set up", kaydediliyor: "Setting up...", araGorunum: "Tool view", bitirNeden: "First check the folder on the Vault step." },
  hata: { baslik: "Setup could not finish", tekrar: "Try again", korundu: "Your choices are kept; fix the problem and try again." },
  bitti: {
    baslik: "Setup complete",
    govde: "Your vault and settings are saved. Folder settings apply when Purrdesk restarts: use the tray icon, choose Quit, then open Purrdesk again. A short introduction follows.",
    govdeOto: "Your vault and settings are saved. Purrdesk will automatically reconnect with your new settings in a few seconds. A short introduction follows.",
    yeniden: "After the restart the introduction continues where it stopped.",
    yenidenOto: "Once reconnected, your new vault and settings are active right away.",
    devam: "Got it, continue",
  },
};

export const kurulumCopy = (lang: string | null | undefined): KurulumCopy => (lang === "en" ? EN : TR);
