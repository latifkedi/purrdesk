# Masa kabuğu (P2)

Tauri 2 kabuğu: pencere, tepsi, tek örnek, daemon'u bulma/başlatma, bildirim. İş mantığı yok (plan K1, K6).

## Derleme
```
cd ui && npm ci && npm run build      # gömülü arayüz: ui\dist
cd ..\shell\src-tauri && cargo build --release
```
Çıktı: `shell\src-tauri\target\release\masa.exe`. Geliştirme (Vite adresi): `cargo build --no-default-features`.

## Davranış
- Pencere gizli doğar (zemin kömür); sayfa yüklenince gösterilir. X = tepsiye gizle. Tepsi: Göster · Çık (daemon yaşar; arayüze `masa://quit` gider, bekleyen istem ya da limit bekleyişi varsa sorar) · Çık ve terminalleri kapat (arayüze `masa://quit-and-close-terminals` olayı).
- Daemon: `data/runtime/daemon.json` + `GET /health`; yoksa `.venv\Scripts\pythonw.exe -m masa_daemon` kopuk başlatılır (en çok 5 sn). Port meşgul ve Masa değilse `daemon_info` hata döner.
- Konum/boyut: `data/runtime/window.json`; monitör yoksa birincil ekranda ortalanır.
- Günlük: `data/logs/shell.log` (token yok).
- Ortam: `MASA_ROOT` (depo kökü; yoksa exe'den yukarı `masa.toml` aranır), `MASA_PYTHONW` (pythonw yolu).
