// Dış araçlar (fastsh, Obscura, pmd) metinleri (TR + EN). Dil: Windows dili Türkçe ise TR, değilse EN (kasaLang).
import { kasaLang } from "./kasa";

export type AraclarCopy = {
  sekme: string;
  baslik: string;
  aciklama: string;
  yenile: string;
  yukleniyor: string;
  durum: Record<"yok" | "kurulu" | "eski" | "dogrulanamadi" | "yol_hatali", string>;
  surum: (v: string | null) => string;
  enAz: (v: string) => string;
  kurulumSayfasi: string;
  yolAyari: string;
  fastshBaslik: string;
  fastshAciklama: string;
  fastshUyari: string;
  bag: Record<"bagli" | "bagli_degil" | "ajan_yok" | "bilinmiyor", string>;
  bagla: string;
  ayir: string;
  ozetBaslik: (ajan: string, bagla: boolean) => string;
  tumAjanlar: string;
  onayla: string;
  vazgec: string;
  uygulandi: string;
  basarisiz: string;
  obscuraBaslik: string;
  obscuraAciklama: string;
  okumaIzni: string;
  servisNotu: string;
  pmdBaslik: string;
  pmdAciklama: (ozelStil: boolean) => string;
  acik: string;
  kapali: string;
  pdfDugme: string;
  pdfKlasor: string;
  pdfKlasorIpucu: string;
  pdfAktar: string;
  pdfKapsam: (acik: boolean) => string;
  pdfTamam: (adet: number, yol: string) => string;
  pdfYerlesikUyari: string;
  pdfAracYok: string;
  mcpBaslik: string;
  mcpAciklama: string;
  mcpNot: string;
  mcpDurum: Record<"bagli" | "bagli_degil" | "bayat" | "bozuk", string>;
  mcpDeneysel: string;
  mcpDeneyselNot: string;
  mcpGuncelle: string;
  mcpOzetBaslik: (etiket: string, bagla: boolean) => string;
  mcpBos: string;
  mcpUygulandi: string;
  mcpBasarisiz: string;
  disMcpBaslik: string;
  disMcpAciklama: string;
  disMcpNot: string;
  disMcpYenile: string;
  disMcpFormBaslik: string;
  disMcpAd: string;
  disMcpTasima: string;
  disMcpKomut: string;
  disMcpArgumanlar: string;
  disMcpArgumanIpucu: string;
  disMcpUrl: string;
  disMcpEtkin: string;
  disMcpEnv: string;
  disMcpEnvIpucu: string;
  disMcpEkle: string;
  disMcpBos: string;
  disMcpPasif: string;
  disMcpTest: string;
  disMcpAracKes: string;
  disMcpSil: string;
  disMcpSilOnay: string;
  disMcpEvetSil: string;
  disMcpVazgec: string;
  disMcpAraclarBaslik: (ad: string) => string;
  disMcpAracYok: string;
  disMcpKesildi: string;
  disMcpTestDurum: Record<"ok" | "error" | "timeout" | "disabled", string>;
  disMcpTestSonuc: (durum: string, ms: number) => string;
  disMcpKaydedildi: string;
  disMcpSilindi: string;
  disMcpHata: string;
};

