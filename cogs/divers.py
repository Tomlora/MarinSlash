import asyncio
import io
import re
from datetime import timedelta

import interactions
from interactions import SlashCommandOption, Extension, SlashContext, slash_command
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageSequence

from fonctions.gestion_bdd import lire_bdd_perso, requete_perso_bdd
from fonctions.permissions import isOwner_slash


SOLOKILL_PLAYERS = {"Dawn": "111147548760133632", "Djingo": "267403725029507073"}


def solokill_image(joueur, total, daily):
    for font_name in ("DejaVuSans.ttf", "arial.ttf", "AppleSDGothicNeo.ttc"):
        try:
            font = ImageFont.truetype(font_name, 40)
            break
        except OSError:
            continue
    else:
        font = ImageFont.load_default()

    output = io.BytesIO()
    if joueur == "Dawn":
        with Image.open("img/meme_oie.png") as original:
            image = original.convert("RGBA")
        texts = [("Combien de solokills ?", (50, 50)), (f"{total} (+{daily})", (320, 430))]
        shadow = Image.new("RGBA", image.size)
        draw = ImageDraw.Draw(shadow)
        for offset in (4, 5, 6):
            for text, (x, y) in texts:
                draw.text((x + offset, y + offset), text, font=font, fill=(0, 0, 0, 200))
        image = Image.alpha_composite(image, shadow.filter(ImageFilter.GaussianBlur(radius=6)))
        draw = ImageDraw.Draw(image)
        for text, position in texts:
            draw.text(position, text, font=font, fill="white")
        image.save(output, format="PNG")
        filename = "stats_dawn.png"
    else:
        with Image.open("img/djingo.gif") as gif:
            frames = []
            x, y = gif.width - 200, gif.height - 80
            count = gif.n_frames
            for i, frame in enumerate(ImageSequence.Iterator(gif)):
                image = frame.convert("RGBA")
                position = (x + (50 - x) * i / count, y + (50 - y) * i / count)
                ImageDraw.Draw(image).text(position, str(total), font=font, fill="white")
                frames.append(image)
            frames[0].save(output, format="GIF", save_all=True, append_images=frames[1:],
                           duration=gif.info.get("duration", 100), loop=0, disposal=2)
        filename = "stats_djingo.gif"
    output.seek(0)
    return interactions.File(output, file_name=filename)


