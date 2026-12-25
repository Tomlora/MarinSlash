-- Outils de ligue v2. Aucune modification du vivier professionnel.
ALTER TABLE fantasy.league ADD COLUMN IF NOT EXISTS invite_digest text,
    ADD COLUMN IF NOT EXISTS draft_at timestamptz,
    ADD COLUMN IF NOT EXISTS draft_seconds integer NOT NULL DEFAULT 120;
ALTER TABLE fantasy.manager ADD COLUMN IF NOT EXISTS excluded boolean NOT NULL DEFAULT false;
ALTER TABLE fantasy.trade ADD COLUMN IF NOT EXISTS sender_user bigint,
    ADD COLUMN IF NOT EXISTS receiver_user bigint;
ALTER TABLE fantasy.sync_job ADD COLUMN IF NOT EXISTS failing_since timestamptz;
ALTER TABLE fantasy.notice ADD COLUMN IF NOT EXISTS message_id bigint;
CREATE TABLE IF NOT EXISTS fantasy.journal (
    id bigserial PRIMARY KEY,
    season_id bigint NOT NULL REFERENCES fantasy.season(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    kind text NOT NULL,
    actor bigint NOT NULL,
    body text NOT NULL
);
CREATE INDEX IF NOT EXISTS fantasy_journal_lookup ON fantasy.journal(season_id,kind,id);
CREATE TABLE IF NOT EXISTS fantasy.preference (
    id bigserial PRIMARY KEY,
    season_id bigint NOT NULL REFERENCES fantasy.season(id) ON DELETE CASCADE,
    manager_id bigint NOT NULL REFERENCES fantasy.manager(id) ON DELETE CASCADE,
    kind text NOT NULL,
    name text NOT NULL,
    UNIQUE(season_id,manager_id,kind,name)
);
CREATE TABLE IF NOT EXISTS fantasy.lineup_plan (
    season_id bigint REFERENCES fantasy.season(id) ON DELETE CASCADE,
    manager_id bigint REFERENCES fantasy.manager(id) ON DELETE CASCADE,
    starts_at timestamptz NOT NULL,
    players jsonb NOT NULL,
    PRIMARY KEY (season_id,manager_id)
);
CREATE TABLE IF NOT EXISTS fantasy.result_issue (
    external_id text PRIMARY KEY,
    series text NOT NULL,
    reason text NOT NULL,
    since timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS fantasy.manual_import (
    game_id bigint PRIMARY KEY REFERENCES fantasy.game(id),
    author_id bigint NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS fantasy.supervision (
    guild_id bigint PRIMARY KEY,
    channel_id bigint NOT NULL
);
INSERT INTO fantasy.operation_version VALUES (2) ON CONFLICT DO NOTHING;
