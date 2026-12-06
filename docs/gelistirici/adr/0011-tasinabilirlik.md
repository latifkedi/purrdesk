# ADR 0011: Taşınabilirlik tasarımda: masa.toml

Durum: kabul (nihai plan v2, K11).

- **Karar:** Tüm yollar `masa.toml`'daki köklere göredir; makineye özgü ayar `masa.local.toml`'dadır (git dışı); veri `data/` altındadır. Paketleme Faz 5'te.
- **Gerekçe:** Tek klasör hedefi. Dürüst sınır: `.venv` ve `node_modules` taşınmaz, kurulum betiği yeniden kurar.
- **Çıkış kapısı:** Planda belirtilmemiş.
