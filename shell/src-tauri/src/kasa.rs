//! W2-H denetim 1 K1: kasa onayı. Hassas kasa komutları (onay, kopyalama, hatırlanan kilit, ayar, silme, kurulum)
//! (O4: listeleme ve içe aktarım da) WS token'ına ek olarak tek kullanımlık bir onay belirteci ister. Belirteci yalnız bu kabuk alır: kullanıcı
//! hareketinden sonra (yerel Windows onay penceresi ya da odaktaki ana pencere) daemon'un isimli borusuna bağlanır;
//! daemon bağlanan sürecin exe'sini (kök altında masa.exe, ürün adı "Masa") doğrular. Belirteç günlüğe yazılmaz.
//! Denetim 2: belirteç yalnız GERÇEK (enjekte edilmemiş) fare/klavye girdisinden hemen sonra istenir; SendInput,
//! UI Automation `Invoke` ya da `SetForegroundWindow` ile Masa'yı öne getirip tıklatan bir ajan belirteç alamaz
//! (düşük seviyeli kanca LLMHF_INJECTED / LLKHF_INJECTED bayrağına bakar).
use std::ffi::c_void;
use std::io::{BufRead, BufReader, Write};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Webview};

use crate::browser::ensure_main_webview;
use crate::daemon::{current_pid, current_port, log};
use crate::dil;
use crate::window_state::main_window;

const MB_OKCANCEL: u32 = 0x1;
const MB_ICONWARNING: u32 = 0x30;
const MB_DEFBUTTON2: u32 = 0x100; // varsayılan düğme İptal: kazara Enter onaylamasın
const MB_SETFOREGROUND: u32 = 0x1_0000;
const MB_TOPMOST: u32 = 0x4_0000;
const IDOK: i32 = 1;
const LABEL_MAX: usize = 200;
/// Onaydan (ya da kopyalama başlarken) önceki bu süre içinde gerçek bir kullanıcı girdisi görülmüş olmalı.
const GENUINE_INPUT_WINDOW_MS: u64 = 5_000;
/// O4: içe aktarım hedefi tam dosya yoludur (daemon KasaPath en çok 1024 karakter).
const TARGET_MAX: usize = 1024;

#[link(name = "user32")]
extern "system" {
    fn MessageBoxW(hwnd: *mut c_void, text: *const u16, caption: *const u16, kind: u32) -> i32;
}

#[link(name = "kernel32")]
extern "system" {
    fn GetNamedPipeServerProcessId(pipe: *mut c_void, pid: *mut u32) -> i32;
}

/// Son GERÇEK kullanıcı girdisinin zamanı (süreç başlangıcından ms + 1; 0 = hiç).
static LAST_GENUINE_MS: AtomicU64 = AtomicU64::new(0);
static GUARD_OK: AtomicBool = AtomicBool::new(false);
/// saha(c): son ENJEKTE (SendInput, ekran klavyesi, makro, uzaktan araç) fare tıklaması/tuşun zamanı (0 = hiç).
static LAST_INJECTED_MS: AtomicU64 = AtomicU64::new(0);
/// saha(c): kanca kurulamadıysa Windows hata kodu (HRESULT; 0 = hata yok ya da henüz denenmedi).
static GUARD_ERR: AtomicU32 = AtomicU32::new(0);
#[cfg(test)]
static EVENTS_SEEN: AtomicU64 = AtomicU64::new(0);
static START: OnceLock<Instant> = OnceLock::new();

fn now_ms() -> u64 {
    START.get_or_init(Instant::now).elapsed().as_millis() as u64 + 1
}

/// `last` (0 = hiç) `now`dan en çok `window` ms önceyse gerçek girdi yakın sayılır.
pub(crate) fn input_recent(last: u64, now: u64, window: u64) -> bool {
    last != 0 && now >= last && now - last <= window
}

/// Girdi olayı gerçek mi: enjekte (aynı ya da düşük bütünlükte süreçten SendInput/mouse_event) bayrakları yok.
pub(crate) fn event_is_genuine(flags: u32, injected_mask: u32) -> bool {
    flags & injected_mask == 0
}

/// saha(c): hassas kasa işleminin neden reddedildiği. Güvenlik kuralı değişmez; yalnız ileti nedeni ayırt eder.
#[derive(Debug, PartialEq, Eq)]
pub(crate) enum InputBlock {
    /// Düşük seviyeli kanca kurulamadı (çoğunlukla antivirüs/EDR engeli); Windows hata kodu.
    Hook(u32),
    /// Son girdi enjekte geldi (ekran klavyesi, makro, uzaktan kumanda aracı ya da ajan).
    Injected,
    /// Uzak masaüstü (RDP) oturumu ve gerçek girdi görülmedi.
    Remote,
    /// Yakın zamanda hiç gerçek girdi yok.
    NoInput,
}

