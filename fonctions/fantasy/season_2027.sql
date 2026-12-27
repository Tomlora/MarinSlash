-- Extension additive du schéma Fantasy existant. Rejouable en transaction.
CREATE TABLE IF NOT EXISTS fantasy.play_week (
    starts_at timestamptz PRIMARY KEY,
    ends_at timestamptz NOT NULL,
    locks_at timestamptz NOT NULL,
    CHECK (starts_at <= locks_at AND locks_at < ends_at)
);

-- Un transfert réel pendant le draft ne doit pas invalider un choix accepté.
ALTER TABLE fantasy.draft_pick
    ADD COLUMN IF NOT EXISTS draft_role text,
    ADD COLUMN IF NOT EXISTS draft_competition text;

ALTER TABLE fantasy.match_schedule
    ADD COLUMN IF NOT EXISTS best_of smallint,
    ADD COLUMN IF NOT EXISTS games_expected smallint,
    ADD COLUMN IF NOT EXISTS checked_at timestamptz,
    ADD COLUMN IF NOT EXISTS team1_label text,
    ADD COLUMN IF NOT EXISTS team2_label text;

CREATE INDEX IF NOT EXISTS fantasy_schedule_by_date ON fantasy.match_schedule (scheduled_at_utc);
CREATE INDEX IF NOT EXISTS fantasy_games_by_series ON fantasy.game (schedule_id);
CREATE INDEX IF NOT EXISTS fantasy_lineup_as_of ON fantasy.roster_history (season_id, manager_id, valid_from);
