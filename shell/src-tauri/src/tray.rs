//! Sistem tepsisi menüsü ve olayları (plan §4.1, K6).
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{App, Emitter, Wry};

use crate::daemon::log_hata;
use crate::dil;
use crate::updater::stop_verified_daemon;
use crate::window_state::{main_window, save_state, show_main};

/// Bekleyen "Çık ve terminalleri kapat" isteğinin iptal bayrağı (en fazla bir tane).
static PENDING_QUIT: Mutex<Option<Arc<AtomicBool>>> = Mutex::new(None);

/// Dil değişince metni güncellenecek menü öğeleri (`labels` sırasıyla).
static ITEMS: Mutex<Vec<MenuItem<Wry>>> = Mutex::new(Vec::new());

fn labels(english: bool) -> [&'static str; 3] {
    [
        dil::pick(english, "Göster", "Show"),
        dil::pick(english, "Çık", "Quit"),
        dil::pick(english, "Çık ve terminalleri kapat", "Quit and close terminals"),
    ]
}

/// Tepsi menüsünü kabuğun geçerli diline çeker (tepsi yoksa bir şey yapmaz).
pub(crate) fn refresh_labels() {
    let items = ITEMS.lock().unwrap_or_else(|e| e.into_inner()).clone();
    for (item, text) in items.iter().zip(labels(dil::is_english())) {
        let _ = item.set_text(text);
    }
}

/// Arayüz yanıt vermedi: menü adının sözü tutulur. Daemon ölünce Job Object'i terminallerini de kapatır.
fn force_quit(stop_daemon: impl FnOnce() -> bool, exit: impl FnOnce()) {
    if !stop_daemon() {
        log_hata("çık ve terminalleri kapat: arayüz yanıt vermedi, durdurulacak doğrulanmış daemon bulunamadı");
    }
    exit();
}

/// Yeni çıkış isteği başlatır; öncekini (varsa) iptal eder ve bu istek için yeni iptal bayrağı döner.
pub(crate) fn begin_quit() -> Arc<AtomicBool> {
    let flag = Arc::new(AtomicBool::new(false));
    let mut slot = PENDING_QUIT.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(old) = slot.replace(flag.clone()) {
        old.store(true, Ordering::SeqCst);
    }
    flag
}

/// Bekleyen çıkışı iptal eder; bekleyen varsa true.
pub(crate) fn cancel_pending_quit() -> bool {
    let mut slot = PENDING_QUIT.lock().unwrap_or_else(|e| e.into_inner());
    match slot.take() {
        Some(flag) => {
            flag.store(true, Ordering::SeqCst);
            true
        }
        None => false,
    }
}

/// `wait` dolana dek (kısa adımlarla) iptal bayrağına bakar; iptal edilmediyse `exit` çalışır. Çalıştıysa true.
pub(crate) fn wait_then_exit(cancel: &AtomicBool, wait: Duration, exit: impl FnOnce()) -> bool {
    let start = Instant::now();
    while start.elapsed() < wait {
        if cancel.load(Ordering::SeqCst) {
            return false;
        }
        std::thread::sleep(Duration::from_millis(25).min(wait));
    }
    if cancel.load(Ordering::SeqCst) {
        return false;
    }
    exit();
    true
}

