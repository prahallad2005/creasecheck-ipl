"""Cricket-aware search over players, grounds and teams.

Cricsheet stores players by scorecard name ("V Kohli") and a formal full name
("Jasprit Jasbirsingh Bumrah"), neither of which is what fans type. Matching
runs in tiers (nickname, exact, prefix, every-word prefix, substring, fuzzy) and
breaks ties within a tier by career volume, so "Kohli" puts Virat above Taruwar
and "Sharma" leads with Rohit.
"""

from __future__ import annotations

import difflib
import json
import math
import re
import unicodedata
from functools import lru_cache
from typing import Any

from models.player_names import display_name

from .db import MODEL_DIR, query
from .queries import STD, grounds_list, meta_filters

# nickname -> Cricsheet unique_name
PLAYER_ALIASES: dict[str, str] = {
    "kohli": "V Kohli", "vk": "V Kohli", "virat": "V Kohli", "king kohli": "V Kohli", "chiku": "V Kohli",
    "dhoni": "MS Dhoni", "msd": "MS Dhoni", "mahi": "MS Dhoni", "thala": "MS Dhoni", "captain cool": "MS Dhoni",
    "sky": "SA Yadav", "surya": "SA Yadav", "suryakumar": "SA Yadav",
    "abd": "AB de Villiers", "ab": "AB de Villiers", "mr 360": "AB de Villiers", "de villiers": "AB de Villiers",
    "bumrah": "JJ Bumrah", "boom": "JJ Bumrah", "jassi": "JJ Bumrah", "jasprit": "JJ Bumrah",
    "rohit": "RG Sharma", "hitman": "RG Sharma", "ro": "RG Sharma",
    "gayle": "CH Gayle", "universe boss": "CH Gayle",
    "jadeja": "RA Jadeja", "jaddu": "RA Jadeja", "sir jadeja": "RA Jadeja",
    "raina": "SK Raina", "mr ipl": "SK Raina", "chinna thala": "SK Raina",
    "warner": "DA Warner", "russell": "AD Russell", "dre russ": "AD Russell", "pollard": "KA Pollard",
    "polly": "KA Pollard", "malinga": "SL Malinga", "slinga": "SL Malinga", "ashwin": "R Ashwin", "ash": "R Ashwin",
    "chahal": "YS Chahal", "yuzi": "YS Chahal", "rashid": "Rashid Khan", "narine": "SP Narine",
    "gill": "Shubman Gill", "shubman": "Shubman Gill", "pant": "RR Pant", "rishabh": "RR Pant",
    "kl": "KL Rahul", "klr": "KL Rahul", "rahul": "KL Rahul", "hardik": "HH Pandya", "bhuvi": "B Kumar",
    "bhuvneshwar": "B Kumar", "watson": "SR Watson", "watto": "SR Watson", "sehwag": "V Sehwag", "viru": "V Sehwag",
    "gambhir": "G Gambhir", "gauti": "G Gambhir", "yuvi": "Yuvraj Singh", "yuvraj": "Yuvraj Singh",
    "sachin": "SR Tendulkar", "master blaster": "SR Tendulkar", "tendulkar": "SR Tendulkar",
    "buttler": "JC Buttler", "jos": "JC Buttler", "maxwell": "GJ Maxwell", "maxi": "GJ Maxwell",
    "big show": "GJ Maxwell", "dk": "KD Karthik", "karthik": "KD Karthik", "jaiswal": "YBK Jaiswal",
    "yashasvi": "YBK Jaiswal", "abhishek": "Abhishek Sharma", "head": "TM Head", "travis head": "TM Head",
    "klaasen": "H Klaasen", "sanju": "SV Samson", "samson": "SV Samson", "shreyas": "SS Iyer",
    "kuldeep": "Kuldeep Yadav", "starc": "MA Starc", "cummins": "PJ Cummins", "shami": "Mohammed Shami",
    "siraj": "Mohammed Siraj", "arshdeep": "Arshdeep Singh", "faf": "F du Plessis", "uthappa": "RV Uthappa",
    "dravid": "R Dravid", "rahane": "AM Rahane", "jinks": "AM Rahane", "krunal": "KH Pandya", "bravo": "DJ Bravo",
    "dj bravo": "DJ Bravo", "bhajji": "Harbhajan Singh", "harbhajan": "Harbhajan Singh", "mishra": "A Mishra",
    "chawla": "PP Chawla", "umesh": "UT Yadav", "natarajan": "T Natarajan", "nattu": "T Natarajan",
    "ishan": "Ishan Kishan", "kishan": "Ishan Kishan", "ruturaj": "RD Gaikwad", "gaikwad": "RD Gaikwad",
    "pooran": "N Pooran", "hetmyer": "SO Hetmyer", "tilak": "Tilak Varma", "rinku": "RK Singh",
    "de kock": "Q de Kock", "quinny": "Q de Kock", "steyn": "DW Steyn", "nehra": "A Nehra", "zaheer": "Z Khan",
    "zak": "Z Khan", "ishant": "I Sharma", "mccullum": "BB McCullum", "baz": "BB McCullum", "hayden": "ML Hayden",
    "gilchrist": "AC Gilchrist", "gilly": "AC Gilchrist", "hussey": "MEK Hussey", "mr cricket": "MEK Hussey",
    "yusuf": "YK Pathan", "irfan": "IK Pathan", "ganguly": "SC Ganguly", "dada": "SC Ganguly",
    "sangakkara": "KC Sangakkara", "sanga": "KC Sangakkara", "jayawardene": "DPMD Jayawardene",
    "mahela": "DPMD Jayawardene", "jayasuriya": "ST Jayasuriya", "kallis": "JH Kallis", "dube": "S Dube",
    "pathirana": "M Pathirana", "baby malinga": "M Pathirana", "washington": "Washington Sundar",
    "axar": "AR Patel", "bapu": "AR Patel", "venkatesh": "VR Iyer", "salt": "PD Salt", "livingstone": "LS Livingstone",
    "rana": "N Rana", "boult": "TA Boult", "archer": "JC Archer", "rabada": "K Rabada", "kg": "K Rabada",
    "ferguson": "LH Ferguson", "parthiv": "PA Patel", "saha": "WP Saha", "hooda": "DJ Hooda", "parag": "R Parag",
    "sai sudharsan": "B Sai Sudharsan", "sudharsan": "B Sai Sudharsan", "vaibhav": "V Suryavanshi",
    "suryavanshi": "V Suryavanshi", "mustafizur": "Mustafizur Rahman", "fizz": "Mustafizur Rahman",
    "harshal": "HV Patel", "avesh": "Avesh Khan", "sandeep": "Sandeep Sharma", "priyansh": "Priyansh Arya",
}

