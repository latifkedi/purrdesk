---
type: rehber
tags: [sistem, ajan]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# Vault Nasıl Kullanılır

> Bu vault (`{{VAULT}}`) herhangi bir Markdown editörü (Obsidian, VS Code vb.) ve yerel yapay zekâ ajanlarıyla doğrudan çalışır.

## 1. Günlük Akış
- **Sabah / Başlangıç:** [[Şimdi]] ve [[HARİTA]] notlarına göz at.
- **Gün içi hızlı fikir:** [[inbox]] sonuna tek satır ekle (`- YYYY-AA-GG · Kaynak · metin`).
- **Proje çalışması:** `projeler/<Proje>/` içindeki 5'li dosya setini (`devir`, `bağlam`, `kararlar`, `oturumlar`, ana kart) güncel tut.
- **Ham veri içe aktarma:** Ham arşivleri (`zip`, `json`, `csv`, `html`) vault dışındaki `{{RAW_DATA_DIR}}` klasöründe tut; yalnız onayladığın temiz özetleri `03-kaynaklar/` veya `ozel/` içine al.

## 2. Ajan Başlangıç İstemi (Kopyala-Yapıştır)
Herhangi bir terminal veya web sohbetinde oturum açarken şu kısa istemi kullanabilirsin:

```text
Vault klasörüm: {{VAULT}}
Önce sistem/AJAN-TALIMATI.md, 00-ozet/Şimdi.md ve çalıştığımız projenin
projeler/<Proje>/<Proje> - devir.md + bağlam.md notlarını oku.
ozel/ ve .depolar/ klasörlerine dokunma.
```

## 3. Oturum Kapanış İstemi

```text
Bu oturumu kapatıyoruz: projeler/<Proje>/ altındaki devir, oturumlar,
kararlar (varsa) ve bağlam dosyalarını güncelle; "Şu an çalışan" satırını
temizle ve inbox.md sonuna tek satır özet ekle.
```

## 4. Gizlilik Hatırlatması
- `00-ozet/Beni tanı.md` varsayılan **E3** (`allow_external_ai: false`) taşır.
- `ozel/` klasörü **E4** sınıfındadır; ajanlar, MCP ve arayüz bu klasörü okumaz.

Bağlantılar: [[AGENTS]] · [[AJAN-TALIMATI]] · [[Not standardı]] · [[Dizin]]
