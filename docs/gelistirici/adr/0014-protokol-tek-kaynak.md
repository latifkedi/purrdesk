# ADR 0014: Protokolün tek kaynağı pydantic modelleri

Durum: kabul (nihai plan v2, K14).

- **Karar:** Protokolün tek kaynağı daemon'daki pydantic modelleridir. Bir betik bunlardan `protocol/schema/*.json` ve `ui/src/lib/protocol.gen.ts` üretir; `kontrol.cmd` üretilen dosyaların güncel olduğunu denetler.
- **Gerekçe:** Elle iki yerde tip tutmak kayar. JSON Schema depoda durduğu için protokol yine dilden bağımsızdır.
- **Çıkış kapısı:** Planda belirtilmemiş.
