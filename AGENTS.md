# Masa — Ajan Sınırları

## Güvenlik
- Yalnız 127.0.0.1. Token her daemon başlangıcında yeniden üretilir; `daemon.json` dışında hiçbir yere yazılmaz (log, vault, SQLite yok).
- Arayüz süreç başlatamaz, dosya okuyamaz, SQLite açamaz. Tauri izinleri en az ayrıcalıkla sınırlıdır; genel kabuk/dosya izni yok.
- Dar CSP: uzak betik, uzak font, uzak görsel yok; bağlantı yalnız `127.0.0.1`.
- Prompt metni ve terminal içeriği loglanmaz. `activity_events.detail_json` yalnız araç adı, olay türü gibi üst veri tutar.

## Geliştirme Kuralları
- Yasak: global paket kurmak; uzak betik/font; prompt, token ya da terminal içeriğini loglamak; test atlamak (`skip`/`only`), boş gövdeli test; TLS doğrulamasını kapatmak; sır yazmak.
- Protokol değişirse `tools/gen_protocol.py` ile yeniden üret ve `--check` ile doğrula.
- Yayın öncesi `tools/yayin_hazirla.py` + `tools/iz_kapisi.py` kapıları yeşil olmalıdır.
