---
type: sistem
tags: [sistem, gizlilik]
status: canonical
sensitivity: {{DUYARLILIK_OZEL}}
allow_external_ai: false
guncelleme: "{{TARIH}}"
---
# Özel Klasör (E4 — Ajanlara ve Arayüze Kapalı)

> **Uyarı:** Bu klasör (`ozel/`) varsayılan olarak **E4** duyarlılık sınıfındadır.

- Purrdesk / Masa daemon'u, arayüzü ve MCP araçları `ozel/` klasörünü **fail-closed** olarak dışlar; bu klasördeki dosyalar okunmaz, dizinlenmez ve dış yapay zekâya gönderilmez.
- Sağlık, finans, aile, özel günlükler ve Tanışma Sihirbazı'nın hassas (Kategori 8) cevapları yalnız bu klasörde saklanır.
- Vault'unu git ile yedekliyorsan bu klasördeki `.gitignore` kuralını koru; hassas dosyaları uzak depolara gönderme.
- Şifre, kurtarma kodu ve API anahtarları için bu klasör yerine Purrdesk'in şifreli kasasını veya ayrı bir şifre yöneticisini kullan.
