import asyncio
import logging
import os
from dataclasses import dataclass
from io import BytesIO
from time import monotonic
from urllib.parse import quote

import aiohttp
import interactions
import pandas as pd
from interactions import SlashCommandOption, Extension, SlashContext, slash_command, listen, Task, IntervalTrigger

from fonctions import reliability, tft_accounts, tft_assets, tft_cards, tft_stats
from fonctions.channels_discord import chan_discord
from fonctions.gestion_bdd import engine, lire_bdd_perso
from fonctions.lol_lp import rank_change
from utils.emoji import emote_rank_discord, emote_champ_discord
from utils.lol import dict_rankid
from utils.params import Version, set_tft, api_key_lol


logger = logging.getLogger(__name__)
api_key_tft = os.environ.get('API_tft')

my_region = 'euw1'
region = "europe"
MODE_LABELS = {"ALL": "Tous modes", "RANKED": "Classé", "NORMAL": "Hors classé"}
PAGE_SIZE = 20


async def riot_get(session, path, *, host=region, key=api_key_tft):
    url = f"https://{host}.api.riotgames.com/{path}"
    service = "tft" if key == api_key_tft else "lol"
    for attempt in range(2):
        await reliability.limit(service)
        async with session.get(url, headers={"X-Riot-Token": key}) as response:
            reliability.quotas(service, response.headers)
            if response.status == 429:
                reliability.cooldown(service, response.headers)
            if response.status != 429 or attempt:
                response.raise_for_status()
                return await response.json()


async def resolve_tft_puuid(session, player):
    """Réutiliser le PUUID TFT connu ou le résoudre via le Riot ID courant."""
    if player.tft_puuid:
        return player.tft_puuid
    if not api_key_lol or not api_key_tft or not player.lol_puuid:
        raise ValueError("Identifiants Riot incomplets pour la synchronisation TFT.")
    account = await riot_get(session, f"riot/account/v1/accounts/by-puuid/{player.lol_puuid}",
                             key=api_key_lol)
    name = quote(account["gameName"], safe="")
    tag = quote(account["tagLine"], safe="")
    tft_account = await riot_get(session, f"riot/account/v1/accounts/by-riot-id/{name}/{tag}",
                                 key=api_key_tft)
    puuid = tft_account.get("puuid")
    if not isinstance(puuid, str) or not puuid.strip():
        raise ValueError("Riot n’a pas renvoyé de PUUID TFT.")
    return puuid.strip()


async def get_stats_ranked(session, puuid):
    stats = await riot_get(session, f"tft/league/v1/by-puuid/{puuid}", host=my_region)
    return next((entry for entry in stats if entry["queueType"] == "RANKED_TFT"), {})


async def get_matchs_by_puuid(session, puuid, count=PAGE_SIZE, *, start=0):
    matches = await riot_get(session, f"tft/match/v1/matches/by-puuid/{puuid}/ids?start={start}&count={count}")
    if not isinstance(matches, list) or not all(isinstance(mid, str) and mid for mid in matches):
        raise aiohttp.ClientPayloadError("Historique TFT invalide.")
    return matches


_profiles = {}


async def profile_icon(session, player, participant):
    """Un seul appel facultatif sur le compte suivi, jamais pour les sept adversaires."""
    icon = participant.get("profileIconId", participant.get("profile_icon_id"))
    if isinstance(icon, int) and icon >= 0:
        return icon
    saved = _profiles.get(player.tft_puuid)
    if saved and saved[0] > monotonic():
        return saved[1]
    if session is None or not api_key_tft:
        return None
    try:
        profile = await asyncio.wait_for(riot_get(
            session, f"tft/summoner/v1/summoners/by-puuid/{player.tft_puuid}", host=my_region
        ), timeout=3)
        icon = profile.get("profileIconId")
        if isinstance(icon, int) and icon >= 0:
            _profiles[player.tft_puuid] = monotonic() + 6*3600, icon
            return icon
    except (aiohttp.ClientError, asyncio.TimeoutError, AttributeError, ValueError):
        pass


async def matchtft_by_puuid(idgames, session, puuid, match_id=None):
    if match_id is None:
        matches = await get_matchs_by_puuid(session, puuid)
        if not 0 <= idgames < len(matches):
            return None, None, puuid
        match_id = matches[idgames]
    match = await riot_get(session, f"tft/match/v1/matches/{match_id}")
    if match.get("metadata", {}).get("match_id") != match_id:
        raise aiohttp.ClientPayloadError("Identifiant de partie TFT incohérent.")
    return pd.DataFrame(match), match_id, puuid


async def command_players(ctx, *names):
    if not ctx.guild_id:
        await ctx.send("Utilise cette commande sur un serveur Discord.")
        return
    players = await asyncio.to_thread(tft_accounts.accounts, engine, ctx.guild_id)
    try:
        return [tft_accounts.find_account(players, name) for name in names]
    except ValueError as error:
        await ctx.send(str(error))


def player_color(player):
    return interactions.Color.from_rgb(player.R, player.G, player.B)


