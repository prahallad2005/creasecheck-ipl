"""Chronological player skills and a sign-constrained adjustment to IPL win probability."""

from __future__ import annotations

from models.player_names import display_name

import json
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

import joblib
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit, logit
from sklearn.metrics import brier_score_loss, roc_auc_score
from threadpoolctl import threadpool_limits

from models.common import (
    DEFAULT_DB, DEFAULT_MODEL_DIR, TRAIN_LAST_SEASON, clean_match_ids, connect, load_deliveries,
    overs_to_balls, phase_for_over, player_lookup,
)
from models.impact_model import _wickets_bucket
from models.win_probability import WinProbabilityModel
from pipeline.canonicalize import canonical_team

PRIOR_BALLS = 180
SKILL_LIMIT = 0.35
WICKET_VALUE = 10.0
MIN_SKILL_COEF = 0.05
NEXT_OVER_WEIGHT = 0.75  # The over's actual runs and wickets still vary around the rating.
SKILL_FEATURES = ("crease_batting_skill", "remaining_batting_depth", "remaining_bowling_strength")


def _before_day(frame: pd.DataFrame, keys: list[str], columns: list[str]) -> pd.DataFrame:
    """Broadcast group totals over dates strictly earlier than each row's date."""
    group_date = [*keys, "date"]
    daily = frame.groupby(group_date, dropna=False)[columns].sum().reset_index()
    daily = daily.sort_values("date", kind="stable")
    cumulative = daily.groupby(keys, dropna=False)[columns].cumsum()
    daily[columns] = cumulative - daily[columns]
    past = frame[group_date].merge(daily, on=group_date, how="left", sort=False)[columns]
    return past.set_axis(frame.index)


def _skill_history(d: pd.DataFrame) -> tuple[dict, dict]:
    """Pre-date batting and bowling ratings, plus all results for live prediction."""
    outcomes = pd.DataFrame({
        "date": d.date, "innings": d.innings, "phase": d.phase,
        "wickets_bucket": _wickets_bucket(d.team_wickets_before),
        "bat_balls": d.is_batter_ball.astype(int), "bowl_balls": d.is_legal_ball.astype(int),
        "bat_runs": d.runs_batter * d.is_batter_ball,
        "bowl_runs": d.runs_conceded, "wickets": d.is_bowler_wicket.astype(int),
    })
    counts = ["bat_balls", "bowl_balls", "bat_runs", "bowl_runs", "wickets"]
    league = outcomes.assign(league=0)
    earlier = _before_day(league, ["league"], counts)
    # Fixed opening-day anchors and prior-day league rates stabilize sparse match states.
    opening = (1.18, 1.26, 0.045)
    bat_rate = (earlier.bat_runs + 600 * opening[0]) / (earlier.bat_balls + 600)
    bowl_rate = (earlier.bowl_runs + 600 * opening[1]) / (earlier.bowl_balls + 600)
    wicket_rate = (earlier.wickets + 600 * opening[2]) / (earlier.bowl_balls + 600)
    state = _before_day(outcomes, ["innings", "phase", "wickets_bucket"], counts)
    x_bat = (state.bat_runs + 180 * bat_rate) / (state.bat_balls + 180)
    x_bowl = (state.bowl_runs + 180 * bowl_rate) / (state.bowl_balls + 180)
    x_wickets = (state.wickets + 180 * wicket_rate) / (state.bowl_balls + 180)
    batting = outcomes.bat_runs - x_bat * outcomes.bat_balls
    bowling = (x_bowl * outcomes.bowl_balls - outcomes.bowl_runs
               + WICKET_VALUE * (outcomes.wickets - x_wickets * outcomes.bowl_balls))

    history, latest = {}, {}
    for role, ids, residual in (("bat", d.batter_id, batting), ("bowl", d.bowler_id, bowling)):
        daily = pd.DataFrame({"date": d.date, "player_id": ids, "residual": residual,
                              "balls": outcomes[f"{role}_balls"]})
        daily = daily.groupby(["date", "player_id"])[["residual", "balls"]].sum().reset_index()
        history[role] = {date: list(day[["player_id", "residual", "balls"]].itertuples(index=False, name=None))
                         for date, day in daily.groupby("date", sort=False)}
        totals = daily.groupby("player_id")[["residual", "balls"]].sum()
        latest[role] = (totals.residual / (totals.balls + PRIOR_BALLS)).clip(-SKILL_LIMIT, SKILL_LIMIT).to_dict()
    return history, latest


