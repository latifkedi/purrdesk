# ADR 0006: Daemon bağımsız süreç, tepsi

Durum: kabul (nihai plan v2, K6).

- **Karar:** Daemon bağımsız süreçtir; pencere kapanınca tepside kalır. Kabuk daemon'u kendi süreç grubundan ve Job'undan kopuk başlatır (`pythonw`, DETACHED + BREAKAWAY); yoksa kabuk kapanınca terminaller ölür. Terminal açıkken daemon yeniden başlatılmaz.
- **Gerekçe:** PTY tutamaçları daemon ölünce kurtarılamaz.
- **Çıkış kapısı:** Faz 2'de oturum geri yükleme bu kaybı telafi eder (plan §8).
