//! Tauri v2 otomatik güncelleme (minisign + GitHub Releases latest.json).
//!
//! - Özel anahtar ASLA depoya girmez (yalnız CI secret `TAURI_SIGNING_PRIVATE_KEY`).
//! - Açık anahtar (`pubkey`) ve uç noktalar `tauri.conf.json` -> `plugins.updater` altındadır.
//! - Tüm komutlar G2 kuralıyla yalnız `"main"` görünümünden çağrılabilir.
//! - Kurulumdan önce indirilen paket doğrulanır; yalnız doğrulama geçince Masa'nın Python daemon
//!   süreci güvenle durdurulur (U2 NSIS `PREINSTALL`/`POSTINSTALL` korumalı güncellemesiyle uyumlu).

use std::ffi::c_void;
use std::path::{Component, Path, PathBuf};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Url, Webview};
use tauri_plugin_updater::UpdaterExt;

use crate::browser::ensure_main_webview;
use crate::daemon::{env, log};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Channel {
    Stable,
    Preview,
}

impl Channel {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::Stable => "stable",
            Self::Preview => "preview",
        }
    }
}

pub(crate) fn parse_channel(raw: Option<&str>) -> Result<Channel, String> {
    match raw.map(str::trim).filter(|s| !s.is_empty()) {
        None | Some("stable") => Ok(Channel::Stable),
        Some("preview") => Ok(Channel::Preview),
        Some(other) => Err(format!("geçersiz güncelleme kanalı: {other}")),
    }
}

#[derive(Debug, Clone, Serialize)]
pub(crate) struct UpdateCheckResult {
    pub(crate) configured: bool,
    pub(crate) available: bool,
    pub(crate) current_version: String,
    pub(crate) version: Option<String>,
    pub(crate) date: Option<String>,
    pub(crate) body: Option<String>,
    pub(crate) channel: String,
    pub(crate) reason: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub(crate) struct UpdateInstallResult {
    pub(crate) installed: bool,
    pub(crate) version: Option<String>,
    pub(crate) daemon_stopped: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct UpdaterSettings {
    pub(crate) pubkey: String,
    pub(crate) endpoints: Vec<String>,
}

fn read_settings(app: &AppHandle) -> UpdaterSettings {
    let val = app.config().plugins.0.get("updater");
    let pubkey = val
        .and_then(|v| v.get("pubkey"))
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let endpoints = val
        .and_then(|v| v.get("endpoints"))
        .and_then(|v| v.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|v| v.as_str().map(|s| s.trim().to_string()))
                .filter(|s| !s.is_empty())
                .collect()
        })
        .unwrap_or_default();
    UpdaterSettings { pubkey, endpoints }
}

/// Minisign açık anahtarı tanımlı ve yer tutucu değil mi?
pub(crate) fn is_valid_pubkey(pubkey: &str) -> bool {
    let trimmed = pubkey.trim();
    if trimmed.len() < 40 {
        return false;
    }
    let upper = trimmed.to_ascii_uppercase();
    for bad in ["OWNER", "PLACEHOLDER", "REPLACE", "CHANGEME", "TODO", "ENCRYPTED SECRET KEY"] {
        if upper.contains(bad) {
            return false;
        }
    }
    // Minisign açık anahtarı ya doğrudan base64 ya da "untrusted comment:" başlıklı çok satırlı bloktur.
    if trimmed.starts_with("untrusted comment:") {
        let mut lines = trimmed.lines();
        let _ = lines.next();
        return lines.next().is_some_and(|k| k.trim().len() >= 40 && k.trim().starts_with("RW"));
    }
    trimmed
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '/' | '=' | '\n' | '\r'))
}

/// Güncelleme manifest adresi yalnız HTTPS ve gerçek genel alan adı olabilir.
pub(crate) fn validate_endpoint(raw: &str) -> Result<Url, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err("güncelleme adresi boş".into());
    }
    if trimmed.contains("/OWNER/") || trimmed.contains("PLACEHOLDER") {
        return Err("güncelleme adresi yer tutucu içeriyor".into());
    }
    let parsed = Url::parse(trimmed).map_err(|_| "geçersiz güncelleme adresi".to_string())?;
    if parsed.scheme() != "https" {
        return Err("güncelleme adresi yalnız https:// olabilir".into());
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err("güncelleme adresinde kimlik bilgisi olamaz".into());
    }
    let host = parsed.host_str().unwrap_or("").to_ascii_lowercase();
    if host.is_empty() || host == "localhost" || host.ends_with(".localhost") || host.ends_with(".local") {
        return Err("güncelleme adresi yerel makine olamaz".into());
    }
    if host.parse::<std::net::IpAddr>().is_ok() {
        return Err("güncelleme adresi doğrudan IP olamaz".into());
    }
    Ok(parsed)
}

