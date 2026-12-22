"""Adaptation locale des couleurs de /theme au récapitulatif 2027."""

import logging
from dataclasses import dataclass, field

from .image_modern_common import Color, PALETTE, _grade_color, _kda_color, mix

logger = logging.getLogger(__name__)


def _rgb(value) -> Color:
    rgb = tuple(int(c) for c in value)
    if len(rgb) != 3 or not all(0 <= c <= 255 for c in rgb):
        raise ValueError("Couleur RGB invalide")
    return rgb


@dataclass(frozen=True)
class RecapTheme:
    background: Color = PALETTE.background_bottom
    panel: Color = PALETTE.panel[:3]
    text: Color = PALETTE.text
    player: Color = (17, 72, 119)
    ranks: dict[int, Color] = field(default_factory=dict)
    win_colors: tuple[Color, ...] = ()
    kda_colors: tuple[Color, ...] = ()
    ally: Color = PALETTE.ally
    enemy: Color = PALETTE.enemy
    ally_title: Color = PALETTE.ally
    enemy_title: Color = PALETTE.enemy

    @property
    def custom(self):
        return bool(self.kda_colors)

    @property
    def muted(self):
        return mix(self.panel, self.text, .72) if self.custom else PALETTE.muted

    @property
    def border(self):
        return mix(self.panel, self.text, .23) if self.custom else (36, 70, 102)

    @property
    def positive(self):
        return self.ranks.get(1, PALETTE.positive)

    @property
    def negative(self):
        return self.ranks.get(10, PALETTE.negative)

    def team_banner(self, ally: bool) -> tuple[Color, Color]:
        """Fond et texte du bandeau, indépendants des couleurs des statistiques."""
        accent = self.ally if ally else self.enemy
        title = self.ally_title if ally else self.enemy_title
        modern_accent = PALETTE.ally if ally else PALETTE.enemy
        # Modern Bleu utilise les accents vifs pour les stats et le fond nuit
        # comme texte des bandeaux. Ne pas remplacer un texte personnalisé.
        if not self.custom or (
            accent == modern_accent and title == self.background == PALETTE.background_top
        ):
            return ((19, 58, 99) if ally else (86, 27, 43)), modern_accent
        return accent, title

    def grade(self, rank):
        return self.ranks.get(rank, _grade_color(rank))

    def winrate(self, rate, games):
        if not self.custom:
            return self.ally
        high, medium, low = self.win_colors
        if rate >= 60:
            return high
        if rate >= 50:
            return medium
        return low if rate <= 30 and games >= 10 else self.text

    def kda(self, ratio):
        if not self.custom:
            return _kda_color(ratio)
        for threshold, color in zip((5, 4, 3), self.kda_colors):
            if ratio >= threshold:
                return color
        return self.kda_colors[-1] if ratio < 1 else self.text


async def load_theme(match) -> RecapTheme:
    """Le tuple provient de ImageGenerationMixin.get_theme, sans modifier la palette partagée."""
    if not hasattr(match, "get_theme"):
        return RecapTheme()
    try:
        (base, panel, text, player, ranks, win60, win50, win30, kda5, kda4, kda3,
         kda1, ally, enemy, ally_title, enemy_title) = await match.get_theme()
        return RecapTheme(
            background=_rgb(base), panel=_rgb(panel), text=_rgb(text), player=_rgb(player),
            ranks={int(i): _rgb(rgb) for i, rgb in ranks.items()},
            win_colors=tuple(map(_rgb, (win60, win50, win30))),
            kda_colors=tuple(map(_rgb, (kda5, kda4, kda3, kda1))),
            ally=_rgb(ally), enemy=_rgb(enemy),
            ally_title=_rgb(ally_title), enemy_title=_rgb(enemy_title),
        )
    except Exception:
        logger.warning("Thème indisponible, utilisation de la palette modern2027 par défaut", exc_info=True)
        return RecapTheme()
