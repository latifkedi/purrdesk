---
type: sistem
tags: [sistem]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# Etiket Sözlüğü

> Kapalı üst veri alanları (`type`, `durum`, `status`) ve başlangıç konu etiketleri (`tags`). Yeni konu etiketi gerekiyorsa önce bu listeye ekle.

## 1. Not Türleri (`type`)
- `sistem`: Vault anayasası, kurallar, şablonlar ve dizinler.
- `profil`: Kullanıcı profili (`00-ozet/Beni tanı.md`).
- `ozet`: Güncel odak ve dönemsel özetler (`00-ozet/Şimdi.md`).
- `rehber`: Kullanım ve çalışma akışı kılavuzları.
- `alan`: Yaşam veya konu merkezi (MOC, `01-alanlar/`).
- `proje`: Ana proje kartı (`projeler/<Proje>/<Proje>.md`).
- `devir`: Canlı proje devir bayrağı (`- devir.md`).
- `baglam`: Kısa proje bağlamı (`- bağlam.md`).
- `kararlar`: Proje karar kaydı (`- kararlar.md`).
- `oturumlar`: Proje oturum günlüğü (`- oturumlar.md`).
- `plan`: Mimari plan, öneri veya analiz raporu (`planlar/`).
- `not`: Evergreen bilgi, fikir, kaynak özeti veya sentez (`02-notlar/`, `03-kaynaklar/`).

## 2. Proje Durumu (`durum`)
- `aktif` · `beklemede` · `fikir` · `planlanan` · `tamamlandi` · `arsiv` · `iptal`

## 3. Yaşam Döngüsü (`status`)
- `raw` · `extracted` · `draft` · `verified` · `canonical` · `superseded` · `archived`

## 4. Başlangıç Konu Etiketleri (`tags`)
- `sistem`: Vault düzeni, şema ve yapılandırma.
- `kurallar`: Çalışma ve gizlilik kuralları.
- `ajan`: Yapay zekâ ajan iş akışları ve devir kayıtları.
- `proje`: Yazılım, ürün veya kişisel projeler.
- `karar`: Mimari ve teknik kararlar.
- `fikir`: Değerlendirilecek fikirler ve taslaklar.
- `kaynak`: Kitap, makale, video veya içe aktarılan kaynak özetleri.
- `ogrenme`: Ders, beceri ve araştırma notları.
- `gizlilik`: Duyarlılık ve güvenlik notları.
- `not`: Genel evergreen notlar.

Bağlantılar: [[Not standardı]] · [[AGENTS]] · [[Dizin]]