@dataclass
class TftGame:
    match_id: str
    stats: dict
    minutes: int
    traits: pd.DataFrame
    units: pd.DataFrame
    participants: list
    game_version: str = ""


async def load_game(player, session, idgames=0, match_id=None):
    detail, match_id, tft_puuid = await matchtft_by_puuid(
        idgames, session, player.tft_puuid, match_id
    )
    if detail is None:
        return None
    info = detail["info"]
    participant = next((p for p in info["participants"] if p.get("puuid") == tft_puuid), None)
    if participant is None:
        raise aiohttp.ClientPayloadError("Joueur absent de la partie TFT.")
    last_round = participant["last_round"]
    stage = 2 + sum(last_round >= start for start in (12, 19, 26, 32, 39))
    offset = {2: 4, 3: 11, 4: 18, 5: 25, 6: 32, 7: 39}[stage]
    stats = dict(
        mode="RANKED" if info["queue_id"] == 1100 else "NORMAL",
        top=participant["placement"], gold=participant["gold_left"],
        level=participant["level"], dmg=tft_stats.player_damage(participant, info["participants"]),
        last_round=f"{stage}-{last_round - offset}", set=info["tft_set_number"],
        played_at=tft_stats.game_datetime(info.get("game_datetime")),
    )
    return TftGame(match_id, stats, round(info["game_length"] / 60),
                   pd.DataFrame(participant["traits"]), pd.DataFrame(participant["units"]),
                   info["participants"], info.get("game_version"))


async def opponent_names(game, player, session):
    """Ne solliciter Riot que pour les noms absents de la dernière partie affichée."""
    names = {}
    limit = asyncio.Semaphore(2)

    async def resolve(p):
        puuid = p.get("puuid")
        if not puuid or puuid == player.tft_puuid:
            return
        if p.get("riotIdGameName") or p.get("summoner_name"):
            names[puuid] = p.get("riotIdGameName") or p["summoner_name"]
            return
        try:
            async with limit:
                data = await riot_get(session, f"riot/account/v1/accounts/by-puuid/{puuid}")
                names[puuid] = data.get("gameName")
        except (aiohttp.ClientError, asyncio.TimeoutError, AttributeError, ValueError):
            pass

    try:
        await asyncio.wait_for(asyncio.gather(*(resolve(p) for p in game.participants)), timeout=4)
    except asyncio.TimeoutError:
        pass
    return names


def current_rank(player, profile, tracked):
    if not profile:
        return dict(title="Non classé", detail="En placement")
    wins, losses = profile["wins"], profile["losses"]
    wr = round(wins / max(wins + losses, 1) * 100, 1)
    tier, rank, lp = profile["tier"], profile["rank"], profile["leaguePoints"]
    title = f"{tft_cards.TIERS.get(tier, tier)} {rank} | {lp} LP"
    detail = f"{wr:g} % de victoires".replace(".", ",")
    if tracked:
        change = rank_change(f"{player.tier} {player.rank}", player.LP,
                             f"{tier} {rank}", lp, dict_rankid)
        title += f" ({change.signed_lp})"
        if change.placement or change.divisions:
            action = "Placement" if change.placement else "Promotion" if change.divisions > 0 else "Relégation"
            detail = action + " · " + detail
    else:
        detail = "Classement actuel · " + detail
    return dict(title=title, detail=detail, tier=tier)


def fallback_embed(player, card):
    """Ce texte n'est envoyé que si la pièce jointe est indisponible."""
    hero = next(r for r in card["rows"] if r["focus"])
    rank = card["ranking"]
    embed = interactions.Embed(
        title=f"TFT · {player.name.upper()} · Top {hero['top']} · {card['mode']}",
        color=player_color(player),
        description=card["summary"],
    )
    damage = "Dégâts indisponibles" if hero["damage"] is None else f"{hero['damage']} dégâts"
    embed.add_field(name=f"Set {card['set_id']} · {card['minutes']} min · Manche {card['last_round']}",
                    value=f"Niveau {hero['level']} · {card['gold']} or · {damage}", inline=True)
    embed.add_field(name=rank["title"], value=rank["detail"], inline=True)
    for title, items in (
        ("Synergies actives", [f"{t['count']} {t['name']}" for t in hero["traits"]]),
        ("Plateau", [f"{u['name']} {u['tier']}⭐" for u in hero["units"]]),
        ("Objets équipés", [u["name"] + " · " + ", ".join(item["name"] for item in u["items"])
                            for u in hero["units"] if u["items"]]),
        ("Optimisations", hero["augments"]),
    ):
        if items:
            sep = "\n" if title == "Objets équipés" else " · "
            embed.add_field(name=title, value=sep.join(items)[:1024], inline=False)
    embed.set_footer(text=f"Version {Version} by Tomlora - Match {card['match_id']}")
    return embed


