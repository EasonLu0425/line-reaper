CREATE TABLE IF NOT EXISTS rooms (
    room_id TEXT PRIMARY KEY,
    name TEXT,
    type TEXT NOT NULL,
    added_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id TEXT NOT NULL REFERENCES rooms(room_id),
    user_id TEXT,
    user_name TEXT,
    ts INTEGER NOT NULL,
    type TEXT NOT NULL,
    text TEXT,
    raw_json TEXT NOT NULL,
    line_message_id TEXT,
    -- NULL = not yet processed by an alerting-scan batch classification
    -- (see app.services.alerting.scan_and_alert /
    -- app.repositories.messages.find_unclassified / mark_classified).
    -- Epoch-ms timestamp of when it was classified, same unit as `ts`.
    -- Scoped to the alerting pipeline only -- app.services.summarizer's
    -- daily digest intentionally re-reads every message in a day window
    -- regardless of this column.
    classified_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_messages_room_ts ON messages(room_id, ts);

-- idx_messages_unclassified is created in Python (app.db.engine.init_schema),
-- not here -- it must run after the classified_at backfill (_ensure_column),
-- since executing it here would fail on a pre-existing DB where this
-- CREATE TABLE IF NOT EXISTS is a no-op and the column doesn't exist yet.

-- LINE webhooks are at-least-once delivery; a redelivered message carries
-- the same message id, so this partial unique index (NULL allowed/ignored)
-- lets insert_message() de-duplicate retries idempotently.
CREATE UNIQUE INDEX IF NOT EXISTS uq_messages_line_message_id
    ON messages(line_message_id) WHERE line_message_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS manager_profile (
    line_user_id TEXT PRIMARY KEY,
    display_name TEXT,
    registered_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id TEXT REFERENCES rooms(room_id),
    period_start INTEGER NOT NULL,
    period_end INTEGER NOT NULL,
    summary_text TEXT NOT NULL,
    generated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS action_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id),
    room_id TEXT NOT NULL REFERENCES rooms(room_id),
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','notified','resolved')),
    detected_at INTEGER NOT NULL,
    notified_at INTEGER,
    resolved_at INTEGER
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_action_items_msg ON action_items(message_id);
