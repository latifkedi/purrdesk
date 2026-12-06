# ADR 0017: Canlılık süreçten okunur, sessizlikten değil

Durum: kabul (nihai plan v2, K17).

- **Karar:** Ajan canlılığı süreçten okunur, çıktı sessizliğinden değil. Plan D5'e dayanır.
- **Gerekçe:** "15 sn kalp atışı, 90 sn sessizlikte bilinmiyor" kuralı hook'larla çalışmaz: model 3 dakika düşünürken hiç olay gelmez ve durum yanlışlıkla "bilinmiyor" olur. Terminal/süreç yaşıyorsa son kanıtlı durum korunur ve "şu kadar süredir" yazılır; süreç öldüyse "kesildi".
- **Çıkış kapısı:** Planda belirtilmemiş.
