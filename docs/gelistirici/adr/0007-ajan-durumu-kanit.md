# ADR 0007: Ajan durumu yalnız kanıtla

Durum: kabul (nihai plan v2, K7).

- **Karar:** Ajan durumu yalnız kanıtla belirlenir: hook > süreç bilgisi > oturum dosyası. Terminal çıktısından sezgi yok (v0'daki desen eşleme şartnamesi kullanılmaz). Kanıt yoksa "bilinmiyor".
- **Gerekçe:** Yanlış "bitti" güveni öldürür.
- **Çıkış kapısı:** Planda belirtilmemiş.
