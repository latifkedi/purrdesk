# ADR 0009: Tasarım koyu mor + kehribar dikkat

Durum: kabul (P25, 16.11.2026). Önceki karar "siyah-beyaz, vurgu rengi yok" (nihai plan v2, K9) bununla değişti; dosya adı bağlantılar kırılmasın diye korundu.

- **Karar:** Masa'nın kimliği koyu mor bir odadır. Zemin mor eğilimli siyah (`--bg #0e0b14`), sol/üst çubuk bir ton koyu (`--bg-side`), yüzeyler mor tonlu katmanlar. Renkler tek anlam taşır:
  - **Mor** (`--accent #7457d6`, metin `--accent-text #b6a2f7`) = Masa'nın kendisi: birincil eylem, seçili öğe, odak halkası.
  - **Kehribar** (`--attn #e8a857`) = sıra sende / izin bekliyor. Eski `--dot-violet` adı alias olarak buna bağlı.
  - **Yeşil** (`--dot-green`, `--ok-text`) = yalnız durum (çalışıyor, oturum açık). Düğme dolgusu olarak kullanılmaz.
  - **Kırmızı** = hata.
- **Sınırlar:** iki seviye; `--line` salt ayraç, `--line-strong` etkileşimli kenar; ikisi de zeminde en az 3:1 (P24 kuralı, testli).
- **Hareket:** sürekli titreşim yok; dikkat tonuna geçen işaret 3 kez nabız atar ve durur. Tek sonsuz döngü açılış bekleme çizgisi. "Hareketi azalt" her şeyi sıfırlamaz, yalnız 120 ms solma bırakır.
- **Terminal:** zemin (`--terminal-bg`) ve ANSI renkleri değişmez; xterm çevresinde efekt yok.
- **Gerekçe:** siyah + yeşil ekran kimliksizdi ve "sıra sende" mor olunca marka rengiyle karışıyordu; dikkat sıcak ve tek renk olmalı. Ayrıntı ve kontrast hesapları: vault `projeler\Masa\Masa - tasarım yönü (P25).md` §2, §4.
- **Denetim:** `ui/src/design/tokens.test.ts` (palet, kontrast, hareket, pencere zemini), `ui/src/lib/kontrast.test.ts`.
- **Çıkış kapısı:** Açık tema Faz 3'te; token adları değişmez, yalnız değerler.
