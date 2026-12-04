"""Context-adjusted impact, Win Probability Added and the Captain's War Room
(ARCHITECTURE.md Section 6A).

Three ideas, all computed once at train time into parquet tables so API reads
are a pandas filter away:

* xR / xW: what an average player would have produced on each ball given the
  era, venue, innings, phase and wickets down. Raw strike rate rewards batting
  at Chinnaswamy in 2024; TrueSR (raw minus expected) does not.
* RAA (runs above average): runs beyond xR, minus the run cost of each
  dismissal beyond xW. A wicket's run value is read from the win-probability
  model's expected-remaining-runs grid, so losing a wicket in over 3 costs more
  than in over 19.
* WPA: change in batting-side win probability across each ball, credited to
  the striker (+) and the bowler (-). Clutch WPA weights each ball by its
  leverage: in full between 20% and 80% win probability (10%-90% in a
  death-overs chase), tapering smoothly to nothing outside 10%-90% (5%-95%).
  Two swings are credited to no player and kept in a per-match ledger so the
  books still balance: wides (the bowler is charged, no batter earned them) and
  the innings break, where the first-innings model hands over to the chase
  model and the two rarely agree exactly.
"""

from __future__ import annotations

import json
from functools import cached_property
from threading import Lock
import math
from pathlib import Path

import numpy as np
import pandas as pd

from models.common import (
    DEFAULT_DB,
    DEFAULT_MODEL_DIR,
    clean_match_ids,
    load_deliveries,
    load_matches,
    load_players,
    overs_to_balls,
    phase_for_over,
    player_lookup,
    rnd,
)
from models.player_names import display_name, player_label

XR_SMOOTHING_BALLS = 150.0   # pseudo-balls pulling a venue cell toward its all-venue parent
STRIKER_SHARE = 0.58         # share of an over a set striker typically faces after rotation

TABLES = ("impact_batting", "impact_bowling", "impact_batting_season", "impact_bowling_season",
          "impact_match_performances", "impact_match_ledger", "impact_eras")
PHASE_TABLES = ("impact_batting_season_phase", "impact_bowling_season_phase", "impact_match_phase")
LAZY_TABLES = {"impact_match_performances", *PHASE_TABLES}


def _clutch_weight(pre: np.ndarray, is_death_chase: np.ndarray) -> np.ndarray:
    """How much of a ball's WPA counts as clutch, from the batting side's win probability before it.

    A ball counts in full when the match is genuinely in the balance, between 20% and 80% win probability,
    and its weight falls in a straight line to zero between 20% and 10% (and between 80% and 90%). In a
    death-overs chase, where even a 10% side can still win it, the full band widens to 10%-90% and the
    ramp runs out at 5% and 95%.

    Why a ramp and not a hard cut at 20% and 80%: clutch WPA sums thousands of balls, and a hard cut puts a
    cliff in that sum. A ball at 19.9% counted nothing and one at 20.1% counted in full, so any refit that
    nudged a state across the line (two matches fewer in training is enough) moved its whole WPA in or out
    of a player's clutch total. With the ramp, a small change in win probability makes a small change in
    weight, so clutch figures move as little as the win model does.
    """
    pre = np.asarray(pre, dtype=float)
    gen = np.clip((pre - 0.10) / 0.10, 0.0, 1.0) * np.clip((0.90 - pre) / 0.10, 0.0, 1.0)
    dc = np.clip((pre - 0.05) / 0.05, 0.0, 1.0) * np.clip((0.95 - pre) / 0.05, 0.0, 1.0)
    return np.where(np.asarray(is_death_chase, dtype=bool), np.maximum(gen, dc), gen)


def _wickets_bucket(w: pd.Series) -> np.ndarray:
    return np.select([w <= 1, w <= 3, w <= 5], [0, 1, 2], 3)


def _expected(df: pd.DataFrame, value: np.ndarray, balls: np.ndarray) -> np.ndarray:
    """What an average player would have produced on each row: the smoothed rate of `value` per ball in
    the row's context, times the row's own `balls` (1 if the row counts as a ball, else 0).

    `balls` says what the rate is per: balls faced for a batter, legal balls for a bowler. A wide costs
    the bowler runs but is not a ball, so it adds to `value` and nothing to `balls`. Counting it as a
    ball would hand a bowler an average ball's worth of expected runs for every wide he bowls, and
    make wide-prone bowlers look better than their economy rate.

    A ground's rate is pulled toward the all-grounds rate for the same era, innings, phase and wickets
    down, more strongly the fewer balls the ground has. That pull moves busy and quiet grounds by
    different amounts, so the expected figures would add up to slightly more or less than what was
    really scored. They are scaled back inside each of those all-grounds contexts, so "average" means
    exactly average there: runs above average sum to zero across everyone who played in it.
    """
    fine = ["era_bucket", "venue_canonical", "innings", "phase", "wb"]
    coarse = ["era_bucket", "innings", "phase", "wb"]
    sub = df[fine].copy()
    sub["v"], sub["b"] = value, balls
    par = sub.groupby(coarse)[["v", "b"]].sum()
    par_rate = par.v / par.b.clip(lower=1)
    cell = sub.groupby(fine)[["v", "b"]].sum()
    parent_of_cell = pd.MultiIndex.from_frame(cell.index.to_frame(index=False)[coarse])
    rate = (cell.v + XR_SMOOTHING_BALLS * par_rate.reindex(parent_of_cell).to_numpy()) / (cell.b + XR_SMOOTHING_BALLS)
    smoothed = (rate * cell.b).groupby(level=coarse).sum()
    scale = (par.v / smoothed.where(smoothed > 0)).fillna(1.0)
    rate = rate * scale.reindex(parent_of_cell).to_numpy()
    return rate.reindex(pd.MultiIndex.from_frame(df[fine])).to_numpy() * balls


