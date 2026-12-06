-- P33: kota örnekleri (Ö, P27 satırı). Her satır tek bir ölçüm: sağlayıcı, hesap, pencere, yüzde, sıfırlanma, kesinlik.
-- pct NULL = değer bilinmiyor (uydurulmaz, 0 yazılmaz). 'error' penceresi: son kota hatası anı (yüzde yok).
-- certainty: official (sağlayıcının kendi alanı), measured (Masa ölçtü/okudu), estimated (tahmin).
-- Bu dosya bir kez yazılır, değişmez.

CREATE TABLE quota_samples (
    id        INTEGER PRIMARY KEY,
    ts        INTEGER NOT NULL,
    provider  TEXT NOT NULL,
    account   TEXT NOT NULL DEFAULT '',
    window    TEXT NOT NULL CHECK (window IN ('5h', '7d', 'error')),
    pct       REAL CHECK (pct IS NULL OR (pct >= 0 AND pct <= 100)),
    resets_at INTEGER,
    certainty TEXT NOT NULL CHECK (certainty IN ('official', 'measured', 'estimated'))
);
CREATE INDEX quota_samples_key ON quota_samples(provider, account, window, ts);
CREATE INDEX quota_samples_ts ON quota_samples(ts);
