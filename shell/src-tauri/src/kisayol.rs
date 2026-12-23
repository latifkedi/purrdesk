//! Genel kısayol (Ayarlar > Kısayollar, varsayılan kapalı): Purrdesk arkadayken ya da tepsideyken de çalışır; pencereyi
//! öne getirir, pencere zaten öndeyse simge durumuna küçültür. Yalnız aşağıdaki sabit birleşimler kaydedilebilir.
//! `RegisterHotKey` kaydı ve `WM_HOTKEY` iletisi aynı iş parçacığına bağlıdır; bu yüzden tek bir işçi iş parçacığı var.
use std::sync::{mpsc, Mutex};
use std::time::Duration;

use tauri::{AppHandle, Webview};
use windows::Win32::Foundation::{LPARAM, WPARAM};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    RegisterHotKey, UnregisterHotKey, HOT_KEY_MODIFIERS, MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, MOD_SHIFT, MOD_WIN,
    VIRTUAL_KEY, VK_F12, VK_P, VK_SPACE,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetMessageW, PeekMessageW, PostThreadMessageW, MSG, PM_NOREMOVE, WM_APP, WM_HOTKEY,
};

use crate::browser::ensure_main_webview;
use crate::daemon::log_hata;
use crate::window_state::{main_window, show_main};

#[link(name = "kernel32")]
extern "system" {
    fn GetCurrentThreadId() -> u32;
}

const WM_ISTEK: u32 = WM_APP + 1;
const YANIT_SURESI: Duration = Duration::from_secs(2);

type Tus = (HOT_KEY_MODIFIERS, VIRTUAL_KEY);
type Istek = (Option<Tus>, mpsc::Sender<bool>);

struct Isci {
    thread: u32,
    tx: mpsc::Sender<Istek>,
}

static ISCI: Mutex<Option<Isci>> = Mutex::new(None);

/// Arayüzdeki seçenek listesiyle (`ui/src/lib/globalHotkey.ts`) aynı olmalı. AltGr, Ctrl+Alt sayılır: onu kullanan
/// birleşimler (Ctrl+Alt+Boşluk dahil) bilerek yok.
fn tus(combo: &str) -> Option<Tus> {
    Some(match combo {
        "Ctrl+Shift+Space" => (MOD_CONTROL | MOD_SHIFT, VK_SPACE),
        "Ctrl+Shift+F12" => (MOD_CONTROL | MOD_SHIFT, VK_F12),
        "Win+Alt+P" => (MOD_WIN | MOD_ALT, VK_P),
        _ => return None,
    })
}

fn kaydet(id: i32, (mods, key): Tus) -> bool {
    // SAFETY: pencere yok (None): kayıt bu iş parçacığının ileti kuyruğuna bağlanır.
    unsafe { RegisterHotKey(None, id, mods | MOD_NOREPEAT, u32::from(key.0)) }.is_ok()
}

fn birak(id: i32) {
    // SAFETY: yalnız bu iş parçacığının kaydettiği kimlik.
    let _ = unsafe { UnregisterHotKey(None, id) };
}

/// Yeni birleşim önce kaydedilir, eskisi ancak başarıdan sonra bırakılır: tuş başka programdaysa eski kısayol kalır.
fn uygula(etkin: &mut Option<(i32, Tus)>, istenen: Option<Tus>, kaydet: impl Fn(i32, Tus) -> bool, birak: impl Fn(i32)) -> bool {
    if etkin.map(|(_, t)| t) == istenen {
        return true;
    }
    let yeni = match istenen {
        None => None,
        Some(t) => {
            let id = if etkin.is_some_and(|(id, _)| id == 1) { 2 } else { 1 };
            if !kaydet(id, t) {
                return false;
            }
            Some((id, t))
        }
    };
    if let Some((id, _)) = std::mem::replace(etkin, yeni) {
        birak(id);
    }
    true
}

fn goster_ya_da_kucult(app: &AppHandle) {
    let odakta = main_window(app).filter(|w| w.is_focused().unwrap_or(false) && w.is_visible().unwrap_or(false));
    match odakta {
        Some(w) => {
            let _ = w.minimize();
        }
        None => show_main(app),
    }
}

fn dongu(app: &AppHandle, rx: &mpsc::Receiver<Istek>, hazir: &mpsc::Sender<u32>) {
    let mut msg = MSG::default();
    // SAFETY: yerel MSG; ilk PeekMessage iş parçacığının ileti kuyruğunu oluşturur (PostThreadMessage bunu bekler).
    unsafe {
        let _ = PeekMessageW(&mut msg, None, 0, 0, PM_NOREMOVE);
        let _ = hazir.send(GetCurrentThreadId());
    }
    let mut etkin: Option<(i32, Tus)> = None;
    // SAFETY: yerel MSG, bu iş parçacığının kuyruğu. 0 = WM_QUIT, -1 = hata.
    while unsafe { GetMessageW(&mut msg, None, 0, 0) }.0 > 0 {
        match msg.message {
            WM_HOTKEY => goster_ya_da_kucult(app),
            WM_ISTEK => {
                while let Ok((istenen, yanit)) = rx.try_recv() {
                    let _ = yanit.send(uygula(&mut etkin, istenen, kaydet, birak));
                }
            }
            _ => {}
        }
    }
}

