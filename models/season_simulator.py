"""Live Impact Player tactics and a ball-model-backed IPL season simulator."""

from __future__ import annotations

import base64
import json
import zlib
from concurrent.futures import ThreadPoolExecutor
from copy import copy, deepcopy
from functools import cached_property, lru_cache
from itertools import combinations
from math import isfinite
from operator import index
from pathlib import Path
from threading import Lock
from time import perf_counter
from zipfile import ZipFile

import numpy as np
import pandas as pd
from numba import njit
from scipy.optimize import linear_sum_assignment
from scipy.stats import rankdata

from models.ball_simulator import (
    DEFAULT_ERA, NO_BALL, OUTCOME_RUNS, OVER_PHASES, SIMULATION_ERAS, WICKET, WICKET_BUCKET_BY_COUNT,
    TEAM_KEYS, BallSimulatorModel, _scorecard_overs,
)
from models.common import DEFAULT_DB, DEFAULT_MODEL_DIR, connect, load_matches, overs_to_balls
from models.ipl_2027_rosters import ROSTER_CONTEXT, SQUAD_SEASON, retained_keeper_overrides, roster_metadata
from models.ipl_moneyball import (
    IPLMoneyballModel, RECENT, _appearances, _lineup_role, _natural_batting_position, _sort_batting_order,
)
from models.player_names import display_name, player_label
from models.season_baselines import DEFAULT_FORECAST, season_baseline_responses, season_pair_samples
from models.win_probability import WinProbabilityModel
from pipeline.canonicalize import canonical_team

PAIR_SAMPLES = 128
CACHE_VERSION = 2
SAVE_SCHEMA_VERSION = 1
SAVE_SIMULATION_VERSION = 5
SQUAD_SEASONS = tuple(str(year) for year in range(2008, 2028))
PLAYOFF_STAGES = {"q1": "Qualifier 1", "eliminator": "Eliminator", "q2": "Qualifier 2", "final": "Final"}
HOME, NEUTRAL = 0, 1
_PAIR_WORKERS = 4
_PAIR_POOL = ThreadPoolExecutor(max_workers=_PAIR_WORKERS, thread_name_prefix="season-pairs")
MIN_NO_SUB_DECISIONS = 10
# Season-specific captaincies for the squads packaged with the 2026 simulator.
CAPTAINS_2026 = {
    "Chennai Super Kings": "Ruturaj Gaikwad", "Delhi Capitals": "Axar Patel", "Gujarat Titans": "Shubman Gill",
    "Kolkata Knight Riders": "Ajinkya Rahane", "Lucknow Super Giants": "Rishabh Pant",
    "Mumbai Indians": "Hardik Pandya", "Punjab Kings": "Shreyas Iyer", "Rajasthan Royals": "Riyan Parag",
    "Royal Challengers Bengaluru": "Rajat Patidar", "Sunrisers Hyderabad": "Pat Cummins",
}


def _super_over_probability(first_rating, second_rating):
    """Favor the stronger XI while keeping a short tiebreak close to even."""
    return 0.5 + 0.1 * np.tanh((first_rating - second_rating) / 4)


