# ADR 0019: Git düzeni: paket dalları, push yok

Durum: kabul (nihai plan v2, K19).

- **Karar:** Her paket `paket/<no>-<ad>` dalında ve kendi worktree'sinde yürür. Yazan ajan yalnız kendi dalına commit eder. `master`'a birleştirmeyi, denetçi yeşil dedikten sonra ayrı bir ajan yapar. Push yok (uzak depo yok).
- **Gerekçe:** Worktree'ler commit olmadan birleştirilemez.
- **Çıkış kapısı:** Ada'in bir kerelik onayı gerekir (plan §11).
