//! Pencere konumu/boyutu kaydı ve geri yükleme (`data/runtime/window.json`).
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, PhysicalPosition, PhysicalSize, Window};

use crate::daemon::env;

#[derive(Serialize, Deserialize)]
struct WinState {
    x: i32,
    y: i32,
    w: u32,
    h: u32,
    max: bool,
}

pub(crate) fn main_window(app: &impl Manager<tauri::Wry>) -> Option<Window> {
    app.get_webview_window("main").map(|w| w.as_ref().window())
}

pub(crate) fn show_main(app: &AppHandle) {
    if let Some(w) = main_window(app) {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

fn state_path() -> Option<PathBuf> {
    env().ok().map(|e| e.data.join("runtime/window.json"))
}

fn load_state() -> Option<WinState> {
    let mut st: WinState = serde_json::from_str(&std::fs::read_to_string(state_path()?).ok()?).ok()?;
    // Bozuk/aşırı değerler (0, 4 milyar...) pencereyi kullanılmaz kılmasın: sığ aralığa çek.
    st.w = st.w.clamp(640, 16_384);
    st.h = st.h.clamp(400, 16_384);
    st.x = st.x.clamp(-32_768, 32_768);
    st.y = st.y.clamp(-32_768, 32_768);
    Some(st)
}

/// Konum/boyut kaydı. Küçültülmüşken yazılmaz; büyütülmüşken son normal dikdörtgen korunur.
pub(crate) fn save_state(w: &Window) {
    if w.is_minimized().unwrap_or(true) {
        return;
    }
    let (Ok(p), Ok(s), Some(path)) = (w.outer_position(), w.inner_size(), state_path()) else { return };
    let max = w.is_maximized().unwrap_or(false);
    let cur = WinState { x: p.x, y: p.y, w: s.width, h: s.height, max };
    let st = if max { load_state().map(|o| WinState { max, ..o }).unwrap_or(cur) } else { cur };
    let _ = std::fs::create_dir_all(path.parent().unwrap_or(Path::new(".")));
    if let Ok(json) = serde_json::to_string(&st) {
        // Atomik: önce geçici dosya, sonra yer değiştirme (yarım window.json görünmez).
        let tmp = path.with_extension("json.tmp");
        if std::fs::write(&tmp, json).is_ok() && std::fs::rename(&tmp, &path).is_err() {
            let _ = std::fs::remove_file(&tmp);
        }
    }
}

/// Kayıtlı dikdörtgenin başlık şeridi bir monitörde görünüyorsa geri yükler; yoksa
/// (monitör çıkarıldı) boyutu birincil ekrana sığdırıp ortalar.
pub(crate) fn restore_state(w: &Window) {
    let Some(st) = load_state() else { return };
    let on_screen = w.available_monitors().unwrap_or_default().iter().any(|m| {
        let (p, z) = (m.position(), m.size());
        st.x + st.w as i32 > p.x + 100
            && st.x < p.x + z.width as i32 - 100
            && st.y >= p.y
            && st.y < p.y + z.height as i32 - 60
    });
    if on_screen {
        let _ = w.set_size(PhysicalSize::new(st.w, st.h));
        let _ = w.set_position(PhysicalPosition::new(st.x, st.y));
        if st.max {
            let _ = w.maximize();
        }
    } else {
        if let Ok(Some(m)) = w.primary_monitor() {
            let _ = w.set_size(PhysicalSize::new(
                st.w.min(m.size().width * 9 / 10),
                st.h.min(m.size().height * 9 / 10),
            ));
        }
        let _ = w.center();
    }
}
