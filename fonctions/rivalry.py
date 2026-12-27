"""Comparaison des parties classées communes et des journées Fantasy validées."""
from collections import defaultdict
from datetime import timedelta
from io import BytesIO

from PIL import Image, ImageDraw

from fonctions.community import signed
from fonctions.fantasy.cards import font, INK, PANEL, WHITE, MUTED, MINT, VIOLET
from fonctions.fantasy.standings import closed_duels
from fonctions.lol_lp import rank_change


def encounters(a, b):
    # Le résultat est relatif au compte suivi. En Solo/Duo, deux vainqueurs
    # (ou deux perdants) du même match sont forcément dans la même équipe.
    other = {g.match_id: g for g in b.games}
    together, against = [], []
    for g in a.games:
        if g.match_id in other:
            side = together if g.victoire == other[g.match_id].victoire else against
            side.append(g)
    return together, against


def record(games):
    if not games:
        return "Aucune partie commune"
    wins = sum(g.victoire for g in games)
    return f"{wins} V · {len(games) - wins} D · {100*wins/len(games):.0f} %"


def roles(p):
    groups = defaultdict(list)
    for game in p.games:
        groups[game.role or "Autre"].append(game)
    lines = []
    for role, games in sorted(groups.items(), key=lambda pair: -len(pair[1]))[:6]:
        ratio = sum(g.kills + g.assists for g in games) / max(1, sum(g.deaths for g in games))
        lines.append(f"{role} · {record(games)} · {ratio:.2f} KDA")
    return "\n".join(lines) or "Aucune partie classée."


def compare_tft(a, b):
    other = {g.match_id: g.top for g in b.tft}
    pairs = [(g.top, other[g.match_id]) for g in a.tft if g.match_id in other]
    if not pairs:
        return "Aucun lobby classé en commun."
    left = sum(x < y for x, y in pairs)
    right = sum(x > y for x, y in pairs)
    return (f"{len(pairs)} lobbys · {a.name} devant {left} fois · {b.name} devant {right} fois"
            f" · {len(pairs) - left - right} égalités")


def compare_fantasy(info):
    a, b = info.players
    if a.owner == b.owner:
        return "Les deux comptes appartiennent au même manager."
    lines = []
    for board in info.boards:
        if not {a.owner, b.owner} <= set(board.users.values()):
            continue
        scores = [dict(pair) for pair in closed_duels(board) if {a.owner, b.owner} == set(dict(pair))]
        wins = sum(s[a.owner] > s[b.owner] for s in scores)
        losses = sum(s[a.owner] < s[b.owner] for s in scores)
        lines.append(f"{board.name} · {wins} V / {len(scores)-wins-losses} N / {losses} D")
    return "\n".join(lines)[:1000] or "Aucune ligue commune visible."


def comparison(info):
    import interactions as it

    a, b = info.players
    together, against = encounters(a, b)
    embed = it.Embed(title=f"{a.name}   vs   {b.name}", color=0xAE94FF,
                     description=f"Solo/Duo S{info.season} · résultats du point de vue de **{a.name}**")
    embed.add_field(name="Même équipe", value=record(together), inline=True)
    embed.add_field(name="Face-à-face", value=record(against), inline=True)
    for p in (a, b):
        tft = ""
        if p.positions:
            tft = f" · TFT {sum(p.positions)/len(p.positions):.2f} de moyenne sur {len(p.tft)} parties"
        embed.add_field(name=f"{p.name}  ·  {p.lol_rank}  ·  {signed(info.change(p, 7))} sur 7 j",
                        value=f"{p.mvps} MVP · {p.records} records{tft}\n{roles(p)}", inline=False)
    embed.add_field(name=f"TFT · set {info.set_number}", value=compare_tft(a, b), inline=False)
    embed.add_field(name="Fantasy · duels validés du split", value=compare_fantasy(info), inline=False)
    return embed


def series(info, player):
    start = info.end - timedelta(days=30)
    valid = [g for g in player.games if g.ranking in info.ranks and g.lp is not None]
    baseline = [g for g in valid if g.played < start]
    recent = [g for g in valid if g.played >= start]
    if not recent:
        return []
    ref = baseline[-1] if baseline else recent[0]
    points = [(max(start, ref.played), 0)]
    points.extend((g.played, rank_change(ref.ranking, ref.lp, g.ranking, g.lp, info.ranks).lp)
                  for g in recent if g is not ref)
    return points


def graph(info):
    lines = [series(info, p) for p in info.players]
    if not all(len(line) >= 2 for line in lines):
        return None
    image = Image.new("RGB", (1100, 480), INK)
    pen = ImageDraw.Draw(image)
    pen.text((40, 28), "RIVALITÉ   /   ÉVOLUTION DES LP", WHITE, font(28))
    pen.text((1060, 34), "30 DERNIERS JOURS", MUTED, font(18), anchor="ra")
    pen.rounded_rectangle((36, 124, 1064, 431), radius=22, fill=PANEL)
    values = [lp for line in lines for _, lp in line]
    scale = max(20, ((max(map(abs, values)) + 19) // 20) * 20)

    def xy(when, lp):
        return (round(138 + 890 * (1 - (info.end - when) / timedelta(days=30))),
                round(275 - 116 * lp / scale))

    for tick in (-scale, -scale // 2, 0, scale // 2, scale):
        y = xy(info.end, tick)[1]
        pen.line((138, y, 1028, y), fill=MUTED if not tick else "#34456C", width=1)
        pen.text((116, y), f"{tick:+d}" if tick else "0", MUTED, font(17), anchor="rm")
    for day in (30, 20, 10, 0):
        x, _ = xy(info.end - timedelta(days=day), 0)
        pen.text((x, 411), f"J−{day}" if day else "J", MUTED, font(16), anchor="mm")
    for i, (line, color, p) in enumerate(zip(lines, (MINT, VIOLET), info.players)):
        pen.text((42 + i*516, 83), f"{p.name}   {line[-1][1]:+d} LP", color, font(21))
        points = [xy(*line[0])]
        for when, lp in line[1:]:
            x, y = xy(when, lp)
            points.extend([(x, points[-1][1]), (x, y)])
        points.append(xy(info.end, line[-1][1]))
        pen.line(points, fill=color, width=4)
        x, y = points[-1]
        pen.ellipse((x-6, y-6, x+6, y+6), fill=color)
    pen.text((41, 444), "Base 0 au dernier rang connu avant la période ou au premier relevé disponible.",
             MUTED, font(17, False))
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
