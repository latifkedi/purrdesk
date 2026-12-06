# ADR 0015: Kontrol soketi ve terminal başına ikili soket

Durum: kabul (nihai plan v2, K15).

- **Karar:** Kontrol soketi (JSON) ile terminal başına ayrı ikili soket kullanılır. Sınırlı kuyruk ve yeniden eşitleme vardır (plan D4).
- **Gerekçe:** Bir terminalin çıktı seli diğerlerini ve arayüz olaylarını boğmaz.
- **Çıkış kapısı:** Planda belirtilmemiş.
