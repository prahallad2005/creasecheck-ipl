"""The match archive and regulation scorecards from Cricsheet deliveries."""

from __future__ import annotations

from typing import Any

from .db import query, query_one
from .queries import OUT_ANY, STD, Filters, stage_predicate

MATCH_FROM = "FROM matches m LEFT JOIN match_stages s USING (match_id)"
MATCH_FIELDS = """
    m.match_id, m.date, m.season, coalesce(s.stage, 'League') AS stage,
    coalesce(s.is_playoff, false) AS is_playoff, m.venue_canonical, m.city, m.team1, m.team2,
    m.innings1_team, m.innings1_runs, m.innings1_wickets, m.innings2_team, m.innings2_runs, m.innings2_wickets,
    m.winner, m.result_type, m.result_margin, m.toss_winner, m.toss_decision, m.player_of_match, m.is_super_over
"""


def archive(
    *, season: int | None = None, season_from: int | None = None, season_to: int | None = None,
    team: str | None = None, ground: str | None = None, stage: str | None = None,
    search: str | None = None, limit: int = 40, offset: int = 0,
) -> dict[str, Any]:
    filters = Filters.build(season_from=season_from, season_to=season_to, team=team, ground=ground, stage=stage)
    clauses, params = [], []
    for condition, value in (
        ("m.season = ?", season), ("m.season >= ?", filters.season_from), ("m.season <= ?", filters.season_to),
        ("lower(m.venue_canonical) = lower(?)", filters.ground),
        ("lower(?) IN (lower(m.team1), lower(m.team2))", filters.team),
    ):
        if value is not None:
            clauses.append(condition)
            params.append(value)
    if filters.stage:
        clauses.append(stage_predicate("m.match_id", filters.stage))
    if search and search.strip():
        clauses.append("""contains(lower(concat_ws(' ', m.team1, m.team2, m.venue_canonical,
                             m.venue_raw, m.city, m.player_of_match, m.date::VARCHAR)), ?)""")
        params.append(search.strip().lower())
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    total = query_one(f"SELECT count(*) AS total FROM matches m {where}", params)["total"]
    limit = max(1, min(limit, 100))
    matches = query(f"""
        SELECT {MATCH_FIELDS} {MATCH_FROM} {where}
        ORDER BY m.date DESC, m.match_id DESC LIMIT ? OFFSET ?
    """, [*params, limit, offset])
    return {"total": total, "offset": offset, "limit": limit, "matches": matches}


def _result_text(match: dict[str, Any]) -> str:
    winner, result, margin = match["winner"], match["result_type"], match["result_margin"]
    if match["is_super_over"]:
        return f"Super Over — {winner} won" if winner else "Super Over — match tied"
    if result == "tie":
        return "Match tied"
    if result == "no result":
        return "No result"
    if winner and result in ("runs", "wickets") and margin is not None:
        unit = result[:-1] if margin == 1 else result
        return f"{winner} won by {margin} {unit}"
    return f"{winner} won" if winner else "Result unavailable"


REGULATION = f"WITH d AS (SELECT * FROM deliveries WHERE match_id = ? AND {STD})"
TOTALS = f"""
    SELECT innings AS innings_num, any_value(batting_team) AS batting_team, any_value(bowling_team) AS bowling_team,
           sum(runs_total) AS runs, count(*) FILTER (WHERE {OUT_ANY}) AS wickets,
           count(*) FILTER (WHERE is_legal_ball) AS legal_balls,
           round(6.0 * runs / nullif(legal_balls, 0), 2) AS run_rate,
           sum(runs_extras) AS total,
           coalesce(sum(runs_conceded - runs_batter) FILTER (WHERE is_wide), 0) AS wides,
           coalesce(sum(runs_conceded - runs_batter) FILTER (WHERE is_noball), 0) AS noballs,
           coalesce(sum(runs_extras) FILTER (WHERE extras_type = 'byes'), 0) AS byes,
           coalesce(sum(runs_extras) FILTER (WHERE extras_type = 'legbyes'), 0) AS legbyes,
           coalesce(sum(runs_extras) FILTER (WHERE extras_type = 'penalty'), 0) AS penalty
    FROM d GROUP BY innings ORDER BY innings
"""

