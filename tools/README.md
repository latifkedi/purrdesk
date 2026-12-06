# tools/ — S1 PTY dayanıklılık denemesi

Ölçüm aracı, üretim kodu değil. Amaç: pywinpty ile devam mı, ctypes ConPTY'ye geçiş mi kararını ölçümle vermek.

- `fake_load.py`: PTY içinde koşan yük üreteci. Satır: `L<id>|<sıra>|<yük>|<crc32>`; yükte Türkçe harf, kutu çizim, 4 baytlı karakter, ANSI renk. CRC, ANSI ayıklanmış görünür metin üzerindedir (ConPTY renkleri yeniden çizer). stdin'e `E<n>` gelince `@@E<n>@@` basar (yankı ölçümü). Yalnız stdlib.
- `soak.py`: PTY'ye yalnız `spawn / read / write / resize / close` arayüzünden erişir (`BACKENDS`; ikinci turda ctypes ConPTY aynı yere takılır).

Python: ana depodaki `.venv` (pywinpty + psutil orada). Örnekler depo kökünden:

```
set PY=<masa klasörü>\.venv\Scripts\python.exe
%PY% tools\soak.py job                      & rem Job Object ağaç denemesi
%PY% tools\soak.py split                    & rem bölünmüş çok baytlı karakter (okuma boyutu 4096/4095/4094/4093/1000/1)
%PY% tools\soak.py soak -n 3 -d 90s         & rem duman koşusu
```

## Birim testleri

```
python -m unittest discover -s tools/tests -t tools/tests -v
```

## Kabul koşuları (başka ajan koşturur)

```
%PY% tools\soak.py soak -n 10 -d 10m
%PY% tools\soak.py soak -n 10 -d 2h --tui
```

10 dk koşusu temizse 2 saatlik koşuya geçilir. `--tui` 2 ek terminalde `claude`'u boşta açar; **prompt gönderilmez**, sonunda boyut dürtmesine yeniden çizimle cevap veriyor mu bakılır.

## Ne ölçülür

| Ölçüt | Nasıl | Eşik |
|---|---|---|
| çökme | okuyucu istisnası ya da kapatılmadan EOF | 0 |
| sağlama | bozuk (CRC) + kayıp (sıra boşluğu) + U+FFFD + kırpık + yabancı + diğer; bozuk satır kayıp olarak da sayılır (tekrar sayılmaz) | 0 |
| zombi | terminaller kapatıldıktan 3 sn sonra yaşayan, bizim gördüğümüz alt süreçler | 0 |
| yarım kapanış | kapanışta okuyucu thread 2 sn içinde durmayan terminal sayısı (`kapanis_yarim`); son parça sınıflanamaz | 0 |
| RSS | soak süreci ("daemon") + OpenConsole/conhost ("host"), 10 sn'lik örneklerin en yükseği; yalnız `-n ≥ 10` ise değerlendirilir | < 350 MB |
| CPU | daemon + host, makine toplamının yüzdesi, ilk örnek hariç ortalama | < %15 |
| yankı p95 | `E<n>\r` yazımı → `@@E<n>@@` okunması, yük altında | < 50 ms |

- Kabuk ve yük süreçleri (pwsh, python) "load" grubunda ayrıca yazılır, eşiğe girmez.
- **İstemci kopması:** rastgele aralıkla (`--drop-min/--drop-max`) okuyucu 1-4 sn durur (PTY geri basınç görür), dönüşte boyut dürtmesi (sütun −1, sonra geri; D3). Dönüşten sonraki `--drain-s` (2 sn) içinde ölçülen yankılar birikmiş çıktının boşalmasını ölçtüğü için `kopma_sonrasi_*` alanına ayrı yazılır, p95 eşiğine girmez.
- Varsayılan: yük `pwsh → python fake_load` ile başlar, her terminal spawn'dan hemen sonra KILL_ON_JOB_CLOSE Job'a atanır (`--no-job` ile kapatılır, `--direct` ile pwsh'siz).
- `--rate-kb` terminal başına hedef KiB/sn (varsayılan 100). Ölçülen hacim JSON'da `chars` (okunan karakter).

## Çıktı

- `data/soak/<komut>-<YYYYAAGG-SSDDSS>.json` (gitignore'da): ayarlar, terminal başına sayaçlar, 10 sn örnekleri, yankı istatistiği, eşik kararı.
- Ekranda: 10 sn'de bir RSS/CPU satırı ve sonda eşik tablosu. Eşik kalırsa çıkış kodu 1; `-n < 10` iken RSS "ölçülemedi" yazar (geçti sayılmaz).
- Terminal içeriği hiçbir yere yazılmaz; yalnız sayaçlar.
