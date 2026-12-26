-- Certaines anciennes drafts ne conservaient ni le poste ni le championnat.
-- Ne pas antidater les choix dont on ignore l'heure exacte.
ALTER TABLE fantasy.draft_pick ADD COLUMN IF NOT EXISTS picked_at timestamptz;

WITH legacy AS (
    SELECT dp.id, p.role, initial.slot, initial.acquired_role, initial.acquired_competition,
           dp.player_id, coalesce(dp.picked_at, initial.valid_from, d.started_at) AS chosen_at
    FROM fantasy.draft_pick dp
    JOIN fantasy.draft d ON d.id=dp.draft_id
    JOIN fantasy.pro_player p ON p.id=dp.player_id
    LEFT JOIN LATERAL (
        SELECT h.slot, h.acquired_role, h.acquired_competition, h.valid_from
        FROM fantasy.roster_history h
        WHERE h.season_id=d.season_id AND h.player_id=dp.player_id AND h.reason='draft'
        ORDER BY h.valid_from, h.id LIMIT 1
    ) initial ON true
    WHERE dp.draft_role IS NULL OR dp.draft_competition IS NULL
)
UPDATE fantasy.draft_pick dp
SET draft_role=coalesce(dp.draft_role, l.acquired_role, nullif(l.slot, 'BENCH'), l.role),
    draft_competition=coalesce(dp.draft_competition, l.acquired_competition, (
        SELECT t.competition_code
        FROM fantasy.pro_player_team_history ph JOIN fantasy.pro_team t ON t.id=ph.team_id
        WHERE ph.player_id=l.player_id AND ph.valid_from<=l.chosen_at
          AND (ph.valid_until IS NULL OR ph.valid_until>l.chosen_at)
        ORDER BY ph.valid_from DESC, ph.id DESC LIMIT 1
    ))
FROM legacy l WHERE dp.id=l.id;

INSERT INTO fantasy.operation_version VALUES (3) ON CONFLICT DO NOTHING;