def _phase_bowling_skills(d: pd.DataFrame, ratings: dict) -> dict:
    """Runs saved per ball, including wickets, with sparse splits shrunk to career skill."""
    keys = ["season", "innings", "phase"]
    outcomes = d[[*keys, "bowler_id"]].assign(balls=d.is_legal_ball.astype(int),
                                             cost=d.runs_conceded - WICKET_VALUE * d.is_bowler_wicket)
    league = outcomes.groupby(keys, observed=True)[["cost", "balls"]].sum()
    par = (league.cost / league.balls.clip(lower=1)).rename("par")
    outcomes = outcomes.join(par, on=keys)
    outcomes["saved"] = outcomes.par * outcomes.balls - outcomes.cost
    totals = outcomes.groupby(["bowler_id", "phase"], observed=True)[["saved", "balls"]].sum()
    return {(pid, phase): float(np.clip((row.saved + PRIOR_BALLS * ratings.get(pid, 0.0)) /
                                        (row.balls + PRIOR_BALLS), -SKILL_LIMIT, SKILL_LIMIT))
            for (pid, phase), row in totals.iterrows()}


def _match_lineups(db_path: str | Path) -> dict:
    """Read starting XIs and timestamped match substitutions from the source archive."""
    archive = Path(db_path).resolve().parent.parent / "raw" / "ipl_json.zip"
    if not archive.is_file():
        return {}
    lineups = {}
    with ZipFile(archive) as source:
        for file in source.namelist():
            if not file.endswith(".json"):
                continue
            match = json.loads(source.read(file))
            info = match["info"]
            ids = info["registry"]["people"]
            squads = {canonical_team(team): {ids[p] for p in players if p in ids}
                      for team, players in info["players"].items()}
            changes = {}
            for innings, played in enumerate(match["innings"][:2], start=1):
                for over in played["overs"]:
                    for ball, delivery in enumerate(over["deliveries"], start=1):
                        for sub in delivery.get("replacements", {}).get("match", []):
                            incoming, outgoing = ids.get(sub["in"]), ids.get(sub.get("out"))
                            team = canonical_team(sub["team"])
                            if incoming is None or team not in squads:
                                continue
                            # The archive includes eventual substitutes in its match roster.
                            squads[team].discard(incoming)
                            changes.setdefault((innings, over["over"], ball), []).append((team, incoming, outgoing))
            lineups[Path(file).stem] = (squads, changes)
    return lineups


def _state_skills(d: pd.DataFrame, history: dict, lineups: dict) -> np.ndarray:
    """Walk deliveries in match order, updating skills only after the entire date."""
    result = np.zeros((len(d), len(SKILL_FEATURES)))
    totals: dict[str, dict] = {"bat": {}, "bowl": {}}
    ratings: dict[str, dict] = {"bat": {}, "bowl": {}}
    columns = ["batting_team", "bowling_team", "over_num", "ball_in_over", "batter_id",
               "non_striker_id", "bowler_id", "is_legal_ball", "player_out_id", "wicket_kind",
               "team_wickets_before"]
    # load_deliveries provides a RangeIndex in date, match, innings and delivery order.
    for date, day in d.groupby("date", sort=True):
        bat, bowl = ratings["bat"], ratings["bowl"]
        for match_id, match in day.groupby("match_id", sort=False):
            starters, changes = lineups.get(match_id, ({}, {}))
            eligible = {team: set(ids) for team, ids in starters.items()}
            for innings, period in match.groupby("innings", sort=False):
                dismissed, used = set(), {}
                for i, side, field, over, ball, striker, partner, bowler, legal, out, kind, wickets in (
                    period[columns].itertuples()
                ):
                    for team, incoming, outgoing in changes.get((innings, over, ball), ()):
                        eligible[team].discard(outgoing)
                        eligible[team].add(incoming)
                    batting_side = eligible.setdefault(side, set())
                    batting_side.update(p for p in (striker, partner) if p is not None)
                    batters = batting_side.difference(dismissed)
                    # Team selection and earlier bowling are observable. A future first
                    # over by a debut bowler is never used to decide today's attack.
                    bowling_side = eligible.setdefault(field, set())
                    attack = bowling_side.intersection(bowl)
                    attack.update(bowling_side.intersection(used))
                    if bowler is not None:
                        bowling_side.add(bowler)
                        attack.add(bowler)
                    quotas = [(bowl.get(p, 0.0), max(24 - used.get(p, 0), 0)) for p in sorted(attack)]
                    quota = sum(n for _, n in quotas)
                    result[i] = (
                        0.6 * bat.get(striker, 0.0) + 0.4 * bat.get(partner, 0.0),
                        sum(bat.get(p, 0.0) for p in sorted(batters)) / len(batters) if batters and wickets < 10 else 0.0,
                        sum(skill * n for skill, n in quotas) / quota if quota else 0.0,
                    )
                    if legal and bowler is not None:
                        used[bowler] = used.get(bowler, 0) + 1
                    if out is not None and kind not in {"retired hurt", "retired not out"}:
                        dismissed.add(out)
        for role in totals:
            for pid, residual, balls in history[role].get(date, ()):
                old_residual, old_balls = totals[role].get(pid, (0.0, 0))
                total = totals[role][pid] = (old_residual + residual, old_balls + balls)
                ratings[role][pid] = float(np.clip(total[0] / (total[1] + PRIOR_BALLS), -SKILL_LIMIT, SKILL_LIMIT))
    return result