class Divers(Extension):
    def __init__(self, bot):
        self.bot: interactions.Client = bot

    @slash_command(name="ping", description="Latence du bot")
    async def ping(self, ctx: SlashContext):
        await ctx.send(
            f"pong \n Latence : `{round(float(self.bot.latency), 3)}` ms")

    @slash_command(name='spank',
                                    description='spank un membre',
                                    options=[
                                        SlashCommandOption(
                                            name='member',
                                            description='membre discord',
                                            type=interactions.OptionType.USER,
                                            required=True),
                                        SlashCommandOption(
                                            name='reason',
                                            description='motif du spank',
                                            type=interactions.OptionType.STRING,
                                            required=False
                                        )])
    async def spank_slash(self,
                          ctx: SlashContext,
                          member: interactions.User,
                          reason="Aucune raison n'a été renseignée"):
        
        duree_timeout = timedelta(minutes=1)
        if isOwner_slash(ctx):

            guild_member : interactions.Member = await ctx.guild.fetch_member(member.id)
            
            await guild_member.timeout(communication_disabled_until=duree_timeout) 
            
            
            if reason == "Aucune raison n'a été renseignée":
                description = f"{member.mention} a été spank par {ctx.author.nickname}"
            else:
                description = f"{member.mention} a été spank par {ctx.author.nickname} pour {reason}"
        else:
            author_id = ctx.author.id
            
            guild_member : interactions.Member = await ctx.guild.fetch_member(author_id)
            
            await guild_member.timeout(communication_disabled_until=duree_timeout)
            
            
            description = f"Bien essayé. {ctx.author.nickname} s'est prank lui-même"

        embed = interactions.Embed(description=description, color=interactions.Color.random())
        await ctx.send(embeds=embed)

    @slash_command(name='steal',
                   description='steal_emote',
                   options=[SlashCommandOption(name='id_message',
                                               description='Url du message dans le même salon',
                                               type=interactions.OptionType.STRING,
                                               required=True)])
    
    async def steal_emote(self,
                          ctx : SlashContext,
                          id_message : str):
        
    
        message = await ctx.channel.fetch_message(id_message)

        # Regex pour détecter les emojis personnalisés
        emoji_pattern = re.compile(r"<(a?):(\w+):(\d+)>")
        matches = emoji_pattern.findall(message.content)

        if not matches:
            await ctx.send("Aucun emoji personnalisé trouvé dans ce message.")
            return
        
        emoji_links = []
        for animated, name, emoji_id in matches:
            file_format = "gif" if animated else "png"
            url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{file_format}"
            emoji_links.append(f"{name}: {url}")

        await ctx.send("\n".join(emoji_links))
        
            
    @slash_command(name="ban_list",
                                    description="Gère la ban list",
                                    default_member_permissions=interactions.Permissions.MANAGE_GUILD,
                                    options=[
                                        SlashCommandOption(
                                            name="utilisateur",
                                            description="membre discord",
                                            type=interactions.OptionType.USER,
                                            required=True),
                                        SlashCommandOption(name='action',
                                               description='true = banned',
                                               type=interactions.OptionType.BOOLEAN,
                                               required=True),
                                    ])
    async def modifier_banlist(self,
                        ctx: SlashContext,
                        utilisateur : interactions.User,
                        action:bool):
        


        discord_id = int(utilisateur.id)
        row_affected = requete_perso_bdd('UPDATE tracker SET banned = :action where discord = :discord_id',
                                             dict_params={'action' : action, 'discord_id' : str(discord_id)},
                                             get_row_affected=True) 
            
        if row_affected > 0:
            await ctx.send(f'Modification effectuée pour {utilisateur.mention}')
            if action:
                await utilisateur.send('Tu as été banni des fonctionnalités de Marin.')
            else:
                await utilisateur.send('Tu as été débanni des fonctionnalités de Marin.')
        else:
            await ctx.send('Pas de compte associé')


    @slash_command(
        name="solokill",
        description="Affiche le visuel personnalisé des solokills en ranked",
        options=[SlashCommandOption(
            name="joueur", description="Joueur du visuel", type=interactions.OptionType.STRING,
            required=True, choices=[interactions.SlashCommandChoice(name=name, value=name)
                                    for name in SOLOKILL_PLAYERS],
        )],
    )
    async def solokill(self, ctx: SlashContext, joueur: str):
        await ctx.defer()
        # La journée de jeu commence à 6 h, dans le fuseau de la base.
        data = await asyncio.to_thread(
            lire_bdd_perso,
            """WITH periode AS (
                   SELECT date_trunc('day', NOW() - INTERVAL '6 hours') + INTERVAL '6 hours' AS debut
               )
               SELECT COALESCE(SUM(solokills), 0) AS total,
                      COALESCE(SUM(solokills) FILTER (
                          WHERE matchs.datetime >= debut AND matchs.datetime < debut + INTERVAL '1 day'
                      ), 0) AS daily
               FROM matchs JOIN tracker ON tracker.id_compte = matchs.joueur
               CROSS JOIN periode
               WHERE mode = 'RANKED' AND discord = :discord""",
            index_col=None, params={"discord": SOLOKILL_PLAYERS[joueur]},
        )
        row = data.T.iloc[0]
        file = await asyncio.to_thread(solokill_image, joueur, int(row["total"]), int(row["daily"]))
        await ctx.send(files=file)


def setup(bot):
    Divers(bot)