def _runs_from_ball_tables(tables, plan, draws, *, start_ball=0, runs=0, wickets=0,
                           target=None, batter_slot=None, bowler_slot=None, samples_per_group=None):
    """Continue the BallSimulator delivery process from any legal-ball slot.

    Active batters and balls faced are inferred from the supplied wickets and
    batting order. Draws are shared by legal slot, attempt, and trajectory.
    """
    outcomes, deliveries, dots, no_ball_hits, wicket_credit = tables
    n_sims = draws.shape[-1]
    batting_size = outcomes.shape[-4]
    groups = np.arange(n_sims) // samples_per_group if samples_per_group else None
    scores = np.full(n_sims, runs, dtype=np.int16)
    down = np.full(n_sims, wickets, dtype=np.int8)
    balls = np.full(n_sims, start_ball, dtype=np.int16)
    contribution = np.zeros(n_sims, dtype=np.int16)
    active = np.flatnonzero((down < batting_size - 1) & (True if target is None else scores < target))
    striker = np.full(n_sims, wickets + 1 if wickets else 0, dtype=np.int8)
    partner = np.full(n_sims, wickets if wickets else 1, dtype=np.int8)
    faced = np.zeros((n_sims, batting_size), dtype=np.int16)
    if active.size and start_ball:
        faced[active, partner[active]] = min(30, start_ball // (wickets + 2))
        if wickets == 0:
            faced[active, 0] = min(30, (start_ball + 1) // 2)
    free_hit = np.zeros(n_sims, dtype=bool)
    for slot in range(start_ball, 120):
        if not active.size:
            break
        over, ball = divmod(slot, 6)
        pending = active
        attempt = 0
        credit, non_striker_wicket = wicket_credit[over]
        while pending.size:
            if attempt < draws.shape[1]:
                random = draws[slot - start_ball, attempt]
            else:
                length = samples_per_group or n_sims
                random = np.empty((3, n_sims), dtype=np.float32)
                active_groups = np.unique(groups[pending]) if groups is not None else [0]
                for group in active_groups:
                    offset = group * length
                    seed = int(draws[0, 0, 0, offset] * 2**24)
                    random[:, offset:offset + length] = np.random.default_rng([slot, attempt, seed]).random(
                        (3, length), dtype=np.float32,
                    )
            event_draw, outcome_draw, detail = random[:, pending]
            group = groups[pending] if groups is not None else None
            if group is None:
                event = np.searchsorted(deliveries[over], event_draw, side="right")
            else:
                event = (event_draw[:, None] >= deliveries[group, over]).sum(axis=1)
            legal = event == 0
            wide = (event > 0) & (event < NO_BALL)
            no_ball = event >= NO_BALL
            strike = striker[pending]
            age = np.minimum(faced[pending, strike] // 10, 3)
            bucket = WICKET_BUCKET_BY_COUNT[down[pending]]
            cdf = outcomes[over, strike, age, bucket] if group is None else outcomes[group, over, strike, age, bucket]
            hit = np.where(free_hit[pending], outcome_draw * cdf[:, WICKET - 1], outcome_draw)
            result = (hit >= cdf[:, 0]).astype(np.int8)
            for threshold in range(1, WICKET):
                result += hit >= cdf[:, threshold]
            if no_ball.any():
                result[no_ball] = np.searchsorted(no_ball_hits, outcome_draw[no_ball])
            bat_runs = np.where(wide, 0, OUTCOME_RUNS[result])
            total = bat_runs + np.where(no_ball, event - 7, event)
            dot = legal & (result == 0)
            if group is None:
                total[dot] += np.searchsorted(dots[over], detail[dot])
            else:
                total[dot] += (detail[dot, None] >= dots[group[dot], over]).sum(axis=1)
            scores[pending] += total
            balls[pending] += legal
            faced[pending, strike] += ~wide
            free_hit[pending] = no_ball | (wide & free_hit[pending])
            out = legal & (result == WICKET)
            dismissed = pending[out]
            if batter_slot is not None:
                contribution[pending] += np.where(strike == batter_slot, bat_runs, 0)
            if bowler_slot is not None and plan[over] == bowler_slot:
                contribution[dismissed] += detail[out] < credit
            out_partner = detail[out] >= 1 - non_striker_wicket
            next_in = down[dismissed] + 2
            striker[dismissed[~out_partner]] = next_in[~out_partner]
            partner[dismissed[out_partner]] = next_in[out_partner]
            down[dismissed] += 1
            odd = pending[(total - ~legal) % 2 != 0]
            striker[odd], partner[odd] = partner[odd], striker[odd]
            stopped = down[pending] >= batting_size - 1
            if target is not None:
                stopped |= scores[pending] >= target[pending]
            if stopped.any():
                keep = down[active] < batting_size - 1
                if target is not None:
                    keep &= scores[active] < target[active]
                active = active[keep]
            pending = pending[~legal & ~stopped]
            attempt += 1
        if ball == 5:
            striker[active], partner[active] = partner[active], striker[active]
    nrr_balls = np.where(down >= batting_size - 1, 120, balls)
    return scores, down, nrr_balls, contribution


def _draws(seed, n_sims, start_ball=0):
    return np.random.default_rng(seed).random((120 - start_ball, 4, 3, n_sims), dtype=np.float32)


@njit(cache=True, nogil=True)
def _pair_innings(outcomes, deliveries, dots, no_ball_hits, wicket_credit, draws, targets,
                  sample_ids, scores, balls, spill_keys, spills):
    """Sample full innings using the same draws and delivery transitions as the state simulator."""
    group_size = draws.shape[-1]
    batting_size = outcomes.shape[2]
    missing = np.full((len(sample_ids), 3), -1, dtype=np.int32)
    for row, i in enumerate(sample_ids):
        group = i // group_size
        sample = i % group_size
        faced = np.zeros(batting_size, dtype=np.int16)
        score, wickets, slot, attempt = 0, 0, 0, 0
        striker, partner, free_hit = 0, 1, False
        while slot < 120 and wickets < batting_size - 1 and score < targets[i]:
            over = slot // 6
            if attempt < draws.shape[2]:
                random = draws[group, slot, attempt, :, sample]
            else:
                spill = -1
                for k in range(len(spill_keys)):
                    if spill_keys[k, 0] == group and spill_keys[k, 1] == slot and spill_keys[k, 2] == attempt:
                        spill = k
                        break
                if spill == -1:
                    missing[row] = group, slot, attempt
                    break
                random = spills[spill, :, sample]
            event_draw, outcome_draw, detail = random
            event = np.searchsorted(deliveries[group, over], event_draw, side="right")
            legal = event == 0
            wide = 0 < event < NO_BALL
            no_ball = event >= NO_BALL
            age = min(faced[striker] // 10, 3)
            cdf = outcomes[group, over, striker, age, WICKET_BUCKET_BY_COUNT[wickets]]
            hit = outcome_draw * cdf[WICKET - 1] if free_hit else outcome_draw
            outcome = np.searchsorted(no_ball_hits, outcome_draw) if no_ball else np.searchsorted(cdf, hit, side="right")
            total = (0 if wide else OUTCOME_RUNS[outcome]) + (event - 7 if no_ball else event)
            if legal and outcome == 0:
                total += np.searchsorted(dots[group, over], detail, side="right")
            score += total
            faced[striker] += not wide
            free_hit = no_ball or (wide and free_hit)
            if legal and outcome == WICKET:
                if detail >= 1 - wicket_credit[over, 1]:
                    partner = wickets + 2
                else:
                    striker = wickets + 2
                wickets += 1
            if (total - (not legal)) % 2:
                striker, partner = partner, striker
            if legal:
                slot += 1
                attempt = 0
                if slot % 6 == 0:
                    striker, partner = partner, striker
            else:
                attempt += 1
        scores[i] = score
        balls[i] = 120 if wickets == batting_size - 1 else slot
    return missing


def _sample_pair_innings(tables, draws, targets):
    group_size = draws.shape[-1]
    n_sims = draws.shape[0] * group_size
    samples = np.arange(n_sims)
    scores = np.zeros(n_sims, dtype=np.int16)
    balls = np.zeros_like(scores)
    extras = {}
    while samples.size:
        keys = np.asarray(list(extras), dtype=np.int32).reshape(-1, 3)
        spills = np.stack(list(extras.values())) if extras else np.empty((0, 3, group_size), dtype=np.float32)
        missing = _pair_innings(*tables, draws, targets, samples, scores, balls, keys, spills)
        pending = missing[:, 0] >= 0
        samples = samples[pending]
        # Replay only trajectories that asked for another seeded draw at the same legal slot.
        for group, slot, attempt in np.unique(missing[pending], axis=0):
            seed = int(draws[group, 0, 0, 0, 0] * 2**24)
            extras[group, slot, attempt] = np.random.default_rng([slot, attempt, seed]).random(
                (3, group_size), dtype=np.float32,
            )
    return scores, balls


def _scorecard_replacements(db_path, match_ids):
    """Load declared Impact Players and teams explicitly listed with an XI only."""
    archive = Path(db_path).parent.parent / "raw" / "ipl_json.zip"
    if not archive.is_file():
        return {}, set()
    replacements = {}
    no_sub = set()
    with ZipFile(archive) as source:
        filenames = set(source.namelist())
        for match_id in match_ids:
            file = f"{match_id}.json"
            if file not in filenames:
                continue
            match = json.loads(source.read(file))
            people = match["info"]["registry"]["people"]
            no_sub.update((match_id, canonical_team(team)) for team, players in match["info"]["players"].items()
                          if len(players) == 11)
            for innings in match["innings"]:
                for over in innings.get("overs", []):
                    for ball in over["deliveries"]:
                        for swap in ball.get("replacements", {}).get("match", []):
                            if swap.get("reason") == "impact_player" and swap["in"] in people:
                                replacements[match_id, canonical_team(swap["team"])] = (
                                    people[swap["in"]], "Batter" if innings["team"] == swap["team"] else "Bowler",
                                )
    return replacements, no_sub - replacements.keys()


def _audit(db_path, teams, players):
    matches = load_matches(db_path)
    matches = matches[matches.season.between(RECENT, 2026)]
    declared, scorecard_no_sub = _scorecard_replacements(db_path, matches.match_id)
    appearances = _appearances(db_path, RECENT)
    appeared = {key: rows for key, rows in appearances.groupby(["match_id", "team"], sort=False)}
    records = []
    for team in teams:
        games = matches[(matches.team1 == team) | (matches.team2 == team)]
        subs, without, with_sub = [], [], []
        inferred = 0
        unknown = 0
        for game in games.itertuples(index=False):
            key = game.match_id, team
            rows = appeared.get(key)
            scorecard = declared.get(key)
            won = int(game.winner == team) if game.result_type in ("runs", "wickets") or game.is_super_over else None
            if scorecard:
                player_id, role = scorecard
                stats = rows[rows.player_id == player_id] if rows is not None else None
                runs = int(stats.runs.iloc[0]) if stats is not None and len(stats) else 0
                wickets = int(stats.wickets.iloc[0]) if stats is not None and len(stats) else 0
            elif rows is not None and len(rows) >= 12:
                batted_first = game.innings1_team == team
                role = "Bowler" if batted_first else "Batter"
                eligible = (rows.batting_entry.isna() & (rows.bowling_balls > 0) if batted_first else
                            rows.batting_entry.notna() & (rows.bowling_balls == 0))
                candidate = (rows[eligible] if eligible.any() else rows).sort_values(
                    ["first_appearance", "player_id"]
                ).iloc[-1]
                player_id, runs, wickets = candidate.player_id, int(candidate.runs), int(candidate.wickets)
                inferred += 1
            elif key in scorecard_no_sub:
                without.append(won)
                continue
            else:
                unknown += 1
                continue
            with_sub.append(won)
            subs.append((player_id, role, runs, wickets))

        def pct(values):
            observed = [v for v in values if v is not None]
            return round(100 * float(np.mean(observed)), 2) if observed else None

        uses = {}
        for player_id, *_ in subs:
            uses[player_id] = uses.get(player_id, 0) + 1
        top = sorted(uses, key=lambda pid: (-uses[pid], pid))[:3]
        decided_without = sum(won is not None for won in without)
        decided_with = sum(won is not None for won in with_sub)
        records.append({
            "team": team, "matches_2023_26": len(games), "impact_sub_matches": len(subs),
            "inferred_impact_sub_matches": inferred, "usage_pct": pct([1] * len(subs) + [0] * (len(without) + unknown)),
            "without_sub_matches": len(without), "unknown_sub_usage_matches": unknown,
            "decided_with_sub_matches": decided_with, "decided_without_sub_matches": decided_without,
            "wins_without_sub": sum(won == 1 for won in without),
            "batter_sub_pct": pct([role == "Batter" for _, role, _, _ in subs]),
            "bowler_sub_pct": pct([role == "Bowler" for _, role, _, _ in subs]),
            "win_pct_with_sub": pct(with_sub),
            "win_pct_without_sub": pct(without) if decided_without >= MIN_NO_SUB_DECISIONS else None,
            "without_sub_win_pct_status": "ok" if decided_without >= MIN_NO_SUB_DECISIONS else "small_sample",
            "avg_sub_runs": round(float(np.mean([s[2] for s in subs])), 2) if subs else 0,
            "avg_sub_wickets": round(float(np.mean([s[3] for s in subs])), 2) if subs else 0,
            "most_used_subs": [{"player_id": pid, "full_name": player_label(players, pid) if pid in players else pid,
                                "matches": uses[pid]} for pid in top],
        })
    return records


def _season_fixture_context(db_path, squads, season=None):
    """Use a double round-robin or the ten-team IPL fixture format."""
    with connect(db_path) as con:
        games = con.execute("""
            SELECT team1, team2, venue_canonical, stage FROM matches JOIN match_stages USING (match_id)
            WHERE season = coalesce(?, (SELECT max(season) FROM matches)) ORDER BY date, match_id
        """, [season]).fetchall()
        no_result, total = con.execute("""
            SELECT count(*) FILTER (WHERE result_type = 'no result'), count(*)
            FROM matches JOIN match_stages USING (match_id) WHERE season >= ? AND NOT is_playoff
        """, [RECENT]).fetchone()
    teams = list(squads)
    ids = {team: i for i, team in enumerate(teams)}
    neutral = next((venue for _, _, venue, stage in games if stage == "Final"), None)
    weather_rate = no_result / max(total, 1)
    if len(teams) < 10:
        return [(i, (i + j) % len(teams)) for j in range(1, len(teams)) for i in range(len(teams))], neutral, weather_rate
    home_slots = np.repeat(np.arange(len(teams)), 7)
    league = [(one, two, venue) for one, two, venue, stage in games if stage == "League"]
    if len(league) == len(home_slots) and all(one in ids and two in ids for one, two, _ in league):
        costs = np.full((len(league), len(home_slots)), 100)
        for game, (one, two, venue) in enumerate(league):
            for order, team in enumerate((one, two)):
                costs[game, home_slots == ids[team]] = order + 5 * (venue != squads[team]["home_venue"])
        rows, slots = linear_sum_assignment(costs)
        if (costs[rows, slots] < 100).all():
            fixtures = [(int(home_slots[slot]), ids[two] if ids[one] == home_slots[slot] else ids[one])
                        for (one, two, _), slot in zip(league, slots)]
            if (np.bincount([away for _, away in fixtures], minlength=len(ids)) == 7).all():
                return fixtures, neutral, weather_rate
    # A balanced ten-team schedule plays everyone once and five opponents twice.
    fixtures = [(i, (i + distance) % 10) for distance in (1, 2, 3, 4, 5, 7, 8) for i in range(10)]
    return fixtures, neutral, weather_rate


def _encode_pairs(pairs):
    keys = sorted(pairs)
    data = np.stack([pairs[key] for key in keys]).astype("<i2", copy=False)
    return {"keys": [list(key) for key in keys], "shape": list(data.shape),
            "data": base64.b64encode(zlib.compress(data.tobytes())).decode("ascii")}


def _decode_pairs(payload):
    raw = zlib.decompress(base64.b64decode(payload["data"]))
    matrices = np.frombuffer(raw, dtype="<i2").reshape(payload["shape"])
    return dict(zip(map(tuple, payload["keys"]), matrices))


def _season_rate(runs, balls, multiplier):
    return multiplier * runs / balls if balls else None


def _award_rank(rows, metric):
    previous = None
    for i, row in enumerate(rows, 1):
        if row[metric] != previous:
            rank = i
            previous = row[metric]
        row["rank"] = rank
        row["joint_leader"] = False
    if len(rows) > 1 and rows[1]["rank"] == 1:
        for row in rows:
            row["joint_leader"] = row["rank"] == 1
    return rows[:10]


def _tournament_xi(rated):
    """Select a legal XI on season production and impact relative to each role."""
    weights = {
        "Batter": {"runs": 0.75, "total_wpa": 0.25},
        "Bowler": {"wickets": 0.75, "total_wpa": 0.25},
        "All-Rounder": {"runs": 0.25, "wickets": 0.25, "total_wpa": 0.50},
    }
    by_role = {}
    for i, player in enumerate(rated):
        by_role.setdefault(player["role"], []).append(i)
    points = np.zeros(len(rated))
    for role, indices in by_role.items():
        for metric, weight in weights.get(role, weights["All-Rounder"]).items():
            ranks = rankdata([rated[i][metric] for i in indices])
            points[indices] += weight * ranks / len(indices)

    groups = {}
    states = {(0, 0, 0, False, 0, 0): (0, ())}
    for i in sorted(range(len(rated)), key=lambda i: (-points[i], -rated[i]["total_wpa"], i)):
        player = rated[i]
        overseas, bowling, keeper = (player[key] for key in ("is_overseas", "can_bowl", "is_keeper"))
        role = player["role"]
        specialist_batter = role == "Batter"
        pure_bowler = role == "Bowler"
        roles = (overseas, bowling, keeper, role)
        groups[roles] = groups.get(roles, 0) + 1
        if groups[roles] > 11:
            continue
        for (size, os_count, bowl_count, has_keeper, batters, pure_bowlers), (score, picks) in list(states.items()):
            if (size == 11 or (has_keeper and keeper) or os_count + overseas > 4 or pure_bowlers + pure_bowler > 5
                    or batters + specialist_batter > 6):
                continue
            key = (size + 1, os_count + overseas, min(5, bowl_count + bowling), has_keeper or keeper,
                   batters + specialist_batter, pure_bowlers + pure_bowler)
            candidate = (score + points[i], (*picks, i))
            existing = states.get(key)
            if existing is None or (-candidate[0], candidate[1]) < (-existing[0], existing[1]):
                states[key] = candidate
    feasible = [value for (size, _, bowling, keeper, batters, _), value in states.items()
                if size == 11 and bowling == 5 and keeper and batters >= 4]
    if not feasible:
        return []
    _, picks = min(feasible, key=lambda pair: (-pair[0], pair[1]))
    def batting_order(row):
        average_slot = row["batting_slots"] / row["batting_innings"] if row["batting_innings"] else 12
        return average_slot, -row["runs"], row["player_id"]

    # Reserve top-six places for the specialist batters, then fill from the all-rounders.
    role_order = {"Batter": 0, "Bowler": 2}
    players = sorted((rated[i] for i in picks), key=lambda row: (role_order.get(row["role"], 1), batting_order(row)))
    players[:6] = sorted(players[:6], key=batting_order)
    players[6:] = sorted(players[6:], key=batting_order)
    return [{
        **{key: row[key] for key in ("player_id", "full_name", "team", "role", "avg_rating", "avg_match_rating",
                                    "is_keeper", "is_overseas", "can_bowl")},
        "display_name": display_name(row["player_id"], row["full_name"]),
        "batting_position": slot,
    } for slot, row in enumerate(players, 1)]


def _save_awards(player_totals):
    batting_balls = sum(player.get("balls_faced", 0) for player in player_totals.values())
    bowling_balls = sum(player["balls_bowled"] for player in player_totals.values())
    batting_par = sum(player["runs"] for player in player_totals.values()) / max(batting_balls, 1)
    bowling_par = sum(player["runs_conceded"] for player in player_totals.values()) / max(bowling_balls, 1)
    wicket_par = sum(player["wickets"] for player in player_totals.values()) / max(bowling_balls, 1)
    rated, orange, purple, mvp = [], [], [], []
    for player in player_totals.values():
        common = {key: player[key] for key in ("player_id", "full_name", "team", "runs", "wickets")}
        common["display_name"] = display_name(player["player_id"], player["full_name"])
        matches = player["matches"]
        avg_rating = player["rating_sum"] / matches if matches else None
        wpa = player["total_wpa"]
        # Put batting, economy and wickets on a run scale. Replacement pace
        # is 95% of season scoring and replacement strike rate is 90% of the
        # season's wickets per ball. Raw WPA is retained for
        # reporting and tie-breaking since its allocation favors bowlers.
        batting_value = player["runs"] - .95 * batting_par * player.get("balls_faced", 0)
        runs_saved = bowling_par * player["balls_bowled"] - player["runs_conceded"]
        wicket_value = 12 * (player["wickets"] - .90 * wicket_par * player["balls_bowled"])
        economy = _season_rate(player["runs_conceded"], player["balls_bowled"], 6)
        rating = {"avg_rating": avg_rating, "avg_match_rating": avg_rating}
        if matches:
            rated.append({**player, **rating})
            mvp.append({
                **common, **rating, "total_wpa": wpa, "matches": matches, "economy": economy,
                "bowling_runs_saved": round(runs_saved, 2),
                "mvp_score": round((batting_value + runs_saved + wicket_value) / 100, 6),
            })
        if player["batting_innings"]:
            orange.append({
                **{key: common[key] for key in ("player_id", "full_name", "display_name", "team", "runs")},
                "innings": player["batting_innings"], "balls": player["balls_faced"],
                "sr": _season_rate(player["runs"], player["balls_faced"], 100), "fours": player["fours"],
                "sixes": player["sixes"], "fifties": player["fifties"], **rating,
            })
        if player["bowling_innings"]:
            purple.append({
                **{key: common[key] for key in ("player_id", "full_name", "display_name", "team", "wickets")},
                "innings": player["bowling_innings"], "overs": _scorecard_overs(player["balls_bowled"]),
                "runs_conceded": player["runs_conceded"],
                "econ": economy, "economy": economy,
                "bowling_avg": _season_rate(player["runs_conceded"], player["wickets"], 1),
                "best_bowling": f"{player['best_wickets']}/{player['best_runs']}", **rating,
            })
    orange.sort(key=lambda row: (-row["runs"], row["full_name"], row["team"], row["player_id"]))
    purple.sort(key=lambda row: (-row["wickets"], row["full_name"], row["team"], row["player_id"]))
    mvp.sort(key=lambda row: (-row["mvp_score"], -row["total_wpa"], row["full_name"], row["team"], row["player_id"]))
    rated.sort(key=lambda row: (-row["avg_rating"], -row["total_wpa"], row["team"], row["player_id"]))
    unique_rated = {}
    for row in rated:
        unique_rated.setdefault(row["player_id"], row)
    return {
        "orange_cap": _award_rank(orange, "runs"), "purple_cap": _award_rank(purple, "wickets"),
        "mvp": _award_rank(mvp, "mvp_score"), "team_of_tournament": _tournament_xi(list(unique_rated.values())),
    }


def _squad_venues(db_path, years):
    from api.db import read_cursor

    with read_cursor(db_path) as con:
        rows = con.execute("""
            WITH grounds AS (
                SELECT season, team1 AS team, venue_canonical, true AS home
                FROM matches WHERE season IN (SELECT unnest(?))
                UNION ALL
                SELECT season, team2, venue_canonical, false
                FROM matches WHERE season IN (SELECT unnest(?))
            )
            SELECT season, team, coalesce(mode(venue_canonical ORDER BY venue_canonical) FILTER (WHERE home),
                                         mode(venue_canonical ORDER BY venue_canonical))
            FROM grounds GROUP BY season, team
        """, [years, years]).fetchall()
    venues = {}
    for year, team, venue in rows:
        venues.setdefault(year, {})[team] = venue
    return venues


@lru_cache(maxsize=2)
def _historical_squad_inputs(db_path):
    years = list(range(2008, 2027))
    appearances = _appearances(db_path, years, exact=True)
    venues = _squad_venues(db_path, years)
    return {year: (appearances[appearances.season.eq(year)], venues.get(year, {})) for year in years}


class _SquadReader:
    def __init__(self, model_dir, db_path):
        self.model_dir = Path(model_dir)
        self.db_path = Path(db_path)
        self._load_squad_rosters()

    def _load_squad_rosters(self):
        path = self.model_dir
        artifact = json.loads((path / "season_rosters.json").read_text(encoding="utf-8"))
        version = artifact["version"]
        if version not in (1, CACHE_VERSION) or artifact["samples_per_pair"] != PAIR_SAMPLES:
            raise ValueError("Rebuild the season cache with python -m models.season_simulator")
        self.squads = artifact["squads"] if version == CACHE_VERSION else self._current_squads()
        self.legacy_squads = artifact.get("legacy_squads") if version == CACHE_VERSION else artifact["squads"]
        self.squads_2026 = artifact.get("squads_2026")
        self._normalize_squads()
        return artifact

    def _current_squads(self):
        return IPLMoneyballModel.load(self.model_dir, self.db_path).get_default_squads()

    def _normalize_squads(self):
        keeper_overrides = retained_keeper_overrides()
        for team, squad in self.squads.items():
            if squad.get("squad_season") == SQUAD_SEASON:
                squad.update(roster_metadata(team))
                for player in squad["key_xi"] + squad["reserve_players"]:
                    pid = player["player_id"]
                    player["full_name"] = player["display_name"] = display_name(
                        pid, player.get("full_name"), player.get("display_name"))
                    if pid in keeper_overrides:
                        player["is_keeper"] = keeper_overrides[pid]
                continue
            batters = self._sort_batting_order(squad["batting_order"])
            squad["xi_ids"] = squad["batting_order"] = batters
            xi_by_id = {row["player_id"]: row for row in squad["key_xi"]}
            squad["key_xi"] = [xi_by_id[pid] for pid in batters]
            for row in squad["key_xi"]:
                row["full_name"] = display_name(row["player_id"], row["full_name"])

    @cached_property
    def player_rows(self):
        cols = ["player_id", "full_name", "name", "primary_role", "playing_role", "is_overseas", "recent_bowling_balls",
                "bowling_balls", "bowling_raa", "pp_bowl", "pp_bowl_balls", "middle_spin", "middle_spin_balls",
                "death_bowl", "death_bowl_balls", "batting_position", "archetype", "recent_war_per_season",
                "recent_batting_war", "recent_batting_balls"]
        moneyball = self.__dict__.get("moneyball")
        rows = (moneyball.war[cols] if moneyball is not None
                else pd.read_parquet(self.model_dir / "ipl_war.parquet", columns=cols))
        return rows.set_index("player_id").to_dict("index")

    def _sort_batting_order(self, players):
        return _sort_batting_order(players, self.player_rows)

    def _captain(self, team, xi):
        if captain := self.squads.get(team, {}).get("captain_id"):
            return captain if captain in xi else None
        return next((pid for pid in xi if player_label(self.player_rows, pid) == CAPTAINS_2026.get(team)), None)

    def get_serving_squads(self) -> dict[str, dict]:
        squads = deepcopy(self.squads)
        on_field = {pid for squad in squads.values() for pid in squad["xi_ids"]}
        for team, squad in squads.items():
            if squad.get("squad_season") == SQUAD_SEASON:
                continue
            squad["captain_id"] = self._captain(team, squad["xi_ids"])
            for row in squad["key_xi"]:
                row["display_name"] = player_label(self.player_rows, row["player_id"])
            squad["reserves"] = [pid for pid in dict.fromkeys(squad["reserves"])
                                 if pid in self.player_rows and pid not in on_field]
            squad["reserve_players"] = [
                {"player_id": pid, "display_name": player_label(self.player_rows, pid),
                 "role": _lineup_role(self.player_rows[pid]),
                 "natural_batting_position": round(_natural_batting_position(self.player_rows[pid]))}
                for pid in squad["reserves"]
            ]
        return squads

    @staticmethod
    def _season_label(season):
        return ROSTER_CONTEXT if season == "2027" else f"IPL {season} Complete Squads" if season == "2026" else f"IPL {season} Historical Squads"

    @staticmethod
    def _resolve_squad_season(season, overrides=None):
        season = str(season) if season is not None else "2027" if overrides and "custom_xi_ids" in overrides else "2026"
        if season not in SQUAD_SEASONS:
            raise ValueError("Choose an IPL squad season from 2008 to 2027")
        return season

    @lru_cache(maxsize=len(SQUAD_SEASONS))
    def _exact_season_appearances(self, year):
        appearances, _ = _historical_squad_inputs(self.db_path)[year]
        return appearances[appearances.player_id.isin(self.player_rows)]

    @lru_cache(maxsize=len(SQUAD_SEASONS))
    def _simulator_squads(self, season):
        if season == "2027":
            return self.get_serving_squads()

        year = int(season)
        appearances = self._exact_season_appearances(year)
        _, home_venues = _historical_squad_inputs(self.db_path)[year]
        squads = {}
        keeper_overrides = retained_keeper_overrides()
        for team, games in appearances.groupby("team"):
            batting = games.dropna(subset=["batting_entry"]).copy()
            batting["position"] = batting.groupby("match_id").batting_entry.rank(method="first")
            stats = games.groupby("player_id").agg(matches=("match_id", "size"), bat=("batting_balls", "sum"),
                                                   bowl=("bowling_balls", "sum"), runs=("runs", "sum"))
            stats["position"] = batting.groupby("player_id").position.median()
            rows = {}
            players = {}
            season_load = (stats.bat + stats.bowl).to_dict()
            season_matches = stats.matches.to_dict()
            season_bowling = stats.bowl.to_dict()
            for row in stats.itertuples():
                pid = row.Index
                profile = self.player_rows.get(pid, {})
                declared_role = str(profile.get("playing_role", ""))
                role = ("All-Rounder" if min(row.bat, row.bowl) >= 18 and min(row.bat, row.bowl) >= .18 * (row.bat + row.bowl)
                        else "Bowler" if row.bowl > row.bat else "Batter")
                position = float(row.position) if pd.notna(row.position) else np.nan
                rows[pid] = {**profile, "primary_role": role, "playing_role": declared_role,
                             "batting_position": position, "archetype": profile.get("archetype"),
                             "recent_batting_balls": row.bat, "recent_batting_war": row.runs}
                name = player_label(self.player_rows, pid)
                players[pid] = {"player_id": pid, "full_name": name, "display_name": name,
                                "role": _lineup_role(rows[pid]), "is_overseas": bool(profile.get("is_overseas")),
                                "is_keeper": keeper_overrides.get(pid, "keeper" in declared_role.casefold()),
                                "natural_batting_position": round(_natural_batting_position(rows[pid])),
                                "has_ipl_history": True}
            ranked = sorted(rows, key=lambda pid: (-season_matches[pid], -season_load[pid], pid))
            attack = [pid for pid in ranked if season_bowling[pid] > 0]
            keepers = [pid for pid in ranked if players[pid]["is_keeper"]]
            core = keepers[:1]
            for pid in attack:
                if sum(player in attack for player in core) == 5:
                    break
                if pid not in core and (not players[pid]["is_overseas"] or sum(players[p]["is_overseas"] for p in core) < 4):
                    core.append(pid)
            packaged = (self.squads_2026 or {}).get(team, {}) if year == 2026 else {}
            xi = packaged.get("batting_order", [])
            if (not set(xi) <= players.keys() or len(xi) != 11 or len(set(xi).intersection(attack)) < 5
                    or keepers and not set(xi).intersection(keepers)):
                xi = core[:]
                for pid in ranked:
                    if len(xi) == 11:
                        break
                    if pid not in xi and (not players[pid]["is_overseas"] or sum(players[p]["is_overseas"] for p in xi) < 4):
                        xi.append(pid)
            xi = _sort_batting_order(xi, rows)
            bowlers = sorted((pid for pid in xi if pid in attack), key=lambda pid: -season_bowling[pid])[:6]
            reserves = [pid for pid in ranked if pid not in xi]
            home = packaged.get("home_venue") or home_venues.get(team) or self.squads.get(team, {}).get("home_venue")
            if len(xi) != 11 or not 5 <= len(bowlers) <= 6:
                raise ValueError(f"{team} {season} requires 11 players and at least five bowling options")
            squads[team] = {"team": team, "home_venue": home, "venue_canonical": home, "squad_season": year,
                            "roster_context": self._season_label(season), "xi_ids": xi, "batting_order": xi,
                            "bowling_options": bowlers, "reserves": reserves, "key_xi": [players[pid] for pid in xi],
                            "reserve_players": [players[pid] for pid in reserves],
                            "purse_remaining_cr": None, "slots_remaining": None, "overseas_slots_remaining": None,
                            "retained_count": None, "mentor": None, "notable_trades": [], "notable_releases": [],
                            "captain_id": next((pid for pid in xi if players[pid]["full_name"] == CAPTAINS_2026.get(team)), None)
                            if year == 2026 else None}
        return squads

    def get_simulator_squads(self, season="2026"):
        season = self._resolve_squad_season(season)
        squads = self._simulator_squads(season)
        return {"season": season, "label": self._season_label(season), "is_pre_auction": season == "2027",
                "teams_count": len(squads), "available_seasons": list(SQUAD_SEASONS), "squads": deepcopy(squads)}


@lru_cache(maxsize=2)
def _squad_reader(db_path, model_dir):
    return _SquadReader(model_dir, db_path)


_squad_locks = {season: Lock() for season in SQUAD_SEASONS}


@lru_cache(maxsize=2 * len(SQUAD_SEASONS))
def _squad_response(reader, season):
    from api.db import dumps

    return dumps(reader.get_simulator_squads(season))


def simulator_squads_response(season, db_path=DEFAULT_DB, model_dir=DEFAULT_MODEL_DIR):
    with _squad_locks[season]:
        return _squad_response(_squad_reader(Path(db_path), Path(model_dir)), season)


def warm_historical_squads(db_path=DEFAULT_DB, model_dir=DEFAULT_MODEL_DIR):
    for season in SQUAD_SEASONS:
        simulator_squads_response(season, db_path, model_dir)


class SeasonAndImpactSubModel(_SquadReader):
    """Evaluate a live substitution and sample full seasons from cached innings."""

    def __init__(self, *, moneyball=None, ball_sim=None, win_prob=None):
        self.model_provider = None
        if moneyball is not None:
            self.moneyball = moneyball
        if ball_sim is not None:
            self.ball_model = ball_sim
        if win_prob is not None:
            self.wp_model = win_prob

    def train(self, db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        self._initialize(out_dir, db_path)
        roster_path = self.model_dir / "season_rosters.json"
        previous = json.loads(roster_path.read_text(encoding="utf-8")) if roster_path.exists() else {}
        self.legacy_squads = previous.get("squads") if previous.get("version") == 1 else previous.get("legacy_squads")
        self.squads_2026 = previous.get("squads_2026")
        if previous.get("version") == CACHE_VERSION and "squad_season" not in previous:
            self.squads_2026 = previous["squads"]
            for squad in self.squads_2026.values():
                squad["xi_ids"] = squad["batting_order"] = self._sort_batting_order(squad["batting_order"])
        self.squads = self.moneyball.get_default_squads()
        self.teams = list(self.squads)
        self.fixtures, self.playoff_venue, self.no_result_rate = _season_fixture_context(self.db_path, self.squads)
        self.history = _audit(self.db_path, self.teams, self.player_rows)
        self.pairs = {era: self._build_pair_cache(era) for era in SIMULATION_ERAS}
        directory = Path(out_dir)
        (directory / "impact_sub_history.json").write_text(
            json.dumps(self.history, indent=2) + "\n", encoding="utf-8",
        )
        artifact = {
            "version": CACHE_VERSION, "squad_season": SQUAD_SEASON, "squads": self.squads,
            "teams": self.teams, "fixtures": self.fixtures,
            "playoff_venue": self.playoff_venue, "no_result_rate": self.no_result_rate, "samples_per_pair": PAIR_SAMPLES,
            "pair_columns": ["team_a_runs", "team_b_runs", "team_a_nrr_balls", "team_b_nrr_balls"],
            "pair_samples": {era: _encode_pairs(pairs) for era, pairs in self.pairs.items()},
        }
        if self.legacy_squads:
            artifact["legacy_squads"] = self.legacy_squads
        if self.squads_2026:
            artifact["squads_2026"] = self.squads_2026
        roster_path.write_text(json.dumps(artifact) + "\n", encoding="utf-8")
        return {"teams": len(self.teams), "league_fixtures": len(self.fixtures), "playoff_matches": 4,
                "samples_per_pair": PAIR_SAMPLES, "precomputed_pairs": len(self.pairs[DEFAULT_ERA]),
                "eras": list(self.pairs), "historical_impact_subs": sum(r["impact_sub_matches"] for r in self.history)}

    def _initialize(self, model_dir, db_path):
        self.model_dir = Path(model_dir)
        self.db_path = Path(db_path)

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR, db_path: str | Path = DEFAULT_DB, *,
             moneyball=None, ball_sim=None, win_prob=None, model_provider=None) -> SeasonAndImpactSubModel:
        model = cls(moneyball=moneyball, ball_sim=ball_sim, win_prob=win_prob)
        model._initialize(model_dir, db_path)
        model.model_provider = model_provider
        artifact = model._load_squad_rosters()
        version = artifact["version"]
        path = model.model_dir
        model.teams = artifact["teams"]
        model.fixtures = [tuple(pair) for pair in artifact["fixtures"]]
        model.playoff_venue = artifact["playoff_venue"]
        model.no_result_rate = artifact["no_result_rate"]
        model.pairs = ({era: _decode_pairs(data) for era, data in artifact["pair_samples"].items()}
                       if version == CACHE_VERSION else {})
        model.history = json.loads((path / "impact_sub_history.json").read_text(encoding="utf-8"))
        for row in model.history:
            if "decided_without_sub_matches" not in row:
                # Old caches conflated an unrecorded replacement with a verified XI.
                row["win_pct_without_sub"] = None
                row["without_sub_win_pct_status"] = "unverified"
            for player in row.get("most_used_subs", []):
                player["full_name"] = display_name(player["player_id"], player["full_name"])
                player["display_name"] = player["full_name"]
        return model

    def _current_squads(self):
        return self.moneyball.get_default_squads()

    @cached_property
    def moneyball(self):
        if self.model_provider is not None:
            return self.model_provider("moneyball")
        return IPLMoneyballModel.load(self.model_dir, self.db_path)

    @cached_property
    def ball_model(self):
        if self.model_provider is not None:
            return self.model_provider("ball_sim")
        return BallSimulatorModel.load(self.model_dir, self.db_path)

    @cached_property
    def wp_model(self):
        if self.model_provider is not None:
            return self.model_provider("win_prob")
        return WinProbabilityModel.load(self.model_dir)

    @lru_cache(maxsize=256)
    def _tables(self, batters, bowlers, plan, venue, innings, era):
        ball = self.ball_model
        types = [ball._bowling_type(player) for player in bowlers]
        return ball._simulation_tables(batters, bowlers, types, plan, venue, innings, era)

    @lru_cache(maxsize=64)
    def _plan(self, bowlers):
        types = [self.ball_model._bowling_type(player) for player in bowlers]
        return tuple(self.ball_model._bowling_plan(bowlers, types))

    def get_impact_sub_history(self) -> list[dict]:
        return deepcopy(self.history)

    @lru_cache(maxsize=len(SQUAD_SEASONS))
    def _season_context(self, season):
        if season == "2027":
            self._load_packaged_pairs(season)
            return self
        context = copy(self)
        context.squads = self._simulator_squads(season)
        context.teams = list(context.squads)
        context.fixtures, context.playoff_venue, context.no_result_rate = _season_fixture_context(
            self.db_path, context.squads, int(season))
        context.season_bowling_balls = self._exact_season_appearances(int(season)).groupby("player_id").bowling_balls.sum().to_dict()
        context.pairs = {}
        context._load_packaged_pairs(season)
        return context

    def _load_packaged_pairs(self, season):
        packaged = season_pair_samples(self.model_dir, self.db_path.with_name("manifest.json"), season)
        expected = set(self._pair_keys())
        for era in SIMULATION_ERAS:
            if era in self.pairs or era not in packaged:
                continue
            try:
                pairs = _decode_pairs(packaged[era])
            except (KeyError, TypeError, ValueError, zlib.error):
                continue
            if pairs.keys() == expected and all(row.shape == (PAIR_SAMPLES, 4) for row in pairs.values()):
                self.pairs[era] = pairs

    def warm_forecasts(self):
        # Initialize shared model and directory lookups before copying the model to each season.
        _ = self.player_rows
        ball = self.ball_model
        _ = ball._simulation_lookups
        for year in SQUAD_SEASONS:
            self._season_context(year)
        key = self._pair_keys()[0]
        self._pair_samples([key], self.squads, DEFAULT_ERA)

    def _lineup_bowling_balls(self, pid):
        player = self.player_rows[pid]
        if historical := getattr(self, "season_bowling_balls", None):
            return historical.get(pid, player["bowling_balls"])
        return player["recent_bowling_balls"]

    def _pair_keys(self):
        total = len(self.teams)
        return [(i, j, HOME) for i in range(total) for j in range(total) if i != j] + [
            (i, j, NEUTRAL) for i, j in combinations(range(total), 2)
        ]

    def _build_pair_cache(self, era):
        keys = self._pair_keys()
        pairs = {}
        for offset in range(0, len(keys), 27):
            pairs.update(self._pair_samples(keys[offset:offset + 27], self.squads, era))
        return pairs

    def _pair_samples(self, keys, squads, era):
        # Both toss orders use the same draws after a what-if swap.
        half = PAIR_SAMPLES // 2
        groups = []
        for left, right, ground in keys:
            a, b = squads[self.teams[left]], squads[self.teams[right]]
            venue = a["home_venue"] if ground == HOME else self.playoff_venue
            for order, (first, second) in enumerate(((a, b), (b, a))):
                seeds = np.random.SeedSequence([48863, left, right, ground, order]).generate_state(2)
                groups.append((first, second, venue, seeds))

        def sample(innings, target=None):
            batches = []
            draws = np.empty((len(groups), 120, 4, 3, half), dtype=np.float32)
            for i, (first, second, venue, seeds) in enumerate(groups):
                batting, bowling = (first, second) if innings == 1 else (second, first)
                batters, bowlers = tuple(batting["batting_order"]), tuple(bowling["bowling_options"])
                batches.append(self._tables(batters, bowlers, self._plan(bowlers), venue, innings, era))
                np.random.default_rng(seeds[innings - 1]).random(draws[i].shape, dtype=np.float32, out=draws[i])
            # The no-ball hit distribution and wicket credit are league-level tables.
            outcomes, delivery, dots = (np.stack(columns) for columns in list(zip(*batches))[:3])
            hits, credits = batches[0][3:]
            targets = target if target is not None else np.full(len(groups) * half, 32767, dtype=np.int16)
            return _sample_pair_innings((outcomes, delivery, dots, hits, np.asarray(credits)), draws, targets)

        first_runs, first_balls = sample(1)
        second_runs, second_balls = sample(2, target=first_runs + 1)
        data = np.column_stack((first_runs, second_runs, first_balls, second_balls)).reshape(len(groups), half, 4)
        data[1::2] = data[1::2][..., [1, 0, 3, 2]]
        return dict(zip(keys, data.reshape(len(keys), PAIR_SAMPLES, 4)))

    def _weakest_bowler(self, bowlers, plan, start_ball):
        start_over = (start_ball + 5) // 6
        counts = {i: plan[start_over:].count(i) for i in set(plan[start_over:])}
        phase_field = {"Powerplay": "pp_bowl", "Middle": "middle_spin", "Death": "death_bowl"}
        players = self.player_rows
        if not counts:
            return None

        def ability(i):
            row = players[bowlers[i]]
            usage = [phase_field[OVER_PHASES[o]] for o in range(start_over, 20) if plan[o] == i]
            general = row["bowling_raa"] / max(row["bowling_balls"], 1)
            skill = np.mean([row[key] if row[f"{key}_balls"] >= 30 else general for key in usage])
            return float(skill), -counts[i], i

        return min(counts, key=ability)

    def _match_squad(self, players, field):
        matches = [(team, squad) for team, squad in self.squads.items() if set(players) <= set(squad[field])]
        return matches[0] if len(matches) == 1 else (None, {})

    def _batting_replacement(self, xi, next_slot, captain):
        players = self.player_rows
        top_war = max(xi, key=lambda pid: players[pid]["recent_war_per_season"])
        available = [pid for pid in xi[next_slot:] if pid != captain]
        available = [pid for pid in available if pid != top_war] or available
        return min(available, default=None, key=lambda pid: (
            players[pid]["primary_role"] != "Bowler", players[pid]["recent_batting_war"], -xi.index(pid),
        ))

    def _bowling_replacement(self, xi, bowlers, captain):
        if not xi:
            return None
        players = self.player_rows
        top_war = max(xi, key=lambda pid: players[pid]["recent_war_per_season"])
        keepers = [pid for pid in xi if "keeper" in str(players[pid]["playing_role"]).casefold()]
        protected = {captain, *keepers} if len(keepers) == 1 else {captain}
        available = [pid for pid in xi if pid not in bowlers and pid not in protected]
        available = [pid for pid in available if pid != top_war] or available
        return min(available, default=None, key=lambda pid: (
            players[pid]["primary_role"] != "Batter", players[pid]["recent_war_per_season"],
        ))

    def recommend_impact_sub(self, batting_team_batters: list[str], bowling_team_bowlers: list[str],
                             sub_candidates: list[str] | None, side: str, venue_canonical: str, innings: int,
                             over: float, runs: int, wickets: int, target: int | None = None,
                             era: str = DEFAULT_ERA, n_sims: int = 600, seed: int = 42,
                             bowling_team_xi: list[str] | None = None, batting_captain_id: str | None = None,
                             bowling_captain_id: str | None = None, *,
                             batting_sub_candidates: list[str] | None = None,
                             bowling_sub_candidates: list[str] | None = None, allow_shared_players: bool = False) -> dict:
        start = perf_counter()
        ball = self.ball_model
        ball._validate_era(era)
        if side not in ("batting", "bowling", "auto"):
            raise ValueError("side must be batting, bowling or auto")
        ball._validate_players(batting_team_batters, 7, 11, "batting order")
        ball._validate_players(bowling_team_bowlers, 5, 11, "bowling options")
        if bowling_team_xi is not None:
            ball._validate_players(bowling_team_xi, 7, 15, "bowling team XI")
            if not set(bowling_team_bowlers) <= set(bowling_team_xi):
                raise ValueError("Bowling options must be in the bowling team XI")
        legacy_candidates = batting_sub_candidates is None and bowling_sub_candidates is None
        if legacy_candidates:
            batting_sub_candidates = bowling_sub_candidates = sub_candidates
        batting_candidates = (batting_sub_candidates or []) if side != "bowling" else []
        bowling_candidates = (bowling_sub_candidates or []) if side != "batting" else []
        requested = list(dict.fromkeys([*batting_candidates, *bowling_candidates]))
        if len(batting_candidates) != len(set(batting_candidates)) or len(bowling_candidates) != len(set(bowling_candidates)):
            raise ValueError("sub candidates contain duplicate player IDs")
        if not legacy_candidates and not allow_shared_players and set(batting_candidates) & set(bowling_candidates):
            raise ValueError("A sub candidate cannot belong to both sides")
        no_appearances = [pid for pid in requested if pid.startswith("ipl2027:")
                          or (pid in ball.players and pid not in self.player_rows)]
        eligible_candidates = [pid for pid in ball._known_player_ids(requested) if pid in self.player_rows]
        ball._validate_players(eligible_candidates, 0 if no_appearances else 1, len(ball.players), "sub candidates")
        batting_candidates, bowling_candidates = set(batting_candidates), set(bowling_candidates)
        n_sims, seed = ball._simulation_inputs(n_sims, seed)
        try:
            runs, wickets = index(runs), index(wickets)
            target = index(target) if target is not None else None
        except TypeError as error:
            raise ValueError("runs, wickets and target must be integers") from error
        if (innings not in (1, 2) or not np.isfinite(over) or not 0 <= over <= 20
                or not np.isclose(over * 10, round(over * 10)) or round(over * 10) % 10 > 5
                or runs < 0 or not 0 <= wickets <= 10 or (innings == 2 and (target is None or target <= 0))):
            raise ValueError("Supply a valid live state and a positive chase target for innings 2")
        batters, bowlers = tuple(batting_team_batters), tuple(bowling_team_bowlers)
        batting_team, _ = self._match_squad(batters, "batting_order")
        bowling_team, bowling_squad = self._match_squad(bowlers, "bowling_options")
        bowling_xi = tuple(bowling_team_xi or bowling_squad.get("xi_ids", ()))
        if batting_captain_id is not None and batting_captain_id not in batters:
            raise ValueError("Batting captain must be in the batting team XI")
        if bowling_captain_id is not None and bowling_captain_id not in (bowling_xi or bowlers):
            raise ValueError("Bowling captain must be in the bowling team XI")
        batting_captain = batting_captain_id or self._captain(batting_team, batters)
        bowling_captain = bowling_captain_id or self._captain(bowling_team, bowling_xi)
        on_field = set(batters) | set(bowling_xi or bowlers)
        if allow_shared_players:
            batting_candidates.difference_update(batters)
            bowling_candidates.difference_update(bowling_xi or bowlers)
        plan = self._plan(bowlers)
        start_ball = overs_to_balls(over)
        draws = _draws(seed, n_sims, start_ball)
        chase_target = np.full(n_sims, target) if innings == 2 else None
        complete = start_ball == 120 or wickets >= len(batters) - 1 or (innings == 2 and runs >= target)

        def simulate(batting, bowling, bowling_plan, *, batter_slot=None, bowler_slot=None):
            scores, down, _, impact = _runs_from_ball_tables(
                self._tables(batting, bowling, bowling_plan, venue_canonical, innings, era), bowling_plan, draws,
                start_ball=start_ball, runs=runs, wickets=wickets, target=chase_target,
                batter_slot=batter_slot, bowler_slot=bowler_slot,
            )
            if innings == 1:
                win = self.wp_model.batting_win_prob(
                    1, np.zeros(n_sims), scores, down, *self.wp_model._live_venue(venue_canonical),
                ).mean()
            else:
                win = ((scores >= target) + 0.5 * (scores == target - 1)).mean()
            return float(win), float(impact.mean())

        sim_baseline, _ = simulate(batters, bowlers, plan)
        sim_sides = {"batting": sim_baseline, "bowling": 1 - sim_baseline}
        live = self.wp_model.predict_state(innings, over, runs, wickets, venue_canonical, target)
        sides = {side: live[f"{side}_win_prob"] for side in ("batting", "bowling")}
        next_slot = wickets + 2
        batting_out = self._batting_replacement(batters, next_slot, batting_captain)
        bowling_out = self._bowling_replacement(bowling_xi, bowlers, bowling_captain)
        weak_bowler = self._weakest_bowler(bowlers, plan, start_ball) if not complete else None
        records = []
        rejected = [{"player_id": pid, "reason": "No IPL appearances yet"} for pid in no_appearances]
        for pid in eligible_candidates:
            row = self.player_rows[pid]
            role, name = row["primary_role"], player_label(self.player_rows, pid)
            if (not allow_shared_players and pid in on_field) or (allow_shared_players and pid not in batting_candidates | bowling_candidates):
                rejected.append({"player_id": pid, "reason": "Player already appears in the match state."})
                continue
            options = []
            natural_slot = round(_natural_batting_position(row))
            suitable_slot = natural_slot > 3 or next_slot < 7
            if not complete and pid in batting_candidates and role != "Bowler" and batting_out and suitable_slot:
                new_batters = list(batters)
                new_batters.remove(batting_out)
                slot = min(len(new_batters), max(next_slot, natural_slot - 1))
                new_batters.insert(slot, pid)
                probability, contribution = simulate(tuple(new_batters), bowlers, plan, batter_slot=slot)
                reason = (f"{name} replaces {player_label(self.player_rows, batting_out)}. "
                          f"The simulation sends {name} in at the earliest suitable remaining slot, No. {slot + 1}.")
                options.append(("batting", probability, contribution, reason, batting_out, slot + 1))
            if (pid in bowling_candidates and role != "Batter" and weak_bowler is not None
                    and (bowling_out or not bowling_xi)):
                overs_donor = bowlers[weak_bowler]
                first_full_over = (start_ball + 5) // 6
                new_plan = plan
                new_bowlers = (*bowlers[:weak_bowler], pid, *bowlers[weak_bowler + 1:])
                if start_ball % 6 and plan[start_ball // 6] == weak_bowler:
                    # The outgoing bowler finishes the current over.
                    new_plan = (*[len(bowlers) if i == weak_bowler else i for i in plan[:first_full_over]],
                                *plan[first_full_over:])
                    new_bowlers = (*new_bowlers, overs_donor)
                batting_win, contribution = simulate(batters, new_bowlers, new_plan, bowler_slot=weak_bowler)
                overs = plan[first_full_over:].count(weak_bowler)
                donor_name = player_label(self.player_rows, overs_donor)
                reason = f"{name} takes {overs} remaining scheduled over{'s' if overs != 1 else ''} from {donor_name}."
                if bowling_out:
                    reason = f"{name} replaces {player_label(self.player_rows, bowling_out)}. {reason}"
                options.append(("bowling", 1 - batting_win, contribution, reason, bowling_out, None))
            if not options:
                rejected.append({"player_id": pid, "reason": "No eligible batting slot or bowling overs remain for this role."})
                continue
            chosen, probability, contribution, reason, replaced, slot = max(
                options, key=lambda option: option[1] - sim_sides[option[0]],
            )
            delta = probability - sim_sides[chosen]
            with_sub = min(1.0, max(0.0, sides[chosen] + delta))
            records.append({
                "player_id": pid, "full_name": name, "display_name": name, "side": chosen, "sub_role": role,
                "replaced_player_id": replaced, "expected_win_prob": round(with_sub, 6),
                "baseline_win_prob": sides[chosen], "with_sub_win_prob": round(with_sub, 6),
                "sim_baseline_wp": round(sim_sides[chosen], 6), "sim_with_sub_wp": round(probability, 6),
                "sim_delta_wp": round(delta, 6), "delta_wp": round(with_sub - sides[chosen], 6),
                "wp_gain_vs_no_sub": round(with_sub - sides[chosen], 6),
                "natural_batting_position": natural_slot, "simulated_batting_position": slot,
                "projected_impact_runs_or_wkts": round(contribution, 3), "tactical_rationale": reason,
            })
        records.sort(key=lambda row: (-row["wp_gain_vs_no_sub"], row["player_id"]))
        best = records[0] if records else None
        result_side = best["side"] if side == "auto" and best is not None else ("batting" if side == "auto" else side)
        return {
            "side": side, "venue_canonical": venue_canonical, "innings": innings, "over": over,
            "runs": runs, "wickets": wickets, "target": target, "era": era, "n_sims": n_sims, "seed": seed,
            "no_sub_win_prob": round(sides[result_side], 6),
            "no_sub_win_prob_by_side": {key: round(value, 6) for key, value in sides.items()},
            "baseline_win_prob": sides[result_side],
            "with_sub_win_prob": best["with_sub_win_prob"] if best else sides[result_side],
            "delta_wp": best["delta_wp"] if best else 0.0,
            "sim_baseline_wp": round(sim_sides[result_side], 6),
            "recommendations": records, "ineligible_candidates": rejected,
            "recommended_player_id": best["player_id"] if best and best["wp_gain_vs_no_sub"] > 0 else None,
            "runtime_ms": round(1000 * (perf_counter() - start), 2),
        }

    def _apply_override(self, overrides, *, defaults=None, sorter=None):
        from api.teams import ABBREVIATIONS

        defaults = self.squads if defaults is None else defaults
        sorter = self._sort_batting_order if sorter is None else sorter
        team = overrides.get("team")
        if isinstance(team, str):
            key = team.strip().casefold()
            team = ABBREVIATIONS.get(key, next((name for name in defaults if name.casefold() == key), team))
        if team not in defaults:
            raise ValueError("Override team must be an active IPL franchise")
        squad = defaults[team]
        custom = overrides.get("custom_xi_ids")
        if custom is not None:
            if overrides.get("remove_player_id") is not None or overrides.get("replacement_player_id") is not None:
                raise ValueError("Supply custom_xi_ids or a single-player replacement")
            return self._apply_custom_xi(team, custom, defaults=defaults, sorter=sorter)
        removed = overrides.get("remove_player_id")
        if removed not in squad["batting_order"]:
            raise ValueError("remove_player_id must be in the selected team's XI")
        replacement = overrides.get("replacement_player_id")
        players = self.player_rows
        remaining = [pid for pid in squad["batting_order"] if pid != removed]
        overseas = sum(players[pid]["is_overseas"] for pid in remaining)
        removed_bowler = removed in squad["bowling_options"]

        def eligible(pid):
            return pid in players and pid in self.ball_model.players and pid not in squad["batting_order"] and (
                not players[pid]["is_overseas"] or overseas < 4
            )

        if replacement is None:
            choices = [pid for pid in squad["reserves"] if eligible(pid)]
            if not choices:
                raise ValueError("No eligible squad reserve can replace the removed player")
            ball = self.ball_model
            removed_style = ball._bowling_type(removed)
            removed_usage = ball.phase_usage.get(removed, ball.type_usage.get(removed_style, np.ones(3)))

            def reserve_fit(pid):
                same_role = players[pid]["primary_role"] == players[removed]["primary_role"]
                if not removed_bowler:
                    return self._lineup_bowling_balls(pid) < 24, same_role
                style = ball._bowling_type(pid)
                usage = ball.phase_usage.get(pid, ball.type_usage.get(style, np.ones(3)))
                # Match the overs the outgoing bowler normally covers as well as their role.
                same_style = style == removed_style
                phase_distance = float(np.sum((usage - removed_usage) ** 2)) if same_style else 0.0
                return self._lineup_bowling_balls(pid) >= 24, same_role, same_style, -phase_distance

            replacement = max(choices, key=reserve_fit)
        elif not eligible(replacement):
            raise ValueError("replacement_player_id must be a distinct eligible player under the overseas cap")
        batters = sorter([replacement if pid == removed else pid for pid in squad["batting_order"]])
        bowlers = [pid for pid in squad["bowling_options"] if pid != removed]
        if self._lineup_bowling_balls(replacement) >= 24 and (removed_bowler or len(bowlers) < 6):
            slot = squad["bowling_options"].index(removed) if removed_bowler else len(bowlers)
            bowlers.insert(slot, replacement)
        if len(bowlers) < 5:
            reserve_bowlers = sorted((pid for pid in batters if pid not in bowlers),
                                     key=lambda pid: -self._lineup_bowling_balls(pid))
            bowlers.extend(reserve_bowlers[:5 - len(bowlers)])
        return self._transfer_players(defaults, team, batters, bowlers, sorter), {
            "team": team, "remove_player_id": removed, "replacement_player_id": replacement,
            "removed_player_name": player_label(players, removed),
            "replacement_player_name": player_label(players, replacement),
            "replacement_from_reserves": overrides.get("replacement_player_id") is None,
        }

    def _apply_custom_xi(self, team, custom, *, defaults=None, sorter=None):
        defaults = self.squads if defaults is None else defaults
        sorter = self._sort_batting_order if sorter is None else sorter
        squad = defaults[team]
        if not isinstance(custom, list) or len(custom) != 11 or any(not isinstance(pid, str) for pid in custom):
            raise ValueError("custom_xi_ids must contain 11 distinct valid player IDs")
        if len(set(custom)) != 11:
            raise ValueError("custom_xi_ids must contain 11 distinct valid player IDs")
        applied = {"team": team, "custom_xi_ids": list(custom)}
        if custom == squad["batting_order"]:
            return defaults, applied
        players = self.player_rows
        if any(pid not in players or pid not in self.ball_model.players for pid in custom):
            raise ValueError("custom_xi_ids must contain 11 distinct valid player IDs")
        if sum(players[pid]["is_overseas"] for pid in custom) > 4:
            raise ValueError("custom_xi_ids exceeds the four-player overseas limit")
        if set(custom) == set(squad["batting_order"]):
            bowlers = squad["bowling_options"]
            batters = custom
        else:
            bowlers = sorted(custom, key=lambda pid: -self._lineup_bowling_balls(pid))
            options = sum(self._lineup_bowling_balls(pid) >= 24 for pid in bowlers)
            bowlers = bowlers[:min(6, max(5, options))]
            batters = sorter(custom)
        return self._transfer_players(defaults, team, list(batters), bowlers, sorter), applied

    def _legacy_batting_order(self, players):
        def key(pid):
            player = self.player_rows[pid]
            role = player["primary_role"]
            slot = player["batting_position"]
            if not pd.notna(slot):
                slot = 2 if player["archetype"] == "Powerplay Enforcer" else {"Batter": 5, "All-Rounder": 7, "Bowler": 10}[role]
            return role == "Bowler", max(8, slot) if role == "Bowler" else slot, -player["recent_batting_war"]

        return sorted(players, key=key)

    def _transfer_players(self, defaults, team, batters, bowlers, sorter):
        players = self.player_rows
        squads = dict(defaults)
        occupied = set(batters).union(*(squad["batting_order"] for squad in defaults.values()))

        def update(squad, xi, attack):
            lineup = {row["player_id"]: row for row in squad["key_xi"] + squad.get("reserve_players", [])}
            return {**squad, "xi_ids": xi, "batting_order": xi, "bowling_options": attack,
                    "reserves": [pid for pid in squad["reserves"] if pid not in occupied],
                    "key_xi": [lineup.get(pid) or {"player_id": pid, "full_name": player_label(players, pid),
                                                  "display_name": player_label(players, pid),
                                                  "role": _lineup_role(players[pid])} for pid in xi]}

        squads[team] = update(defaults[team], batters, bowlers)
        transferred = set(batters)
        for donor, squad in defaults.items():
            if donor == team or transferred.isdisjoint(squad["batting_order"]):
                continue
            xi = squad["batting_order"]
            remaining = [pid for pid in xi if pid not in transferred]
            vacancies = len(xi) - len(remaining)
            overseas_slots = 4 - sum(players[pid]["is_overseas"] for pid in remaining)
            bowling_slots = max(0, 5 - sum(self._lineup_bowling_balls(pid) >= 24 for pid in remaining))
            reserves = list(dict.fromkeys(pid for pid in squad["reserves"]
                                          if pid not in occupied and pid in players and pid in self.ball_model.players))
            selected = next((group for group in combinations(reserves, vacancies)
                             if sum(players[pid]["is_overseas"] for pid in group) <= overseas_slots
                             and sum(self._lineup_bowling_balls(pid) >= 24 for pid in group) >= bowling_slots), None)
            if selected is None:
                raise ValueError(f"{donor} cannot fill its XI from eligible reserves after the player transfer")
            occupied.update(selected)
            promoted = iter(selected)
            updated_xi = [next(promoted) if pid in transferred else pid for pid in xi]
            updated_xi = sorter(updated_xi)
            attack = sorted(updated_xi, key=lambda pid: -self._lineup_bowling_balls(pid))
            attack = attack[:min(6, sum(self._lineup_bowling_balls(pid) >= 24 for pid in attack))]
            squads[donor] = update(squad, updated_xi, attack)
        return squads

    def _xi_rating(self, squad):
        return sum(self.player_rows[pid]["recent_war_per_season"] for pid in squad["batting_order"])

    def _season_draws(self, n_seasons, seed):
        rng = np.random.default_rng(seed)
        league_shape = (len(self.fixtures), n_seasons)
        return (
            rng.random(league_shape) < self.no_result_rate,
            rng.integers(PAIR_SAMPLES, size=league_shape),
            rng.random(league_shape),
            rng.random((n_seasons, len(self.teams))),
            rng.integers(PAIR_SAMPLES, size=(4, n_seasons)),
            rng.random((4, n_seasons)),
        )

    def _season_results(self, squads, pairs, n_seasons, seed, *, draws=None):
        if draws is None:
            draws = self._season_draws(n_seasons, seed)
        no_results, sample_rows, league_super_overs, tie_breaks, playoff_samples, super_overs = draws
        home, away = np.asarray(self.fixtures).T
        # Small integer sums stay exact in NumPy's floating-point matrix multiplication.
        indicators = np.eye(len(self.teams))
        by_home, by_away = indicators[home], indicators[away]
        ratings = np.array([self._xi_rating(squads[team]) for team in self.teams])
        league_pairs = np.stack([pairs[a, b, HOME] for a, b in self.fixtures])
        innings = league_pairs[np.arange(len(self.fixtures))[:, None], sample_rows] * (~no_results[..., None])
        a, b, balls_a, balls_b = innings.transpose(2, 1, 0)
        tied = (a == b) & ~no_results.T
        super_over_win = league_super_overs.T < _super_over_probability(ratings[home], ratings[away])
        win_a = (a > b) | (tied & super_over_win)
        win_b = (b > a) | (tied & ~super_over_win)
        wins = win_a @ by_home + win_b @ by_away
        points = 2 * wins + no_results.T @ (by_home + by_away)
        runs_for, runs_against = a @ by_home + b @ by_away, b @ by_home + a @ by_away
        overs_for, overs_against = balls_a @ by_home + balls_b @ by_away, balls_b @ by_home + balls_a @ by_away
        nrr = 6 * (
            runs_for / np.maximum(overs_for, 1) - runs_against / np.maximum(overs_against, 1)
        )
        order = np.lexsort((tie_breaks, -nrr, -points), axis=1)
        playoff, top_two = order[:, :4], order[:, :2]
        samples = np.zeros((len(self.teams), len(self.teams), PAIR_SAMPLES), dtype=np.int8)
        for a, b in combinations(range(len(self.teams)), 2):
            matrix = pairs[a, b, NEUTRAL]
            decision = np.sign(matrix[:, 0] - matrix[:, 1])
            samples[a, b], samples[b, a] = decision, -decision

        def advance(a, b, stage):
            decision = samples[a, b, playoff_samples[stage]]
            super_over_win = super_overs[stage] < _super_over_probability(ratings[a], ratings[b])
            return np.where((decision > 0) | ((decision == 0) & super_over_win), a, b)

        first, second, third, fourth = playoff.T
        q1 = advance(first, second, 0)
        eliminator = advance(third, fourth, 1)
        q1_loser = np.where(q1 == first, second, first)
        q2 = advance(q1_loser, eliminator, 2)
        champions = advance(q1, q2, 3)

        def probability(indices):
            return np.bincount(np.ravel(indices), minlength=len(self.teams)) / n_seasons

        playoff_prob = probability(playoff)
        top2_prob = probability(top_two)
        final_prob = probability(np.concatenate((q1, q2)))
        title_prob = probability(champions)
        standings = [{
            "team": team, "home_venue": squads[team]["home_venue"],
            "avg_wins": round(float(wins[:, i].mean()), 6), "avg_points": round(float(points[:, i].mean()), 6),
            "avg_nrr": round(float(nrr[:, i].mean()), 6), "playoff_prob": float(playoff_prob[i]),
            "top2_prob": float(top2_prob[i]), "final_prob": float(final_prob[i]), "title_prob": float(title_prob[i]),
            "key_xi": deepcopy(squads[team]["key_xi"]),
        } for i, team in enumerate(self.teams)]
        positions = np.stack([probability(order[:, position]) for position in range(len(self.teams))], axis=1)
        odds = {
            "q1": top2_prob, "eliminator": probability(playoff[:, 2:]),
            "q2": probability(np.column_stack((q1_loser, eliminator))),
            "final": final_prob, "champion": title_prob,
        }
        bracket = {
            stage: [{"team": self.teams[i], "prob": float(probs[i])}
                    for i in sorted(range(len(self.teams)), key=lambda i: (-probs[i], self.teams[i]))[:4]]
            for stage, probs in odds.items()
        }
        return standings, dict(zip(self.teams, positions.tolist())), bracket

    def simulate_season(self, n_seasons: int = 300, era: str = DEFAULT_ERA, seed: int = 42,
                        overrides: dict | None = None, squad_season: str | None = None) -> dict:
        season = self._resolve_squad_season(squad_season, overrides)
        if (overrides is None and era == DEFAULT_FORECAST["era"]
                and isinstance(n_seasons, (int, np.integer)) and n_seasons == DEFAULT_FORECAST["n_seasons"]
                and isinstance(seed, (int, np.integer)) and seed == DEFAULT_FORECAST["seed"]):
            responses = season_baseline_responses(self.model_dir, self.db_path.with_name("manifest.json"))
            if season in responses:
                return json.loads(responses[season])
        return self._season_context(season)._simulate_season(n_seasons, era, seed, overrides, season)

    def _simulate_season(self, n_seasons, era, seed, overrides, season):
        start = perf_counter()
        BallSimulatorModel._validate_era(era)
        try:
            n_seasons, seed = index(n_seasons), index(seed)
        except TypeError as error:
            raise ValueError("n_seasons and seed must be integers") from error
        if not 100 <= n_seasons <= 2000 or seed < 0:
            raise ValueError("Choose 100-2000 seasons and a nonnegative seed")
        if era not in self.pairs:
            self.pairs[era] = self._build_pair_cache(era)
        baseline_pairs = pairs = self.pairs[era]
        squads, applied = self.squads, None
        if overrides is not None:
            squads, applied = self._apply_override(overrides)
            if squads is not self.squads:
                changes = tuple((i, tuple(squads[team]["batting_order"]), tuple(squads[team]["bowling_options"]))
                                for i, team in enumerate(self.teams) if squads[team] is not self.squads[team])
                changed = self._override_pairs(era, changes)
                pairs = {**pairs, **changed}
        draws = self._season_draws(n_seasons, seed)
        standings, positions, bracket = self._season_results(squads, pairs, n_seasons, seed, draws=draws)
        result = {
            "squad_season": int(season), "roster_context": self._season_label(season),
            "n_seasons": n_seasons, "era": era, "seed": seed, "league_matches": len(self.fixtures),
            "playoff_matches": 4, "overrides_applied": applied,
            "standings": sorted(standings, key=lambda row: (-row["title_prob"], -row["avg_points"], row["team"])),
            "position_probs": positions, "bracket_odds": bracket,
        }
        if applied:
            baseline, _, _ = self._season_results(self.squads, baseline_pairs, n_seasons, seed, draws=draws)
            metrics = ("title_prob", "playoff_prob", "top2_prob", "avg_wins")
            result["baseline_comparison"] = [
                {"team": current["team"], **{f"{metric}_delta": round(current[metric] - previous[metric], 6)
                                            for metric in metrics}}
                for current, previous in zip(standings, baseline)
            ]
        result["runtime_ms"] = round(1000 * (perf_counter() - start), 2)
        return result

    def init_season_save(self, seed: int = 2026, era: str = DEFAULT_ERA, overrides: dict | None = None,
                         user_team: str | None = None, squad_season: str | None = None) -> dict:
        season = self._resolve_squad_season(squad_season, overrides)
        return self._season_context(season)._init_season_save(seed, era, overrides, user_team, season)

    def _init_season_save(self, seed, era, overrides, user_team, season):
        BallSimulatorModel._validate_era(era)
        if type(seed) is not int or seed < 0:
            raise ValueError("seed must be a nonnegative integer")
        if user_team is not None:
            from api.teams import ABBREVIATIONS

            key = user_team.strip().casefold()
            user_team = ABBREVIATIONS.get(key, next((team for team in self.teams if team.casefold() == key), None))
            if user_team not in self.squads:
                raise ValueError("user_team must be an active IPL franchise")
        _, applied = self._apply_override(overrides) if overrides is not None else (self.squads, None)
        fixtures = []
        for i, (home, away) in enumerate(self.fixtures):
            home, away = self.teams[home], self.teams[away]
            fixtures.append({"fixture_index": i, "stage": "League", "home": home, "away": away,
                             "venue_canonical": self.squads[home]["home_venue"]})
        playoffs = {}
        for i, (key, stage) in enumerate(PLAYOFF_STAGES.items(), len(fixtures)):
            slot = {"fixture_index": i, "stage": stage, "home": None, "away": None,
                    "venue_canonical": self.playoff_venue or self.squads[self.teams[0]]["home_venue"]}
            fixtures.append(slot)
            playoffs[key] = {**slot, "winner": None, "tiebreak": False}
        standings = [{
            "team": team, "P": 0, "W": 0, "L": 0, "T": 0, "NR": 0, "Pts": 0, "NRR": 0.0,
            "runs_for": 0, "runs_against": 0, "balls_for": 0, "balls_against": 0,
            "qualified": False, "form": [],
        } for team in self.teams]
        return {
            "schema_version": SAVE_SCHEMA_VERSION, "seed": seed, "era": era, "user_team": user_team,
            "squad_season": int(season), "roster_context": self._season_label(season),
            "batting_order_policy": "role_based", "simulation_version": SAVE_SIMULATION_VERSION,
            "overrides_applied": applied, "next_fixture_index": 0, "fixtures": fixtures,
            "completed_fixtures": [], "standings": standings, "playoffs": playoffs,
            "awards": _save_awards({}), "player_totals": {}, "champion": None,
        }

    def _validate_save(self, save):
        if not isinstance(save, dict) or type(save.get("schema_version")) is not int:
            raise ValueError("A versioned season save is required")
        if save["schema_version"] != SAVE_SCHEMA_VERSION:
            raise ValueError("Unsupported season save schema_version")
        if save.get("batting_order_policy") not in (None, "role_based"):
            raise ValueError("Unsupported season save batting order policy")
        simulation_version = save.get("simulation_version", 1)
        if type(simulation_version) is not int or not 1 <= simulation_version <= SAVE_SIMULATION_VERSION:
            raise ValueError("Unsupported season save simulation version")
        BallSimulatorModel._validate_era(save.get("era"))
        if type(save.get("seed")) is not int or save["seed"] < 0:
            raise ValueError("Invalid season save seed")
        cursor = save.get("next_fixture_index")
        length = len(self.fixtures) + len(PLAYOFF_STAGES)
        if type(cursor) is not int or not 0 <= cursor <= length:
            raise ValueError("Invalid season save fixture cursor")
        for key, size in (("fixtures", length), ("completed_fixtures", cursor), ("standings", len(self.teams))):
            rows = save.get(key)
            if not isinstance(rows, list) or len(rows) != size or any(not isinstance(row, dict) for row in rows):
                raise ValueError(f"Invalid season save {key}")
            if key != "standings" and any(type(row.get("fixture_index")) is not int or row["fixture_index"] != i
                                          for i, row in enumerate(rows)):
                raise ValueError(f"Invalid season save {key} order")
        names = [row.get("team") for row in save["standings"]]
        if not all(isinstance(team, str) for team in names) or set(names) != set(self.teams):
            raise ValueError("Invalid season save standings teams")
        standing_counts = ("P", "W", "L", "T", "NR", "Pts", "runs_for", "runs_against", "balls_for", "balls_against")
        for row in save["standings"]:
            nrr, form = row.get("NRR"), row.get("form")
            if (any(type(row.get(key)) is not int or row[key] < 0 for key in standing_counts)
                    or type(nrr) not in (int, float) or not isfinite(nrr)
                    or not isinstance(form, list) or len(form) > 5
                    or any(value not in ("W", "L", "T", "NR") for value in form)
                    or type(row.get("qualified")) is not bool):
                raise ValueError("Invalid season save standings row")
        playoffs = save.get("playoffs")
        if (not isinstance(playoffs, dict) or set(playoffs) != set(PLAYOFF_STAGES)
                or any(not isinstance(value, dict) for value in playoffs.values())):
            raise ValueError("Invalid season save playoff bracket")
        stages = ["League"] * len(self.fixtures) + list(PLAYOFF_STAGES.values())
        for i, (row, stage) in enumerate(zip(save["fixtures"], stages)):
            home, away, venue = row.get("home"), row.get("away"), row.get("venue_canonical")
            if (row.get("stage") != stage or not isinstance(venue, str) or not venue
                    or any(team is not None and team not in self.teams for team in (home, away))
                    or (i < len(self.fixtures) and (home, away) != tuple(self.teams[j] for j in self.fixtures[i]))
                    or (i < cursor and (home is None or away is None or home == away))):
                raise ValueError("Invalid season save fixture")
        totals = save.get("player_totals")
        if not isinstance(totals, dict):
            raise ValueError("Invalid season save player totals")
        total_counts = ("matches", "batting_innings", "batting_slots", "runs", "balls_faced", "fours", "sixes",
                        "fifties", "bowling_innings", "balls_bowled", "runs_conceded", "wickets", "best_wickets",
                        "best_runs")
        for row in totals.values():
            if (not isinstance(row, dict)
                    or any(not isinstance(row.get(key), str) for key in ("player_id", "full_name", "team", "role"))
                    or any(type(row.get(key)) is not bool for key in ("is_keeper", "can_bowl", "is_overseas"))
                    or any(type(row.get(key)) is not int or row[key] < 0 for key in total_counts)
                    or any(type(row.get(key)) not in (int, float) or not isfinite(row[key])
                           for key in ("rating_sum", "total_wpa"))):
                raise ValueError("Invalid season save player total")
        return cursor

    def _save_uses_legacy_model(self, save):
        # The old roster and probability tables keep already-played fixtures
        # reproducible after the default model changes.
        return save.get("simulation_version", 1) == 1 and bool(self.legacy_squads)

    def _save_squads(self, save):
        legacy = self._save_uses_legacy_model(save)
        defaults = self.legacy_squads if legacy else self.squads
        if save.get("simulation_version") == 2 and self.squads_2026:
            defaults = self.squads_2026
        applied = save.get("overrides_applied")
        if applied is None:
            return defaults
        if not isinstance(applied, dict):
            raise ValueError("Invalid season save overrides")
        sorter = self._legacy_batting_order if legacy else self._sort_batting_order
        if save.get("batting_order_policy") != "role_based":
            sorter = list
        return self._apply_override(applied, defaults=defaults, sorter=sorter)[0]

    def _save_match(self, save, fixture, squads, table_cache, *, full):
        i = fixture["fixture_index"]
        seed, weather, tiebreak = map(int, np.random.SeedSequence([save["seed"], i]).generate_state(3))
        home, away, venue = fixture["home"], fixture["away"], fixture["venue_canonical"]
        if home not in squads or away not in squads or home == away:
            raise ValueError("Season fixture must have two distinct franchises")
        league = i < len(self.fixtures)
        if league and weather / 2**32 < self.no_result_rate:
            return {
                "seed": seed, "match_number": i + 1, "team1_name": home, "team2_name": away,
                "venue_canonical": venue, "era": save["era"], "no_result": True,
                "result": {"winner": "no_result", "winner_name": None, "margin_text": "No result",
                           "team1_score_str": None, "team2_score_str": None, "margin_type": "no_result"},
                "batting_first_team": None, "toss": None, "scorecards": None, "player_of_the_match": None,
                "momentum": [], "overs": [], "turning_points": [], "team_stats": None, "phase_stats": None,
                "close_finishes": None, "resolved_plan_ids": None,
            }
        ball = self.ball_model
        batters = tuple(tuple(squads[team]["batting_order"]) for team in (home, away))
        bowlers = tuple(tuple(squads[team]["bowling_options"]) for team in (home, away))
        plans = tuple(self._plan(ids) for ids in bowlers)
        tail_prior = not self._save_uses_legacy_model(save)

        def tables(side, innings):
            other = 1 - side
            key = (batters[side], bowlers[other], plans[other], venue, innings, save["era"])
            if tail_prior:
                return self._tables(*key)
            if key not in table_cache:
                bats, bowls, plan, ground, number, era = key
                types = [ball._bowling_type(pid) for pid in bowls]
                table_cache[key] = ball._simulation_tables(bats, bowls, types, plan, ground, number, era, tail_prior=False)
            return table_cache[key]

        match = ball._play_matchday((home, away), batters, bowlers, plans, venue, seed, save["era"],
                                    "random", self.wp_model, tables, full=full)
        match["match_number"] = i + 1
        if match["result"]["winner"] == "tie":
            weighted = save.get("simulation_version", 1) >= 4
            if weighted:
                probability = _super_over_probability(self._xi_rating(squads[home]), self._xi_rating(squads[away]))
                winning_side = int(tiebreak / 2**32 >= probability)
            else:
                winning_side = tiebreak % 2
            winner = {
                "winner": TEAM_KEYS[winning_side], "winner_name": (home, away)[winning_side],
                "method": "strength_weighted_super_over" if weighted else "seeded_coin_flip",
            }
            if not league:
                match["playoff_tiebreak"] = winner
            elif i >= save["next_fixture_index"] or save["completed_fixtures"][i]["winner"] != "tie":
                match["result"].update(
                    winner=winner["winner"], winner_name=winner["winner_name"], margin_type="super_over",
                    margin_text=f"{winner['winner_name']} won the Super Over" + (" (strength-weighted)" if weighted else ""),
                )
        return match

    def _save_book_players(self, player_totals, fixture, match, squads=None):
        for side, team in zip(TEAM_KEYS, (fixture["home"], fixture["away"])):
            card = match["scorecards"][side]
            batting = {row["player_id"]: (i, row) for i, row in enumerate(card["batting"], 1)}
            bowling = {row["player_id"]: row for row in card["bowling"]}
            squad = squads[team] if squads is not None else None
            lineup = {row["player_id"]: row for row in squad["key_xi"]} if squad else {}
            for pid in dict.fromkeys([*batting, *bowling]):
                slot, bat = batting.get(pid, (0, None))
                bowl = bowling.get(pid)
                did_bat = bat is not None and bat["did_bat"]
                did_bowl = bowl is not None and bowl["deliveries_bowled"] > 0
                if not (did_bat or did_bowl):
                    continue
                line = bat if bat is not None else bowl
                key = f"{team}:{pid}"
                if key not in player_totals:
                    player = self.player_rows[pid]
                    role = player["playing_role"]
                    entry = lineup.get(pid, {})
                    player_totals[key] = {
                        "player_id": pid, "full_name": line["full_name"], "team": team,
                        "role": entry.get("role", _lineup_role(player)), "is_overseas": bool(player["is_overseas"]),
                        "is_keeper": entry.get("is_keeper", isinstance(role, str) and "keeper" in role.casefold()),
                        "can_bowl": pid in squad["bowling_options"] if squad else player["recent_bowling_balls"] >= 24,
                        "matches": 0, "rating_sum": 0.0, "total_wpa": 0.0, "batting_innings": 0,
                        "batting_slots": 0, "runs": 0, "balls_faced": 0, "fours": 0, "sixes": 0, "fifties": 0,
                        "bowling_innings": 0, "balls_bowled": 0, "runs_conceded": 0, "wickets": 0,
                        "best_wickets": 0, "best_runs": 0,
                    }
                total = player_totals[key]
                if line["rating"] is not None:
                    total["matches"] += 1
                    total["rating_sum"] += line["rating"]
                if line["wpa"] is not None:
                    total["total_wpa"] += line["wpa"]
                if did_bat:
                    total["batting_innings"] += 1
                    total["batting_slots"] += slot
                    total["runs"] += bat["runs"]
                    total["balls_faced"] += bat["balls"]
                    total["fours"] += bat["fours"]
                    total["sixes"] += bat["sixes"]
                    total["fifties"] += 50 <= bat["runs"] < 100
                if did_bowl:
                    first = total["bowling_innings"] == 0
                    total["bowling_innings"] += 1
                    total["balls_bowled"] += bowl["balls"]
                    total["runs_conceded"] += bowl["runs"]
                    total["wickets"] += bowl["wickets"]
                    if first or (bowl["wickets"], -bowl["runs"]) > (total["best_wickets"], -total["best_runs"]):
                        total["best_wickets"], total["best_runs"] = bowl["wickets"], bowl["runs"]

    def _save_update_standings(self, standings, fixture, match, squads, priority):
        teams = (fixture["home"], fixture["away"])
        winner = match["result"]["winner"]
        indexed = {row["team"]: row for row in standings}
        for i, (key, team) in enumerate(zip(TEAM_KEYS, teams)):
            row = indexed[team]
            form = "NR" if match["no_result"] else "W" if winner == key else "L"
            row["P"] += 1
            row[form] += 1
            row["Pts"] += {"W": 2, "L": 0, "NR": 1}[form]
            row["form"] = [*row["form"][-4:], form]
            if not match["no_result"]:
                for suffix, side in (("for", i), ("against", 1 - i)):
                    innings = match["scorecards"][TEAM_KEYS[side]]
                    all_out = innings["wickets"] == len(squads[teams[side]]["batting_order"]) - 1
                    row[f"runs_{suffix}"] += innings["total_runs"]
                    row[f"balls_{suffix}"] += 120 if all_out else innings["legal_balls"]
                for_rate = _season_rate(row["runs_for"], row["balls_for"], 6) or 0
                against_rate = _season_rate(row["runs_against"], row["balls_against"], 6) or 0
                row["NRR"] = for_rate - against_rate
        standings.sort(key=lambda row: (-row["Pts"], -row["NRR"], priority[row["team"]]))

    def _save_update_bracket(self, save, i, winner, tiebreak):
        first_playoff = len(self.fixtures)
        if i < first_playoff - 1:
            return
        playoffs = save["playoffs"]
        slots = {key: save["fixtures"][first_playoff + j] for j, key in enumerate(PLAYOFF_STAGES)}

        def assign(stage, **teams):
            slots[stage].update(teams)
            playoffs[stage].update(teams)

        if i == first_playoff - 1:
            a, b, c, d = save["standings"][:4]
            for row in (a, b, c, d):
                row["qualified"] = True
            assign("q1", home=a["team"], away=b["team"])
            assign("eliminator", home=c["team"], away=d["team"])
        elif i >= first_playoff:
            stage = tuple(PLAYOFF_STAGES)[i - first_playoff]
            if tiebreak:
                playoffs[stage]["tiebreak"] = True
            playoffs[stage]["winner"] = winner
            if stage == "q1":
                loser = slots[stage]["away"] if winner == slots[stage]["home"] else slots[stage]["home"]
                assign("q2", home=loser)
                assign("final", home=winner)
            elif stage == "eliminator":
                assign("q2", away=winner)
            elif stage == "q2":
                assign("final", away=winner)
            else:
                save["champion"] = winner

    def advance_season_save(self, save: dict, count: int = 1) -> dict:
        return self._save_context(save)._advance_season_save(save, count)

    def _save_context(self, save):
        if isinstance(save, dict) and save.get("simulation_version") == SAVE_SIMULATION_VERSION:
            if save.get("squad_season") is None:
                raise ValueError("A squad season is required for this save")
            return self._season_context(self._resolve_squad_season(save["squad_season"]))
        return self

    def _advance_season_save(self, save, count):
        cursor = self._validate_save(save)
        if type(count) is not int or not 1 <= count <= len(save["fixtures"]):
            raise ValueError("count must be between 1 and the number of season fixtures")
        state = deepcopy(save)
        end = min(cursor + count, len(state["fixtures"]))
        if cursor == end:
            return state
        squads, table_cache = self._save_squads(state), {}
        rng = np.random.default_rng([state["seed"], len(self.fixtures)])
        priority = dict(zip(self.teams, rng.permutation(len(self.teams))))
        for i in range(cursor, end):
            fixture = state["fixtures"][i]
            match = self._save_match(state, fixture, squads, table_cache, full=False)
            result = match["result"]
            motm = match["player_of_the_match"]
            tiebreak = match.get("playoff_tiebreak")
            winner = tiebreak["winner_name"] if tiebreak else result["winner_name"]
            margin = result["margin_text"]
            if tiebreak:
                outcome = "won the final" if fixture["stage"] == "Final" else "advanced"
                method = "a strength-weighted Super Over" if tiebreak["method"] == "strength_weighted_super_over" else "a seeded tiebreak"
                margin = f"{winner} {outcome} on {method} after a tie"
            state["completed_fixtures"].append({
                **fixture, "venue": fixture["venue_canonical"], "winner": winner, "margin_text": margin,
                "home_score": result["team1_score_str"], "away_score": result["team2_score_str"],
                "motm_name": motm["full_name"] if motm else None, "motm_rating": motm["rating"] if motm else None,
                "no_result": match["no_result"], "tiebreak": bool(tiebreak) or result["margin_type"] == "super_over",
            })
            if not match["no_result"]:
                historical = state.get("simulation_version") == SAVE_SIMULATION_VERSION and state.get("squad_season") != SQUAD_SEASON
                self._save_book_players(state["player_totals"], fixture, match, squads if historical else None)
            if i < len(self.fixtures):
                self._save_update_standings(state["standings"], fixture, match, squads, priority)
            self._save_update_bracket(state, i, winner, tiebreak)
        state["next_fixture_index"] = end
        state["awards"] = _save_awards(state["player_totals"])
        return state

    def replay_save_fixture(self, save: dict, fixture_index: int) -> dict:
        return self._save_context(save)._replay_save_fixture(save, fixture_index)

    def _replay_save_fixture(self, save, fixture_index):
        cursor = self._validate_save(save)
        if type(fixture_index) is not int or not 0 <= fixture_index < cursor:
            raise ValueError("fixture_index must identify a completed season fixture")
        fixture = save["fixtures"][fixture_index]
        result = self._save_match(save, fixture, self._save_squads(save), {}, full=True)
        return {**result, "fixture_index": fixture_index, "stage": fixture["stage"]}

    @lru_cache(maxsize=8)
    def _override_pairs(self, era, changes):
        squads = dict(self.squads)
        changed = set()
        for index, batters, bowlers in changes:
            name = self.teams[index]
            squads[name] = {**squads[name], "batting_order": batters, "bowling_options": bowlers}
            changed.add(index)
        fixtures = set(self.fixtures)
        keys = [key for key in self.pairs[era] if changed.intersection(key[:2])
                and (key[2] == NEUTRAL or key[:2] in fixtures)]
        groups = [[] for _ in range(_PAIR_WORKERS)]
        for key in keys:
            a, b, _ = key
            groups[(min(a, b) + max(a, b)) % _PAIR_WORKERS].append(key)
        futures = [_PAIR_POOL.submit(self._pair_samples, group, squads, era) for group in groups if group]
        return {key: samples for future in futures for key, samples in future.result().items()}


if __name__ == "__main__":
    print(json.dumps(SeasonAndImpactSubModel().train(), indent=2))
