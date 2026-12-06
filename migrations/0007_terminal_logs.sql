-- P32: kalıcı terminal kaydının üst verisi. Ham çıktı SQLite'ta DEĞİL, data/terminal-log/<terminal>/ altındaki
-- sıkıştırılmış dosyalardadır; bu tablo yalnız "hangi terminal, hangi proje/profil/klasör" bilgisini tutar.
-- Gizli (P30) terminalin satırı ve dosyaları silinir. Bu dosya bir kez yazılır, değişmez.

CREATE TABLE terminal_logs (
    terminal_id TEXT PRIMARY KEY,
    project_id  TEXT,
    profile     TEXT NOT NULL,
    cwd         TEXT NOT NULL,
    title       TEXT NOT NULL,
    started_ms  INTEGER NOT NULL
) WITHOUT ROWID;
CREATE INDEX terminal_logs_started ON terminal_logs(started_ms);
