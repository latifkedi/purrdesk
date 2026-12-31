//! Tarayıcı sekmesi açıkken (pencerede iki webview) ana pencere bulunmalı: bulunamazsa ikinci sekme açılmaz.
use masa_shell_lib::main_window;
use tauri::{webview::WebviewBuilder, LogicalPosition, LogicalSize, Manager, WebviewUrl, WebviewWindowBuilder};

#[test]
fn sekme_acikken_ana_pencere_bulunur() {
    let app = tauri::test::mock_builder().build(tauri::test::mock_context(tauri::test::noop_assets())).unwrap();
    WebviewWindowBuilder::new(&app, "main", WebviewUrl::default()).build().unwrap();
    assert!(main_window(app.handle()).is_some());
    let tab = WebviewBuilder::new("sekme-1", WebviewUrl::External("about:blank".parse().unwrap()));
    main_window(app.handle()).unwrap().add_child(tab, LogicalPosition::new(0.0, 0.0), LogicalSize::new(10.0, 10.0)).unwrap();
    assert!(app.get_webview_window("main").is_none(), "eski yol burada None döner");
    assert_eq!(main_window(app.handle()).unwrap().label(), "main");
}
