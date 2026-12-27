// Daemon'dan gelen bilinen hata/neden metinleri (TR) için EN karşılıkları; bilinmeyen metin olduğu gibi kalır.
import { uiLang, type Lang } from "../lib/dil";
import { daemonHataEn } from "./daemonHata";

const KASA_EN: Record<string, string> = {
  "sayfa adresi geçersiz": "invalid page address",
  "güvensiz bağlantı (http): şifre yalnızca https sayfalarında doldurulur": "insecure connection (http): passwords are filled only on https:// pages",
  "sayfa alan adı genel sonek; doldurma reddedildi": "page domain is a public suffix; filling was refused",
  "bu kayıtta site alanı tanımlı değil": "this entry has no site field",
  "kayıt site alanı geçersiz": "entry site field is invalid",
  "kayıt IP adresi sayfa adresiyle eşleşmiyor": "entry IP address does not match the page address",
  "kayıt alan adı açık sayfayla eşleşmiyor": "entry domain does not match the open page",
  "kasa kilitli": "the password safe is locked",
  "kasa başka bir işlemde; biraz sonra tekrar deneyin": "the password safe is busy; try again in a moment",
  "kasa başka yerde değişti (parola değişmiş olabilir); yeniden açın": "the password safe changed elsewhere (the password may have changed); unlock it again",
  "kasa dosyası bozuk ve sağlam yedek yok": "the password safe file is corrupt and no sound backup exists",
  "kasa dosyası yazılamadı": "the password safe file could not be written",
  "kasa zaten kurulu": "the password safe is already set up",
  "kasa kurulu değil": "the password safe is not set up",
  "bu PC'de hatırlama kaydedilemedi (DPAPI)": "remembering on this PC could not be saved (DPAPI)",
  "bu PC'de hatırlanan kilit yok": "no remembered unlock on this PC",
  "hatırlanan kilit bu kullanıcıda/PC'de açılamadı; parolayla açın": "the remembered unlock could not be opened for this user/PC; unlock with the password",
  "hatırlanan kilit geçersiz (parola değişmiş ya da dosya bozuk); parolayla açın": "the remembered unlock is invalid (the password changed or the file is corrupt); unlock with the password",
  "parola yanlış": "wrong password",
  "mevcut parola yanlış": "current password is wrong",
  "geçersiz alan adı": "invalid domain",
  "alan adı çok genel (ör. ornek.com biçiminde tam site adı verin)": "domain is too broad (give the full site name, e.g. example.com)",
  "çok fazla doldurma isteği; biraz sonra tekrar deneyin": "too many fill requests; try again in a moment",
  "bu kayıtta şifre boş": "this entry has an empty password",
  "kayıt yok": "no entry",
  "bu kayıtta o alan boş": "this field is empty in the entry",
  "bu site için kayıt yok": "no entry for this site",
  "tam dosya yolu gerekli": "a full file path is required",
  "kasa klasöründeki dosya içe aktarılamaz": "a file in the password safe folder cannot be imported",
  "silinecek içe aktarım dosyası yok": "no imported file to delete",
  "yalnız son içe aktarılan dosya silinebilir": "only the last imported file can be deleted",
  "dosya silinemedi (açık olabilir)": "could not delete the file (it may be open)",
  "bilinmeyen kasa eylemi": "unknown password safe action",
};

function kasaPatterns(raw: string): string | null {
  let m = /^kasa dosyası bozuk: (.*)$/.exec(raw);
  if (m) return `the password safe file is corrupt: ${m[1]}`;
  m = /^çok fazla yanlış deneme: (\d+) sn sonra tekrar deneyin$/.exec(raw);
  if (m) return `too many wrong attempts: try again in ${m[1]} s`;
  m = /^(parola yanlış|mevcut parola yanlış); (\d+) sn bekleyin$/.exec(raw);
  if (m) return `${KASA_EN[m[1]]}; wait ${m[2]} s`;
  m = /^(.+) için ilk kullanım onayı gerekli$/.exec(raw);
  if (m) return `first-use approval is needed for ${m[1]}`;
  m = /^panoya kopyalanamadı: (.*)$/.exec(raw);
  if (m) return `could not copy to clipboard: ${m[1]}`;
  m = /^kasa en çok (\d+) kayıt tutar$/.exec(raw);
  if (m) return `the password safe holds at most ${m[1]} entries`;
  m = /^kasa en çok (\d+) MB olabilir; bu değişiklik kaydedilmedi$/.exec(raw);
  if (m) return `the password safe can be at most ${m[1]} MB; this change was not saved`;
  return null;
}

