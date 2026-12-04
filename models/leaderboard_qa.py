"""Translate open-ended IPL questions into scoped, reproducible leaderboards."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .common import BATTING_ORDER_CTES, connect
from .delivery_filters import (
    BOWLING_GROUPS, DECORATIVE_WORDS, MATCHUP, PLAYER_FILTER_COLUMNS, applied_filter_chips, bowling_mentions,
    detect_residual_unsupported_qualifier, mask_delivery_filters, metadata_predicate, player_filters,
)


@dataclass(frozen=True)
class Metric:
    label: str
    unit: str
    sql: str
    count: bool = False
    lower_is_better: bool = False


METRICS = {
    "strike_rate": Metric("Strike rate", "", "100.0 * runs / nullif(balls, 0)"),
    "runs": Metric("Runs", "runs", "runs", count=True),
    "average": Metric("Batting average", "", "1.0 * runs / nullif(outs, 0)"),
    "sixes": Metric("Sixes", "sixes", "sixes", count=True),
    "fours": Metric("Fours", "fours", "fours", count=True),
    "boundaries": Metric("Boundaries", "boundaries", "fours + sixes", count=True),
    "boundary_pct": Metric("Boundary balls", "%", "100.0 * (fours + sixes) / nullif(balls, 0)"),
    "dot_pct": Metric("Dot balls", "%", "100.0 * dots / nullif(balls, 0)"),
    "wickets": Metric("Wickets", "wickets", "outs", count=True),
    "dismissals": Metric("Dismissals", "dismissals", "outs", count=True),
    "economy": Metric("Economy", "rpo", "6.0 * runs / nullif(balls, 0)", lower_is_better=True),
    "bowling_sr": Metric("Bowling strike rate", "balls/wicket", "1.0 * balls / nullif(outs, 0)", lower_is_better=True),
    "bowling_avg": Metric("Bowling average", "runs/wicket", "1.0 * runs / nullif(outs, 0)", lower_is_better=True),
    "win_pct": Metric("Win percentage", "%", "100.0 * wins / nullif(matches, 0)"),
    "wins": Metric("Wins", "wins", "wins", count=True),
    "run_rate": Metric("Run rate", "rpo", "6.0 * runs / nullif(balls, 0)"),
    "chase_win_pct": Metric("Chase win percentage", "%", "100.0 * wins / nullif(matches, 0)"),
    "spin_econ": Metric("Spin economy", "rpo", "6.0 * runs / nullif(balls, 0)", lower_is_better=True),
    "pace_econ": Metric("Pace economy", "rpo", "6.0 * runs / nullif(balls, 0)", lower_is_better=True),
}
_QUESTION = re.compile(r"^\s*(?:who(?:'s)?|which|what (?:player|batter|bowler|team|franchise|ground|venue|stadium))\b", re.I)
_SHORT_RANKING = re.compile(r"^\s*(?:the\s+)?(?:top|best|highest|most|lowest|worst|fastest|slowest|leading)\b", re.I)
_BATTING_ORDER = re.compile(r"\b(?:openers?|finishers?)\b", re.I)
_THRESHOLD = re.compile(r"(?:\b(?:min(?:imum)?(?: of)?|at least|with)\s+|>=\s*)(\d+)\s+(?:legal\s+)?(?:balls|deliveries)\b"
                        r"|\b(\d+)\s*\+\s*(?:balls|deliveries)\b", re.I)
_MATCH_METRICS = {"wins", "win_pct", "chase_win_pct"}
_BOWLING_METRICS = {"economy", "wickets", "dismissals", "bowling_sr", "bowling_avg"}


def _question_metric(text: str) -> tuple[str, str] | None:
    text = " ".join(DECORATIVE_WORDS.sub("", text.lower().replace("’", "'")).split())
    leading_style = next(bowling_mentions(text), None)
    style_first = leading_style and leading_style[0].start() == 0 and _SHORT_RANKING.match(text[leading_style[0].end():])
    if not (_QUESTION.match(text) or _SHORT_RANKING.match(text) or style_first):
        return None
    subject = re.match(r"^\s*(?:which|what)\s+(?:ipl\s+)?(team|franchise|ground|venue|stadium)\b", text)
    if subject:
        kind = "team" if subject[1] in {"team", "franchise"} else "ground"
        if kind == "team" and re.search(r"\b(?:most|fewest) (?:chase )?wins\b", text):
            return kind, "wins"
        patterns = {
            "spin_econ": r"\bspin\w*\b.*\beconom|\beconom\w*\b.*\bspin\w*\b",
            "pace_econ": r"\b(?:pace|seam)\w*\b.*\beconom|\beconom\w*\b.*\b(?:pace|seam)\w*\b",
            "chase_win_pct": (r"\b(?:chas(?:e|es|ing)|defend(?:s|ing)?)\b" if kind == "ground"
                              else r"\bchas\w*.*\b(?:win|best|better)\b|\b(?:win\w*|best)\b.*\bchas\w*|\bsuccessful chases\b"),
            "win_pct": r"win(?:ning)? (?:percent(?:age)?|%|rate|ratio)",
            "wins": r"\b(?:won|wins)\b",
            "run_rate": r"\b(?:run rate|scoring|scor\w*|runs)\b",
        }
        if kind == "team" and re.search(r"\b(?:run rate|scoring rate)\b", text):
            return kind, "run_rate"
        metric = next((key for key, pattern in patterns.items() if re.search(pattern, text)), None)
        return (kind, metric) if metric else None

    # These are ranked aggregates. A named subject in a declarative claim is handled by ClaimVerifier.
    patterns = {
        "dismissals": r"\b(?:dismiss(?:ed|es|als?)|gets?\b.*\bout)\b",
        "economy": r"\b(?:economy|economical|expensive|econ)\b",
        "bowling_sr": r"\b(?:bowling strike rate|balls per wicket)\b",
        "bowling_avg": r"\b(?:bowling average|runs per wicket)\b",
        "wickets": r"\b(?:wickets|wicket[ -]takers?)\b",
        "boundary_pct": r"\b(?:boundary|boundaries)\s*(?:percentage|pct|rate|%)|\b(?:percentage|pct) of boundar",
        "dot_pct": r"\b(?:dot[ -]balls?|dots)(?:\s*(?:percentage|pct|rate|%))?\b|\b(?:percentage|pct) of dot",
        "strike_rate": r"\b(?:strike[ -]rates?|sr|strikes?|scor\w* fastest|scor\w* slowest|fastest scorers?)\b",
        "average": r"\baverag(?:e|es|ing)\b",
        "sixes": r"\bsixes\b",
        "fours": r"\bfours\b",
        "boundaries": r"\bboundaries\b",
        "runs": r"\b(?:runs|run[ -]scorers?)\b",
    }
    metric = next((key for key, pattern in patterns.items() if re.search(pattern, text)), None)
    subject_phrase = MATCHUP.split(text, maxsplit=1)[0]
    has_bowling_style = next(bowling_mentions(subject_phrase), None) is not None
    if metric is None and re.search(r"\b(?:best|top|leading)\b", subject_phrase):
        if has_bowling_style or re.search(r"\b(?:bowlers?|part[- ]timers?)\b", subject_phrase):
            metric = "economy"
        elif _BATTING_ORDER.search(subject_phrase) or re.search(
            r"\b(?:batters?|batsm[ae]n|hitters?|wicket[- ]?keepers?|keepers?|wks?)\b", subject_phrase
        ):
            metric = "strike_rate"
    if metric is None and re.match(r"^\s*fastest\b", text):
        metric = "strike_rate"
    if metric is None:
        return None
    bowler = metric in _BOWLING_METRICS or has_bowling_style or bool(re.search(
        r"\b(?:bowlers?|bowling|bowled)\b", subject_phrase))
    if bowler:
        metric = {"strike_rate": "bowling_sr", "average": "bowling_avg"}.get(metric, metric)
    elif re.search(r"\b(?:left|right)[ -]?hand\w*\b", text) and metric == "dot_pct":
        bowler = True
    return ("bowler" if bowler else "batter", metric)


def is_open_leaderboard_question(text: str) -> bool:
    return _question_metric(text) is not None


def parse_open_question(text: str, verifier=None) -> dict | None:
    if (identity := _question_metric(text)) is None:
        return None
    subject, metric = identity
    if verifier is None:
        from .entity_resolver import _directory, extract_entities, mask_entity_mentions

        entities = extract_entities(text)
        entity_mask = mask_entity_mentions(text)
        archive = _directory()
        masked = mask_delivery_filters(entity_mask, archive.first_season, archive.last_season, extra_patterns=(_THRESHOLD,))
        parsed = {"players": [p["player_id"] for p in entities["players"]], "ground": next(iter(entities["grounds"]), None),
                  "bowling": [entities["bowling_type"] or entities["bowling_category"]], "phase": entities["phase"],
                  "hand": entities["batter_hand"], "innings": entities["innings"],
                  "seasons": (entities["season_from"], entities["season_to"]),
                  "unsupported_filter": detect_residual_unsupported_qualifier(text, masked, entity_mask=entity_mask)}
    else:
        parsed = verifier.parse(text, bowler_subject=subject == "bowler",
                                ranking_mask=(_THRESHOLD.pattern, r"^\s*top\s+\d+\b", _BATTING_ORDER.pattern))

    from .claim_verifier import ClaimVerifier, FINAL_WORD, OTHER_PLAYOFF_WORDS, PLAYOFF_WORDS, TEAM_ALIAS_LIST

    phrase = text.casefold().replace("’", "'")
    order = _BATTING_ORDER.search(MATCHUP.split(phrase, maxsplit=1)[0]) if subject == "batter" else None
    openers = bool(order and order[0].startswith("opener"))
    phase = parsed["phase"] or ("Death" if order and not openers else None)
    if len(parsed["players"]) >= 2 and ClaimVerifier._PLAYER_ORDER.search(phrase):
        return None
    ranking = _THRESHOLD.sub(" ", phrase)
    low = re.search(r"\b(?:lowest|least|fewest|slowest|smallest)\b", ranking)
    high = re.search(r"\b(?:highest|fastest|largest|most expensive)\b", ranking)
    bad = re.search(r"\b(?:worst|most expensive)\b", ranking)
    default_low = METRICS[metric].lower_is_better or (metric == "dot_pct" and subject == "batter")
    ascending = bool(low) if low or high else default_low != bool(bad)
    if metric == "chase_win_pct" and re.search(r"\bdefend\w*\b", phrase):
        ascending = not ascending

    seasons = parsed["seasons"]
    if seasons == (None, None):
        seasons = None
    stage = ("final" if FINAL_WORD.search(phrase) and not OTHER_PLAYOFF_WORDS.search(phrase)
             else "playoffs" if PLAYOFF_WORDS.search(phrase) else None)
    threshold = _THRESHOLD.search(phrase)

    def team_after(preposition):
        return next((team for alias, team in TEAM_ALIAS_LIST if re.search(
            rf"\b(?:{preposition})\s+(?:the\s+)?{re.escape(alias)}(?![\w-])", phrase)), None)

    opponent = next(iter(parsed["players"]), None)
    style = next(iter(parsed["bowling"]), None)
    if style is None and metric in {"spin_econ", "pace_econ"}:
        style = "Spin" if metric == "spin_econ" else "Pace"
    innings = 2 if re.search(r"\b(?:chas(?:e|es|ing)|batting second)\b", phrase) else parsed["innings"]
    if metric == "chase_win_pct" and re.search(r"\bdefend\w*\b", phrase):
        innings = 2
    if verifier is not None:
        metadata = {key: parsed[key] for key in PLAYER_FILTER_COLUMNS if key in parsed}
    else:
        team_names = [alias for alias, _ in TEAM_ALIAS_LIST if " " in alias]
        subjects = re.sub(r"\b(?:" + "|".join(map(re.escape, team_names)) + r")\b", "", phrase)
        metadata, _, _ = player_filters(subjects, bowler_subject=subject == "bowler")
    problem = parsed.get("unsupported_filter")
    team = team_after("for")
    opposition = team_after(r"against|versus|vs\.?|facing|off")
    if unbound_team := next((value for value in parsed.get("teams", ()) if value not in {team, opposition}), None):
        problem = problem or (unbound_team, "use 'for' or 'against' to apply a team filter")
    if subject in {"team", "ground"} and metadata:
        problem = problem or (next(iter(metadata.values())), "player metadata cannot be applied to this leaderboard")
    if subject in {"ground", "team"} and parsed["players"] and MATCHUP.search(phrase):
        name = verifier._short(opponent) if verifier is not None else opponent
        problem = problem or (name, "a player matchup cannot be applied to this leaderboard")
    if subject in {"batter", "bowler"} and opponent and not MATCHUP.search(phrase) and metric != "dismissals":
        name = verifier._short(opponent) if verifier is not None else opponent
        problem = problem or (name, "name the player after 'against' to rank a matchup")
    if len(parsed["players"]) > 1:
        name = verifier._short(parsed["players"][1]) if verifier is not None else parsed["players"][1]
        problem = problem or (name, "the Desk can rank against one named opponent at a time")
    return dict(subject_type=subject, metric_key=metric, ascending=ascending,
                vs_bowler_id=opponent if subject == "batter" else None,
                vs_batter_id=opponent if subject == "bowler" else None,
                bowling_type=style, batter_hand=parsed["hand"], phase=phase, ground=parsed["ground"],
                innings=innings, stage=stage, seasons=seasons, team=team, opposition=opposition,
                min_balls=max(1, int(threshold[1] or threshold[2])) if threshold else None,
                limit=min(50, max(1, int(top[1]))) if (top := re.match(r"\s*top\s+(\d+)\b", phrase)) else 8,
                **({"openers": True} if openers else {}),
                **metadata, **({"unsupported_filter": problem} if verifier is not None or problem else {}))


def _qualify(question: dict, override: int | None) -> tuple[int, str, list[int]]:
    metric = question["metric_key"]
    specific = question["vs_bowler_id"] or question["vs_batter_id"]
    seasons = question["seasons"]
    single_season = seasons and seasons[0] == seasons[1]
    if metric in _MATCH_METRICS and override is None and question["min_balls"] is None:
        return (1 if metric == "wins" else 5 if single_season or question["stage"] else 10), "matches", []
    if specific:
        default, options = 30, [20, 30, 50, 100]
    elif single_season or question["stage"]:
        default = 100 if single_season and question["subject_type"] == "batter" and not question["stage"] else 60
        options = [30, 60, 100, 200]
    else:
        default, options = 250, [100, 250, 500, 1000]
    if METRICS[metric].count:
        default = 1
    threshold = override or question["min_balls"] or default
    return threshold, "balls", sorted(set([threshold, *options]))


def _metadata_conditions(question: dict, side: str, id_column: str) -> tuple[list[str], list]:
    conditions, params = [], []
    for kind, field in (("role", "playing_role"), ("country", "country")):
        key = f"{side}_{kind}"
        if label := question.get(key):
            test, values = metadata_predicate(key, label)
            operator = "NOT IN" if test == "outside" else "IN"
            conditions.append(f"{id_column} IN (SELECT player_id FROM players WHERE {field} {operator} (SELECT unnest(?)))")
            params.append(list(values))
    return conditions, params


def _delivery_scope(question: dict) -> tuple[str, list]:
    conditions, params = ["NOT d.is_super_over", "d.innings IN (1, 2)"], []

    def add(sql, value):
        if value is not None:
            conditions.append(sql)
            params.append(value)

    add("d.bowler_id = ?", question["vs_bowler_id"])
    add("d.batter_id = ?", question["vs_batter_id"])
    for side in ("bowler", "batter"):
        # For batting leaderboards, apply batter metadata after dismissals are attributed to the player out.
        if side == "batter" and question["subject_type"] == "batter":
            continue
        scope, values = _metadata_conditions(question, side, f"d.{side}_id")
        conditions.extend(scope)
        params.extend(values)
    style = question["bowling_type"]
    if types := BOWLING_GROUPS.get(style):
        add("d.bowling_type IN (SELECT unnest(?))", list(types))
    else:
        add("d.bowling_category = ?" if style in {"Pace", "Spin"} else "d.bowling_type = ?", style)
    add("d.batter_hand = ?", question["batter_hand"])
    add("d.phase = ?", question["phase"])
    add("d.venue_canonical = ?", question["ground"])
    add("d.venue_canonical IN (SELECT unnest(?))", question.get("grounds"))
    add("d.innings = ?", question["innings"])
    start, stop = question["seasons"] or (None, None)
    add("d.season >= ?", start)
    add("d.season <= ?", stop)
    if question["stage"] == "playoffs":
        conditions.append("d.match_id IN (SELECT match_id FROM match_stages WHERE is_playoff)")
    elif question["stage"] == "final":
        conditions.append("d.match_id IN (SELECT match_id FROM match_stages WHERE stage = 'Final')")
    if question["metric_key"] not in _MATCH_METRICS:
        bowling = question["subject_type"] == "bowler"
        add("d.bowling_team = ?" if bowling else "d.batting_team = ?", question["team"])
        add("d.batting_team = ?" if bowling else "d.bowling_team = ?", question["opposition"])
    return " AND ".join(conditions), params


_AGGREGATES = """
    coalesce(sum(runs), 0) AS runs, coalesce(sum(balls), 0)::BIGINT AS balls,
    coalesce(sum(outs), 0)::BIGINT AS outs, coalesce(sum(dots), 0) AS dots,
    coalesce(sum(fours), 0) AS fours, coalesce(sum(sixes), 0) AS sixes,
    coalesce(sum(wins), 0) AS wins, count(DISTINCT match_id) AS matches