pub(crate) fn setup_tray(app: &App) -> Result<(), Box<dyn std::error::Error>> {
    let item = |id, text| MenuItem::with_id(app, id, text, true, None::<&str>);
    let [show, quit, quit_all] = labels(dil::is_english());
    let (show, quit, quit_all) = (item("show", show)?, item("quit", quit)?, item("quit_all", quit_all)?);
    let menu = Menu::with_items(app, &[&show, &quit, &quit_all])?;
    *ITEMS.lock().unwrap_or_else(|e| e.into_inner()) = vec![show, quit, quit_all];
    TrayIconBuilder::new()
        .icon(app.default_window_icon().ok_or("simge yok")?.clone())
        .tooltip("Purrdesk")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "show" => show_main(app),
            "quit" => {
                if let Some(w) = main_window(app) {
                    save_state(&w);
                }
                // Daemon kopuk yaşar (K6). Yalnız arayüzün belleğinde duran iş (istem sırası, limit bekleyişi) varsa arayüz
                // `cancel_quit_all` ile durdurup sorar; yoksa hemen çıkar. Yanıt vermezse yine çıkılır.
                let cancel = begin_quit();
                let _ = app.emit_to("main", "masa://quit", ());
                let app = app.clone();
                std::thread::spawn(move || {
                    wait_then_exit(&cancel, Duration::from_millis(1500), || app.exit(0));
                });
            }
            // Onayı arayüz alır ve `daemon.shutdown` çağırır; kabuk yalnız olayı yollar.
            "quit_all" => {
                show_main(app);
                // Bayrağı emit'ten önce kur: arayüz anında `cancel_quit_all` dönerse kurulu bayrağı güvenle iptal eder.
                let cancel = begin_quit();
                let _ = app.emit_to("main", "masa://quit-and-close-terminals", ());
                // Arayüz yanıt vermezse (daemon yok, sayfa yüklenmemiş) 5 sn sonra daemon'u durdurup yine çık.
                // Arayüz `cancel_quit_all` çağırırsa (kullanıcı onayı reddetti) çıkış yapılmaz.
                let app = app.clone();
                std::thread::spawn(move || {
                    wait_then_exit(&cancel, Duration::from_secs(5), || {
                        force_quit(|| stop_verified_daemon("çık ve terminalleri kapat"), || app.exit(0));
                    });
                });
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn menu_metinleri_dile_uyar() {
        assert_eq!(labels(false), ["Göster", "Çık", "Çık ve terminalleri kapat"]);
        assert_eq!(labels(true), ["Show", "Quit", "Quit and close terminals"]);
    }

    #[test]
    fn zaman_asiminda_once_daemon_durur_sonra_cikilir() {
        for durdu in [true, false] {
            let sira = Mutex::new(Vec::new());
            force_quit(
                || {
                    sira.lock().unwrap().push("daemon");
                    durdu
                },
                || sira.lock().unwrap().push("cikis"),
            );
            assert_eq!(*sira.lock().unwrap(), ["daemon", "cikis"]);
        }
    }

    #[test]
    fn iptal_edilmezse_cikis_calisir() {
        let flag = AtomicBool::new(false);
        let mut exited = false;
        assert!(wait_then_exit(&flag, Duration::from_millis(50), || exited = true));
        assert!(exited);
    }

    #[test]
    fn iptal_edilirse_cikis_calismaz() {
        let flag = Arc::new(AtomicBool::new(false));
        let f2 = flag.clone();
        let t = std::thread::spawn(move || {
            let mut exited = false;
            let ran = wait_then_exit(&f2, Duration::from_secs(5), || exited = true);
            (ran, exited)
        });
        std::thread::sleep(Duration::from_millis(60));
        flag.store(true, Ordering::SeqCst);
        assert_eq!(t.join().unwrap(), (false, false));
    }

    #[test]
    fn onceden_iptal_edilmis_bayrak_hemen_donuyor() {
        let flag = AtomicBool::new(true);
        let start = Instant::now();
        assert!(!wait_then_exit(&flag, Duration::from_secs(5), || panic!("çıkmamalı")));
        assert!(start.elapsed() < Duration::from_secs(1));
    }

    #[test]
    fn yeni_istek_oncekini_iptal_eder_ve_iptal_komutu_bekleyeni_durdurur() {
        cancel_pending_quit(); // diğer testlerden kalan durumu temizle
        let first = begin_quit();
        let second = begin_quit();
        assert!(first.load(Ordering::SeqCst), "önceki istek iptal edilmeli");
        assert!(!second.load(Ordering::SeqCst));
        assert!(cancel_pending_quit());
        assert!(second.load(Ordering::SeqCst));
        assert!(!cancel_pending_quit(), "bekleyen kalmadı");
    }
}
