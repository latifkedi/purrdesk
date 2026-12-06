# Masa — Tauri Kabuk İzinleri ve Özel Komutlar (§4.8, K1, K13)

Masa'nın Tauri 2 kabuğu (`shell/src-tauri/`) iş mantığı içermez; yalnızca pencere yaşam döngüsü, sistem tepsisi, tek örnek (single-instance) kilidi, daemon sürecini bulma/başlatma ve masaüstü bildirimlerinden sorumludur.

Arayüz (`ui/`) genel kabuk çalıştırma (`shell:allow-execute`), dosya sistemi okuma/yazma (`fs:*`) veya SQLite erişim iznine sahip değildir. `shell/src-tauri/capabilities/default.json` içinde yalnız pencere sürükleme (`core:window:allow-start-dragging`), pencere teması ve zemin rengi (`core:window:allow-set-theme`, `core:window:allow-set-background-color`; açık/koyu tema seçimi için), olay dinleme (`core:event:allow-listen`, `core:event:allow-unlisten`) ve bildirim (`notification:default`) izinleri açıktır.

Plan §4.8'deki "en az ayrıcalık" ilkesi doğrultusunda kabukta tanımlanan 5 özel Tauri komutu (`invoke_handler`) ve güvenlik gerekçeleri aşağıdadır:

## 1. `daemon_info`
- **Amaç:** Çalışan Masa daemon'unun portunu ve oturum token'ını (`data/runtime/daemon.json`) arayüze iletmek; daemon çalışmıyorsa kopuk süreç (`pythonw -m masa_daemon`) olarak başlatıp `/health` yanıtını beklemek.
- **Güvenlik sınırı:** Token her daemon başlangıcında yeniden üretilir ve yalnızca bu komutun yanıtında bellekte arayüze geçer; günlüğe (`data/logs/shell.log`), konsola, SQLite'a veya vault'a asla yazılmaz.

## 2. `open_logs`
- **Amaç:** Bağlantı hatası ("Daemon çalışmıyor") veya tanı ekranındaki "Günlüğü aç" düğmesinden günlük klasörünü Windows Gezgini'nde açmak (Şef kararı, 14.11).
- **Güvenlik sınırı:** Komut arayüzden hiçbir argüman veya yol almaz; hedef her zaman sabit `<data_dir>/logs` klasörüdür. Arayüz bu komutla keyfi bir klasör veya dosya açamaz.

## 3. `quit_app`
- **Amaç:** Tepsi menüsünden "Çık ve terminalleri kapat" seçildiğinde arayüz `daemon.shutdown` isteğini tamamladıktan sonra pencere konumunu (`data/runtime/window.json`) kaydedip kabuk sürecini temizce sonlandırmak.
- **Güvenlik sınırı:** Parametre almaz; yalnızca pencere durumunu kaydeder ve `app.exit(0)` çağırır.

## 4. `open_url`
- **Amaç:** Günlük Bakış (P14b) kartındaki dış haber başlığı bağlantılarını kullanıcının varsayılan tarayıcısında açmak.
- **Güvenlik sınırı:** Genel `shell:allow-open` izni yerine yalnız `validate_http_url` doğrulamasından geçen adresleri `rundll32 url.dll,FileProtocolHandler` ile açar:
  - Yalnız `http://` ve `https://` şemaları kabul edilir (`file:`, `javascript:`, `data:`, `vbscript:`, `mailto:` vb. reddedilir).
  - Boşluk, kontrol karakterleri ve tırnak (`"`, `'`, `` ` ``) karakterleri reddedilir.
  - Kullanıcı bilgisi (`user:pass@`), ters eğik çizgi (`\`) ve boş sunucu adları reddedilir.
  - Loopback (`127.0.0.0/8`, `::1`, `localhost`, `*.localhost`), özel ağ (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`), link-local (`169.254.0.0/16`, `fe80::/10`, `*.local`), CGNAT (`100.64.0.0/10`), belirsiz (`0.0.0.0`, `::`) ve tam sayı/onaltılık IP gösterimleri reddedilir.

## 5. `send_notification` (bildirim)
- **Amaç:** Bir ajan `permission` ("izin bekliyor") veya `your_turn` ("sıra sende") durumuna geçtiğinde Windows yerel bildirimi göstermek ve bildirime tıklanınca Masa penceresini öne getirip ilgili sekmeye odaklanmak (`masa://notification-click` olayı) (Plan K13).
- **Güvenlik sınırı:** Pencere zaten odaktaysa (`is_focused()`) bildirim gönderilmez. Bildirim sessizdir (`silent()`), yalnız başlık, kısa durum metni ve oturum/terminal/proje kimliklerini (`sessionId`, `terminalId`, `projectId`) taşır; prompt veya terminal içeriği taşımaz.
