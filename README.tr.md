<div align="center">

<img src="docs/assets/img/icon-192.png" alt="Purrdesk logosu: bir kenarın ardından bakan kara kedi" width="96" height="96">

# Purrdesk

**Tüm yapay zekâ ajanların için tek masa. Üçü çalışıyor; hangisinin seni beklediğini Purrdesk söyler.**

Purrdesk, Claude Code, Antigravity ve Codex'i gerçek terminallerde yan yana çalıştıran, pencereyi kapatsan da canlı tutan ve yalnız bir ajan seni beklerken devreye sokan, yerel öncelikli bir Windows uygulamasıdır.

[**Site**](https://latifkedi.github.io/purrdesk/tr/) &nbsp;·&nbsp; [**İndir v0.4.2-preview**](https://github.com/latifkedi/purrdesk/releases/tag/v0.4.2-preview) &nbsp;·&nbsp; [English](README.md) &nbsp;·&nbsp; [Yol haritası](#yol-haritası) &nbsp;·&nbsp; [Gizlilik](#gizlilik-ve-güvenlik) &nbsp;·&nbsp; [Katkı](CONTRIBUTING.md)

![Sürüm](https://img.shields.io/badge/%C3%B6nizleme-v0.4.2--preview-ffd166?labelColor=120c18)
![Platform](https://img.shields.io/badge/platform-Windows%2010%20%C2%B7%2011-6cc7ff?logo=windows&logoColor=white&labelColor=120c18)
![Lisans](https://img.shields.io/badge/lisans-MIT-978ba6?labelColor=120c18)

<br>

<a href="https://github.com/latifkedi/purrdesk/releases/tag/v0.4.2-preview">
  <img src="docs/assets/demo.gif" alt="Purrdesk canlı demo: ana ekran, ajan çalışma alanı, odak kartı, ikinci beyin ve özellikler" width="900">
</a>

<sub><b>v0.4.2-preview</b> Windows 10/11 için yayında (<a href="https://github.com/latifkedi/purrdesk/releases/download/v0.4.2-preview/Purrdesk-Setup-0.4.2.exe">kurulumu indir</a> · imzasız önizleme · MIT kaynak kod).</sub>

</div>

---

## Neden

Aynı anda birkaç kod ajanı çalıştırmak güçlü ama dağınık bir iş: terminal sekmeleri birikir, biri senden "evet" beklerken sen ötekini okursun, bir sonraki oturum da kimse nerede kalındığını yazmadığı için sıfırdan başlar.

Purrdesk, Windows için yerel bir masaüstü uygulaması: her ajanı tek pencereye koyar, pencere kapansa da canlı tutar, sana ihtiyaç duyanı öne çıkarır ve hepsine düz Markdown'da ortak bir hafıza verir.

## Üç temel özellik

1. **Her ajan için tek masa.** Claude Code, Antigravity, Codex ya da herhangi bir kabuk; her biri gerçek bir terminal sekmesinde. Terminalleri yerel daemon tutar, pencereyi kapatmak oturumu öldürmez.
2. **Kimin seni beklediğini söyler.** Hook köprüsü her ajanın gerçekte ne yaptığını bildirir. İzin istekleri, tam komutla ve tek tık İzin ver / Reddet ile odak kartına çıkar.
3. **Düz Markdown'da ortak hafıza.** Devir notları, kararlar ve skill'ler içeren Obsidian uyumlu vault: sıradaki ajan, hangi araçta olursa olsun, öncekinin kaldığı yerden devam eder.

## Özellikler

- **Ajan masası:** Claude Code, Antigravity, Codex ya da herhangi bir kabuk; her biri gerçek bir terminal sekmesinde. Sekmeler, bölünmüş paneller, <kbd>Ctrl</kbd> + <kbd>K</kbd> komut paleti.
- **Kapanmayan terminaller:** Terminaller yerel daemon'da yaşar; pencereyi kapatıp açınca her şey yerinde.
- **Güvenilir durum:** Hook köprüsü ajanın gerçekte ne yaptığını bildirir: çalışıyor, araç kullanıyor, izin bekliyor, sıra sende, hata.
- **Odak kartı:** İzin istekleri tam komutla ve tek tık İzin ver / Reddet ile ana ekranın en üst katmanına çıkar.
- **Dahili tarayıcı ve şifre kasası:** "Ajanla paylaş" ile sayfayı ajana göster; formu kasa doldurur, şifre ajana asla dönmez. Bitwarden, 1Password, Chrome'dan içe aktarma.
- **İkinci beyin:** Obsidian uyumlu Markdown vault: devir notları, kararlar, oturum geçmişi, fikirler, inbox.
- **MCP sunucusu:** `tools/masa_mcp.py`, ajanın Purrdesk'ten proje, devir notu, ajan durumu, git durumu ve geçmiş araması sormasını sağlayan küçük bir stdio MCP sunucusudur. Yerel daemon'a salt-okunur token ile bağlanır, kişisel notları asla döndürmez. İzinle açılan isteğe bağlı araçlar dahili tarayıcıyı sürebilir; kurulum komutu için `python tools/masa_mcp.py --print-config`.
- **Skill'ler:** Vault'ta bir kez yazılan, her projeye ve her ajana bağlanan talimat paketleri.
- **Paneller ve limitler:** Bugün, Ders, Fikirler, Finans, Haberler, Piyasalar, Hava ve sağlayıcı başına kullanım göstergeleri.

## Gizlilik ve güvenlik

- Daemon yalnız `127.0.0.1`'i dinler; her açılışta yeni token. Hesap yok, bulut yok.
- E0-E4 hassasiyet kapısı: ajan yalnız notun seviyesinin izin verdiğini görür.
- Kişisel klasörler ajanlara tamamen kapalıdır.
- Şifreler hiçbir araç sonucunda ya da günlükte yer almaz.
- Paylaşılan web sayfaları güvenilmez veri olarak işaretlenir.
- Etkinlik geçmişi prompt ya da terminal çıktısı tutmaz.

## Ekran görüntüleri

| Ana ekran ve odak | Ajan çalışma alanı | Özellikler ve paneller |
|---|---|---|
| <img src="docs/assets/purrdesk-home.png" alt="Purrdesk ana ekranı" width="290"> | <img src="docs/assets/purrdesk-workspace.png" alt="Purrdesk ajan çalışma alanı" width="290"> | <img src="docs/assets/purrdesk-features.png" alt="Purrdesk özellikler ve paneller" width="290"> |

## İndirme (v0.4.2-preview)

Purrdesk **v0.4.2-preview** erken önizleme Windows kurulumu [GitHub Sürümler sayfasında](https://github.com/latifkedi/purrdesk/releases/tag/v0.4.2-preview) yayında:

- **Kurulum:** [`Purrdesk-Setup-0.4.2.exe`](https://github.com/latifkedi/purrdesk/releases/download/v0.4.2-preview/Purrdesk-Setup-0.4.2.exe) (Windows 10/11 64 bit, 28,32 MB)
- **SHA-256:**
  ```text
  5cf4f9958c6e7b33afe525a33f9370c57de3cd50916646a7cfb621fcd91a7e9a
  ```
- **PowerShell ile doğrulama:**
  ```powershell
  (Get-FileHash .\Purrdesk-Setup-0.4.2.exe -Algorithm SHA256).Hash.ToLower()
  ```

> **İmzasız önizleme uyarısı:** Bu önizleme kurulumu **kod imzalı değildir**; Windows SmartScreen "Windows kişisel bilgisayarınızı korudu" uyarısı gösterebilir (yukarıdaki SHA-256 özetini doğruladıktan sonra *Ek bilgi → Yine de çalıştır* seçilebilir). **Otomatik güncelleme kapalıdır**; yeni sürümler için GitHub Sürümler sayfasını izle ya da [kaynak koddan derle](#kaynak-koddan-derleme).

## 0.4.2-preview'de yenilikler

- **Purrdesk görünür adı ve yerinde yükseltme:** Uygulama adı, kurulum paketi (`Purrdesk-Setup-0.4.2.exe`), pencere başlığı ve sistem tepsisi **Purrdesk** oldu. Kurulu Masa sürümleri klasör taşınmadan, mevcut yollar bozulmadan yerinde yükseltilir.
- **Kullanıcı başına deterministik port:** Aynı bilgisayardaki farklı Windows kullanıcıları için çakışmasız yerel daemon portu otomatik atanır (`data/runtime/daemon.json`).
- **Kullanım limitleri düzeltmesi:** Bayat önbellek kayıtlarının güncel limit gibi görünmesi giderildi; taze yerel ölçümler önceliklendirilir.
- **Saha düzeltmeleri ve kararlılık:** WebView2 hata tanılama ve yeniden deneme akışı, ilk kurulum/tanışma kurtarma ve eski daemon algılama iyileştirildi.

## Kaynak koddan derleme

**0.4.2** sürümünün kaynak kodu bu depoda. Purrdesk, Windows 10/11 üzerinde Python 3.14, Node.js 20 ve kararlı Rust (MSVC) ile derlenir. Kısaca:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\daemon[dev]" pywinpty
cd ui; npm ci; cd ..
.\kontrol.cmd
```

Ayrıntılı geliştirici rehberi: [GELISTIRME.md](GELISTIRME.md). Tasarım notları ve karar kayıtları [`docs/gelistirici/`](docs/gelistirici/) altında.

## SSS

**Verilerim bir yere gidiyor mu?** Daemon yalnız `127.0.0.1`'i dinler; hesap ya da bulut eşitleme yok. Ajanların kendi sağlayıcılarıyla, normal bir terminaldeki gibi konuşur.

**Hangi ajanlar çalışır?** Claude Code, Antigravity ve Codex; ayrıca herhangi bir kabuk. Her ajan CLI'si için kendi aboneliğin gerekir.

**macOS ya da Linux'ta çalışır mı?** Hayır. Şimdilik yalnız Windows 10/11 (ConPTY ve WebView2 gerekir).

**Obsidian gerekli mi?** Hayır. Vault, front matter'lı düz Markdown'dır; Obsidian uyumlu ama Obsidian'a bağımlı değil.

**Ücretsiz mi?** Kaynak kod MIT lisanslı. Purrdesk adı ve logosu ticari markadır, bkz. [TRADEMARKS.md](TRADEMARKS.md).

**Kurulum neden imzasız?** Kod imzalama yol haritasında ve ilk herkese açık sürümden önce gelir.

## Katkı

Fikir, hata bildirimi ve sorular hoş geldin. Önce [CONTRIBUTING.md](CONTRIBUTING.md) dosyasını oku (kısa Türkçe özeti içinde); büyük bir pull request'ten önce issue aç. `good first issue` etiketli işlere bakabilirsin. [Davranış kuralları](CODE_OF_CONDUCT.md). Güvenlik bildirimleri herkese açık issue ile değil, [SECURITY.md](SECURITY.md) üzerinden.

## Yol haritası

- [x] Ajan masası, odak kartı, paneller, tarayıcı, kasa, ikinci beyin, skill'ler
- [x] Kaynak kodunun yayımlanması (MIT)
- [ ] İmzalı kurulum ve otomatik güncelleme
- [ ] İlk herkese açık sürüm

## Lisans

**MIT.** Kaynak kodu [MIT Lisansı](LICENSE) altındadır. Purrdesk adı ve logosu ticari markadır, bu lisansın kapsamında değildir; bkz. [TRADEMARKS.md](TRADEMARKS.md). Purrdesk bağımsız bir projedir; Anthropic, Google ya da OpenAI ile bağlantısı yoktur.

<div align="center">

Beğendiysen **[depoyu yıldızla](https://github.com/latifkedi/purrdesk)**, ilk sürümü kaçırma.

</div>