/// Kanala göre güncelleme manifest URL'sini seçer.
/// Preview kanalı için ikinci uç nokta tanımlıysa onu kullanır; yoksa `releases/latest/download/latest.json`
/// adresinden `releases/download/preview/latest.json` türetir.
pub(crate) fn resolve_endpoint(endpoints: &[String], channel: Channel) -> Result<Url, String> {
    let raw = match channel {
        Channel::Stable => endpoints.first().ok_or_else(|| "güncelleme adresi tanımlı değil".to_string())?.clone(),
        Channel::Preview => {
            if let Some(second) = endpoints.get(1) {
                second.clone()
            } else {
                let base = endpoints.first().ok_or_else(|| "güncelleme adresi tanımlı değil".to_string())?;
                if base.contains("/releases/latest/download/") {
                    base.replace("/releases/latest/download/", "/releases/download/preview/")
                } else {
                    return Err("önizleme kanalı için ayrı manifest adresi tanımlı değil".into());
                }
            }
        }
    };
    validate_endpoint(&raw)
}

pub(crate) fn is_configured(settings: &UpdaterSettings, channel: Channel) -> bool {
    is_valid_pubkey(&settings.pubkey) && resolve_endpoint(&settings.endpoints, channel).is_ok()
}

// ---------------------------------------------------------------- Python daemon güvenli durdurma

fn normalize_path(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in path.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// Verilen çalıştırılabilir dosya yolu gerçekten bu Masa kurulumunun Python daemon'ı mı?
pub(crate) fn is_masa_daemon_exe(exe_path: &Path, masa_root: &Path) -> bool {
    let exe_norm = normalize_path(exe_path);
    let root_norm = normalize_path(masa_root);
    let exe_s = exe_norm.to_string_lossy().replace('/', "\\").to_ascii_lowercase();
    let root_s = root_norm
        .to_string_lossy()
        .replace('/', "\\")
        .trim_end_matches('\\')
        .to_ascii_lowercase();
    if root_s.len() <= 3 {
        return false;
    }
    let allowed = [
        format!("{root_s}\\.venv\\scripts\\python.exe"),
        format!("{root_s}\\.venv\\scripts\\pythonw.exe"),
        format!("{root_s}\\runtime\\python\\python.exe"),
        format!("{root_s}\\runtime\\python\\pythonw.exe"),
    ];
    allowed.iter().any(|p| p == &exe_s)
}

#[cfg(windows)]
mod win_proc {
    use super::*;

    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    const PROCESS_TERMINATE: u32 = 0x0001;
    const SYNCHRONIZE: u32 = 0x0010_0000;
    const STILL_ACTIVE: u32 = 259;

    #[link(name = "kernel32")]
    extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> *mut c_void;
        fn QueryFullProcessImageNameW(process: *mut c_void, flags: u32, buf: *mut u16, size: *mut u32) -> i32;
        fn GetExitCodeProcess(process: *mut c_void, code: *mut u32) -> i32;
        fn TerminateProcess(process: *mut c_void, exit_code: u32) -> i32;
        fn WaitForSingleObject(handle: *mut c_void, ms: u32) -> u32;
        fn CloseHandle(handle: *mut c_void) -> i32;
    }

    pub(super) fn stop_verified_pid(pid: u32, masa_root: &Path, wait_ms: u32) -> bool {
        if pid == 0 || pid == std::process::id() {
            return false;
        }
        // SAFETY: tanıtıcı yalnız bu kapsamda açılır, yol doğrulanır, kapatılır.
        unsafe {
            let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE, 0, pid);
            if h.is_null() {
                return false;
            }
            let mut code = 0u32;
            let alive = GetExitCodeProcess(h, &mut code) != 0 && code == STILL_ACTIVE;
            if !alive {
                CloseHandle(h);
                return false;
            }
            let mut buf = vec![0u16; 1024];
            let mut len = buf.len() as u32;
            let got = QueryFullProcessImageNameW(h, 0, buf.as_mut_ptr(), &mut len) != 0 && len > 0;
            if !got {
                CloseHandle(h);
                return false;
            }
            let exe = PathBuf::from(String::from_utf16_lossy(&buf[..len as usize]));
            if !is_masa_daemon_exe(&exe, masa_root) {
                CloseHandle(h);
                return false;
            }
            let ok = TerminateProcess(h, 0) != 0;
            if ok {
                let _ = WaitForSingleObject(h, wait_ms);
            }
            CloseHandle(h);
            ok
        }
    }
}

