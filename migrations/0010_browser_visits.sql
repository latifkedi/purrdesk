-- P49: dahili tarayıcı gezinme kaydı ve tam metin arama (Ö21).
-- Form, parola, çerez, sorgu/fragment ve hariç tutulan alan adları bu tabloya hiç girmez.
-- norm: Python fold() çıktısı (İ/I/ı -> i, sonra casefold); dizin ve sorgu aynı işlevden geçer.
-- Bu dosya bir kez yazılır, değişmez.

CREATE TABLE browser_visits (
    id          INTEGER PRIMARY KEY,
    url         TEXT NOT NULL,
    host        TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT '',
    visited_at  INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
    norm        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX browser_visits_ts ON browser_visits(visited_at DESC);
CREATE INDEX browser_visits_host ON browser_visits(host, visited_at DESC);

CREATE VIRTUAL TABLE browser_visits_fts USING fts5(
    norm, content='browser_visits', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER browser_visits_ai AFTER INSERT ON browser_visits BEGIN
    INSERT INTO browser_visits_fts(rowid, norm) VALUES (new.id, new.norm);
END;
CREATE TRIGGER browser_visits_ad AFTER DELETE ON browser_visits BEGIN
    INSERT INTO browser_visits_fts(browser_visits_fts, rowid, norm) VALUES ('delete', old.id, old.norm);
END;
CREATE TRIGGER browser_visits_au AFTER UPDATE OF norm ON browser_visits BEGIN
    INSERT INTO browser_visits_fts(browser_visits_fts, rowid, norm) VALUES ('delete', old.id, old.norm);
    INSERT INTO browser_visits_fts(rowid, norm) VALUES (new.id, new.norm);
END;