async def recap_payload(player, session, game, profile, *, placements=()):
    stats = game.stats
    hero = next(p for p in game.participants if p.get("puuid") == player.tft_puuid)
    catalogue, names, icon = await asyncio.gather(
        tft_assets.catalog(session, stats["set"], game.game_version),
        opponent_names(game, player, session), profile_icon(session, player, hero),
    )
    avatar = f"{catalogue['version']}/img/profileicon/{icon}.png" if icon is not None and catalogue else None
    summary = None
    if len(placements) > 1:
        summary = (f"{len(placements)} parties  ·  Top 1 × {placements.count(1)}  ·  "
                   f"Top 4 × {sum(p <= 4 for p in placements)}  ·  "
                   f"Moyenne {sum(placements) / len(placements):.2f}  ·  Dernière partie affichée, LP sur la période")
    card = dict(rows=tft_cards.lobby(game.participants, player, catalogue, names),
                match_id=game.match_id, set_id=stats["set"], mode=MODE_LABELS[stats["mode"]],
                minutes=game.minutes, last_round=stats["last_round"], gold=stats["gold"],
                ranking=current_rank(player, profile, bool(placements)), avatar=avatar, summary=summary)
    return fallback_embed(player, card), card


async def catch_up(player, session, run):
    async def fetch(start, count):
        if not start:
            return await get_matchs_by_puuid(session, player.tft_puuid, count=count)
        if run is not None:
            await run.progress(backlog=start, pending=False)
        return await get_matchs_by_puuid(session, player.tft_puuid, count=count, start=start)

    matches = await reliability.missed_matches(fetch, player.last_match, size=PAGE_SIZE)
    if not matches:
        return

    # Seul le dernier match nécessite les participants pour la carte Discord.
    # En cas d'interruption, les lots terminés sont réutilisés sans recontacter Riot.
    placements = await asyncio.to_thread(tft_accounts.saved_placements, engine, player, matches)
    for offset in range(0, len(matches), PAGE_SIZE):
        batch = matches[offset:offset + PAGE_SIZE]
        if run is not None:
            await run.progress(backlog=len(matches) - offset, pending=False)
        games = []
        for mid in batch:
            if mid in placements and mid != matches[-1]:
                continue
            game = await load_game(player, session, match_id=mid)
            placements[mid] = game.stats["top"]
            games.append(game)
        if batch[-1] != matches[-1] and games:
            if not await asyncio.to_thread(tft_accounts.prepare_recap, engine, player, games):
                return

    latest = games[-1]
    profile = await get_stats_ranked(session, player.tft_puuid)
    embed, card = await recap_payload(player, session, latest, profile,
                                      placements=list(placements.values()))
    pending = dict(
        match_id=latest.match_id, embed=embed.to_dict(), card=card,
        rank=dict(tier=profile.get("tier", "Non-classe"), rank=profile.get("rank", "0"),
                  lp=profile.get("leaguePoints", 0)),
    )
    if await asyncio.to_thread(tft_accounts.prepare_recap, engine, player, games, pending):
        return pending


async def send_card(destination, embed, renderer, *, delivery=None, session=None, **data):
    delivery = delivery or {}
    recap = renderer is tft_cards.recap
    if recap and "ranking" not in data:
        # L'ancien JSON ne contient le classement que dans son embed.
        gear = next((r.get("gear") for r in data.get("rows", []) if r["focus"]), [])
        if gear:
            details = "\n".join(f"**{unit}** · {items}" for unit, items in gear)
            embed.add_field(name="Objets équipés", value=details[:1024], inline=False)
        return await destination.send(embeds=embed, **delivery)
    if data:
        try:
            if recap:
                data["images"] = await tft_assets.images(session, data["rows"], data["avatar"])
            png = await asyncio.to_thread(renderer, **data)
        except Exception:
            logger.exception("Rendu de la carte TFT indisponible")
        else:
            try:
                kwargs = {} if recap else {"embeds": embed}
                return await destination.send(file=interactions.File(BytesIO(png), file_name="tft.png"),
                                              **kwargs, **delivery)
            except interactions.errors.Forbidden:
                # Si seules les pièces jointes sont interdites, conserver le récap texte.
                pass
    return await destination.send(embeds=embed, **delivery)


def stats_options(*, individual=False, minimum=False):
    options = []
    if individual:
        options.append(SlashCommandOption(name="joueur", description="Pseudo ou Pseudo#TAG",
                                          type=interactions.OptionType.STRING, required=True))
    options.extend([
        SlashCommandOption(name="set", description="Numéro du set, par défaut le set actif",
                           type=interactions.OptionType.INTEGER, min_value=1, required=False),
        SlashCommandOption(name="mode", description="Mode de jeu", type=interactions.OptionType.STRING, required=False,
                           choices=[{"name": name, "value": val} for name, val in (
                               ("Tous", "ALL"), ("Classé", "RANKED"), ("Hors classé", "NORMAL"))]),
    ])
    if minimum:
        options.append(SlashCommandOption(
            name="minimum", type=interactions.OptionType.INTEGER, min_value=1, required=False,
            description="Parties requises pour comparer les moyennes et taux"))
    return options


def set_label(set_id, mode):
    return f"Set {set_id} · {MODE_LABELS[mode]}"