BATTING = f"""
    , balls AS (
        SELECT *, (over_num, ball_in_over) AS position
        FROM d
    ), appearances AS (
        SELECT innings, batter_id AS player_id, batter AS name,
               (over_num, ball_in_over, 0) AS appearance, position
        FROM balls
        UNION ALL
        SELECT innings, non_striker_id, non_striker, (over_num, ball_in_over, 1), position FROM balls
    ), participants AS (
        SELECT innings, player_id, arg_min(name, appearance) AS name,
               min(appearance) AS entry_order, max(position) AS last_seen
        FROM appearances GROUP BY innings, player_id
    ), batting AS (
        SELECT innings, batter_id AS player_id, sum(runs_batter) AS runs,
               count(*) FILTER (WHERE is_batter_ball) AS balls,
               count(*) FILTER (WHERE is_batter_ball AND runs_batter = 0) AS dots,
               count(*) FILTER (WHERE is_four) AS fours, count(*) FILTER (WHERE is_six) AS sixes
        FROM d GROUP BY innings, batter_id
    ), dismissal AS (
        SELECT innings, player_out_id AS player_id, wicket_kind, is_bowler_wicket,
               bowler_id, bowler, position, ({OUT_ANY}) AS is_out
        FROM balls WHERE player_out_id IS NOT NULL
        QUALIFY row_number() OVER (PARTITION BY innings, player_out_id ORDER BY is_out DESC, position DESC) = 1
    )
    SELECT a.innings AS innings_num, a.player_id, a.name, coalesce(p.full_name, a.name) AS full_name,
           coalesce(p.batting_hand, 'Unknown') AS batting_hand,
           coalesce(b.runs, 0) AS runs, coalesce(b.balls, 0) AS balls,
           coalesce(b.fours, 0) AS fours, coalesce(b.sixes, 0) AS sixes,
           round(100.0 * b.runs / nullif(b.balls, 0), 2) AS strike_rate,
           round(100.0 * b.dots / nullif(b.balls, 0), 2) AS dot_pct, coalesce(b.dots, 0) AS dots,
           NOT coalesce(o.is_out, false) AS not_out,
           CASE WHEN o.is_out OR o.position >= a.last_seen THEN o.wicket_kind END AS wicket_kind,
           CASE WHEN o.is_bowler_wicket THEN coalesce(bp.full_name, o.bowler) END AS bowler_name,
           a.entry_order[1] + 1 AS entry_over
    FROM participants a LEFT JOIN batting b USING (innings, player_id)
    LEFT JOIN dismissal o USING (innings, player_id)
    LEFT JOIN players p ON p.player_id = a.player_id
    LEFT JOIN players bp ON bp.player_id = o.bowler_id
    ORDER BY a.innings, a.entry_order, a.player_id
"""

BOWLING = """
    , overs AS (
        SELECT innings, bowler_id, over_num, arg_min(bowler, ball_in_over) AS name,
               any_value(bowling_type) AS bowling_type, min(ball_in_over) AS first_ball,
               count(*) FILTER (WHERE is_legal_ball) AS legal_balls, sum(runs_conceded) AS runs,
               count(*) FILTER (WHERE is_bowler_wicket) AS wickets,
               count(*) FILTER (WHERE is_legal_ball AND runs_batter = 0) AS dots,
               count(*) FILTER (WHERE is_four) AS fours, count(*) FILTER (WHERE is_six) AS sixes,
               count(*) FILTER (WHERE is_wide) AS wides, count(*) FILTER (WHERE is_noball) AS noballs
        FROM d GROUP BY innings, bowler_id, over_num
    ), spells AS (
        SELECT innings, bowler_id AS player_id, arg_min(name, (over_num, first_ball)) AS name,
               any_value(bowling_type) AS bowling_type, min((over_num, first_ball)) AS appearance,
               sum(legal_balls) AS legal_balls, count(*) FILTER (WHERE legal_balls = 6 AND runs = 0) AS maidens,
               sum(runs) AS runs, sum(wickets) AS wickets, sum(dots) AS dots,
               sum(fours) AS fours, sum(sixes) AS sixes, sum(wides) AS wides, sum(noballs) AS noballs
        FROM overs GROUP BY innings, bowler_id
    )
    SELECT s.innings AS innings_num, s.player_id, s.name, coalesce(p.full_name, s.name) AS full_name,
           s.bowling_type, s.legal_balls, s.maidens, s.runs, s.wickets,
           round(6.0 * s.runs / nullif(s.legal_balls, 0), 2) AS economy,
           s.dots, s.fours, s.sixes, s.wides, s.noballs
    FROM spells s LEFT JOIN players p USING (player_id)
    ORDER BY s.innings, s.appearance, s.player_id
"""

