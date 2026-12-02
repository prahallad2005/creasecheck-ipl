"""Live Impact Player tactics and a ball-model-backed IPL season simulator."""

from __future__ import annotations

import base64
import json
import zlib
from copy import deepcopy
from functools import cached_property, lru_cache
from itertools import combinations
from operator import index
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

import numpy as np
from scipy.optimize import linear_sum_assignment

from models.ball_simulator import (
    DEFAULT_ERA, NO_BALL, OUTCOME_RUNS, OVER_PHASES, SIMULATION_ERAS, WICKET, WICKET_BUCKET_BY_COUNT,
    BallSimulatorModel,
)
from models.common import DEFAULT_DB, DEFAULT_MODEL_DIR, connect, load_matches, overs_to_balls
from models.ipl_moneyball import IPLMoneyballModel, RECENT, _appearances
from models.win_probability import WinProbabilityModel
from pipeline.canonicalize import canonical_team

PAIR_SAMPLES = 128
CACHE_VERSION = 1
BASELINE_SCHEMA_VERSION = 1
HOME, NEUTRAL = 0, 1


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


def _scorecard_replacements(db_path, match_ids):
    """Load declared Impact Players from source scorecards when available."""
    archive = Path(db_path).parent.parent / "raw" / "ipl_json.zip"
    if not archive.is_file():
        return {}
    replacements = {}
    with ZipFile(archive) as source:
        filenames = set(source.namelist())
        for match_id in match_ids:
            file = f"{match_id}.json"
            if file not in filenames:
                continue
            match = json.loads(source.read(file))
            people = match["info"]["registry"]["people"]
            for innings in match["innings"]:
                for over in innings.get("overs", []):
                    for ball in over["deliveries"]:
                        for swap in ball.get("replacements", {}).get("match", []):
                            if swap.get("reason") == "impact_player" and swap["in"] in people:
                                replacements[match_id, canonical_team(swap["team"])] = (
                                    people[swap["in"]], "Batter" if innings["team"] == swap["team"] else "Bowler",
                                )
    return replacements


def _audit(db_path, teams, players):
    matches = load_matches(db_path)
    matches = matches[matches.season.between(RECENT, 2026)]
    declared = _scorecard_replacements(db_path, matches.match_id)
    appearances = _appearances(db_path, RECENT)
    appeared = {key: rows for key, rows in appearances.groupby(["match_id", "team"], sort=False)}
    records = []
    for team in teams:
        games = matches[(matches.team1 == team) | (matches.team2 == team)]
        subs, without, with_sub = [], [], []
        inferred = 0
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
            else:
                without.append(won)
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
        records.append({
            "team": team, "matches_2023_26": len(games), "impact_sub_matches": len(subs),
            "inferred_impact_sub_matches": inferred, "usage_pct": pct([1] * len(subs) + [0] * len(without)),
            "batter_sub_pct": pct([role == "Batter" for _, role, _, _ in subs]),
            "bowler_sub_pct": pct([role == "Bowler" for _, role, _, _ in subs]),
            "win_pct_with_sub": pct(with_sub), "win_pct_without_sub": pct(without),
            "avg_sub_runs": round(float(np.mean([s[2] for s in subs])), 2) if subs else 0,
            "avg_sub_wickets": round(float(np.mean([s[3] for s in subs])), 2) if subs else 0,
            "most_used_subs": [{"player_id": pid, "full_name": players.get(pid, {}).get("full_name", pid),
                                "matches": uses[pid]} for pid in top],
        })
    return records


