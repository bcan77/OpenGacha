-- Cloudflare D1 (SQLite) schema for OpenGacha opt-in telemetry & private admin console.

CREATE TABLE IF NOT EXISTS daily_pings (
    day TEXT NOT NULL,
    client_hash TEXT NOT NULL,
    os TEXT NOT NULL DEFAULT 'other',
    version TEXT NOT NULL DEFAULT '',
    first_seen_at INTEGER NOT NULL,
    PRIMARY KEY (day, client_hash)
);

CREATE INDEX IF NOT EXISTS idx_daily_pings_day ON daily_pings(day);

CREATE TABLE IF NOT EXISTS export_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    client_hash TEXT NOT NULL,
    os TEXT NOT NULL DEFAULT 'other',
    version TEXT NOT NULL DEFAULT '',
    game TEXT NOT NULL DEFAULT 'zzz',
    item_name TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT '',
    source_kind TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'general',
    status TEXT NOT NULL DEFAULT 'done',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    item_count INTEGER NOT NULL DEFAULT 1,
    error_code TEXT NOT NULL DEFAULT '',
    log_tail TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_export_events_day ON export_events(day);

CREATE TABLE IF NOT EXISTS crash_reports (
    fingerprint TEXT NOT NULL,
    version TEXT NOT NULL,
    context TEXT NOT NULL DEFAULT 'runtime',
    title TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    traceback TEXT NOT NULL DEFAULT '',
    breadcrumbs TEXT NOT NULL DEFAULT '[]',
    os TEXT NOT NULL DEFAULT 'other',
    count INTEGER NOT NULL DEFAULT 1,
    resolved INTEGER NOT NULL DEFAULT 0,
    first_seen_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL,
    PRIMARY KEY (fingerprint, version)
);

CREATE INDEX IF NOT EXISTS idx_crash_reports_last_seen ON crash_reports(resolved, last_seen_at DESC);

CREATE TABLE IF NOT EXISTS rate_limits (
    day TEXT NOT NULL,
    client_hash TEXT NOT NULL,
    event_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, client_hash)
);

CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash TEXT PRIMARY KEY,
    label TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    last_used_at INTEGER NOT NULL
);
