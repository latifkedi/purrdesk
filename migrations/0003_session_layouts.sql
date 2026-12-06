-- P27: oturum geri yükleme. 'current' daemon çalışırken periyodik güncellenen anlık görüntü; açılışta 'pending'e
-- (geri yükleme önerisi) taşınır. Bu dosya bir kez yazılır, değişmez.

CREATE TABLE session_layouts (
    slot           TEXT PRIMARY KEY CHECK (slot IN ('current', 'pending')),
    saved_at       INTEGER NOT NULL,
    clean          INTEGER NOT NULL DEFAULT 0,
    terminals_json TEXT NOT NULL,
    layout_json    TEXT
);