# alias -> substring of venue_canonical (case-insensitive)
GROUND_ALIASES: dict[str, list[str]] = {
    "chepauk": ["chidambaram"], "madras": ["chidambaram"], "chidambaram": ["chidambaram"],
    "kotla": ["arun jaitley"], "feroz shah kotla": ["arun jaitley"], "ferozshah kotla": ["arun jaitley"],
    "chinnaswamy": ["chinnaswamy"], "bangalore": ["chinnaswamy"], "bengaluru": ["chinnaswamy"],
    "wankhede": ["wankhede"], "bombay": ["mumbai"], "eden": ["eden gardens"], "calcutta": ["eden gardens"],
    "motera": ["narendra modi"], "sardar patel": ["narendra modi"], "modi stadium": ["narendra modi"],
    "uppal": ["rajiv gandhi"], "pca": ["bindra"], "mohali": ["bindra"], "bindra": ["bindra"],
    "mullanpur": ["mullanpur"], "new chandigarh": ["mullanpur"], "ekana": ["ekana"], "sms": ["sawai mansingh"],
    "sawai": ["sawai mansingh"], "gahunje": ["maharashtra cricket association"], "mca": ["maharashtra cricket association"],
    "dy patil": ["dy patil"], "cci": ["brabourne"], "brabourne": ["brabourne"], "hpca": ["dharamsala"],
    "vizag": ["visakhapatnam"], "aca vdca": ["visakhapatnam"], "zayed": ["sheikh zayed"], "jsca": ["ranchi"],
}

TEAM_ALIASES: dict[str, list[str]] = {
    "csk": ["Chennai Super Kings"], "mi": ["Mumbai Indians"], "rcb": ["Royal Challengers Bengaluru"],
    "royal challengers bangalore": ["Royal Challengers Bengaluru"], "kkr": ["Kolkata Knight Riders"],
    "srh": ["Sunrisers Hyderabad"], "dc": ["Delhi Capitals", "Deccan Chargers"], "dd": ["Delhi Capitals"],
    "delhi daredevils": ["Delhi Capitals"], "pbks": ["Punjab Kings"], "kxip": ["Punjab Kings"],
    "kings xi punjab": ["Punjab Kings"], "rr": ["Rajasthan Royals"], "gt": ["Gujarat Titans"],
    "lsg": ["Lucknow Super Giants"], "gl": ["Gujarat Lions"], "ktk": ["Kochi Tuskers Kerala"],
    "pwi": ["Pune Warriors"], "rps": ["Rising Pune Supergiant"], "deccan": ["Deccan Chargers"],
    "rising pune supergiants": ["Rising Pune Supergiant"], "pune warriors india": ["Pune Warriors"],
}


