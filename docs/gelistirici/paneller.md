# Paneller (F3-1 toplayıcı çerçevesi)

Dış kaynaklı (internetten veri çeken) ana ekran panelleri için sözleşme. F3-2 haber, F3-3 piyasa, F3-4 hava bunun üstüne kurulur.
Vault'tan beslenen paneller (takvim, program, okul) toplayıcı **değildir**: daemon içi okuyucu olarak yazılır (`masa_daemon/vault/`).

## Mimari

```
masa_daemon ──başlatır/izler──▶ masa-collectors (python -m masa_collectors run)
     │                                 │  panel başına alt süreç (python -m masa_collectors once)
     │                                 ▼
     └──yoklar (2 sn)──── data/panels/<ad>.json  +  data/panels/<ad>.health.json
```

- **Yalıtım:** toplayıcı süreci `masa_daemon`'u import etmez. argv yalnız `--panels` ve `--out`; ortam beyaz liste (`runner.SAFE_ENV`, `MASA_*` yok); stdin yalnız ebeveyn pid'i ve `[panels.<ad>]` ayarları. Vault'a işaret eden ayar değeri daemon'da düşürülür. Vault yolu, `masa.toml` ve token toplayıcıya hiç gitmez (test: `test_f3_toplayici.py`).
- **Panel başına alt süreç:** her `collect.py` kendi süreçte, `timeout_s` ile koşar. Çöken, asılı kalan ya da çok büyük çıktı veren panel yalnız kendi sağlık dosyasına hata yazar; diğerleri etkilenmez. Zaman aşımında süreç ağacıyla öldürülür.
- **Yaşam döngüsü:** daemon açılışta panel varsa süreci başlatır; süreç ölürse artan beklemeyle (2, 4, … 60 sn) yeniden başlatır. Daemon ölürse süreç ebeveyn izlemesiyle (ve Job Object ile) kapanır. `MASA_COLLECTORS=0` başlatmayı kapatır (okuyucu çalışır).
- **Atomik yazma:** geçici dosya + `os.replace`; Windows'ta hedef kilitliyse (PermissionError) artan beklemeyle yeniden dener. Yalnız toplayıcı süreci yazar; okuyan hep bütün dosya görür. Bozuk/yarım dosyada daemon son iyi veriyi tutar.

## Panel klasörü: `panels/<ad>/`

Yeni panel = yeni klasör; çekirdeğe dokunulmaz (Ö15). Toplayıcı 60 sn'de, daemon 30 sn'de bir klasörü yeniden tarar.

| Dosya | İçerik |
|---|---|
| `panel.toml` | ayar (aşağıda) |
| `collect.py` | `def collect(ctx) -> dict` |
| `schema.json` | `data` için JSON Schema (alt küme, aşağıda); uymayan sonuç yazılmaz |

**Ad:** klasör adı, `^[a-z0-9][a-z0-9-]{0,39}$`. `_` ya da `.` ile başlayan klasörler atlanır. Panel kökü dışına giden junction/symlink reddedilir.

### `panel.toml`

```toml
name = "haber"            # isteğe bağlı; varsa klasör adıyla aynı olmalı
title = "Haberler"        # 1-60 karakter (kart başlığı)
interval_s = 900          # zamanlama: başarılı koşudan sonra bekleme (10 sn - 1 gün)
stale_after_s = 2700      # bu yaştan eski veri "bayat" (varsayılan 3 × interval_s)
timeout_s = 60            # tek koşu üst sınırı (1-600 sn); aşılırsa süreç öldürülür
privacy = "E0"            # yalnız E0 ya da E1 (herkese açık veri); başka değer panel yüklenmez
max_bytes = 262144        # collect() çıktısı üst sınırı (1 KB - 2 MB)

[settings]                # varsayılan ayarlar → ctx.settings
kaynaklar = ["https://..."]
```

