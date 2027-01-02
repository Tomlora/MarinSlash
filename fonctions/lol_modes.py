"""Files Riot et règles communes aux commandes et aux récaps LoL."""

ARAM_MAYHEM = "ARAM MAYHEM"
ARAM_QUEUES = {450: "ARAM", 2400: ARAM_MAYHEM}

# Les variantes partagent les mécaniques de la carte, jamais les historiques.
ARAM_MODES = frozenset(ARAM_QUEUES.values())
ARAM_MAP_MODES = ARAM_MODES | {"CLASH ARAM"}

RECORD_MINUTES = {
    "RANKED": 15, "FLEX": 15, "SWIFTPLAY": 15,
    "ARAM": 10, ARAM_MAYHEM: 10,
}