def _design(skills: np.ndarray, balls_remaining, wickets, innings: int) -> np.ndarray:
    balls = np.clip(np.asarray(balls_remaining, dtype=float), 0, 120)
    # The smooth time weight tapers to zero at the end of the innings.
    time = balls / (balls + 18)
    if innings == 1:
        time *= np.asarray(wickets) < 10
    return skills * np.asarray([1.0, 1.0, -1.0]) * time[..., None]


def _adjust(context: np.ndarray, shift: np.ndarray, active: np.ndarray) -> np.ndarray:
    # Retain the context model's settled chases and tied terminal score exactly.
    offset = logit(np.clip(context, 1e-10, 1 - 1e-10))
    return np.where(active & (context > 0) & (context < 1) & (shift != 0), expit(offset + shift), context)


def _fit_residual(context: np.ndarray, design: np.ndarray, labels, match_ids) -> np.ndarray:
    labels = np.asarray(labels, dtype=float)
    weights = 1.0 / match_ids.map(match_ids.value_counts()).to_numpy(dtype=float)
    offset = logit(np.clip(context, 1e-10, 1 - 1e-10))
    ridge = 0.25

    def loss(coef: np.ndarray) -> tuple[float, np.ndarray]:
        z = offset + design @ coef
        error = weights * (expit(z) - labels)
        value = np.sum(weights * (np.logaddexp(0, z) - labels * z)) + 0.5 * ridge * (coef @ coef)
        return float(value), design.T @ error + ridge * coef

    # A small positive slope keeps each feature direction strict in active states.
    fit = minimize(loss, np.full(len(SKILL_FEATURES), MIN_SKILL_COEF), method="L-BFGS-B", jac=True,
                   bounds=[(MIN_SKILL_COEF, None)] * len(SKILL_FEATURES))
    if not fit.success:
        raise RuntimeError(f"Player-aware residual fit failed: {fit.message}")
    return fit.x


