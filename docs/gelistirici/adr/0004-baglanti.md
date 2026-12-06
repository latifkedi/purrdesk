# ADR 0004: Bağlantı: yerel WebSocket, sürümlü zarf, token

Durum: kabul (nihai plan v2, K4).

- **Karar:** Bağlantı 127.0.0.1 üzerinden (04.12.2026'dan beri port sabit 8770 değil: Windows kullanıcısı ve kurulum başına deterministik otomatik port; gerçek port `data/runtime/daemon.json`), sürümlü JSON zarfıyla, oturum token'lıdır. İki soket türü vardır (ADR 0015). Token URL'de taşınmaz, ilk mesajda gönderilir.
- **Gerekçe:** URL'ler loglara düşer.
- **Çıkış kapısı:** Planda belirtilmemiş.
