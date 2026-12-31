//! Masa kabuğu (plan §4.1, §4.2, K1, K6): pencere, tepsi, tek örnek, daemon'u bulma/başlatma.
//! İş mantığı yok. Token yalnız `daemon_info` yanıtında geçer; günlüğe/konsola yazılmaz.
mod baslik;
mod browser;
mod daemon;
mod debounce;
mod dil;
mod kasa;
mod kisayol;
mod obsidian;
mod sec;
mod tray;
mod updater;
mod url;
mod webview2;
mod window_state;
#[doc(hidden)]
pub use window_state::main_window;

use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::OnceLock;
use std::time::Duration;

use tauri::webview::PageLoadEvent;
use tauri::{AppHandle, Emitter, Manager, RunEvent, Webview, WindowEvent};
use tauri_plugin_notification::NotificationExt;

use crate::browser::{ensure_main_webview, Browser};
use crate::daemon::{ensure_daemon, env, DaemonInfo, StartError};
use crate::debounce::Debouncer;
use crate::tray::{cancel_pending_quit, setup_tray};
pub use crate::url::validate_http_url;
use crate::window_state::{restore_state, save_state, show_main};

// G2: her komut ilk iş çağıran görünümün "main" olduğunu doğrular (ACL'e ek ikinci katman).
#[tauri::command]
async fn daemon_info(caller: Webview) -> Result<DaemonInfo, StartError> {
    ensure_main_webview(caller.label()).map_err(StartError::plain)?;
    tauri::async_runtime::spawn_blocking(ensure_daemon).await.map_err(|e| StartError::plain(e.to_string()))?
}

/// Arayüz çıkışa hazır olunca (ya da kabuk zaman aşımı) çağrılır; daemon'a dokunmaz.
/// Tarayıcı sekmeleri `RunEvent::ExitRequested`'te 500 ms süre flush'ından sonra kapanır.
#[tauri::command]
fn quit_app(caller: Webview, app: AppHandle) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    if let Some(w) = main_window(&app) {
        save_state(&w);
    }
    app.exit(0);
    Ok(())
}

/// Arayüz çıkışı onaya bağlayınca ya da kullanıcı vazgeçince bekleyen zorla-çıkışı iptal eder. Bekleyen varsa pencere
/// öne gelir: onay, tepsiye gizli pencerede görünmeden kalmasın.
#[tauri::command]
fn cancel_quit_all(caller: Webview, app: AppHandle) -> Result<bool, String> {
    ensure_main_webview(caller.label())?;
    let pending = cancel_pending_quit();
    if pending {
        show_main(&app);
    }
    Ok(pending)
}

/// Arayüzün "Günlüğü aç" düğmesi: sabit hedef (data/logs), arayüz yol veremez.
#[tauri::command]
fn open_logs(caller: Webview) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    let dir = env()?.data.join("logs");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Command::new("explorer").arg(dir).spawn().map(|_| ()).map_err(|e| e.to_string())
}

/// P14b: haber başlığı bağlantısını varsayılan tarayıcıda açar (yalnız http/https).
#[tauri::command]
fn open_url(caller: Webview, url: String) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    let valid = validate_http_url(&url)?;
    Command::new("rundll32")
        .arg("url.dll,FileProtocolHandler")
        .arg(valid)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// W2-E madde 20: Obsidian'da vault'u (ve isteğe bağlı vault içi notu) açar. Yalnız `obsidian://open?vault=&file=`
/// üretilir (parametreler doğrulanır, yüzde-kodlanır); keyfi şema yok. Obsidian kurulu değilse `OBSIDIAN_YOK` döner.
#[tauri::command]
fn open_obsidian(caller: Webview, vault: String, file: Option<String>) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    let uri = obsidian::build_uri(&vault, file.as_deref())?;
    if !obsidian::is_installed() {
        return Err(obsidian::NOT_INSTALLED.into());
    }
    Command::new("rundll32")
        .arg("url.dll,FileProtocolHandler")
        .arg(uri)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// Odak dışındayken sessiz masaüstü bildirimi gösterir (K13); tıklanınca pencere öne gelir.
#[tauri::command]
fn send_notification(
    caller: Webview,
    app: AppHandle,
    title: String,
    body: String,
    session_id: String,
    terminal_id: Option<String>,
    project_id: Option<String>,
) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    if main_window(&app).is_some_and(|w| w.is_focused().unwrap_or(false)) {
        return Ok(());
    }
    let mut builder = app
        .notification()
        .builder()
        .title(title)
        .body(body)
        .silent()
        .extra("sessionId", session_id);
    if let Some(tid) = terminal_id {
        builder = builder.extra("terminalId", tid);
    }
    if let Some(pid) = project_id {
        builder = builder.extra("projectId", pid);
    }
    builder.show().map_err(|e| e.to_string())
}