def _rating(df: pd.DataFrame, cols_weights: list[tuple[str, float]]) -> np.ndarray:
    if df.empty:
        return np.array([])
    score = np.zeros(len(df))
    for col, w in cols_weights:
        x = df[col].to_numpy(dtype=float)
        sd = x.std()
        score += w * ((x - x.mean()) / sd if sd > 0 else 0)
    ranks = pd.Series(score).rank(pct=True).to_numpy()
    return np.round(100 * ranks, 1)


def _clean(obj):
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return None if math.isnan(f) or math.isinf(f) else round(f, 4)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, pd.Timestamp):
        return str(obj.date())
    return obj


class _ImpactTables(dict):
    """Defer match and phase data until a query needs it."""

    def __init__(self, directory):
        self._directory = directory
        self._lock = Lock()
        super().__init__({name: pd.read_parquet(directory / f"{name}.parquet")
                          for name in TABLES if name != "impact_match_performances"})

    def __missing__(self, key):
        if key not in self:
            raise KeyError(key)
        with self._lock:
            if key not in self.keys():
                self[key] = pd.read_parquet(self._directory / f"{key}.parquet")
            return self[key]

    def __contains__(self, key):
        return super().__contains__(key) or (
            key in LAZY_TABLES and (self._directory / f"{key}.parquet").is_file()
        )

    def get(self, key, default=None):
        return self[key] if key in self else default


