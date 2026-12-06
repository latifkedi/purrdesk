---
type: sistem
tags: [sistem, kurallar]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# AGENTS.md — Vault Şeması (Purrdesk / Masa)

> Bu klasör (`{{VAULT}}`) yerel Markdown / Obsidian hafızandır. Tüm yapay zekâ ajanları bu kurallara uyarak notları okur, günceller ve gizlilik sınırlarını korur.

## 1. Üç Katmanlı Yapı
1. **Ham kaynaklar (`{{RAW_DATA_DIR}}`):** Vault dışındaki değiştirilmez ham dışa aktarımlar (`.zip`, `.json`, `.csv`, `.html`, `.txt`). Asla vault içine kopyalanmaz.
2. **Wiki (`{{VAULT}}`):** Evergreen sentez notları, alan merkezleri, proje kartları ve canlı devir kayıtları.
3. **Şema (bu dosya + `sistem/`):** Klasör haritası, etiket sözlüğü, not standardı ve ajan protokolü.

## 2. Çekirdek Klasör Haritası
- `Dizin.md`: Ana yönlendirici (≤5 KB) — çekirdek notlar, alanlar ve aktif projeler.
- `HARİTA.md`: Tek ekranlık başlangıç panosu.
- `inbox.md`: Hızlı fikir ve görev giriş kutusu (`- YYYY-AA-GG · Kaynak · metin`).
- `log.md`: Kronolojik bakım, içe aktarma ve düzenleme günlüğü.
- `00-ozet/`: Kısa kullanıcı profili (`Beni tanı.md`), güncel odak (`Şimdi.md`) ve kullanım kılavuzu (`Vault nasıl kullanılır.md`).
- `01-alanlar/`: Konu ve yaşam alanları için merkez notlar (MOC).
- `02-notlar/`: Düz evergreen bilgi, fikir ve sentez notları havuzu.
- `03-kaynaklar/`: Dış kaynak (kitap, makale, video, onaylı içe aktarım) özetleri.
- `planlar/`: Projeler arası mimari planlar, analizler ve araştırma raporları.
- `projeler/<Proje>/`: Standart 5'li proje yapısı (`.md`, `- devir.md`, `- bağlam.md`, `- kararlar.md`, `- oturumlar.md`).
- `09-arsiv/`: Arşivlenen projeler, eski günlükler ve kapanmış kayıtlar.
- `ozel/`: **E4 hassas klasör.** Ajanlara ve arayüze kapalıdır; git kullanılıyorsa `.gitignore` ile hariç tutulur.
- `sistem/`: `AJAN-TALIMATI.md`, `Etiket sözlüğü.md`, `Not standardı.md` ve `sablonlar/`.
- `skills/`: Yerel ajan skill deposu.

## 3. İş Akışı (Ingest · Query · Lint)
- **İçe aktar (Ingest):** Ham veriyi `{{RAW_DATA_DIR}}` içinde tut; yalnız doğrulanmış özeti `03-kaynaklar/` (E3) veya hassassa `ozel/` (E4) altına yaz; `log.md`'ye tek satır düş.
- **Sorgula (Query):** Önce `Dizin.md` ve ilgili alan/proje notuna bak; yararlı sentez çıkarsa `02-notlar/` altına kaydet.
- **Bakım (Lint):** Kırık bağlantıları, yetim notları, etiket tutarlılığını ve `00-ozet/Şimdi.md` tazeliğini (10 gün) düzenli denetle.

## 4. Gizlilik ve Güvenlik (E0–E4)
- `E0`–`E3`: Yerel arayüzde görünür; dış yapay zekâ paylaşımı `allow_external_ai` alanına bağlıdır (varsayılan `false`).
- `E4`, `ozel/`, `.depolar/` ve etiketsiz/bozuk frontmatter'lı notlar **fail-closed** gizlidir.
- Şifre, token, API anahtarı ve özel anahtarlar hiçbir nota yazılmaz.

Bağlantılar: [[Dizin]] · [[HARİTA]] · [[AJAN-TALIMATI]] · [[Not standardı]] · [[Etiket sözlüğü]]