/// Güncelleme kurulumu (NSIS) başlamadan önce bu Masa kurulumuna ait Python daemon sürecini durdurur.
/// Yalnız `daemon.json`'daki PID'in exe yolu kurulum kökü altındaysa sonlandırır; token loglanmaz.
pub(crate) fn stop_daemon_for_update() -> bool {
    #[derive(Deserialize)]
    struct Recorded {
        pid: Option<u32>,
    }
    let Ok(e) = env() else { return false };
    let pid = std::fs::read_to_string(e.data.join("runtime/daemon.json"))
        .ok()
        .and_then(|t| serde_json::from_str::<Recorded>(&t).ok())
        .and_then(|r| r.pid);
    let Some(pid) = pid else { return false };
    #[cfg(windows)]
    {
        let stopped = win_proc::stop_verified_pid(pid, &e.root, 5_000);
        if stopped {
            log(&format!("güncelleme öncesi daemon durduruldu pid={pid}"));
        }
        stopped
    }
    #[cfg(not(windows))]
    {
        let _ = pid;
        false
    }
}

// ---------------------------------------------------------------- Tauri komutları

const UPDATER_DISABLED_MSG: &str = "Güncelleme denetimi bu önizlemede kapalı.";

#[tauri::command]
pub(crate) async fn updater_check(
    caller: Webview,
    app: AppHandle,
    channel: Option<String>,
) -> Result<UpdateCheckResult, String> {
    ensure_main_webview(caller.label())?;
    let ch = parse_channel(channel.as_deref())?;
    let current = app.package_info().version.to_string();
    let settings = read_settings(&app);

    if !is_configured(&settings, ch) {
        return Ok(UpdateCheckResult {
            configured: false,
            available: false,
            current_version: current,
            version: None,
            date: None,
            body: None,
            channel: ch.as_str().into(),
            reason: Some(UPDATER_DISABLED_MSG.into()),
        });
    }

    let endpoint = resolve_endpoint(&settings.endpoints, ch)?;
    let updater = app
        .updater_builder()
        .pubkey(settings.pubkey)
        .endpoints(vec![endpoint])
        .map_err(|e| format!("güncelleyici adresi ayarlanamadı: {e}"))?
        .build()
        .map_err(|e| format!("güncelleyici başlatılamadı: {e}"))?;

    match updater.check().await {
        Ok(Some(update)) => Ok(UpdateCheckResult {
            configured: true,
            available: true,
            current_version: current,
            version: Some(update.version),
            date: update.date.map(|d| d.to_string()),
            body: update.body,
            channel: ch.as_str().into(),
            reason: None,
        }),
        Ok(None) => Ok(UpdateCheckResult {
            configured: true,
            available: false,
            current_version: current,
            version: None,
            date: None,
            body: None,
            channel: ch.as_str().into(),
            reason: None,
        }),
        Err(e) => {
            log(&format!("güncelleme denetimi başarısız: {e}"));
            Err(format!("Güncelleme denetlenemedi: {e}"))
        }
    }
}

