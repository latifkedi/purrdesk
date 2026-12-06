---
type: sistem
tags: [sistem, ajan]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# Ajan Talimatı

> Vault: `{{VAULT}}` · Ham veri: `{{RAW_DATA_DIR}}` · Kullanıcı: `{{AD}}` · Dil: `{{DIL}}`
> Araçtan bağımsız ortak protokol. Tüm yapay zekâ ajanları aynı proje hafızasını bu kurallarla paylaşır.

## 1. Oturum Başı
1. Çalışılan proje klasörünü `projeler/<Proje>/<Proje>.md` kartındaki `klasör:` alanıyla eşleştir.
2. Sırayla oku: `<Proje> - devir.md` → `<Proje> - bağlam.md` → `<Proje> - oturumlar.md` (son 3 girdi) → `<Proje>.md` içindeki `## Şu an çalışan` bölümü.
3. Kod klasöründe `git log --oneline -10` ve `git status --short` ile başka araçların bıraktığı değişiklikleri kontrol et.
4. `## Şu an çalışan` bölümüne tek satır bayrak ekle: `YYYY-AA-GG SS:DD · <araç> · <hedef>`. Başka aktif satır varsa kullanıcıya bildir.

## 2. Oturum İçi Canlı Kayıt
- Oturum sonunu bekleme: önemli bir dosya yazıldığında, aşama tamamlandığında veya karar alındığında aynı turda `<Proje> - devir.md` dosyasını güncelle.
- Mimari/teknik kararları derhal `<Proje> - kararlar.md` sonuna ekle.
- Hızlı fikir veya bağlantıları `inbox.md` sonuna tek satır yaz (`- YYYY-AA-GG · <araç> · <metin>`).

## 3. Oturum Sonu (Devir)
1. `<Proje> - devir.md` dosyasını eksiksiz güncelle (Aktif Hedef, Son Yapılan Adım, Sıradaki Adım, Dokunulan Dosyalar, Açık Soru / Blokaj).
2. `<Proje> - oturumlar.md` sonuna kısa özet ekle (tarih · araç · yapılan · kalan · doğrulama).
3. `<Proje> - bağlam.md` dosyasını tazele (≤1000 token; eskiyen bilgiyi çıkar).
4. `<Proje>.md` kartında `durum`, `faz`, `sonraki_eylem`, `guncelleme` alanlarını güncelle ve `## Şu an çalışan` satırını sil.

## 4. Yazma ve Gizlilik Sınırları
- `ozel/`, `.depolar/` ve `sensitivity: E4` etiketli notlara dokunma.
- Ham veri arşivleri (`{{RAW_DATA_DIR}}`) vault içine kopyalanmaz; yalnız onaylı özetler yazılır.
- Şifre, token, API anahtarı, uzun kod dökümü veya ham sohbet dökümü vault notlarına yazılmaz.
- `00-ozet/Şimdi.md` 10 günden eskiyse kullanıcıya güncelleme öner.

Bağlantılar: [[AGENTS]] · [[Etiket sözlüğü]] · [[Not standardı]] · [[Dizin]]
