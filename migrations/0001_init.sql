-- Plan §4.7: Faz 1 üç tablo. Bu dosya bir kez yazılır, değişmez (sağlama toplamı denetlenir).

CREATE TABLE settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

CREATE TABLE terminal_runs (
    id              TEXT PRIMARY KEY,
    launch_id       TEXT NOT NULL UNIQUE,
    project_id      TEXT,
    profile         TEXT NOT NULL,
    cwd             TEXT NOT NULL,
    started_at      INTEGER NOT NULL,
    ended_at        INTEGER,
    exit_code       INTEGER,
    last_session_id TEXT
);

CREATE INDEX terminal_runs_started ON terminal_runs (started_at);

CREATE TABLE activity_events (
    id          TEXT PRIMARY KEY,
    ts          INTEGER NOT NULL,
    project_id  TEXT,
    terminal_id TEXT,
    session_id  TEXT,
    kind        TEXT NOT NULL,
    state_after TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX activity_events_ts ON activity_events (ts);
CREATE INDEX activity_events_project_ts ON activity_events (project_id, ts);