class ImpactModel:
    def __init__(self) -> None:
        self.t: dict[str, pd.DataFrame] = {}
        self.players: dict = {}
        self.metrics: dict = {}

    @cached_property
    def mvp(self):
        from models.mvp import MvpIndex

        return MvpIndex(self.t)

    # ----------------------------------------------------------------- training
    def train(self, db_path: str | Path = DEFAULT_DB, win_prob_model=None,
              out_dir: str | Path = DEFAULT_MODEL_DIR) -> dict:
        from models.win_probability import WinProbabilityModel

        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        wp = win_prob_model or WinProbabilityModel.load(out)
        d = load_deliveries(db_path).copy().reset_index(drop=True)
        d["wb"] = _wickets_bucket(d["team_wickets_before"])

        # --- expected runs / wickets per ball
        bat_ball = d["is_batter_ball"].to_numpy()
        faced = bat_ball.astype(float)
        legal = d["is_legal_ball"].to_numpy(float)
        d["xr_bat"] = _expected(d, d["runs_batter"].to_numpy(float) * faced, faced)
        d["xw_bat"] = _expected(d, d["batter_out"].to_numpy(float) * faced, faced)
        d["xr_bowl"] = _expected(d, d["bowler_runs"].to_numpy(float), legal)
        d["xw_bowl"] = _expected(d, d["is_bowler_wicket"].to_numpy(float), legal)

        # --- win probability before / after every ball, one batched call per innings
        ctx = wp.match_context.set_index("match_id")
        era_par = d["match_id"].map(ctx["era_par_score"]).fillna(wp.live_context["era_par_score"]).to_numpy()
        venue_par = d["match_id"].map(ctx["venue_par_score"]).fillna(wp.live_context["era_par_score"]).to_numpy()
        venue_ch = d["match_id"].map(ctx["venue_chase_win_rate"]).fillna(0.5).to_numpy()

        key = d["match_id"] + "|" + d["innings"].astype(str)
        nxt_same = key.shift(-1).eq(key).to_numpy()
        br_b = d["balls_remaining_before"].to_numpy(float)
        rn_b = d["team_runs_before"].to_numpy(float)
        wk_b = d["team_wickets_before"].to_numpy(float)
        br_a = np.where(nxt_same, np.roll(br_b, -1), np.clip(br_b - d["is_legal_ball"].to_numpy(int), 0, 120))
        rn_a = np.where(nxt_same, np.roll(rn_b, -1), rn_b + d["runs_total"].to_numpy(float))
        wk_a = np.where(nxt_same, np.roll(wk_b, -1), np.minimum(wk_b + d["is_wicket"].to_numpy(int), 10))
        target = d["target_runs"].to_numpy(float)

        pre = np.zeros(len(d))
        post = np.zeros(len(d))
        for inn in (1, 2):
            m = (d["innings"] == inn).to_numpy()
            tgt = None if inn == 1 else np.nan_to_num(target[m], nan=200)
            pre[m] = wp.batting_win_prob(inn, br_b[m], rn_b[m], wk_b[m], era_par[m], venue_par[m],
                                         venue_ch[m], tgt)
            post[m] = wp.batting_win_prob(inn, br_a[m], rn_a[m], wk_a[m], era_par[m], venue_par[m],
                                          venue_ch[m], tgt)
        # the final ball of a chase settles the match: pin it to the real result. A tie sends the match to a
        # Super Over (not scored here) with the sides level, so it settles at a half each.
        last2 = (~nxt_same) & (d["innings"] == 2).to_numpy()
        won = d["batting_team_won"]
        tied = d["match_id"].map(load_matches(db_path).set_index("match_id")["result_type"]).eq("tie").to_numpy()
        post = np.where(last2 & won.eq(True).fillna(False).to_numpy(bool), 1.0, post)
        post = np.where(last2 & won.eq(False).fillna(False).to_numpy(bool), 0.0, post)
        post = np.where(last2 & tied, 0.5, post)
        # WPA is scored only where the win-probability model can read the match: the full-length, plain-target
        # matches it was trained on, with a result to settle the last ball. In a rain-shortened innings the
        # model's "balls remaining" is wrong (it takes a 10-over innings for a 20-over one at halfway), and a
        # no-result has nothing to add up to. Those balls keep their runs, xR and RAA and get no WPA.
        scored = d["match_id"].isin(clean_match_ids(db_path)).to_numpy() & (won.notna().to_numpy() | tied)
        d["wp_before"], d["wp_after"] = pre, post
        d["wpa_scored"] = scored
        d["wpa"] = np.where(scored, post - pre, 0.0)
        is_death_chase = (d["phase"] == "Death").to_numpy() & (d["innings"] == 2).to_numpy()
        lever = np.where(scored, _clutch_weight(pre, is_death_chase), 0.0)
        d["clutch"] = lever

        # --- run value of a wicket at this point of the innings
        wv = np.clip(wp.expected_remaining_runs(br_a, wk_b, era_par)
                     - wp.expected_remaining_runs(br_a, wk_b + 1, era_par), 0, None)
        d["wicket_value"] = wv
        # A wicket costs more at some moments than others, and inside one context (era, innings, phase,
        # wickets down) wickets fall most often at the moments they cost least, such as the slog at the
        # end of a phase. "Value x (wicket fell - average chance)" would therefore not add up to zero
        # even though the chances do: the league pays less for its wickets than the average chance says,
        # which would hand every batter a small bonus per ball and dock every bowler. The expected cost
        # is scaled so that in every context it equals the cost really paid there, which makes runs
        # above average sum to zero in each context, wickets included.
        context = d.groupby(["era_bucket", "innings", "phase", "wb"], sort=False).ngroup().to_numpy()

        def wicket_runs(fell: np.ndarray, chance: np.ndarray) -> np.ndarray:
            """Runs a wicket cost on each ball, less what an average player would have paid there."""
            paid, par = wv * fell, wv * chance
            tot_paid, tot_par = np.bincount(context, weights=paid), np.bincount(context, weights=par)
            scale = np.divide(tot_paid, tot_par, out=np.ones_like(tot_par), where=tot_par > 0)
            return paid - par * scale[context]

        d["raa_bat"] = np.where(bat_ball, (d.runs_batter - d.xr_bat) - wicket_runs(
            d["batter_out"].to_numpy(float) * faced, d["xw_bat"].to_numpy(float)), 0.0)
        d["raa_bowl"] = (d.xr_bowl - d.bowler_runs) + wicket_runs(
            d["is_bowler_wicket"].to_numpy(float), d["xw_bowl"].to_numpy(float))
        d["bat_wpa"] = np.where(bat_ball, d["wpa"], 0.0)
        d["bat_clutch"] = np.where(bat_ball, d["wpa"] * lever, 0.0)
        d["bowl_wpa"] = -d["wpa"]
        d["bowl_clutch"] = -d["wpa"] * lever
        d["extras_charged"] = d["bowler_runs"] - d["runs_batter"]

        self.players = player_lookup(db_path)
        self._aggregate(d, db_path)
        self.__dict__.pop("mvp", None)
        self.save(out)

        bat = self.t["impact_batting"]
        bowl = self.t["impact_bowling"]
        q_bat = bat[bat.balls >= 250]
        q_bowl = bowl[bowl.balls >= 250]
        eras = self.t["impact_eras"]

        def era_rpo(lo, hi):
            e = eras[(eras.season >= lo) & (eras.season <= hi)]
            return round(float((e.overall_rpo * e.legal_balls).sum() / e.legal_balls.sum()), 3)

        self.metrics = {
            "players_scored": int(len(set(bat.player_id) | set(bowl.player_id))),
            "matches_scored": int(d.match_id.nunique()),
            "deliveries_scored": int(len(d)),
            "top_batting_wpa_player": q_bat.sort_values("total_wpa", ascending=False).iloc[0].full_name,
            "top_bowling_wpa_player": q_bowl.sort_values("total_wpa", ascending=False).iloc[0].full_name,
            "top_batting_raa_player": q_bat.sort_values("batting_raa", ascending=False).iloc[0].full_name,
            "top_bowling_raa_player": q_bowl.sort_values("bowling_raa", ascending=False).iloc[0].full_name,
            "top_batting_clutch_player": q_bat.sort_values("clutch_wpa", ascending=False).iloc[0].full_name,
            "era_2008_2012_rpo": era_rpo(2008, 2012),
            "era_2013_2017_rpo": era_rpo(2013, 2017),
            "era_2018_2022_rpo": era_rpo(2018, 2022),
            "era_2023_2026_rpo": era_rpo(2023, 2026),
            **self._ledger_metrics(d),
        }
        (out / "impact_metrics.json").write_text(json.dumps(self.metrics, indent=2))
        return self.metrics

    @staticmethod
    def _ledger(d: pd.DataFrame) -> pd.DataFrame:
        """Where each scored match's win probability went, one row per match.

        A side's players are credited with everything except two swings that belong to no player: the
        batting side's gain on wides, and the gap at the innings break between the first-innings model's
        last estimate and the chase model's first (`handover`, positive when the two together hand the
        sides more than 100%). With those written down the books balance for both sides:

            players_first  + wides_first  - handover = result_first - start_first
            players_second + wides_second + handover = start_first - result_first
        """
        s = d[d.wpa_scored]
        s = s.assign(wide=np.where(s.is_batter_ball, 0.0, s.wpa))
        g = s.groupby(["match_id", "innings"]).agg(
            season=("season", "first"), team=("batting_team", "first"), start=("wp_before", "first"),
            end=("wp_after", "last"), bat=("bat_wpa", "sum"), bowl=("bowl_wpa", "sum"), wides=("wide", "sum"))
        a, b = g.xs(1, level="innings"), g.xs(2, level="innings")
        return pd.DataFrame({
            "season": a.season, "first_team": a.team, "second_team": b.team,
            "start_first": a.start, "result_first": 1 - b.end,
            "players_first": a.bat + b.bowl, "players_second": b.bat + a.bowl,
            "wides_first": a.wides, "wides_second": b.wides, "handover": a.end + b.start - 1,
        }).reset_index()

    def _ledger_metrics(self, d: pd.DataFrame) -> dict:
        led = self.t["impact_match_ledger"]
        owed = led.result_first - led.start_first
        off_first = led.players_first + led.wides_first - led.handover - owed
        off_second = led.players_second + led.wides_second + led.handover + owed
        return {
            "wpa_matches_scored": int(len(led)),
            "wpa_matches_not_scored": int(d.match_id.nunique() - len(led)),
            "wpa_deliveries_scored": int(d.wpa_scored.sum()),
            # largest amount by which either side's ledger fails to balance in any match: zero but for rounding
            "wpa_conservation_check": round(float(max(off_first.abs().max(), off_second.abs().max())), 9),
            # wins per match credited to no player
            "wpa_unassigned_wides_per_match": round(float((led.wides_first + led.wides_second).mean()), 4),
            "wpa_handover_mean": round(float(led.handover.mean()), 4),
            "wpa_handover_mean_abs": round(float(led.handover.abs().mean()), 4),
        }

    def _aggregate(self, d: pd.DataFrame, db_path) -> None:
        pl = load_players(db_path).set_index("player_id")
        d = d.assign(wpa_match=d.match_id.where(d.wpa_scored))      # counts the matches a player has WPA in
        bat = d[d.is_batter_ball]
        bat_aggs = dict(
            matches=("match_id", "nunique"), runs=("runs_batter", "sum"), balls=("runs_batter", "size"),
            dismissals=("batter_out", "sum"), xr=("xr_bat", "sum"), xw=("xw_bat", "sum"),
            batting_raa=("raa_bat", "sum"), total_wpa=("bat_wpa", "sum"), clutch_wpa=("bat_clutch", "sum"),
            fours=("is_four", "sum"), sixes=("is_six", "sum"),
        )
        bat_i = bat.assign(inn_key=bat.match_id + "|" + bat.innings.astype(str))
        bat_aggs["innings"] = ("inn_key", "nunique")
        bat_aggs["wpa_matches"] = ("wpa_match", "nunique")
        b_all = bat_i.groupby("batter_id").agg(**bat_aggs).reset_index().rename(columns={"batter_id": "player_id"})
        b_season = bat_i.groupby(["batter_id", "season"]).agg(**bat_aggs).reset_index().rename(
            columns={"batter_id": "player_id"})
        b_phase = bat_i.groupby(["batter_id", "season", "phase"]).agg(**bat_aggs).reset_index().rename(
            columns={"batter_id": "player_id"})

        legal = d.is_legal_ball
        bw = d.assign(legal=legal.astype(int), inn_key=d.match_id + "|" + d.innings.astype(str))
        bowl_aggs = dict(
            matches=("match_id", "nunique"), innings=("inn_key", "nunique"), balls=("legal", "sum"),
            deliveries=("legal", "size"), runs_conceded=("bowler_runs", "sum"), wickets=("is_bowler_wicket", "sum"),
            xr=("xr_bowl", "sum"), xw=("xw_bowl", "sum"), bowling_raa=("raa_bowl", "sum"),
            total_wpa=("bowl_wpa", "sum"), clutch_wpa=("bowl_clutch", "sum"), extras=("extras_charged", "sum"),
            dots=("is_dot", "sum"), wpa_matches=("wpa_match", "nunique"),
        )
        w_all = bw.groupby("bowler_id").agg(**bowl_aggs).reset_index().rename(columns={"bowler_id": "player_id"})
        w_season = bw.groupby(["bowler_id", "season"]).agg(**bowl_aggs).reset_index().rename(
            columns={"bowler_id": "player_id"})
        w_phase = bw.groupby(["bowler_id", "season", "phase"]).agg(**bowl_aggs).reset_index().rename(
            columns={"bowler_id": "player_id"})

        for t in (b_all, b_season, b_phase, w_all, w_season, w_phase):
            t["full_name"] = t.player_id.map(pl["full_name"]).fillna(t.player_id.map(pl["name"]))
            t["name"] = t.player_id.map(pl["name"])
        for t in (b_all, b_season):
            t["batting_hand"] = t.player_id.map(pl["batting_hand"])
            self._derive_batting(t)
        for t in (w_all, w_season):
            t["bowling_type"] = t.player_id.map(pl["bowling_type"])
            t["bowling_category"] = t.player_id.map(pl["bowling_category"])
            self._derive_bowling(t)
        b_phase["batting_hand"] = b_phase.player_id.map(pl["batting_hand"])
        w_phase["bowling_type"] = w_phase.player_id.map(pl["bowling_type"])
        w_phase["bowling_category"] = w_phase.player_id.map(pl["bowling_category"])
        b_all["impact_rating"] = np.nan
        q = b_all.balls >= 250
        b_all.loc[q, "impact_rating"] = _rating(b_all[q], self._bat_rating_cols())
        w_all["impact_rating"] = np.nan
        q = w_all.balls >= 250
        w_all.loc[q, "impact_rating"] = _rating(w_all[q], self._bowl_rating_cols())

        # --- per match, per player, per role: only matches with WPA, since that is what the table is read for
        dismissals = d.loc[d.player_out_id.notna() & ~d.wicket_kind.isin(("retired hurt", "retired not out")),
                           ["match_id", "innings", "player_out_id"]].drop_duplicates()
        dismissed = pd.MultiIndex.from_frame(dismissals.rename(columns={"player_out_id": "batter_id"}))
        bat_i = bat_i.assign(match_out=pd.MultiIndex.from_frame(bat_i[["match_id", "innings", "batter_id"]]).isin(dismissed))
        bm = bat_i[bat_i.wpa_scored].groupby(["match_id", "batter_id"]).agg(
            runs=("runs_batter", "sum"), balls=("runs_batter", "size"), out=("match_out", "max"),
            wpa_added=("bat_wpa", "sum"), clutch_wpa=("bat_clutch", "sum"), fours=("is_four", "sum"),
            raa=("raa_bat", "sum"),
            sixes=("is_six", "sum"), opponent=("bowling_team", "first"), team=("batting_team", "first"),
        ).reset_index().rename(columns={"batter_id": "player_id"})
        bm["role"] = "batting"
        wm = bw[bw.wpa_scored].groupby(["match_id", "bowler_id"]).agg(
            balls=("legal", "sum"), runs=("bowler_runs", "sum"), wickets=("is_bowler_wicket", "sum"),
            wpa_added=("bowl_wpa", "sum"), clutch_wpa=("bowl_clutch", "sum"),
            raa=("raa_bowl", "sum"),
            opponent=("batting_team", "first"), team=("bowling_team", "first"),
        ).reset_index().rename(columns={"bowler_id": "player_id"})
        wm["role"] = "bowling"
        mp = pd.concat([bm, wm], ignore_index=True)
        mt = load_matches(db_path).set_index("match_id")
        mp["date"] = pd.to_datetime(mp.match_id.map(mt["date"])).dt.date.astype(str)
        mp["season"] = mp.match_id.map(mt["season"]).astype(int)
        mp["venue_canonical"] = mp.match_id.map(mt["venue_canonical"])
        mp["team_won"] = mp.match_id.map(mt["winner"]) == mp["team"]
        mp["full_name"] = mp.player_id.map(pl["full_name"]).fillna(mp.player_id.map(pl["name"]))
        mp["summary"] = np.where(
            mp.role == "batting",
            mp.runs.astype(int).astype(str) + np.where(mp.out.fillna(1) > 0, "", "*") + " (" +
            mp.balls.astype(int).astype(str) + ") vs " + mp.opponent.astype(str),
            mp.wickets.fillna(0).astype(int).astype(str) + "/" + mp.runs.astype(int).astype(str) + " (" +
            (mp.balls.fillna(0).astype(int) // 6).astype(str) + "." + (mp.balls.fillna(0).astype(int) % 6).astype(str) +
            " ov) vs " + mp.opponent.astype(str),
        )

        # Keep regulation figures even in matches where the WPA model cannot score the chase.
        match_phase = pd.concat([
            bat_i.groupby(["match_id", "batter_id", "phase"]).agg(
                balls=("runs_batter", "size"), runs=("runs_batter", "sum"), wickets=("batter_out", "sum"),
                out=("match_out", "max"),
                raa=("raa_bat", "sum"), wpa_added=("bat_wpa", "sum"), clutch_wpa=("bat_clutch", "sum"),
                team=("batting_team", "first"), opponent=("bowling_team", "first"),
            ).reset_index().rename(columns={"batter_id": "player_id"}).assign(role="batting"),
            bw.groupby(["match_id", "bowler_id", "phase"]).agg(
                balls=("legal", "sum"), runs=("bowler_runs", "sum"), wickets=("is_bowler_wicket", "sum"),
                raa=("raa_bowl", "sum"), wpa_added=("bowl_wpa", "sum"), clutch_wpa=("bowl_clutch", "sum"),
                team=("bowling_team", "first"), opponent=("batting_team", "first"),
            ).reset_index().rename(columns={"bowler_id": "player_id"}).assign(role="bowling"),
        ], ignore_index=True)
        match_phase["season"] = match_phase.match_id.map(mt.season).astype(int)
        match_phase = match_phase[["match_id", "player_id", "role", "phase", "team", "opponent", "balls",
                                   "runs", "wickets", "out", "raa", "wpa_added", "clutch_wpa", "season"]]

        # --- season scoring context
        mt_r = load_matches(db_path)
        legal_d = d[d.is_legal_ball]
        rows = []
        for season, g in d.groupby("season"):
            lg = legal_d[legal_d.season == season]
            ms = mt_r[mt_r.season == season]
            res = ms[ms.winner.notna() & (ms.result_type != "tie")]
            i1 = g[g.innings == 1].groupby("match_id")["runs_total"].sum()

            def rpo(mask):
                sel = g[mask]
                lb = sel.is_legal_ball.sum()
                return float(6 * sel.runs_total.sum() / lb) if lb else None

            bb = g[g.is_batter_ball]
            rows.append({
                "season": int(season), "matches": int(ms.match_id.nunique()),
                "avg_first_innings": float(i1.mean()),
                "overall_rpo": float(6 * g.runs_total.sum() / len(lg)),
                "powerplay_rpo": rpo(g.phase == "Powerplay"), "middle_rpo": rpo(g.phase == "Middle"),
                "death_rpo": rpo(g.phase == "Death"),
                "boundary_pct": float(100 * bb.is_boundary.mean()),
                "six_rate_per_100": float(100 * bb.is_six.sum() / len(bb)),
                "chase_win_pct": float(100 * (res.winner == res.innings2_team).mean()) if len(res) else None,
                "legal_balls": int(len(lg)),
                "dot_pct": float(100 * lg.is_dot.mean()),
                "runs_per_wicket": float(g.runs_total.sum() / max(g.is_wicket.sum(), 1)),
            })
        eras = pd.DataFrame(rows)

        self.t = {
            "impact_batting": b_all, "impact_bowling": w_all,
            "impact_batting_season": b_season, "impact_bowling_season": w_season,
            "impact_match_performances": mp, "impact_match_ledger": self._ledger(d), "impact_eras": eras,
            "impact_batting_season_phase": b_phase, "impact_bowling_season_phase": w_phase,
            "impact_match_phase": match_phase,
        }

    @staticmethod
    def _bat_rating_cols():
        return [("wpa_per_match", 0.45), ("raa_per_100", 0.35), ("clutch_per_match", 0.20)]

    @staticmethod
    def _bowl_rating_cols():
        return [("wpa_per_match", 0.45), ("raa_per_100", 0.35), ("clutch_per_match", 0.20)]

    @staticmethod
    def _derive_batting(t: pd.DataFrame) -> pd.DataFrame:
        t["raw_sr"] = 100 * t.runs / t.balls
        t["expected_sr"] = 100 * t.xr / t.balls
        t["true_sr_delta"] = t.raw_sr - t.expected_sr
        t["wpa_per_match"] = t.total_wpa / t.wpa_matches.clip(lower=1)
        t["raa_per_100"] = 100 * t.batting_raa / t.balls
        t["clutch_per_match"] = t.clutch_wpa / t.wpa_matches.clip(lower=1)
        t["average"] = np.where(t.dismissals > 0, t.runs / t.dismissals.clip(lower=1), np.nan)
        return t

    @staticmethod
    def _derive_bowling(t: pd.DataFrame) -> pd.DataFrame:
        balls = t.balls.clip(lower=1)
        t["raw_econ"] = 6 * t.runs_conceded / balls
        t["expected_econ"] = 6 * t.xr / balls
        t["true_econ_delta"] = t.raw_econ - t.expected_econ
        t["wpa_per_match"] = t.total_wpa / t.wpa_matches.clip(lower=1)
        t["raa_per_100"] = 100 * t.bowling_raa / balls
        t["clutch_per_match"] = t.clutch_wpa / t.wpa_matches.clip(lower=1)
        t["extras_per_ball"] = t.extras / balls
        return t

    # -------------------------------------------------------------- persistence
    def save(self, out_dir: str | Path) -> None:
        out = Path(out_dir)
        if isinstance(self.t, _ImpactTables):
            for name in LAZY_TABLES:
                self.t.get(name)
        for name, df in self.t.items():
            df.to_parquet(out / f"{name}.parquet", index=False)

    @classmethod
    def load(cls, model_dir: str | Path = DEFAULT_MODEL_DIR) -> "ImpactModel":
        d = Path(model_dir)
        m = cls()
        m.t = _ImpactTables(d)
        mp = d / "impact_metrics.json"
        m.metrics = json.loads(mp.read_text()) if mp.exists() else {}
        bat, bowl = m.t["impact_batting"], m.t["impact_bowling"]
        m.players = {}
        for r in bat.itertuples(index=False):
            m.players[r.player_id] = {"player_id": r.player_id, "full_name": r.full_name, "name": r.name,
                                      "batting_hand": r.batting_hand}
        for r in bowl.itertuples(index=False):
            m.players.setdefault(r.player_id, {"player_id": r.player_id, "full_name": r.full_name, "name": r.name})
            m.players[r.player_id].update(bowling_type=r.bowling_type, bowling_category=r.bowling_category)
        return m

    # -------------------------------------------------------------- queries
    BAT_COLS = ["player_id", "full_name", "name", "batting_hand", "matches", "innings", "runs", "balls", "raw_sr",
                "expected_sr", "true_sr_delta", "batting_raa", "total_wpa", "clutch_wpa", "wpa_per_match",
                "impact_rating"]
    BOWL_COLS = ["player_id", "full_name", "name", "bowling_type", "bowling_category", "matches", "innings", "balls",
                 "runs_conceded", "wickets", "raw_econ", "expected_econ", "true_econ_delta", "bowling_raa",
                 "total_wpa", "clutch_wpa", "wpa_per_match", "impact_rating"]

    def _filtered(self, role: str, min_balls: int, season_from: int | None, season_to: int | None,
                  phase: str | None = None) -> pd.DataFrame:
        batting = role == "batting"
        if season_from is None and season_to is None and phase is None:
            df = self.t["impact_batting" if batting else "impact_bowling"].copy()
        else:
            suffix = "_phase" if phase else ""
            s = self.t[f"impact_{role}_season{suffix}"]
            lo = season_from if season_from is not None else 0
            hi = season_to if season_to is not None else 10_000
            s = s[(s.season >= lo) & (s.season <= hi)]
            if phase:
                s = s[s.phase == phase]
            add = (["runs", "balls", "dismissals", "xr", "xw", "batting_raa", "total_wpa", "clutch_wpa", "matches",
                    "wpa_matches", "innings", "fours", "sixes"] if batting else
                   ["balls", "deliveries", "runs_conceded", "wickets", "xr", "xw", "bowling_raa", "total_wpa",
                    "clutch_wpa", "matches", "wpa_matches", "innings", "extras", "dots"])
            keep = ["full_name", "name"] + (["batting_hand"] if batting else ["bowling_type", "bowling_category"])
            df = s.groupby("player_id").agg({**{c: "sum" for c in add}, **{c: "first" for c in keep}}).reset_index()
            (self._derive_batting if batting else self._derive_bowling)(df)
        df = df[df.balls >= min_balls].copy()
        df["impact_rating"] = _rating(df, self._bat_rating_cols() if batting else self._bowl_rating_cols())
        return df

    def get_leaderboard(self, role: str = "batting", sort: str = "total_wpa", min_balls: int = 250,
                        season_from: int | None = None, season_to: int | None = None, limit: int = 50) -> list[dict]:
        if role not in ("batting", "bowling"):
            raise ValueError("role must be 'batting' or 'bowling'")
        df = self._filtered(role, min_balls, season_from, season_to)
        batting = role == "batting"
        sort_col = {"raa": "batting_raa" if batting else "bowling_raa"}.get(sort, sort)
        if sort_col == "true_sr_delta" and not batting:
            sort_col = "true_econ_delta"
        if sort_col == "true_econ_delta" and batting:
            sort_col = "true_sr_delta"
        if sort_col not in df.columns:
            raise ValueError(f"unknown sort {sort}")
        ascending = sort_col == "true_econ_delta"  # conceding fewer than expected is better
        df = df.sort_values(sort_col, ascending=ascending).head(limit)
        cols = self.BAT_COLS if batting else self.BOWL_COLS
        return [_clean({**r, "display_name": display_name(r["player_id"], r["full_name"], r["name"])})
                for r in df[cols].to_dict("records")]

    def _row(self, table: str, player_id: str, cols: list[str]) -> dict | None:
        t = self.t[table]
        r = t[t.player_id == player_id]
        if r.empty:
            return None
        rec = r.iloc[0]
        out = {c: rec[c] for c in cols if c in rec.index}
        extra = ["dismissals", "average", "fours", "sixes"] if table == "impact_batting" else ["dots", "extras_per_ball"]
        out.update({c: rec[c] for c in extra if c in rec.index})
        out["display_name"] = display_name(player_id, rec.full_name, rec["name"])
        return _clean(out)

    def get_player_impact(self, player_id: str) -> dict:
        bat = self._row("impact_batting", player_id, self.BAT_COLS)
        bowl = self._row("impact_bowling", player_id, self.BOWL_COLS)
        if bat is None and bowl is None:
            raise KeyError(f"no impact data for {player_id}")
        bs = self.t["impact_batting_season"]
        ws = self.t["impact_bowling_season"]
        bs = bs[bs.player_id == player_id].set_index("season")
        ws = ws[ws.player_id == player_id].set_index("season")
        trend = []
        for s in sorted(set(bs.index) | set(ws.index)):
            b = bs.loc[s] if s in bs.index else None
            w = ws.loc[s] if s in ws.index else None
            trend.append(_clean({
                "season": int(s),
                "batting_runs": None if b is None else b.runs,
                "batting_balls": None if b is None else b.balls,
                "batting_raa": None if b is None else b.batting_raa,
                "batting_wpa": None if b is None else b.total_wpa,
                "true_sr_delta": None if b is None else b.true_sr_delta,
                "bowling_wickets": None if w is None else w.wickets,
                "bowling_raa": None if w is None else w.bowling_raa,
                "bowling_wpa": None if w is None else w.total_wpa,
                "true_econ_delta": None if w is None else w.true_econ_delta,
            }))
        mp = self.t["impact_match_performances"]
        top = mp[mp.player_id == player_id].sort_values("wpa_added", ascending=False).head(5)
        perf = [_clean({
            "match_id": r.match_id, "date": r.date, "season": r.season, "venue_canonical": r.venue_canonical,
            "opponent": r.opponent, "role": r.role, "summary": r.summary, "wpa_added": r.wpa_added,
            "clutch_wpa": r.clutch_wpa, "team_won": bool(r.team_won),
        }) for r in top.itertuples(index=False)]
        info = self.players.get(player_id, {})
        return {
            "player_id": player_id,
            "full_name": info.get("full_name") or (bat or bowl).get("full_name"),
            "display_name": (bat or bowl)["display_name"],
            "batting": bat,
            "bowling": bowl,
            "season_trend": trend,
            "top_clutch_performances": perf,
        }

    def get_era_trends(self) -> list[dict]:
        cols = ["season", "matches", "avg_first_innings", "overall_rpo", "powerplay_rpo", "middle_rpo", "death_rpo",
                "boundary_pct", "six_rate_per_100", "chase_win_pct", "dot_pct", "runs_per_wicket"]
        return [_clean(r) for r in self.t["impact_eras"][cols].to_dict("records")]

    # -------------------------------------------------------------- war room
    def recommend_bowlers(self, matchup_model, win_prob_model, striker_id: str, non_striker_id: str | None,
                          bowler_ids: list[str], venue_canonical: str, innings: int, over: float, runs: int,
                          wickets: int, target: int | None = None) -> dict:
        if not bowler_ids:
            raise ValueError("bowler_ids must not be empty")
        if innings not in (1, 2):
            raise ValueError("innings must be 1 or 2")
        players = matchup_model.players
        for pid in [striker_id, *bowler_ids] + ([non_striker_id] if non_striker_id else []):
            if pid not in players:
                raise KeyError(f"unknown player_id {pid}")
        bowled = overs_to_balls(over)
        br = 120 - bowled
        if br <= 0 or wickets >= 10:
            raise ValueError("innings is already complete")
        if innings == 2 and target is None:
            raise ValueError("target is required in the second innings")
        if innings == 2 and runs >= target:
            raise ValueError("target already reached")
        n_balls = min(6 - bowled % 6, br)
        phase = phase_for_over(bowled // 6)
        state = win_prob_model.predict_state(innings, over, runs, wickets, venue_canonical, target)
        cur_bowl = state["bowling_win_prob"]
        ep, vp, vc = win_prob_model._live_venue(venue_canonical)

        ns_share = STRIKER_SHARE if non_striker_id else 1.0
        n_s, n_n = n_balls * ns_share, n_balls * (1 - ns_share)
        gh_x, gh_w = np.polynomial.hermite_e.hermegauss(5)
        gh_w = gh_w / gh_w.sum()

        bowl_tab = self.t["impact_bowling"].set_index("player_id")
        evals = []
        states = []
        for bid in bowler_ids:
            rs = matchup_model.ball_rates(striker_id, bid, venue_canonical, phase, innings, wickets_down=wickets)
            rn = (matchup_model.ball_rates(non_striker_id, bid, venue_canonical, phase, innings, wickets_down=wickets)
                  if non_striker_id else rs)
            extras = float(bowl_tab.loc[bid, "extras_per_ball"]) if bid in bowl_tab.index else 0.06
            exp_runs = n_s * rs["runs"] + n_n * rn["runs"] + n_balls * extras
            p_ball = ns_share * rs["dis"] + (1 - ns_share) * rn["dis"]
            p0 = (1 - p_ball) ** n_balls
            pk = np.array([p0, n_balls * p_ball * (1 - p_ball) ** (n_balls - 1), 0.0])
            pk[2] = max(1 - pk[0] - pk[1], 0.0)
            # an over with a wicket in it usually yields fewer runs
            damp = np.array([1.0, 0.85, 0.7])
            scale = exp_runs / max(float((pk * damp).sum()), 1e-9)
            run_means = damp * scale
            sd = math.sqrt(max(n_balls * 2.2 * max(exp_runs / max(n_balls, 1), 0.3), 0.5))
            for k in range(3):
                for x, w in zip(gh_x, gh_w):
                    r_add = max(run_means[k] + x * sd, 0.0)
                    states.append((len(evals), pk[k] * w, br - n_balls, runs + r_add, min(wickets + k, 10)))
            evals.append({"bowler_id": bid, "rs": rs, "exp_runs": exp_runs, "p_ball": p_ball, "p_wicket": 1 - p0})

        st = np.array([s[1:] for s in states], dtype=float)
        owner = np.array([s[0] for s in states])
        bat_p = win_prob_model.batting_win_prob(
            innings, st[:, 1], np.round(st[:, 2]), st[:, 3], ep, vp, vc,
            None if innings == 1 else np.full(len(st), target))
        bowl_after = np.bincount(owner, weights=st[:, 0] * (1 - bat_p), minlength=len(evals)) / \
            np.bincount(owner, weights=st[:, 0], minlength=len(evals))

        recs = []
        for e, after in zip(evals, bowl_after):
            bid = e["bowler_id"]
            info = players[bid]
            h_s = matchup_model.h2h.get((striker_id, bid), (0, 0, 0, 0, 0, 0))
            h_n = matchup_model.h2h.get((non_striker_id, bid), (0, 0, 0, 0, 0, 0)) if non_striker_id else (0,) * 6
            hb, hr, hd = h_s[0] + h_n[0], h_s[1] + h_n[1], h_s[2] + h_n[2]
            recs.append({
                "bowler_id": bid, "full_name": info["full_name"], "bowling_type": info["bowling_type"],
                "display_name": player_label(players, bid),
                "bowling_category": info["bowling_category"],
                "expected_over_runs": round(e["exp_runs"], 2),
                "expected_wicket_prob": round(e["p_wicket"], 3),
                "wicket_prob_per_ball": round(e["p_ball"], 6),
                "expected_bowling_win_prob_after": round(float(after), 4),
                "expected_wp_swing": round(float(after - cur_bowl), 4),
                "historical_h2h_balls": int(hb),
                "historical_h2h_sr": round(100 * hr / hb, 1) if hb else None,
                "historical_h2h_dismissals": int(hd),
                "_h2h_striker": h_s, "_rs": e["rs"],
            })
        recs.sort(key=lambda r: r["expected_bowling_win_prob_after"], reverse=True)
        striker = players[striker_id]
        for i, r in enumerate(recs, start=1):
            r["rank"] = i
            r["tactical_rationale"] = self._rationale(
                r, player_label(players, striker_id), striker["batting_hand"], innings, runs, wickets,
                target, br, bowled, recs,
            )
            r.pop("_h2h_striker")
            r.pop("_rs")
        ordered = [{"rank": r.pop("rank"), **r} for r in recs]

        def person(pid):
            if not pid:
                return None
            p = players[pid]
            return {"player_id": pid, "full_name": p["full_name"], "display_name": player_label(players, pid),
                    "batting_hand": p["batting_hand"]}

        return {
            "match_state": {"innings": innings, "over": over, "runs": runs, "wickets": wickets, "target": target,
                            "venue_canonical": venue_canonical, "phase": phase, "balls_in_simulated_over": n_balls,
                            "current_bowling_win_prob": cur_bowl, "current_batting_win_prob": state["batting_win_prob"]},
            "striker": person(striker_id),
            "non_striker": person(non_striker_id),
            "recommendations": ordered,
        }

    @staticmethod
    def _rationale(r, bat_name, batting_hand, innings, runs, wickets, target, br, bowled, recs) -> str:
        bowl_name = r["display_name"]
        b, rr, dis = r["_h2h_striker"][:3]
        if b >= 12 and dis >= 2:
            hook = f"{bowl_name} has removed {bat_name} {dis} times in {b} balls"
        elif b >= 12 and 100 * rr / b < 115:
            hook = f"{bowl_name} has kept {bat_name} to a strike rate of {100 * rr / b:.0f} over {b} balls"
        elif b >= 12 and 100 * rr / b > 165:
            hook = f"Risky: {bat_name} has struck {bowl_name} at {100 * rr / b:.0f} over {b} balls"
        else:
            hook = (f"{bowl_name} ({r['bowling_type']}) against {batting_hand.lower()} {bat_name} projects a strike rate of "
                    f"{100 * r['_rs']['runs']:.0f}")
        if innings == 2:
            need = target - runs
            sit = f"with {need} needed off {br}"
        else:
            sit = f"at {runs}/{wickets} after {bowled // 6}.{bowled % 6} overs"
        verdict = "best option" if r is recs[0] else ("avoid here" if r is recs[-1] and len(recs) > 2 else "viable")
        return (f"{hook}. The model expects {r['expected_over_runs']:.1f} runs and a {100 * r['expected_wicket_prob']:.0f}% "
                f"wicket chance {sit} ({verdict}, {100 * r['expected_wp_swing']:+.1f} pts bowling win probability).")


if __name__ == "__main__":
    print(json.dumps(ImpactModel().train(), indent=2))
