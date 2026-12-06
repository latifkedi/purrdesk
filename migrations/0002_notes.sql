-- P21: Notlar kuyruğu (Kullanıcının link ve serbest metinleri; ajanlar işler). Bu dosya bir kez yazılır, değişmez.
-- Ekleme yolu tek: masa_daemon/notes.py add_note (kaynak: masa / cli / telegram).

CREATE TABLE notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    text       TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('link', 'metin')),
    status     TEXT NOT NULL DEFAULT 'acik' CHECK (status IN ('acik', 'isleniyor', 'bitti', 'arsiv')),
    source     TEXT NOT NULL DEFAULT 'masa' CHECK (source IN ('masa', 'cli', 'telegram')),
    project    TEXT,
    agent_note TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX notes_status_created ON notes (status, created_at);