/// Saf karar: `None` = işleme izin. Öncelik: kanca yok > enjekte (gerçekten yeni/eşit) > gerçek girdi > RDP > girdi yok.
pub(crate) fn classify_block(
    guard_ok: bool,
    hook_err: u32,
    last_genuine: u64,
    last_injected: u64,
    now: u64,
    remote: bool,
) -> Option<InputBlock> {
    if !guard_ok {
        return Some(InputBlock::Hook(hook_err));
    }
    if input_recent(last_injected, now, GENUINE_INPUT_WINDOW_MS) && last_injected >= last_genuine {
        return Some(InputBlock::Injected);
    }
    if input_recent(last_genuine, now, GENUINE_INPUT_WINDOW_MS) {
        return None;
    }
    Some(if remote { InputBlock::Remote } else { InputBlock::NoInput })
}

/// Kullanıcı iletisi: `[kasa-girdi:<neden>]` etiketi arayüzün TR/EN metnini seçmesi içindir; ardından Türkçe metin.
pub(crate) fn block_message(b: &InputBlock) -> String {
    match b {
        InputBlock::Hook(code) => {
            let kod = if *code == 0 { String::new() } else { format!(" (Windows hata kodu 0x{code:08X})") };
            format!(
                "[kasa-girdi:kanca] Kasa girdi koruması kurulamadı{kod}: Windows, Purrdesk'in fare/klavye denetimine izin \
                 vermedi. Çoğunlukla antivirüs ya da kurumsal güvenlik yazılımı (EDR) engeller. Güvenlik için hassas kasa \
                 işlemleri kapalı; güvenlik yazılımında Purrdesk'e izin verip Purrdesk'i yeniden başlatın."
            )
        }
        InputBlock::Injected => "[kasa-girdi:enjekte] Son tıklama ya da tuş otomatik (enjekte) girdi olarak geldi: ekran \
             klavyesi, makro, uzaktan kumanda aracı ya da bir ajan olabilir. Güvenlik için kabul edilmez; işlemi \
             fiziksel fare ya da klavyeyle yeniden yapın."
            .into(),
        InputBlock::Remote => "[kasa-girdi:rdp] Uzak masaüstü (RDP) oturumu algılandı ve gerçek fare/klavye girdisi \
             görülmedi. Uzak bağlantıdan gelen girdi gerçek sayılmayabilir; kasa işlemini bilgisayarın başında yapın."
            .into(),
        InputBlock::NoInput => {
            "[kasa-girdi:yok] Bu işlem için fare ya da klavyeyle onay gerekli (otomatik girdi kabul edilmez)".into()
        }
    }
}

#[cfg(windows)]
mod guard {
    use super::*;
    use windows::Win32::Foundation::{LPARAM, LRESULT, WPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{
        CallNextHookEx, GetMessageW, SetWindowsHookExW, KBDLLHOOKSTRUCT, MSG, MSLLHOOKSTRUCT, WH_KEYBOARD_LL,
        WH_MOUSE_LL,
    };

    const LLMHF_INJECTED_MASK: u32 = 0x1 | 0x2; // INJECTED | LOWER_IL_INJECTED
    const LLKHF_INJECTED_MASK: u32 = 0x10 | 0x2;

    fn mark() {
        LAST_GENUINE_MS.store(now_ms(), Ordering::Relaxed);
    }

    fn mark_injected() {
        LAST_INJECTED_MS.store(now_ms(), Ordering::Relaxed);
    }

    /// saha(c): oturum uzak masaüstü (RDP) mi.
    pub(super) fn remote_session() -> bool {
        use windows::Win32::UI::WindowsAndMessaging::{GetSystemMetrics, SM_REMOTESESSION};
        // SAFETY: parametresiz sistem ölçümü okuması.
        unsafe { GetSystemMetrics(SM_REMOTESESSION) != 0 }
    }

    unsafe extern "system" fn mouse_proc(code: i32, w: WPARAM, l: LPARAM) -> LRESULT {
        // Fare tuşları (sol/sağ/orta aşağı-yukarı); hareket sayılmaz
        if code >= 0 && matches!(w.0 as u32, 0x201 | 0x202 | 0x204 | 0x205 | 0x207 | 0x208) && l.0 != 0 {
            // SAFETY: HC_ACTION'da lparam geçerli bir MSLLHOOKSTRUCT'a işaret eder.
            let st = unsafe { &*(l.0 as *const MSLLHOOKSTRUCT) };
            if event_is_genuine(st.flags, LLMHF_INJECTED_MASK) {
                mark();
            } else {
                mark_injected();
            }
        }
        // SAFETY: standart kanca zinciri.
        unsafe { CallNextHookEx(None, code, w, l) }
    }

    unsafe extern "system" fn key_proc(code: i32, w: WPARAM, l: LPARAM) -> LRESULT {
        if code >= 0 && matches!(w.0 as u32, 0x100 | 0x101 | 0x104 | 0x105) && l.0 != 0 {
            // SAFETY: HC_ACTION'da lparam geçerli bir KBDLLHOOKSTRUCT'a işaret eder.
            let st = unsafe { &*(l.0 as *const KBDLLHOOKSTRUCT) };
            #[cfg(test)]
            EVENTS_SEEN.fetch_add(1, Ordering::SeqCst);
            if event_is_genuine(st.flags.0, LLKHF_INJECTED_MASK) {
                mark();
            } else {
                mark_injected();
            }
        }
        // SAFETY: standart kanca zinciri.
        unsafe { CallNextHookEx(None, code, w, l) }
    }

    pub(super) fn start() {
        std::thread::Builder::new()
            .name("kasa-girdi-korumasi".into())
            .spawn(|| {
                // SAFETY: kancalar bu iş parçacığının ileti döngüsünde (aşağıda) çalışır; geri çağrılar kısa ve kilitsiz.
                unsafe {
                    let m = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_proc), None, 0);
                    let k = SetWindowsHookExW(WH_KEYBOARD_LL, Some(key_proc), None, 0);
                    if let Some(e) = m.as_ref().err().or(k.as_ref().err()) {
                        let code = e.code().0 as u32;
                        GUARD_ERR.store(if code == 0 { 1 } else { code }, Ordering::SeqCst);
                        log(&format!(
                            "kasa girdi koruması kurulamadı (0x{code:08X}; AV/EDR engeli olabilir); hassas kasa işlemleri reddedilecek"
                        ));
                        return;
                    }
                    GUARD_OK.store(true, Ordering::SeqCst);
                    let mut msg = MSG::default();
                    while GetMessageW(&mut msg, None, 0, 0).as_bool() {}
                }
            })
            .ok();
    }
}

