-- P29: oturum geçmişi ve tam metin arama (Ö9, K21, K22). Döküm metni yalnız bu yerel veritabanında durur.
-- norm: Python fold() çıktısı (İ/I/ı -> i, sonra casefold); dizin ve sorgu aynı işlevden geçer.
-- Bu dosya bir kez yazılır, değişmez.

CREATE TABLE sessions (
    id              TEXT PRIMARY KEY,
    provider        TEXT NOT NULL DEFAULT 'claude',
    account         TEXT,
    project         TEXT,
    cwd             TEXT,
    transcript_path TEXT NOT NULL,
    title           TEXT,
    turns           INTEGER NOT NULL DEFAULT 0,
    last_ctx_tokens INTEGER,
    hidden          INTEGER NOT NULL DEFAULT 0,
    started         INTEGER,
    ended           INTEGER
);
CREATE INDEX sessions_project ON sessions(project, ended);
CREATE INDEX sessions_ended ON sessions(ended);

CREATE TABLE turns (
    id         INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq        INTEGER NOT NULL,
    ts         INTEGER,
    prompt     TEXT NOT NULL DEFAULT '',
    tools_json TEXT NOT NULL DEFAULT '[]',
    files_json TEXT NOT NULL DEFAULT '[]',
    reply_head TEXT NOT NULL DEFAULT '',
    norm       TEXT NOT NULL DEFAULT '',
    UNIQUE (session_id, seq)
);

-- head: ilk baytların özeti (döküm kesilip yeniden yazıldıysa baştan okunur); skip: 1 ise dosya dizine yazılmaz (ozel/ ya da gizli oturum); session_id: dosyanın oturumu
CREATE TABLE ingest_cursor (
    path       TEXT PRIMARY KEY,
    size       INTEGER NOT NULL,
    offset     INTEGER NOT NULL,
    mtime      INTEGER NOT NULL,
    head       TEXT,
    session_id TEXT,
    skip       INTEGER NOT NULL DEFAULT 0
);

CREATE VIRTUAL TABLE turns_fts USING fts5(
    norm, content='turns', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER turns_ai AFTER INSERT ON turns BEGIN
    INSERT INTO turns_fts(rowid, norm) VALUES (new.id, new.norm);
END;
CREATE TRIGGER turns_ad AFTER DELETE ON turns BEGIN
    INSERT INTO turns_fts(turns_fts, rowid, norm) VALUES ('delete', old.id, old.norm);
END;
CREATE TRIGGER turns_au AFTER UPDATE OF norm ON turns BEGIN
    INSERT INTO turns_fts(turns_fts, rowid, norm) VALUES ('delete', old.id, old.norm);
    INSERT INTO turns_fts(rowid, norm) VALUES (new.id, new.norm);
END;