pub fn run() {
    daemon::install_panic_hook();
    dil::init();
    if !webview2::ensure_available() {
        return;
    }
    static SHOWN: AtomicBool = AtomicBool::new(false);
    static SAVER: OnceLock<Debouncer> = OnceLock::new();
    static TRAY_OK: AtomicBool = AtomicBool::new(false);
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| show_main(app)))
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Browser::default())
        .invoke_handler(tauri::generate_handler![
            daemon_info,
            open_logs,
            open_url,
            open_obsidian,
            quit_app,
            cancel_quit_all,
            send_notification,
            baslik::baslik_rengi,
            updater::updater_check,
            updater::updater_install,
            kasa::kasa_onay,
            dil::kabuk_dili,
            kisayol::genel_kisayol,
            sec::yol_sec,
            browser::browser_mount,
            browser::browser_navigate,
            browser::browser_go_back,
            browser::browser_go_forward,
            browser::browser_reload,
            browser::browser_stop,
            browser::browser_set_bounds,
            browser::browser_set_visible,
            browser::browser_set_muted,
            browser::browser_extract_text,
            browser::browser_has_password_field,
            browser::browser_kasa_fill,
            browser::browser_agent_snapshot,
            browser::browser_agent_act,
            browser::browser_agent_screenshot,
            browser::browser_close,
            browser::browser_focus,
            browser::browser_set_zoom,
            browser::browser_still
        ])
        .on_page_load(|w, p| {
            // Pencere gizli doğar (zemin kömür, beyaz parlama yok); sayfa yüklenince bir kez gösterilir.
            // Yalnız "main": tarayıcı sekmelerinin yüklenmesi pencereyi göstermez (G2).
            if w.label() == "main" && matches!(p.event(), PageLoadEvent::Finished) && !SHOWN.swap(true, Ordering::SeqCst) {
                let _ = w.window().show();
            }
        })
        .setup(|app| {
            kasa::start_input_guard();
            if let Some(w) = main_window(app) {
                restore_state(&w);
            }
            let save_app = app.handle().clone();
            let _ = SAVER.set(Debouncer::new(Duration::from_millis(500), move || {
                if let Some(w) = main_window(&save_app) {
                    save_state(&w);
                }
            }));
            let notif_app = app.handle().clone();
            if let Err(e) = app.notification().on_action(move |action| {
                show_main(&notif_app);
                if let Some(n) = action.notification() {
                    let _ = notif_app.emit_to("main", "masa://notification-click", n.extra());
                }
            }) {
                daemon::log_hata(&format!("bildirim eylem kancası kurulamadı: {e}"));
            }
            match setup_tray(app) {
                Ok(()) => TRAY_OK.store(true, Ordering::SeqCst),
                Err(e) => daemon::log_hata(&format!("tepsi simgesi oluşturulamadı: {e}")), // X artık gizlemez
            }
            std::thread::spawn(|| {
                let _ = ensure_daemon(); // ısınma; hata arayüze daemon_info ile ulaşır
            });
            Ok(())
        })
        .on_window_event(|window, event| match event {
            WindowEvent::CloseRequested { api, .. } => {
                save_state(window);
                if TRAY_OK.load(Ordering::SeqCst) {
                    api.prevent_close(); // X = tepsiye gizle
                    let _ = window.hide();
                } // tepsi yoksa normal kapanır (görünmez süreç kalmasın); daemon kopuk yaşar
            }
            WindowEvent::ScaleFactorChanged { .. } => browser::relayout(window.app_handle()),
            WindowEvent::Moved(_) | WindowEvent::Resized(_) => {
                if matches!(event, WindowEvent::Resized(_)) {
                    browser::relayout(window.app_handle());
                }
                // Tek debounce işçisi: 500 ms sessizlikten sonra son durum bir kez kaydedilir (olay başına iş parçacığı yok).
                if let Some(saver) = SAVER.get() {
                    saver.poke();
                }
            }
            _ => {}
        })
        .build(tauri::generate_context!());
    let app = match app {
        Ok(app) => app,
        Err(e) => return webview2::report_start_failure(&e.to_string()),
    };
    app.run(|app, event| {
        if let RunEvent::ExitRequested { code, api, .. } = event {
            if browser::shutdown_browser(app, code) {
                api.prevent_exit(); // 500 ms sonra sekmeler kapanıp yeniden çıkılır
            }
        }
    });
}