/// Uygulama açılışında bir kez: gerçek-girdi kancalarını kurar.
pub(crate) fn start_input_guard() {
    START.get_or_init(Instant::now);
    #[cfg(windows)]
    guard::start();
}

fn require_recent_genuine_input() -> Result<(), String> {
    #[cfg(windows)]
    let remote = guard::remote_session();
    #[cfg(not(windows))]
    let remote = false;
    match classify_block(
        GUARD_OK.load(Ordering::SeqCst),
        GUARD_ERR.load(Ordering::SeqCst),
        LAST_GENUINE_MS.load(Ordering::Relaxed),
        LAST_INJECTED_MS.load(Ordering::Relaxed),
        now_ms(),
        remote,
    ) {
        None => Ok(()),
        Some(block) => Err(block_message(&block)),
    }
}

/// O4: sessiz eylem (diyalog yok, gerçek girdi şartı yok): yalnız bu kabuğun ana penceresi görünürken verilir.
/// Kasa açıkken arayüz kendi listesini yenileyebilsin (olay sonrası, arama yazarken); ajan kabuğa ulaşamaz.
pub(crate) fn is_silent(action: &str) -> bool {
    action == "list"
}

/// Bellek tamponunu (şifre/JS betiği) derleyici optimizasyonuyla silinmeyecek biçimde sıfırlar.
pub(crate) fn wipe_string(s: &mut String) {
    // SAFETY: baytlar sıfırla (ASCII NUL, geçerli UTF-8) doldurulur; hemen ardından clear() çağrılır.
    unsafe {
        let bytes = s.as_bytes_mut();
        for b in bytes.iter_mut() {
            std::ptr::write_volatile(b, 0);
        }
    }
    std::sync::atomic::compiler_fence(Ordering::SeqCst);
    s.clear();
}

/// H2: borudan gelen kimlik bilgisi; kapsamdan çıkınca bellekte sıfırlanır.
pub(crate) struct FillSecret {
    pub username: String,
    pub password: String,
    pub site: String,
}

impl Drop for FillSecret {
    fn drop(&mut self) {
        wipe_string(&mut self.username);
        wipe_string(&mut self.password);
    }
}

/// H2: bir sitede ilk doldurmada gösterilecek yerel Windows onay penceresi metni.
/// Punycode/ASCII alan adı açıkça görünür; kardeş alt alan adında hem kayıt hem sayfa alanı ayrı satırlarda yazılır.
pub(crate) fn dialog_fill_text(english: bool, page_host: &str, entry_host: &str, label: &str) -> String {
    let ph = clean_label(page_host);
    let eh = clean_label(entry_host);
    let lbl = clean_label(label);
    let mut msg = match (english, lbl.is_empty()) {
        (false, true) => format!("{ph} sayfasındaki giriş formuna kasadan şifre doldurulsun mu?"),
        (false, false) => format!("{ph} sayfasındaki giriş formuna \"{lbl}\" kaydının şifresi doldurulsun mu?"),
        (true, true) => format!("Fill a password from the password safe into the sign-in form on {ph}?"),
        (true, false) => format!("Fill the password of \"{lbl}\" into the sign-in form on {ph}?"),
    };
    if !eh.is_empty() && eh != ph {
        let (entry, page) = if english { ("Saved site", "Open page") } else { ("Kayıt alanı", "Açık sayfa") };
        msg.push_str(&format!("\n\n{entry}: {eh}\n{page}: {ph}"));
    }
    msg.push_str(dil::pick(
        english,
        "\n\nŞifre yalnız bu sayfanın üst çerçevesindeki şifre alanına yazılır; ajana verilmez. Purrdesk kapanana kadar bu sitede yeniden sorulmaz.",
        "\n\nThe password is written only into the password field in this page's top frame; it is not given to the agent. You won't be asked again on this site until Purrdesk closes.",
    ));
    msg.push_str(dialog_foot(english));
    msg
}

