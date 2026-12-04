"""Official pre-auction transactions, kept separate from historical IPL statistics."""

import json
import re
from functools import lru_cache

from models.common import DEFAULT_MODEL_DIR
from models.player_names import display_name

SQUAD_SEASON = 2027
ROSTER_CONTEXT = "IPL 2027 Pre-Auction"
AUCTION_CONTEXT = "IPL 2027 Mini-Auction"
SALARY_CAP_CR = 130.0
SQUAD_LIMIT = 25
SQUAD_OVERSEAS_LIMIT = 8
PLAYING_XI_OVERSEAS_LIMIT = 4

# Cricsheet IDs for former IPL players outside the 2027 market.
FORMER_IPL_PLAYERS = frozenset({
    "c03f1114",  # Dinesh Karthik
    "0a476045",  # Shikhar Dhawan
    "fe11caa6",  # Wriddhiman Saha
    "495d42a5",  # R Ashwin
    "98ae73b1",  # Piyush Chawla
    "6b19d823",  # Amit Mishra
    "70d205c9",  # Ambati Rayudu
    "1c17e270",  # Robin Uthappa
    "1dc12ab9",  # Suresh Raina
    "db584dad",  # Chris Gayle
    "c4487b84",  # AB de Villiers
    "a757b0d8",  # Kieron Pollard
    "87e562a9",  # Dwayne Bravo
    "a12e1d51",  # Lasith Malinga
    "4329fbb5",  # Shane Watson
    "8fd1a8f5",  # Dale Steyn
    "bb345e0b",  # Gautam Gambhir
    "8ba8195d",  # Virender Sehwag
    "1c914163",  # Yuvraj Singh
    "8b5b6769",  # Harbhajan Singh
    "91a4a398",  # Zaheer Khan
    "dcce6f09",  # David Warner
    "3355b542",  # Faf du Plessis
    "d027ba9f",  # Kane Williamson
    "bbd41817",  # Andre Russell
    "afa7e784",  # Matthew Wade
    "26a85969",  # Rishi Dhawan
})


@lru_cache(maxsize=1)
def load_rosters() -> dict:
    data = json.loads((DEFAULT_MODEL_DIR / "ipl_2027_rosters.json").read_text(encoding="utf-8"))
    seen = set()
    teams = data["teams"]
    if data["season"] != SQUAD_SEASON or len(teams) != 10:
        raise ValueError("Expected ten IPL 2027 franchises")
    for team, roster in teams.items():
        retained = {roster_player_id(player) for player in roster["retained"]}
        released = {roster_player_id(player) for player in roster["released"]}
        xi = set(roster["xi_ids"])
        if (len(retained) != len(roster["retained"]) or len(released) != len(roster["released"])
                or retained & released or seen & (retained | released)
                or len(roster["xi_ids"]) != 11 or len(xi) != 11 or not xi <= retained
                or roster["captain_id"] not in xi):
            raise ValueError(f"Inconsistent IPL 2027 roster for {team}")
        seen.update(retained | released)
    return teams


def roster_player_id(player: dict) -> str:
    """Give roster-only players a stable ID outside the Cricsheet ID namespace."""
    return player["player_id"] or "ipl2027:" + re.sub(r"[^a-z0-9]+", "-", player["name"].lower()).strip("-")


@lru_cache(maxsize=1)
def retained_teams() -> dict[str, str]:
    return {roster_player_id(player): team for team, roster in load_rosters().items() for player in roster["retained"]}


@lru_cache(maxsize=1)
def retired_player_ids() -> frozenset[str]:
    return FORMER_IPL_PLAYERS.union(
        roster_player_id(player) for roster in load_rosters().values()
        for player in roster["released"] if player.get("retired")
    )


@lru_cache(maxsize=1)
def retained_keeper_overrides() -> dict[str, bool]:
    return {
        roster_player_id(player): player["is_wicketkeeper"]
        for roster in load_rosters().values() for player in roster["retained"]
        if "is_wicketkeeper" in player
    }


def roster_metadata(team: str) -> dict:
    teams = load_rosters()
    roster = teams[team]
    short_name = roster["short_name"]
    retained = roster["retained"]
    trades = [f"{player['name']} ← {player['traded_from']}" for player in retained if "traded_from" in player]
    trades.extend(
        f"{player['name']} → {other['short_name']}"
        for other in teams.values() for player in other["retained"] if player.get("traded_from") == short_name
    )
    # List all releases, ordered by their previous salary.
    released = sorted(roster["released"], key=lambda player: -player["previous_salary_cr"])
    return {
        "squad_season": SQUAD_SEASON,
        "roster_context": ROSTER_CONTEXT,
        "purse_remaining_cr": roster["purse_remaining_cr"],
        "slots_remaining": SQUAD_LIMIT - len(retained),
        "overseas_slots_remaining": SQUAD_OVERSEAS_LIMIT - sum(player["is_overseas"] for player in retained),
        "retained_count": len(retained),
        "mentor": roster["mentor"],
        "captain_id": roster["captain_id"],
        "notable_trades": trades,
        "notable_releases": [display_name(roster_player_id(player), player["name"]) for player in released],
    }