const TR: AraclarCopy = {
  sekme: "Araçlar",
  baslik: "Dış araçlar",
  aciklama: "İsteğe bağlı yardımcı araçlar. Yol, masa.local.toml içindeki [araclar] bölümünden ya da PATH'ten bulunur.",
  yenile: "Yeniden algıla",
  yukleniyor: "Algılanıyor...",
  durum: { yok: "Kurulu değil", kurulu: "Kurulu", eski: "Eski sürüm", dogrulanamadi: "Doğrulanamadı", yol_hatali: "Ayardaki yol bulunamadı" },
  surum: (v) => (v ? `sürüm ${v}` : "sürüm bilinmiyor"),
  enAz: (v) => `en az ${v} önerilir`,
  kurulumSayfasi: "Kurulum sayfası",
  yolAyari: "Yol ayarı: masa.local.toml > [araclar] (klasor, fastsh, obscura, pmd).",
  fastshBaslik: "fastsh MCP bağlantısı",
  fastshAciklama: "Purrdesk'in açtığı ajanlara fastsh MCP sunucusunu ekler ya da kaldırır. Her işlemden önce fastsh'ın kuru çalıştırma özeti gösterilir.",
  fastshUyari: "Dikkat: fastsh MCP araçları tam kabuk yetkisiyle ve onay sormadan komut çalıştırır (ör. dosyayı yerinde değiştiren sed -i). Yalnız güvendiğin ajanlara bağla.",
  bag: { bagli: "Bağlı", bagli_degil: "Bağlı değil", ajan_yok: "Ajan bulunamadı", bilinmiyor: "Bilinmiyor" },
  bagla: "Bağla",
  ayir: "Ayır",
  ozetBaslik: (ajan, bagla) => `${ajan}: ${bagla ? "bağlama" : "ayırma"} özeti (henüz bir şey değişmedi)`,
  tumAjanlar: "Bu fastsh sürümü tek ajandan ayırmayı desteklemiyor: onaylarsan fastsh listelenen TÜM ajanlardan kaldırılır.",
  onayla: "Onayla ve uygula",
  vazgec: "Vazgeç",
  uygulandi: "Uygulandı. Ajanı yeniden başlatınca etkinleşir.",
  basarisiz: "fastsh işlemi başarısız oldu; çıktıya bak.",
  obscuraBaslik: "Obscura başsız tarayıcı",
  obscuraAciklama: "Ajan, Purrdesk MCP'sindeki masa_sayfa_oku aracıyla herkese açık bir sayfayı metin/markdown olarak okuyabilir. Yerel ve özel ağ adresleri her zaman reddedilir; gizlenme (stealth) kipi kullanılmaz.",
  okumaIzni: "Ajan başsız tarayıcıyla sayfa okuyabilir",
  servisNotu: "CDP sunucusu (obscura serve) için masa.local.toml'da [araclar] obscura_serve = true yap; Rutinler sayfasındaki Sistem Bileşenleri'nden başlatılır, Purrdesk kapanınca durur.",
  pmdBaslik: "PDF dışa aktarma (pmd)",
  pmdAciklama: (ozel) => (ozel
    ? "Notlar sekmesinden PDF alınır. Ayardaki stil dosyası kullanılır."
    : "Notlar sekmesinden PDF alınır. Türkçe harfler için sistemdeki Arial yazı tipi kullanılır; başka stil için [araclar] pmd_stil."),
  acik: "Açık",
  kapali: "Kapalı",
  pdfDugme: "PDF olarak dışa aktar",
  pdfKlasor: "Kaydedilecek klasör",
  pdfKlasorIpucu: "Tam yol; vault içine yazılmaz.",
  pdfAktar: "Dışa aktar",
  pdfKapsam: (acik) => (acik ? "Açık notlar aktarılır." : "Tüm notlar aktarılır."),
  pdfTamam: (adet, yol) => `${adet} not PDF'e aktarıldı: ${yol}`,
  pdfYerlesikUyari: "Sistemde Arial bulunamadı; Türkçe harfler eksik görünebilir.",
  pdfAracYok: "pmd kurulu değil (Ayarlar > Araçlar).",
  mcpBaslik: "Purrdesk MCP köprüsü",
  mcpAciklama: "Purrdesk'in salt-okuma MCP sunucusunu (masa_* araçları) ajan ayar dosyalarına bağlar ya da ayırır. Yalnız masa girdisi eklenir/güncellenir; diğer ayarlar korunur ve yazımdan önce zaman damgalı yedek alınır.",
  mcpNot: "Token veya şifre ayar dosyasına yazılmaz; MCP yalnız 127.0.0.1'e salt-okuma bağlanır. Değişiklik ajanı yeniden başlatınca etkinleşir.",
  mcpDurum: { bagli: "Bağlı", bagli_degil: "Bağlı değil", bayat: "Bayat (eski komut/betik yolu)", bozuk: "Bozuk dosya (dokunulmadı)" },
  mcpDeneysel: "deneysel",
  mcpDeneyselNot: "Codex bu makinede kurulu değil; ayar biçimi canlı doğrulanmadı (deneysel).",
  mcpGuncelle: "Güncelle",
  mcpOzetBaslik: (etiket, bagla) => `${etiket}: ${bagla ? "bağlama" : "ayırma"} planı (henüz bir şey değişmedi)`,
  mcpBos: "Purrdesk MCP hedefi bulunamadı.",
  mcpUygulandi: "Uygulandı. Ajanı yeniden başlatınca etkinleşir.",
  mcpBasarisiz: "MCP bağlama işlemi başarısız oldu; çıktıya bak.",
  disMcpBaslik: "Dış MCP sunucuları",
  disMcpAciklama: "Masa'nın bağlanacağı harici MCP sunucuları (stdio ya da yerel SSE). Sunucu ekle, bağlantıyı test et, keşfedilen araçlardan izin verilenleri seç.",
  disMcpNot: "Alt süreçlere yalnız burada açıkça izin verdiğin ortam değişkeni adları geçirilir; token/anahtar/şifre adları kabul edilmez. İzinli araç listesi boşsa hiçbir araç izinli sayılmaz.",
  disMcpYenile: "Sunucuları yenile",
  disMcpFormBaslik: "Dış MCP sunucusu ekle",
  disMcpAd: "Sunucu adı",
  disMcpTasima: "Taşıma",
  disMcpKomut: "Komut",
  disMcpArgumanlar: "Argümanlar (her satır bir argüman)",
  disMcpArgumanIpucu: "Her satır bir argüman; .env ve ozel/ yolları reddedilir.",
  disMcpUrl: "SSE adresi (yalnız 127.0.0.1/localhost/::1)",
  disMcpEtkin: "Etkin",
  disMcpEnv: "İzinli ortam değişkenleri (virgülle)",
  disMcpEnvIpucu: "Yalnız anahtar adları; değerler kaydedilmez. Örn. SAFE_DIR",
  disMcpEkle: "Sunucuyu ekle",
  disMcpBos: "Kayıtlı dış MCP sunucusu yok.",
  disMcpPasif: "pasif",
  disMcpTest: "Test et",
  disMcpAracKes: "Araçları keşfet",
  disMcpSil: "Sil",
  disMcpSilOnay: "Bu sunucu kaydı silinsin mi?",
  disMcpEvetSil: "Evet, sil",
  disMcpVazgec: "Vazgeç",
  disMcpAraclarBaslik: (ad) => `${ad} · keşfedilen araçlar (izin için işaretle)`,
  disMcpAracYok: "Sunucu araç bildirmedi.",
  disMcpKesildi: "Liste üst sınırda kesildi.",
  disMcpTestDurum: { ok: "Sağlıklı", error: "Hata", timeout: "Zaman aşımı", disabled: "Pasif" },
  disMcpTestSonuc: (durum, ms) => `${durum} · ${ms} ms`,
  disMcpKaydedildi: "Kaydedildi.",
  disMcpSilindi: "Silindi.",
  disMcpHata: "Dış MCP işlemi başarısız oldu.",
};

