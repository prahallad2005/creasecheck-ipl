"""Context-adjusted bowling, spell progression and handedness comparisons for the IPL."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import t

from models.common import BOWLING_TYPES, DEFAULT_DB, DEFAULT_MODEL_DIR, PHASES, load_deliveries, load_players
from models.impact_model import _clean, _expected, _wickets_bucket

INNINGS_KEY = ["match_id", "innings"]
OVER_KEY = [*INNINGS_KEY, "over_num"]


def _bowling_deliveries(d: pd.DataFrame) -> pd.DataFrame:
    columns = [*OVER_KEY, "phase", "venue_canonical", "era_bucket", "bowler_id", "runs_conceded"]
    bowl = d[columns].copy()
    bowl["venue_canonical"] = bowl["venue_canonical"].fillna("Unknown")
    bowl["wb"] = _wickets_bucket(d.team_wickets_before)
    bowl["balls"] = d.is_legal_ball.astype(int)
    bowl["wickets"] = d.is_bowler_wicket.astype(int)
    bowl["dots"] = (d.is_dot & d.is_legal_ball).astype(int)
    legal = bowl.balls.to_numpy(dtype=float)
    for column in ("runs_conceded", "wickets", "dots"):
        expected = "expected_runs" if column == "runs_conceded" else f"expected_{column}"
        bowl[expected] = _expected(bowl, bowl[column].to_numpy(dtype=float), legal)
    return bowl


BOWLING_TOTALS = ["balls", "runs_conceded", "wickets", "dots", "expected_runs", "expected_wickets", "expected_dots"]


def _bowling_rates(totals: pd.DataFrame) -> pd.DataFrame:
    balls = totals.balls.where(totals.balls > 0)
    return totals.assign(
        raw_econ=6 * totals.runs_conceded / balls,
        expected_econ=6 * totals.expected_runs / balls,
        true_econ_delta=6 * (totals.runs_conceded - totals.expected_runs) / balls,
        raw_sr=balls / totals.wickets.where(totals.wickets > 0),
        expected_sr=balls / totals.expected_wickets.where(totals.expected_wickets > 0),
        wicket_rate_per_24=24 * totals.wickets / balls,
        expected_wicket_rate_per_24=24 * totals.expected_wickets / balls,
        true_wicket_delta=24 * (totals.wickets - totals.expected_wickets) / balls,
        raw_dot_pct=100 * totals.dots / balls,
        expected_dot_pct=100 * totals.expected_dots / balls,
        true_dot_delta=100 * (totals.dots - totals.expected_dots) / balls,
    ).assign(true_sr_delta=lambda rates: rates.raw_sr - rates.expected_sr)


def _partner_pressure(bowl: pd.DataFrame) -> pd.DataFrame:
    # Exclude shared overs, which cannot be attributed to a single bowler at either end.
    overs = bowl.groupby(OVER_KEY, sort=False).agg(
        bowler_id=("bowler_id", "first"), bowler_count=("bowler_id", "nunique"),
        phase=("phase", "first"), wickets=("wickets", "sum"), runs=("runs_conceded", "sum"),
    ).reset_index()
    overs = overs[overs.bowler_count == 1]
    following = overs[[*OVER_KEY, "bowler_id", "phase", "wickets"]].copy()
    following["over_num"] -= 1
    pairs = overs.merge(following, on=OVER_KEY, suffixes=("", "_next"))
    pairs = pairs[pairs.bowler_id != pairs.bowler_id_next].copy()
    pairs["lift"] = 100 * (pairs.wickets_next - pairs.groupby("phase_next").wickets_next.transform("mean"))
    total = pairs.groupby("bowler_id").lift.agg(overall_partner_lift="mean", overs_followed="size")
    tight = pairs[pairs.runs <= 6].groupby("bowler_id").lift.agg(
        partner_wicket_lift="mean", tight_overs_followed="size",
    )
    return total.join(tight)


def _spell_progression(bowl: pd.DataFrame) -> pd.DataFrame:
    # Rank the distinct overs in which a bowler delivered a ball, across separate spells.
    keys = [*INNINGS_KEY, "bowler_id"]
    overs = bowl.groupby([*keys, "over_num"], sort=True)[BOWLING_TOTALS].sum().reset_index()
    overs["bowler_over_num"] = overs.groupby(keys).cumcount() + 1
    totals = overs[overs.bowler_over_num <= 4].groupby(["bowler_id", "bowler_over_num"])[BOWLING_TOTALS].sum()
    rates = _bowling_rates(totals).reset_index()
    columns = ["bowler_over_num", "balls", "runs_conceded", "wickets", "economy", "wicket_rate_per_24",
               "dot_pct", "expected_econ", "true_econ_delta"]
    rows = []
    for pid, spell in rates.groupby("bowler_id", sort=False):
        entries = spell.rename(columns={"raw_econ": "economy", "raw_dot_pct": "dot_pct"})[columns]
        by_over = spell.set_index("bowler_over_num").raw_econ
        first, fourth = by_over.get(1, np.nan), by_over.get(4, np.nan)
        rows.append({
            "bowler_id": pid, "spell_overs_json": json.dumps(_clean(entries.to_dict("records")), allow_nan=False),
            "econ_over_1": first, "econ_over_4": fourth, "spell_fade_econ": fourth - first,
        })
    return pd.DataFrame(rows).set_index("bowler_id")


def _bowler_table(bowl: pd.DataFrame, players: pd.DataFrame) -> pd.DataFrame:
    bowl = bowl.assign(innings_key=bowl.match_id + "|" + bowl.innings.astype(str))
    by_bowler = bowl.groupby("bowler_id")
    counts = by_bowler.agg(matches=("match_id", "nunique"), innings=("innings_key", "nunique"))
    rates = _bowling_rates(by_bowler[BOWLING_TOTALS].sum()).join(counts)
    cheap, threatening = rates.true_econ_delta <= 0, rates.true_wicket_delta >= 0
    rates["bowler_quadrant"] = np.select(
        [cheap & threatening, cheap & ~threatening, ~cheap & threatening],
        ["All-Round Elite", "Defensive Strangler", "Strike Enforcer"], default="Expensive / Below Par",
    )
    rates = rates.join(_partner_pressure(bowl)).join(_spell_progression(bowl))
    for column in ("tight_overs_followed", "overs_followed"):
        rates[column] = rates[column].fillna(0).astype(int)
    columns = ["player_id", "full_name", "name", "bowling_type", "bowling_category", "country"]
    return rates.rename_axis("player_id").reset_index().merge(players[columns], on="player_id", how="left")


def _partnership_balls(d: pd.DataFrame, players: pd.DataFrame) -> pd.DataFrame:
    hands = players.set_index("player_id").batting_hand
    striker, partner = d.batter_id.map(hands), d.non_striker_id.map(hands)
    known = striker.isin(["Left-hand", "Right-hand"]) & partner.isin(["Left-hand", "Right-hand"])
    balls = d.loc[d.is_batter_ball & known, [
        "match_id", "season", "phase", "bowling_type", "bowling_category", "runs_batter", "is_boundary",
        "batter_out",
    ]].copy()
    left = striker.loc[balls.index] == "Left-hand"
    mixed = striker.loc[balls.index] != partner.loc[balls.index]
    balls["combo"] = np.where(mixed, "Left-Right", "Same-Hand")
    balls["hand_pair"] = np.select([mixed, left], ["LR", "LL"], default="RR")
    balls["dot"] = balls.runs_batter == 0
    balls["era"] = np.where(balls.season < 2023, "Pre-Impact Sub", "Impact Sub Era")
    return balls


def _batting_rates(balls: pd.DataFrame) -> dict:
    def rate(column: str) -> float | None:
        return round(float(100 * balls[column].mean()), 4) if len(balls) else None

    return {"balls": len(balls), "sr": rate("runs_batter"), "boundary_pct": rate("is_boundary"),
            "dot_pct": rate("dot"), "dismissal_rate_per_100": rate("batter_out")}


def _matched_comparison(balls: pd.DataFrame) -> dict:
    """Standardize the same-hand baseline to LR's phase/season distribution."""
    cells = ["phase", "season"]
    lr = balls[balls.combo == "Left-Right"]
    same = balls[balls.combo == "Same-Hand"]
    left_sizes = lr.groupby(cells).runs_batter.size().rename("n_lr")
    baseline = same.groupby(cells).runs_batter.agg(n_same="size", mean_same="mean").join(left_sizes, how="inner")
    observed = lr.join(baseline, on=cells, how="inner")
    control = same.join(baseline, on=cells, how="inner")
    estimate = {"matched_left_right_balls": len(observed), "matched_same_hand_balls": len(control),
                "matched_left_right_sr": None, "matched_baseline_sr": None, "delta_sr": None,
                "match_clusters": 0, "clustered_se": None, "p_value": None}
    if len(observed):
        delta = float((observed.runs_batter - observed.mean_same).mean())
        # Each match contributes to both means. The matched same-hand balls
        # contribute in proportion to the LR sample size of their stratum.
        left_score = observed.runs_batter - observed.mean_same - delta
        right_score = -(control.n_lr / control.n_same) * (control.runs_batter - control.mean_same)
        influence = pd.concat([left_score.set_axis(observed.match_id), right_score.set_axis(control.match_id)])
        score = influence.groupby(level=0).sum().to_numpy()
        clusters = len(score)
        estimate.update(matched_left_right_sr=round(float(100 * observed.runs_batter.mean()), 4),
                        matched_baseline_sr=round(float(100 * observed.mean_same.mean()), 4),
                        delta_sr=round(100 * delta, 4), match_clusters=clusters)
        if clusters > 1:
            se = np.sqrt(clusters / (clusters - 1) * (score @ score)) / len(observed)
            p_value = 2 * t.sf(abs(delta / se), df=clusters - 1) if se > 0 else float(delta == 0)
            estimate.update(clustered_se=round(float(100 * se), 6), p_value=float(p_value))
    return {
        "left_right": _batting_rates(lr), "same_hand": _batting_rates(same),
        "rr": _batting_rates(same[same.hand_pair == "RR"]), "ll": _batting_rates(same[same.hand_pair == "LL"]),
        **estimate,
    }