fn baslat(app: AppHandle) -> Result<Isci, String> {
    let (tx, rx) = mpsc::channel::<Istek>();
    let (hazir_tx, hazir_rx) = mpsc::channel::<u32>();
    std::thread::Builder::new()
        .name("genel-kisayol".into())
        .spawn(move || dongu(&app, &rx, &hazir_tx))
        .map_err(|e| e.to_string())?;
    let thread = hazir_rx.recv_timeout(YANIT_SURESI).map_err(|_| "kisayol_yanit_yok".to_string())?;
    Ok(Isci { thread, tx })
}

fn ayarla(app: AppHandle, istenen: Option<Tus>) -> Result<(), String> {
    let mut isci = ISCI.lock().unwrap_or_else(|e| e.into_inner());
    if isci.is_none() {
        if istenen.is_none() {
            return Ok(()); // hiç açılmadı: iş parçacığı da kurulmaz
        }
        *isci = Some(baslat(app)?);
    }
    let Some(w) = isci.as_ref() else { return Ok(()) };
    let (yanit_tx, yanit_rx) = mpsc::channel();
    let gitti = w.tx.send((istenen, yanit_tx)).is_ok()
        // SAFETY: işçi iş parçacığının kimliği; ileti yalnız kanala bakmasını söyler, işaretçi taşımaz.
        && unsafe { PostThreadMessageW(w.thread, WM_ISTEK, WPARAM(0), LPARAM(0)) }.is_ok();
    if !gitti {
        *isci = None; // işçi ölmüş: sonraki deneme yenisini kurar
        return Err("kisayol_yanit_yok".into());
    }
    match yanit_rx.recv_timeout(YANIT_SURESI) {
        Ok(true) => Ok(()),
        Ok(false) => Err("kisayol_dolu".into()),
        Err(_) => Err("kisayol_yanit_yok".into()),
    }
}

/// `combo`: listedeki birleşimlerden biri; `None` = kapalı. Hata kodları arayüzde metne çevrilir.
#[tauri::command]
pub(crate) async fn genel_kisayol(caller: Webview, app: AppHandle, combo: Option<String>) -> Result<(), String> {
    ensure_main_webview(caller.label())?;
    let istenen = match combo.as_deref() {
        None | Some("") => None,
        Some(c) => Some(tus(c).ok_or("kisayol_gecersiz")?),
    };
    let sonuc = tauri::async_runtime::spawn_blocking(move || ayarla(app, istenen)).await.map_err(|e| e.to_string())?;
    if let Err(e) = &sonuc {
        log_hata(&format!("genel kısayol kaydedilemedi: {e}"));
    }
    sonuc
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    #[test]
    fn yalniz_listedeki_birlesimler() {
        for ok in ["Ctrl+Shift+Space", "Ctrl+Shift+F12", "Win+Alt+P"] {
            assert!(tus(ok).is_some(), "{ok}");
        }
        for bad in ["", "Ctrl+C", "ctrl+shift+space", "Ctrl+Alt+Q", "Ctrl+Alt+Space", "Win+L"] {
            assert!(tus(bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn yeni_tus_alinamazsa_eski_kalir_alinirsa_eski_birakilir() {
        let olay = RefCell::new(Vec::new());
        let al = |id: i32, _: Tus| {
            olay.borrow_mut().push(format!("al{id}"));
            true
        };
        let ver = |id: i32| olay.borrow_mut().push(format!("ver{id}"));
        let (a, b) = (tus("Ctrl+Shift+Space").unwrap(), tus("Win+Alt+P").unwrap());
        let mut etkin = None;
        assert!(uygula(&mut etkin, Some(a), al, ver));
        assert!(uygula(&mut etkin, Some(a), |_, _| panic!("aynı tuş yeniden kaydedilmez"), ver));
        assert!(!uygula(&mut etkin, Some(b), |_, _| false, ver));
        assert_eq!(etkin, Some((1, a)));
        assert!(uygula(&mut etkin, Some(b), al, ver));
        assert_eq!(etkin, Some((2, b)));
        assert!(uygula(&mut etkin, None, al, ver));
        assert_eq!(etkin, None);
        assert_eq!(*olay.borrow(), ["al1", "al2", "ver1", "ver2"]);
    }
}