async def localized(set_id, kind):
    async with aiohttp.ClientSession() as session:
        catalog = await tft_assets.catalog(session, set_id, kinds=(kind,))
    return lambda ref: tft_assets.resolve(catalog, kind, ref)["name"]


def mean_damage(frame):
    valid = frame["dmg"].dropna()
    return int(round(valid.mean())) if len(valid) else None


async def recent(ctx, joueur, set_id, mode, graph):
    await ctx.defer()
    players = await command_players(ctx, joueur)
    if not players:
        return
    player, = players
    rows = await asyncio.to_thread(tft_stats.history, engine, player, set_id, mode)
    subtitle = set_label(set_id, mode)
    if not rows:
        return await ctx.send(f"Aucune partie datée pour {player.name} · {subtitle}. "
                              "Les anciennes parties sans date restent dans /tftstats.")
    title = "Progression" if graph else "Historique"
    embed = interactions.Embed(title=f"{title} TFT · {player.name}", color=player_color(player))
    embed.set_footer(text=f"{subtitle} · {len(rows)} parties datées")
    if graph:
        placements = [r.top for r in reversed(rows)]
        embed.description = "Du plus ancien au plus récent\n" + " → ".join(map(str, placements))
        return await send_card(ctx, embed, tft_cards.progression, name=player.name, set_id=set_id,
                               mode=MODE_LABELS[mode], placements=placements)
    embed.description = "\n".join(
        f"**Top {r.top}** · <t:{int(r.played_at.timestamp())}:f> · {r.mode} · niv. {r.level} · "
        f"{r.dmg if r.dmg is not None else '—'} dégâts · `{r.match_id}`" for r in rows)
    await ctx.send(embeds=embed)


async def composition_table(ctx, set_id, mode, minimum, player=None, order="avg_top"):
    entries = await asyncio.to_thread(tft_stats.compositions, engine, ctx.guild_id, set_id, minimum,
                                      mode, player, order)
    if not entries:
        return await ctx.send("Aucune composition active avec ce minimum de parties sur ce set.")
    trait_name = await localized(set_id, "trait")
    lines = []
    for i, row in enumerate(entries, 1):
        traits = " + ".join(map(trait_name, row.traits))
        lines.append(f"**{i}. {traits}** · {row.games} parties\n"
                     f"Moy. {row.avg_top:.2f} · Top 1 {row.wins:.1f} % · Top 4 {row.top4:.1f} %")
    embed = interactions.Embed(
        title="Compositions TFT · " + (player.name if player else "Serveur"),
        description="\n\n".join(lines), color=player_color(player) if player else 0x68DFC9)
    embed.set_footer(text=f"{set_label(set_id, mode)} · Deux synergies dominantes · Minimum {minimum}")
    await ctx.send(embeds=embed)