FALL_OF_WICKETS = f"""
    SELECT d.innings AS innings_num, team_wickets_before + 1 AS wicket_num,
           team_runs_before + runs_total AS score,
           over_num || '.' || (legal_ball_num - 6 * over_num) AS over,
           player_out_id AS batter_id, coalesce(p.full_name, player_out) AS batter_name,
           wicket_kind, CASE WHEN is_bowler_wicket THEN coalesce(bp.full_name, bowler) END AS bowler_name
    FROM d LEFT JOIN players p ON p.player_id = d.player_out_id
    LEFT JOIN players bp ON bp.player_id = d.bowler_id
    WHERE {OUT_ANY} ORDER BY d.innings, wicket_num
"""

PARTNERSHIPS = """
    , stands AS (
        SELECT innings, team_wickets_before + 1 AS wicket_num,
               first(batter_id ORDER BY over_num, ball_in_over) AS batter1_id,
               first(batter ORDER BY over_num, ball_in_over) AS batter1,
               first(non_striker_id ORDER BY over_num, ball_in_over) AS batter2_id,
               first(non_striker ORDER BY over_num, ball_in_over) AS batter2,
               sum(runs_total) AS runs, count(*) FILTER (WHERE is_legal_ball) AS balls,
               min(team_runs_before) AS start_score, max(team_runs_before + runs_total) AS end_score
        FROM d GROUP BY innings, team_wickets_before
    )
    SELECT s.innings AS innings_num, wicket_num, batter1_id, coalesce(p1.full_name, batter1) AS batter1_name,
           batter2_id, coalesce(p2.full_name, batter2) AS batter2_name, runs, balls,
           round(6.0 * runs / nullif(balls, 0), 2) AS run_rate, start_score, end_score
    FROM stands s LEFT JOIN players p1 ON p1.player_id = s.batter1_id
    LEFT JOIN players p2 ON p2.player_id = s.batter2_id ORDER BY s.innings, wicket_num
"""

OVERS = f"""
    , per_over AS (
        SELECT d.innings, over_num + 1 AS over, sum(runs_total) AS runs,
               count(*) FILTER (WHERE is_legal_ball) AS balls, count(*) FILTER (WHERE {OUT_ANY}) AS wickets,
               first(bowler_id ORDER BY ball_in_over) AS bowler_id,
               first(bowler ORDER BY ball_in_over) AS bowler,
               coalesce(list(coalesce(p.full_name, player_out) ORDER BY ball_in_over)
                        FILTER (WHERE {OUT_ANY}), []) AS wicket_batters
        FROM d LEFT JOIN players p ON p.player_id = d.player_out_id GROUP BY d.innings, over_num
    )
    SELECT innings AS innings_num, over, runs, sum(runs) OVER overs AS cumulative_runs,
           wickets, sum(wickets) OVER overs AS cumulative_wickets,
           round(6.0 * sum(runs) OVER overs / nullif(sum(balls) OVER overs, 0), 2) AS run_rate,
           bowler_id, coalesce(p.full_name, bowler) AS bowler_name, wicket_batters
    FROM per_over LEFT JOIN players p ON p.player_id = per_over.bowler_id
    WINDOW overs AS (PARTITION BY innings ORDER BY over ROWS UNBOUNDED PRECEDING)
    ORDER BY innings, over
"""

