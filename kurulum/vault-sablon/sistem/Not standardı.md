---
type: sistem
tags: [sistem, kurallar, gizlilik]
status: canonical
sensitivity: E0
guncelleme: "{{TARIH}}"
---
# Not Standardı

> Tüm vault notları için frontmatter, yaşam döngüsü (`status`) ve duyarlılık (`sensitivity`) kuralları.

## 1. Standart Frontmatter
```yaml
---
type: not
tags: [not]
status: draft
sensitivity: E1
allow_external_ai: false
guncelleme: "YYYY-AA-GG"
---
```

## 2. Duyarlılık Düzeyleri (`sensitivity`: E0–E4)
| Düzey | Anlam | Arayüz | Dış AI |
|---|---|---|---|
| **E0** | Genel / şablon / paylaşılabilir | Görünür | İzinli (`allow_external_ai: true` ise) |
| **E1** | Düşük duyarlılık (genel teknik not) | Görünür | İzinli (`allow_external_ai: true` ise) |
| **E2** | Kişisel çalışma / proje notu | Görünür | Varsayılan kapalı |
| **E3** | Kişisel profil / özel bağlam (ör. `Beni tanı.md`) | Görünür | Kapalı (`allow_external_ai: false`) |
| **E4** | Hassas özel alan (`ozel/`, sağlık, finans, aile) | **Gizli** | **Yasak** |

- **Fail-closed kuralı:** `sensitivity` alanı eksik, bozuk ya da belirsiz olan her not **E4 (gizli)** sayılır.
- `ozel/` ve `.depolar/` klasörleri içerikten bağımsız olarak her zaman gizlidir.

## 3. Yaşam Döngüsü (`status`)
- `raw`: İşlenmemiş ham metin veya alıntı.
- `extracted`: Yerel ayrıştırıcıyla çıkarılmış, kullanıcı onaylı kaynak özeti.
- `draft`: Taslak; doğrulanmayı bekler.
- `verified`: Kullanıcı tarafından gözden geçirilmiş not.
- `canonical`: Geçerli tek kaynak (anayasa, sözlük, aktif plan).
- `superseded`: Yerini yeni bir nota bırakmış kayıt.
- `archived`: Kapanmış veya `09-arsiv/` altına taşınmış kayıt.

## 4. Dosya Adlandırma
- Proje seti: `<Proje>.md`, `<Proje> - devir.md`, `<Proje> - bağlam.md`, `<Proje> - kararlar.md`, `<Proje> - oturumlar.md`.
- Ek teknik notlar: `<Proje> - <konu>.md`.
- Tarih biçimi her zaman ISO-8601 (`YYYY-AA-GG`).

Bağlantılar: [[AGENTS]] · [[Etiket sözlüğü]] · [[AJAN-TALIMATI]]
