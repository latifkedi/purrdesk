# Masa — Herkese Açık Yayın (Public Release) ve Otomatik Güncelleme Rehberi

Bu belge, Masa'yı özel geliştirme deposundan **temiz, geçmişsiz herkese açık GitHub deposuna** aktarma, minisign imza anahtarı üretme, GitHub Releases üzerinden ücretsiz otomatik güncelleme dağıtma ve Windows SmartScreen imzalama adımlarını özetler.

> **Temel ilke:** Özel geliştirme deposu doğrudan public yapılmaz. Geçmişte yerel yollar, kişisel not adları veya deneme verileri kalmış olabileceğinden **yeni bir public depo** açılır ve yalnız `tools/yayin_hazirla.py` kapısından 0 bulguyla geçen, etiketli ve elle `denendi: true` işaretlenmiş sürümler aktarılır.

---

## 1. Tek Seferlik Kurulum: Minisign Anahtar Üretimi (Elle Yapılır)

Tauri v2 güncelleyicisi her güncelleme paketini **Ed25519 (minisign)** ile doğrular.

> **KRİTİK GÜVENLİK KURALI:** Özel anahtar (`*.key`) **ASLA** git deposuna, `docs/` altına, vault'a veya ekran görüntülerine konmaz. Özel anahtar kaybolursa kurulu kullanıcılar bir sonraki sürüme otomatik geçemez (elle yeniden kurulum gerekir); bu yüzden çevrimdışı güvenli yedekte saklayın.

1. Depo dışındaki güvenli bir klasörde anahtar çiftini üretin:

   ```powershell
   cd ui
   npx tauri signer generate -w "$env:USERPROFILE\.tauri\masa-updater.key"
   ```

   Komut güçlü bir parola ister ve iki çıktı verir:
   - **Özel anahtar dosyası:** `%USERPROFILE%\.tauri\masa-updater.key` (yalnız sizde ve GitHub Secrets'ta kalır)
   - **Açık anahtar (`*.key.pub`):** Base64 metin — herkese açıktır, uygulamaya gömülür.

2. Açık anahtarı (`masa-updater.key.pub` içeriğini) `shell/src-tauri/tauri.conf.json` dosyasına koyun ve `OWNER` yerine gerçek GitHub kullanıcı/örgüt adını yazın:

   ```json
   "plugins": {
     "updater": {
       "pubkey": "<ACIK_ANAHTAR_BASE64>",
       "endpoints": [
         "https://github.com/<OWNER>/masa/releases/latest/download/latest.json"
       ],
       "windows": {
         "installMode": "passive"
       }
     }
   }
   ```

3. Public GitHub deposunda **Settings → Secrets and variables → Actions → New repository secret** yolundan iki secret ekleyin:
   - `TAURI_SIGNING_PRIVATE_KEY`: `masa-updater.key` dosyasının tam içeriği
   - `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`: anahtar üretirken belirlediğiniz parola

4. Public depoda **Settings → Code security → Secret scanning** ve **Push protection** seçeneklerini açın (public depolarda ücretsizdir).

---

## 2. Adım Adım Sürüm Yayınlama Akışı

Yalnız **etiketli** ve **elle denenmiş** (`denendi: true`) sürümler yayınlanır.

### Adım 1 — Sürüm numarasını eşitle ve yerel doğrulamayı koş
```powershell
.\.venv\Scripts\python.exe tools/surum.py --set 0.3.0
.\.venv\Scripts\python.exe tools/surum.py --check
.\kontrol.cmd
```
- `stable` kanal için yalnız `X.Y.Z` (ön sürüm eki yok).
- `preview` kanal için `X.Y.Z-beta.1` veya `X.Y.Z-rc.1` kullanılabilir.

### Adım 2 — Elle dene ve `denendi` bayrağını işaretle
Kurulum paketini (`tools/derle.py --kurulum --no-bump`) yerel makinede kurup temel akışları (açılış, terminal, proje sayfası, ayarlar, güncelleme denetimi) elle doğrulayın. Doğrulama geçince manifesti işaretleyin:

```powershell
.\.venv\Scripts\python.exe tools/yayin_hazirla.py --denendi-isaretle --kanal stable --surum 0.3.0 --not "Elle kurulum ve duman testi gecti"
```

Bu komut `tools/yayin-manifest.json` dosyasını `denendi: true` ve günün tarihiyle günceller. Ardından `master` dalına commit atıp sürüm etiketini oluşturun:

```powershell
git add VERSION tools/yayin-manifest.json shell/ daemon/ tools/ ui/
git commit -m "Sürüm 0.3.0 (yayın hazır)"
git tag -a v0.3.0 -m "Masa v0.3.0"
```

### Adım 3 — Temiz, geçmişsiz public ağacı üret
Depo dışındaki ayrı bir klasöre temiz public ağacı çıkarın:

```powershell
.\.venv\Scripts\python.exe tools/yayin_hazirla.py --hedef C:\Temp\masa-public --ref master --temizle
```

Araç sırasıyla şunları zorunlu kılar (tek ihlalde hedefi silip `1` ile durur):
1. `tools/yayin-manifest.json` içinde `channel` (`stable` veya `preview`), `tag == v<VERSION>`, `denendi === true` ve geçerli `deneme_tarihi`.
2. `v<VERSION>` git etiketinin tam olarak `master` commit'ine işaret etmesi.
3. `git archive` ile geçmişsiz çıkarma; `data/`, `legacy/`, `.runtime/`, `.claude/`, `masa.local.*`, `.env*`, kasa/veritabanı dosyalarının dışlanması; `CLAUDE.md`, `AGENTS.md` ve `masa.toml` dosyalarının public sürüme nötrleştirilmesi.
4. `tools/iz_kapisi.py` (kişisel ad, kullanıcı yolu, vault adı, hassas notlar: **0 engelleyici**).
5. Gitleaks benzeri sır taraması (`sir_tara`: API anahtarı, token, özel anahtar, yüksek entropili sır: **0 bulgu**).

### Adım 4 — Public depoya aktar ve yayını tetikle
Temiz klasördeki dosyaları public deponun yerel kopyasına aktarın. Kopyalama silmez: özel depoda silinen dosyalar public'te kalır (0.6.3'te 110 dosya kaldı ve protokol sözleşme testini kırdı). Bu yüzden kopyaladıktan sonra eski dosyaları listeleyin, listeyi gözden geçirip kaldırın, sonra commit atıp etiketi pushlayın:

