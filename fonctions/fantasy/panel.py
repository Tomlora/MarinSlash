"""Navigation privée. Les composants ne détiennent aucun droit de mutation."""

from __future__ import annotations

import interactions as ui

from . import insights, market, trades
from .calendar import get_calendar
from .display import calendar_text, standings_text, lineup_text
from .lineups import get_lineup
from .service import FantasyServiceError
from .standings import standings


PAGES = {
    "accueil": "Mon équipe",
    "direct": "Journée en direct",
    "assistant": "Composition suggérée",
    "forme": "Classement de forme",
    "draft": "Note de la draft",
    "rivalites": "Rivalités entre managers",
    "palmares": "Palmarès de la ligue",
    "marche": "Marché des agents libres",
    "calendrier": "Calendrier",
    "classement": "Points Fantasy",
    "duels": "Confrontations",
    "simulation": "Mon banc et simulation",
    "equipe": "Équipe type",
    "records": "Records et draft",
    "manches": "Détail des manches",
    "archives": "Champions et archives",
    "pronostics": "Pronostics du prochain tour",
    "notifications": "Mes notifications",
    "mercato": "Mouvements d’effectif",
    "managers": "Historique des managers",
    "corrections": "Journal des corrections",
}


def render(*, view="accueil", page=1, role="", code="", selected="", release="", **keys):
    def cid(action, extra=""):
        return f"fy:{keys['discord_user_id']}:{keys['league_id']}:{action}:{page}:{role}:{code}:{extra}"

    def menu(action, options, placeholder, extra=""):
        return ui.ActionRow(
            ui.StringSelectMenu(
                *[ui.StringSelectOption(label=label[:100], value=value) for value, label in options],
                custom_id=cid(action, extra),
                placeholder=placeholder,
            )
        )

    def button(action, label, extra="", disabled=False, style=ui.ButtonStyle.SECONDARY):
        return ui.Button(style=style, label=label, custom_id=cid(action, extra), disabled=disabled)

    components = [menu("view", PAGES.items(), "Changer de vue")]
    if view == "accueil":
        body, opponent = insights.dashboard(**keys)
        controls = [button("market", "Recruter", style=ui.ButtonStyle.PRIMARY)]
        if opponent:
            controls.append(button("opponent", "Voir mon adversaire", str(opponent)))
        controls.append(button("refresh", "Actualiser"))
        components.append(ui.ActionRow(*controls))
    elif view == "opponent":
        target = int(selected)
        body = lineup_text(get_lineup(**keys, target=target), target)
        components.append(ui.ActionRow(button("refresh", "Retour à mon équipe")))
    elif view == "calendrier":
        body = calendar_text(get_calendar())
    elif view == "classement":
        body = standings_text(standings(**keys))
    elif view == "marche":
        pool = market.market(**keys, role=role, code=code)
        pages = max(1, (len(pool) + 9) // 10)
        page = min(pages, max(1, page))
        items = pool[(page - 1) * 10 : page * 10]
        lines = [
            f"**Marché · {role or 'Tous les postes'} · {code or 'Tous les championnats'}**",
            f"{len(pool)} choix disponibles · page {page}/{pages}",
        ]
        choices = []
        for r in items:
            label = f"{r.name} · {r.role} · {r.code}" + (" · remplaçant" if r.substitute else "")
            lines.append(label + (f" · {r.team}" if r.team else ""))
            choices.append((r.token, label))
        components.append(
            ui.ActionRow(
                button("prev", "Précédent", disabled=page == 1),
                button("next", "Suivant", disabled=page == pages),
                button("market", "Tous les filtres à zéro"),
            )
        )
        if choices:
            components.append(menu("select", choices, "Choisir une recrue"))
        if selected:
            item = next((r for r in pool if r.token == selected), None)
            if not item:
                raise FantasyServiceError("Cette recrue n’est plus disponible. Actualise le marché.")
            mine = trades.asset_choices(**keys, owner=keys["discord_user_id"], search="")
            available = [(m["value"], m["name"]) for m in mine if m["value"][:2] == selected[:2]]
            lines.append(f"\nRecrue · **{item.name}**")
            if release:
                if release not in dict(available):
                    raise FantasyServiceError("Effectif modifié. Recommence le recrutement.")
                lines.append(
                    f"Tu libères **{dict(available)[release]}**. Ce choix devient disponible pour tous."
                )
                components.append(
                    ui.ActionRow(
                        button(
                            "claim",
                            "Confirmer le recrutement",
                            selected + "," + release,
                            style=ui.ButtonStyle.SUCCESS,
                        ),
                        button("back", "Annuler"),
                    )
                )
            else:
                components.append(menu("release", available, "Qui souhaites-tu libérer ?", selected))
        body = "\n".join(lines)
    elif view in PAGES:
        body = insights.report(**keys, view=view, page=page)
        if view == "direct":
            components.append(ui.ActionRow(button("direct", "Actualiser les scores")))
    else:
        raise FantasyServiceError("Vue inconnue.")
    return body[:1990], components
