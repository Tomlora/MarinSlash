"""Saison globale de League of Legends, partagée par tous les serveurs."""
import asyncio
from contextlib import asynccontextmanager

from sqlalchemy import text


_transition = asyncio.Lock()
_activities = set()


@asynccontextmanager
async def season_activity():
    """Les opérations courantes peuvent se chevaucher, sauf pendant une transition."""
    done = asyncio.get_running_loop().create_future()
    async with _transition:
        _activities.add(done)
    try:
        yield
    finally:
        _activities.remove(done)
        done.set_result(None)


async def switch_season(engine, table_source, table_copy, season_ugg):
    """Terminer les bilans et les suivis en cours avant de renommer leurs tables."""
    from fonctions.match_worker import between_matches

    async with _transition:
        if _activities:
            await asyncio.wait(_activities.copy())
        return await between_matches(advance_season, engine, table_source, table_copy, season_ugg)


def current_season():
    from fonctions.gestion_bdd import engine

    with engine.connect() as conn:
        return int(conn.execute(text(
            "SELECT value FROM settings WHERE parametres = 'saison'"
        )).scalar_one())


async def resolve_season(season=None):
    """0 désigne toutes les saisons. Seule une option absente suit la saison active."""
    return await asyncio.to_thread(current_season) if season is None else season


class SeasonError(ValueError):
    """Refus de la transition, avec un message destiné au propriétaire."""


def advance_season(engine, table_source, table_copy, season_ugg):
    """Archive et réinitialise les deux classements dans une transaction PostgreSQL."""
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        rows = conn.execute(text("""
            SELECT parametres, value FROM settings
            WHERE parametres IN ('saison', 'split', 'last_season', 'season_ugg')
            ORDER BY parametres FOR UPDATE
        """)).all()
        settings = dict(rows)
        if len(rows) != 4 or len(settings) != 4:
            raise SeasonError("Paramètres de saison absents ou en double.")
        try:
            season = int(settings['saison'])
            split = int(settings['split'])
            previous_ugg = int(settings['season_ugg'])
        except (ValueError, TypeError) as exc:
            raise SeasonError("Paramètres de saison invalides.") from exc
        if min(season, split, previous_ugg) < 1:
            raise SeasonError("Paramètres de saison invalides.")

        # Aucun identifiant SQL ne provient directement des options Discord.
        source = f"suivi_s{season}"
        archive = f"{source}_{split}"
        target = f"suivi_s{season + 1}"
        aram = f"ranked_aram_s{season}"
        next_aram = f"ranked_aram_s{season + 1}"
        if (table_source, table_copy) != (source, archive):
            raise SeasonError(f"Pour la S{season}, indique {source} comme source et {archive} comme sauvegarde.")
        if type(season_ugg) is not int or not previous_ugg < season_ugg <= 2147483647:
            raise SeasonError(f"L’identifiant de la nouvelle saison U.GG doit être supérieur à {previous_ugg}.")

        for name in (source, aram, archive, target, next_aram):
            exists = conn.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": name})
            if name in (source, aram) and not exists:
                raise SeasonError(f"Table source absente ({name}).")
            if name not in (source, aram) and exists:
                raise SeasonError(f"La table {name} existe déjà. Aucun écrasement.")

        conn.execute(text(f"LOCK TABLE {source}, {aram} IN ACCESS EXCLUSIVE MODE"))
        conn.execute(text(f"CREATE TABLE {archive} AS TABLE {source}"))
        conn.execute(text(f"ALTER TABLE {source} RENAME TO {target}"))
        conn.execute(text(f"""
            UPDATE {target} SET wins=0, losses=0, "LP"=0, tier='Non-classe', rank='0', serie=0,
                wins_jour=0, losses_jour=0, "LP_jour"=0, tier_jour='Non-classe', rank_jour='0',
                classement_euw=0, classement_percent_euw=0
        """))
        conn.execute(text(f"CREATE TABLE {next_aram} (LIKE {aram} INCLUDING ALL)"))
        conn.execute(text(f"INSERT INTO {next_aram} SELECT * FROM {aram}"))
        conn.execute(text(f"""
            UPDATE {next_aram} SET wins=0, losses=0, lp=0, games=0, k=0, d=0, a=0, rank='IRON',
                serie=0, wins_jour=0, losses_jour=0, lp_jour=0, rank_jour='IRON'
        """))
        values = {"saison": str(season + 1), "last_season": f"{season}_{split}",
                  "split": "1", "season_ugg": str(season_ugg)}
        conn.execute(text("UPDATE settings SET value=:value WHERE parametres=:key"),
                     [{"key": key, "value": value} for key, value in values.items()])
    return season + 1
