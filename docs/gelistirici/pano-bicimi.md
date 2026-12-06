# Yönetim panosu: "Açık görevler" yazım biçimi

Masa, `Yönetim - devir.md` içindeki `## Açık görevler` bölümünü okur (`daemon/src/masa_daemon/vault/pano.py`) ve her açık işi TEK satır olarak gösterir: **proje · kısa başlık · durum · zaman**. Uzun metin, alt ajan satırları, denetim turları ve commit kimlikleri satırın altındaki katlı "ayrıntı" bölümüne gider; 24 saatten eski `çalışıyor` ("bayat") ve 3 günden eski işler ayrı, kapalı bir "Eski ve bayat görevler" grubunda durur. Kapalı işler (bitti, BİTTİ, iptal, birleşti, mühürlendi, `[x]`) hiç görünmez.

## Önerilen kısa biçim (şef bunu yazsın)

Her iş bir madde; durum köşeli parantezde, sonra ` · ` ile ayrılmış proje, kısa başlık (tek cümle, 100 karakterden kısa) ve başlama saati. Ayrıntı (alt ajanlar, dal, model, commit, denetim turu) altında iki boşluk girintili maddelerde:

```markdown
## Açık görevler
- [çalışıyor] Masa · açık görevler + sürüm + açık tema · 24.11 08:10
  - yazıcı: executor opus · dal paket/kucuk-isler-a
  - denetçi: sırada
- [Ada bekliyor] Ornek Oyun · Play Console reklam testi · 23.11 17:45
- [bitti] Masa · kurulu veri kökü düzeltmesi · 24.11
```

Durum serbest metindir (`çalışıyor`, `sırada`, `test bekliyor`, `Ada bekliyor`, `hata`…); iş bitince durumu `bitti` yap ya da maddeyi "Biten görevler"e taşı. Proje adı vault'taki proje kartının adıyla aynı olmalı; görünür bir kartla eşleşmeyen satır gösterilmez (gizlilik). Proje yazılmazsa iş "Yönetim"e düşer. Saat `24.11 08:10`, `2026-11-24 08:10` ya da yalnız `08:10` olabilir. Tarihsiz maddeye bölümdeki en yeni tarihli girdinin günü `~` ile taban verilir (arayüzde `~24.11`); pano günlerce güncellenmezse tarihsiz madde de `Eski` grubuna düşer. Gizli (E4) bir projenin adıyla başlayan satır görünür bir projenin altında gösterilmez; `ozel/` ya da `.depolar/` yolu geçen ayrıntı satırı yayınlanmaz.

## Okunan eski biçimler

- **Tablo** `| Tarih | Proje | Görev | Yol | Model | Durum | Sonuç |`: yalnız bu satırların durumu Masa'dan değiştirilebilir (görev panosu sayfası). Durum hücresinin başındaki ya da (açık sözcük yokken) içindeki kapanış sözcüğü satırı kapatır.
- **Alıntı girdisi** `> **24.11 08:10 (şef, Masa):** metin` ve altındaki `>   - alt madde` satırları tek iş sayılır. Proje, parantezin şef adından sonraki kısmıdır ("Masa yeni tur" → Masa kartı). Durum yalnız ters tırnaklı belirteçten (`` `çalışıyor` ``, `` `sırada` ``, `` `… bekliyor` ``) ya da büyük harf / kalın kapanıştan (BİTTİ, MÜHÜR, İPTAL, `**bitti**`, "açık ajan YOK") okunur; son kapanıştan sonra açık belirteç yoksa iş kapalıdır, hiç belirteç yoksa günlük notu sayılır ve görünmez.
