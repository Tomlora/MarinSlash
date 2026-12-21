-- Migration à exécuter une fois par le propriétaire de la vue.
-- Conserver les filtres locaux (comptes, champion, équipe), les colonnes et les droits.
DO $migration$
DECLARE
    definition text := pg_get_viewdef('public.stats_vs_champ'::regclass, false);
    predicate constant text := '\mm\.season\s*=\s*[0-9]+\M(?=\s*\))';
BEGIN
    IF definition LIKE '%active_lol_season.parametres%' THEN
        RETURN;
    END IF;
    IF (SELECT count(*) FROM regexp_matches(definition, predicate, 'g')) <> 1 THEN
        RAISE EXCEPTION 'Filtre de saison inattendu dans stats_vs_champ. Vue inchangée.';
    END IF;
    definition := regexp_replace(definition, predicate, $sql$
        m.season = (SELECT active_lol_season.value::bigint
                    FROM public.settings AS active_lol_season
                    WHERE active_lol_season.parametres = 'saison')$sql$);
    EXECUTE 'CREATE OR REPLACE VIEW public.stats_vs_champ AS ' || definition;
END
$migration$;
