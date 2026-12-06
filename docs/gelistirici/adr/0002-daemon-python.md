# ADR 0002: Daemon Python 3.14: FastAPI, uvicorn, pywinpty

Durum: kabul (nihai plan v2, K2).

- **Karar:** Daemon Python 3.14 ile FastAPI + uvicorn + pywinpty üzerinde yazılır. Yeni iskelet; v1'den parçalar taşınır (D1).
- **Gerekçe:** Ajanların en az hatayla yazdığı dil; v1'de kanıtlı parçalar var; iş G/Ç ağırlıklı.
- **Çıkış kapısı:** Sıra: pywinpty, sonra ctypes ConPTY, sonra Rust (yalnız PTY katmanı). Eşikler: 2 saatlik denemede çökme; 10 terminalde RSS > 350 MB; yoğun çıktıda CPU > %15; tuş yankısı p95 > 50 ms; süreç sızıntısı; bozuk karakter.
