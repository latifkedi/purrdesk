# Purrdesk

Purrdesk, yapay zekâ ajanlarını (Claude Code, Antigravity, Codex) kalıcı terminallerde çalıştıran, kişisel bilgi deposu (vault) ile git çalışma ağaçlarının durumunu tek pencerede gösteren yerel masaüstü komuta masasıdır.

> 0.4.2'den itibaren uygulamanın adı **Purrdesk** (eski adı Masa). İç tanımlayıcılar (`masa.exe`, `masa_daemon`, `masa.toml`, `MASA_*` değişkenleri, `masa_hook`/`masa_mcp`) şimdilik aynı kalır; kurulu Masa, Purrdesk kurulumuyla aynı klasörde yükseltilir.

## Purrdesk Nedir?

- **Kabuk (`shell/`):** Tauri 2 tabanlı hafif masaüstü kabuğu. Pencere yaşam döngüsü, sistem tepsisi, tek örnek kilidi, masaüstü bildirimleri ve arka uç sürecini (`masa_daemon`) bulma/başlatma görevlerini üstlenir; iş mantığı barındırmaz (bkz. `docs/kabuk-komutlari.md`).
- **Arka Uç (`daemon/`):** Python 3.14, FastAPI, `uvicorn` ve `pywinpty` üzerinde çalışan bağımsız yerel sunucu (`127.0.0.1`, kullanıcı başına otomatik port; gerçek port `data/runtime/daemon.json`). Pencere kapansa bile terminalleri ve ajan oturumlarını canlı tutar; kontrol mesajları için JSON WebSocket, her terminal için ikili WebSocket sunar.
- **Arayüz (`ui/`):** React 19, TypeScript, Vite ve `xterm.js` ile yazılmış arayüz. Yalnızca yerel WebSocket üzerinden daemon ile konuşur.
- **Protokol (`protocol/`):** Daemon'daki Pydantic modellerinden otomatik üretilen JSON Schema ve TypeScript tipleri.
- **Veri (`data/`):** Git dışı çalışma zamanı klasörü (`masa.db`, `runtime/daemon.json`, `runtime/window.json`, `runtime/daily-brief.json`, `logs/`).

## Gereksinimler

- **İşletim Sistemi:** Windows 10 / 11 (64-bit, ConPTY ve WebView2 destekli)
- **Python:** Python 3.14+ ve depo kökünde `.venv` sanal ortamı (`pywinpty` dahil)
- **Node.js:** Node.js 22.22.2+, 24.15.0+ ya da 26+ (bkz. `ui/package.json` içindeki `engines`) ve `npm` (`ui/` bağımlılıkları ve derlemesi için)
- **Rust:** Rust (`stable`, MSVC araç zinciri) ve Cargo (`shell/src-tauri` derlemesi için)

> **Kural:** Paketler sisteme global olarak (`pip install`, `npm install -g`) kurulmaz; tüm Python paketleri `.venv` içine, Node paketleri `ui/node_modules` içine kurulur.

## Kurulum

1. **Python sanal ortamını oluşturun ve paketleri kurun:**

   ```powershell
   cd <DEPO_YOLU>
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".\daemon[dev]" pywinpty
   ```

2. **Arayüz bağımlılıklarını kurun ve üretim paketini derleyin:**

   ```powershell
   cd <DEPO_YOLU>\ui
   npm ci
   npm run build
   ```

3. **Makineye özgü ayarları yapılandırın (isteğe bağlı):**

   Varsayılan ayarlar `masa.toml` içindedir. Makineye özgü yolları (`vault_root`, `code_root`) veya portu değiştirmek için `masa.local.toml.ornek` dosyasını `masa.local.toml` olarak kopyalayıp düzenleyin:

   ```powershell
   cd <DEPO_YOLU>
   Copy-Item masa.local.toml.ornek masa.local.toml
   ```

4. **Tauri kabuğunu (`masa.exe`) derleyin:**

   ```powershell
   cd <DEPO_YOLU>\shell\src-tauri
   cargo build --release
   ```

   Üretilen çalıştırılabilir dosya: `<DEPO_YOLU>\shell\src-tauri\target\release\masa.exe`.

## Çalıştırma

### Masaüstü Uygulaması (`masa.exe`)

Derlenen `<DEPO_YOLU>\shell\src-tauri\target\release\masa.exe` dosyasını doğrudan çalıştırın.