class tft(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot
        self._update_lock = asyncio.Lock()

    @listen()
    async def on_startup(self):
        await asyncio.to_thread(tft_accounts.ensure_schema, engine)
        self.updatetft.start()
        await self.updatetft()

    @slash_command(name="gametft",
                                    description="Recap tft",
                                    options=[
                                        SlashCommandOption(name="summonername",
                                                    description="Pseudo ou Pseudo#TAG",
                                                    type=interactions.OptionType.STRING,
                                                    required=True),
                                        SlashCommandOption(name="idgames",
                                                    description="numero de la game",
                                                    type=interactions.OptionType.INTEGER,
                                                    required=False,
                                                    min_value=0,
                                                    max_value=19)])
    async def gametft(self,
                      ctx: SlashContext,
                      summonername,
                      idgames: int = 0):

        await ctx.defer(ephemeral=False)
        players = await command_players(ctx, summonername)
        if not players:
            return
        async with aiohttp.ClientSession() as session:
            try:
                player = players[0]
                if not player.tft_puuid:
                    return await ctx.send("La synchronisation du PUUID TFT est en attente.")
                game = await load_game(player, session, idgames)
                if game is None:
                    return await ctx.send("Aucune partie TFT trouvée à cette position.")
                profile = await get_stats_ranked(session, player.tft_puuid)
                embed, card = await recap_payload(player, session, game, profile)
            except (aiohttp.ClientError, asyncio.TimeoutError):
                return await ctx.send("Riot est indisponible. Réessaie dans quelques minutes.")
            await send_card(ctx, embed, tft_cards.recap, session=session, **card)

    async def update_player(self, player, session, *, run=None):
        tft_puuid = player.tft_puuid
        pending = player.pending_recap
        if pending:
            if not await asyncio.to_thread(tft_accounts.still_pending, engine, player):
                return
        elif not api_key_tft or (not tft_puuid and not api_key_lol):
            raise reliability.Incident("key")
        elif not tft_puuid or player.needs_initial_sync:
            if not tft_puuid:
                tft_puuid = await resolve_tft_puuid(session, player)
                # Sauvegarder l'identité avant tout appel à l'historique ou au classement.
                needs_sync = await asyncio.to_thread(
                    tft_accounts.link_account, engine, player.tracker_id, tft_puuid,
                    lol_puuid=player.lol_puuid,
                )
                if not needs_sync:
                    return
            matches = await get_matchs_by_puuid(session, tft_puuid, count=1)
            latest = matches[0] if matches else None
            profile = await get_stats_ranked(session, tft_puuid) if latest else {}
            await asyncio.to_thread(tft_accounts.initialize_tracking, engine, player.tracker_id,
                                    tft_puuid, latest, profile)
            return

        else:
            pending = await catch_up(player, session, run)
            if not pending:
                return

        if run is not None:
            await run.progress(backlog=0, pending=True)
        try:
            channels = await asyncio.to_thread(chan_discord, player.server_id)
        except KeyError as exc:
            raise reliability.Incident("permission") from exc
        if not channels or not channels.tft:
            raise reliability.Incident("permission")

        # Rejouer le même récap après une panne Discord, même après redémarrage du bot.
        channel = await self.bot.fetch_channel(channels.tft)
        if not channel or not channel.guild or int(channel.guild.id) != int(player.server_id):
            raise reliability.Incident("permission")
        delivery = reliability.delivery("tft", player.server_id, player.tracker_id, pending["match_id"])
        sent = await send_card(channel, interactions.Embed.from_dict(pending["embed"]), tft_cards.recap,
                               delivery=delivery, session=session, **pending.get("card", {}))
        if not sent or not sent.id:
            raise reliability.Incident("discord")
        await asyncio.to_thread(tft_accounts.confirm_recap, engine, player, pending)

    @Task.create(IntervalTrigger(minutes=5))
    async def updatetft(self):
        if self._update_lock.locked():
            return
        timeout = aiohttp.ClientTimeout(total=20)
        async with self._update_lock, aiohttp.ClientSession(timeout=timeout) as session:
            players = await asyncio.to_thread(tft_accounts.accounts, engine)
            for player in sorted(players, key=lambda p: p.pending_recap is None):
                if not player.tft_enabled:
                    continue
                try:
                    async with reliability.tracking(engine, player.server_id, "tft", player.tracker_id) as run:
                        if run is not None:
                            await self.update_player(player, session, run=run)
                except Exception:
                    logger.exception("Échec du suivi TFT du compte %s", player.tracker_id)

    @slash_command(name="tft", description="Progression, historique et statistiques TFT du serveur")
    async def tft_group(self, ctx: SlashContext):
        pass

    @tft_group.subcommand("progression", sub_cmd_description="Courbe des 20 derniers placements",
                          options=stats_options(individual=True))
    async def progression(self, ctx: SlashContext, joueur: str, set: int = set_tft, mode: str = "ALL"):
        await recent(ctx, joueur, set, mode, graph=True)

    @tft_group.subcommand("historique", sub_cmd_description="Les 20 dernières parties enregistrées",
                          options=stats_options(individual=True))
    async def historique(self, ctx: SlashContext, joueur: str, set: int = set_tft, mode: str = "ALL"):
        await recent(ctx, joueur, set, mode, graph=False)

    @tft_group.subcommand("compositions", sub_cmd_description="Compositions les plus performantes du serveur",
                          options=stats_options(minimum=True))
    async def compositions(self, ctx: SlashContext, set: int = set_tft, mode: str = "ALL", minimum: int = 3):
        await ctx.defer()
        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur Discord.")
        await composition_table(ctx, set, mode, minimum)

    @tft_group.subcommand("records", sub_cmd_description="Records TFT du serveur par set",
                          options=stats_options(minimum=True))
    async def records(self, ctx: SlashContext, set: int = set_tft, mode: str = "ALL", minimum: int = 5):
        await ctx.defer()
        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur Discord.")
        players = await asyncio.to_thread(tft_stats.records, engine, ctx.guild_id, set, mode)
        if not players:
            return await ctx.send("Aucune partie TFT enregistrée avec ces filtres sur le serveur.")
        embed = interactions.Embed(
            title="Records TFT · " + set_label(set, mode), color=0xFFD278,
            description="\n\n".join(tft_stats.record_lines(players, minimum)))
        embed.set_footer(text=f"Moyenne et taux de top 4 à partir de {minimum} parties par compte")
        await ctx.send(embeds=embed)

    @slash_command(name="tftlist", description="Liste des comptes LoL et TFT suivis sur ce serveur")
    async def tftlist(self, ctx: SlashContext):
        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur Discord.")
        players = tft_accounts.accounts(engine, ctx.guild_id)
        if not players:
            return await ctx.send("Aucun compte suivi. Utilise `/lol_compte add` pour en ajouter un.")
        title = "Comptes suivis sur LoL et TFT"
        if not players[0].tft_enabled:
            title = "Comptes LoL • Module TFT désactivé sur ce serveur"
        for start in range(0, len(players), 100):
            await ctx.send(embeds=interactions.Embed(
                title=title,
                description=", ".join(p.name for p in players[start:start + 100]),
                color=interactions.Color.random()))

    @slash_command(name="tftstats",
                   description="Statistiques globales d'un joueur TFT",
                   options=[
                       SlashCommandOption(name="summonername",
                                          description="Pseudo ou Pseudo#TAG",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name='set',
                                          description='Numéro du set',
                                          type=interactions.OptionType.INTEGER,
                                          required=False),
                       SlashCommandOption(name="mode",
                                          description="Mode de jeu",
                                          type=interactions.OptionType.STRING,
                                          required=False,
                                          choices=[
                                              {"name": "Ranked", "value": "RANKED"},
                                              {"name": "Normal", "value": "NORMAL"},
                                              {"name": "Tous", "value": "ALL"}
                                          ])])
    async def tftstats(self, ctx: SlashContext, summonername: str, set : int = set_tft, mode: str = "ALL"):
        await ctx.defer(ephemeral=False)

        players = await command_players(ctx, summonername)
        if not players:
            return
        player = players[0]
        summonername = player.name
        df_stats = lire_bdd_perso('''
            SELECT top, gold, level, dmg, mode, "set"
            FROM trackertft_stats
            WHERE joueur=:id AND "set"=:set AND (:mode='ALL' OR mode=:mode)
        ''', index_col=None, params={"id": player.tft_id, "set": set, "mode": mode}).T

        if df_stats.empty:
            await ctx.send(f"Aucune statistique trouvée pour **{summonername.upper()}**.")
            return

        # Calculs
        total_games = len(df_stats)
        avg_placement = round(df_stats['top'].mean(), 2)
        top1_count = len(df_stats[df_stats['top'] == 1])
        top4_count = len(df_stats[df_stats['top'] <= 4])
        top1_rate = round((top1_count / total_games) * 100, 1)
        top4_rate = round((top4_count / total_games) * 100, 1)
        avg_gold = round(df_stats['gold'].mean(), 1)
        avg_level = round(df_stats['level'].mean(), 1)
        avg_dmg = mean_damage(df_stats)

        # Distribution des placements
        placement_dist = df_stats['top'].value_counts().sort_index()

        color = player_color(player)

        # Création de l'embed
        mode_text = "Toutes parties" if mode == "ALL" else mode
        embed = interactions.Embed(
            title=f"📊 Statistiques TFT - {summonername.upper()}",
            description=f"**{total_games}** parties analysées ({mode_text})",
            color=color
        )

        embed.add_field(
            name="🏆 Placements",
            value=f"**Moyenne** : {avg_placement}\n**Top 1** : {top1_count} ({top1_rate}%)\n**Top 4** : {top4_count} ({top4_rate}%)",
            inline=True
        )

        embed.add_field(
            name="📈 Moyennes",
            value=f"**Or restant** : {avg_gold}\n**Niveau** : {avg_level}\n"
                  f"**Dégâts** : {avg_dmg if avg_dmg is not None else '—'}",
            inline=True
        )

        # Distribution visuelle des placements
        dist_text = ""
        for i in range(1, 9):
            count = placement_dist.get(i, 0)
            percentage = round((count / total_games) * 100, 1) if total_games > 0 else 0
            bar = "█" * int(percentage / 5) + "░" * (20 - int(percentage / 5))
            dist_text += f"`{i}` {bar} {count} ({percentage}%)\n"

        embed.add_field(
            name="📊 Distribution des placements",
            value=dist_text,
            inline=False
        )

        embed.set_footer(text=f'Version {Version} by Tomlora')
        await ctx.send(embeds=embed)


    @slash_command(name="tftleaderboard",
                   description="Classement des joueurs TFT suivis")
    async def tftleaderboard(self, ctx: SlashContext):
        await ctx.defer(ephemeral=False)

        if not ctx.guild_id:
            return await ctx.send("Utilise cette commande sur un serveur Discord.")
        players = tft_accounts.accounts(engine, ctx.guild_id)
        if not players:
            return await ctx.send("Aucun joueur suivi trouvé.")
        players.sort(key=lambda p: (dict_rankid.get(f"{p.tier} {p.rank}", 0), int(p.LP or 0)),
                     reverse=True)
        podium = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for i, player in enumerate(players, 1):
            position = podium.get(i, f"`{i}.`")
            if player.needs_initial_sync:
                label = "Synchronisation en attente" if player.tft_enabled else "Module TFT désactivé"
            elif player.tier == "Non-classe":
                label = "Non classé"
            else:
                emote = emote_rank_discord.get(player.tier, "")
                label = f"{emote} {player.tier} {player.rank} ({player.LP} LP)"
            lines.append(f"{position} **{player.name}** - {label}")
        for start in range(0, len(lines), 25):
            embed = interactions.Embed(title="🏆 Classement TFT",
                                       description="\n".join(lines[start:start + 25]),
                                       color=interactions.Color.from_rgb(255, 215, 0))
            embed.set_footer(text=f'Version {Version} by Tomlora')
            await ctx.send(embeds=embed)

    @slash_command(name="tftcompo",
                   description="Compositions les plus jouées/performantes",
                   options=[
                       SlashCommandOption(name="summonername",
                                          description="Pseudo ou Pseudo#TAG",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name='set',
                                          description='Numéro du set',
                                          type=interactions.OptionType.INTEGER,
                                          required=False),
                       SlashCommandOption(name="tri",
                                          description="Trier par",
                                          type=interactions.OptionType.STRING,
                                          required=False,
                                          choices=[
                                              {"name": "Plus jouées", "value": "count"},
                                              {"name": "Meilleur placement moyen", "value": "avg_top"}
                                          ]),
                       SlashCommandOption(name="traits", type=interactions.OptionType.BOOLEAN, required=False,
                                          description="Afficher chaque synergie séparément")])
    async def tftcompo(self, ctx: SlashContext, summonername: str, set: int = set_tft,
                       tri: str = "count", traits: bool = False):
        await ctx.defer(ephemeral=False)

        players = await command_players(ctx, summonername)
        if not players:
            return
        player = players[0]
        summonername = player.name
        if not traits:
            return await composition_table(ctx, set, "ALL", 1, player, tri)

        # Récupérer les traits avec les placements
        df_traits = lire_bdd_perso('''
            SELECT t.name, t.tier_current, t.tier_total, t.num_units, t.id, s.top
            FROM trackertft_traits t
            INNER JOIN trackertft_stats s ON t.id = s.match_id AND t.joueur = s.joueur
            WHERE t.joueur=:id AND s."set"=:set
            AND t.tier_current > 0
        ''', index_col=None, params={"id": player.tft_id, "set": set}).T

        if df_traits.empty:
            await ctx.send(f"Aucune composition trouvée pour **{summonername.upper()}**.")
            return

        df_traits['name_clean'] = df_traits['name'].map(await localized(set, "trait"))

        # Agréger par trait
        trait_stats = df_traits.groupby('name_clean').agg(
            count=('id', 'nunique'),
            avg_top=('top', 'mean'),
            total_units=('num_units', 'sum')
        ).reset_index()

        # Trier
        if tri == "count":
            trait_stats = trait_stats.sort_values('count', ascending=False)
        else:
            trait_stats = trait_stats.sort_values('avg_top', ascending=True)

        # Top 10
        trait_stats = trait_stats.head(10)

        color = player_color(player)

        # Création de l'embed
        tri_text = "les plus jouées" if tri == "count" else "les plus performantes"
        embed = interactions.Embed(
            title=f"🎯 Compositions {tri_text} - {summonername.upper()}",
            color=color
        )

        compo_text = ""
        for idx, row in trait_stats.iterrows():
            name = row['name_clean']
            count = row['count']
            avg_top = round(row['avg_top'], 2)
            compo_text += f"**{name}** : {count} parties | Moy. {avg_top}\n"

        embed.add_field(name="Top 10 Traits", value=compo_text or "Aucune donnée", inline=False)
        embed.set_footer(text=f'Version {Version} by Tomlora')

        await ctx.send(embeds=embed)


    @slash_command(name="tftcompare",
                   description="Comparer deux joueurs TFT",
                   options=[
                       SlashCommandOption(name="joueur1",
                                          description="Premier joueur",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name="joueur2",
                                          description="Deuxième joueur",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name='set',
                                          description='Numéro du set',
                                          type=interactions.OptionType.INTEGER,
                                          required=False)])
    async def tftcompare(self, ctx: SlashContext, joueur1: str, joueur2: str, set: int = set_tft):
        await ctx.defer(ephemeral=False)

        players = await command_players(ctx, joueur1, joueur2)
        if not players:
            return
        joueur1, joueur2 = (p.name for p in players)

        def get_player_stats(player):
            df = lire_bdd_perso('''
                SELECT top, gold, level, dmg
                FROM trackertft_stats
                WHERE joueur=:id AND "set"=:set
            ''', index_col=None, params={"id": player.tft_id, "set": set}).T

            if df.empty:
                return None
            
            total = len(df)
            return {
                'games': total,
                'avg_top': round(df['top'].mean(), 2),
                'top1': len(df[df['top'] == 1]),
                'top4': len(df[df['top'] <= 4]),
                'top1_rate': round((len(df[df['top'] == 1]) / total) * 100, 1),
                'top4_rate': round((len(df[df['top'] <= 4]) / total) * 100, 1),
                'avg_gold': round(df['gold'].mean(), 1),
                'avg_level': round(df['level'].mean(), 1),
                'avg_dmg': mean_damage(df)
            }

        stats1 = get_player_stats(players[0])
        stats2 = get_player_stats(players[1])

        if not stats1:
            await ctx.send(f"Aucune statistique trouvée pour **{joueur1.upper()}**.")
            return
        if not stats2:
            await ctx.send(f"Aucune statistique trouvée pour **{joueur2.upper()}**.")
            return

        # Fonction pour afficher qui est meilleur
        def compare(val1, val2, lower_is_better=False):
            if lower_is_better:
                if val1 < val2:
                    return "🟢", "🔴"
                elif val1 > val2:
                    return "🔴", "🟢"
            else:
                if val1 > val2:
                    return "🟢", "🔴"
                elif val1 < val2:
                    return "🔴", "🟢"
            return "🟡", "🟡"

        embed = interactions.Embed(
            title=f"⚔️ {joueur1.upper()} vs {joueur2.upper()}",
            color=interactions.Color.from_rgb(138, 43, 226)
        )

        # Comparaisons
        comparisons = [
            ("Parties jouées", stats1['games'], stats2['games'], False),
            ("Placement moyen", stats1['avg_top'], stats2['avg_top'], True),
            ("Top 1 rate", f"{stats1['top1_rate']}%", f"{stats2['top1_rate']}%", False),
            ("Top 4 rate", f"{stats1['top4_rate']}%", f"{stats2['top4_rate']}%", False),
            ("Or moyen", stats1['avg_gold'], stats2['avg_gold'], False),
            ("Niveau moyen", stats1['avg_level'], stats2['avg_level'], False),
            ("Dégâts moyens", stats1['avg_dmg'], stats2['avg_dmg'], False),
        ]

        j1_text = ""
        j2_text = ""

        for label, v1, v2, lower_better in comparisons:
            if v1 is None or v2 is None:
                j1_text += f"⚪ **{label}** : {v1 if v1 is not None else '—'}\n"
                j2_text += f"⚪ **{label}** : {v2 if v2 is not None else '—'}\n"
                continue
            # Convertir pour comparaison numérique si pourcentage
            v1_num = float(str(v1).replace('%', '')) if isinstance(v1, str) else v1
            v2_num = float(str(v2).replace('%', '')) if isinstance(v2, str) else v2
            
            e1, e2 = compare(v1_num, v2_num, lower_better)
            j1_text += f"{e1} **{label}** : {v1}\n"
            j2_text += f"{e2} **{label}** : {v2}\n"

        embed.add_field(name=joueur1.upper(), value=j1_text, inline=True)
        embed.add_field(name=joueur2.upper(), value=j2_text, inline=True)

        embed.set_footer(text=f'Version {Version} by Tomlora • 🟢 Meilleur | 🔴 Moins bon | 🟡 Égalité')

        await ctx.send(embeds=embed)


    @slash_command(name="tftunits",
                   description="Champions les plus joués par un joueur",
                   options=[
                       SlashCommandOption(name="summonername",
                                          description="Pseudo ou Pseudo#TAG",
                                          type=interactions.OptionType.STRING,
                                          required=True),
                       SlashCommandOption(name='set',
                                          description='Numéro du set',
                                          type=interactions.OptionType.INTEGER,
                                          required=False),
                       SlashCommandOption(name="tri",
                                          description="Trier par",
                                          type=interactions.OptionType.STRING,
                                          required=False,
                                          choices=[
                                              {"name": "Plus joués", "value": "count"},
                                              {"name": "Meilleur placement", "value": "avg_top"}
                                          ])])
    async def tftunits(self, ctx: SlashContext, summonername: str, set: int = set_tft, tri: str = "count"):
        await ctx.defer(ephemeral=False)

        players = await command_players(ctx, summonername)
        if not players:
            return
        player = players[0]
        summonername = player.name

        # Récupérer les unités avec les placements
        df_units = lire_bdd_perso('''
            SELECT m.character_id, m.tier, m.rarity, m.id, s.top
            FROM trackertft_mobs m
            INNER JOIN trackertft_stats s ON m.id = s.match_id AND m.joueur = s.joueur
            WHERE m.joueur=:id AND s."set"=:set
        ''', index_col=None, params={"id": player.tft_id, "set": set}).T

        if df_units.empty:
            await ctx.send(f"Aucune unité trouvée pour **{summonername.upper()}**.")
            return

        df_units['name_clean'] = df_units['character_id'].map(await localized(set, "champion"))

        # Agréger par unité
        unit_stats = df_units.groupby('name_clean').agg(
            count=('id', 'nunique'),
            avg_top=('top', 'mean'),
            avg_tier=('tier', 'mean')
        ).reset_index()

        # Trier
        if tri == "count":
            unit_stats = unit_stats.sort_values('count', ascending=False)
        else:
            unit_stats = unit_stats.sort_values('avg_top', ascending=True)

        # Top 15
        unit_stats = unit_stats.head(15)

        color = player_color(player)

        # Création de l'embed
        tri_text = "les plus joués" if tri == "count" else "les plus performants"
        embed = interactions.Embed(
            title=f"👾 Champions {tri_text} - {summonername.upper()}",
            color=color
        )

        units_text = ""
        for idx, row in unit_stats.iterrows():
            name = row['name_clean']
            count = row['count']
            avg_top = round(row['avg_top'], 2)
            avg_tier = round(row['avg_tier'], 1)
            
            # Récupérer l'emote du champion
            emote = emote_champ_discord.get(name.replace(" ", ""), name)
            stars = "⭐" * int(round(avg_tier))
            
            units_text += f"{emote} **{name}** {stars} : {count} parties | Moy. {avg_top}\n"

        embed.add_field(name="Top 15 Champions", value=units_text or "Aucune donnée", inline=False)
        embed.set_footer(text=f'Version {Version} by Tomlora')

        await ctx.send(embeds=embed)


def setup(bot):
    tft(bot)
