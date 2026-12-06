-- W1-C: Fikirler paneli (proje fikirleri). Masa'nın kendi kaydı: vault'a yazılmaz (vault yazma kapalı listesi dar, bkz. vault/writer.py).
-- origin: içe aktarılan vault satırı/notu kimliği ("inbox:<özet>", "not:<ad>"); aynı kaynak iki kez eklenmesin.
-- Bu dosya bir kez yazılır, değişmez.

CREATE TABLE ideas (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'demleniyor' CHECK (status IN ('demleniyor', 'plana_alindi', 'birakildi')),
    source     TEXT NOT NULL DEFAULT 'masa' CHECK (source IN ('masa', 'ajan', 'ice_aktarim')),
    origin     TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX ideas_origin ON ideas (origin) WHERE origin IS NOT NULL;
CREATE INDEX ideas_created ON ideas (created_at DESC);
