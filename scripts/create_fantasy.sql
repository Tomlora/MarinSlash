-- Installation minimale sur base vide. Sur la base existante utiliser uniquement season_2027.sql.

CREATE SCHEMA fantasy;

CREATE TABLE fantasy.competition (
    code text NOT NULL,
    display_name text NOT NULL,
    timezone text DEFAULT 'Europe/Paris'::text NOT NULL,
    active bool DEFAULT true NOT NULL,
    CHECK ((code = ANY (ARRAY['LEC'::text, 'LCS'::text, 'LFL'::text]))),
    PRIMARY KEY (code)
);

CREATE TABLE fantasy.league (
    id bigserial NOT NULL,
    guild_id int8 NOT NULL,
    name text NOT NULL,
    owner_discord_id int8 NOT NULL,
    status text DEFAULT 'registration'::text NOT NULL,
    scoring_mode text DEFAULT 'classic_sum'::text NOT NULL,
    max_managers int2 DEFAULT 8 NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    CHECK ((status = ANY (ARRAY['registration'::text, 'draft'::text, 'active'::text, 'finished'::text, 'cancelled'::text]))),
    CHECK ((scoring_mode = ANY (ARRAY['classic_sum'::text, 'normalized'::text]))),
    CHECK (((max_managers >= 2) AND (max_managers <= 8))),
    PRIMARY KEY (id),
    UNIQUE (guild_id, name)
);

CREATE TABLE fantasy.season (
    id bigserial NOT NULL,
    league_id int8 NOT NULL,
    name text NOT NULL,
    scoring_rule_version text DEFAULT 'riot_classic_v1'::text NOT NULL,
    starts_at timestamptz,
    ends_at timestamptz,
    created_at timestamptz DEFAULT now() NOT NULL,
    CHECK (((ends_at IS NULL) OR (starts_at IS NULL) OR (ends_at > starts_at))),
    PRIMARY KEY (id),
    UNIQUE (league_id, name)
);

CREATE TABLE fantasy.manager (
    id bigserial NOT NULL,
    league_id int8 NOT NULL,
    discord_user_id int8 NOT NULL,
    draft_position int2,
    joined_at timestamptz DEFAULT now() NOT NULL,
    CHECK (((draft_position IS NULL) OR ((draft_position >= 1) AND (draft_position <= 8)))),
    PRIMARY KEY (id),
    UNIQUE (league_id, discord_user_id),
    UNIQUE (league_id, draft_position)
);

CREATE TABLE fantasy.draft (
    id bigserial NOT NULL,
    season_id int8 NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    rounds int2 DEFAULT 9 NOT NULL,
    started_at timestamptz,
    completed_at timestamptz,
    PRIMARY KEY (id),
    UNIQUE (season_id),
    CHECK ((status = ANY (ARRAY['pending'::text, 'active'::text, 'completed'::text, 'cancelled'::text]))),
    CHECK ((rounds = 9))
);

CREATE TABLE fantasy.draft_pick (
    id bigserial NOT NULL,
    draft_id int8 NOT NULL,
    overall_pick int2 NOT NULL,
    round_number int2 NOT NULL,
    manager_id int8 NOT NULL,
    player_id int8,
    team_id int8,
    picked_at timestamptz DEFAULT now() NOT NULL,
    CHECK (((((player_id IS NOT NULL))::integer + ((team_id IS NOT NULL))::integer) = 1)),
    PRIMARY KEY (id),
    UNIQUE (draft_id, overall_pick),
    UNIQUE (draft_id, player_id),
    UNIQUE (draft_id, team_id)
);

CREATE TABLE fantasy.trade (
    id bigserial PRIMARY KEY,
    season_id bigint NOT NULL REFERENCES fantasy.season(id) ON DELETE CASCADE,
    proposer_manager_id bigint NOT NULL REFERENCES fantasy.manager(id),
    recipient_manager_id bigint NOT NULL REFERENCES fantasy.manager(id),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'declined', 'cancelled', 'invalidated')),
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    CHECK (proposer_manager_id <> recipient_manager_id)
);