const EN: AraclarCopy = {
  sekme: "Tools",
  baslik: "External tools",
  aciklama: "Optional helper tools. Paths come from the [araclar] section of masa.local.toml or from PATH.",
  yenile: "Detect again",
  yukleniyor: "Detecting...",
  durum: { yok: "Not installed", kurulu: "Installed", eski: "Outdated", dogrulanamadi: "Could not verify", yol_hatali: "Configured path not found" },
  surum: (v) => (v ? `version ${v}` : "version unknown"),
  enAz: (v) => `${v} or newer recommended`,
  kurulumSayfasi: "Install page",
  yolAyari: "Path setting: masa.local.toml > [araclar] (klasor, fastsh, obscura, pmd).",
  fastshBaslik: "fastsh MCP link",
  fastshAciklama: "Adds or removes the fastsh MCP server for agents Purrdesk launches. fastsh's dry-run summary is shown before every change.",
  fastshUyari: "Warning: fastsh MCP tools run commands with full shell access and without asking (e.g. in-place sed -i). Link only agents you trust.",
  bag: { bagli: "Linked", bagli_degil: "Not linked", ajan_yok: "Agent not found", bilinmiyor: "Unknown" },
  bagla: "Link",
  ayir: "Unlink",
  ozetBaslik: (ajan, bagla) => `${ajan}: ${bagla ? "link" : "unlink"} preview (nothing changed yet)`,
  tumAjanlar: "This fastsh version cannot unlink a single agent: if you confirm, fastsh is removed from ALL listed agents.",
  onayla: "Confirm and apply",
  vazgec: "Cancel",
  uygulandi: "Applied. Restart the agent to activate it.",
  basarisiz: "The fastsh command failed; check the output.",
  obscuraBaslik: "Obscura headless browser",
  obscuraAciklama: "Agents can read a public page as text/markdown with the masa_sayfa_oku tool in Purrdesk MCP. Local and private network addresses are always refused; stealth mode is never used.",
  okumaIzni: "Agents may read pages with the headless browser",
  servisNotu: "For the CDP server (obscura serve) set [araclar] obscura_serve = true in masa.local.toml; start it from System components on the Routines page, it stops when Purrdesk closes.",
  pmdBaslik: "PDF export (pmd)",
  pmdAciklama: (ozel) => (ozel
    ? "Export notes to PDF from the Notes tab. The configured style sheet is used."
    : "Export notes to PDF from the Notes tab. The system Arial font is used for Turkish letters; set [araclar] pmd_stil for another style."),
  acik: "On",
  kapali: "Off",
  pdfDugme: "Export as PDF",
  pdfKlasor: "Destination folder",
  pdfKlasorIpucu: "Full path; never inside the vault.",
  pdfAktar: "Export",
  pdfKapsam: (acik) => (acik ? "Open notes are exported." : "All notes are exported."),
  pdfTamam: (n, yol) => `${n} notes exported to PDF: ${yol}`,
  pdfYerlesikUyari: "Arial was not found; Turkish letters may be missing.",
  pdfAracYok: "pmd is not installed (Settings > Tools).",
  mcpBaslik: "Purrdesk MCP bridge",
  mcpAciklama: "Connects or disconnects Purrdesk's read-only MCP server (masa_* tools) in each agent's config file. Only the masa entry is added/updated; other settings are preserved and a timestamped backup is taken before writing.",
  mcpNot: "No token or secret is written to the config; MCP only connects read-only to 127.0.0.1. Restart the agent to activate the change.",
  mcpDurum: { bagli: "Linked", bagli_degil: "Not linked", bayat: "Stale (old command/script path)", bozuk: "Broken file (untouched)" },
  mcpDeneysel: "experimental",
  mcpDeneyselNot: "Codex is not installed on this machine; the config format was not verified live (experimental).",
  mcpGuncelle: "Update",
  mcpOzetBaslik: (label, connect) => `${label}: ${connect ? "link" : "unlink"} plan (nothing changed yet)`,
  mcpBos: "No Purrdesk MCP target found.",
  mcpUygulandi: "Applied. Restart the agent to activate it.",
  mcpBasarisiz: "The MCP link operation failed; check the output.",
  disMcpBaslik: "External MCP servers",
  disMcpAciklama: "External MCP servers Masa connects to (stdio or local SSE). Add a server, test the connection and pick which discovered tools are allowed.",
  disMcpNot: "Child processes receive only the environment variable names you explicitly allow here; token/key/password names are rejected. An empty allowed-tools list means no tool is allowed.",
  disMcpYenile: "Refresh servers",
  disMcpFormBaslik: "Add external MCP server",
  disMcpAd: "Server name",
  disMcpTasima: "Transport",
  disMcpKomut: "Command",
  disMcpArgumanlar: "Arguments (one per line)",
  disMcpArgumanIpucu: "One argument per line; .env and ozel/ paths are rejected.",
  disMcpUrl: "SSE address (127.0.0.1/localhost/::1 only)",
  disMcpEtkin: "Enabled",
  disMcpEnv: "Allowed environment variables (comma separated)",
  disMcpEnvIpucu: "Names only; values are never stored. E.g. SAFE_DIR",
  disMcpEkle: "Add server",
  disMcpBos: "No external MCP server registered.",
  disMcpPasif: "disabled",
  disMcpTest: "Test",
  disMcpAracKes: "Discover tools",
  disMcpSil: "Remove",
  disMcpSilOnay: "Remove this server record?",
  disMcpEvetSil: "Yes, remove",
  disMcpVazgec: "Cancel",
  disMcpAraclarBaslik: (ad) => `${ad} · discovered tools (check to allow)`,
  disMcpAracYok: "The server reported no tools.",
  disMcpKesildi: "The list was truncated at the limit.",
  disMcpTestDurum: { ok: "Healthy", error: "Error", timeout: "Timeout", disabled: "Disabled" },
  disMcpTestSonuc: (durum, ms) => `${durum} · ${ms} ms`,
  disMcpKaydedildi: "Saved.",
  disMcpSilindi: "Removed.",
  disMcpHata: "The external MCP operation failed.",
};

export const araclarCopy = (lang: string | null | undefined = kasaLang()): AraclarCopy => (lang == null || lang.toLowerCase().startsWith("tr") ? TR : EN);