fn dialog_foot(english: bool) -> &'static str {
    dil::pick(
        english,
        "\n\nBu isteği siz başlatmadıysanız (örneğin bir ajan ya da betik) İptal'e basın.",
        "\n\nIf you did not start this request (for example, an agent or a script did), press Cancel.",
    )
}

/// Eylem başına onay penceresi metni; `None`: pencere sorulmaz (kopyalama: ana pencere odakta olmalı; list: sessiz).
pub(crate) fn dialog_text(english: bool, action: &str, label: &str) -> Result<Option<String>, String> {
    let body = match (action, english) {
        ("copy" | "list", _) => return Ok(None),
        ("import", false) => format!(
            "\"{label}\" dosyası kasaya içe aktarılsın mı?\n\nİçe aktarılan kayıtlar kasaya eklenir; sonra tek tek silinebilir."
        ),
        ("import", true) => format!(
            "Import the file \"{label}\" into the password safe?\n\nImported entries are added to the password safe; you can delete them one by one later."
        ),
        ("approve", false) => format!(
            "{label} için kasadaki şifre kopyalanabilsin mi?\n\nBu onay bu site için kalıcıdır; Ayarlar > Kasa'dan geri alınabilir."
        ),
        ("approve", true) => format!(
            "{label}: allow copying the password safe entry for this site?\n\nThis approval is permanent for this site; you can revoke it in Settings > Password safe."
        ),
        ("unlock_remembered", false) => "Kasa bu PC'de hatırlanan kilitle parolasız açılsın mı?".into(),
        ("unlock_remembered", true) => "Unlock the password safe without a password, using the lock remembered on this PC?".into(),
        ("settings", false) => format!("Kasa ayarları değişsin mi?\n\n{label}"),
        ("settings", true) => format!("Change the password safe settings?\n\n{label}"),
        ("delete", false) => format!("\"{label}\" kaydı kasadan kalıcı olarak silinsin mi?"),
        ("delete", true) => format!("Permanently delete \"{label}\" from the password safe?"),
        ("setup", false) => "Bu bilgisayarda yeni bir Purrdesk kasası kurulsun mu?".into(),
        ("setup", true) => "Set up a new Purrdesk password safe on this PC?".into(),
        _ => return Err("bilinmeyen kasa eylemi".into()),
    };
    Ok(Some(body + dialog_foot(english)))
}

/// Arayüzden gelen etiket: denetim karakterleri atılır, uzunluk sınırlanır (onay penceresinde yanıltıcı satır olmasın).
pub(crate) fn clean_label(raw: &str) -> String {
    // Denetim 2: yön geçersiz kılma (RLO vb.), sıfır genişlikli ve BOM karakterleri de atılır (görünen metin sahtelenmesin)
    let keep = |c: &char| !c.is_control() && !is_invisible_format(*c);
    let mut s: String = raw.chars().filter(keep).take(LABEL_MAX).collect();
    if raw.chars().filter(keep).count() > LABEL_MAX {
        s.push('…');
    }
    s
}

