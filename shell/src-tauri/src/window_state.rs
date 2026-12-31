//! Pencere konumu/boyutu kaydı ve geri yükleme (`data/runtime/window.json`).
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use tauri::{window::Monitor, AppHandle, Manager, PhysicalPosition, PhysicalSize, Runtime, Window};

use crate::daemon::env;

#[derive(Serialize, Deserialize)]
struct WinState {
    x: i32,
    y: i32,
    w: u32,
    h: u32,
    max: bool,
    /// Kayıt anındaki ekran ölçeği (1.25 = %125); eski kayıtlarda yok.
    #[serde(default)]
    scale: Option<f64>,
}

/// Bir monitörün çalışma alanı (görev çubuğu hariç, fiziksel piksel) ve ölçeği.
#[derive(Clone, Copy)]
struct Area {
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    scale: f64,
}

/// Kayıtlı pencerenin yeni konumu ve iç boyutu. Boyut mantıksal olarak korunur (ölçek değiştiyse fiziksel boyut oranlanır);
/// başlık şeridi görünen, en çok örtüşen monitörün çalışma alanına kıstırılır. Hiçbirinde görünmüyorsa `None`.
/// `frame`: dış - iç boyut farkı. Windows'un görünmez kenarlığı (yanlarda ve altta) alanın dışına taşabilir.
fn fit(st: &WinState, areas: &[Area], frame: (i32, i32)) -> Option<(i32, i32, u32, u32)> {
    let size = |a: &Area| {
        let ratio = st.scale.filter(|s| (0.5..=8.0).contains(s)).map_or(1.0, |s| a.scale / s);
        ((f64::from(st.w) * ratio).round() as i32, (f64::from(st.h) * ratio).round() as i32)
    };
    let overlap = |a: &Area| {
        let (w, h) = size(a);
        let ox = (st.x + w).min(a.x + a.w) - st.x.max(a.x);
        let oy = (st.y + h).min(a.y + a.h) - st.y.max(a.y);
        i64::from(ox.max(0)) * i64::from(oy.max(0))
    };
    let a = areas
        .iter()
        .filter(|a| {
            st.x + size(a).0 > a.x + 100 && st.x < a.x + a.w - 100 && st.y >= a.y && st.y < a.y + a.h - 60
        })
        .max_by_key(|a| overlap(a))?;
    let border = frame.0 / 2;
    let (w, h) = size(a);
    let w = w.min(a.w + 2 * border - frame.0).max(1);
    let h = h.min(a.h + border - frame.1).max(1);
    let x = st.x.min(a.x + a.w + border - w - frame.0).max(a.x - border);
    let y = st.y.min(a.y + a.h + border - h - frame.1).max(a.y);
    Some((x, y, w as u32, h as u32))
}