CREATE TABLE fantasy.trade_asset (
    id bigserial PRIMARY KEY,
    trade_id bigint NOT NULL REFERENCES fantasy.trade(id) ON DELETE CASCADE,
    from_manager_id bigint NOT NULL REFERENCES fantasy.manager(id),
    player_id bigint,
    team_id bigint,
    CHECK (num_nonnulls(player_id,team_id)=1)
);

CREATE TABLE fantasy.roster_asset (
    id bigserial NOT NULL,
    season_id int8 NOT NULL,
    manager_id int8 NOT NULL,
    player_id int8,
    team_id int8,
    slot text NOT NULL,
    acquired_at timestamptz DEFAULT now() NOT NULL,
    CHECK (((((player_id IS NOT NULL))::integer + ((team_id IS NOT NULL))::integer) = 1)),
    CHECK ((slot = ANY (ARRAY['TOP'::text, 'JUNGLE'::text, 'MID'::text, 'ADC'::text, 'SUPPORT'::text, 'BENCH'::text, 'TEAM'::text]))),
    CHECK (((slot = 'TEAM'::text) = (team_id IS NOT NULL))),
    PRIMARY KEY (id)
);

CREATE TABLE fantasy.roster_history (
    id bigserial NOT NULL,
    season_id int8 NOT NULL,
    manager_id int8 NOT NULL,
    player_id int8,
    team_id int8,
    slot text NOT NULL,
    valid_from timestamptz NOT NULL,
    valid_until timestamptz,
    reason text NOT NULL,
    CHECK (((((player_id IS NOT NULL))::integer + ((team_id IS NOT NULL))::integer) = 1)),
    CHECK ((slot = ANY (ARRAY['TOP'::text, 'JUNGLE'::text, 'MID'::text, 'ADC'::text, 'SUPPORT'::text, 'BENCH'::text, 'TEAM'::text]))),
    CHECK (((valid_until IS NULL) OR (valid_until > valid_from))),
    PRIMARY KEY (id)
);

CREATE TABLE fantasy.pro_team (
    id bigserial NOT NULL,
    competition_code text NOT NULL,
    external_id text NOT NULL,
    name text NOT NULL,
    short_name text,
    active bool DEFAULT true NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (competition_code, external_id)
);

CREATE TABLE fantasy.pro_player (
    id bigserial NOT NULL,
    external_id text NOT NULL,
    handle text NOT NULL,
    role text NOT NULL,
    active bool DEFAULT true NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL,
    CHECK ((role = ANY (ARRAY['TOP'::text, 'JUNGLE'::text, 'MID'::text, 'ADC'::text, 'SUPPORT'::text]))),
    PRIMARY KEY (id),
    UNIQUE (external_id)
);

CREATE TABLE fantasy.pro_player_team_history (
    id bigserial NOT NULL,
    player_id int8 NOT NULL,
    team_id int8 NOT NULL,
    valid_from timestamptz NOT NULL,
    valid_until timestamptz,
    CHECK (((valid_until IS NULL) OR (valid_until > valid_from))),
    PRIMARY KEY (id)
);

CREATE TABLE fantasy.match_schedule (
    id bigserial NOT NULL,
    external_id text NOT NULL,
    competition_code text NOT NULL,
    tournament text,
    scheduled_at_utc timestamptz NOT NULL,
    team1_id int8,
    team2_id int8,
    status text DEFAULT 'scheduled'::text NOT NULL,
    winner_team_id int8,
    updated_at timestamptz DEFAULT now() NOT NULL,
    CHECK ((status = ANY (ARRAY['scheduled'::text, 'live'::text, 'completed'::text, 'cancelled'::text, 'postponed'::text]))),
    CHECK (((team1_id IS NULL) OR (team2_id IS NULL) OR (team1_id <> team2_id))),
    PRIMARY KEY (id),
    UNIQUE (external_id)
);