fn is_invisible_format(c: char) -> bool {
    matches!(c as u32, 0x200B..=0x200F | 0x202A..=0x202E | 0x2060..=0x2064 | 0x2066..=0x2069 | 0xFEFF | 0x061C | 0x180E)
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

fn confirm(owner: *mut c_void, text: &str) -> bool {
    let (t, c) = (wide(text), wide(dil::pick(dil::is_english(), "Purrdesk kasası", "Purrdesk password safe")));
    // SAFETY: metinler NUL sonlu ve çağrı boyunca yaşıyor; owner geçerli bir pencere ya da null.
    unsafe {
        MessageBoxW(owner, t.as_ptr(), c.as_ptr(), MB_OKCANCEL | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST)
            == IDOK
    }
}

pub(crate) fn pipe_name(port: u16) -> String {
    format!(r"\\.\pipe\masa-kasa-onay-{port}")
}

/// Borunun sunucu süreci pid'i (Windows `GetNamedPipeServerProcessId`); alınamazsa None.
fn pipe_server_pid(f: &std::fs::File) -> Option<u32> {
    use std::os::windows::io::AsRawHandle;
    let mut pid = 0u32;
    // SAFETY: tanıtıcı `f` yaşadıkça geçerli; çıktı yerel değişkene yazılır.
    (unsafe { GetNamedPipeServerProcessId(f.as_raw_handle(), &mut pid) } != 0 && pid != 0).then_some(pid)
}

/// Açılan boru bağlı daemon'un mu? Değilse istek yazılmadan reddedilir (borunun adı tahmin edilebilir).
fn ensure_daemon_pipe(f: &std::fs::File, expected: Option<u32>) -> Result<(), String> {
    match (pipe_server_pid(f), expected) {
        (Some(got), Some(want)) if got == want => Ok(()),
        _ => {
            log("kasa onay borusu bağlı daemon sürecine ait değil; istek gönderilmedi");
            Err("daemon onay kanalı doğrulanamadı; Purrdesk'i yeniden başlatmayı deneyin".into())
        }
    }
}

/// Daemon borusundan H2 doldurma sırrını ister. Ham yanıt satırı ayrıştırmadan hemen sonra sıfırlanır.
fn request_fill(port: u16, entry_id: &str, page_url: &str) -> Result<FillSecret, String> {
    let req = serde_json::json!({ "action": "fill", "entry_id": entry_id, "page_url": page_url }).to_string() + "\n";
    let mut last = String::new();
    for _ in 0..40 {
        match std::fs::OpenOptions::new().read(true).write(true).open(pipe_name(port)) {
            Ok(mut f) => {
                ensure_daemon_pipe(&f, current_pid())?;
                f.write_all(req.as_bytes()).map_err(|e| e.to_string())?;
                let mut line = String::new();
                BufReader::new(f).read_line(&mut line).map_err(|e| e.to_string())?;
                let parsed: Result<serde_json::Value, _> = serde_json::from_str(line.trim());
                wipe_string(&mut line);
                let v = parsed.map_err(|_| "daemon onay kanalı yanıt vermedi".to_string())?;
                if let Some(err) = v["error"].as_str() {
                    return Err(err.to_string());
                }
                let password = v["password"].as_str().map(String::from).ok_or_else(|| "daemon doldurma reddetti".to_string())?;
                let username = v["username"].as_str().unwrap_or("").to_string();
                let site = v["site"].as_str().unwrap_or("").to_string();
                return Ok(FillSecret { username, password, site });
            }
            Err(e) => {
                last = e.to_string();
                std::thread::sleep(Duration::from_millis(50));
            }
        }
    }
    Err(format!("daemon onay kanalına ulaşılamadı ({last}); Purrdesk'i yeniden başlatmayı deneyin"))
}

/// Bu açılışta onaylanmış (kayıt, site) çiftleri; yalnız bellekte, Purrdesk kapanınca biter (Cebrail, 31.12.2026: şifre
/// girilirken her seferinde sorulmasın). Site tam kaynaktır (https + alan adı + kapı): benzer ya da alt alan adı sayılmaz.
static APPROVED_FILLS: std::sync::Mutex<Vec<(String, String)>> = std::sync::Mutex::new(Vec::new());

pub(crate) fn fill_approved(entry_id: &str, origin: &str) -> bool {
    APPROVED_FILLS.lock().map(|v| v.iter().any(|(e, o)| e == entry_id && o == origin)).unwrap_or(false)
}

pub(crate) fn approve_fill(entry_id: &str, origin: &str) {
    if fill_approved(entry_id, origin) {
        return;
    }
    if let Ok(mut v) = APPROVED_FILLS.lock() {
        v.push((entry_id.into(), origin.into()));
    }
}

/// H2: sitede ilk doldurmada yerel onay penceresi + gerçek girdi doğrulaması (K1) + borudan doğrudan sır teslimi.
/// `quiet`: yalnız daha önce onaylanmışsa doldurur, pencere açmaz.
pub(crate) fn confirm_and_fetch_fill(
    app: &AppHandle,
    entry_id: &str,
    page_url: &str,
    (origin, page_host): (&str, &str),
    entry_host: &str,
    label: &str,
    quiet: bool,
) -> Result<Option<FillSecret>, String> {
    if fill_approved(entry_id, origin) {
        let port = current_port().ok_or("daemon bağlı değil; Purrdesk'i yeniden başlatmayı deneyin")?;
        return request_fill(port, entry_id, page_url).map(Some);
    }
    if quiet {
        return Ok(None);
    }
    let w = main_window(app).ok_or("ana pencere yok")?;
    if !(w.is_visible().unwrap_or(false) && w.is_focused().unwrap_or(false)) {
        return Err("Purrdesk penceresi önde değil; işlemi pencereden yeniden başlatın".into());
    }
    let port = current_port().ok_or("daemon bağlı değil; Purrdesk'i yeniden başlatmayı deneyin")?;
    let owner = w.hwnd().map(|h| h.0 as usize).unwrap_or(0);
    let text = dialog_fill_text(dil::is_english(), page_host, entry_host, label);
    if !confirm(owner as *mut c_void, &text) {
        log("kasa doldurma onayı iptal edildi");
        return Ok(None);
    }
    require_recent_genuine_input()?;
    let secret = request_fill(port, entry_id, page_url)?;
    approve_fill(entry_id, origin);
    Ok(Some(secret))
}

/// Daemon borusundan belirteç ister. Boru meşgulse kısa aralıklarla yeniden dener.
fn request_grant(port: u16, action: &str, target: &str) -> Result<String, String> {
    let req = serde_json::json!({ "action": action, "target": target }).to_string() + "\n";
    let mut last = String::new();
    for _ in 0..40 {
        match std::fs::OpenOptions::new().read(true).write(true).open(pipe_name(port)) {
            Ok(mut f) => {
                ensure_daemon_pipe(&f, current_pid())?;
                f.write_all(req.as_bytes()).map_err(|e| e.to_string())?;
                let mut line = String::new();
                BufReader::new(f).read_line(&mut line).map_err(|e| e.to_string())?;
                let v: serde_json::Value =
                    serde_json::from_str(line.trim()).map_err(|_| "daemon onay kanalı yanıt vermedi".to_string())?;
                return v["grant"].as_str().map(String::from).ok_or_else(|| "daemon onayı reddetti".to_string());
            }
            Err(e) => {
                last = e.to_string();
                std::thread::sleep(Duration::from_millis(50));
            }
        }
    }
    Err(format!("daemon onay kanalına ulaşılamadı ({last}); Purrdesk'i yeniden başlatmayı deneyin"))
}

/// Arayüz: kasa hassas komutundan önce çağırır. Dönen: belirteç; kullanıcı iptal ettiyse `None`.
#[tauri::command]
pub(crate) async fn kasa_onay(
    caller: Webview,
    app: AppHandle,
    action: String,
    target: String,
    label: String,
) -> Result<Option<String>, String> {
    ensure_main_webview(caller.label())?;
    if target.chars().count() > TARGET_MAX {
        return Err("hedef çok uzun".into());
    }
    let text = dialog_text(dil::is_english(), &action, &clean_label(&label))?;
    let w = main_window(&app).ok_or("ana pencere yok")?;
    let port = current_port().ok_or("daemon bağlı değil; Purrdesk'i yeniden başlatmayı deneyin")?;
    if is_silent(&action) {
        // O4 list: yalnız kendi ana penceremiz görünürken (simge durumundayken arka planda dizin istenmez)
        if !w.is_visible().unwrap_or(false) || w.is_minimized().unwrap_or(true) {
            return Err("Purrdesk penceresi görünür değil".into());
        }
        return tauri::async_runtime::spawn_blocking(move || request_grant(port, &action, &target).map(Some))
            .await
            .map_err(|e| e.to_string())?;
    }
    if !(w.is_visible().unwrap_or(false) && w.is_focused().unwrap_or(false)) {
        return Err("Purrdesk penceresi önde değil; işlemi pencereden yeniden başlatın".into());
    }
    let owner = w.hwnd().map(|h| h.0 as usize).unwrap_or(0);
    if text.is_none() {
        require_recent_genuine_input()?; // kopyalama: diyalog yok, tıklama gerçek olmalı
    }
    tauri::async_runtime::spawn_blocking(move || {
        if let Some(text) = text {
            if !confirm(owner as *mut c_void, &text) {
                log(&format!("kasa onayı iptal edildi ({action})"));
                return Ok(None);
            }
            require_recent_genuine_input()?; // onay düğmesine gerçek tıklama/tuş: UIA BM_CLICK ve SendInput geçmez
        }
        request_grant(port, &action, &target).map(Some)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateNamedPipeW(
            name: *const u16,
            open_mode: u32,
            pipe_mode: u32,
            max_instances: u32,
            out_size: u32,
            in_size: u32,
            timeout: u32,
            sa: *mut c_void,
        ) -> *mut c_void;
        fn CloseHandle(h: *mut c_void) -> i32;
    }

    #[test]
    fn kasa_onayi_yalniz_ayni_kayit_ve_ayni_kaynakta_hatirlanir() {
        assert!(!fill_approved("a1", "https://giris.ornek.com"));
        approve_fill("a1", "https://giris.ornek.com");
        assert!(fill_approved("a1", "https://giris.ornek.com"));
        assert!(!fill_approved("a2", "https://giris.ornek.com"), "başka kayıt sorulur");
        for other in ["http://giris.ornek.com", "https://ornek.com", "https://giris.ornek.com:8443", "https://giris.ornek.com.sahte.net"] {
            assert!(!fill_approved("a1", other), "{other} sorulmalı");
        }
    }

    #[test]
    fn boru_sunucusu_bagli_daemon_degilse_istek_gonderilmez() {
        // Aynı adlı boruyu önceden açan süreç (burada test süreci) beklenen daemon pid'i değilse reddedilir.
        let name = format!(r"\\.\pipe\masa-kasa-onay-test-{}", std::process::id());
        // SAFETY: ad NUL sonlu; PIPE_ACCESS_DUPLEX, bayt kipi, 1 örnek; tanıtıcı testin sonunda kapatılır.
        let server = unsafe { CreateNamedPipeW(wide(&name).as_ptr(), 0x3, 0, 1, 512, 512, 0, std::ptr::null_mut()) };
        assert!(!server.is_null() && server as isize != -1);
        let f = std::fs::OpenOptions::new().read(true).write(true).open(&name).unwrap();
        let me = std::process::id();
        assert_eq!(pipe_server_pid(&f), Some(me));
        assert!(ensure_daemon_pipe(&f, Some(me)).is_ok());
        assert!(ensure_daemon_pipe(&f, Some(me + 4)).is_err(), "başka süreç");
        assert!(ensure_daemon_pipe(&f, None).is_err(), "daemon pid'i bilinmiyor");
        drop(f);
        // SAFETY: CreateNamedPipeW'nin döndürdüğü geçerli tanıtıcı.
        unsafe { CloseHandle(server) };
    }

    #[test]
    fn eylem_metinleri_ve_bilinmeyen_eylem() {
        assert_eq!(dialog_text(false, "copy", "x").unwrap(), None);
        assert_eq!(dialog_text(false, "list", "").unwrap(), None);
        assert!(is_silent("list") && !is_silent("copy") && !is_silent("import"));
        assert!(dialog_text(false, "import", "bw dışa aktarım.json").unwrap().unwrap().contains("bw dışa aktarım.json"));
        for a in ["approve", "unlock_remembered", "settings", "delete", "setup", "import"] {
            let t = dialog_text(false, a, "ornek.com").unwrap().unwrap();
            assert!(t.contains("İptal"), "{a}: {t}");
        }
        assert!(dialog_text(false, "approve", "ornek.com").unwrap().unwrap().starts_with("ornek.com"));
        assert!(dialog_text(false, "kasa.list", "").is_err());
        assert!(dialog_text(false, "", "").is_err());
    }

    #[test]
    fn ingilizce_onay_metinleri_ayni_bilgiyi_tasir() {
        for a in ["approve", "unlock_remembered", "settings", "delete", "setup", "import"] {
            let t = dialog_text(true, a, "ornek.com").unwrap().unwrap();
            assert!(t.contains("press Cancel") && !t.contains("İptal"), "{a}: {t}");
            let etiketli = dialog_text(false, a, "ornek.com").unwrap().unwrap().contains("ornek.com");
            assert_eq!(t.contains("ornek.com"), etiketli, "{a}");
        }
        assert_eq!(dialog_text(true, "copy", "x").unwrap(), None);
        assert!(dialog_text(true, "yok", "").is_err());
        let t = dialog_fill_text(true, "b.ornek.com", "a.ornek.com", "GitHub");
        assert!(t.contains("Saved site: a.ornek.com\nOpen page: b.ornek.com") && t.contains("\"GitHub\""), "{t}");
    }

    #[test]
    fn etiket_denetim_karakteri_ve_uzunluk() {
        assert_eq!(clean_label("a\r\nb\u{0}c\u{1b}[31m"), "abc[31m");
        let long = "ş".repeat(500);
        let c = clean_label(&long);
        assert_eq!(c.chars().count(), LABEL_MAX + 1);
        assert!(c.ends_with('…'));
    }

    #[test]
    fn etiket_yon_gecersiz_kilma_ve_sifir_genislik_atilir() {
        assert_eq!(clean_label("a\u{202e}b\u{200b}c\u{feff}d\u{2066}e"), "abcde");
    }

    #[test]
    fn gercek_girdi_penceresi() {
        assert!(!input_recent(0, 10_000, 5_000)); // hiç girdi yok
        assert!(input_recent(6_000, 10_000, 5_000));
        assert!(input_recent(5_000, 10_000, 5_000));
        assert!(!input_recent(4_999, 10_000, 5_000)); // çok eski
        assert!(!input_recent(11_000, 10_000, 5_000)); // gelecekteki zaman damgası kabul edilmez
    }

    #[test]
    fn enjekte_girdi_gercek_sayilmaz() {
        assert!(event_is_genuine(0, 0x1 | 0x2));
        assert!(!event_is_genuine(0x1, 0x1 | 0x2)); // LLMHF_INJECTED
        assert!(!event_is_genuine(0x2, 0x1 | 0x2)); // LLMHF_LOWER_IL_INJECTED
        assert!(!event_is_genuine(0x10, 0x10 | 0x2)); // LLKHF_INJECTED
    }

    #[test]
    fn girdi_yokken_ve_sendinput_ile_hassas_islem_reddedilir() {
        assert!(require_recent_genuine_input().is_err());
        #[cfg(windows)]
        {
            use windows::Win32::UI::Input::KeyboardAndMouse::{
                SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYBD_EVENT_FLAGS, KEYEVENTF_KEYUP, VIRTUAL_KEY,
            };
            start_input_guard();
            for _ in 0..40 {
                if GUARD_OK.load(Ordering::SeqCst) {
                    break;
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            if !GUARD_OK.load(Ordering::SeqCst) {
                return; // masaüstü oturumu olmayan ortam (CI): kanca kurulamaz, işlem zaten reddedilir
            }
            let key = |flags: KEYBD_EVENT_FLAGS| INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: VIRTUAL_KEY(0x87), dwFlags: flags, ..Default::default() } },
            };
            let inputs = [key(KEYBD_EVENT_FLAGS(0)), key(KEYEVENTF_KEYUP)]; // VK_F24: zararsız
            // SAFETY: geçerli INPUT dizisi ve doğru boyut.
            let sent = unsafe { SendInput(&inputs, std::mem::size_of::<INPUT>() as i32) };
            for _ in 0..100 {
                if sent == 0 || EVENTS_SEEN.load(Ordering::SeqCst) > 0 {
                    break;
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            if sent == 0 {
                return; // SendInput engelli oturum (kilitli masaüstü): enjeksiyon yapılamadı, denenecek bir şey yok
            }
            assert!(EVENTS_SEEN.load(Ordering::SeqCst) > 0, "kanca olayı görmedi (koruma etkisiz)");
            assert_eq!(LAST_GENUINE_MS.load(Ordering::Relaxed), 0, "SendInput gerçek girdi sayıldı");
            assert!(require_recent_genuine_input().is_err());
        }
    }

    #[test]
    fn saha_c_red_nedeni_ayirt_edilir_guvenlik_gevsemez() {
        let w = GENUINE_INPUT_WINDOW_MS;
        // Kanca yoksa gerçek girdi olsa bile reddedilir (güvenlik gevşemez); kod iletide görünür.
        assert_eq!(classify_block(false, 0x8007_0005, 100, 0, 200, false), Some(InputBlock::Hook(0x8007_0005)));
        assert!(block_message(&InputBlock::Hook(0x8007_0005)).contains("0x80070005"));
        assert!(block_message(&InputBlock::Hook(0)).starts_with("[kasa-girdi:kanca]"));
        // B-01: enjekte girdi gerçek girdiden sonra veya aynı anda geldiyse reddedilir.
        let now = 10_000u64;
        assert_eq!(classify_block(true, 0, now - 1_000, now, now, false), Some(InputBlock::Injected));
        // Enjekte >= gerçek (eski 612): enjekte daha yeni olduğu için reddedilir.
        assert_eq!(classify_block(true, 0, 100, 150, 200, true), Some(InputBlock::Injected));
        // Gerçek girdi enjekte'den daha yeniyse izin verilir.
        assert_eq!(classify_block(true, 0, 150, 100, 200, true), None);
        // Yalnız enjekte girdi: enjekte nedeni (RDP'den önce gelir).
        assert_eq!(classify_block(true, 0, 0, 150, 200, true), Some(InputBlock::Injected));
        // Eski enjekte + RDP: RDP nedeni.
        assert_eq!(classify_block(true, 0, 0, 1, 2 + w, true), Some(InputBlock::Remote));
        assert_eq!(classify_block(true, 0, 0, 0, 200, false), Some(InputBlock::NoInput));
        for b in [InputBlock::Injected, InputBlock::Remote, InputBlock::NoInput] {
            assert!(block_message(&b).starts_with("[kasa-girdi:"), "{b:?}");
        }
    }

    #[test]
    fn boru_adi_porta_bagli() {
        assert_eq!(pipe_name(8770), r"\\.\pipe\masa-kasa-onay-8770");
    }

    #[test]
    fn boru_yoksa_net_hata() {
        let err = request_grant(1, "copy", "x").unwrap_err();
        assert!(err.contains("ulaşılamadı"), "{err}");
        let err2 = request_fill(1, "deadbeef", "https://example.com").err().unwrap();
        assert!(err2.contains("ulaşılamadı"), "{err2}");
    }

    #[test]
    fn h2_doldurma_onay_metni_punycode_alt_alan_ve_bidi_temizler() {
        let t = dialog_fill_text(false, "b.ornek.com", "a.ornek.com", "GitHub\u{202e}sahte");
        assert!(t.contains("b.ornek.com") && t.contains("a.ornek.com"), "{t}");
        assert!(t.contains("GitHubsahte") && !t.contains('\u{202e}'), "{t}");
        assert!(t.contains("İptal"), "{t}");
        let puny = dialog_fill_text(false, "xn--pple-43d.com", "xn--pple-43d.com", "Apple");
        assert!(puny.contains("xn--pple-43d.com"), "{puny}");
        assert!(!puny.contains("Kayıt alanı:"), "aynı alan adında ikinci satır gerekmez: {puny}");
    }

    #[test]
    fn h2_wipe_string_sifirlar() {
        let mut s = String::from("CokGizliParola123!");
        wipe_string(&mut s);
        assert!(s.is_empty());
    }
}
