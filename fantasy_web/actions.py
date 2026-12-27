"""Adaptation des formulaires aux services partagés avec les commandes Discord."""
from datetime import datetime
from secrets import token_urlsafe
from urllib.parse import urlencode

from fonctions.fantasy import advisor, lineups, management, market, planning, service, standings, trades
from fonctions.fantasy.service import FantasyServiceError


def number(data, key, default=None, *, low=1, high=2**63 - 1):
    raw = data.get(key)
    if not raw and default is not None:
        return default
    if not raw or len(raw) > 19 or not raw.isdecimal() or not low <= int(raw) <= high:
        raise FantasyServiceError("Valeur numérique invalide. Vérifie le formulaire.")
    return int(raw)


def field(data, key, limit=100):
    value = data.get(key, "").strip()
    if not value or len(value) > limit or "\x00" in value:
        raise FantasyServiceError("Champ manquant ou trop long.")
    return value


def enter(guild_id, user, form):
    if form.get("action") == "creer":
        code = token_urlsafe(12) if form.get("private") else None
        league = service.create_league(
            guild_id=guild_id, owner_discord_id=user, name=field(form, "name", 80),
            season_name=form.get("season") or "Saison 2027", scoring_mode=form.get("mode", "classic_sum"),
            max_managers=number(form, "count", 8, low=2, high=8), invite=code,
        )
        msg = f"Ligue nº {league.league_id} créée."
        if code:
            msg += f" Conserve ton code privé · {code}"
    elif form.get("action") == "rejoindre":
        league = service.join_league(guild_id=guild_id, discord_user_id=user,
                                     league_id=number(form, "league_id"), code=form.get("code"))
        msg = "Inscription validée."
    else:
        raise FantasyServiceError("Action inconnue.")
    return f"/ligues/{league.league_id}/draft", msg


def draft(keys, form):
    action = form.get("action")
    if action == "choisir":
        pick = service.pick_asset(
            **keys, platform="web", asset_type=field(form, "kind"), asset_name=field(form, "name"),
            expected_draft_id=number(form, "draft_id"), expected_pick=number(form, "pick"),
        )
        if pick.draft_completed:
            return "equipe", "La draft est terminée. Ton effectif est prêt."
        return "draft", f"{pick.pick.asset_name} rejoint ton équipe."
    if action in ("ajouter", "retirer", "vider"):
        kind = form.get("kind", "player")
        if kind not in {"player", "team"}:
            raise FantasyServiceError("Type de favori inconnu.")
        planning.preference(**keys, action=action, kind=kind,
                            name=field(form, "name") if action != "vider" else None)
        return "draft", "Favoris mis à jour."
    if action == "deprogrammer":
        return "draft", planning.schedule(**keys, date="annuler")
    if action in ("lancer", "programmer"):
        seconds = number(form, "seconds", 120, low=30, high=1800)
        platform = field(form, "platform")
        if action == "programmer":
            try:
                date = datetime.strptime(field(form, "date"), "%Y-%m-%dT%H:%M")
            except ValueError:
                raise FantasyServiceError("Indique la date et l’heure de Paris.")
            return "draft", planning.schedule(**keys, date=date.strftime("%d/%m/%Y %H:%M"),
                                              seconds=seconds, platform=platform)
        service.start_draft(guild_id=keys["guild_id"], league_id=keys["league_id"],
                            requester_discord_id=keys["discord_user_id"], seconds=seconds, platform=platform)
        return "draft", "Draft lancée."
    if action in ("pause", "reprendre", "annuler"):
        return "draft", management.manage(**keys, action=action)
    raise FantasyServiceError("Action de draft inconnue.")


def play(keys, form):
    action = form.get("action")
    if action == "remplacer":
        lineups.get_lineup(**keys, promote=field(form, "player"))
        return "equipe", "Remplacement enregistré."
    if action in ("plan", "effacer"):
        msg = planning.plan(**keys, name=field(form, "player") if action == "plan" else None,
                            clear=action == "effacer")
        return "equipe", msg
    if action == "recruter":
        return "equipe", market.claim(**keys, release=field(form, "release"), recruit=field(form, "recruit"))
    if action in ("simuler", "proposer"):
        offer = dict(recipient=number(form, "recipient"), offered=field(form, "offered"),
                     requested=field(form, "requested"))
        if action == "simuler":
            return "echanges?" + urlencode(offer), advisor.simulate(**keys, **offer)
        result = trades.propose(**keys, **offer)
        return "echanges", f"Offre nº {result.id} enregistrée. Marin va tenter de prévenir le destinataire sur Discord."
    outcomes = {"accepted": "acceptée", "declined": "refusée", "cancelled": "retirée"}
    if action in outcomes:
        trades.resolve(**keys, trade_id=number(form, "trade_id"), action=action)
        return "echanges", f"Offre {outcomes[action]}."
    raise FantasyServiceError("Action inconnue.")


def manage(keys, form):
    action = form.get("action")
    if action in ("transferer", "exclure", "reintegrer", "remplacer_manager"):
        target = number(form, "target")
        if action == "remplacer_manager":
            return management.manage(**keys, action="remplacer", target=target,
                                     replacement=number(form, "replacement"))
        return management.manage(**keys, action=action, target=target)
    if action in ("prive", "public", "quitter", "supprimer"):
        return management.manage(**keys, action=action)
    if action == "salon":
        return management.manage(**keys, action=action, channel=number(form, "channel", 0, low=0) or None)
    if action == "split":
        return management.manage(**keys, action=action, name=field(form, "name", 80))
    if action in ("valider", "rouvrir", "terminer"):
        return standings.finalize(**keys, action=action,
                                  number=number(form, "number", high=999) if action != "terminer" else None)
    if action == "corriger":
        return standings.correct(**keys, game=number(form, "game"), asset=field(form, "asset"),
                                 field=field(form, "field"), value=number(form, "value", low=0, high=100000),
                                 reason=field(form, "reason", 250))
    raise FantasyServiceError("Action de gestion inconnue.")


def submit(keys, view, form):
    action = form.get("action")
    if action in ("annuler", "supprimer", "terminer", "quitter", "transferer", "exclure",
                  "remplacer_manager", "public", "prive", "recruter") and not form.get("confirm"):
        raise FantasyServiceError("Confirme cette opération pour continuer.")
    if view == "draft":
        return draft(keys, form)
    if view == "gestion":
        msg = manage(keys, form)
        return ("" if action in ("supprimer", "quitter") else "gestion"), msg
    if view in ("equipe", "echanges", "marche"):
        return play(keys, form)
    raise FantasyServiceError("Action inconnue.")
