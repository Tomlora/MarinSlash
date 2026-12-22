"""Variation de LP SoloQ commune aux images, au suivi live et au bilan 24 h."""
from dataclasses import dataclass


def unranked(rank):
    return rank.strip().upper() in {
        "", "0", "NON-CLASSE", "NON-CLASSE 0", "EN PLACEMENT", "UNRANKED", "NONE",
    }


@dataclass(frozen=True)
class RankChange:
    lp: int
    divisions: int = 0
    placement: bool = False

    @property
    def signed_lp(self):
        return f"{self.lp:+d}" if self.lp else "0"

    def daily_label(self):
        if self.placement:
            return f"Placement / {self.signed_lp}", "➡️"
        if self.divisions:
            action = "Promotion" if self.divisions > 0 else "Démote"
            return (f"{action} (x{abs(self.divisions)}) / {self.signed_lp}",
                    "⬆️" if self.divisions > 0 else "⬇️")
        return self.signed_lp, "⬆️" if self.lp > 0 else "⬇️" if self.lp < 0 else "➡️"


def rank_change(old_rank, old_lp, new_rank, new_lp, rank_ids):
    """Un premier classement n'est pas une promotion depuis une division fictive."""
    if unranked(new_rank):
        return RankChange(0)
    if unranked(old_rank):
        return RankChange(int(new_lp), placement=True)

    delta = int(new_lp) - int(old_lp)
    old_id = rank_ids.get(old_rank.upper())
    new_id = rank_ids.get(new_rank.upper())
    if old_id is None or new_id is None:
        return RankChange(delta)

    # Master, Grandmaster et Challenger partagent la même échelle de LP.
    master = rank_ids.get("MASTER I")
    if master is not None:
        old_id, new_id = min(old_id, master), min(new_id, master)
    divisions = new_id - old_id
    return RankChange(delta + 100 * divisions, divisions)
