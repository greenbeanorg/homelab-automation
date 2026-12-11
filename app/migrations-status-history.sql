-- Additive migration: run this against the existing appdb. Safe to run
-- more than once (IF NOT EXISTS), and doesn't touch the existing tasks
-- table at all.

CREATE TABLE IF NOT EXISTS status_history (
    id            SERIAL PRIMARY KEY,
    checked_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    monitoring_ok BOOLEAN,
    database_ok   BOOLEAN,
    cluster_ok    BOOLEAN
);

-- Speeds up the ORDER BY checked_at DESC LIMIT query in /status/history -
-- matters once this table has weeks of cron-driven rows in it, not just
-- the handful from manual testing.
CREATE INDEX IF NOT EXISTS idx_status_history_checked_at
    ON status_history (checked_at DESC);