def _season_fixture_context(db_path, squads):
    """Keep real league pairings and assign seven home fixtures per side."""
    with connect(db_path) as con:
        games = con.execute("""
            SELECT team1, team2, venue_canonical, stage FROM matches JOIN match_stages USING (match_id)
            WHERE season = (SELECT max(season) FROM matches) ORDER BY date, match_id
        """).fetchall()
        no_result, total = con.execute("""
            SELECT count(*) FILTER (WHERE result_type = 'no result'), count(*)
            FROM matches JOIN match_stages USING (match_id) WHERE season >= ? AND NOT is_playoff
        """, [RECENT]).fetchone()
    teams = list(squads)
    ids = {team: i for i, team in enumerate(teams)}
    home_slots = np.repeat(np.arange(len(teams)), 7)
    league = [(one, two, venue) for one, two, venue, stage in games if stage == "League"]
    neutral = next((venue for _, _, venue, stage in games if stage == "Final"), None)
    weather_rate = no_result / max(total, 1)
    if len(league) == len(home_slots):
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
    fixtures = [(i, (i + distance) % len(teams)) for i in range(len(teams)) for distance in range(1, 8)]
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


class SeasonAndImpactSubModel:
    """Evaluate a live substitution and sample full seasons from cached innings."""

    def __init__(self, *, moneyball=None, ball_sim=None, win_prob=None):
        if moneyball is not None:
            self.moneyball = moneyball
        if ball_sim is not None:
            self.ball_model = ball_sim
        if win_prob is not None:
            self.wp_model = win_prob

    def train(self, db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        self._initialize(out_dir, db_path)
        self.squads = self.moneyball.get_default_squads()
        self.teams = list(self.squads)
        self.fixtures, self.playoff_venue, self.no_result_rate = _season_fixture_context(self.db_path, self.squads)
        self.history = _audit(self.db_path, self.teams, self.player_rows)
        self.pairs = {}
        keys = self._pair_keys()
        for era in SIMULATION_ERAS:
            self.pairs[era] = {}
            for offset in range(0, len(keys), 27):
                self.pairs[era].update(self._pair_samples(keys[offset:offset + 27], self.squads, era))
        directory = Path(out_dir)
        (directory / "impact_sub_history.json").write_text(
            json.dumps(self.history, indent=2) + "\n", encoding="utf-8",
        )
        artifact = {
            "version": CACHE_VERSION, "squads": self.squads, "teams": self.teams, "fixtures": self.fixtures,
            "playoff_venue": self.playoff_venue, "no_result_rate": self.no_result_rate, "samples_per_pair": PAIR_SAMPLES,
            "pair_columns": ["team_a_runs", "team_b_runs", "team_a_nrr_balls", "team_b_nrr_balls"],
            "pair_samples": {era: _encode_pairs(pairs) for era, pairs in self.pairs.items()},
        }
        (directory / "season_rosters.json").write_text(json.dumps(artifact) + "\n", encoding="utf-8")
        return {"teams": len(self.teams), "league_fixtures": len(self.fixtures), "playoff_matches": 4,
                "samples_per_pair": PAIR_SAMPLES, "precomputed_pairs": len(self.pairs[DEFAULT_ERA]),
                "eras": list(self.pairs), "historical_impact_subs": sum(r["impact_sub_matches"] for r in self.history)}

    def _initialize(self, model_dir, db_path):
        self.model_dir = Path(model_dir)
        self.db_path = Path(db_path)

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR,
             db_path: str | Path = DEFAULT_DB, *, moneyball=None, ball_sim=None, win_prob=None) -> SeasonAndImpactSubModel:
        model = cls(moneyball=moneyball, ball_sim=ball_sim, win_prob=win_prob)
        model._initialize(model_dir, db_path)
        path = Path(model_dir)
        artifact = json.loads((path / "season_rosters.json").read_text(encoding="utf-8"))
        if artifact["version"] != CACHE_VERSION or artifact["samples_per_pair"] != PAIR_SAMPLES:
            raise ValueError("Rebuild the season cache with python -m models.season_simulator")
        model.squads = artifact["squads"]
        model.teams = artifact["teams"]
        model.fixtures = [tuple(pair) for pair in artifact["fixtures"]]
        model.playoff_venue = artifact["playoff_venue"]
        model.no_result_rate = artifact["no_result_rate"]
        model.pairs = {era: _decode_pairs(data) for era, data in artifact["pair_samples"].items()}
        model.history = json.loads((path / "impact_sub_history.json").read_text(encoding="utf-8"))
        return model

    @cached_property
    def moneyball(self):
        return IPLMoneyballModel.load(self.model_dir, self.db_path)

    @cached_property
    def ball_model(self):
        return BallSimulatorModel.load(self.model_dir)

    @cached_property
    def wp_model(self):
        return WinProbabilityModel.load(self.model_dir)

    @cached_property
    def player_rows(self):
        cols = ["player_id", "full_name", "primary_role", "is_overseas", "recent_bowling_balls",
                "bowling_balls", "bowling_raa", "pp_bowl", "pp_bowl_balls", "middle_spin", "middle_spin_balls",
                "death_bowl", "death_bowl_balls"]
        return self.moneyball.war[cols].set_index("player_id").to_dict("index")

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

    def _pair_keys(self):
        total = len(self.teams)
        return [(i, j, HOME) for i in range(total) for j in range(total) if i != j] + [
            (i, j, NEUTRAL) for i, j in combinations(range(total), 2)
        ]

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
            batches, draws = [], []
            for first, second, venue, seeds in groups:
                batting, bowling = (first, second) if innings == 1 else (second, first)
                batters, bowlers = tuple(batting["batting_order"]), tuple(bowling["bowling_options"])
                batches.append(self._tables(batters, bowlers, self._plan(bowlers), venue, innings, era))
                draws.append(_draws(seeds[innings - 1], half))
            # The no-ball hit distribution and wicket credit are league-level tables.
            outcomes, delivery, dots = (np.stack(columns) for columns in list(zip(*batches))[:3])
            tables = outcomes, delivery, dots, *batches[0][3:]
            scores, _, balls, _ = _runs_from_ball_tables(
                tables, None, np.concatenate(draws, axis=-1), target=target, samples_per_group=half,
            )
            return scores, balls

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

    def recommend_impact_sub(self, batting_team_batters: list[str], bowling_team_bowlers: list[str],
                             sub_candidates: list[str], side: str, venue_canonical: str, innings: int,
                             over: float, runs: int, wickets: int, target: int | None = None,
                             era: str = DEFAULT_ERA, n_sims: int = 600, seed: int = 42) -> dict:
        start = perf_counter()
        ball = self.ball_model
        ball._validate_era(era)
        if side not in ("batting", "bowling", "auto"):
            raise ValueError("side must be batting, bowling or auto")
        ball._validate_players(batting_team_batters, 7, 11, "batting order")
        ball._validate_players(bowling_team_bowlers, 5, 11, "bowling options")
        ball._validate_players(sub_candidates, 0, len(ball.players), "sub candidates")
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

        baseline, _ = simulate(batters, bowlers, plan)
        sides = {"batting": baseline, "bowling": 1 - baseline}
        next_slot = wickets + 2
        weak_bowler = self._weakest_bowler(bowlers, plan, start_ball) if not complete else None
        records = []
        rejected = []
        for pid in sub_candidates:
            row = self.player_rows[pid]
            role, name = row["primary_role"], row["full_name"]
            if pid in batters or pid in bowlers:
                rejected.append({"player_id": pid, "reason": "Player already appears in the match state."})
                continue
            options = []
            if not complete and side in ("auto", "batting") and role != "Bowler" and next_slot < len(batters):
                replaced = batters[-1]
                lineup = (*batters[:next_slot], pid, *batters[next_slot:-1])
                probability, contribution = simulate(lineup, bowlers, plan, batter_slot=next_slot)
                reason = f"{name} replaces {self.player_rows[replaced]['full_name']} and bats at position {next_slot + 1}."
                options.append(("batting", probability, contribution, reason, replaced))
            if side in ("auto", "bowling") and role != "Batter" and weak_bowler is not None:
                replaced = bowlers[weak_bowler]
                first_full_over = (start_ball + 5) // 6
                new_plan = plan
                new_bowlers = (*bowlers[:weak_bowler], pid, *bowlers[weak_bowler + 1:])
                if start_ball % 6 and plan[start_ball // 6] == weak_bowler:
                    # The outgoing bowler finishes the current over.
                    new_plan = (*[len(bowlers) if i == weak_bowler else i for i in plan[:first_full_over]],
                                *plan[first_full_over:])
                    new_bowlers = (*new_bowlers, replaced)
                batting_win, contribution = simulate(batters, new_bowlers, new_plan, bowler_slot=weak_bowler)
                overs = plan[first_full_over:].count(weak_bowler)
                name_out = self.player_rows[replaced]["full_name"]
                reason = f"{name} takes {overs} remaining scheduled over{'s' if overs != 1 else ''} from {name_out}."
                options.append(("bowling", 1 - batting_win, contribution, reason, replaced))
            if not options:
                rejected.append({"player_id": pid, "reason": "No eligible batting slot or bowling overs remain for this role."})
                continue
            chosen, probability, contribution, reason, replaced = max(options, key=lambda row: row[1] - sides[row[0]])
            records.append({
                "player_id": pid, "full_name": name, "side": chosen, "sub_role": role,
                "replaced_player_id": replaced, "expected_win_prob": round(probability, 6),
                "wp_gain_vs_no_sub": round(probability - sides[chosen], 6),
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
            "recommendations": records, "ineligible_candidates": rejected,
            "recommended_player_id": best["player_id"] if best and best["wp_gain_vs_no_sub"] > 0 else None,
            "runtime_ms": round(1000 * (perf_counter() - start), 2),
        }

    def _apply_override(self, overrides):
        from api.teams import ABBREVIATIONS

        team = overrides.get("team")
        if isinstance(team, str):
            key = team.strip().casefold()
            team = ABBREVIATIONS.get(key, next((name for name in self.squads if name.casefold() == key), team))
        if team not in self.squads:
            raise ValueError("Override team must be an active IPL franchise")
        squad = self.squads[team]
        custom = overrides.get("custom_xi_ids")
        if custom is not None:
            if overrides.get("remove_player_id") is not None or overrides.get("replacement_player_id") is not None:
                raise ValueError("Supply custom_xi_ids or a single-player replacement")
            return self._apply_custom_xi(team, custom)
        removed = overrides.get("remove_player_id")
        if removed not in squad["batting_order"]:
            raise ValueError("remove_player_id must be in the selected team's XI")
        replacement = overrides.get("replacement_player_id")
        players = self.player_rows
        remaining = [pid for pid in squad["batting_order"] if pid != removed]
        overseas = sum(players[pid]["is_overseas"] for pid in remaining)
        removed_bowler = removed in squad["bowling_options"]

        def eligible(pid):
            return pid in self.ball_model.players and pid not in squad["batting_order"] and (
                not players[pid]["is_overseas"] or overseas < 4
            )

        if replacement is None:
            choices = [pid for pid in squad["reserves"] if eligible(pid)]
            if not choices:
                raise ValueError("No eligible squad reserve can replace the removed player")
            replacement = max(choices, key=lambda pid: (
                removed_bowler == (players[pid]["recent_bowling_balls"] >= 24),
                players[pid]["primary_role"] == players[removed]["primary_role"],
            ))
        elif not eligible(replacement):
            raise ValueError("replacement_player_id must be a distinct eligible player under the overseas cap")
        updated = dict(squad)
        batters = [replacement if pid == removed else pid for pid in squad["batting_order"]]
        bowlers = [pid for pid in squad["bowling_options"] if pid != removed]
        if players[replacement]["recent_bowling_balls"] >= 24 and (removed_bowler or len(bowlers) < 6):
            slot = squad["bowling_options"].index(removed) if removed_bowler else len(bowlers)
            bowlers.insert(slot, replacement)
        if len(bowlers) < 5:
            reserve_bowlers = sorted((pid for pid in batters if pid not in bowlers),
                                     key=lambda pid: -players[pid]["recent_bowling_balls"])
            bowlers.extend(reserve_bowlers[:5 - len(bowlers)])
        updated.update({
            "xi_ids": batters, "batting_order": batters, "bowling_options": bowlers,
            "key_xi": [{"player_id": pid, "full_name": players[pid]["full_name"],
                        "role": players[pid]["primary_role"]} for pid in batters],
        })
        return {**self.squads, team: updated}, {
            "team": team, "remove_player_id": removed, "replacement_player_id": replacement,
            "replacement_from_reserves": overrides.get("replacement_player_id") is None,
        }

    def _apply_custom_xi(self, team, custom):
        squad = self.squads[team]
        if not isinstance(custom, list) or len(custom) != 11 or any(not isinstance(pid, str) for pid in custom):
            raise ValueError("custom_xi_ids must contain 11 distinct valid player IDs")
        if len(set(custom)) != 11:
            raise ValueError("custom_xi_ids must contain 11 distinct valid player IDs")
        applied = {"team": team, "custom_xi_ids": list(custom)}
        if custom == squad["batting_order"]:
            return self.squads, applied
        players = self.player_rows
        if any(pid not in players or pid not in self.ball_model.players for pid in custom):
            raise ValueError("custom_xi_ids must contain 11 distinct valid player IDs")
        if sum(players[pid]["is_overseas"] for pid in custom) > 4:
            raise ValueError("custom_xi_ids exceeds the four-player overseas limit")
        if set(custom) == set(squad["batting_order"]):
            bowlers = squad["bowling_options"]
        else:
            bowlers = sorted(custom, key=lambda pid: -players[pid]["recent_bowling_balls"])
            options = sum(players[pid]["recent_bowling_balls"] >= 24 for pid in bowlers)
            bowlers = bowlers[:min(6, max(5, options))]
        updated = {**squad, "xi_ids": custom, "batting_order": custom, "bowling_options": bowlers,
                   "key_xi": [{"player_id": pid, "full_name": players[pid]["full_name"],
                               "role": players[pid]["primary_role"]} for pid in custom]}
        return {**self.squads, team: updated}, applied

    def _season_results(self, squads, pairs, n_seasons, seed):
        rng = np.random.default_rng(seed)
        shape = (n_seasons, len(self.teams))
        wins = np.zeros(shape, dtype=np.int8)
        points = np.zeros_like(wins)
        runs_for, runs_against, overs_for, overs_against = (
            np.zeros(shape, dtype=np.int32) for _ in range(4)
        )
        no_results = rng.random((len(self.fixtures), n_seasons)) < self.no_result_rate
        sample_rows = rng.integers(PAIR_SAMPLES, size=no_results.shape)
        for i, (home, away) in enumerate(self.fixtures):
            a, b, balls_a, balls_b = (pairs[home, away, HOME][sample_rows[i]] * (~no_results[i, :, None])).T
            win_a, win_b = a > b, b > a
            equal = a == b
            wins[:, home] += win_a
            wins[:, away] += win_b
            points[:, home] += 2 * win_a + equal
            points[:, away] += 2 * win_b + equal
            for metric, left, right in ((runs_for, a, b), (runs_against, b, a),
                                        (overs_for, balls_a, balls_b), (overs_against, balls_b, balls_a)):
                metric[:, home] += left
                metric[:, away] += right
        nrr = 6 * (
            runs_for / np.maximum(overs_for, 1) - runs_against / np.maximum(overs_against, 1)
        )
        order = np.lexsort((rng.random(shape), -nrr, -points), axis=1)
        playoff, top_two = order[:, :4], order[:, :2]
        samples = np.zeros((len(self.teams), len(self.teams), PAIR_SAMPLES), dtype=np.int8)
        for a, b in combinations(range(len(self.teams)), 2):
            matrix = pairs[a, b, NEUTRAL]
            decision = np.sign(matrix[:, 0] - matrix[:, 1])
            samples[a, b], samples[b, a] = decision, -decision
        playoff_samples = rng.integers(PAIR_SAMPLES, size=(4, n_seasons))
        super_overs = rng.random((4, n_seasons)) < 0.5

        def advance(a, b, stage):
            decision = samples[a, b, playoff_samples[stage]]
            return np.where((decision > 0) | ((decision == 0) & super_overs[stage]), a, b)

        first, second, third, fourth = playoff.T
        q1 = advance(first, second, 0)
        eliminator = advance(third, fourth, 1)
        q2 = advance(np.where(q1 == first, second, first), eliminator, 2)
        champions = advance(q1, q2, 3)

        def probability(indices):
            return np.bincount(np.ravel(indices), minlength=len(self.teams)) / n_seasons

        playoff_prob = probability(playoff)
        top2_prob = probability(top_two)
        final_prob = probability(np.concatenate((q1, q2)))
        title_prob = probability(champions)
        return [{
            "team": team, "home_venue": squads[team]["home_venue"],
            "avg_wins": round(float(wins[:, i].mean()), 6), "avg_points": round(float(points[:, i].mean()), 6),
            "avg_nrr": round(float(nrr[:, i].mean()), 6), "playoff_prob": float(playoff_prob[i]),
            "top2_prob": float(top2_prob[i]), "final_prob": float(final_prob[i]), "title_prob": float(title_prob[i]),
            "key_xi": deepcopy(squads[team]["key_xi"]),
        } for i, team in enumerate(self.teams)]

    def simulate_season(self, n_seasons: int = 300, era: str = DEFAULT_ERA, seed: int = 42,
                        overrides: dict | None = None) -> dict:
        start = perf_counter()
        BallSimulatorModel._validate_era(era)
        try:
            n_seasons, seed = index(n_seasons), index(seed)
        except TypeError as error:
            raise ValueError("n_seasons and seed must be integers") from error
        if not 100 <= n_seasons <= 2000 or seed < 0:
            raise ValueError("Choose 100-2000 seasons and a nonnegative seed")
        pairs = self.pairs[era]
        squads, applied = self.squads, None
        if overrides is not None:
            squads, applied = self._apply_override(overrides)
            if squads is not self.squads:
                team_index = self.teams.index(applied["team"])
                updated = squads[applied["team"]]
                changed = self._override_pairs(
                    era, team_index, tuple(updated["batting_order"]), tuple(updated["bowling_options"]),
                )
                pairs = {**pairs, **changed}
        standings = self._season_results(squads, pairs, n_seasons, seed)
        result = {
            "n_seasons": n_seasons, "era": era, "seed": seed, "league_matches": len(self.fixtures),
            "playoff_matches": 4, "overrides_applied": applied,
            "standings": sorted(standings, key=lambda row: (-row["title_prob"], -row["avg_points"], row["team"])),
        }
        if applied:
            baseline = self._season_results(self.squads, self.pairs[era], n_seasons, seed)
            metrics = ("title_prob", "playoff_prob", "top2_prob", "avg_wins")
            result["baseline_comparison"] = [
                {"team": current["team"], **{f"{metric}_delta": round(current[metric] - previous[metric], 6)
                                            for metric in metrics}}
                for current, previous in zip(standings, baseline)
            ]
        result["runtime_ms"] = round(1000 * (perf_counter() - start), 2)
        return result

    @lru_cache(maxsize=8)
    def _override_pairs(self, era, team, batters, bowlers):
        name = self.teams[team]
        squads = {**self.squads, name: {**self.squads[name], "batting_order": batters, "bowling_options": bowlers}}
        fixtures = set(self.fixtures)
        keys = []
        for rival in range(len(self.teams)):
            if rival == team:
                continue
            left, right = sorted((team, rival))
            keys.append((left, right, NEUTRAL))
            keys.extend((home, away, HOME) for home, away in ((team, rival), (rival, team))
                        if (home, away) in fixtures)
        return self._pair_samples(keys, squads, era)


if __name__ == "__main__":
    print(json.dumps(SeasonAndImpactSubModel().train(), indent=2))