```powershell
.\.venv\Scripts\python.exe tools/public_esitle.py --kaynak C:\Temp\masa-public --public <public-kopya>
.\.venv\Scripts\python.exe tools/public_esitle.py --kaynak C:\Temp\masa-public --public <public-kopya> --uygula
```

Yalnız public'e ait dosyalar (topluluk dosyaları, GitHub Pages sitesi) `tools/public_esitle.py` içindeki `PUBLIC_YALNIZ` listesiyle korunur; yeni bir public'e özgü dosya eklerseniz listeye de ekleyin.

```powershell
git push origin main
git push origin v0.3.0
```

`v*` etiketi pushlandığında `.github/workflows/release.yml` otomatik olarak çalışır:
1. `gate` işi manifesti (`denendi: true` + etiket eşleşmesi), sır taramasını, protokol şemasını ve testleri doğrular.
2. `build-windows` işi gömülü Python + wheel + U2 `manifest.json` + NSIS kancalarını hazırlar, `tauri-action` ile imzalı NSIS setup `.exe`, `.sig` ve `latest.json` üretip **taslak (Draft) GitHub Release** oluşturur. `TAURI_SIGNING_PRIVATE_KEY` sırrı yoksa iş düşmez: yerel `tools/derle.py` gibi **imzasız önizleme** derler (`createUpdaterArtifacts=false`, `.sig` ve `latest.json` yok), sürüm adına "(unsigned)" ekler ve Actions özetine uyarı yazar. Sır eklenince imzalı yol kendiliğinden kullanılır.
3. Taslak yayındaki kurulum dosyasını ve `SHA256SUMS.txt` özetini doğruladıktan sonra GitHub arayüzünden **Publish release** düğmesine basın.

### Skill paketleme: yerel nötrleştirme politikası (fail-closed)