def _partnership_summary(balls: pd.DataFrame) -> dict:
    return {
        "overall": _matched_comparison(balls),
        "by_phase": {phase: _matched_comparison(balls[balls.phase == phase]) for phase in PHASES},
        "by_bowling_category": {group: _matched_comparison(balls[balls.bowling_category == group])
                                for group in ("Spin", "Pace")},
        "by_bowling_type": {group: _matched_comparison(balls[balls.bowling_type == group])
                            for group in BOWLING_TYPES},
        "by_era": {era: _matched_comparison(balls[balls.era == era])
                   for era in ("Pre-Impact Sub", "Impact Sub Era")},
    }


class BowlingAnalyticsModel:
    def __init__(self) -> None:
        self.bowlers = pd.DataFrame()
        self.left_right: dict = {}
        self.metrics: dict = {}

    def train(self, db_path: str | Path = DEFAULT_DB, out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        d, players = load_deliveries(db_path), load_players(db_path)
        bowl = _bowling_deliveries(d)
        self.bowlers = _bowler_table(bowl, players)
        partnership = _partnership_balls(d, players)
        self.left_right = _partnership_summary(partnership)
        self.metrics = {
            "seasons": sorted(int(season) for season in d.season.unique()),
            "matches": d.match_id.nunique(), "bowlers": len(self.bowlers), "legal_balls": int(bowl.balls.sum()),
            "partnership_balls": len(partnership), "partner_overs": int(self.bowlers.overs_followed.sum()),
            "tight_partner_overs": int(self.bowlers.tight_overs_followed.sum()),
            "quadrant_counts_min_250_balls": self.bowlers[self.bowlers.balls >= 250].bowler_quadrant.value_counts().to_dict(),
            "actual_expected_deltas": {
                "runs": round(float(bowl.runs_conceded.sum() - bowl.expected_runs.sum()), 10),
                "wickets": round(float(bowl.wickets.sum() - bowl.expected_wickets.sum()), 10),
                "dots": round(float(bowl.dots.sum() - bowl.expected_dots.sum()), 10),
            },
        }
        self.save(out_dir)
        return self.metrics

    def save(self, out_dir: str | Path) -> None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        self.bowlers.to_parquet(out / "bowler_analytics.parquet", index=False)
        for name, data in (("left_right_partnerships", self.left_right), ("bowling_analytics_metrics", self.metrics)):
            (out / f"{name}.json").write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR) -> BowlingAnalyticsModel:
        path = Path(model_dir)
        model = cls()
        model.bowlers = pd.read_parquet(path / "bowler_analytics.parquet")
        model.left_right = json.loads((path / "left_right_partnerships.json").read_text(encoding="utf-8"))
        model.metrics = json.loads((path / "bowling_analytics_metrics.json").read_text(encoding="utf-8"))
        return model

    def get_bowler_quadrants(
        self, sort: str = "true_econ_delta", quadrant: str | None = None, bowling_category: str | None = None,
        min_balls: int = 250, limit: int = 100,
    ) -> list[dict]:
        if sort not in self.bowlers.columns:
            raise ValueError(f"unknown sort {sort}")
        bowlers = self.bowlers[self.bowlers.balls >= min_balls]
        if quadrant is not None:
            bowlers = bowlers[bowlers.bowler_quadrant == quadrant]
        if bowling_category is not None:
            bowlers = bowlers[bowlers.bowling_category == bowling_category]
        ascending = sort in {"raw_econ", "expected_econ", "true_econ_delta", "raw_sr", "expected_sr",
                             "true_sr_delta", "econ_over_1", "econ_over_4", "spell_fade_econ"}
        selected = bowlers.sort_values(sort, ascending=ascending, kind="stable").head(max(limit, 0))
        return _clean(selected.to_dict("records"))

    def get_bowler_profile(self, player_id: str) -> dict:
        rows = self.bowlers[self.bowlers.player_id == player_id]
        if rows.empty:
            raise KeyError(f"no bowling data for {player_id}")
        profile = _clean(rows.iloc[0].to_dict())
        profile["spell_overs"] = json.loads(profile["spell_overs_json"])
        return profile

    def get_left_right_summary(self) -> dict:
        return deepcopy(self.left_right)


if __name__ == "__main__":
    print(json.dumps(BowlingAnalyticsModel().train(), indent=2))
