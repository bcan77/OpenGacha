-- Cloudflare D1 (SQLite) schema for OpenZenless anonymous Daily Active Users.

CREATE TABLE IF NOT EXISTS daily_pings (
    day TEXT NOT NULL,
    client_hash TEXT NOT NULL,
    os TEXT NOT NULL DEFAULT 'other',
    version TEXT NOT NULL DEFAULT '',
    first_seen_at INTEGER NOT NULL,
    PRIMARY KEY (day, client_hash)
);

CREATE INDEX IF NOT EXISTS idx_daily_pings_day ON daily_pings(day);