- Kabuk açılırken `data/runtime/daemon.json` ve `GET /health` üzerinden çalışan bir daemon arar; bulamazsa `.venv\Scripts\pythonw.exe -m masa_daemon` sürecini arka planda kopuk (detached) olarak başlatır.
- Pencerenin sağ üstteki `X` düğmesi uygulamayı sistem tepsisine gizler.
- Sistem tepsisi menüsünden **Göster**, **Çık** (arayüz kapanır, daemon ve terminaller arka planda çalışmaya devam eder) veya **Çık ve terminalleri kapat** (onay alarak daemon'u ve açık terminalleri sonlandırır) seçenekleri kullanılır.

### Daemon'u Tek Başına Çalıştırma

Geliştirme veya tanı amacıyla daemon'u konsolda doğrudan başlatmak için:

```powershell
cd <DEPO_YOLU>
$env:PYTHONPATH = "<DEPO_YOLU>\daemon\src"
.\.venv\Scripts\python.exe -m masa_daemon --root <DEPO_YOLU>
```

## Hook Kurulumu (Claude Code)

Purrdesk, Claude Code oturumlarının durumunu (`running`, `tool`, `permission`, `your_turn` vb.) terminal çıktısından tahmin etmek yerine `tools/masa_hook.py` köprüsüyle kanıtlı olarak izler. Ayrıntılar `docs/hook-kurulum.md` belgesindedir.

- **Kurulum:** Mevcut `~/.claude/settings.json` dosyasının zaman damgalı yedeğini (`settings.json.masa.<tarih>.bak`) alır ve mevcut hook'lara dokunmadan yalnız Purrdesk hook kayıtlarını ekler:

  ```powershell
  .\.venv\Scripts\python.exe <DEPO_YOLU>\tools\masa_hook.py --install
  ```

- **Kaldırma:** Yalnızca Purrdesk'e ait hook girdilerini kaldırır (öncesinde yine `.bak` yedeği alır):

  ```powershell
  .\.venv\Scripts\python.exe <DEPO_YOLU>\tools\masa_hook.py --uninstall
  ```

## Günlük Bakış Zamanlanmış Görevi

Ana ekrandaki **Günlük Bakış** kartı (`data/runtime/daily-brief.json`), Purrdesk daemon'u dış ağa çıkmadan ayrı bir toplayıcı betik (`tools/daily_brief.py`) tarafından güncellenir.

> **Önemli:** Zamanlanmış görev **kendiliğinden kurulmaz**; yalnızca kullanıcı istediğinde elle kurulur.

- **Tek seferlik elle çalıştırma:**

  ```powershell
  .\.venv\Scripts\python.exe <DEPO_YOLU>\tools\daily_brief.py
  ```

- **Windows Görev Zamanlayıcı'ya kaydetme (varsayılan 30 dakikada bir):**

  ```powershell
  powershell -ExecutionPolicy Bypass -File <DEPO_YOLU>\tools\install_daily_brief_task.ps1
  ```

- **Zamanlanmış görevi kaldırma:**

  ```powershell
  powershell -ExecutionPolicy Bypass -File <DEPO_YOLU>\tools\install_daily_brief_task.ps1 -Uninstall
  ```

## Testler ve Doğrulama (`kontrol.cmd`)

Depo kökündeki `kontrol.cmd`, projedeki tüm doğrulama adımlarını sırasıyla çalıştırır:

1. `daemon`: `pytest` birim ve bütünleşik testleri
2. `ui`: Üretilen protokol tipleri (`protocol.gen.ts`) için sıkı `tsc` kontrolü
3. `ui`: `tsc --noEmit`, `eslint` ve `vitest run`
4. `shell`: `cargo clippy --release -- -D warnings` ve `cargo test` (gerekirse önce `ui/dist` derlenir)
5. `ui`: Playwright uçtan uca testleri (Microsoft Edge kullanır)
6. `tools/surum.py --check` ile sürüm numaralarının tutarlılık kontrolü
7. `protocol`: `tools/gen_protocol.py --check` ile şema/tip güncelliği kontrolü

Çalıştırmak için:

```powershell
cd <DEPO_YOLU>
.\kontrol.cmd
```

Yalnız kabuk Rust birim testlerini çalıştırmak için:

```powershell
cd <DEPO_YOLU>\shell\src-tauri
cargo test
```

## Sorun Giderme

- **Daemon portu:** Port sabit değildir; her Windows kullanıcısına ve kuruluma 38400-39399 aralığında kendi portu otomatik verilir (aynı PC'de iki kullanıcı çakışmaz). Gerçek port `data/runtime/daemon.json` içindedir. `masa.local.toml` içindeki `[daemon] port` yalnız tercihtir; doluysa otomatik porta geçilir.
- **Boş port bulunamadı (`Daemon için boş port bulunamadı`):**
  Denenen bütün adaylar başka programlarda. `masa.local.toml` içinde `[daemon] port` ile boş bir port verip Purrdesk'i yeniden başlatın.
- **Takılı kalmış eski daemon:**
  Aynı kurulumda tek daemon çalışır (`data/runtime/daemon.lock`). Eski bir `pythonw.exe` / `python.exe` (`masa_daemon`) süreci yanıt vermiyorsa Görev Yöneticisi'nden veya PowerShell'den (`Stop-Process`) sonlandırıp Purrdesk'i tekrar açın.
- **"Daemon çalışmıyor" ekranı:**
  Daemon bağlantısı koptuğunda arayüzde bu ekran görünür. Kabuk daemon'u 30 saniye içinde hazır edemezse ekranın başlığı "Purrdesk başlatılamadı" olur ve nedeni gösterilir. İki durumda da:
  - `.venv\Scripts\pythonw.exe` dosyasının var olduğundan ve `masa_daemon` paketinin `.venv` içine kurulu olduğundan emin olun.
  - Ekrandaki **Yeniden Dene** düğmesiyle bağlantıyı tazeleyin veya **Günlüğü aç** düğmesiyle hata kaydını inceleyin.
- **Günlük klasörü (`data/logs`):**
  Kabuk ve daemon çalışma günlükleri `<DEPO_YOLU>\data\logs\` altında tutulur (`shell.log` vb.). Güvenlik kuralı gereği oturum token'ları, prompt metinleri ve terminal içerikleri günlüklere asla yazılmaz.
