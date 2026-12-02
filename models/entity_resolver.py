"""Resolve IPL names and cricket filters against the read-only directory."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from typing import NamedTuple

from api.db import query
from api.search import GROUND_ALIASES, PLAYER_ALIASES
from api.teams import ABBREVIATIONS


class _Player(NamedTuple):
    player_id: str
    display_name: str
    full_name: str


class _Directory(NamedTuple):
    players: dict[str, _Player]
    teams: dict[str, str]
    grounds: dict[str, str]
    fuzzy_tokens: dict[int, list[tuple[str, _Player]]]
    first_season: int
    last_season: int


_WORD = re.compile(r"[a-z0-9]+")
_DASHES = str.maketrans(dict.fromkeys("‐‑‒–—−", "-"))
# These overlap with real names or nicknames in free-form cricket questions.
_COMMON_NAMES = set(
    "ab ash back bang best bill bowl broad cook cool dale dave day dean deep dev don drew "
    "field finn high hope india jay john king lee long mark marsh max mike pat phil ray rich "
    "ro rock root salt short smith star strong tom trade turn watts west white will wood young".split()
)
_FUZZY_STOP = _COMMON_NAMES | set(
    "across against alltime almost average basher batter batters batting behind below best biggest "
    "balls board boundary bowler bowlers bowling budget change chasing cheapest choose claim "
    "check clutch compare consistently crore crores death deliveries domestic during early "
    "economical economy era everyone fantasy fastest final finals first foreign franchise "
    "ground grounds highest impact indian innings league leaders leader leaderboard lefties "
    "lowest matches matchups metric middle minimum moneyball most opener opening opponents "
    "orthodox overseas pace paced pacers partnership partnerships percent player players playoff "
    "playoffs powerplay prediction priced qualify replacement replace rivals right rookie roster "
    "rotation scoring season seasons second similar simulate simulator single sixes specialist spin "
    "spinner spinners squad stadium steadier strike shortlist strong successful target teams "
    "totals under value venue wickets winning worst yearly years".split()
)
_PLAYER_ALIASES = PLAYER_ALIASES | {"varun": "CV Varun", "varun chakravarthy": "CV Varun"}
_GROUND_ALIASES = GROUND_ALIASES | {"jaipur": ["sawai mansingh"], "narendra modi": ["narendra modi"]}
_DISPLAY_NAMES = {
    "AB de Villiers": "AB de Villiers", "B Kumar": "Bhuvneshwar Kumar",
    "CV Varun": "Varun Chakravarthy", "KL Rahul": "KL Rahul", "MS Dhoni": "MS Dhoni",
    "RA Jadeja": "Ravindra Jadeja",
}


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower()).translate(_DASHES)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _name(text: str) -> str:
    return " ".join(_WORD.findall(_fold(text)))


def _display_name(full: str, scorecard: str) -> str:
    parts = full.split()
    if scorecard in _DISPLAY_NAMES:
        return _DISPLAY_NAMES[scorecard]
    if len(parts) > 2 and scorecard.split()[-1].lower() == parts[-1].lower():
        surname = scorecard.split()[1:]
        if len(surname) == 1:
            surname = parts[-1:]
        return " ".join([parts[0], *surname])
    return full


@lru_cache(maxsize=1)
def _directory() -> _Directory:
    rows = query(
        """SELECT player_id, name, full_name, unique_name FROM players
           ORDER BY coalesce(total_balls_faced, 0) + coalesce(total_balls_bowled, 0) DESC, player_id"""
    )
    players: dict[str, _Player] = {}
    by_unique: dict[str, _Player] = {}
    for row in rows:
        scorecard = row["unique_name"] or row["name"]
        full = row["full_name"] or row["name"] or scorecard or row["player_id"]
        player = _Player(row["player_id"], _display_name(full, scorecard or full), full)
        by_unique[scorecard] = player
        names = {_name(value) for value in (full, player.display_name, row["name"], scorecard) if value}
        for name in names:
            players.setdefault(name, player)
            for token in name.split():
                if len(token) >= 4:
                    players.setdefault(token, player)
        players[player.player_id] = player
    players.update({alias: by_unique[name] for alias, name in _PLAYER_ALIASES.items() if name in by_unique})
    fuzzy_tokens: dict[int, list[tuple[str, _Player]]] = {}
    for name, player in players.items():
        if len(name) >= 4 and name.isalpha() and name not in _FUZZY_STOP:
            fuzzy_tokens.setdefault(len(name), []).append((name, player))

    match_teams = query("SELECT team1 AS team FROM matches UNION SELECT team2 FROM matches")
    teams = {_name(row["team"]): row["team"] for row in match_teams if row["team"]}
    canonical_teams = set(teams.values())
    teams.update({alias: team for alias, team in ABBREVIATIONS.items() if team in canonical_teams})

    # The IPL directory defines grounds by canonical venue in the matches table.
    venues = query(
        """SELECT venue_canonical FROM matches WHERE venue_canonical IS NOT NULL
           GROUP BY venue_canonical ORDER BY count(*) DESC, venue_canonical"""
    )
    grounds: dict[str, str] = {}
    for row in venues:
        venue = row["venue_canonical"]
        for label in (venue, venue.split(",")[0]):
            grounds.setdefault(_name(label), venue)
    for alias, fragments in _GROUND_ALIASES.items():
        hit = next((venue for name, venue in grounds.items() if any(part in name for part in fragments)), None)
        if hit:
            grounds.setdefault(alias, hit)
    seasons = query("SELECT min(season) AS first, max(season) AS last FROM matches")[0]
    return _Directory(players, teams, grounds, fuzzy_tokens, seasons["first"], seasons["last"])


def _fuzzy_player(word: str, index: _Directory, *, allow_looser: bool) -> _Player | None:
    if len(word) < (4 if allow_looser else 5) or word in _FUZZY_STOP or not word.isalpha():
        return None
    cutoff = 0.80 if allow_looser else 0.88
    best: dict[_Player, float] = {}
    for size in range(len(word) - 1, len(word) + 2):
        for token, player in index.fuzzy_tokens.get(size, ()):
            if not allow_looser and word[0] != token[0]:
                continue
            score = SequenceMatcher(None, token, word)
            if score.quick_ratio() >= cutoff and (ratio := score.ratio()) >= cutoff:
                best[player] = max(ratio, best.get(player, 0.0))
    ranked = sorted(best, key=best.get, reverse=True)
    if ranked and (len(ranked) == 1 or best[ranked[0]] - best[ranked[1]] >= 0.04):
        return ranked[0]
    return None


def _mentions(text: str, index: _Directory) -> tuple[list, list, list, str | None]:
    folded = _fold(text)
    # Search offsets are needed for raw match text and for team/opposition cues.
    # Strip combining marks on the original string only for matching when offsets differ.
    original = text if len(folded) == len(text) else folded
    tokens = list(_WORD.finditer(folded))
    words = [token.group() for token in tokens]
    matches: dict[str, list] = {"players": [], "teams": [], "grounds": []}
    names = (("teams", index.teams), ("grounds", index.grounds), ("players", index.players))
    exact = None
    unresolved = []
    i = 0
    while i < len(tokens):
        for end in range(min(len(tokens), i + 9), i, -1):
            phrase = " ".join(words[i:end])
            start_pos, end_pos = tokens[i].start(), tokens[end - 1].end()
            raw = original[start_pos:end_pos]
            if end > i + 1 and re.search(r"[!?;:]", raw):
                continue
            for kind, directory in names:
                value = directory.get(phrase)
                if value is None:
                    continue
                if kind == "players" and i + 1 == end and len(words) > 1:
                    if phrase == "head" and (
                        words[i:i + 3] == ["head", "to", "head"] or words[max(0, i - 2):i] == ["head", "to"]
                    ):
                        continue
                    ambiguous = phrase in _COMMON_NAMES or len(phrase) < 4 and phrase not in _PLAYER_ALIASES
                    player_cue = i > 0 and words[i - 1] in {"v", "vs", "versus", "compare", "against", "with", "for", "and"}
                    if ambiguous and not (raw[:1].isupper() or player_cue and phrase in _PLAYER_ALIASES):
                        continue
                matches[kind].append((value, raw, start_pos))
                if i == 0 and end == len(tokens):
                    exact = kind
                break
            else:
                continue
            i = end
            break
        else:
            unresolved.append(i)
            i += 1

    for i in unresolved:
        token = tokens[i]
        raw = original[token.start():token.end()]
        # The start of a sentence alone is weak evidence that a word is a name.
        allow_looser = len(tokens) == 1 or (i > 0 and raw[:1].isupper())
        if player := _fuzzy_player(words[i], index, allow_looser=allow_looser):
            matches["players"].append((player, raw, token.start()))
    return matches["players"], matches["teams"], matches["grounds"], exact


_PHASES = {
    r"\bpower[ -]?play\b": ("Powerplay", 1, 6),
    r"\bmiddle(?:[ -]+overs?)?\b": ("Middle", 7, 15),
    r"\b(?:death|slog)(?:[ -]+overs?)?\b": ("Death", 16, 20),
}
_BOWLING_TYPES = {
    r"\bleft[ -]arm[ -]+(?:wrist[ -]?spin(?:ners?)?|unorthodox)|\bchinaman\b": ("Left-arm Wrist-spin", "Spin"),
    r"\bleft[ -]arm[ -]+(?:orthodox|finger[ -]?spin(?:ners?)?|spin(?:ners?)?)\b": ("Left-arm Orthodox", "Spin"),
    r"\b(?:leg[ -]?(?:spin(?:ners?)?|break)|wrist[ -]?spin(?:ners?)?)\b": ("Leg-spin", "Spin"),
    r"\boff[ -]?(?:spin(?:ners?)?|break)\b": ("Off-spin", "Spin"),
    r"\bleft[ -]arm[ -]+(?:pace|fast|seam|quick|medium)(?:[ -](?:bowler|pace|fast))?\b": ("Left-arm Pace", "Pace"),
    r"\bright[ -]arm[ -]+(?:pace|fast|seam|quick|medium)(?:[ -](?:bowler|pace|fast))?\b": ("Right-arm Pace", "Pace"),
}
_NUMBER = r"(\d+(?:\.\d+)?)"
_YEAR = r"((?:19|20)\d{2})"
_MINIMUM = r"(?:\b(?:min(?:imum)?(?:\s+of)?|at\s+least|with)|>=)\s*(\d+)\s*"


def _first(text: str, patterns: dict):
    return next((value for pattern, value in patterns.items() if re.search(pattern, text)), None)


def _season_range(text: str, index: _Directory) -> tuple[int | None, int | None]:
    if match := re.search(rf"\b{_YEAR}\s*(?:-|to|through|and)\s*{_YEAR}\b", text):
        return tuple(map(int, match.groups()))
    if match := re.search(rf"\b(?:since|from|starting(?: in)?)\s+(?:ipl\s+)?{_YEAR}\b", text):
        return int(match[1]), None
    if match := re.search(rf"\b(?:until|through|before|up to)\s+(?:ipl\s+)?{_YEAR}\b", text):
        return None, int(match[1]) - int(match[0].startswith("before"))
    if match := re.search(rf"\b{_YEAR}\b", text):
        return int(match[1]), int(match[1])
    if re.search(r"\b(?:pre[ -]impact|before (?:the )?impact)\b", text):
        return index.first_season, 2022
    if re.search(r"\bimpact(?:[ -]+(?:sub(?:stitute)?|player))?[ -]+era\b", text):
        return 2023, index.last_season
    if match := re.search(r"\b(?:last|past|recent)\s+(\d+|one|two|three|four|five)\s+seasons?\b", text):
        counts = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
        count = counts[match[1]] if match[1] in counts else int(match[1])
        return max(index.first_season, index.last_season - max(1, count) + 1), index.last_season
    if re.search(r"\b(?:this|latest|current|last) season\b", text):
        return index.last_season, index.last_season
    return None, None


def _constraints(text: str, index: _Directory) -> dict:
    phase, over_from, over_to = _first(text, _PHASES) or (None, None, None)
    over = re.search(r"\bovers?\s+(\d{1,3})(?:\s*(?:-|to|through|and)\s*(\d{1,3}))?\b", text)
    if over:
        over_from, over_to = int(over[1]), int(over[2] or over[1])
    elif over := re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\s+over\b", text):
        over_from = over_to = int(over[1])
    bowling_type, bowling_category = _first(text, _BOWLING_TYPES) or (None, None)
    bowling_category = bowling_category or _first(text, {
        r"\b(?:pace(?:rs?)?|seam(?:ers?)?|fast[ -]+bowl(?:ers?|ing)|quicks?)\b": "Pace",
        r"\bspin(?:ners?|ning)?\b": "Spin",
    })
    season_from, season_to = _season_range(text, index)
    price = re.search(rf"(?:\b(?:under|below|up to|within|less than|max(?:imum)?|budget(?: of)?)\s*|[<≤]\s*)"
                      rf"(?:₹\s*|rs\.?\s*|inr\s*)?{_NUMBER}\s*(?:cr(?:ore)?s?)\b", text)
    age = re.search(r"\b(?:under[ -]*|u)(\d{1,2})\b(?!\s*(?:\.\d+|cr(?:ore)?s?|balls?|innings|runs?|wickets?|overs?)\b)", text)
    balls = re.search(_MINIMUM + r"(?:legal\s+)?(?:balls?|deliveries)\b|\b(\d+)\s*\+\s*balls?\b", text)
    innings_min = re.search(_MINIMUM + r"innings\b|\b(\d+)\s*\+\s*innings\b", text)
    return {
        "phase": phase, "bowling_type": bowling_type, "bowling_category": bowling_category,
        "batter_hand": _first(text, {r"\bleft[ -]hand(?:ed|ers?)?\b|\blefties\b|\blhb\b": "Left-hand",
                                    r"\bright[ -]hand(?:ed|ers?)?\b|\brhb\b": "Right-hand"}),
        "innings": _first(text, {r"\b(?:(?:1st|first|opening) innings|innings 1|bat(?:ting)? first|defend(?:ing)?)\b": 1,
                                 r"\b(?:(?:2nd|second) innings|innings 2|chas(?:e|es|ing))\b": 2}),
        "stage": _first(text, {r"\b(?:play[ -]?offs?|qualifiers?|eliminators?|knockouts?)\b": "playoffs",
                               r"\bfinals?\b": "final", r"\b(?:league(?: stage| games| matches)?|group stage)\b": "league"}),
        "result": _first(text, {r"\b(?:won|wins?|winning|successful chases?)\b": "won",
                                r"\b(?:lost|losses?|losing|defeats?|failed chases?)\b": "lost"}),
        "season_from": season_from, "season_to": season_to,
        "over_from": over_from, "over_to": over_to,
        "min_balls": int(balls[1] or balls[2]) if balls else None,
        "min_innings": int(innings_min[1] or innings_min[2]) if innings_min else None,
        "max_cr": float(price[1]) if price else None,
        "nationality": _first(text, {r"\b(?:indian|domestic|uncapped indian)\b": "india",
                                     r"\b(?:overseas|foreign|international imports?)\b": "overseas"}),
        "role": _first(text, {r"\ball[ -]?rounders?\b": "All-Rounder",
                              r"\b(?:bowlers?|pacers?|spinners?|quicks?)\b": "Bowler",
                              r"\b(?:batters?|batsm[ae]n|hitters?|openers?|finishers?|wicket[ -]?keepers?)\b": "Batter"}),
        "max_age": int(age[1]) if age else 25 if re.search(r"\byoung(?:sters?)?\b", text) else None,
    }


def extract_entities(text: str) -> dict:
    """Return canonical mentions in text order and constraints phrased in the query."""
    index = _directory()
    players, teams, grounds, exact = _mentions(text, index)
    players_by_id = {}
    for player, raw, _ in sorted(players, key=lambda mention: mention[2]):
        players_by_id.setdefault(player.player_id, dict(player._asdict(), match_text=raw))
    team, opposition = None, None
    for canonical, _, start in teams:
        if re.search(r"\b(?:v\.?|vs\.?|versus|against|opposition(?: is)?)\s*$", _fold(text[:start])):
            opposition = opposition or canonical
        else:
            team = team or canonical

    folded = re.sub(r"['’]s\b", "", _fold(text))
    constraints = _constraints(folded, index)
    # A win-rate metric alone does not constrain results to winning innings.
    if re.search(r"\b(?:win|winning)\s+(?:pct|percentage|rate|now)\b", folded):
        if not re.search(r"\b(?:won|in (?:wins|winning)|successful chases?)\b", folded):
            if constraints["result"] == "won":
                constraints["result"] = None
    return {
        "players": list(players_by_id.values()),
        "teams": list(dict.fromkeys(value for value, _, _ in teams)),
        "grounds": list(dict.fromkeys(value for value, _, _ in grounds)),
        "team": team, "opposition": opposition, "exact_entity": exact,
        **constraints,
    }