"""


def _observations(question: dict) -> str:
    subject, metric = question["subject_type"], question["metric_key"]
    if metric in _MATCH_METRICS:
        side = "m.innings2_team" if metric == "chase_win_pct" or question["innings"] == 2 else "m.innings1_team"
        if subject == "ground":
            teams = f"CROSS JOIN LATERAL (SELECT {side} AS team, NULL::VARCHAR AS opposition) t"
            key = "m.venue_canonical"
        else:
            teams = "CROSS JOIN LATERAL (VALUES (m.team1, m.team2), (m.team2, m.team1)) t(team, opposition)"
            key = "t.team"
        side_scope = f"AND t.team = {side}" if metric == "chase_win_pct" or question["innings"] else ""
        return f"""
            SELECT {key} AS id, m.match_id, sum(d.runs_total) AS runs, count(*) FILTER (WHERE d.is_legal_ball) AS balls,
                   0 AS outs, 0 AS dots, 0 AS fours, 0 AS sixes, (t.team = m.winner)::INT AS wins
            FROM matches m {teams} JOIN scoped d ON m.match_id = d.match_id
            WHERE m.winner IS NOT NULL {side_scope}
              AND (? IS NULL OR ? IN (t.team, m.team1, m.team2) AND (? = t.team OR t.opposition IS NULL))
              AND (? IS NULL OR ? = t.opposition OR (t.opposition IS NULL AND ? IN (m.team1, m.team2)))
            GROUP BY ALL
        """
    bowling = subject == "bowler" or metric in {"spin_econ", "pace_econ"}
    key = {"batter": "batter_id", "bowler": "bowler_id", "ground": "venue_canonical", "team": "batting_team"}[subject]
    balls = "is_batter_ball" if subject == "batter" else "is_legal_ball"
    runs = "runs_conceded" if bowling else "runs_batter" if subject == "batter" else "runs_total"
    attributed_outs = subject == "batter" and question["vs_bowler_id"] is None
    def batting_position(player_field):
        return f"""EXISTS (SELECT 1 FROM batting_order b
            WHERE b.match_id = scoped.match_id AND b.innings = scoped.innings
              AND b.player_id = scoped.{player_field} AND b.bat_pos <= 2)""" if question.get("openers") else "TRUE"

    outs = "0" if attributed_outs else "is_bowler_wicket::INT" if bowling or subject == "batter" else "(player_out_id IS NOT NULL AND wicket_kind NOT IN ('retired hurt', 'retired not out'))::INT"
    sql = f"""
        SELECT {key} AS id, match_id, {runs} AS runs, {balls}::INT AS balls, {outs} AS outs,
               (is_dot AND {balls})::INT AS dots, is_four::INT AS fours, is_six::INT AS sixes, 0 AS wins
        FROM scoped WHERE {batting_position(key)}
    """
    if attributed_outs:
        sql += f"""
            UNION ALL
            SELECT player_out_id, match_id, 0, 0, 1, 0, 0, 0, 0
            FROM scoped WHERE player_out_id IS NOT NULL AND wicket_kind NOT IN ('retired hurt', 'retired not out')
              AND {batting_position("player_out_id")}
        """
    return sql


def _statsguru_query(question: dict, minimum: int, sample_unit: str, opponent: str | None) -> dict | None:
    if question.get("openers") or any(question.get(key) for key in PLAYER_FILTER_COLUMNS):
        return None
    subject = question["subject_type"]
    sort = {"bowling_sr": "strike_rate", "bowling_avg": "average", "dismissals": "wickets",
            "chase_win_pct": "win_pct", "spin_econ": "economy", "pace_econ": "economy"}
    ground_bowling = question["metric_key"] in {"spin_econ", "pace_econ"}
    start, stop = question["seasons"] or (None, None)
    style = question["bowling_type"]
    if style in BOWLING_GROUPS and style != "Left-arm Spin":
        return None
    params = dict(discipline="bowling" if subject == "bowler" or ground_bowling else "batting" if subject == "batter" else "team",
                  group_by={"ground": "ground", "team": "team"}.get(subject, "player"),
                  sort=sort.get(question["metric_key"], question["metric_key"]), order="asc" if question["ascending"] else "desc",
                  ground=question["ground"], phase=question["phase"], stage=question["stage"],
                  innings=2 if question["metric_key"] == "chase_win_pct" else question["innings"],
                  season_from=start, season_to=stop, team=question["team"], opposition=question["opposition"],
                  batter_hand=question["batter_hand"], min_balls=minimum if sample_unit == "balls" else None,
                  min_matches=minimum if sample_unit == "matches" else None,
                  decided_only=1 if question["metric_key"] in _MATCH_METRICS else None,
                  bowling_category=style if style in {"Spin", "Pace"} else None,
                  bowling_type=style if style not in {"Spin", "Pace", "Left-arm Spin"} else None,
                  left_arm_spin=1 if style == "Left-arm Spin" else None,
                  vs_bowler_id=question["vs_bowler_id"], vs_batter_id=question["vs_batter_id"], vs_name=opponent)
    return {key: value for key, value in params.items() if value is not None}


def _compare_query(question: dict) -> dict | None:
    subject = question["subject_type"]
    style = question["bowling_type"]
    unsupported = ("vs_bowler_id", "vs_batter_id", "openers", *PLAYER_FILTER_COLUMNS,
                   "team", "opposition", "batter_hand", "stage")
    if (subject not in {"batter", "bowler"} or style in BOWLING_GROUPS
            or any(question.get(key) for key in unsupported)):
        return None
    start, stop = question["seasons"] or (None, None)
    params = dict(role="bowling" if subject == "bowler" else "batting",
                  phase=question["phase"], season_from=start, season_to=stop,
                  ground=question["ground"], innings=question["innings"],
                  bowling_category=style if style in {"Pace", "Spin"} else None,
                  bowling_type=style if style not in {"Pace", "Spin"} else None)
    return {key: value for key, value in params.items() if value is not None}


def leaderboard_answer(text: str, question: dict, verifier, min_balls: int | None = None) -> dict:
    if "unsupported_filter" not in question:
        # Public parse calls can resolve entities without a verifier. Recheck with the archive aliases before SQL.
        question = parse_open_question(text, verifier)
        if question is None:
            return verifier._unsupported(text, verifier.parse(text))
    question = question.copy()
    if problem := question.pop("unsupported_filter"):
        parsed = verifier.parse(text)
        return verifier._unsupported(text, {**parsed, "unsupported_filter": problem})
    subject, metric_key = question["subject_type"], question["metric_key"]
    metric = METRICS[metric_key]
    minimum, sample_unit, options = _qualify(question, min_balls)
    requested_minimum = minimum
    thresholds = [minimum]
    if sample_unit == "balls" and min_balls is None and question["min_balls"] is None:
        thresholds.extend(value for value in (100, 60, 30, 12) if value < minimum)
    where, params = _delivery_scope(question)
    observations = _observations(question)
    if subject == "batter":
        scope, values = _metadata_conditions(question, "batter", "id")
        if scope:
            observations = f"SELECT * FROM ({observations}) AS batter_observations WHERE {' AND '.join(scope)}"
            params.extend(values)
    if metric_key in _MATCH_METRICS:
        params += [question["team"]] * 3 + [question["opposition"]] * 3
    direction = "ASC" if question["ascending"] else "DESC"
    high_volume_at = 50 if (question["vs_bowler_id"] or question["vs_batter_id"]) and minimum < 50 and not metric.count else None
    qualification = "matches" if sample_unit == "matches" else "balls"
    base_label = "Average per ranked subject" if metric.count else "Overall in this split"
    opposition_id = question["vs_bowler_id"] or question["vs_batter_id"]
    opposition = verifier._short(opposition_id) if opposition_id else None
    if opposition and not metric.count:
        base_label = f"Overall vs {opposition}"
    if metric.count:
        reference = f"""
            SELECT avg(value) AS baseline, sum({qualification}) AS base_sample
            FROM measured CROSS JOIN cutoff WHERE {qualification} >= minimum AND value IS NOT NULL
        """
    elif subject == "team" and metric_key in _MATCH_METRICS:
        # The denominator is team appearances, so one match may enter twice.
        reference = f"""
            SELECT {metric.sql} AS baseline, matches AS base_sample
            FROM (SELECT sum(wins) AS wins, count(*) AS matches FROM observations)
        """
    else:
        reference = f"""
            SELECT {metric.sql} AS baseline, {qualification} AS base_sample
            FROM (SELECT {_AGGREGATES} FROM observations)
        """
    with connect(verifier.db_path) as con:
        batting_order = f"{BATTING_ORDER_CTES}," if question.get("openers") else ""
        cte = f"""
            WITH {batting_order} scoped AS NOT MATERIALIZED (SELECT d.* FROM deliveries d WHERE {where}),
            observations AS ({observations}),
            grouped AS (SELECT id, {_AGGREGATES} FROM observations WHERE id IS NOT NULL GROUP BY id),
            measured AS (SELECT *, {metric.sql} AS value FROM grouped)
        """
        result = con.execute(f"""{cte}, eligible AS (
            SELECT * FROM measured WHERE value IS NOT NULL
            {'AND value > 0' if metric.count and not question['ascending'] else ''}
        ), cutoff AS (
            SELECT coalesce(max(threshold), ?) AS minimum FROM unnest(?::INTEGER[]) AS t(threshold)
            WHERE threshold <= (SELECT max({qualification}) FROM eligible)
        ), ranked AS (
            SELECT *, row_number() OVER (ORDER BY value {direction}, {qualification} DESC, id) AS rank,
                   count(*) OVER () AS total_qualified,
                   CASE WHEN ? IS NOT NULL AND balls >= ? THEN row_number() OVER (
                       PARTITION BY balls >= ? ORDER BY value {direction}, balls DESC, id
                   ) END AS volume_rank
            FROM eligible CROSS JOIN cutoff WHERE {qualification} >= minimum
        ), selected AS (
            SELECT * FROM ranked WHERE rank <= ? OR volume_rank = 1
        ), reference AS ({reference})
        SELECT selected.*, reference.baseline, reference.base_sample, cutoff.minimum AS chosen_minimum
        FROM reference CROSS JOIN cutoff LEFT JOIN selected ON TRUE ORDER BY selected.rank
        """, [*params, thresholds[-1], thresholds, high_volume_at, high_volume_at, high_volume_at, question["limit"]])
        fields = [column[0] for column in result.description]
        records = result.fetchall()
        baseline, base_sample, minimum = records[0][-3:]
        raw_rows = [dict(zip(fields, row)) for row in records if row[0] is not None]
        if options:
            options = sorted(set([minimum, *options]))

    def present(row):
        pid = row["id"]
        is_player = subject in {"batter", "bowler"}
        label = verifier._short(pid) if is_player else pid
        secondary = (str(verifier.pl.at[pid, "batting_hand" if subject == "batter" else "bowling_type"])
                     if is_player else None)
        runs, balls, outs = row["runs"], row["balls"], row["outs"]
        return dict(rank=row["rank"], id=pid, label=label, secondary_label=secondary,
                    value=round(row["value"], 1), runs=runs, balls=balls, wickets_or_outs=outs,
                    average=round(runs / outs, 1) if outs and is_player else None,
                    strike_rate=(round((100 * runs / balls if subject == "batter" else balls / outs), 1)
                                 if balls and (subject == "batter" or (subject == "bowler" and outs)) else None),
                    economy=round(6 * runs / balls, 2) if subject == "bowler" and balls else None,
                    matches=row["matches"], link_tab="players" if is_player else "teams" if subject == "team" else "grounds", link_id=pid)

    rows = [present(row) for row in raw_rows if row["rank"] <= question["limit"]]
    volume_raw = next((row for row in raw_rows if row["volume_rank"] == 1 and row["rank"] != 1), None)
    volume = present(volume_raw) | {"min_sample": high_volume_at} if volume_raw else None
    baseline = round(baseline, 1) if baseline is not None else None
    scope = [f"against {opposition}" if opposition else None, question["bowling_type"], question["batter_hand"],
             question["phase"], question["ground"], "chasing" if question["innings"] == 2 else "batting first" if question["innings"] == 1 else None,
             question["stage"], f"for {question['team']}" if question["team"] else None,
             f"against {question['opposition']}" if question["opposition"] else None]
    scope.extend(f"{key.replace('_', ' ')}: {question[key]}" for key in PLAYER_FILTER_COLUMNS if question.get(key))
    if question["seasons"]:
        start, stop = question["seasons"]
        scope.append(str(start) if start == stop else f"{start}–{stop}" if start and stop else f"since {start}" if start else f"through {stop}")
    scope_label = " · ".join(filter(None, scope)) or "All IPL seasons"

    def display(value):
        number = f"{value:,.0f}" if metric.count else f"{value:,.1f}"
        unit = metric.unit.removesuffix("s") if metric.count and value == 1 else metric.unit
        return number + ("%" if unit == "%" else f" {unit}" if unit else "")

    total = raw_rows[0]["total_qualified"] if rows else 0
    if rows:
        leader = rows[0]
        evidence = f"{leader['matches']:,} matches" if metric_key in _MATCH_METRICS else f"{leader['balls']:,} balls"
        if subject == "batter":
            evidence = f"{leader['runs']:,} off {leader['balls']:,} balls, {leader['wickets_or_outs']} out"
        matchup = f" against {opposition}" if opposition else ""
        headline = f"{leader['label']} leads{matchup} at {display(leader['value'])} ({evidence})."
    else:
        headline = f"No {subject}s qualify at {minimum:,}+ {sample_unit} for this split."
    rule_unit = sample_unit[:-1] if minimum == 1 else sample_unit
    explanation = f"{scope_label[0].upper() + scope_label[1:]}. Ranked by {metric.label.lower()} with at least {minimum:,} {rule_unit}."
    if minimum != requested_minimum:
        explanation += f" The default {requested_minimum:,}-ball minimum had no qualifiers in this split."
    if baseline is not None:
        explanation += f" {base_label} is {display(baseline)} across {base_sample:,} {sample_unit}."
    compare_query = _compare_query(question)
    return dict(claim=text, verdict="ANSWER", supported=True, is_leaderboard_answer=True, answer_kind="leaderboard",
                confidence="High", headline=headline, explanation=explanation, primary_metric=None, secondary_metrics=[],
                applied_filters=applied_filter_chips({**question, "opponent_name": opposition}),
                parsed_intent={"claim_type": "leaderboard", "entities": question, "hypothesis": "null", "router": "deterministic"},
                statistics=None, leaderboard=dict(subject_type=subject, metric_key=metric_key, metric_label=metric.label,
                    unit=metric.unit, min_sample=minimum, sample_unit=sample_unit, sample_options=options, total_qualified=total,
                    baseline_value=baseline, baseline_label=base_label, high_volume_leader=volume, rows=rows,
                    statsguru_query=_statsguru_query(question, minimum, sample_unit, opposition),
                    compare_ids=[row["id"] for row in rows[:3]] if compare_query is not None else None,
                    compare_query=compare_query),
                comparison_chart=[dict(label=row["label"], value=row["value"], baseline=baseline,
                    sample=row[sample_unit], highlight=row["rank"] == 1) for row in rows], chart_metric_label=metric.label)
