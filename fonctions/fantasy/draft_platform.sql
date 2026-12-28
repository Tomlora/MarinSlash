-- Les drafts déjà lancées ou programmées continuent sur Discord.
ALTER TABLE fantasy.league
    ADD COLUMN IF NOT EXISTS draft_platform text NOT NULL DEFAULT 'discord'
        CHECK (draft_platform IN ('discord', 'web'));

INSERT INTO fantasy.operation_version VALUES (5) ON CONFLICT DO NOTHING;