/** Kasa (ControlError) iletilerini seçili dile çevirir; bilinmeyen metin olduğu gibi kalır. */
export function kasaHataText(raw: string, lang: Lang = uiLang()): string {
  if (!raw) return raw;
  if (lang !== "en") return raw;
  if (KASA_EN[raw]) return KASA_EN[raw];
  return kasaPatterns(raw) ?? raw;
}

const ROUTINE_EN: Array<[RegExp, string]> = [
  [/^zaman aşımı \((\d+) sn\)$/, "timeout ($1 s)"],
  [/^çıkış kodu (-?\d+)$/, "exit code $1"],
  [/^durduruldu$/, "stopped"],
  [/^daemon yeniden başladı; yarım kalan çalışma kesildi$/, "Purrdesk restarted; the unfinished run was cut off"],
  [/^acil durdurma \(kill-switch\)$/, "emergency stop (kill-switch)"],
  [/^art arda (\d+) hata: otomatik kapatıldı(?: \((.*)\))?$/, "$1 consecutive failures: disabled automatically$2"],
];

/** Rutin `last_error` metnini seçili dile çevirir; bilinmeyen metin olduğu gibi kalır. */
export function routineHataText(raw: string, lang: Lang = uiLang()): string {
  if (!raw) return raw;
  if (lang !== "en") return raw;
  for (const [re, en] of ROUTINE_EN) {
    const m = re.exec(raw);
    if (m) {
      const suffix = m[2] ? ` (${routineHataText(m[2], lang)})` : "";
      return en.replace(/\$(\d)/g, (_, i) => (i === "2" ? "" : m[Number(i)] ?? "")).trimEnd() + suffix;
    }
  }
  return daemonText(raw, lang);
}

const WORKTREE_EN: Record<string, string> = {
  "Ana klasör silinemez": "Main folder can't be removed",
  "Proje klasörünü içeriyor": "Contains the project folder",
  "Kod kökünün dışında": "Outside the code root",
  "Kilitli": "Locked",
  "Klasör diskte yok": "Folder missing on disk",
  "İçinde terminal çalışıyor": "A terminal is running in it",
  "İçinde başka worktree var": "Another worktree is inside it",
  "Dal yok (ayrık HEAD)": "No branch (detached HEAD)",
  "Ana klasör ayrık HEAD: birleşme belirlenemez": "Main folder is detached HEAD: merge can't be determined",
  "Durum okunamadı": "Status could not be read",
  "Ana dala birleşmemiş": "Not merged into the main branch",
};

/** Worktree silme engeli metnini seçili dile çevirir; bilinmeyen metin olduğu gibi kalır. */
export function worktreeEngelText(raw: string, lang: Lang = uiLang()): string {
  if (lang !== "en") return raw;
  if (WORKTREE_EN[raw]) return WORKTREE_EN[raw];
  let m = /^Kilitli: (.*)$/.exec(raw);
  if (m) return `Locked: ${m[1]}`;
  m = /^Değişiklik var \((\d+)\)$/.exec(raw);
  if (m) return `Changes present (${m[1]})`;
  return raw;
}

