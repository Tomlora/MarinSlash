import asyncio

import interactions
from interactions import SlashCommandOption, Extension, SlashContext, slash_command

from fonctions.autocomplete import autocomplete_riotid
from fonctions.gestion_bdd import lire_bdd_perso
from fonctions.lol_accounts import guild_account, set_active_objective


OBJECTIFS = {1: "cs/min", 2: "% KP", 3: "KDA", 4: "morts max"}


async def parametrer_objectif(ctx, riot_id, riot_tag, objectif_id, valeur, supprimer):
    await ctx.defer()
    if valeur is None and not supprimer:
        return await ctx.send("Merci de préciser une valeur ou de cocher l’option supprimer.", ephemeral=True)

    try:
        await asyncio.to_thread(set_active_objective, ctx.guild_id, ctx.author.id, riot_id, riot_tag,
                                objectif_id, None if supprimer else valeur)
    except ValueError as error:
        return await ctx.send(str(error), ephemeral=True)

    if supprimer:
        return await ctx.send("✅ Ton objectif a été supprimé.")
    unite = OBJECTIFS[objectif_id]
    await ctx.send(f"🎯 Ton objectif de **{valeur} {unite}** est enregistré pour toutes tes parties !")


class LoLObjectifs(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot



    @slash_command(name='lol_objectifs', description='Gère tes objectifs League of Legends')
    async def lol_objectifs(self, ctx: SlashContext):
        pass

    @lol_objectifs.subcommand(
        "definir",
        sub_cmd_description="Fixe ou supprime un objectif de partie",
        options=[
            SlashCommandOption(name="riot_id", description="Nom Riot", type=interactions.OptionType.STRING,
                               required=True, autocomplete=True),
            SlashCommandOption(name="statistique", description="Objectif à modifier",
                               type=interactions.OptionType.INTEGER, required=True, choices=[
                                   interactions.SlashCommandChoice(name=label, value=key)
                                   for key, label in OBJECTIFS.items()
                               ]),
            SlashCommandOption(name="riot_tag", description="Tag Riot", type=interactions.OptionType.STRING, required=False),
            SlashCommandOption(name="valeur", description="Valeur cible (ex. 60 pour 60 % KP)",
                               type=interactions.OptionType.NUMBER, required=False),
            SlashCommandOption(name="supprimer", description="Supprimer cet objectif",
                               type=interactions.OptionType.BOOLEAN, required=False),
        ],
    )
    async def objectif_definir(self, ctx: SlashContext, riot_id: str, statistique: int,
                               riot_tag: str = None, valeur: float = None, supprimer: bool = False):
        await parametrer_objectif(ctx, riot_id, riot_tag, statistique, valeur, supprimer)

    @lol_objectifs.subcommand("recap_jour",
        sub_cmd_description="Affiche ton récap des objectifs atteints aujourd'hui",
        options=[
            SlashCommandOption(name='riot_id', description="nom ingame", type=interactions.OptionType.STRING, required=True, autocomplete=True),
            SlashCommandOption(name='riot_tag', description="tag", type=interactions.OptionType.STRING, required=False),
        ]
    )
    async def recap_objectifs_jour(self, ctx: SlashContext, riot_id: str, riot_tag: str = None):
        

        await ctx.defer()

        try:
            account = await asyncio.to_thread(guild_account, ctx.guild_id, riot_id, riot_tag)
        except ValueError as error:
            return await ctx.send(str(error), ephemeral=True)

        df = (await asyncio.to_thread(lire_bdd_perso, """
            SELECT suiv.*, types.nom, types.description
            FROM objectifs_lol_suivi suiv
            JOIN objectifs_lol_types types ON suiv.objectif_id = types.id
            WHERE suiv.id_compte = :account AND date_partie::date = CURRENT_DATE
        """, index_col=None, params={"account": account["id_compte"]})).transpose()

        if df.empty:
            return await ctx.send("Aucun objectif enregistré pour aujourd'hui.")

        # 🔹 Regrouper et analyser
        recap = "🎯 **Objectifs atteints aujourd'hui :**\n"
        for objectif_id in df['objectif_id'].unique():
            df_o = df[df['objectif_id'] == objectif_id]
            nom = df_o['nom'].iloc[0]
            description = df_o['description'].iloc[0]
            valeur_attendue = df_o['valeur_attendue'].iloc[0]

            atteints = int(df_o['atteint'].sum())
            total = len(df_o)
            moyenne = round(df_o['valeur_obtenue'].mean(), 2)
            pourcentage = round(atteints / total * 100)

            if nom == "cs/min":
                unite = "cs/min"
            elif nom == "kp":
                unite = "%"
            elif nom == "kda":
                unite = "KDA"
            elif nom == "deaths":
                unite = "morts"
            else:
                unite = ""

            recap += f"- {description} (**{valeur_attendue} {unite}**) : {atteints}/{total} atteints ({pourcentage}%) | Moyenne : {moyenne} {unite}\n"

        await ctx.send(recap)



    @objectif_definir.autocomplete("riot_id")
    @recap_objectifs_jour.autocomplete("riot_id")
    async def autocomplete_trackerconfig(self, ctx: interactions.AutocompleteContext):
        liste_choix = await autocomplete_riotid(int(ctx.guild.id), ctx.input_text)
        await ctx.send(choices=liste_choix)

def setup(bot):
    LoLObjectifs(bot)