def norm(text: str | None) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"[.'’`]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return text.strip()


def warm_player_index() -> None:
    _player_index()
    grounds_list()
    meta_filters()


@lru_cache(maxsize=1)
def _player_index() -> list[dict[str, Any]]:
    from models.ipl_2027_rosters import retained_teams

    rows = query(
        f"""WITH appearances AS (
               SELECT batter_id AS player_id, batting_team AS team, season, date, match_id,
                      is_batter_ball::INT AS batting_balls, 0 AS bowling_balls FROM deliveries WHERE {STD}
               UNION ALL
               SELECT non_striker_id, batting_team, season, date, match_id, 0, 0 FROM deliveries WHERE {STD}
               UNION ALL
               SELECT bowler_id, bowling_team, season, date, match_id, 0, is_legal_ball::INT FROM deliveries WHERE {STD}
           ), recent AS (
               SELECT player_id, arg_max(team, (date, match_id, team)) AS recent_team,
                      sum(batting_balls) AS batting_balls, sum(bowling_balls) AS bowling_balls
               FROM appearances WHERE season >= (SELECT max(season) - 3 FROM matches)
               GROUP BY player_id
           ), last_team AS (
               SELECT player_id, arg_max(team, (date, match_id, team)) AS team FROM appearances GROUP BY player_id
           )
           SELECT p.player_id, full_name, name, unique_name, batting_hand, bowling_type, bowling_category,
                  coalesce(total_runs, 0) AS total_runs, coalesce(total_wickets, 0) AS total_wickets,
                  coalesce(matches_played, 0) AS matches_played,
                  coalesce(total_balls_faced, 0) + coalesce(total_balls_bowled, 0) AS volume,
                  coalesce(r.recent_team, t.team) AS recent_team,
                  coalesce(nullif(r.batting_balls + r.bowling_balls, 0), 0) AS recent_volume,
                  coalesce(r.batting_balls, 0) AS recent_bat, coalesce(r.bowling_balls, 0) AS recent_bowl,
                  coalesce(total_balls_faced, 0) AS career_bat, coalesce(total_balls_bowled, 0) AS career_bowl,
                  playing_role
           FROM players p LEFT JOIN recent r USING (player_id) LEFT JOIN last_team t USING (player_id)"""
    )
    by_unique = {r["unique_name"]: r for r in rows}
    aliases: dict[str, list[str]] = {}
    for alias, unique in PLAYER_ALIASES.items():
        if unique in by_unique:
            aliases.setdefault(by_unique[unique]["player_id"], []).append(alias)
    roster_path = MODEL_DIR / "season_rosters.json"
    squads = json.loads(roster_path.read_text(encoding="utf-8")).get("squads_2026", {}) if roster_path.exists() else {}
    assignments = {}
    for team, squad in squads.items():
        for pid in (*squad["xi_ids"], *squad["reserves"]):
            assignments.setdefault(pid, set()).add(team)
    pre_auction = retained_teams()
    for r in rows:
        teams = assignments.get(r["player_id"])
        r["latest_team"] = next(iter(teams)) if teams and len(teams) == 1 else r["recent_team"]
        # Keep the existing pre-auction assignment in search responses for its consumers.
        r["recent_team"] = pre_auction.get(r["player_id"], r["recent_team"])
        r["display_name"] = display_name(r["player_id"], r["full_name"], r["name"])
        bat, bowl = ((r["recent_bat"], r["recent_bowl"]) if r["recent_volume"]
                     else (r["career_bat"], r["career_bowl"]))
        if min(bat, bowl) >= max(100, 0.18 * (bat + bowl)):
            r["primary_role"] = "All-Rounder"
        else:
            r["primary_role"] = "Bowler" if bowl > bat or (not bat and (r["playing_role"] or "").lower() == "bowler") else "Batter"
        names = {norm(r[key]) for key in ("full_name", "name", "unique_name", "display_name")} - {""}
        r["_names"] = sorted(names)
        r["_tokens"] = sorted({t for n in names for t in n.split()})
        r["_aliases"] = aliases.get(r["player_id"], [])
        r["_pop"] = math.log1p(r["volume"]) * 10  # 0..~95, smaller than the gap between tiers
    return rows


