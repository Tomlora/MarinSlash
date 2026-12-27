-- Conserver les échéances et les confirmations déjà enregistrées.
ALTER TABLE fantasy.notice
    ADD COLUMN IF NOT EXISTS attempt_count integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS last_error text,
    ADD COLUMN IF NOT EXISTS failed_at timestamptz;

CREATE INDEX IF NOT EXISTS fantasy_notice_pending
    ON fantasy.notice (next_attempt, expires_at) WHERE delivered_at IS NULL;

INSERT INTO fantasy.operation_version VALUES (4) ON CONFLICT DO NOTHING;