PHASES = f"""
    SELECT innings AS innings_num, phase, sum(runs_total) AS runs, count(*) FILTER (WHERE {OUT_ANY}) AS wickets,
           count(*) FILTER (WHERE is_legal_ball) AS legal_balls,
           round(6.0 * runs / nullif(legal_balls, 0), 2) AS run_rate,
           count(*) FILTER (WHERE is_four) AS fours, count(*) FILTER (WHERE is_six) AS sixes,
           count(*) FILTER (WHERE is_dot) AS dots
    FROM d GROUP BY innings, phase ORDER BY innings, min(over_num)
"""


def _overs(legal_balls: int) -> str:
    whole, remainder = divmod(legal_balls, 6)
    return f"{whole}.{remainder}"


def _dismissal_text(row: dict[str, Any]) -> str:
    kind, bowler = row["wicket_kind"], row["bowler_name"]
    if not kind:
        return "not out"
    if not bowler:
        return kind
    if kind == "caught and bowled":
        return f"c & b {bowler}"
    if kind == "bowled":
        return f"b {bowler}"
    return f"{kind} b {bowler}"


def _worm(innings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_innings = {inn["innings_num"]: {row["over"]: row for row in inn["overs_summary"]} for inn in innings}
    result = []
    for over in range(1, 21):
        point = {"over": over}
        for number in (1, 2):
            row = by_innings.get(number, {}).get(over, {})
            point.update({
                f"inn{number}_runs": row.get("cumulative_runs"),
                f"inn{number}_wickets": row.get("cumulative_wickets"),
                f"inn{number}_over_runs": row.get("runs"),
            })
        result.append(point)
    return result


def scorecard(match_id: str) -> dict[str, Any] | None:
    match = query_one(f"SELECT {MATCH_FIELDS} {MATCH_FROM} WHERE m.match_id = ?", [match_id])
    if match is None:
        return None
    match["result_text"] = _result_text(match)
    innings = query(f"{REGULATION} {TOTALS}", [match_id])
    innings_by_number = {row["innings_num"]: row for row in innings}
    sections = {
        "batting": BATTING, "fall_of_wickets": FALL_OF_WICKETS, "bowling": BOWLING,
        "partnerships": PARTNERSHIPS, "overs_summary": OVERS, "phases": PHASES,
    }
    for row in innings:
        row["overs"] = _overs(row["legal_balls"])
        extras = {field: row.pop(field) for field in ("total", "wides", "noballs", "byes", "legbyes", "penalty")}
        # The source stores one extras type per ball. Mixed deliveries may
        # leave uncharged runs whose exact secondary type is unavailable.
        unclassified = extras["total"] - sum(value for key, value in extras.items() if key != "total")
        if unclassified:
            extras["unclassified"] = unclassified
        row["extras"] = extras
        row["did_not_bat"] = []
        row.update({name: [] for name in sections})
    for name, sql in sections.items():
        for row in query(f"{REGULATION} {sql}", [match_id]):
            number = row.pop("innings_num")
            if name == "batting":
                row["dismissal_text"] = _dismissal_text(row)
            if name in ("bowling", "phases"):
                row["overs"] = _overs(row["legal_balls"])
            innings_by_number[number][name].append(row)

    response = {"match": match, "innings": innings, "worm": _worm(innings), "has_super_over": match["is_super_over"]}
    if match["is_super_over"]:
        extra_innings = query(f"""
            SELECT innings AS innings_num, any_value(batting_team) AS batting_team,
                   any_value(bowling_team) AS bowling_team, sum(runs_total) AS runs,
                   count(*) FILTER (WHERE is_legal_ball) AS legal_balls,
                   count(*) FILTER (WHERE {OUT_ANY}) AS wickets
            FROM deliveries WHERE match_id = ? AND is_super_over GROUP BY innings ORDER BY innings
        """, [match_id])
        for row in extra_innings:
            row["overs"] = _overs(row["legal_balls"])
        response["super_over_summary"] = extra_innings
    return response