CREATE TABLE fantasy.game (
    id bigserial NOT NULL,
    external_game_id text NOT NULL,
    schedule_id int8,
    competition_code text NOT NULL,
    game_number int2,
    started_at timestamptz,
    ended_at timestamptz,
    winner_team_id int8,
    duration_seconds int4,
    imported_at timestamptz DEFAULT now() NOT NULL,
    source text NOT NULL,
    CHECK (((duration_seconds IS NULL) OR (duration_seconds >= 0))),
    PRIMARY KEY (id),
    UNIQUE (external_game_id)
);

CREATE TABLE fantasy.team_game_stats (
    game_id int8 NOT NULL,
    team_id int8 NOT NULL,
    won bool DEFAULT false NOT NULL,
    barons int4 DEFAULT 0 NOT NULL,
    dragons int4 DEFAULT 0 NOT NULL,
    towers int4 DEFAULT 0 NOT NULL,
    first_blood bool DEFAULT false NOT NULL,
    raw jsonb DEFAULT '{}'::jsonb NOT NULL,
    CHECK (((barons >= 0) AND (dragons >= 0) AND (towers >= 0))),
    PRIMARY KEY (game_id, team_id)
);

CREATE TABLE fantasy.player_game_stats (
    game_id int8 NOT NULL,
    player_id int8 NOT NULL,
    team_id int8,
    kills int4 DEFAULT 0 NOT NULL,
    deaths int4 DEFAULT 0 NOT NULL,
    assists int4 DEFAULT 0 NOT NULL,
    cs int4 DEFAULT 0 NOT NULL,
    triple_kills int4 DEFAULT 0 NOT NULL,
    quadra_kills int4 DEFAULT 0 NOT NULL,
    penta_kills int4 DEFAULT 0 NOT NULL,
    raw jsonb DEFAULT '{}'::jsonb NOT NULL,
    CHECK (((kills >= 0) AND (deaths >= 0) AND (assists >= 0) AND (cs >= 0))),
    CHECK (((triple_kills >= 0) AND (quadra_kills >= 0) AND (penta_kills >= 0))),
    PRIMARY KEY (game_id, player_id)
);

CREATE TABLE fantasy.sync_job (
    kind text NOT NULL,
    last_attempt_at timestamptz,
    last_success_at timestamptz,
    last_error text,
    source text,
    PRIMARY KEY (kind),
    CHECK ((kind = ANY (ARRAY['pool'::text, 'schedule'::text, 'results'::text])))
);

