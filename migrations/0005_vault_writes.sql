-- P30: Masa'nın vault'a yaptığı her yazmanın denetim izi (Ö12, K5 çıkış kapısı).
-- path: vault köküne göre yol; prev/new: tüm dosya baytlarının sha256'sı; actor: kim (ör. 'masa-ui');
-- action: ne (yazma türü + kısa, içeriksiz özet). Dosya içeriği burada TUTULMAZ.
-- Bu dosya bir kez yazılır, değişmez.

CREATE TABLE vault_writes (
    id          INTEGER PRIMARY KEY,
    ts          INTEGER NOT NULL,
    path        TEXT NOT NULL,
    prev_sha256 TEXT NOT NULL,
    new_sha256  TEXT NOT NULL,
    actor       TEXT NOT NULL,
    action      TEXT NOT NULL
);
CREATE INDEX vault_writes_ts ON vault_writes(ts);
