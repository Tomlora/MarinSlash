-- Extension rejouable sur la base existante et le socle minimal.
ALTER TABLE fantasy.league ADD COLUMN IF NOT EXISTS channel_id bigint,
    ADD COLUMN IF NOT EXISTS announcements_enabled boolean NOT NULL DEFAULT true;
ALTER TABLE fantasy.manager ADD COLUMN IF NOT EXISTS enrolled boolean NOT NULL DEFAULT true;
ALTER TABLE fantasy.draft ADD COLUMN IF NOT EXISTS pick_seconds integer NOT NULL DEFAULT 120,
    ADD COLUMN IF NOT EXISTS pick_deadline timestamptz,
    ADD COLUMN IF NOT EXISTS paused boolean NOT NULL DEFAULT false;
ALTER TABLE fantasy.pro_player ADD COLUMN IF NOT EXISTS substitute boolean NOT NULL DEFAULT false;
ALTER TABLE fantasy.roster_history ADD COLUMN IF NOT EXISTS acquired_role text,
    ADD COLUMN IF NOT EXISTS acquired_competition text;
CREATE TABLE IF NOT EXISTS fantasy.schedule_coverage (
    competition_code text PRIMARY KEY REFERENCES fantasy.competition(code),
    refreshed_at timestamptz NOT NULL,
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL CHECK (window_end > window_start)
);
ALTER TABLE fantasy.schedule_coverage ADD COLUMN IF NOT EXISTS source text;
CREATE TABLE IF NOT EXISTS fantasy.round_report (
    season_id bigint REFERENCES fantasy.season(id) ON DELETE CASCADE,
    starts_at timestamptz NOT NULL,
    number integer NOT NULL,
    payload jsonb NOT NULL,
    closed_at timestamptz,
    reopened_by bigint,
    PRIMARY KEY (season_id, starts_at),
    UNIQUE (season_id, number)
);
CREATE TABLE IF NOT EXISTS fantasy.stat_correction (
    id bigserial PRIMARY KEY,
    season_id bigint NOT NULL REFERENCES fantasy.season(id) ON DELETE CASCADE,
    game_id bigint NOT NULL REFERENCES fantasy.game(id),
    kind text NOT NULL CHECK (kind IN ('player','team')),
    asset_id bigint NOT NULL,
    field text NOT NULL,
    value integer NOT NULL CHECK (value>=0),
    author_id bigint NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS fantasy_correction_season ON fantasy.stat_correction(season_id,game_id);
CREATE TABLE IF NOT EXISTS fantasy.season_archive (
    season_id bigint PRIMARY KEY REFERENCES fantasy.season(id) ON DELETE CASCADE,
    summary jsonb NOT NULL,
    archived_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS fantasy.notice (
    season_id bigint REFERENCES fantasy.season(id) ON DELETE CASCADE,
    event_key text NOT NULL,
    channel_id bigint NOT NULL,
    private_user bigint,
    body text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    next_attempt timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    PRIMARY KEY (season_id,event_key)
);
CREATE TABLE IF NOT EXISTS fantasy.operation_version (version integer PRIMARY KEY);
INSERT INTO fantasy.operation_version VALUES (1) ON CONFLICT DO NOTHING;
