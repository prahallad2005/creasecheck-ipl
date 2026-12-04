"""Franchise pages: team summaries, season trend, phase profile, rivalries and leaders.

Every number is counted from `matches` and `deliveries` (Super Overs excluded,
as in queries.py). Two economy conventions are used on purpose:

* Team run rates (``batting_rpo``, ``bowling_econ`` and the phase rates) count
  every run, extras included, because a team concedes byes and wides too.
* Pace/spin economy counts only runs charged to the bowler, the same definition
  the ground pages use, so a team's spin economy can be compared with a ground's.

Win percentage is wins / (wins + losses). A tie is neither, even when a Super
Over then settled it (``super_over_wins`` counts those). A final is the last
match of a season, which in this data is exactly one match per season.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal

from models.player_names import display_name

from . import queries as q
from .db import query, query_one, rnd, scalar_list
from .model_registry import ModelUnavailable, registry

STD = q.STD
DECIDED = "result_type IN ('runs', 'wickets')"

ABBREVIATIONS = {
    "csk": "Chennai Super Kings",
    "mi": "Mumbai Indians",
    "rcb": "Royal Challengers Bengaluru",
    "kkr": "Kolkata Knight Riders",
    "srh": "Sunrisers Hyderabad",
    "rr": "Rajasthan Royals",
    "dc": "Delhi Capitals",
    "dd": "Delhi Capitals",
    "pbks": "Punjab Kings",
    "kxip": "Punjab Kings",
    "gt": "Gujarat Titans",
    "lsg": "Lucknow Super Giants",
    "deccan": "Deccan Chargers",
    "gl": "Gujarat Lions",
    "ktk": "Kochi Tuskers Kerala",
    "pwi": "Pune Warriors",
    "rps": "Rising Pune Supergiant",
    # former names of the same franchise
    "delhi daredevils": "Delhi Capitals",
    "kings xi punjab": "Punjab Kings",
    "royal challengers bangalore": "Royal Challengers Bengaluru",
    "rising pune supergiants": "Rising Pune Supergiant",
    "pune warriors india": "Pune Warriors",
}


SHORT_NAMES = {
    "Chennai Super Kings": "CSK", "Mumbai Indians": "MI", "Royal Challengers Bengaluru": "RCB",
    "Kolkata Knight Riders": "KKR", "Sunrisers Hyderabad": "SRH", "Rajasthan Royals": "RR",
    "Delhi Capitals": "DC", "Punjab Kings": "PBKS", "Gujarat Titans": "GT",
    "Lucknow Super Giants": "LSG", "Deccan Chargers": "DEC", "Gujarat Lions": "GL",
    "Kochi Tuskers Kerala": "KTK", "Pune Warriors": "PWI", "Rising Pune Supergiant": "RPS",
    "Rising Pune Supergiants": "RPS",
}
TEAM_COLORS = {
    "CSK": "#f9cd05", "MI": "#004ba0", "RCB": "#d71920", "KKR": "#3a225d",
    "SRH": "#f26522", "RR": "#e73895", "DC": "#17479e", "PBKS": "#ed1b24",
    "GT": "#1b2133", "LSG": "#19a3d1", "DEC": "#213065", "GL": "#f26423",
    "KTK": "#713992", "PWI": "#00a9ce", "RPS": "#cc2b91",
}

AUCTION_CYCLES = {
    "2025-2026": (2025, 2026, "2025–26 Mega Cycle"),
    "2022-2024": (2022, 2024, "2022–24 Mega Cycle"),
    "2018-2021": (2018, 2021, "2018–21 Mega Cycle"),
    "2014-2017": (2014, 2017, "2014–17 Mega Cycle"),
    "2011-2013": (2011, 2013, "2011–13 Mega Cycle"),
    "2008-2010": (2008, 2010, "2008–10 Inaugural Cycle"),
}


def _rate(runs: Any, balls: Any) -> float | None:
    return rnd(6.0 * runs / balls) if runs is not None and balls else None


def _pct(num: Any, den: Any) -> float | None:
    return rnd(100.0 * num / den, 1) if num is not None and den else None


# --------------------------------------------------------------------------- summaries


@lru_cache(maxsize=1)
def _team_rows() -> dict[str, dict[str, Any]]:
    """Summary dict per canonical team, keyed by team name."""
    results = query(
        f"""
        WITH tm AS (
            SELECT team1 AS team, * FROM matches
            UNION ALL
            SELECT team2 AS team, * FROM matches
        ), finals AS (SELECT season, max(date) AS final_date FROM matches GROUP BY season)
        SELECT team,
               count(DISTINCT tm.season) AS seasons_played,
               min(tm.season) AS first_season, max(tm.season) AS last_season,
               count(*) AS matches,
               count(*) FILTER (WHERE {DECIDED} AND winner = team) AS wins,
               count(*) FILTER (WHERE {DECIDED} AND winner <> team) AS losses,
               count(*) FILTER (WHERE result_type = 'tie') AS ties,
               count(*) FILTER (WHERE result_type = 'tie' AND winner = team) AS super_over_wins,
               count(*) FILTER (WHERE result_type = 'no result') AS no_results,
               count(*) FILTER (WHERE {DECIDED} AND innings2_team = team) AS chases,
               count(*) FILTER (WHERE {DECIDED} AND innings2_team = team AND winner = team) AS chase_wins,
               count(*) FILTER (WHERE {DECIDED} AND innings1_team = team) AS defends,
               count(*) FILTER (WHERE {DECIDED} AND innings1_team = team AND winner = team) AS defend_wins,
               count(*) FILTER (WHERE toss_winner = team) AS tosses_won,
               count(*) FILTER (WHERE toss_winner = team AND toss_decision = 'field') AS toss_field,
               round(avg(innings1_runs) FILTER (WHERE innings1_team = team AND result_type <> 'no result'), 1)
                   AS avg_first_innings,
               count(*) FILTER (WHERE tm.date = f.final_date) AS finals,
               count(*) FILTER (WHERE tm.date = f.final_date AND winner = team) AS titles
        FROM tm LEFT JOIN finals f USING (season)
        WHERE team IS NOT NULL
        GROUP BY team
        """
    )
    rates = query(
        f"""
        SELECT team, side, phase, bowling_category,
               sum(runs_total) AS runs, sum({q.RUNS_CONCEDED}) AS bowler_runs,
               sum(CAST(is_legal_ball AS INT)) AS balls,
               sum(CAST(is_bowler_wicket AS INT)) AS wickets
        FROM (
            SELECT batting_team AS team, 'bat' AS side, * FROM deliveries WHERE {STD}
            UNION ALL
            SELECT bowling_team AS team, 'bowl' AS side, * FROM deliveries WHERE {STD}
        )
        GROUP BY team, side, phase, bowling_category
        """
    )
    agg: dict[str, dict[tuple[str, str], dict[str, int]]] = {}

    def add(team: str, key: tuple[str, str], r: dict[str, Any]) -> None:
        slot = agg.setdefault(team, {}).setdefault(key, {"runs": 0, "bowler_runs": 0, "balls": 0, "wickets": 0})
        for k in slot:
            slot[k] += r[k] or 0

    for r in rates:
        add(r["team"], (r["side"], "all"), r)
        add(r["team"], (r["side"], r["phase"]), r)
        if r["side"] == "bowl" and r["bowling_category"] in ("Pace", "Spin"):
            add(r["team"], ("cat", r["bowling_category"]), r)

    out: dict[str, dict[str, Any]] = {}
    for r in results:
        team = r["team"]
        a = agg.get(team, {})

        def rate(side: str, key: str, runs: str = "runs") -> float | None:
            s = a.get((side, key))
            return _rate(s[runs], s["balls"]) if s else None

        out[team] = {
            "team": team,
            "seasons_played": r["seasons_played"],
            "first_season": r["first_season"],
            "last_season": r["last_season"],
            "matches": r["matches"],
            "wins": r["wins"],
            "losses": r["losses"],
            "ties": r["ties"],
            "super_over_wins": r["super_over_wins"],
            "no_results": r["no_results"],
            "win_pct": _pct(r["wins"], r["wins"] + r["losses"]),
            "chase_win_pct": _pct(r["chase_wins"], r["chases"]),
            "defend_win_pct": _pct(r["defend_wins"], r["defends"]),
            "toss_field_pct": _pct(r["toss_field"], r["tosses_won"]),
            "avg_first_innings": r["avg_first_innings"],
            "batting_rpo": rate("bat", "all"),
            "bowling_econ": rate("bowl", "all"),
            "powerplay_rpo": rate("bat", "Powerplay"),
            "middle_rpo": rate("bat", "Middle"),
            "death_rpo": rate("bat", "Death"),
            "powerplay_econ": rate("bowl", "Powerplay"),
            "middle_econ": rate("bowl", "Middle"),
            "death_econ": rate("bowl", "Death"),
            "pace_econ": rate("cat", "Pace", "bowler_runs"),
            "spin_econ": rate("cat", "Spin", "bowler_runs"),
            "finals": r["finals"],
            "titles": r["titles"],
        }
    return out


def teams_list() -> list[dict[str, Any]]:
    rows = [dict(r) for r in _team_rows().values()]
    rows.sort(key=lambda r: (-r["matches"], r["team"]))
    return rows


def resolve_team(name: str) -> str | None:
    """Canonical team for a full name, former name or abbreviation (case-insensitive)."""
    wanted = " ".join(name.strip().lower().split())
    if not wanted:
        return None
    teams = _team_rows()
    hit = next((t for t in teams if t.lower() == wanted), None)
    if hit is None:
        alias = ABBREVIATIONS.get(wanted)
        hit = alias if alias in teams else None
    return hit


# --------------------------------------------------------------------------- detail


def _season_trend(team: str) -> list[dict[str, Any]]:
    rows = query(
        f"""
        WITH m AS (
            SELECT season, count(*) AS matches,
                   count(*) FILTER (WHERE {DECIDED} AND winner = ?) AS wins,
                   count(*) FILTER (WHERE {DECIDED} AND winner <> ?) AS losses
            FROM matches WHERE ? IN (team1, team2) GROUP BY season
        ), bat AS (
            SELECT season, sum(runs_total) AS runs, sum(CAST(is_legal_ball AS INT)) AS balls
            FROM deliveries WHERE {STD} AND batting_team = ? GROUP BY season
        ), bowl AS (
            SELECT season, sum(runs_total) AS runs, sum(CAST(is_legal_ball AS INT)) AS balls
            FROM deliveries WHERE {STD} AND bowling_team = ? GROUP BY season
        )
        SELECT m.season, m.matches, m.wins, m.losses,
               bat.runs AS bat_runs, bat.balls AS bat_balls, bowl.runs AS bowl_runs, bowl.balls AS bowl_balls
        FROM m LEFT JOIN bat USING (season) LEFT JOIN bowl USING (season)
        ORDER BY m.season
        """,
        [team] * 5,
    )
    return [
        {
            "season": r["season"],
            "matches": r["matches"],
            "wins": r["wins"],
            "win_pct": _pct(r["wins"], r["wins"] + r["losses"]),
            "batting_rpo": _rate(r["bat_runs"], r["bat_balls"]),
            "bowling_econ": _rate(r["bowl_runs"], r["bowl_balls"]),
        }
        for r in rows
    ]


@lru_cache(maxsize=1)
def _league_phase_rpo() -> dict[str, float | None]:
    rows = query(
        f"""SELECT phase, sum(runs_total) AS runs, sum(CAST(is_legal_ball AS INT)) AS balls
            FROM deliveries WHERE {STD} GROUP BY phase"""
    )
    return {r["phase"]: _rate(r["runs"], r["balls"]) for r in rows}


def _phase_profile(summary: dict[str, Any]) -> list[dict[str, Any]]:
    # League runs scored and conceded are the same runs, so one league rate serves both columns.
    league = _league_phase_rpo()
    return [
        {
            "phase": phase,
            "batting_rpo": summary[f"{key}_rpo"],
            "league_batting_rpo": league.get(phase),
            "bowling_econ": summary[f"{key}_econ"],
            "league_bowling_econ": league.get(phase),
        }
        for phase, key in (("Powerplay", "powerplay"), ("Middle", "middle"), ("Death", "death"))
    ]


def _bowling_attack(team: str) -> list[dict[str, Any]]:
    cats = query(
        f"""SELECT bowling_category, sum(CAST(is_legal_ball AS INT)) AS balls,
                   sum({q.RUNS_CONCEDED}) AS runs, sum(CAST(is_bowler_wicket AS INT)) AS wickets
            FROM deliveries WHERE {STD} AND bowling_team = ? AND bowling_category IN ('Pace', 'Spin')
            GROUP BY bowling_category ORDER BY bowling_category""",
        [team],
    )
    total_wk = sum(c["wickets"] for c in cats)
    pace_wk = sum(c["wickets"] for c in cats if c["bowling_category"] == "Pace")
    pace_share = round(100 * pace_wk / total_wk) if total_wk else None
    return [
        {
            "bowling_category": c["bowling_category"],
            "balls": c["balls"],
            "overs": rnd(c["balls"] // 6 + (c["balls"] % 6) / 10, 1),
            "runs": c["runs"],
            "wickets": c["wickets"],
            "economy": _rate(c["runs"], c["balls"]),
            "strike_rate": rnd(c["balls"] / c["wickets"]) if c["wickets"] else None,
            "wicket_share": (pace_share if c["bowling_category"] == "Pace" or pace_share is None
                             else 100 - pace_share),
        }
        for c in cats
    ]


def _head_to_head(team: str) -> list[dict[str, Any]]:
    rows = query(
        f"""SELECT CASE WHEN team1 = ? THEN team2 ELSE team1 END AS opponent,
                   count(*) AS matches,
                   count(*) FILTER (WHERE {DECIDED} AND winner = ?) AS wins,
                   count(*) FILTER (WHERE {DECIDED} AND winner <> ?) AS losses,
                   count(*) FILTER (WHERE result_type = 'tie') AS ties,
                   count(*) FILTER (WHERE result_type = 'no result') AS no_results
            FROM matches WHERE ? IN (team1, team2)
            GROUP BY opponent ORDER BY matches DESC, opponent""",
        [team] * 4,
    )
    for r in rows:
        r["win_pct"] = _pct(r["wins"], r["wins"] + r["losses"])
    return rows


def _top_batters(team: str, limit: int = 10) -> list[dict[str, Any]]:
    rows = query(
        f"""
        WITH f AS (SELECT * FROM deliveries WHERE {STD} AND batting_team = ?),
        b AS (
            SELECT batter_id AS player_id, count(DISTINCT match_id) AS innings, sum(runs_batter) AS runs,
                   sum(CAST(is_batter_ball AS INT)) AS balls,
                   sum(CAST(is_four AS INT)) AS fours, sum(CAST(is_six AS INT)) AS sixes
            FROM f GROUP BY batter_id
        ),
        o AS (SELECT player_out_id AS player_id, count(*) AS dismissals FROM f WHERE {q.OUT_ANY} GROUP BY 1)
        SELECT b.player_id, p.full_name, p.name, b.innings, b.runs, b.balls, coalesce(o.dismissals, 0) AS dismissals,
               round(b.runs::DOUBLE / nullif(o.dismissals, 0), 2) AS average,
               round(100.0 * b.runs / nullif(b.balls, 0), 2) AS strike_rate,
               b.fours, b.sixes
        FROM b LEFT JOIN o USING (player_id) JOIN players p ON p.player_id = b.player_id
        ORDER BY b.runs DESC, b.balls ASC, b.player_id LIMIT ?
        """,
        [team, limit],
    )
    for row in rows:
        row["display_name"] = display_name(row["player_id"], row["full_name"], row.pop("name"))
    return rows


def _top_bowlers(team: str, limit: int = 10) -> list[dict[str, Any]]:
    rows = query(
        f"""
        SELECT a.player_id, p.full_name, p.name, p.bowling_type, a.innings, a.wickets, a.balls,
               (a.balls // 6) + (a.balls % 6) / 10.0 AS overs, a.runs_conceded,
               round(6.0 * a.runs_conceded / nullif(a.balls, 0), 2) AS economy,
               round(a.runs_conceded::DOUBLE / nullif(a.wickets, 0), 2) AS average,
               round(a.balls::DOUBLE / nullif(a.wickets, 0), 2) AS strike_rate
        FROM (
            SELECT bowler_id AS player_id, count(DISTINCT match_id) AS innings,
                   sum(CAST(is_legal_ball AS INT)) AS balls, sum({q.RUNS_CONCEDED}) AS runs_conceded,
                   sum(CAST(is_bowler_wicket AS INT)) AS wickets
            FROM deliveries WHERE {STD} AND bowling_team = ? GROUP BY bowler_id
        ) a JOIN players p ON p.player_id = a.player_id
        ORDER BY a.wickets DESC, economy ASC NULLS LAST, a.player_id LIMIT ?
        """,
        [team, limit],
    )
    for r in rows:
        r["display_name"] = display_name(r["player_id"], r["full_name"], r.pop("name"))
        r["overs"] = rnd(r["overs"], 1)
    return rows


@lru_cache(maxsize=32)
def _power_tier_rows(start: int, end: int, min_matches: int) -> tuple[float | None, list[dict[str, Any]]]:
    rows = query(
        f"""
        WITH league_matches AS (
            SELECT team1, team2, winner, result_type FROM matches WHERE season BETWEEN ? AND ?
        ), team_matches AS (
            SELECT team1 AS team, winner, result_type FROM league_matches
            UNION ALL
            SELECT team2 AS team, winner, result_type FROM league_matches
        ), results AS (
            SELECT team, count(*) AS matches,
                   count(*) FILTER (WHERE {DECIDED} AND winner = team) AS wins,
                   count(*) FILTER (WHERE {DECIDED}) AS decided
            FROM team_matches GROUP BY team
        ), phases AS (
            SELECT batting_team, bowling_team, phase, sum(runs_total) AS runs,
                   sum(is_legal_ball::INT) AS balls
            FROM deliveries WHERE {STD} AND season BETWEEN ? AND ? GROUP BY ALL
        ), batting AS (
            SELECT batting_team AS team, 6.0 * sum(runs) / nullif(sum(balls), 0) AS batting_rpo,
                   6.0 * sum(runs) FILTER (WHERE phase = 'Powerplay')
                       / nullif(sum(balls) FILTER (WHERE phase = 'Powerplay'), 0) AS powerplay_rpo,
                   6.0 * sum(runs) FILTER (WHERE phase = 'Middle')
                       / nullif(sum(balls) FILTER (WHERE phase = 'Middle'), 0) AS middle_rpo,
                   6.0 * sum(runs) FILTER (WHERE phase = 'Death')
                       / nullif(sum(balls) FILTER (WHERE phase = 'Death'), 0) AS death_rpo
            FROM phases GROUP BY team
        ), bowling AS (
            SELECT bowling_team AS team, 6.0 * sum(runs) / nullif(sum(balls), 0) AS bowling_econ,
                   6.0 * sum(runs) FILTER (WHERE phase = 'Powerplay')
                       / nullif(sum(balls) FILTER (WHERE phase = 'Powerplay'), 0) AS powerplay_econ,
                   6.0 * sum(runs) FILTER (WHERE phase = 'Middle')
                       / nullif(sum(balls) FILTER (WHERE phase = 'Middle'), 0) AS middle_econ,
                   6.0 * sum(runs) FILTER (WHERE phase = 'Death')
                       / nullif(sum(balls) FILTER (WHERE phase = 'Death'), 0) AS death_econ
            FROM phases GROUP BY team
        ), league AS (
            SELECT 6.0 * sum(runs) / nullif(sum(balls), 0) AS league_avg_rpo FROM phases
        )
        SELECT *, batting_rpo - league_avg_rpo AS batting_rating, league_avg_rpo - bowling_econ AS bowling_rating,
               batting_rpo - bowling_econ AS net_rpo
        FROM results JOIN batting USING (team) JOIN bowling USING (team) CROSS JOIN league
        WHERE matches >= ? ORDER BY net_rpo DESC, team
        """,
        [start, end, start, end, min_matches],
    )
    league_rpo = rnd(rows[0]["league_avg_rpo"], 4) if rows else None
    teams = []
    for row in rows:
        batting = row["batting_rating"] >= 0
        bowling = row["bowling_rating"] >= 0
        tier = {
            (True, True): "Contender",
            (True, False): "Explosive Batting",
            (False, True): "Bowling Fortress",
            (False, False): "Rebuilding",
        }[batting, bowling]
        short_name = SHORT_NAMES.get(row["team"], "".join(word[0] for word in row["team"].split()))
        teams.append({
            "team": row["team"], "short_name": short_name, "matches": row["matches"],
            "color": TEAM_COLORS.get(short_name, "#64748b"),
            "wins": row["wins"], "win_pct": _pct(row["wins"], row["decided"]), "tier": tier,
            **{key: rnd(row[key], 4) for key in (
                "batting_rpo", "bowling_econ", "net_rpo", "batting_rating", "bowling_rating",
                "powerplay_rpo", "powerplay_econ", "middle_rpo", "middle_econ", "death_rpo", "death_econ",
            )},
        })
    return league_rpo, teams


def _phase_net_rpo(row: dict[str, Any], phase: str) -> float | None:
    bat, bowl = row[f"{phase}_rpo"], row[f"{phase}_econ"]
    return bat - bowl if bat is not None and bowl is not None else None


@lru_cache(maxsize=64)
def team_power_tiers(era: str = "impact_sub", season: int | Literal["latest"] | None = None,
                     cycle: str | None = None) -> dict[str, Any]:
    if era not in ("impact_sub", "all_time"):
        raise ValueError("era must be impact_sub or all_time")
    available_seasons = scalar_list("SELECT DISTINCT season FROM matches WHERE season IS NOT NULL ORDER BY season DESC")
    if season == "latest":
        if not available_seasons:
            raise ValueError("No IPL seasons available")
        season = available_seasons[0]
    min_matches = 1
    champion = None
    previous = {}

    if season is not None:
        if season not in available_seasons:
            raise ValueError(f"No IPL data for season {season}")
        cycle = None
        mode, start, end, label = "season", season, season, f"IPL {season}"
        final = query_one(
            """SELECT winner FROM matches WHERE season = ? AND result_type <> 'no result'
               ORDER BY date DESC, match_id DESC LIMIT 1""",
            [season],
        )
        champion = final["winner"] if final else None
        if season - 1 in available_seasons:
            _, previous_teams = _power_tier_rows(season - 1, season - 1, 1)
            previous = {row["team"]: row for row in previous_teams}
    elif cycle is not None:
        if cycle not in AUCTION_CYCLES:
            raise ValueError(f"Unknown IPL mega auction cycle: {cycle}")
        mode = "cycle"
        start, end, label = AUCTION_CYCLES[cycle]
    else:
        mode = "era"
        start, min_matches = (2023, 1) if era == "impact_sub" else (2008, 20)
        end = available_seasons[0] if available_seasons else start
        year_range = str(start) if end <= start else f"{start}–{end % 100:02d}"
        label = f"Impact Sub {year_range}" if era == "impact_sub" else "All-Time (20+ matches)"

    league_rpo, rows = _power_tier_rows(start, end, min_matches)
    teams = []
    for row in rows:
        prev = previous.get(row["team"])
        prev_net = prev["net_rpo"] if prev else None
        overall_delta = rnd(row["net_rpo"] - prev_net, 4) if row["net_rpo"] is not None and prev_net is not None else None
        deltas = {"overall": overall_delta}
        for phase in ("powerplay", "middle", "death"):
            current_rate = _phase_net_rpo(row, phase)
            prev_rate = _phase_net_rpo(prev, phase) if prev else None
            deltas[phase] = rnd(current_rate - prev_rate, 4) if current_rate is not None and prev_rate is not None else None
        teams.append({
            **row, "is_champion": row["team"] == champion, "prev_net_rpo": prev_net,
            "yoy_net_rpo_delta": overall_delta, "yoy_delta_by_phase": deltas,
        })

    return {
        "era": era, "total": len(teams), "league_avg_rpo": league_rpo, "league_avg_econ": league_rpo, "teams": teams,
        "mode": mode, "window_label": label, "season": season, "cycle": cycle,
        "season_from": start, "season_to": end, "available_seasons": available_seasons, "champion": champion,
        "cycles": [
            {"key": key, "label": cycle_label, "season_from": cycle_start, "season_to": cycle_end}
            for key, (cycle_start, cycle_end, cycle_label) in AUCTION_CYCLES.items()
        ],
    }


@lru_cache(maxsize=32)
def team_detail(team: str) -> dict[str, Any] | None:
    """Full franchise page for a canonical team name (resolve it with ``resolve_team`` first)."""
    summary = _team_rows().get(team)
    if summary is None:
        return None
    jobs = {
        "season_trend": lambda: _season_trend(team),
        "bowling_attack": lambda: _bowling_attack(team),
        "head_to_head": lambda: _head_to_head(team),
        "top_batters": lambda: _top_batters(team),
        "top_bowlers": lambda: _top_bowlers(team),
    }
    futures = {k: q._POOL.submit(fn) for k, fn in jobs.items()}
    res = {k: fut.result() for k, fut in futures.items()}
    try:
        squad = registry.call("moneyball", "get_current_squad", team)
    except ModelUnavailable:
        squad = {}
    return {
        "summary": dict(summary),
        "season_trend": res["season_trend"],
        "phase_profile": _phase_profile(summary),
        "bowling_attack": res["bowling_attack"],
        "head_to_head": res["head_to_head"],
        "top_batters": res["top_batters"],
        "top_bowlers": res["top_bowlers"],
        "current_squad_season": squad.get("season"),
        "current_squad": [
            player | {"is_wicketkeeper": player["is_keeper"]}
            for player in squad.get("current_squad", [])
        ],
        **{field: squad.get(field) for field in (
            "roster_context", "purse_remaining_cr", "slots_remaining", "overseas_slots_remaining",
            "retained_count", "mentor", "captain_id",
        )},
        "notable_trades": squad.get("notable_trades", []),
        "notable_releases": squad.get("notable_releases", []),
    }