Skill'ler `tools/skill_disa_aktar.py` ile paketlenir; kişisel/proje adı nötrleştirme tablosu git dışı `tools/skill_politika.local.toml` dosyasındadır (örnek: `tools/skill_politika.local.toml.ornek`). Dosya yoksa ya da `[notr_degistir]` boşsa paketleme HATA ile durur (`--politika` ile özel politika verilse de yerel katman uygulanır); boş/görünmez/yalnız ayırıcı anahtar ve `.ornek` uzantılı dosya reddedilir. Terim araması katlanmış görünümde (büyük/küçük, Türkçe İ/ı, aksan, gizli karakter farkı gözetilmez) ve **kelime sınırlıdır**: kısa terim (`Ada`) `metadata` içinde eşleşmez; çok parçalı terimde parçalar arası boşluk/satır sonu/tire/alt çizgi/nokta serbest ya da yoktur (`Proje Gizli` = `proje-gizli` = `ProjeGizli`). İçerik UTF-8/UTF-16LE/BE/cp1254, URL (`%xx`, iki kat) / JSON (`\uXXXX`) çözümlü, dosya yolu (`/` dahil) taranır; hata iletisinde terimli yol `***` yazılır. Kendi skill'lerimizde kalan terim tüm paketi durdurur; üçüncü taraf skill'de eşleşme yalnız o skill'i dışarıda bırakır (`kisisel-terim`). Arşiv (zip/7z/tar/gz/bz2/rar/whl vb., uzantı ya da imza) ve metin olarak çözülemeyen ikili (görsel/font dışı) içeren skill paketlenmez. Office/ODF (docx/xlsx/pptx/odt/ods/odp) sınırlı açılır (≤200 üye, açılmış ≤16 MiB; `..`/mutlak yol, makro `.bin`, OLE ve iç içe arşiv → skill dışarıda), XML üyeleri terim taramasından ve iz kapısından geçer. PDF'in ham metni ve FlateDecode akışları (≤16 MiB) taranır; başka süzgeç ya da çözülemeyen akışta skill dışarıda. Testte sentetik politika için `MASA_SKILL_POLITIKA_YEREL=<dosya>` kullanılır; yalnız test bağlamında (pytest ya da `MASA_SKILL_POLITIKA_TEST=1`) kabul edilir, prod derlemede set ise derleme durur. Gerçek dosya asla commit edilmez.
- Bilinen sınırlar: Base64 ve benzeri kodlanmış içerik; izinli görsel/font dosyalarının sıkıştırılmış gömülü metin blokları (ör. PNG `zTXt`; düz `tEXt` taranır); PDF'de glif/hex kodlu yazı tipi metni; içerikte `/` ile bölünmüş terim (yalnız yolda ayırıcı sayılır); tek parçalı terimin ayırıcıyla bölünmüş hali (`ÖrnekProje` ≠ `Örnek-Proje`: gerekiyorsa iki yazımı da tabloya ekleyin). Kendi skill'lerde terimi kodlanmış biçimde tutmayın.

### Kanal ayrımı (`stable` vs `preview`)
- **Kararlı (`stable`):** GitHub Release `prerelease: false` olarak yayınlanır; `/releases/latest/download/latest.json` otomatik olarak son kararlı sürüme yönlenir.
- **Önizleme (`preview`):** `channel: "preview"` etiketleri `prerelease: true` olarak yayınlanır. GitHub'ın `/releases/latest/` yolu önizleme sürümlerini atlar; bu yüzden önizleme kullanıcıları için `preview` etiketli sabit bir release altında `latest.json` yayımlanır (`.../releases/download/preview/latest.json`).