const GIT_EN: Array<[RegExp, string]> = [
  [/^git yürütücüsü kapatıldı$/, "the git runner is closed"],
  [/^git zaman aşımı$/, "git timed out"],
  [/^git çalıştırılamadı: (.*)$/, "git could not be run: $1"],
  [/^git çıkış kodu (-?\d+)$/, "git exit code $1"],
  [/^git okunamadı$/, "git could not be read"],
  [/^tanınmayan bir kayıt var, temizlik yapılmadı$/, "there is an unrecognised record, nothing was cleaned up"],
  [/^kayıtlar bu sırada değişti, temizlik yapılmadı$/, "the records changed meanwhile, nothing was cleaned up"],
  [/^Git'in yok saydığı dosyalar silinirdi \((\d+)\): (.*)\. Önce taşı ya da sil\.$/, "files ignored by Git would be deleted ($1): $2. Move or delete them first."],
  [/^bağlantı ayrılamadı: (.*)$/, "a link could not be detached: $1"],
];

/** Git işlemi nedeni; git'in kendi (İngilizce) iletisi olduğu gibi kalır. */
export function gitNedenText(raw: string, lang: Lang = uiLang()): string {
  return lang === "en" ? mapPatterns(GIT_EN, raw) : raw;
}

const AGY_EN: Array<[RegExp, string]> = [
  [/^günlük klasörü yok \((.*)\): Antigravity CLI kurulu\/çalışmış değil ya da erişilemiyor$/,
    "log folder missing ($1): Antigravity CLI is not installed, has not run, or cannot be accessed"],
  [/^Antigravity CLI günlük dosyası yok$/, "no Antigravity CLI log file"],
  [/^son (\d+) günlükte kota hatası yok; Antigravity kullanım yüzdesi yerel olarak yayımlanmıyor$/,
    "no quota errors in the last $1 logs; Antigravity does not publish usage percentages locally"],
  [/^kota doldu \(sunucu iletisi\); sıfırlanma süresi günlükteki 'Resets in' değerinden$/,
    "quota reached (server message); reset time from the log's 'Resets in' value"],
  [/^son kota hatasının sıfırlanma süresi geçti; güncel kullanım bilinmiyor$/,
    "the last quota error's reset time has passed; current usage is unknown"],
];

const POOL_EN: Array<[RegExp, string]> = [
  [/^pool_url yalnız yerel \(127\.0\.0\.1\/localhost\) http adresi olabilir$/,
    "pool_url must be a local (127.0.0.1/localhost) http address"],
  [/^yanıt beklenen biçimde değil \(\{used_pct, updated, label\}\)$/,
    "response is not in the expected shape ({used_pct, updated, label})"],
  [/^yerel havuz adresinden okundu$/, "read from the local pool address"],
  [/^HTTP (\d+): uç nokta bu yolda veri vermiyor$/, "HTTP $1: endpoint returns no data on this path"],
  [/^bağlanılamadı: havuz sunucusu \(FreeLLMAPI\) kapalı olabilir$/,
    "could not connect: the pool server (FreeLLMAPI) may be down"],
  [/^yanıt JSON değil$/, "response is not JSON"],
  [/^veri yok: kaynak tanımlı değil \(\[quota\] pool_file ya da pool_url\)$/,
    "no data: no source configured ([quota] pool_file or pool_url)"],
  [/^dosya okundu$/, "file read"],
  [/^veri yok: dosya yok, bozuk ya da kapalı klasörde$/,
    "no data: file missing, corrupt or in a closed folder"],
];

function mapPatterns(list: Array<[RegExp, string]>, raw: string): string {
  for (const [re, en] of list) if (re.test(raw)) return raw.replace(re, en);
  return raw;
}

export function agyNedenText(raw: string, lang: Lang = uiLang()): string {
  return lang === "en" ? mapPatterns(AGY_EN, raw) : raw;
}

export function havuzNedenText(raw: string, lang: Lang = uiLang()): string {
  return lang === "en" ? mapPatterns(POOL_EN, raw) : raw;
}

const API_TEST_EN: Array<[RegExp, string]> = [
  [/^bağlantı başarılı$/, "connection successful"],
  [/^anahtar kasasına erişilemedi: (.*)$/, "could not access the key store: $1"],
  [/^anahtar Credential Manager'da bulunamadı; hesabı silip yeniden ekle$/,
    "key not found in Credential Manager; delete the account and add it again"],
  [/^anahtar yalnız https üzerinden gönderilir; bu adres https değil$/,
    "the key is sent only over https; this address is not https"],
  [/^adres yerel ağa gidiyor; SSRF koruması bağlantıyı engelledi$/,
    "the address goes to the local network; SSRF protection blocked the connection"],
  [/^anahtar reddedildi \(401\/403\)$/, "key rejected (401/403)"],
  [/^sağlayıcı başka adrese yönlendirdi; anahtar güvenlik için gönderilmedi \(adresi denetle\)$/,
    "provider redirected to another address; the key was not sent for safety (check the address)"],
  [/^sağlayıcı istek sınırı \(429\); anahtar geçerli olabilir$/,
    "provider rate limit (429); the key may still be valid"],
  [/^yanıt JSON değil; adres doğru mu\?$/, "response is not JSON; is the address correct?"],
  [/^sağlayıcıya ulaşılamadı: (.*)$/, "could not reach the provider: $1"],
];

export function apiTestHataText(raw: string, lang: Lang = uiLang()): string {
  return lang === "en" ? mapPatterns(API_TEST_EN, raw) : raw;
}

/** Daemon'un kodsuz, tek ya da "; " ile birleşik iletisi seçili dilde (ör. düzen geri yükleme notları). */
export function daemonText(raw: string, lang: Lang = uiLang()): string {
  const whole = controlErrorText(null, null, raw, lang);
  if (whole !== raw || lang !== "en") return whole;
  // Parçalardan biri bilinmiyorsa ileti bölünmeden ham kalır (yarı çevrilmiş metin olmasın).
  const parts: string[] = [];
  let rest = raw;
  while (rest) {
    let cut = rest.length;
    while (cut > 0 && controlErrorText(null, null, rest.slice(0, cut), lang) === rest.slice(0, cut)) cut = rest.lastIndexOf("; ", cut - 1);
    if (cut <= 0) return raw;
    parts.push(controlErrorText(null, null, rest.slice(0, cut), lang));
    rest = rest.slice(cut + 2);
  }
  return parts.join("; ");
}

/** `message_code` taşıyan daemon hataları; kod bilinmiyorsa daemon metni kalır. */
export function controlErrorText(code: string | null, params: Record<string, string> | null, raw: string, lang: Lang = uiLang()): string {
  const s = (tr: string, en: string) => (lang === "en" ? en : tr);
  switch (code) {
    case "worktree_creating": return s("Yeni worktree hazırlanıyor, bitince tekrar dene", "A new worktree is being prepared; try again when it is done");
    case "worktree_busy": return s("Başka bir worktree işlemi sürüyor, bitince tekrar dene", "Another worktree operation is running; try again when it is done");
    case "worktree_locked": return s("Worktree hazırlanıyor ya da siliniyor", "The worktree is being prepared or deleted");
    case "worktree_remove_blocked": return `${s("Silinemez", "Can't be deleted")}: ${worktreeEngelText(params?.why ?? "", lang)}`;
    case "worktree_check_running": return s("Bu worktree'de kontrol komutu çalışıyor; önce durdur ya da bitmesini bekle", "The check is running in this worktree; stop it or wait for it to finish");
    case "worktree_check_empty": return s("Kontrol komutu boş", "The check command is empty");
    case "worktree_missing": return s("Bu worktree artık yok", "This worktree no longer exists");
    case "project_missing": return s("Proje bulunamadı", "Project not found");
    case "project_outside_code_root": return s("Proje klasörü kod kökünün dışında", "The project folder is outside the code root");
    case "git_unreadable": return s("Git okunamadı", "Git could not be read");
    case "worktree_remove_failed": return `${s("Silinemedi", "Could not remove")}: ${gitNedenText(params?.why ?? "", lang)}`;
    case "worktree_prune_failed": return `${s("Temizlenemedi", "Could not clean up")}: ${gitNedenText(params?.why ?? "", lang)}`;
    default: return lang === "en" && raw ? (kasaPatterns(raw) ?? KASA_EN[raw] ?? daemonHataEn(raw) ?? raw) : raw;
  }
}
