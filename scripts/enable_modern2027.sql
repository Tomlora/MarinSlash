-- PostgreSQL. Aucun compte n'est basculé vers le nouveau format.
BEGIN;
ALTER TABLE tracker ADD COLUMN IF NOT EXISTS recap_format text DEFAULT 'legacy';

DO $migration$
DECLARE
    col record;
    rule record;
BEGIN
    SELECT a.attnum, a.atttypid, a.atttypmod, t.typtype INTO STRICT col
      FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
     WHERE a.attrelid = 'tracker'::regclass
       AND a.attname = 'recap_format' AND NOT a.attisdropped;

    IF col.typtype = 'e' THEN
        EXECUTE format('ALTER TYPE %s ADD VALUE IF NOT EXISTS %L',
                       col.atttypid::regtype, 'modern2027');
    ELSIF col.atttypid = 'varchar'::regtype AND col.atttypmod BETWEEN 5 AND 13 THEN
        -- Le typmod de varchar(n) vaut n + 4.
        ALTER TABLE tracker ALTER COLUMN recap_format TYPE varchar(10);
    END IF;

    -- Étendre les listes de choix existantes en conservant leurs noms et expressions.
    FOR rule IN
        SELECT conname, pg_get_expr(conbin, conrelid) AS expr, convalidated
          FROM pg_constraint
         WHERE conrelid = 'tracker'::regclass AND contype = 'c'
           AND conkey = ARRAY[col.attnum]
    LOOP
        IF rule.expr LIKE '%''legacy''%' AND rule.expr LIKE '%''modern''%'
           AND rule.expr NOT LIKE '%''modern2027''%' THEN
            EXECUTE format('ALTER TABLE tracker DROP CONSTRAINT %I', rule.conname);
            EXECUTE format(
                'ALTER TABLE tracker ADD CONSTRAINT %I CHECK ((%s) OR recap_format::text = %L) %s',
                rule.conname, rule.expr, 'modern2027',
                CASE WHEN rule.convalidated THEN '' ELSE 'NOT VALID' END
            );
        END IF;
    END LOOP;
END
$migration$;
COMMIT;
