import interactions
from interactions import Extension, SlashContext, SlashCommandOption, slash_command
from interactions.ext.paginators import Paginator

from fonctions.lol_season import resolve_season
from fonctions.gestion_bdd import lire_bdd_perso
from utils.emoji import emote_rank_discord


HIGH_ELO_TIERS = {"MASTER", "GRANDMASTER", "CHALLENGER"}
PLAYERS_PER_PAGE = 10

TIER_ORDER_SQL = """
CASE UPPER(peak_tier)
    WHEN 'IRON' THEN 1
    WHEN 'BRONZE' THEN 2
    WHEN 'SILVER' THEN 3
    WHEN 'GOLD' THEN 4
    WHEN 'PLATINUM' THEN 5
    WHEN 'EMERALD' THEN 6
    WHEN 'DIAMOND' THEN 7
    WHEN 'MASTER' THEN 8
    WHEN 'GRANDMASTER' THEN 9
    WHEN 'CHALLENGER' THEN 10
    ELSE 0
END
"""

DIVISION_ORDER_SQL = """
CASE
    WHEN UPPER(peak_tier) IN ('MASTER', 'GRANDMASTER', 'CHALLENGER') THEN 0
    ELSE CASE UPPER(peak_rank)
        WHEN 'IV' THEN 1
        WHEN 'III' THEN 2
        WHEN 'II' THEN 3
        WHEN 'I' THEN 4
        ELSE 0
    END
END
"""


class PeakElo(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot

    @slash_command(
        name="lol_peak_elo",
        description="Classement des meilleurs Elo SoloQ historiques ou par saison",
        options=[
            SlashCommandOption(name="periode", description="Historique par défaut, ou saison en cours",
                               type=interactions.OptionType.STRING, required=False, choices=[
                                   interactions.SlashCommandChoice(name="Historique", value="global"),
                                   interactions.SlashCommandChoice(name="Par saison", value="saison"),
                               ]),
            SlashCommandOption(name="saison", description="Numéro de saison (implique le classement par saison)",
                               type=interactions.OptionType.INTEGER, min_value=1, required=False),
        ],
    )
    async def lol_peak_elo(self, ctx: SlashContext, periode: str = None, saison: int = None):
        await ctx.defer(ephemeral=False)
        if ctx.guild_id is None:
            return await ctx.send(":x: Cette commande doit être utilisée sur un serveur Discord.")
        if periode == "global" and saison is not None:
            return await ctx.send("Choisis une saison ou l’historique, sans combiner les deux.")

        by_season = periode == "saison" or saison is not None
        params = {"server_id": int(ctx.guild_id)}
        if by_season:
            saison = await resolve_season(saison)
            params["season"] = int(saison)
            source = "public.v_peak_elo_season"
            season_column = "season"
            condition = "AND season = :season"
        else:
            source = "public.v_peak_elo"
            season_column = "peak_season"
            condition = ""

        df = lire_bdd_perso(
            f"""
            SELECT riot_id, riot_tagline, peak_tier, peak_rank, peak_lp,
                   {season_column} AS season, peak_datetime
            FROM {source}
            WHERE server_id = :server_id AND peak_tier IS NOT NULL {condition}
            ORDER BY {TIER_ORDER_SQL} DESC, {DIVISION_ORDER_SQL} DESC, peak_lp DESC, riot_id ASC
            """,
            params=params, index_col=None,
        ).T
        await self._send_leaderboard(
            ctx=ctx, df=df,
            title=f"Peak Elo SoloQ - Saison {saison}" if by_season else "Peak Elo SoloQ - Historique",
            description=("Meilleur rang SoloQ atteint par chaque compte suivi "
                         + (f"durant la saison {saison}." if by_season else "sur l’ensemble des saisons.")),
            show_season=not by_season,
        )

    async def _send_leaderboard(
        self,
        ctx: SlashContext,
        df,
        title: str,
        description: str,
        show_season: bool,
    ) -> None:
        if df.empty:
            return await ctx.send(":x: Aucun peak Elo trouvé pour ce serveur avec ces critères.")

        embeds = []
        total_players = len(df)
        total_pages = (total_players + PLAYERS_PER_PAGE - 1) // PLAYERS_PER_PAGE
        podium = {1: ":first_place:", 2: ":second_place:", 3: ":third_place:"}

        for page_index, start in enumerate(range(0, total_players, PLAYERS_PER_PAGE)):
            page = df.iloc[start:start + PLAYERS_PER_PAGE]
            lines = []

            for offset, (_, row) in enumerate(page.iterrows()):
                position = start + offset + 1
                position_display = podium.get(position, f"`{position}.`")

                tier = str(row["peak_tier"]).upper()
                rank = "" if row["peak_rank"] is None else str(row["peak_rank"]).upper()
                lp = int(row["peak_lp"])
                emote = emote_rank_discord.get(tier, "")

                riot_id = str(row["riot_id"])
                tagline = row["riot_tagline"]
                riot_name = riot_id if tagline is None else f"{riot_id}#{tagline}"

                if tier in HIGH_ELO_TIERS:
                    elo = f"{tier} - {lp} LP"
                else:
                    elo = f"{tier} {rank} - {lp} LP"

                season_suffix = ""
                if show_season and row["season"] is not None:
                    season_suffix = f" | S{int(row['season'])}"

                lines.append(
                    f"{position_display} **{riot_name}**\n"
                    f"   {emote} **{elo}**{season_suffix}"
                )

            embed = interactions.Embed(
                title=title,
                description=description,
                color=interactions.Color.random(),
            )
            embed.add_field(
                name=f"Classement ({total_players} comptes)",
                value="\n".join(lines),
                inline=False,
            )
            embed.set_footer(text=f"Page {page_index + 1}/{total_pages}")
            embeds.append(embed)

        if len(embeds) == 1:
            await ctx.send(embeds=embeds[0])
            return

        paginator = Paginator.create_from_embeds(self.bot, *embeds)
        paginator.show_select_menu = True
        await paginator.send(ctx)