/// `get_webview_window` kullanılmaz: pencereye ikinci webview (tarayıcı sekmesi) eklenince Tauri onu artık "webview penceresi"
/// saymaz ve `None` döner; sekme açıkken ikinci sekme, tepsi, kısayol ve kasa "ana pencere yok" diyordu.
pub(crate) fn main_window<R: Runtime>(app: &impl Manager<R>) -> Option<Window<R>> {
    app.get_window("main")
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

/// Büyütülmüş pencerenin saklanan normal dikdörtgeni: pencere başka monitöre taşındıysa dikdörtgen de oraya ortalanır,
/// yoksa sonraki açılış eski monitörde olurdu.
fn follow_monitor(st: WinState, now: Option<Area>) -> WinState {
    let Some(a) = now else { return st };
    let (w, h) = (st.w as i32, st.h as i32);
    let (cx, cy) = (st.x + w / 2, st.y + h / 2);
    if cx >= a.x && cx < a.x + a.w && cy >= a.y && cy < a.y + a.h {
        return st;
    }
    WinState { x: a.x + ((a.w - w) / 2).max(0), y: a.y + ((a.h - h) / 2).max(0), ..st }
}

fn area_of(m: &Monitor) -> Area {
    let r = m.work_area();
    let (p, z) = (r.position, r.size);
    Area { x: p.x, y: p.y, w: z.width as i32, h: z.height as i32, scale: m.scale_factor() }
}

/// Konum/boyut kaydı. Küçültülmüşken yazılmaz; büyütülmüşken son normal dikdörtgen korunur.
pub(crate) fn save_state(w: &Window) {
    if w.is_minimized().unwrap_or(true) {
        return;
    }
    let (Ok(p), Ok(s), Some(path)) = (w.outer_position(), w.inner_size(), state_path()) else { return };
    let max = w.is_maximized().unwrap_or(false);
    let cur = WinState { x: p.x, y: p.y, w: s.width, h: s.height, max, scale: w.scale_factor().ok() };
    let st = if max {
        let here = w.current_monitor().ok().flatten().as_ref().map(area_of);
        load_state().map(|o| follow_monitor(WinState { max, ..o }, here)).unwrap_or(cur)
    } else {
        cur
    };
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
    let areas: Vec<Area> = w
        .available_monitors()
        .unwrap_or_default()
        .iter()
        .map(area_of)
        .collect();
    let frame = match (w.outer_size(), w.inner_size()) {
        (Ok(o), Ok(i)) => (o.width.saturating_sub(i.width) as i32, o.height.saturating_sub(i.height) as i32),
        _ => (0, 0),
    };
    if let Some((x, y, width, height)) = fit(&st, &areas, frame) {
        // Önce konum: farklı ölçekli monitöre geçişte Windows boyutu kendisi oranlar, kesin boyut ondan sonra verilir.
        let _ = w.set_position(PhysicalPosition::new(x, y));
        let _ = w.set_size(PhysicalSize::new(width, height));
        let _ = w.set_position(PhysicalPosition::new(x, y));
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

#[cfg(test)]
mod tests {
    /// Tarayıcı sekmesi açıkken (pencerede iki webview) ana pencere bulunmalı.
    #[test]
    fn sekme_acikken_ana_pencere_bulunur() {
        use tauri::{webview::WebviewBuilder, LogicalPosition, LogicalSize, Manager, WebviewUrl, WebviewWindowBuilder};
        let app = tauri::test::mock_builder().build(tauri::test::mock_context(tauri::test::noop_assets())).unwrap();
        WebviewWindowBuilder::new(&app, "main", WebviewUrl::default()).build().unwrap();
        assert!(super::main_window(app.handle()).is_some());
        let tab = WebviewBuilder::new("sekme-1", WebviewUrl::External("about:blank".parse().unwrap()));
        super::main_window(app.handle()).unwrap().add_child(tab, LogicalPosition::new(0.0, 0.0), LogicalSize::new(10.0, 10.0)).unwrap();
        assert!(app.get_webview_window("main").is_none(), "eski yol burada None döner");
        assert_eq!(super::main_window(app.handle()).unwrap().label(), "main");
    }

    use super::*;

    const FRAME: (i32, i32) = (16, 39);

    fn st(x: i32, y: i32, w: u32, h: u32, scale: Option<f64>) -> WinState {
        WinState { x, y, w, h, max: false, scale }
    }

    fn area(x: i32, w: i32, h: i32, scale: f64) -> Area {
        Area { x, y: 0, w, h, scale }
    }

    #[test]
    fn olcek_degisince_mantiksal_boyut_korunur() {
        let s = st(100, 50, 1600, 950, Some(1.25));
        assert_eq!(fit(&s, &[area(0, 1920, 1040, 1.0)], FRAME), Some((100, 50, 1280, 760)));
        assert_eq!(fit(&s, &[area(0, 3840, 2080, 1.5)], FRAME), Some((100, 50, 1920, 1140)));
        assert_eq!(fit(&s, &[area(0, 1920, 1040, 1.25)], FRAME), Some((100, 50, 1600, 950)));
    }

    #[test]
    fn olceksiz_ya_da_bozuk_eski_kayit_oldugu_gibi_okunur() {
        let eski: WinState = serde_json::from_str(r#"{"x":10,"y":20,"w":1280,"h":760,"max":false}"#).unwrap();
        assert_eq!(fit(&eski, &[area(0, 1920, 1040, 1.5)], FRAME), Some((10, 20, 1280, 760)));
        let bozuk = st(10, 20, 1280, 760, Some(0.0));
        assert_eq!(fit(&bozuk, &[area(0, 1920, 1040, 1.5)], FRAME), Some((10, 20, 1280, 760)));
    }

    #[test]
    fn kuculen_monitorde_pencere_calisma_alanina_sigar() {
        let (x, y, w, h) = fit(&st(400, 200, 1600, 900, Some(1.0)), &[area(0, 1366, 728, 1.0)], FRAME).unwrap();
        assert!(x >= -8 && y >= 0);
        assert!(x + w as i32 + FRAME.0 <= 1366 + 8, "sağ kenar taşıyor");
        assert!(y + h as i32 + FRAME.1 <= 728 + 8, "alt kenar taşıyor");
    }

    #[test]
    fn ekrana_yaslanmis_pencere_kaymaz() {
        // Windows yaslaması: görünmez kenarlık yüzünden x = -8
        let s = st(-8, 0, 960, 1009, Some(1.0));
        assert_eq!(fit(&s, &[area(0, 1920, 1040, 1.0)], FRAME), Some((-8, 0, 960, 1009)));
    }

    #[test]
    fn ikinci_monitor_secilir_cikarilmissa_none() {
        let s = st(2000, 50, 1000, 700, Some(1.0));
        let (a, b) = (area(0, 1920, 1040, 1.0), area(1920, 1920, 1040, 1.5));
        assert_eq!(fit(&s, &[a, b], FRAME), Some((2000, 0, 1500, 1009)));
        assert_eq!(fit(&s, &[a], FRAME), None);
    }

    #[test]
    fn buyutulmus_pencere_tasindigi_monitorde_acilir() {
        let (a, b) = (area(0, 1920, 1040, 1.0), area(1920, 1920, 1040, 1.0));
        let kayit = || WinState { max: true, ..st(100, 50, 1000, 700, Some(1.0)) };
        let s = follow_monitor(kayit(), Some(b));
        assert_eq!((s.x, s.y, s.w, s.h, s.max), (2380, 170, 1000, 700, true));
        assert_eq!(fit(&s, &[a, b], FRAME).map(|r| r.0), Some(2380));
        // Aynı monitörde ya da monitör bilinmiyorsa dikdörtgen değişmez; ekrandan büyük pencere dışarı taşmaz.
        assert_eq!((follow_monitor(kayit(), Some(a)).x, follow_monitor(kayit(), None).x), (100, 100));
        let buyuk = follow_monitor(WinState { max: true, ..st(0, 0, 3000, 2000, Some(1.0)) }, Some(b));
        assert_eq!((buyuk.x, buyuk.y), (1920, 0));
    }
}