def _player_score(r: dict[str, Any], q: str, qtokens: list[str]) -> float:
    if q in r["_aliases"]:
        return 1000
    if q in r["_names"]:
        return 900
    if any(n.startswith(q) for n in r["_names"]):
        return 750
    toks = r["_tokens"]
    if all(any(t.startswith(qt) for t in toks) for qt in qtokens):
        exact = all(qt in toks for qt in qtokens)
        return 650 if exact else 550
    if any(q in n for n in r["_names"]):
        return 450
    if len(q) >= 2 and any(a.startswith(q) for a in r["_aliases"]):
        return 400
    return 0


def _fuzzy_score(r: dict[str, Any], q: str) -> float:
    """Typo tolerance ("kohly", "bumra"), only used when nothing matched directly."""
    best = 0.0
    for cand in [*r["_names"], *r["_tokens"], *r["_aliases"]]:
        sm = difflib.SequenceMatcher(None, q, cand)
        if sm.real_quick_ratio() >= 0.78 and sm.quick_ratio() >= 0.78:
            best = max(best, sm.ratio())
    return 200 + 100 * best if best >= 0.78 else 0


def search_players(q: str, limit: int, allow_fuzzy: bool = True) -> list[dict[str, Any]]:
    qn = norm(q)
    if not qn:
        return []
    qtokens = qn.split()
    scored = []
    for r in _player_index():
        s = _player_score(r, qn, qtokens)
        if s > 0:
            scored.append((s + r["_pop"], r))
    if not scored and allow_fuzzy and len(qn) >= 4:
        for r in _player_index():
            s = _fuzzy_score(r, qn)
            if s > 0:
                scored.append((s + r["_pop"], r))
    scored.sort(key=lambda x: (-x[0], x[1]["full_name"]))
    keep = ("player_id", "full_name", "display_name", "name", "batting_hand", "bowling_type", "bowling_category",
            "total_runs", "total_wickets", "matches_played", "recent_team", "latest_team", "primary_role")
    return [{k: r[k] for k in keep} for _, r in scored[:limit]]


def search_grounds(q: str, limit: int) -> list[dict[str, Any]]:
    qn = norm(q)
    if not qn:
        return []
    alias_hits = [sub for alias, subs in GROUND_ALIASES.items() if alias == qn or (len(qn) >= 3 and alias.startswith(qn)) for sub in subs]
    scored = []
    for g in grounds_list():
        name, city = norm(g["venue_canonical"]), norm(g["city"])
        tokens = set(name.split()) | set(city.split())
        if any(sub in name for sub in alias_hits):
            s = 900
        elif name.startswith(qn) or city == qn:
            s = 800
        elif all(any(t.startswith(qt) for t in tokens) for qt in qn.split()):
            s = 650
        elif qn in name or qn in city:
            s = 450
        else:
            continue
        scored.append((s + min(g["matches"], 150) / 2, g))
    if not scored and len(qn) >= 5:
        for g in grounds_list():
            tokens = set(norm(g["venue_canonical"]).split()) | set(norm(g["city"]).split())
            if max((difflib.SequenceMatcher(None, qn, t).ratio() for t in tokens), default=0) >= 0.84:
                scored.append((250 + min(g["matches"], 150) / 2, g))
    scored.sort(key=lambda x: -x[0])
    return [{"venue_canonical": g["venue_canonical"], "city": g["city"], "matches": g["matches"]} for _, g in scored[:limit]]


def search_teams(q: str, limit: int) -> list[str]:
    qn = norm(q)
    if not qn:
        return []
    teams = meta_filters()["teams"]
    hits: list[tuple[int, str]] = []
    for alias, names in TEAM_ALIASES.items():
        if alias == qn:
            hits += [(1000, n) for n in names if n in teams]
    for t in teams:
        tn = norm(t)
        initials = "".join(w[0] for w in tn.split())
        if tn.startswith(qn) or initials == qn:
            hits.append((800, t))
        elif all(any(w.startswith(qt) for w in tn.split()) for qt in qn.split()):
            hits.append((600, t))
        elif qn in tn:
            hits.append((400, t))
    seen: dict[str, int] = {}
    for s, t in hits:
        seen[t] = max(s, seen.get(t, 0))
    return [t for t, _ in sorted(seen.items(), key=lambda kv: (-kv[1], kv[0]))][:limit]


def search(q: str, limit: int) -> dict[str, Any]:
    grounds = search_grounds(q, max(3, min(limit, 8)))
    teams = search_teams(q, 5)
    # "Motera" or "CSK" is a place or a team, not a misspelt player.
    return {
        "query": q,
        "players": search_players(q, limit, allow_fuzzy=not grounds and not teams),
        "grounds": grounds,
        "teams": teams,
    }