#[tauri::command]
pub(crate) async fn updater_install(
    caller: Webview,
    app: AppHandle,
    channel: Option<String>,
) -> Result<UpdateInstallResult, String> {
    ensure_main_webview(caller.label())?;
    let ch = parse_channel(channel.as_deref())?;
    let settings = read_settings(&app);

    if !is_configured(&settings, ch) {
        return Err(UPDATER_DISABLED_MSG.into());
    }

    let endpoint = resolve_endpoint(&settings.endpoints, ch)?;
    let updater = app
        .updater_builder()
        .pubkey(settings.pubkey)
        .endpoints(vec![endpoint])
        .map_err(|e| format!("güncelleyici adresi ayarlanamadı: {e}"))?
        .build()
        .map_err(|e| format!("güncelleyici başlatılamadı: {e}"))?;

    let Some(update) = updater
        .check()
        .await
        .map_err(|e| format!("Güncelleme denetlenemedi: {e}"))?
    else {
        return Ok(UpdateInstallResult {
            installed: false,
            version: None,
            daemon_stopped: false,
        });
    };

    let version = update.version.clone();
    // 1. Önce indir ve minisign imzasını doğrula; hata olursa çalışan daemon etkilenmez.
    let bytes = update
        .download(|_, _| {}, || {})
        .await
        .map_err(|e| format!("Güncelleme indirilemedi veya doğrulanamadı: {e}"))?;

    // 2. Doğrulanmış paket hazır: dosya kilidi kalmaması için Python daemon'ını güvenle durdur.
    let daemon_stopped = tauri::async_runtime::spawn_blocking(stop_daemon_for_update)
        .await
        .unwrap_or(false);

    // 3. NSIS passive kurulumu başlat (U2 PREINSTALL yedek + POSTINSTALL yerinde güncelleme çalışır).
    update
        .install(bytes)
        .map_err(|e| format!("Güncelleme kurulumu başlatılamadı: {e}"))?;

    log(&format!("güncelleme başlatıldı sürüm={version} daemon_durdu={daemon_stopped}"));
    Ok(UpdateInstallResult {
        installed: true,
        version: Some(version),
        daemon_stopped,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_channel_gecerli_ve_gecersiz() {
        assert_eq!(parse_channel(None), Ok(Channel::Stable));
        assert_eq!(parse_channel(Some("")), Ok(Channel::Stable));
        assert_eq!(parse_channel(Some("stable")), Ok(Channel::Stable));
        assert_eq!(parse_channel(Some("preview")), Ok(Channel::Preview));
        assert!(parse_channel(Some("nightly")).is_err());
    }

    #[test]
    fn pubkey_dogrulama_bos_ve_yer_tutucuyu_reddeder() {
        assert!(!is_valid_pubkey(""));
        assert!(!is_valid_pubkey("PLACEHOLDER_KEY_123456789012345678901234567890"));
        assert!(!is_valid_pubkey(concat!("untrusted comment: minisign ", "encrypted secret key\nRW1234567890123456789012345678901234567890")));
        assert!(is_valid_pubkey("dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXkKUlc="));
        assert!(is_valid_pubkey("untrusted comment: minisign public key: ABCDEF0123456789\nRWQf6LRCGA9i53mlYecO4IzT51TGPpvWucNSCh1CBM0QTaLn73Y7GFO3"));
    }

    #[test]
    fn endpoint_dogrulama_yalniz_https_ve_gercek_alan_adi() {
        assert!(validate_endpoint("https://github.com/masa-app/masa/releases/latest/download/latest.json").is_ok());
        assert!(validate_endpoint("https://github.com/OWNER/masa/releases/latest/download/latest.json").is_err());
        assert!(validate_endpoint("http://github.com/masa-app/masa/releases/latest/download/latest.json").is_err());
        assert!(validate_endpoint("https://127.0.0.1/latest.json").is_err());
        assert!(validate_endpoint("https://localhost/latest.json").is_err());
        assert!(validate_endpoint("https://user:pass@example.com/latest.json").is_err());
    }

    #[test]
    fn resolve_endpoint_stable_ve_preview_ayirir() {
        let eps = vec!["https://github.com/masa-app/masa/releases/latest/download/latest.json".to_string()];
        let st = resolve_endpoint(&eps, Channel::Stable).unwrap();
        let pr = resolve_endpoint(&eps, Channel::Preview).unwrap();
        assert_eq!(st.as_str(), "https://github.com/masa-app/masa/releases/latest/download/latest.json");
        assert_eq!(pr.as_str(), "https://github.com/masa-app/masa/releases/download/preview/latest.json");
    }

    #[test]
    fn is_masa_daemon_exe_yalniz_kurulum_icindeki_python() {
        let root = Path::new(r"C:\Users\kullanici\Masa");
        assert!(is_masa_daemon_exe(Path::new(r"C:\Users\kullanici\Masa\.venv\Scripts\pythonw.exe"), root));
        assert!(is_masa_daemon_exe(Path::new(r"C:\Users\kullanici\Masa\runtime\python\python.exe"), root));
        assert!(is_masa_daemon_exe(Path::new(r"c:/users/kullanici/masa/.venv/scripts/python.exe"), root));
        // Kardeş klasör öneki, sistem Python'ı, başka exe veya traversal reddedilir
        assert!(!is_masa_daemon_exe(Path::new(r"C:\Users\kullanici\Masa2\.venv\Scripts\pythonw.exe"), root));
        assert!(!is_masa_daemon_exe(Path::new(r"C:\Python314\python.exe"), root));
        assert!(!is_masa_daemon_exe(Path::new(r"C:\Windows\System32\notepad.exe"), root));
        assert!(!is_masa_daemon_exe(Path::new(r"C:\Users\kullanici\Masa\..\Baska\.venv\Scripts\python.exe"), root));
        assert!(!is_masa_daemon_exe(Path::new(r"C:\.venv\Scripts\python.exe"), Path::new(r"C:\")));
    }

    #[test]
    fn is_configured_varsayilan_yer_tutucuda_false() {
        let s = UpdaterSettings {
            pubkey: String::new(),
            endpoints: vec!["https://github.com/OWNER/masa/releases/latest/download/latest.json".into()],
        };
        assert!(!is_configured(&s, Channel::Stable));
        let ok = UpdaterSettings {
            pubkey: "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXkKUlc=".into(),
            endpoints: vec!["https://github.com/masa-app/masa/releases/latest/download/latest.json".into()],
        };
        assert!(is_configured(&ok, Channel::Stable));
        assert!(is_configured(&ok, Channel::Preview));
    }

    #[test]
    fn kapali_iletisi_ortak_sabitten_gelir() {
        assert_eq!(UPDATER_DISABLED_MSG, "Güncelleme denetimi bu önizlemede kapalı.");
    }
}
