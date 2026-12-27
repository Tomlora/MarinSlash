-- Installation additive indépendante des inscriptions historiques sans serveur.
CREATE SCHEMA IF NOT EXISTS pronostics;

-- Seules les séries hors du périmètre Fantasy sont importées ici.
CREATE TABLE IF NOT EXISTS pronostics.external_match (
    id bigserial PRIMARY KEY,
    external_id text NOT NULL UNIQUE,
    league text NOT NULL CHECK (league IN ('LCK','LTA')),
    starts timestamptz NOT NULL,
    team1 text,
    team2 text,
    status text NOT NULL CHECK (status IN ('scheduled','live','completed','cancelled')),
    winner text,
    refreshed_at timestamptz NOT NULL
);

-- Un report ne repousse jamais une limite déjà présentée au public.
CREATE TABLE IF NOT EXISTS pronostics.deadline (
    fixture text PRIMARY KEY,
    cutoff timestamptz NOT NULL
);

-- Garder les révisions pour retrouver le dernier choix valable si le début réel
-- d'une série est publié tardivement. Une série ne compte qu'une fois par joueur.
CREATE TABLE IF NOT EXISTS pronostics.vote (
    id bigserial PRIMARY KEY,
    guild_id bigint NOT NULL,
    user_id bigint NOT NULL,
    fixture text NOT NULL REFERENCES pronostics.deadline(fixture),
    team1 text NOT NULL,
    team2 text NOT NULL,
    pick text NOT NULL CHECK (pick IN (team1,team2)),
    voted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS vote_by_player ON pronostics.vote (guild_id,user_id,fixture,id DESC);
