-- Paket C: Notlara eklenen resim ve video medyaları (içerik-adresli, çoktan-çoğa).
-- Dosyalar data/notes-media/<ilk2>/<sha256>.<uzantı> altında; bu dosya bir kez yazılır, değişmez.

CREATE TABLE media_blobs (
    sha256     TEXT PRIMARY KEY CHECK (length(sha256) = 64),
    mime       TEXT NOT NULL,
    ext        TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
    created_at INTEGER NOT NULL,
    -- Son yükleme (ms): yükleme bitti ama ilişki henüz yazılmadı penceresinde GC blobu silmesin.
    last_uploaded_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE note_media (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id       INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    sha256        TEXT NOT NULL REFERENCES media_blobs(sha256) ON DELETE RESTRICT,
    mime          TEXT NOT NULL,
    size_bytes    INTEGER NOT NULL CHECK (size_bytes > 0),
    original_name TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    position      INTEGER NOT NULL DEFAULT 0,
    UNIQUE (note_id, sha256)
);

CREATE INDEX note_media_note_pos ON note_media (note_id, position, id);
CREATE INDEX note_media_sha256 ON note_media (sha256);