CREATE TABLE fantasy.scoring_rule (
    version text NOT NULL,
    rules jsonb NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    PRIMARY KEY (version)
);
ALTER TABLE fantasy.roster_history ADD FOREIGN KEY (manager_id) REFERENCES fantasy.manager(id) ON DELETE CASCADE;
ALTER TABLE fantasy.roster_history ADD FOREIGN KEY (player_id) REFERENCES fantasy.pro_player(id);
ALTER TABLE fantasy.roster_history ADD FOREIGN KEY (team_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.player_game_stats ADD FOREIGN KEY (game_id) REFERENCES fantasy.game(id) ON DELETE CASCADE;
ALTER TABLE fantasy.player_game_stats ADD FOREIGN KEY (player_id) REFERENCES fantasy.pro_player(id) ON DELETE CASCADE;
ALTER TABLE fantasy.player_game_stats ADD FOREIGN KEY (team_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.pro_player_team_history ADD FOREIGN KEY (player_id) REFERENCES fantasy.pro_player(id) ON DELETE CASCADE;
ALTER TABLE fantasy.pro_player_team_history ADD FOREIGN KEY (team_id) REFERENCES fantasy.pro_team(id) ON DELETE CASCADE;
ALTER TABLE fantasy.team_game_stats ADD FOREIGN KEY (game_id) REFERENCES fantasy.game(id) ON DELETE CASCADE;
ALTER TABLE fantasy.team_game_stats ADD FOREIGN KEY (team_id) REFERENCES fantasy.pro_team(id) ON DELETE CASCADE;
ALTER TABLE fantasy.match_schedule ADD FOREIGN KEY (competition_code) REFERENCES fantasy.competition(code);
ALTER TABLE fantasy.match_schedule ADD FOREIGN KEY (team1_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.match_schedule ADD FOREIGN KEY (team2_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.match_schedule ADD FOREIGN KEY (winner_team_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.game ADD FOREIGN KEY (schedule_id) REFERENCES fantasy.match_schedule(id) ON DELETE SET NULL;
ALTER TABLE fantasy.game ADD FOREIGN KEY (competition_code) REFERENCES fantasy.competition(code);
ALTER TABLE fantasy.game ADD FOREIGN KEY (winner_team_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.draft ADD FOREIGN KEY (season_id) REFERENCES fantasy.season(id) ON DELETE CASCADE;
ALTER TABLE fantasy.draft_pick ADD FOREIGN KEY (draft_id) REFERENCES fantasy.draft(id) ON DELETE CASCADE;
ALTER TABLE fantasy.draft_pick ADD FOREIGN KEY (manager_id) REFERENCES fantasy.manager(id) ON DELETE CASCADE;
ALTER TABLE fantasy.draft_pick ADD FOREIGN KEY (player_id) REFERENCES fantasy.pro_player(id);
ALTER TABLE fantasy.draft_pick ADD FOREIGN KEY (team_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.trade_asset ADD FOREIGN KEY (player_id) REFERENCES fantasy.pro_player(id);
ALTER TABLE fantasy.trade_asset ADD FOREIGN KEY (team_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.roster_asset ADD FOREIGN KEY (season_id) REFERENCES fantasy.season(id) ON DELETE CASCADE;
ALTER TABLE fantasy.season ADD FOREIGN KEY (league_id) REFERENCES fantasy.league(id) ON DELETE CASCADE;
ALTER TABLE fantasy.roster_asset ADD FOREIGN KEY (manager_id) REFERENCES fantasy.manager(id) ON DELETE CASCADE;
ALTER TABLE fantasy.roster_asset ADD FOREIGN KEY (player_id) REFERENCES fantasy.pro_player(id);
ALTER TABLE fantasy.roster_asset ADD FOREIGN KEY (team_id) REFERENCES fantasy.pro_team(id);
ALTER TABLE fantasy.manager ADD FOREIGN KEY (league_id) REFERENCES fantasy.league(id) ON DELETE CASCADE;
ALTER TABLE fantasy.pro_team ADD FOREIGN KEY (competition_code) REFERENCES fantasy.competition(code);
ALTER TABLE fantasy.roster_history ADD FOREIGN KEY (season_id) REFERENCES fantasy.season(id) ON DELETE CASCADE;

CREATE UNIQUE INDEX uq_fantasy_roster_player_per_season ON fantasy.roster_asset USING btree (season_id, player_id) WHERE (player_id IS NOT NULL);

CREATE UNIQUE INDEX uq_fantasy_roster_team_per_season ON fantasy.roster_asset USING btree (season_id, team_id) WHERE (team_id IS NOT NULL);

CREATE UNIQUE INDEX uq_fantasy_roster_starter_slot ON fantasy.roster_asset USING btree (season_id, manager_id, slot) WHERE (slot = ANY (ARRAY['TOP'::text, 'JUNGLE'::text, 'MID'::text, 'ADC'::text, 'SUPPORT'::text, 'TEAM'::text]));

INSERT INTO fantasy.competition (code, display_name, timezone) VALUES
    ('LEC', 'LoL EMEA Championship', 'Europe/Berlin'),
    ('LFL', 'La Ligue Française', 'Europe/Paris'),
    ('LCS', 'League of Legends Championship Series', 'America/Los_Angeles');

INSERT INTO fantasy.scoring_rule (version, rules) VALUES ('riot_classic_v1',
    '{"team":{"win":2,"baron":2,"tower":1,"dragon":1,"first_blood":2,"win_under_30":2},
      "player":{"cs":0.01,"kill":2,"death":-0.5,"penta":10,"assist":1.5,"quadra":5,"triple":2,"ten_kill_or_assist":2}}');
