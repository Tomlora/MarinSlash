"""Textes Discord privés, horaires localisés par le client."""
from __future__ import annotations

from zoneinfo import ZoneInfo

from .locks import PARIS_TIMEZONE
from .models import RosterSlot, STARTER_SLOTS


def stamp(at, style="f"):
    return f"<t:{int(at.timestamp())}:{style}>"


def deadline_text(calendar):
    if calendar.locked:
        return (f"🔒 Composition figée depuis {stamp(calendar.deadline)}. "
                f"Nouvelle semaine {stamp(calendar.end, 'R')}.")
    if calendar.now < calendar.start and not calendar.deadline:
        return "⏳ Aucun horaire publié pour cette semaine."
    if calendar.now < calendar.start:
        return f"🗓️ Prochaine semaine datée · ouverture {stamp(calendar.start)} · limite {stamp(calendar.deadline)}"
    if calendar.stale:
        return "⏳ Actualisation en attente. Remplacements suspendus par sécurité."
    if not calendar.deadline or not calendar.matches:
        return "⏳ Aucun horaire confirmé pour cette semaine."
    return (f"🔓 Limite commune {stamp(calendar.deadline)} · {stamp(calendar.deadline, 'R')}\n"
            "Les cinq titulaires, le banc et l’équipe seront figés ensemble.")


def calendar_text(cal, *, compact=False):
    lines = [f"**Fantasy 2027 · Semaine du {stamp(cal.start, 'd')}**", deadline_text(cal)]
    for code in ("LFL", "LEC", "LCS"):
        matches = [m for m in cal.matches if m.competition_code == code]
        title = f"**{code}**"
        if compact:
            title += f" · {cal.pool.get(code, 0)} équipes disponibles"
        if not matches:
            lines.append(f"{title} · pas de série datée")
            continue
        remaining = [m for m in matches if m.status != "completed"]
        formats = "/".join(f"BO{n}" for n in sorted({m.best_of for m in matches if m.best_of}))
        lines.append(f"\n{title} · {len(matches)} série(s) {formats} · {sum(m.games for m in matches)} manche(s) importée(s)")
        if not compact:
            days = {}
            for m in remaining:
                day = m.scheduled_at_utc.astimezone(ZoneInfo(PARIS_TIMEZONE)).date()
                days.setdefault(day, []).append(m)
            for day_matches in list(days.values())[:7]:
                m = day_matches[0]
                extra = f" +{len(day_matches)-1}" if len(day_matches) > 1 else ""
                lines.append(f"{stamp(m.scheduled_at_utc, 'f')} · {(m.team1_label or '?')[:14]} "
                             f"– {(m.team2_label or '?')[:14]}{extra}")
    if cal.next_lock:
        lines.append(f"\nProchaine échéance connue · {stamp(cal.next_lock)}")
    if cal.missing:
        lines.append("⚠️ Horaires non vérifiés · " + ", ".join(cal.missing))
    if cal.backup:
        lines.append("Secours LoL Esports · " + ", ".join(cal.backup))
    if cal.refreshed:
        lines.append(f"Vérification {stamp(cal.refreshed, 'R')} · horaires susceptibles d’avancer")
    if compact:
        if cal.pool_notice:
            lines.append(f"⚠️ {cal.pool_notice[:240]}")
        lines.append("\n`/fantasy ligues` · `/fantasy create` · `/fantasy join` · `/fantasy calendrier`")
    else:
        lines.append("Une ligne par jour de jeu · premier duel et nombre de séries suivantes.")
    return "\n".join(lines)


def lineup_text(lineup, target=None):
    cal = lineup.calendar
    title = f"Effectif de <@{target}>" if target else "Mon effectif"
    lines = [f"**{title} · Fantasy 2027**", deadline_text(cal)]
    if not lineup.eligible and cal.locked:
        lines.append("Draft terminé après la clôture. Tu joueras à partir de la prochaine semaine datée.")
    order = (*STARTER_SLOTS, RosterSlot.TEAM, RosterSlot.BENCH)
    for entry in sorted(lineup.entries, key=lambda e: order.index(e.slot)):
        asset = entry.player or entry.team
        name = entry.player.handle if entry.player else entry.team.name
        role = f"Banc · {entry.player.role.value}" if entry.slot == RosterSlot.BENCH else entry.slot.value
        if entry.slot in (RosterSlot.TOP, RosterSlot.TEAM):
            lines.append("")
        warning = " · hors effectif" if entry.player and entry.player.player_id in lineup.unavailable else ""
        lines.append(f"`{role}` **{name[:40]}** · {asset.competition.value}{warning}")
    if not target and lineup.eligible and not cal.locked and not cal.stale and cal.matches:
        lines.append("\n`/fantasy remplacer` · choisis le remplaçant, son poste est détecté.")
    return "\n".join(lines)


def standings_text(board, number=None):
    if not board.rounds:
        return "Aucune semaine comptabilisée depuis le draft. Consulte `/fantasy calendrier`."
    if number is not None and not 1 <= number <= len(board.rounds):
        return f"Choisis une journée de 1 à {len(board.rounds)}."
    number = number or len(board.rounds)
    week, duels = board.rounds[number - 1]
    mode = "Somme" if board.scoring == "classic_sum" else "Moyenne par poste"
    pending = any(not w.closed for w, _ in board.rounds)
    lines = [f"🏆 **{board.name} · Général** · {mode}" + (" · provisoire" if pending else "")]
    previous = None
    for index, (user, points) in enumerate(board.totals, 1):
        if points != previous:
            rank = index
        lines.append(f"`{rank}.` <@{user}> · **{points:.2f}** pts")
        previous = points
    lines += [f"\n**Journée {number} · {stamp(week.starts_at, 'd')}**",
              f"{week.games} manche(s) importée(s) · " + ("validée" if week.closed else "provisoire")]
    for pair in duels:
        lines.append("  vs  ".join(f"<@{u}> **{p:.2f}**" for u, p in pair)
                     + (" · exempt" if len(pair) == 1 else ""))
    details = board.breakdowns[number - 1]
    if details:
        lines.append("\n**Mes points · journée " + str(number) + "**")
        for slot in (*STARTER_SLOTS, RosterSlot.TEAM):
            if slot.value in details:
                count, score = details[slot.value]
                lines.append(f"`{slot.value}` {score:.2f} pts · {count} manche(s)")
            else:
                lines.append(f"`{slot.value}` — aucune manche enregistrée")
    return "\n".join(lines)