class PlayerAwareWinProbModel:
    """Keep the context surface fixed and learn a monotone player-strength logit adjustment."""

    def __init__(self) -> None:
        self.context = WinProbabilityModel()
        self.skills: dict = {}
        self.players: dict = {}
        self.coefs: dict[int, np.ndarray] = {}
        self.metrics: dict = {}

    @staticmethod
    def _context_prob(context: WinProbabilityModel, part: pd.DataFrame, innings: int) -> np.ndarray:
        return context.batting_win_prob(
            innings, part.balls_remaining, part.runs, part.wickets, part.era_par_score, part.venue_par_score,
            part.venue_chase_win_rate, part.target if innings == 2 else None,
        )

    def train(self, db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        d = load_deliveries(db_path)
        history, self.skills = _skill_history(d)
        self.skills["bowl_phase"] = _phase_bowling_skills(d, self.skills["bowl"])
        self.players = player_lookup(db_path)
        lineups = _match_lineups(db_path)
        skills = _state_skills(d, history, lineups)
        context = self.context
        context.match_context, context.live_context = context.build_match_context(db_path)
        frame = context._training_frame(db_path)
        valid = d.match_id.isin(clean_match_ids(db_path)) & d.batting_team_won.notna()
        # The context frame keeps delivery order and appends first-innings terminal states.
        frame[list(SKILL_FEATURES)] = np.pad(skills[valid], ((0, len(frame) - int(valid.sum())), (0, 0)))
        train = frame[frame.season <= TRAIN_LAST_SEASON]
        test = frame[frame.season > TRAIN_LAST_SEASON]
        metrics: dict = {
            "train_seasons": sorted(int(year) for year in train.season.unique()),
            "test_seasons": sorted(int(year) for year in test.season.unique()),
            "sample_counts": {"train_matches": train.match_id.nunique(), "test_matches": test.match_id.nunique(),
                              "matches_with_starting_lineups": int(d[d.match_id.isin(lineups)].match_id.nunique())},
            "context_only": {}, "player_aware": {},
        }

        residual_seconds = 0.0
        # The wide context fit and the three-column residual both use BLAS.
        with threadpool_limits(limits=1, user_api="blas"):
            for evaluation in (True, False):
                fitting = train if evaluation else frame
                context._fit_par_curves(db_path, TRAIN_LAST_SEASON if evaluation else int(frame.season.max()))
                context.inn1, context.inn2 = context._fit_pair(fitting)
                for innings in (1, 2):
                    part = fitting[fitting.innings == innings]
                    p = self._context_prob(context, part, innings)
                    x = _design(part[list(SKILL_FEATURES)].to_numpy(), part.balls_remaining, part.wickets, innings)
                    start = perf_counter()
                    coef = _fit_residual(p, x, part.y, part.match_id)
                    residual_seconds += perf_counter() - start
                    if not evaluation:
                        self.coefs[innings] = coef
                        continue
                    held = test[test.innings == innings]
                    p = self._context_prob(context, held, innings)
                    x = _design(held[list(SKILL_FEATURES)].to_numpy(), held.balls_remaining, held.wickets, innings)
                    adjusted = _adjust(p, x @ coef, held.balls_remaining.to_numpy() > 0)
                    # A negative adjustment cannot make surviving worse than being all out.
                    penalized = adjusted < p
                    if innings == 1 and penalized.any():
                        all_out = held.loc[penalized].assign(wickets=10)
                        adjusted[penalized] = np.maximum(adjusted[penalized], self._context_prob(context, all_out, 1))
                    metrics["sample_counts"][f"innings{innings}_train_states"] = len(part)
                    metrics["sample_counts"][f"innings{innings}_test_states"] = len(held)
                    for score_name, score in (("auc", roc_auc_score), ("brier", brier_score_loss)):
                        base, aware = float(score(held.y, p)), float(score(held.y, adjusted))
                        metrics["context_only"][f"innings{innings}_{score_name}"] = round(base, 6)
                        metrics["player_aware"][f"innings{innings}_{score_name}"] = round(aware, 6)
                        metrics[f"{score_name}_delta_inn{innings}"] = round(aware - base, 6)
        metrics["residual_fit_seconds"] = round(residual_seconds, 3)
        metrics["final_model_fit_seasons"] = sorted(int(year) for year in frame.season.unique())
        self.metrics = metrics
        self.save(out_dir)
        return metrics

    def save(self, out_dir: str | Path) -> None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        joblib.dump({"context": self.context, "skills": self.skills, "players": self.players, "coefs": self.coefs},
                    out / "player_aware_wp.joblib", compress=3)
        (out / "player_aware_wp_metrics.json").write_text(json.dumps(self.metrics, indent=2, allow_nan=False),
                                                        encoding="utf-8")

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR, db_path: str | Path = DEFAULT_DB) -> PlayerAwareWinProbModel:
        path = Path(model_dir)
        model = cls()
        payload = joblib.load(path / "player_aware_wp.joblib")
        model.context, model.skills = payload["context"], payload["skills"]
        model.players, model.coefs = payload["players"], payload["coefs"]
        if "bowl_phase" not in model.skills and Path(db_path).is_file():
            with connect(db_path) as db:
                deliveries = db.execute("""
                    SELECT season, innings, phase, bowler_id, is_legal_ball, runs_conceded, is_bowler_wicket
                    FROM deliveries WHERE innings IN (1, 2) AND NOT is_super_over
                """).df()
            model.skills["bowl_phase"] = _phase_bowling_skills(deliveries, model.skills["bowl"])
        model.metrics = json.loads((path / "player_aware_wp_metrics.json").read_text(encoding="utf-8"))
        return model

    def predict_state_player_aware(
        self, innings: int, over: float, runs: int, wickets: int, venue_canonical: str,
        target: int | None = None, striker_id: str | None = None, non_striker_id: str | None = None,
        remaining_batter_ids: list[str] | None = None, remaining_bowler_ids: list[str] | None = None,
        bowler_overs_left: dict[str, int] | None = None, next_bowler_id: str | None = None,
    ) -> dict:
        """Adjust for the remaining attack and price the selected bowler for the imminent over."""
        state = self.context.predict_state(innings, over, runs, wickets, venue_canonical, target)
        base = state["batting_win_prob"]
        bat, bowl = self.skills["bat"], self.skills["bowl"]

        def person(pid: str | None, role: str, scores: dict) -> dict | None:
            if pid is None:
                return None
            info = self.players.get(pid, {})
            return {"player_id": pid, "full_name": info.get("full_name") or pid,
                    "display_name": display_name(pid, info.get("full_name"), info.get("name")),
                    f"{role}_skill": scores.get(pid, 0.0)}

        batting = []
        if remaining_batter_ids is not None:
            batting = list(dict.fromkeys(pid for pid in [*remaining_batter_ids, striker_id, non_striker_id]
                                         if pid is not None))
        bowling = dict.fromkeys(pid for pid in remaining_bowler_ids or [] if pid is not None)
        if bowler_overs_left is not None:
            bowling = {pid: quota for pid, quota in bowler_overs_left.items() if quota > 0}
        if next_bowler_id in bowling:
            bowling = {next_bowler_id: bowling[next_bowler_id], **bowling}
        attack = [person(pid, "bowl", bowl) for pid in bowling]
        crease = 0.6 * bat.get(striker_id, 0.0) + 0.4 * bat.get(non_striker_id, 0.0)
        # As in training, depth describes the complete surviving batting side.
        # The crease feature already weights the two active players separately.
        depth = float(np.mean([bat.get(pid, 0.0) for pid in batting])) if batting and wickets < 10 else 0.0
        bowled = overs_to_balls(over)
        remaining = 120 - bowled
        bowling_weights = [quota or 1 for quota in bowling.values()]
        coverage = (remaining + 5) // 6 if bowler_overs_left is not None else 0
        strength = sum(p["bowl_skill"] * weight for p, weight in zip(attack, bowling_weights)) / max(sum(bowling_weights), coverage, 1)
        shift = _design(np.array([crease, depth, strength]), remaining, wickets, innings) @ self.coefs[innings]
        if next_bowler_id is not None and remaining > 0 and wickets < 10 and 0 < base < 1:
            phase = phase_for_over(bowled // 6)
            ratings = self.skills.get("bowl_phase", {})
            next_skill = ratings.get((next_bowler_id, phase), bowl.get(next_bowler_id, 0.0))
            # Replace the attack-average expectation for the balls left in this over.
            # The win model's score sensitivity reflects the leverage of the live state.
            runs_saved = (next_skill - strength) * (6 - bowled % 6)
            live_target = state.get("target", target)
            score = max(0, runs - runs_saved)
            if live_target is not None and innings == 2:
                score = min(score, live_target - 1)
            ep, vp, vc = self.context._live_venue(venue_canonical)
            actual, projected = self.context.batting_win_prob(
                innings, [remaining, remaining], [runs, score], wickets, ep, vp, vc, live_target,
            )
            before, after = logit(np.clip([actual, projected], 0.002, 0.998))
            shift += NEXT_OVER_WEIGHT * (after - before)
        prob = round(float(_adjust(np.asarray(base), shift, remaining > 0)), 4)
        if innings == 1 and prob < base:
            all_out = self.context.predict_state(1, over, runs, 10, venue_canonical)["batting_win_prob"]
            prob = max(prob, all_out)
        return {
            **state, "context_win_prob": base, "player_aware_win_prob": prob, "player_skill_delta": round(prob - base, 4),
            "batting_win_prob": prob, "bowling_win_prob": round(1 - prob, 4),
            "skill_breakdown": {
                "striker": person(striker_id, "bat", bat), "non_striker": person(non_striker_id, "bat", bat),
                "crease_batting_skill": crease, "remaining_batting_depth": depth,
                "remaining_bowling_strength": strength, "remaining_bowlers": attack,
            },
        }


if __name__ == "__main__":
    print(json.dumps(PlayerAwareWinProbModel().train(), indent=2))
