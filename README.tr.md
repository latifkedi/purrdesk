<div align="center">

<img src="docs/assets/img/icon-192.png" alt="Purrdesk logosu: bir kenarın ardından bakan kara kedi" width="96" height="96">

# Purrdesk

**Tüm yapay zekâ ajanların için tek masa. Üçü çalışıyor; hangisinin seni beklediğini Purrdesk söyler.**

[**Site**](https://latifkedi.github.io/purrdesk/tr/) &nbsp;·&nbsp; [English](README.md) &nbsp;·&nbsp; [Yol haritası](#yol-haritası) &nbsp;·&nbsp; [Gizlilik](#gizlilik-ve-güvenlik)

![Durum](https://img.shields.io/badge/durum-erken%20%C3%B6nizleme-ffd166?labelColor=120c18)
![Platform](https://img.shields.io/badge/platform-Windows%2010%20%C2%B7%2011-6cc7ff?logo=windows&logoColor=white&labelColor=120c18)
![Lisans](https://img.shields.io/badge/lisans-MIT-978ba6?labelColor=120c18)

<br>

<img src="docs/assets/img/readme-hero.png" alt="Purrdesk ana ekranı: onay kartı, kullanım halkaları ve canlı terminal önizlemeli ajan kartları" width="900">

<sub>Kaynak kodu henüz yayımlanmadı. Bu depo şimdilik tanıtım sitesini barındırıyor; uygulama açıldığında burada olacak.</sub>

</div>

---

## Neden

Aynı anda birkaç kod ajanı çalıştırmak güçlü ama dağınık bir iş: terminal sekmeleri birikir, biri senden "evet" beklerken sen ötekini okursun, bir sonraki oturum da kimse nerede kalındığını yazmadığı için sıfırdan başlar.

Purrdesk, Windows için yerel bir masaüstü uygulaması: her ajanı tek pencereye koyar, pencere kapansa da canlı tutar, sana ihtiyaç duyanı öne çıkarır ve hepsine düz Markdown'da ortak bir hafıza verir.

## Özellikler

- **Ajan masası:** Claude Code, Antigravity, Codex ya da herhangi bir kabuk; her biri gerçek bir terminal sekmesinde. Sekmeler, bölünmüş paneller, <kbd>Ctrl</kbd> + <kbd>K</kbd> komut paleti.
- **Kapanmayan terminaller:** Terminaller yerel daemon'da yaşar; pencereyi kapatıp açınca her şey yerinde.
- **Güvenilir durum:** Hook köprüsü ajanın gerçekte ne yaptığını bildirir: çalışıyor, araç kullanıyor, izin bekliyor, sıra sende, hata.
- **Odak kartı:** İzin istekleri tam komutla ve tek tık İzin ver / Reddet ile ana ekranın en üst katmanına çıkar.
- **Dahili tarayıcı ve şifre kasası:** "Ajanla paylaş" ile sayfayı ajana göster; formu kasa doldurur, şifre ajana asla dönmez. Bitwarden, 1Password, Chrome'dan içe aktarma.
- **İkinci beyin:** Obsidian uyumlu Markdown vault: devir notları, kararlar, oturum geçmişi, fikirler, inbox.
- **Skill'ler:** Vault'ta bir kez yazılan, her projeye ve her ajana bağlanan talimat paketleri.
- **Paneller ve limitler:** Bugün, Ders, Fikirler, Finans, Haberler, Piyasalar, Hava ve sağlayıcı başına kullanım göstergeleri.

## Gizlilik ve güvenlik

- Daemon yalnız `127.0.0.1`'i dinler; her açılışta yeni token. Hesap yok, bulut yok.
- E0-E4 hassasiyet kapısı: ajan yalnız notun seviyesinin izin verdiğini görür.
- Kişisel klasörler ajanlara tamamen kapalıdır.
- Şifreler hiçbir araç sonucunda ya da günlükte yer almaz.
- Paylaşılan web sayfaları güvenilmez veri olarak işaretlenir.
- Etkinlik geçmişi prompt ya da terminal çıktısı tutmaz.

## Sürüm durumu

Herkese açık indirme henüz yok. **0.4.1** sürümü birkaç denemeciyle paylaşılan erken bir önizleme. Önizleme kurulumu **imzasız**; Windows SmartScreen uyarı verebilir. **Otomatik güncelleme şimdilik kapalı.**

## 0.4.1'de yenilikler

İlk arkadaş önizlemesinden gelen düzeltmeler:

- İlk kurulum: daha net kurulu durumu ve yerleşim.
- Kasa kurulumu: doğru parola etiketleri ve satır içi doğrulama.
- Oturum geri yükleme: eski terminaller anlaşılır mesajlarla geri gelir.
- Yan paneldeki görev sayacı ve Sıradaki kartları artık bayat öğe göstermez.
- Fikir ve gelen kutusu listeleri: iki satırlık özet, ayrıntı açma, tekrar önleme.
- Diyaloglar üst katmanda ve opak örtüyle açılır.
- Tanışma istemi için İngilizce dil desteği.

## Kaynak koddan derleme

**0.4.1** sürümünün kaynak kodu bu depoda. Purrdesk, Windows 10/11 üzerinde Python 3.14, Node.js 20 ve kararlı Rust (MSVC) ile derlenir. Kısaca:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\daemon[dev]" pywinpty
cd ui; npm ci; cd ..
.\kontrol.cmd
```

Ayrıntılı geliştirici rehberi: [GELISTIRME.md](GELISTIRME.md). Tasarım notları ve karar kayıtları [`docs/gelistirici/`](docs/gelistirici/) altında.

## Yol haritası

- [x] Ajan masası, odak kartı, paneller, tarayıcı, kasa, ikinci beyin, skill'ler
- [ ] Kaynak kodunun yayımlanması
- [ ] İmzalı kurulum ve otomatik güncelleme
- [ ] İlk herkese açık sürüm

## Lisans

**MIT.** Kaynak kodu [MIT Lisansı](LICENSE) altındadır. Purrdesk adı ve logosu ticari markadır, bu lisansın kapsamında değildir; bkz. [TRADEMARKS.md](TRADEMARKS.md). Purrdesk bağımsız bir projedir; Anthropic, Google ya da OpenAI ile bağlantısı yoktur.

<div align="center">

Beğendiysen **[depoyu yıldızla](https://github.com/latifkedi/purrdesk)**, ilk sürümü kaçırma.

</div>
