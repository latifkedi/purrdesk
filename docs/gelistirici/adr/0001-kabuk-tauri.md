# ADR 0001: Kabuk Tauri 2

Durum: kabul (nihai plan v2, K1).

- **Karar:** Kabuk Tauri 2. Rust yalnız kabukta: pencere, tepsi, tek örnek, daemon'u bulma/başlatma, bildirim. Tek özel komut `daemon_info` (port ve token'ı arayüze verir). İş mantığı Rust'a girmez.
- **Gerekçe:** v1'in üç eksiği (exe değil, pencere köşede belirip büyüyor, terminal ayrı sayfada) Edge `--app` ile çözülmez.
- **Çıkış kapısı:** S2 (kabuk denemesi) iki turda geçmezse pywebview'e dönülür. Arayüz yalnız WebSocket konuştuğu için başka hiçbir şey değişmez.
