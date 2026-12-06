# ADR 0016: Vault ve limit.json yoklamayla izlenir

Durum: kabul (nihai plan v2, K16).

- **Karar:** Vault ve `limit.json` yoklamayla izlenir (1 sn, `mtime + boyut`). Plan D7'ye dayanır.
- **Gerekçe:** Dosya izleyici (debounce + hash + 5 dk tarama) ~80 dosya için fazla karmaşık ve Obsidian'ın atomik kaydıyla kırılgan. İzlenen küme saniyede bir `mtime + boyut` ile yoklanır (80 `stat` çağrısı, ölçülemeyecek kadar ucuz); değişen dosya yeniden okunur.
- **Çıkış kapısı:** Dosya sayısı 1000'i geçerse dosya izleyiciye dönülür.