### Python daemon ve U2 korumalı güncelleme uyumu
Kullanıcı uygulama içinden **İndir ve kur** dediğinde:
1. Kabuk (`shell/src-tauri/src/updater.rs`) önce kurulum paketini indirip minisign imzasını doğrular (hata olursa çalışan daemon'a dokunulmaz).
2. Doğrulama geçince `daemon.json`'daki PID'in gerçekten bu kurulum klasöründeki Python daemon'ı olduğu doğrulanır ve süreç güvenle sonlandırılır (`.exe`/`.pyd`/`.dll` kilidi kalmaz).
3. NSIS `passive` modda başlar; mevcut U2 `NSIS_HOOK_PREINSTALL` (`tools/guncelle.py --hazirla` ile SQLite + manifest yedeği) ve `NSIS_HOOK_POSTINSTALL` (`--yerinde` ile yetim temizliği) kancaları kullanıcı verisini koruyarak yükseltmeyi tamamlar.

---

## 3. Windows SmartScreen ve Kod İmzalama Notu

- **Minisign vs Authenticode:** Tauri'nin `minisign` anahtarı yalnızca uygulama içi güncelleme bütünlüğünü doğrular; Windows SmartScreen'in "Bilinmeyen yayımcı" uyarısını kaldırmaz. SmartScreen için Authenticode (PE) kod imzası gerekir.
- **Önerilen ücretsiz yol — SignPath Foundation (https://signpath.org/):**
  - OSI onaylı bir açık kaynak lisansı seçildiğinde, herkese açık GitHub Actions üzerinden tekrar üretilebilir şekilde derlenen projelere **ücretsiz HSM tabanlı Authenticode imzası** sağlar.
  - Başvuru koşulları: açık kaynak (OSI) lisans, public repo, CI'dan doğrudan imzalama politikası (yerel makineden key indirme yok), açık güvenlik/katkı politikası.
  - Windows UAC/SmartScreen penceresinde yayımcı adı *"SignPath Foundation"* görünür.
- **Alternatif — Azure Artifact Signing:** Aylık ~$9.99 (Temel plan), ancak kurumsal doğrulama ve belirli bölge/geçmiş şartları gerektirir; bireysel geliştirici için başlangıçta SignPath Foundation çok daha uygundur.
- **SignPath kabulüne kadar ara önlem:** Her yayını önce **Draft Release** olarak açın, `SHA256SUMS.txt` ekleyin ve README'de ilk kurulumdaki SmartScreen uyarısını şeffafça açıklayın.

---

## 3b. Gömülü Python (K2 / v0.4-P7 denetimi)

- Kurulum exe'si Python içinde taşır; kullanıcıda Python gerekmez. `tools/runtime_hazirla.py`: python-build-standalone 3.14 `install_only_stripped` (sürüm + SHA-256 sabit, derleme zamanında indirilir, hash uyuşmazsa durur) → `runtime\python\`; daemon bağımlılıkları `wheels\` altında `--hash` kilitli; kurulumda `.venv` gömülü runtime'dan, `pip --no-index --isolated --no-cache-dir` ile kurulur. Daemon `.venv\Scripts\pythonw.exe` ile başlar; geliştirici `MASA_PYTHONW` ile sistem Python'unu seçer.
- Bilinçli sapma: kaynak python.org "embeddable" zip'i değil, GitHub'daki astral-sh/python-build-standalone yayınıdır (sabit SHA-256). Embeddable paket `venv`/`ensurepip` içermez; `.venv`, hook'lar ve U2 akışı bunlara dayanır. python.org'a geçiş ayrı karardır.
- İzolasyon: daemon `-I -B -X utf8` (yalıtılmış kip) ile başlar, `daemon/src` ortamla değil argümanla eklenir; daemon ortamına hiçbir değişken eklenmez, böylece açılan kullanıcı terminalleri kullanıcının kendi ortamını (PYTHON* dahil) aynen görür ve daemon'un kendi `daemon/src`'si terminallere/bileşenlere PYTHONPATH ile geçmez. Kurulum adımları tüm `PYTHON*/PIP_*/VIRTUAL_ENV`'i temizler (allowlist), `PYTHONSAFEPATH` + python klasörü cwd ile, pip `-I` ile koşar; kaldırıcı (`PREUNINSTALL`) `-I` ile çalışır. Geliştirici `MASA_PYTHONW` ile sistem Python'u seçerse kullanıcı site-packages'ı daemon'a görünmez (bağımlılıklar `.venv`'de olmalı).
- Çıkış 7 yalnız K2 öncesi (Python'suz/.venv'siz) kurulumun korumalı güncellemesinde çıkar; yedek alınamadığı için veri korunarak durulur. Sıfırdan kurulumda çıkmaz.
- Bilinen not: `pythonw.exe` bazı antivirüslerde yanlış pozitif verebilir; kod imzası (SignPath) bunu azaltır.

## 4. Public README Taslağı (İngilizce + Kısa Türkçe)

Public depo kökündeki `README.md` için önerilen taslak:

```markdown
# Masa

A local-first desktop command center for AI coding agents on Windows.
Run persistent agent terminals (Claude Code, Antigravity, Codex), track your Markdown knowledge vault and git worktrees, and review session activity in one window — without sending your data to any cloud server.

## Highlights
- **Persistent Agent Terminals:** Tauri v2 shell + detached local Python daemon (`127.0.0.1` only) keep terminals and agent sessions alive even when the window is closed to the system tray.
- **Proof-Based Agent Status:** Tracks Claude Code session states (`running`, `tool`, `permission`, `your_turn`) via local hooks instead of scraping terminal text.
- **Privacy & Security First:** Strict `127.0.0.1` binding, per-launch auth tokens, minimal Tauri capabilities, E0–E4 vault sensitivity gate (fail-closed), and zero prompt/terminal logging.
- **Protected Updates:** Signed (`minisign`) updates via GitHub Releases with pre-install SQLite and manifest backup.

## Requirements
- Windows 10 / 11 (64-bit, ConPTY + WebView2)
- Installer includes embedded Python runtime (no global package installs).
- For development: Python 3.14+ (`.venv`), Node.js 20+, Rust stable (MSVC).

## Quick Start (Development)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\daemon[dev]" pywinpty
cd ui && npm ci && npm run build
Copy-Item masa.local.toml.ornek masa.local.toml
cd ..\shell\src-tauri && cargo build --release
```

## SmartScreen Notice
Until open-source Authenticode signing (SignPath Foundation) is active, Windows SmartScreen may show an "Unknown publisher" warning on first install. You can verify the installer hash against `SHA256SUMS.txt` attached to each GitHub Release.

---

## Türkçe Özet
**Masa**, Windows üzerinde yapay zekâ kodlama ajanlarını (Claude Code, Antigravity, Codex) kalıcı terminallerde çalıştıran, Markdown bilgi deposu (vault) ile git çalışma ağaçlarını tek pencerede izleyen yerel masaüstü komuta masasıdır. Yalnız `127.0.0.1` üzerinde çalışır, harici sunucuya veri göndermez ve imzalı (minisign) güncellemeleri destekler. Kurulum ve geliştirme adımları için yukarıdaki **Quick Start** bölümüne ve `docs/YAYIN.md` belgesine bakın.
```

---

## 5. Lisans Önerisi (Yalnız Öneri — `LICENSE` Dosyası Henüz Eklenmedi)

Public depoya geçmeden önce köke tek bir OSI onaylı `LICENSE` dosyası eklemeniz gerekir (SignPath Foundation başvurusu için de OSI lisansı şarttır). İki ana seçenek:

| Lisans | Özet | Artılar | Dikkat Edilecekler |
|---|---|---|---|
| **MIT** *(Önerilen — en sade)* | Telif bildirimi korunduğu sürece ticari/kişisel serbest kullanım, değişiklik ve dağıtım. | Çok kısa, geliştirici dostu, Masa'nın kendi skill'lerinde hâlihazırda MIT kullanılıyor (`U5`), sıfır sürtünme. | Açık patent hibesi maddesi içermez. |
| **Apache-2.0** *(Kurumsal/patent korumalı)* | MIT'e benzer serbest kullanım + açık patent hibesi ve değişiklik bildirimi zorunluluğu. | Katkıcı ve kullanıcılar için net patent koruması; büyük açık kaynak projelerde standart. | Lisans metni daha uzun; dağıtılan paketlerde `NOTICE` bakımını gerektirir. |

**Öneri:** Masa'nın kendi paketlenmiş skill'leri zaten **MIT** ile işaretlendiği için tüm proje genelinde tutarlılık adına **MIT** ile başlamak en sade seçimdir; ileride dış katkıcı sayısı artıp patent güvencesi önem kazanırsa **Apache-2.0** tercih edilebilir. Karar verdikten sonra seçilen lisans metnini repo köküne `LICENSE` olarak ekleyin.