Makineye özgü değer: `masa.local.toml` içinde `[panels.<ad>]` (aynı anahtarlar `[settings]`'i ezer). Ayar değişince toplayıcı süreci yeniden başlar (daemon yeniden başlatılınca).

### `collect.py`

```python
def collect(ctx):
    rss = ctx.http.get("https://ornek.org/rss")      # bytes; hata → HttpError
    veri = ctx.http.get_json("https://ornek.org/api") # NaN/Infinity reddedilir
    eski = ctx.previous                               # son başarılı `data` ya da None
    return {"basliklar": [...], "uretildi": ctx.now().isoformat()}
```

- `ctx.http`: zaman aşımı (`timeout_s/3`, 1-10 sn), 5xx/429/ağ hatasında artan beklemeyle 2 yeniden deneme (4xx, TLS ve boyut hatası tekrar denenmez), TLS doğrulaması açık (kapatılamaz), tarayıcı `User-Agent`, yanıt üst sınırı 5 MB, en çok 5 yönlendirme ve döngü algılama, yalnız `http`/`https`.
- `ctx.settings` (dict), `ctx.previous`, `ctx.panel_dir` (Path), `ctx.now()` (UTC datetime).
- **Hata:** istisna fırlat. Dosyadaki son iyi veri korunur, hata sağlık dosyasına yazılır, kart yaşından bayatlar. Kısmi başarıda (ör. 4 kaynaktan 1'i düştü) veriyi döndür ve öğe düzeyinde `stale` alanı kullan; **uydurma değer yok**.
- `print()` serbesttir (sonucu bozmaz). Dönen değer JSON nesnesi olmalı (`NaN` yok).
- Toplayıcı yalnız herkese açık veri işler: vault okuma, sır, token, kişisel veri yok.

### `schema.json` (desteklenen alt küme)

`type` (tek ya da liste; `integer`'a bool girmez), `enum`, `required`, `properties`, `additionalProperties: false`, `items`, `minItems`, `maxItems`, `maxLength`, `minimum`, `maximum`. En çok 64 KB.

## Çıktı dosyaları

- `data/panels/<ad>.json`: `{"panel": "<ad>", "generated_at": <unix ms>, "data": {...}}`
- `data/panels/<ad>.health.json`: `{"panel", "last_success", "last_error", "last_error_at", "failures", "stale", "updated_at"}` (ms). Başarısız denemeden sonra bekleme `min(interval_s, 30 × 2^(n-1))` sn.

## Daemon ve protokol

- Komutlar: `panel.list` → `{panels: DataPanel[]}`, `panel.get {name}` → `DataPanel` (geçersiz/bilinmeyen ad `not_found`). İkisi de salt-okuma token'ına açık.
- Olay: `panel.updated` (`DataPanel`): veri, bayatlık ya da hata değişince. Snapshot'ta `panels`.
- `DataPanel`: `name, title, privacy, interval_s, stale_after_s, stale, generated_at, last_error, last_error_at, problem, data`. `problem` doluysa `panel.toml` geçersizdir (kart sorunu gösterir, veri yok).
- **Bayatlık (Ö14):** yalnız o panelin kartı. Yaş, daemon çalışırken gözlenen yazımlarda monoton saatle ölçülür (saat geri/ileri alınması etkilemez); açılışta dosyanın `generated_at`'ıyla. 5 dakikadan ileri tarihli veri güvenilmez sayılır (bayat). `last_error` yalnız son deneme başarısızsa gelir.
- Ağ yokken açılış: daemon açılışta dosyaları hemen okur; son veri bayat etiketiyle görünür.

## Arayüz (Dk6 kaydı)

- `ui/src/views/home/DataPanels.tsx`: ana ekrandaki "Veri panelleri" ızgarası; her panel `DataPanelCard` (başlık, saat, `bayat` etiketi, son hata).
- Kayıt: `ui/src/views/home/panelRegistry.ts` → `PANEL_VIEWS["<ad>"] = Görünüm` (`ComponentType<{panel, stale}>`, modül düzeyinde tanımlı). Kayıtsız panel genel anahtar/değer görünümüyle çalışır; `null` = panelin ana ekranda ayrı kartı var (ör. `gunluk-bakis`).
- Saf yardımcılar: `ui/src/lib/dataPanels.ts` (`panelStale`, `panelEntries`, `formatPanelTime`). Dış bağlantı yalnız `openExternalUrl` + `isSafeHttpUrl` ile; HTML basılmaz.

## Günlük Bakış

`panels/gunluk-bakis/` ilk üyedir: `tools/daily_brief.py` kaynak zincirlerini (Yahoo, Truncgil, TCMB, RSS, yerel Ahbar) ortak HTTP yardımcısıyla koşturur; çıktı eski `data/daily-brief.json` şeklindedir. Daemon `DailyBriefReader` önce panel dosyasını, o yoksa/bozuksa eski dosyayı okur; mevcut Günlük Bakış kartı aynı kalır ve `panel.updated` ile canlı tazelenir. `tools/daily_brief.py` ve zamanlanmış görev betiği elle kullanım için yerinde.

## Yeni panel adımları (F3-2/3/4)

1. `panels/<ad>/panel.toml`, `collect.py`, `schema.json` yaz.
2. Testi yerel sahte sunucuyla yaz (gerçek internet yok): `ctx`'i `SimpleNamespace(http=..., settings=..., previous=..., now=...)` ile kur, `collect()` çıktısını `masa_collectors.panel.check(spec.schema, data)` ile doğrula; kaynak düşünce davranışı (istisna ya da öğe `stale`) test et.
3. İstersen görünüm: `ui/src/views/home/panels/<Ad>.tsx` + `panelRegistry.ts`'e tek satır.
4. Ayar örneğini `masa.local.toml.ornek`'e ekle (makineye özgüyse).

## Piyasa, haber, hava (paket B)

- `panels/piyasa`: `watchlist` (USD/TRY, EUR/TRY, GBP/TRY, EUR/USD, GRAM-ALTIN, ONS-ALTIN, BIST100, BTC/USD, ETH/USD). Yahoo chart (30 gün çizgi), yedek Truncgil/TCMB (çizgisiz). Okunamayan kalem: önceki değer `stale: true`; önceki yoksa listede yok. Nedeni `notes` (tek satır). Hepsi düşerse istisna → kart bayatlar, `last_error`.
- `panels/haber`: `feeds` (`{name, url}` listesi, en çok 12), `max_items`, `per_feed`. RSS 2.0/Atom; ENTITY içeren XML reddedilir; başlık etiketsiz düz metin (200 karakter), bağlantı yalnız http/https; aynı başlık/bağlantı tekrarı elenir; düşen kaynağın son başlıkları 3 güne kadar `stale: true`.
- `panels/hava`: `location`, `latitude`, `longitude` (varsayılan nötr: başkent). Open-Meteo, bugün + 3 gün. Geçersiz ayar ya da şema değişimi → istisna (uydurma değer yok).
- Görünümler `ui/src/views/home/panels/`, saf okuyucular `ui/src/lib/panelData.ts`. Konum/kaynak listesi `masa.local.toml [panels.<ad>]` ile ezilir (örnek: `masa.local.toml.ornek`). Fiyat eşiği bildirimi yoktur.
