-- P30 denetim: gizli oturum işaretleri (K21). Terminal kapanınca ya da daemon yeniden başlayınca da gizlilik düşmesin:
-- etkinlik ve ajan satırları bu kimliklerle salt-okuma (MCP) istemcisinden süzülür. İçerik yok, yalnız kimlik.
-- kind: 'terminal' | 'session'. Bu dosya bir kez yazılır, değişmez.

CREATE TABLE hidden_marks (
    kind TEXT NOT NULL CHECK (kind IN ('terminal', 'session')),
    id   TEXT NOT NULL,
    ts   INTEGER NOT NULL,
    PRIMARY KEY (kind, id)
) WITHOUT ROWID;

-- Hook gelmeyen gizli terminalin penceresi: o klasörde (Claude'un kodlanmış klasör adı) since..until arasında doğan
-- dökümler oturum kimliği bağlanana kadar dizine girmez (until NULL = terminal hâlâ açık). since/until: epoch sn.
CREATE TABLE hidden_windows (
    terminal_id TEXT PRIMARY KEY,
    dir         TEXT NOT NULL,
    since       REAL NOT NULL,
    until       REAL
) WITHOUT ROWID;
