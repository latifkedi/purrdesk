# Masa — Kurulum ve İlk Kullanım Rehberi

## Ne işe yarar?

Masa, kod projelerini, yerel markdown/Obsidian hafızanı (vault) ve terminal/yapay zekâ oturumlarını (PowerShell, Claude Code vb.) tek bir masaüstü penceresinde birleştiren yerel bir komuta masasıdır. Tüm veriler yalnız kendi bilgisayarında (`127.0.0.1`) tutulur.

## Kurulum

1. Paylaşılan `masa-kurulum.zip` dosyasını bir klasöre çıkart (örneğin `Masaüstü\masa-kurulum`).
2. Çıkarttığın klasördeki **`kur.cmd`** (veya `kurulum\kur.cmd`) dosyasına çift tıkla.
3. Sihirbaz sırasıyla şunları yapar (yönetici yetkisi gerekmez):
   - **Kurulum klasörü:** Varsayılan `%USERPROFILE%\Masa`.
   - **Python 3.14 ve `.venv`:** Sistemde Python 3.14 yoksa onayını alarak resmî `uv` yöneticisini kullanıcı klasörüne kurar, Python 3.14 indirir ve sanal ortamı hazırlar.
   - **Kod klasörü:** Projelerinin bulunduğu klasör (varsayılan `%USERPROFILE%\Documents\code`).
   - **Vault:** Var olan Obsidian/markdown vault'unu seçebilir ya da örnek proje kartı içeren boş bir başlangıç vault'u oluşturabilirsin.
   - **Claude Code hook köprüsü:** Claude Code kuruluysa aktif ajan durumunu göstermek için isteğe bağlı hook kurulumu sorar (varsayılan hayır).
   - **Kısayollar:** Masaüstü ve Başlat Menüsü'ne `Masa` kısayolu ekler.

## İlk açılış ve kaldırma

- Masaüstü'ndeki **`Masa`** kısayoluna tıkla; arka plan servisi otomatik başlar ve pencere açılır.
- Kaldırmak için kurulum klasöründeki **`kaldir.cmd`** dosyasını çalıştır. Kaldırma aracı veritabanını silmeden önce sorar; vault ve kod klasörlerine **asla dokunmaz**.

## Bilinen sınırlar

- Yalnız **Windows 10 / Windows 11** desteklenir.
- **Claude Code** (`claude`) ve **Antigravity** (`agy`) pakete dahil değildir; ayrı kurulur. Kurulu değillerse bile PowerShell terminali ve vault özellikleri sorunsuz çalışır.
- Bu bir erken test sürümüdür.

## Geri bildirim soruları

Denedikten sonra aşağıdaki sorulara kısa yanıtlarını paylaşabilirsin:

1. Kurulum sihirbazı baştan sona sorunsuz çalıştı mı, takıldığın bir adım oldu mu?
2. Python 3.14 / `.venv` kurulumu ne kadar sürdü, hata mesajı gördün mü?
3. İlk açılışta uygulama hızlı açıldı mı, arayüzdeki Türkçe metinler anlaşılır mıydı?
4. Başlangıç vault'u ve proje kartı yapısını anlamak kolay mıydı?
5. Terminal sekmesi açıp komut veya yapay zekâ aracı çalıştırabildin mi?
6. Günlük kullanımda en çok işine yarayan ve en eksik/karışık bulduğun nokta ne oldu?
