"""Model tests against the real unified IPL database and trained artifacts.

Requires `uv run python -m models.train_all` to have been run once. Every
threshold here is checked on the 2024+ holdout the models never trained on.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from models.claim_verifier import FEATURED_SCHEMA_VERSION, _Cmp
from models.common import DEFAULT_DB, DEFAULT_MODEL_DIR

KOHLI, DHONI, BUMRAH, ABD, RUSSELL = "ba607b88", "4a8a2e3b", "462411b3", "c4487b84", "bbd41817"
ROHIT, SKY, RASHID, NARINE, CHAHAL = "740742ef", "271f83cd", "5f547c8b", "9d430b40", "57ee1fde"
MALINGA, GAYLE, SANDEEP = "a12e1d51", "db584dad", "ce820073"
WANKHEDE = "Wankhede Stadium, Mumbai"
CHINNASWAMY = "M. Chinnaswamy Stadium, Bengaluru"

pytestmark = pytest.mark.skipif(not (DEFAULT_MODEL_DIR / "metrics.json").exists(),
                                reason="run `uv run python -m models.train_all` first")


@pytest.fixture(scope="session")
def wp():
    from models.win_probability import WinProbabilityModel
    return WinProbabilityModel.load(DEFAULT_MODEL_DIR)


@pytest.fixture(scope="session")
def mu():
    from models.matchup_model import MatchupPredictor
    return MatchupPredictor.load(DEFAULT_MODEL_DIR)


@pytest.fixture(scope="session")
def im():
    from models.impact_model import ImpactModel
    return ImpactModel.load(DEFAULT_MODEL_DIR)


@pytest.fixture(scope="session")
def cv():
    from models.claim_verifier import ClaimVerifier
    return ClaimVerifier(DEFAULT_DB, DEFAULT_MODEL_DIR)


@pytest.fixture(scope="session")
def metrics():
    return json.loads((DEFAULT_MODEL_DIR / "metrics.json").read_text(encoding="utf-8"))


# ===================================================================== win probability
class TestWinProbability:
    def test_super_over_winner_does_not_overwrite_regulation_tie(self, wp):
        curve = wp.predict_match_curve(DEFAULT_DB, "1529281")
        assert curve["super_over"] is True
        assert curve["winner"] == "Kolkata Knight Riders"
        assert curve["super_over_summary"] == "Level after regulation · Kolkata Knight Riders won the Super Over in 1 ball"
        last = curve["points"][-1]
        assert (last["innings"], last["over"], last["runs"], last["team1_win_prob"]) == (2, 20, 155, 0.5)

    def test_metrics_out_of_sample(self, metrics):
        w = metrics["win_probability"]
        assert max(w["train_seasons"]) <= 2023
        assert min(w["test_seasons"]) >= 2024
        assert w["innings1_auc"] > 0.72
        assert w["innings2_auc"] > 0.80
        # both must beat a coin flip's 0.25 Brier score; innings 2 by a wide margin
        assert w["innings1_brier"] < 0.225
        assert w["innings2_brier"] < 0.17
        assert w["sample_counts"]["test_matches"] > 150

    def test_calibration_bins(self, metrics):
        bins = metrics["win_probability"]["calibration_bins"]
        assert len(bins) == 10
        assert sum(b["count"] for b in bins) > 0
        filled = [b for b in bins if b["count"] >= 500]
        for b in filled:
            assert 0 <= b["mean_predicted"] <= 1 and 0 <= b["actual_win_rate"] <= 1
            assert abs(b["mean_predicted"] - b["actual_win_rate"]) < 0.12

    def test_predict_state_schema(self, wp):
        s = wp.predict_state(1, 10.0, 85, 2, WANKHEDE)
        for k in ("batting_win_prob", "bowling_win_prob", "venue_par_score", "expected_final_score",
                  "required_run_rate", "current_run_rate"):
            assert k in s
        assert s["batting_win_prob"] + s["bowling_win_prob"] == pytest.approx(1.0, abs=1e-3)
        assert s["current_run_rate"] == pytest.approx(8.5)
        assert s["expected_final_score"] > 85
        start = wp.predict_state(1, 0.0, 0, 0, WANKHEDE)["batting_win_prob"]
        assert 0.38 < start < 0.55  # batting first wins about 45% in the IPL

    def test_boundary_rules(self, wp):
        assert wp.predict_state(2, 18.2, 190, 5, WANKHEDE, target=188)["batting_win_prob"] == 1.0
        assert wp.predict_state(2, 17.0, 150, 10, WANKHEDE, target=188)["batting_win_prob"] == 0.0
        assert wp.predict_state(2, 20.0, 180, 6, WANKHEDE, target=188)["batting_win_prob"] == 0.0

    def test_monotonic_runs_and_wickets(self, wp):
        ep, vp, vc = wp._live_venue(WANKHEDE)
        # innings 2: more runs scored -> higher chase probability
        p_runs = wp.batting_win_prob(2, np.full(9, 30), np.arange(120, 165, 5), np.full(9, 4), ep, vp, vc,
                                     np.full(9, 180))
        assert np.all(np.diff(p_runs) >= -1e-9)
        # innings 2: more wickets down -> lower chase probability
        p_wk = wp.batting_win_prob(2, np.full(10, 30), np.full(10, 140), np.arange(10), ep, vp, vc, np.full(10, 180))
        assert np.all(np.diff(p_wk) <= 1e-9)
        # innings 1: same pattern for runs and wickets
        p1 = wp.batting_win_prob(1, np.full(8, 60), np.arange(40, 120, 10), np.full(8, 2), ep, vp, vc)
        assert np.all(np.diff(p1) >= -1e-9)
        p1w = wp.batting_win_prob(1, np.full(10, 60), np.full(10, 80), np.arange(10), ep, vp, vc)
        assert np.all(np.diff(p1w) <= 1e-9)
        # bigger target with the same score -> harder chase
        p_t = wp.batting_win_prob(2, np.full(6, 36), np.full(6, 120), np.full(6, 3), ep, vp, vc,
                                  np.arange(160, 220, 10))
        assert np.all(np.diff(p_t) <= 1e-9)

    def test_match_curve(self, wp):
        import duckdb
        con = duckdb.connect(str(DEFAULT_DB), read_only=True)
        mid = con.execute("SELECT match_id FROM matches WHERE season = 2025 AND winner IS NOT NULL "
                          "AND result_type <> 'tie' ORDER BY date LIMIT 1").fetchone()[0]
        con.close()
        c = wp.predict_match_curve(DEFAULT_DB, mid)
        pts = c["points"]
        assert len(pts) >= 30
        assert {p["innings"] for p in pts} == {1, 2}
        assert all(0 <= p["team1_win_prob"] <= 1 for p in pts)
        last = pts[-1]["team1_win_prob"]
        assert last in (0.0, 1.0) or abs(last - 0.5) > 0.3

    def test_saved_fit_keeps_cricket_logic_in_its_signs(self, wp):
        # The model is monotone because every curve cricket gives a direction to has a weight bounded at
        # zero, not because the data happened to agree. A fit that stopped early could leave that unproven.
        from models.win_probability import MonotoneSplineLogit
        for model in (wp.inn1, wp.inn2):
            assert isinstance(model, MonotoneSplineLogit)
            assert model.converged_ and model.n_iter_ < 600
            assert model.monotone_mask_.sum() > 100 and (~model.monotone_mask_).sum() > 0
            assert (model.coef_[model.monotone_mask_] >= 0).all()

    def test_fit_is_deterministic_and_barely_moved_by_two_matches(self, wp):
        # WPA is a sum of thousands of small win-probability changes, so it inherits any wobble in the fit.
        # The fit is a convex problem solved from a fixed start: the same data must give the same model, and
        # two matches more or less must only nudge it (the trees this replaced moved by whole steps).
        from models.win_probability import INN2_FEATURES, MonotoneSplineLogit
        df = wp._training_frame(DEFAULT_DB)
        part = df[(df.season <= 2010) & (df.innings == 2)]
        X = wp.features(2, part.balls_remaining, part.runs, part.wickets, part.era_par_score,
                        part.venue_par_score, part.venue_chase_win_rate, part.target)[INN2_FEATURES]
        a = MonotoneSplineLogit(2).fit(X, part.y, part.match_id)
        b = MonotoneSplineLogit(2).fit(X, part.y, part.match_id)
        assert np.array_equal(a.coef_, b.coef_) and a.intercept_ == b.intercept_
        keep = ~part.match_id.isin(part.match_id.unique()[:2]).to_numpy()
        c = MonotoneSplineLogit(2).fit(X[keep], part.y[keep], part.match_id[keep])
        move = np.abs(a.predict_proba(X)[:, 1] - c.predict_proba(X)[:, 1])
        assert np.median(move) < 0.005 and move.max() < 0.05

    def test_no_monotonicity_violation_on_a_dense_grid(self, wp):
        # Checked over every reachable kind of state, not a handful: more runs never lowers the batting
        # side's chance, another wicket never raises it, and a bigger target never makes a chase easier.
        ep, vp, vc = wp._live_venue(WANKHEDE)
        br, runs, wk = np.meshgrid(np.arange(1, 121, 7), np.arange(0, 261, 3), np.arange(10), indexing="ij")
        p1 = wp.batting_win_prob(1, br.ravel(), runs.ravel(), wk.ravel(), ep, vp, vc).reshape(br.shape)
        assert (np.diff(p1, axis=1) >= -1e-12).all() and (np.diff(p1, axis=2) <= 1e-12).all()
        br, runs, wk, tg = np.meshgrid(np.arange(0, 121, 8), np.arange(0, 241, 6), np.arange(10),
                                       np.arange(100, 261, 10), indexing="ij")
        p2 = wp.batting_win_prob(2, br.ravel(), runs.ravel(), wk.ravel(), ep, vp, vc, tg.ravel()).reshape(br.shape)
        assert (np.diff(p2, axis=1) >= -1e-12).all()
        assert (np.diff(p2, axis=2) <= 1e-12).all()
        assert (np.diff(p2, axis=3) <= 1e-12).all()

    def test_expected_remaining_runs_surface_is_smooth_and_monotone(self, wp):
        rs = wp.remaining_share
        assert rs.shape == (121, 11)
        assert (rs[0] == 0).all() and (rs[:, 10] == 0).all()
        assert (np.diff(rs, axis=0) >= -1e-12).all()          # more balls left, never fewer runs to come
        assert (np.diff(rs, axis=1) <= 1e-12).all()           # another wicket down, never more
        # smooth: one ball changes the expected share by at most a few hundredths, with no kinks
        assert np.abs(np.diff(rs[1:], axis=0)).max() < 0.02
        assert np.abs(np.diff(rs[1:], n=2, axis=0)).max() < 0.002
        assert 0.85 < rs[120, 0] < 1.15                      # a fresh innings expects about an era par

    def test_clutch_weight_ramps_instead_of_jumping(self):
        # A hard cut at 20% and 80% made a ball at 19.9% count for nothing and one at 20.1% in full, so a
        # refit that nudged it across moved its whole WPA in or out of a clutch total.
        from models.impact_model import _clutch_weight
        p = np.linspace(0, 1, 100_001)
        for death in (False, True):
            w = _clutch_weight(p, np.full(p.shape, death))
            assert ((w >= 0) & (w <= 1)).all()
            assert np.abs(np.diff(w)).max() < 2.1e-4           # slope at most 20 per unit of win probability
        gen = _clutch_weight(np.array([0.05, 0.10, 0.15, 0.20, 0.5, 0.80, 0.85, 0.90, 0.95]), np.zeros(9, bool))
        assert gen == pytest.approx([0, 0, 0.5, 1, 1, 1, 0.5, 0, 0])
        dc = _clutch_weight(np.array([0.04, 0.075, 0.10, 0.5, 0.90, 0.925, 0.96]), np.ones(7, bool))
        assert dc == pytest.approx([0, 0.5, 1, 1, 1, 0.5, 0])


# ===================================================================== matchup
class TestMatchup:
    def test_beats_league_baseline_out_of_sample(self, metrics):
        m = metrics["matchup"]
        assert min(m["test_seasons"]) >= 2024
        assert m["model"]["dismissal_logloss"] < m["league_baseline"]["dismissal_logloss"]
        assert m["model"]["boundary_logloss"] < m["league_baseline"]["boundary_logloss"]
        assert m["model"]["dot_logloss"] < m["league_baseline"]["dot_logloss"]
        assert m["model"]["runs_rmse"] < m["league_baseline"]["runs_rmse"]

    @staticmethod
    def _check_block(r):
        p = r["predicted"]
        for k in ("dismissal_prob_per_ball", "boundary_prob", "dot_prob"):
            assert 0 < p[k] < 1
        lo, hi = p["expected_strike_rate_ci"]
        assert lo <= p["expected_strike_rate"] <= hi
        assert 0 <= p["shrinkage_weight"] <= 1
        assert p["expected_balls_per_dismissal"] == pytest.approx(1 / p["dismissal_prob_per_ball"], rel=0.02)
        assert p["advantage_label"] in ("Strong Batter Edge", "Slight Batter Edge", "Even Contest",
                                        "Slight Bowler Edge", "Strong Bowler Edge")
        assert p["sample_reliability"] in ("High", "Medium", "Low", "Prior Only")
        assert set(r["league_baseline"]) >= {"strike_rate", "dismissal_prob", "boundary_pct", "dot_pct"}

    def test_bowler_mode(self, mu):
        r = mu.predict_matchup(KOHLI, bowler_id=BUMRAH, phase="Powerplay", innings=1)
        assert r["opponent"]["type"] == "bowler"
        assert r["historical"]["balls"] >= 60
        self._check_block(r)

    def test_bowling_type_mode(self, mu):
        r = mu.predict_matchup(KOHLI, bowling_type="Left-arm Orthodox", venue_canonical=CHINNASWAMY, phase="Middle")
        assert r["opponent"]["type"] == "bowling_type"
        assert r["historical"]["balls"] > 500
        self._check_block(r)
        assert r["predicted"]["sample_reliability"] in ("High", "Medium")

    def test_matchup_weight_and_scoring_edge_use_real_observations(self, mu):
        h2h = mu.predict_matchup(KOHLI, bowler_id=BUMRAH, phase="Middle")
        assert h2h["historical"]["balls"] == 108
        assert 0.40 <= h2h["predicted"]["shrinkage_weight"] <= 0.60
        assert h2h["predicted"]["advantage_basis"] == "scoring_and_dismissals"
        spin = mu.predict_matchup(KOHLI, bowling_type="Left-arm Orthodox", phase="Middle")
        assert spin["historical"]["balls"] == 940
        assert 0.85 <= spin["predicted"]["shrinkage_weight"] <= 0.90
        assert spin["predicted"]["advantage_label"].endswith("Bowler Edge")
        assert spin["predicted"]["advantage_basis"] == "scoring_rate"
        assert spin["predicted"]["expected_strike_rate"] < spin["context_baseline"]["strike_rate"]

    def test_shrinkage_grows_with_sample(self, mu):
        # same batter, opponents with very different head-to-head volumes
        tiny = mu.predict_matchup(KOHLI, bowler_id=SANDEEP)
        r_type = mu.predict_matchup(KOHLI, bowling_type="Right-arm Pace")
        assert r_type["predicted"]["shrinkage_weight"] > tiny["predicted"]["shrinkage_weight"]
        # no history at all -> prior only, CI wider than for a big sample
        none = mu.predict_matchup(KOHLI, bowler_id=RASHID if mu.h2h.get((KOHLI, RASHID)) is None else MALINGA)
        assert none["predicted"]["shrinkage_weight"] <= r_type["predicted"]["shrinkage_weight"]

    def test_prediction_pulled_toward_context(self, mu):
        # a small, extreme head-to-head should land between history and the context baseline
        r = mu.predict_matchup(KOHLI, bowler_id=SANDEEP)
        hist = r["historical"]["strike_rate"]
        pred = r["predicted"]["expected_strike_rate"]
        base = r["league_baseline"]["strike_rate"]
        assert min(hist, base) - 25 <= pred <= max(hist, base) + 25

    def test_unknown_batter(self, mu):
        with pytest.raises(KeyError):
            mu.predict_matchup("nobody00")


# ===================================================================== impact
class TestImpact:
    def test_tables_and_conservation(self, im, metrics):
        for name in ("impact_batting", "impact_bowling", "impact_batting_season", "impact_bowling_season",
                     "impact_match_performances", "impact_match_ledger", "impact_eras"):
            assert len(im.t[name]) > 0
        m = metrics["impact"]
        assert m["players_scored"] > 500
        assert m["wpa_conservation_check"] < 1e-6
        assert m["wpa_matches_scored"] + m["wpa_matches_not_scored"] == m["matches_scored"]
        assert m["wpa_matches_scored"] == len(im.t["impact_match_ledger"])

    def test_every_match_adds_up_to_its_result(self, im):
        # Rebuilt from the saved per-player rows and the match results, not from the model's own check: what a
        # side's players were credited, plus the two swings credited to nobody (wides, and the gap where the
        # first-innings model hands over to the chase model), is exactly result minus starting win probability.
        from models.common import load_matches
        led = im.t["impact_match_ledger"].set_index("match_id")
        mt = load_matches(DEFAULT_DB).set_index("match_id").loc[led.index]
        result = np.where(mt.result_type == "tie", 0.5, (mt.winner == led.first_team).astype(float))
        credit = im.t["impact_match_performances"].groupby(["match_id", "team"]).wpa_added.sum()
        first = credit.reindex(pd.MultiIndex.from_arrays([led.index, led.first_team])).to_numpy()
        second = credit.reindex(pd.MultiIndex.from_arrays([led.index, led.second_team])).to_numpy()
        owed = result - led.start_first.to_numpy()
        assert np.abs(first + led.wides_first - led.handover - owed).max() < 1e-9
        assert np.abs(second + led.wides_second + led.handover + owed).max() < 1e-9
        # the parts no player is credited with stay small next to a match (which is worth one win)
        assert (led.wides_first + led.wides_second).mean() < 0.12
        assert led.handover.abs().mean() < 0.06
        assert abs(led.handover.mean()) < 0.02

    def test_wpa_only_where_the_match_can_be_read(self, im):
        from models.common import clean_match_ids, load_matches
        led = im.t["impact_match_ledger"].set_index("match_id")
        mt = load_matches(DEFAULT_DB).set_index("match_id")
        assert set(led.index) <= clean_match_ids(DEFAULT_DB)
        assert not mt.loc[led.index, "result_type"].eq("no result").any()
        assert "1370353" not in led.index            # 2023 final: rain cut the chase to 15 overs
        # a first innings of 119 balls with the plain target: the umpires gave one over five balls
        assert {"335987", "501202"} <= set(led.index)
        ties = mt.index[mt.result_type == "tie"]
        assert len(ties) > 10 and led.loc[ties, "result_first"].eq(0.5).all()
        assert set(im.t["impact_match_performances"].match_id) == set(led.index)
        for name in ("impact_batting", "impact_bowling"):
            t = im.t[name]
            assert (t.wpa_matches <= t.matches).all()
            q = t[t.wpa_matches > 0]
            assert np.allclose(q.wpa_per_match, q.total_wpa / q.wpa_matches)

    def test_legends_lead_batting(self, im):
        top = [r["player_id"] for r in im.get_leaderboard("batting", "total_wpa", limit=25)]
        legends = {KOHLI, GAYLE, ABD, "dcce6f09", ROHIT, "99b75528", "1dc12ab9", SKY, RUSSELL, "b17e2f24"}
        assert len(legends & set(top)) >= 4

    def test_legends_lead_bowling(self, im):
        top = [r["player_id"] for r in im.get_leaderboard("bowling", "total_wpa", limit=25)]
        legends = {BUMRAH, NARINE, RASHID, MALINGA, CHAHAL, "495d42a5", "2e81a32d"}
        assert len(legends & set(top)) >= 3
        econ = im.get_leaderboard("bowling", "true_econ_delta", limit=5)
        assert econ[0]["true_econ_delta"] <= econ[-1]["true_econ_delta"]

    def test_expected_runs_are_per_legal_ball(self, im):
        # Two bowlers in the same context each bowl an over for 6; y also bowls three wides. Both are
        # expected to concede the league's runs per legal ball (15 off 12, so 7.5 an over): the wides are
        # three runs y gave away, not three more balls he is allowed runs for.
        from models.impact_model import _expected
        ctx = dict(era_bucket="2023-26", venue_canonical="g", innings=1, phase="Death", wb=0)
        d = pd.DataFrame([dict(ctx, bowler="x", runs=1.0, legal=1.0)] * 6
                         + [dict(ctx, bowler="y", runs=1.0, legal=1.0)] * 6
                         + [dict(ctx, bowler="y", runs=1.0, legal=0.0)] * 3)
        d["xr"] = _expected(d, d.runs.to_numpy(), d.legal.to_numpy())
        g = d.groupby("bowler")[["runs", "xr"]].sum()
        assert g.xr.tolist() == pytest.approx([7.5, 7.5])
        assert (g.runs - g.xr).tolist() == pytest.approx([-1.5, 1.5])
        assert d.loc[d.legal == 0, "xr"].eq(0).all()

        # A ground's rate is pulled toward the all-grounds rate, harder the fewer balls it has. The pull
        # must not create or destroy runs: across the grounds, expected still adds up to what was scored.
        two = pd.DataFrame([dict(ctx, venue_canonical="big", runs=2.0, legal=1.0)] * 300
                           + [dict(ctx, venue_canonical="small", runs=0.5, legal=1.0)] * 30)
        two["xr"] = _expected(two, two.runs.to_numpy(), two.legal.to_numpy())
        per = two.groupby("venue_canonical").xr.mean()
        assert two.xr.sum() == pytest.approx(two.runs.sum())
        assert 0.5 < per["small"] < per["big"] < 2.0

        bowl = im.t["impact_bowling"]
        assert bowl.xr.sum() == pytest.approx(bowl.runs_conceded.sum(), rel=1e-6)    # the league is exactly average
        q = bowl[bowl.balls >= 250]
        assert np.allclose(q.expected_econ, 6 * q.xr / q.balls)
        assert np.allclose(q.extras_per_ball, q.extras / q.balls)

    def test_runs_above_average_cancel_out_across_the_league(self, im):
        """"Average" has to mean the league's: summed over everyone, runs above average come to nothing,
        for batters and for bowlers, in every era. A wicket costs most at the moments it falls least
        often, so charging the expected wickets at each ball's own price left batters 3,900 runs above
        average between them and bowlers 3,600 below; the price is now scaled so each context balances."""
        from models.common import era_bucket
        for table, col in (("impact_batting", "batting_raa"), ("impact_bowling", "bowling_raa")):
            assert abs(im.t[table][col].sum()) < 1e-6
            seasons = im.t[table + "_season"]
            per_era = seasons.groupby(seasons.season.map(era_bucket))[col].sum()
            assert len(per_era) == 4 and per_era.abs().max() < 1e-6
            assert im.t[table][col].abs().max() > 300          # and it is not zero player by player

    def test_bowlers_are_not_charged_byes_off_a_no_ball(self, im):
        """A no-ball costs the bowler one run plus whatever the bat does with it; byes and leg byes run
        off it are entered apart (since the 2017 law change) and are the fielding side's, not his.
        Archer has 11 such runs, the most of anyone."""
        from models.common import load_deliveries
        d = load_deliveries(DEFAULT_DB)
        assert (d.bowler_runs == d.runs_conceded).all()
        fair = ~(d.is_wide | d.is_noball)
        assert (d.runs_conceded[fair] == d.runs_batter[fair]).all()
        as_scored = np.where(fair, d.runs_batter, d.runs_total)
        assert 60 <= (as_scored - d.runs_conceded).sum() < 100
        assert (as_scored - d.runs_conceded)[d.bowler_id == "5574750c"].sum() == 11
        assert im.t["impact_bowling"].runs_conceded.sum() == d.runs_conceded.sum()

    def test_impact_rating_range(self, im):
        rows = im.get_leaderboard("batting", "impact_rating", limit=50)
        vals = [r["impact_rating"] for r in rows]
        assert all(0 <= v <= 100 for v in vals)
        assert vals == sorted(vals, reverse=True)

    def test_player_impact(self, im):
        r = im.get_player_impact(BUMRAH)
        assert r["bowling"]["wickets"] > 100
        assert len(r["season_trend"]) >= 8
        assert len(r["top_clutch_performances"]) == 5
        with pytest.raises(KeyError):
            im.get_player_impact("nobody00")

    def test_scoring_inflation_2023_on(self, im):
        eras = {r["season"]: r for r in im.get_era_trends()}
        old = np.mean([eras[s]["overall_rpo"] for s in range(2008, 2023) if s in eras])
        new = np.mean([eras[s]["overall_rpo"] for s in range(2023, 2027) if s in eras])
        assert new > old + 0.8
        assert np.mean([eras[s]["avg_first_innings"] for s in range(2024, 2027) if s in eras]) > 185

    def test_recommend_bowlers(self, im, mu, wp):
        r = im.recommend_bowlers(mu, wp, KOHLI, "b4b99816", [BUMRAH, CHAHAL, RASHID, "a818c1be"],
                                 WANKHEDE, innings=2, over=16.0, runs=145, wickets=4, target=185)
        recs = r["recommendations"]
        assert [x["rank"] for x in recs] == [1, 2, 3, 4]
        assert 0 <= r["match_state"]["current_bowling_win_prob"] <= 1
        swings = [x["expected_wp_swing"] for x in recs]
        assert swings == sorted(swings, reverse=True)
        assert max(swings) - min(swings) > 0.002  # the choice of bowler actually moves the needle
        for x in recs:
            assert 0 <= x["expected_bowling_win_prob_after"] <= 1
            assert 0 <= x["expected_wicket_prob"] <= 1
            assert 2 < x["expected_over_runs"] < 20
            assert x["tactical_rationale"]
            assert x["display_name"] in x["tactical_rationale"]
        bum = next(x for x in recs if x["bowler_id"] == BUMRAH)
        assert bum["historical_h2h_balls"] >= 60

    def test_broadcast_names_on_impact_leaderboards_and_detail(self, im):
        for role in ("batting", "bowling"):
            rows = im.get_leaderboard(role, limit=20)
            assert rows and all(row["display_name"] for row in rows)
        player = im.get_player_impact(BUMRAH)
        assert player["display_name"] == player["bowling"]["display_name"] == "Jasprit Bumrah"

    def test_recommend_bowlers_validation(self, im, mu, wp):
        with pytest.raises(ValueError):
            im.recommend_bowlers(mu, wp, KOHLI, None, [], WANKHEDE, 1, 5.0, 40, 1)
        with pytest.raises(ValueError):
            im.recommend_bowlers(mu, wp, KOHLI, None, [BUMRAH], WANKHEDE, 2, 5.0, 40, 1, target=None)


# ===================================================================== claim verifier
ARCHETYPE_CLAIMS = {
    "player_vs_bowling_type": "Virat Kohli struggles against left-arm spin",
    "player_at_ground": "AB de Villiers loves batting at the Chinnaswamy",
    "player_in_phase": "Rohit Sharma is weak in the powerplay",
    "player_innings_split": "Virat Kohli is a better batter when chasing",
    "batter_vs_bowler": "Sandeep Sharma has Virat Kohli's number",
    "bowler_in_phase": "Jasprit Bumrah is the best death bowler in the IPL",
    "ground_chasing_bias": "Teams love chasing at the Chinnaswamy",
    "ground_toss_impact": "Winning the toss is a big advantage at the Wankhede",
    "ground_pace_vs_spin": "Chepauk is a spinners' paradise",
    "ground_scoring": "The Chinnaswamy is a high-scoring ground",
    "batting_hand_vs_bowling_type": "Left-handers struggle against off-spin",
    "era_scoring_shift": "The Impact Player era since 2023 has inflated IPL scoring",
    "player_clutch_wpa": "MS Dhoni is the most clutch finisher in IPL history",
}
VERDICTS = {"CONFIRMED", "PARTIALLY TRUE", "BUSTED", "UNPROVEN", "SMALL SAMPLE"}


def _check_schema(r):
    for k in ("claim", "parsed_intent", "verdict", "confidence", "headline", "explanation", "primary_metric",
              "secondary_metrics", "statistics", "comparison_chart", "chart_metric_label"):
        assert k in r, k
    assert r["verdict"] in VERDICTS
    assert r["confidence"] in ("High", "Medium", "Low")
    assert set(r["parsed_intent"]) >= {"claim_type", "entities", "hypothesis"}
    pm = r["primary_metric"]
    assert set(pm) >= {"label", "actual", "baseline", "delta", "unit"}
    s = r["statistics"]
    assert s["sample_size"] > 0
    assert 0 <= s["p_value"] <= 1
    assert r["comparison_chart"], "chart data must not be empty"
    for bar in r["comparison_chart"]:
        assert set(bar) >= {"label", "value", "baseline", "sample", "highlight"}
    assert isinstance(r["headline"], str) and len(r["headline"]) > 20


class TestClaimVerifier:
    @pytest.mark.parametrize(("claim", "phase", "hypothesis"), [
        ("Is Kohli slow in the middle overs?", "Middle", "negative"),
        ("Is Kohli fast in the powerplay?", "Powerplay", "positive"),
        ("Is Kohli explosive in the death overs?", "Death", "positive"),
    ])
    def test_batting_rate_questions_use_the_named_phase(self, cv, claim, phase, hypothesis):
        result = cv.verify_claim(claim)
        intent = result["parsed_intent"]
        assert intent["claim_type"] == "player_in_phase"
        assert intent["entities"]["phase"] == phase
        assert intent["hypothesis"] == hypothesis
        assert result["statistics"]["sample_size"] > 100
        assert not result.get("unmatched")

    @pytest.mark.parametrize("kind,claim", list(ARCHETYPE_CLAIMS.items()))
    def test_archetypes(self, cv, kind, claim):
        r = cv.verify_claim(claim)
        assert r["parsed_intent"]["claim_type"] == kind
        _check_schema(r)

    @pytest.mark.parametrize("text,pid", [
        ("VK struggles against leg spin", KOHLI), ("King Kohli loves pace", KOHLI),
        ("MSD is the most clutch finisher", DHONI), ("Thala is clutch", DHONI),
        ("SKY dominates spin", SKY), ("Boom Boom Bumrah is the best death bowler", BUMRAH),
        ("Mr 360 struggles against leggies", ABD),
    ])
    def test_player_aliases(self, cv, text, pid):
        assert cv.parse(text)["players"][0] == pid

    @pytest.mark.parametrize("text,ground", [
        ("Spinners dominate at Chepauk", "M. A. Chidambaram Stadium"),
        ("Teams love chasing at the Kotla", "Arun Jaitley Stadium"),
        ("Toss matters at Motera", "Narendra Modi Stadium"),
        ("Chasing is easy at Eden Gardens", "Eden Gardens"),
        ("Mumbai Indians love chasing at the Chinnaswamy", "M. Chinnaswamy Stadium"),
    ])
    def test_ground_aliases(self, cv, text, ground):
        assert cv.parse(text)["ground"].startswith(ground)

    @pytest.mark.parametrize("text,bt", [
        ("Kohli struggles against SLA", "Left-arm Orthodox"), ("Kohli vs left arm spin", "Left-arm Spin"),
        ("Rohit vs leggies", "Leg-spin"), ("Gill vs offie", "Off-spin"), ("Pant vs chinaman", "Left-arm Wrist-spin"),
        ("Pant vs left arm wrist spin", "Left-arm Wrist-spin"), ("Gayle destroys pace", "Pace"),
        ("Dhoni struggles against seam", "Pace"), ("Kohli vs spin", "Spin"),
    ])
    def test_bowling_aliases(self, cv, text, bt):
        assert cv.parse(text)["bowling"][0] == bt

    def test_phase_and_innings_parsing(self, cv):
        p = cv.parse("Kohli struggles against left-arm spin in the middle overs")
        assert p["phase"] == "Middle" and p["hypothesis"] == "negative"
        assert cv.parse("Rohit fails in the PP")["phase"] == "Powerplay"
        assert cv.parse("Russell at the death")["phase"] == "Death"
        assert cv.parse("Kohli is better when chasing")["innings"] == 2
        assert cv.parse("Kohli since 2020 vs spin")["seasons"] == (2020, 10_000)

    @pytest.mark.parametrize("text,players", [
        # "more", "little", "hope", "deep", "holder" and "green" are also the surnames of Ronit More, Josh
        # Little, Shai Hope, Akash Deep, Jason Holder and Cameron Green
        ("Kohli is more aggressive against spin", 1), ("Kohli scores more runs when chasing", 1),
        ("Dhoni has little to offer against spin", 1), ("Kohli has no hope against left-arm spin", 1),
        ("Dhoni bats deep and wins it at the death", 1), ("Kohli is the record holder at the Chinnaswamy", 1),
        ("Spinners are more effective at Chepauk", 0), ("Chepauk is a green top", 0),
        # a capital that the sentence start or a headline puts there says nothing about a person
        ("More runs are scored at the Wankhede than anywhere else", 0),
        ("KOHLI IS MORE AGGRESSIVE AGAINST SPIN", 1), ("Kohli Is More Aggressive Against Spin", 1),
    ])
    def test_everyday_words_are_not_players(self, cv, text, players):
        assert len(cv.parse(text)["players"]) == players

    @pytest.mark.parametrize("text,surname", [
        ("Cameron Green struggles against spin", "Green"), ("kohli dominates cameron green", "Green"),
        ("Kohli dominates Green", "Green"), ("josh little is expensive at the death", "Little"),
        ("Bumrah has the better of Hope", "Hope"), ("ronit more is expensive at the death", "More"),
        ("Akash Deep is expensive in the powerplay", "Deep"),
    ])
    def test_players_with_everyday_surnames_are_still_found(self, cv, text, surname):
        assert surname in [cv._name(i).split()[-1] for i in cv.parse(text)["players"]]

    def test_a_surname_read_as_a_word_is_explained(self, cv):
        r = cv.verify_claim("Green is expensive at the death")
        assert r["parsed_intent"]["claim_type"] == "unsupported"
        assert "Cameron Green" in r["explanation"]
        assert "Cameron Green" not in cv.verify_claim("Chahal is expensive at the death")["explanation"]

    def test_innings_words_name_the_side_batting(self, cv):
        inn = lambda text: cv.parse(text)["innings"]
        assert inn("Kohli is better chasing a target") == 2
        assert inn("Kohli is better when setting a target") == 1
        assert inn("Kohli is better when defending a target") == 1
        assert inn("Kohli is better batting first than chasing") == 1      # the one said first is the subject
        assert inn("Rohit Sharma is better when bowling first") == 2       # his side bats second

    def test_bowler_innings_split_is_about_his_bowling(self, cv):
        # A bowler bowls while the other side bats, so "defending" is the second innings of the match for
        # him. The figures are recounted here from the deliveries, not through the fact-checker's own table.
        d = cv.verify_claim("Bumrah is better when defending")
        assert d["parsed_intent"]["claim_type"] == "player_innings_split"
        assert d["parsed_intent"]["entities"]["innings"] == 2
        assert d["primary_metric"]["label"] == "Economy" and d["statistics"]["sample_unit"] == "balls"
        bowling = cv.bowl[cv.bowl.bowler_id == BUMRAH]
        first, second = bowling[bowling.innings == 1], bowling[bowling.innings == 2]
        strata = ["season", "phase"]
        matches = first.groupby(strata, observed=True).match_id.nunique()
        supported = second.join(matches[matches >= 2].rename("reference_matches"), on=strata, how="inner")
        assert d["statistics"]["total_n"] == len(second)
        assert d["statistics"]["sample_size"] == len(supported)
        assert d["primary_metric"]["actual"] == pytest.approx(6 * supported.brun.mean(), abs=0.006)
        named = cv.verify_claim("Bumrah is better in the second innings")
        assert named["headline"] == d["headline"]
        for text in ("Bumrah is better when chasing", "Bumrah is better bowling first"):
            assert cv.verify_claim(text)["parsed_intent"]["entities"]["innings"] == 1
        # a batter is still judged with the bat, and "defending" alone does not turn Kohli into a bowler
        k = cv.verify_claim("Kohli is better when defending")
        assert k["primary_metric"]["label"] == "Runs per Innings" and k["parsed_intent"]["entities"]["innings"] == 1

    def test_bowler_claims_filter_on_the_innings_he_bowls_in(self, cv):
        r = cv.verify_claim("Bumrah is the best death bowler when defending")
        b = cv.d[(cv.d.bowler_id == BUMRAH) & (cv.d.innings == 2) & (cv.d.phase == "Death")]
        assert r["statistics"]["sample_size"] == int(b.is_legal_ball.sum())
        assert "defending a total" in r["headline"]
        _check_schema(r)

    def test_verdict_directions(self, cv):
        # the same evidence must give opposite verdicts to opposite claims
        neg = cv.verify_claim("Kohli struggles against right-arm pace")
        pos = cv.verify_claim("Kohli dominates right-arm pace")
        assert neg["verdict"] != pos["verdict"] or neg["verdict"] in ("PARTIALLY TRUE", "UNPROVEN")
        assert {neg["verdict"], pos["verdict"]} != {"CONFIRMED"}
        era = cv.verify_claim("The Impact Player era since 2023 has inflated IPL scoring")
        assert era["verdict"] == "CONFIRMED"
        assert era["primary_metric"]["actual"] > era["primary_metric"]["baseline"]

    def test_noise_is_unproven_not_busted(self, cv):
        """BUSTED needs evidence against the claim; a gap inside the noise is UNPROVEN."""
        d = cv._decide
        # 4.5% the claimed way, p = 0.44: could easily be a real 10% gap or nothing
        assert d(600, 60, -0.045, 0.44, -1)[0] == "UNPROVEN"
        # a big gap the claimed way that is still noise does not earn PARTIALLY TRUE
        assert d(100, 60, 0.15, 0.40, 1)[0] == "UNPROVEN"
        # 0.5% the claimed way with a tight interval: a gap as big as the 5% floor is ruled out
        assert d(50_000, 60, 0.005, 0.60, 1)[0] == "BUSTED"
        # significant the wrong way
        assert d(600, 60, -0.12, 0.001, 1) == ("BUSTED", "High")
        assert d(600, 60, 0.12, 0.001, 1) == ("CONFIRMED", "High")
        assert d(20, 60, 0.12, 0.001, 1)[0] == "SMALL SAMPLE"

    def test_no_difference_needs_a_tight_interval(self, cv):
        """"No difference" is confirmed by ruling a gap out, not by failing to find one in a small sample."""
        d = cv._decide
        # a large but noisy gap neither confirms nor busts
        assert d(600, 60, 0.08, 0.50, 0)[0] == "UNPROVEN"
        # 1% observed, but the interval runs far past 5% either way: nothing is ruled out
        assert d(600, 60, 0.01, 0.70, 0)[0] == "UNPROVEN"
        # 0.5% observed and the interval stays inside +/- 5%
        assert d(50_000, 60, 0.005, 0.60, 0)[0] == "CONFIRMED"
        # a real gap that is smaller than the 5% floor
        assert d(600, 60, 0.03, 0.01, 0) == ("PARTIALLY TRUE", "Low")
        assert d(600, 60, 0.12, 0.001, 0) == ("BUSTED", "High")

    def test_best_needs_a_clear_lead(self, cv):
        """A rank is one draw from a noisy table; 'the best' is settled only by the gaps to rivals."""
        rv = cv._rank_verdict
        # top of the table and clear of every rival (z_gap is the smallest standardised lead)
        assert rv(1, 128, 500, 60, 3.0) == ("CONFIRMED", "High")
        assert rv(1, 128, 500, 60, 2.1) == ("CONFIRMED", "Medium")
        # top of the table, but the runner-up is within luck
        assert rv(1, 128, 500, 60, 0.5)[0] == "PARTIALLY TRUE"
        assert rv(1, 128, 500, 60)[0] == "PARTIALLY TRUE"
        # top tenth of a big field is elite company even at #6
        assert rv(6, 128, 500, 60, -4.0)[0] == "PARTIALLY TRUE"
        # mid-table is busted only when some rival is ahead by more than 127 comparisons could throw up
        assert 3.2 < cv._beaten_bar(128) < 3.5
        assert rv(40, 128, 500, 60, -4.0) == ("BUSTED", "High")
        assert rv(40, 128, 500, 60, -2.0)[0] == "UNPROVEN"
        assert rv(40, 128, 30, 60, -4.0)[0] == "SMALL SAMPLE"

    def test_not_the_best_is_the_opposite_claim(self, cv):
        """'X is not the best' is shown by a rival clearly ahead and refuted only by a clear #1."""
        rv = cv._rank_verdict
        assert rv(1, 128, 500, 60, 3.0, negated=True) == ("BUSTED", "High")
        assert rv(1, 128, 500, 60, 0.5, negated=True)[0] == "UNPROVEN"       # top, but the lead could be luck
        assert rv(2, 128, 500, 60, -4.0, negated=True) == ("CONFIRMED", "Medium")
        assert rv(40, 128, 500, 60, -4.0, negated=True) == ("CONFIRMED", "High")
        assert rv(40, 128, 500, 60, -2.0, negated=True)[0] == "UNPROVEN"     # no rival is clearly ahead
        assert rv(40, 128, 30, 60, -4.0, negated=True)[0] == "SMALL SAMPLE"

    def test_superlative_reads_the_end_of_the_table_it_names(self, cv):
        """Four players 10, 8, 5, 1 (higher is better), each measured to +/- 0.5."""
        m = pd.Series({"a": 10.0, "b": 8.0, "c": 5.0, "d": 1.0})
        se = pd.Series(0.5, index=m.index)

        def run(pid, rank, want, negated):
            return cv._superlative({"negated_superlative": negated}, want, rank, m, se, pid, True, 500, 60)[0]

        assert run("a", 1, 1, False) == "CONFIRMED"          # "a is the best"
        assert run("a", 1, -1, True) == "BUSTED"             # "a is not the best"
        assert run("d", 4, -1, False) == "CONFIRMED"         # "d is the worst": #1 counted from the bottom
        assert run("d", 4, 1, True) == "BUSTED"              # "d is not the worst"
        assert run("a", 1, 1, True) == "CONFIRMED"           # "a is not the worst": d is clearly further down
        assert run("b", 2, 1, False) != "CONFIRMED"          # "b is the best"
        big = pd.Series(np.arange(40, 0, -1.0), index=[f"p{i}" for i in range(40)])
        out = cv._superlative({"negated_superlative": True}, 1, 1, big, pd.Series(0.1, index=big.index), "p0",
                              True, 500, 60)
        assert out[:2] == ("CONFIRMED", "High") and "from the bottom" in out[2]      # "p0 is not the worst"

    def test_the_worst_is_never_let_off_more_lightly_than_bad(self, cv):
        """Mid-table with wide error bars: no single rival is clearly past the player, so the table alone
        says Unproven. The verdict on the plain claim ('is bad') then settles what it can."""
        m = pd.Series(np.arange(40, 0, -1.0), index=[f"p{i}" for i in range(40)])
        se = pd.Series(30.0, index=m.index)                  # so wide that no pair of players can be separated

        def run(want, negated, plain):
            return cv._superlative({"negated_superlative": negated}, want, 12, m, se, "p11", True, 500, 60, plain)[:2]

        assert run(-1, False, ("UNPROVEN", "Low")) == ("UNPROVEN", "Low")        # "is the worst"
        assert run(-1, False, ("BUSTED", "High")) == ("BUSTED", "High")          # "is bad" is busted, so "worst" is
        assert run(1, False, ("BUSTED", "Medium")) == ("BUSTED", "Medium")       # "is the best", but not even good
        assert run(1, False, ("CONFIRMED", "High")) == ("UNPROVEN", "Low")       # good does not make "the best"
        assert run(1, True, ("CONFIRMED", "Medium")) == ("CONFIRMED", "Medium")  # "is not the worst": clearly good
        assert run(-1, True, ("CONFIRMED", "High")) == ("CONFIRMED", "High")     # "is not the best": clearly bad
        assert run(-1, True, ("BUSTED", "High")) == ("UNPROVEN", "Low")          # good does not make "the best"
        # end to end: a top-ten economy cannot come back softer for "most expensive" than for "expensive"
        for text in ("Rashid Khan is expensive in the death overs", "Rashid Khan is the most expensive death bowler"):
            assert cv.verify_claim(text)["verdict"] == "BUSTED", text

    def test_negated_superlatives_end_to_end(self, cv):
        """The same table cannot support both 'X is the best' and 'X is not the best'."""
        for yes, no in [("Bumrah is the best death bowler", "Bumrah is not the best death bowler"),
                        ("Kohli is the best death batsman", "Kohli is not the best death batsman"),
                        ("Dhoni is the most clutch finisher", "Dhoni is not the most clutch finisher")]:
            a, b = cv.verify_claim(yes), cv.verify_claim(no)
            assert a["parsed_intent"]["hypothesis"] == "positive", yes
            assert b["parsed_intent"]["hypothesis"] == "negative", no
            assert b["verdict"] in ("CONFIRMED", "BUSTED", "UNPROVEN"), no
            assert not (a["verdict"] == "CONFIRMED" and b["verdict"] == "CONFIRMED"), no
            assert not (a["verdict"] == "BUSTED" and b["verdict"] == "BUSTED"), no

    def test_lead_z(self, cv):
        m = pd.Series({"a": 10.0, "b": 8.0, "c": 5.0})
        se = pd.Series({"a": 1.0, "b": 1.0, "c": 1.0})
        # leader: the closest rival is 2 runs back with a combined error of sqrt(2)
        assert cv._lead_z(m, se, "a", True) == pytest.approx(2 / np.sqrt(2))
        # second: the leader is ahead of it, so the smallest gap is negative
        assert cv._lead_z(m, se, "b", True) == pytest.approx(-2 / np.sqrt(2))
        # lower-is-better tables (economy) flip the sign
        assert cv._lead_z(m, se, "c", False) == pytest.approx(3 / np.sqrt(2))
        assert cv._lead_z(m, se, "zzz", True) is None

    def test_matches_are_the_independent_unit(self):
        """Balls in one match share a pitch and a day's form, so 1,200 balls from 40 matches are
        not 1,200 independent readings: the match-level error must be the wider one."""
        rng = np.random.default_rng(7)

        def balls(n_matches, per_match, lift, first_code):
            day = np.repeat(rng.normal(0, 1, n_matches), per_match)        # shared within a match
            return pd.DataFrame({"v": lift + day + rng.normal(0, 1, n_matches * per_match),
                                 "mcode": np.repeat(np.arange(first_code, first_code + n_matches), per_match)})

        A, B = balls(40, 30, 0.3, 0), balls(200, 30, 0.0, 1000)
        by_match = _Cmp(A, B, "v", None)
        by_ball = _Cmp(A.drop(columns="mcode"), B.drop(columns="mcode"), "v", None)
        assert (by_match.a, by_match.b) == (by_ball.a, by_ball.b)          # same estimate, different error
        assert by_match.units == 40 and by_ball.units == 1200
        assert by_match.se_a > 3 * by_ball.se_a
        assert abs(by_match.z) < abs(by_ball.z) and by_match.p > by_ball.p
        # every ball from one match: there is no match-to-match spread, so nothing can be concluded
        one = _Cmp(A[A.mcode == 0], B, "v", None)
        assert one.z == 0.0 and one.p == 1.0

    def test_error_bars_match_a_match_bootstrap(self, cv, monkeypatch):
        """The error bar from the formulas in _Cmp against one that owes them nothing: whole matches are
        re-drawn with replacement 1,000 times and the matched gap is recomputed from scratch each time."""
        seen = []
        init = _Cmp.__init__

        def spy(self, A, B, val, strata):
            init(self, A, B, val, strata)
            seen.append((self, A, B, val, strata))

        monkeypatch.setattr(_Cmp, "__init__", spy)
        rng = np.random.default_rng(11)
        for claim in ("Kohli struggles against left-arm spin", "Bumrah is the best death bowler"):
            seen.clear()
            cv.verify_claim(claim)
            c, A, B, val, strata = seen[0]
            assert strata and c.z, claim
            g, _ = pd.factorize(pd.concat([A.mcode, B.mcode]))
            s, _ = pd.factorize(pd.concat([A[strata], B[strata]]).astype(str).agg("|".join, axis=1))
            G, S = g.max() + 1, s.max() + 1
            v = np.concatenate([A[val].to_numpy(float), B[val].to_numpy(float)])
            in_a = np.arange(len(v)) < len(A)

            def table(rows, w):                                  # one row per match, one column per stratum
                return np.bincount((g * S + s)[rows], weights=w[rows], minlength=G * S).reshape(G, S)

            W = rng.multinomial(G, np.full(G, 1 / G), size=1000).astype(float)       # times each match is drawn
            NA, XA = W @ table(in_a, np.ones(len(v))), W @ table(in_a, v)
            NB, YB = W @ table(~in_a, np.ones(len(v))), W @ table(~in_a, v)
            used = np.where((NB >= 2) & (NA > 0), NA, 0.0)
            gap = (np.where(used > 0, XA, 0).sum(1) - (used * YB / np.maximum(NB, 1)).sum(1)) / used.sum(1)
            assert (c.a - c.b) / c.z == pytest.approx(gap.std(ddof=1), rel=0.15), claim

    def test_economy_is_runs_per_legal_ball(self, cv):
        """A wide costs a run but is not a ball. Economy for the bowler and for the league he is compared
        with must both be runs per legal ball, or a bowler who rarely bowls wides is marked down."""
        over = pd.DataFrame({
            "mcode": 0, "innings": 1, "bowler_id": ["x"] * 5 + ["y"] * 3,
            "is_legal_ball": [False, True, False, False, True, True, True, False],   # y ends the innings on a wide
            "brun": [1.0, 4.0, 5.0, 1.0, 0.0, 6.0, 0.0, 1.0],
            "bwk": [0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0],
            "rt": [1.0, 4.0, 5.0, 1.0, 2.0, 6.0, 0.0, 1.0]})
        folded = cv._per_legal_ball(over)
        assert folded.bowler_id.tolist() == ["x", "x", "y", "y"]
        assert folded.brun.tolist() == [5.0, 6.0, 6.0, 1.0]       # each legal ball carries the extras before it
        assert folded.bwk.tolist() == [0.0, 2.0, 0.0, 0.0]        # a stumping off a wide is still his wicket
        assert folded.rt.tolist() == [5.0, 8.0, 6.0, 1.0]
        # on the real data nothing is lost: at most a stray wide by someone who never bowled a legal ball
        assert cv.d.brun.sum() - cv.bowl.brun.sum() <= 2 and cv.d.bwk.sum() == cv.bowl.bwk.sum()
        assert len(cv.bowl) == cv.d.is_legal_ball.sum()

        r = cv.verify_claim("Rashid Khan is expensive in the death overs")
        pid = r["parsed_intent"]["entities"]["player_id"]
        death = cv.d[cv.d.phase == "Death"]
        mine, rest = death[death.bowler_id == pid], death[death.bowler_id != pid]
        econ = lambda x: 6 * x.brun.sum() / x.is_legal_ball.sum()
        assert r["primary_metric"]["actual"] == pytest.approx(econ(mine), abs=0.006)
        # Opposing batting position and exact over matter even within the death overs.
        strata = ["over_num", "order_bracket", "season"]
        folded = cv.bowl[cv.bowl.phase == "Death"]
        own, peers = folded[folded.bowler_id == pid], folded[folded.bowler_id != pid]
        ref = peers.groupby(strata, observed=True).agg(rpb=("brun", "mean"), matches=("match_id", "nunique"))
        supported = own.join(ref[ref.matches >= 2], on=strata, how="inner")
        assert r["primary_metric"]["baseline"] == pytest.approx(6 * supported.rpb.mean(), abs=0.006)
        assert r["statistics"]["sample_size"] == len(supported)

    def test_every_dismissal_rides_on_a_ball_the_batter_faced(self, cv):
        """A batting average divides by every way of getting out, and about one dismissal in 24 is not on a
        ball the batter faced (run out at the other end, stumped off a wide). Each is carried back to his
        last ball faced, so rates per ball faced stay honest. Against one bowler or one kind of bowling
        only the wickets credited to the bowler count: a run-out says nothing about the bowling."""
        def ball(bat, bowl, phase, faced, out=None, kind=None, credit=False):
            return dict(mcode=0, innings=1, batter_id=bat, bowler_id=bowl, phase=phase, is_batter_ball=faced,
                        player_out_id=out, wicket_kind=kind, is_bowler_wicket=credit)
        toy = pd.DataFrame([
            ball("a", "x", "P", True),
            ball("b", "y", "P", True),
            ball("b", "x", "M", True, "a", "run out"),                  # a, at the other end: to his last ball faced
            ball("b", "y", "M", False, "b", "stumped", True),           # off a wide
            ball("c", "x", "D", True, "c", "bowled", True),
            ball("d", "x", "D", False, "d", "run out"),                 # never faced a ball: nowhere to put it
            ball("e", "y", "D", True, "e", "retired hurt"),             # not a dismissal
        ])
        out, bout = cv._dismissals_on_faced_balls(toy)
        assert out.tolist() == [1, 0, 1, 0, 1, 0, 0]
        assert bout.tolist() == [0, 1, 0, 0, 1, 0, 0]                  # b's stumping: his last ball faced from y

        d = cv.d
        gone = d.player_out_id.notna() & ~d.wicket_kind.isin(["retired hurt", "retired not out"])
        assert d.loc[~d.is_batter_ball, "out"].sum() == 0 and d.out.max() == 1
        assert 0 <= gone.sum() - d.out.sum() <= 60                     # only those out before facing a ball
        assert 0 <= d.is_bowler_wicket.sum() - d.bout.sum() <= 10
        here = cv.bat[(cv.bat.batter_id == KOHLI) & (cv.bat.venue_canonical == CHINNASWAMY)]
        raw = int((gone & (d.player_out_id == KOHLI) & (d.venue_canonical == CHINNASWAMY)).sum())
        assert here.out.sum() == raw >= 84
        assert here.out.sum() > (here.wicket_kind.notna() & (here.player_out_id == KOHLI)).sum()   # some were folded in
        r = cv.verify_claim("Kohli loves batting at the Chinnaswamy")
        avg = next(m for m in r["secondary_metrics"] if m["label"] == "Average")
        assert avg["actual"] == pytest.approx(here.rpb.sum() / raw, abs=0.06)
        # a claim about a kind of bowling counts the bowler's wickets only, and says so
        spin = cv.verify_claim("Kohli struggles against left-arm spin")
        assert "run-outs not counted" in spin["explanation"]

    def test_ground_style_gap_is_like_for_like(self, cv):
        """Spin is bowled mostly in the middle overs and pace at the death, so "spin is cheaper here" has to
        be read inside the same phase of the innings. In this toy every middle-overs ball costs 1 and every
        death ball costs 2, whoever bowls it and wherever: spin looks 0.8 a ball cheaper than pace at the
        ground only because it bowls the middle overs there. Like for like there is no gap at all."""
        def balls(mid, death, first_match, extra=0.0):
            n = mid + death
            return pd.DataFrame({"season": 2024, "phase": ["Middle"] * mid + ["Death"] * death,
                                 "mcode": first_match + np.arange(n) % 4,
                                 "brun": np.r_[np.full(mid, 1.0), np.full(death, 2.0)] + extra})
        g = {"fh": balls(90, 10, 0), "oh": balls(10, 90, 0), "fr": balls(50, 50, 4), "or": balls(50, 50, 4)}
        assert g["fh"].brun.mean() - g["oh"].brun.mean() == pytest.approx(-0.8)
        shift, se, like, n = cv._style_shift(g, "brun")
        assert shift == pytest.approx(0.0, abs=1e-12) and se == pytest.approx(0.0, abs=1e-12) and n == 100
        assert like["fh"] == pytest.approx(like["oh"]) == pytest.approx(1.5)
        # a real edge of 0.3 a ball for the favoured style here comes through whole
        g["fh"] = balls(90, 10, 0, extra=0.3)
        assert cv._style_shift(g, "brun")[0] == pytest.approx(0.3)
        # on the real balls the as-bowled gap overstates Chepauk's help to spin; the verdict uses like for like
        r = cv.verify_claim("Chepauk is a spinners' paradise")
        sec = {m["label"]: m for m in r["secondary_metrics"]}
        raw_gap = sec["Spin economy as bowled"]["actual"] - 6 * cv.bowl[
            (cv.bowl.venue_canonical == r["parsed_intent"]["entities"]["ground"])
            & (cv.bowl.bowling_category == "Pace")].brun.mean()
        gap = sec["Spin economy edge vs other styles, like for like"]
        assert raw_gap < gap["actual"] < 0
        # the headline number is what the test is on, the ground's shift of that gap, and the range shown
        # is the shift's own: it leaves out zero exactly when the shift is called significant
        moved, st = r["primary_metric"], r["statistics"]
        assert moved["baseline"] == 0
        assert moved["actual"] == pytest.approx(gap["actual"] - gap["baseline"], abs=0.011)
        assert st["ci_low"] < moved["actual"] < st["ci_high"]
        assert (st["ci_low"] > 0 or st["ci_high"] < 0) == (st["p_value"] < 0.05)

    def test_ground_style_error_bar_matches_a_match_bootstrap(self, cv):
        """The like-for-like shift's error bar against 1,000 re-draws of whole matches, at the ground and
        away from it, with the cells and their weights worked out afresh on every draw."""
        rng = np.random.default_rng(5)
        sc = cv.bowl[cv.bowl.bowling_category.isin(["Pace", "Spin"])]
        phase_no = {ph: i for i, ph in enumerate(sc.phase.astype(str).unique())}
        key = lambda x: x.season.to_numpy(int) * 10 + x.phase.astype(str).map(phase_no).to_numpy(int)
        for ground in (WANKHEDE, CHINNASWAMY):
            here, rest = sc[sc.venue_canonical == ground], sc[sc.venue_canonical != ground]
            rest = rest[rest.season.isin(here.season.unique())]
            groups = {"fh": here[here.bowling_category == "Spin"], "oh": here[here.bowling_category != "Spin"],
                      "fr": rest[rest.bowling_category == "Spin"], "or": rest[rest.bowling_category != "Spin"]}
            cells = np.unique(np.concatenate([key(x) for x in groups.values()]))
            C, n, v = len(cells), {}, {}
            for side, frame in (("h", here), ("r", rest)):
                m = np.unique(frame.mcode)
                W = rng.multinomial(len(m), np.full(len(m), 1 / len(m)), size=1000).astype(float)
                for k in ("f" + side, "o" + side):                   # one row per match, one column per cell
                    x = groups[k]
                    at = np.searchsorted(m, x.mcode) * C + np.searchsorted(cells, key(x))
                    n[k] = W @ np.bincount(at, minlength=len(m) * C).reshape(len(m), C)
                    v[k] = W @ np.bincount(at, weights=x.brun.to_numpy(float), minlength=len(m) * C).reshape(len(m), C)
            ok = np.all([n[k] > 0 for k in n], axis=0)
            mean = {k: np.where(ok, v[k] / np.maximum(n[k], 1), 0.0) for k in n}
            w = np.where(ok, 1 / (1 / np.maximum(n["fh"], 1e-9) + 1 / np.maximum(n["oh"], 1e-9)), 0.0)
            w = w / w.sum(1, keepdims=True)
            shift = (w * ((mean["fh"] - mean["oh"]) - (mean["fr"] - mean["or"]))).sum(1)
            assert cv._style_shift(groups, "brun")[1] == pytest.approx(shift.std(ddof=1), rel=0.15), ground

    def test_innings_split_needs_runs_and_average_to_agree(self, cv):
        """A chase that is won stops the innings, so a batter who sees chases home scores fewer runs an
        innings there without being any worse at it; his average (runs per dismissal) shows that. None of
        the 200 busiest batters has the two far enough apart to matter, so Kohli's own balls are re-scored
        here: two runs a ball batting first, half a run a ball chasing."""
        import copy
        mine = cv.bat[cv.bat.batter_id == KOHLI].copy()
        first = mine.innings == 1
        last_ball = mine.groupby(["match_id", "innings"]).cumcount(ascending=False) == 0
        mine["rpb"] = np.where(first, 2.0, 0.5)
        doctored = copy.copy(cv)

        def verdicts(out):
            doctored.bat = pd.concat([cv.bat[cv.bat.batter_id != KOHLI], mine.assign(out=out.astype(int))])
            return [doctored.verify_claim(s) for s in ("Kohli is better batting first", "Kohli is better when chasing")]

        # out at the end of every innings: the average tells the same story as runs an innings
        agree = verdicts(last_ball)
        assert all(r["parsed_intent"]["claim_type"] == "player_innings_split" for r in agree)
        assert [r["verdict"] for r in agree] == ["CONFIRMED", "BUSTED"]
        assert "scores" in agree[0]["headline"] and "point opposite ways" not in agree[0]["explanation"]
        # out only once in all his chases: his chasing average is now far the higher, so neither is called
        one_chase = mine.match_id[~first].iloc[0]
        for r in verdicts(last_ball & (first | (mine.match_id == one_chase))):
            assert (r["verdict"], r["confidence"]) == ("UNPROVEN", "Low")
            assert "point opposite ways" in r["explanation"]
        # an average that leans the other way by a hair (under the 5% that counts as a gap at all) is
        # "about level", not a disagreement. Out in just enough chases to put his chasing average a shade
        # above his average batting first, the verdict from runs an innings stands
        per_innings = mine.groupby(["match_id", "innings"]).rpb.sum()
        avg_first, chases = per_innings.xs(1, level="innings").mean(), per_innings.xs(2, level="innings")
        n_out = int(chases.sum() // avg_first)
        assert 1.0 < chases.sum() / n_out / avg_first < 1.05
        level = verdicts(last_ball & (first | mine.match_id.isin(chases.index[:n_out])))
        assert [r["verdict"] for r in level] == ["CONFIRMED", "BUSTED"]
        assert "point opposite ways" not in level[0]["explanation"]

    def test_clutch_is_judged_per_match(self, cv, im):
        """A career total grows with matches played, so "is he clutch" is asked of his figure per match
        against the average qualified player's, and "the top tenth" is where it would start if every
        player's luck were taken out of the table."""
        # three players at +0.1, 0 and -0.1 a match over 100 matches each; one more with a single match
        f = pd.DataFrame({"sum": [10.0, 0.0, -10.0, 5.0], "size": [100, 100, 100, 1]})
        avg, tau = cv._field_spread(f.assign(std=[0.5, 0.5, 0.5, np.nan]))
        assert avg == pytest.approx(0.0)
        assert tau == pytest.approx(np.sqrt(0.01 - 0.5 ** 2 / 100))       # spread of rates less the luck in each
        assert cv._field_spread(f.assign(std=[2.0, 2.0, 2.0, np.nan]))[1] == 0.0    # luck alone explains the table

        r = cv.verify_claim("Dhoni is clutch")
        mp = im.t["impact_match_performances"]
        mine = mp[(mp.player_id == DHONI) & (mp.role == "batting")].clutch_wpa
        n = len(mine)
        per100 = next(m for m in r["secondary_metrics"] if m["label"] == "Clutch WPA per 100 matches")
        assert r["statistics"]["sample_size"] == n
        assert per100["actual"] == pytest.approx(100 * mine.mean(), abs=0.006)
        # the baseline beside his career total is what the average qualified batter adds over as many matches
        assert r["primary_metric"]["baseline"] == pytest.approx(n * per100["baseline"] / 100, abs=0.02)
        z = (mine.mean() - per100["baseline"] / 100) / (mine.std(ddof=1) / np.sqrt(n))
        assert r["statistics"]["z_score"] == pytest.approx(z, abs=0.03)
        # 13th of 208 on career total, but that is 263 matches' worth: not shown to be clutch, and no choker
        assert cv.verify_claim("Kohli is clutch")["verdict"] in ("UNPROVEN", "PARTIALLY TRUE")
        assert cv.verify_claim("Kohli chokes under pressure")["verdict"] == "BUSTED"

    def test_a_count_of_wins_is_counted_in_whole_matches(self, cv):
        """Toss and chasing claims rest on a count of wins in as few as 15 matches. Read straight off the
        bell curve, 10 toss wins in 15 look like p = 0.20, enough for "partially true"; counted exactly it
        is 0.30. With half a match taken off the gap the curve agrees with the exact count, and a ground
        where the toss does nothing is told it helps less than one time in ten."""
        from scipy import stats

        from models.claim_verifier import MIN_MATCHES, _count_interval, _count_z, _z_to_p
        assert _z_to_p(_count_z(10, 15, 0.5)) == pytest.approx(0.30, abs=0.005)
        assert _count_z(7.5, 15, 0.5) == 0.0 and _count_z(5, 15, 0.5) == -_count_z(10, 15, 0.5)
        for n in (15, 20, 30, 60, 130):
            said = {"CONFIRMED": 0.0, "PARTIALLY TRUE": 0.0, "UNPROVEN": 0.0, "BUSTED": 0.0}
            for k in range(n + 1):
                pv = _z_to_p(_count_z(k, n, 0.5))
                assert pv == pytest.approx(stats.binomtest(k, n, 0.5).pvalue, abs=0.02), (k, n)
                verdict, _ = cv._decide(n, MIN_MATCHES, (k / n - 0.5) / 0.5, pv, 1, floor=0.10)
                said[verdict] += stats.binom.pmf(k, n, 0.5)
                # the range shown beside the count is drawn the same way: it stays inside 0-100% and
                # leaves 50% out exactly when the test says p < 0.05
                lo, hi = _count_interval(k, n)
                assert 0.0 <= lo <= k / n <= hi <= 1.0
                assert (lo > 0.5 or hi < 0.5) == (pv < 0.05), (k, n)
            assert said["CONFIRMED"] <= 0.025 and said["CONFIRMED"] + said["PARTIALLY TRUE"] <= 0.10, (n, said)
        assert _count_interval(10, 15) == pytest.approx((0.387, 0.870), abs=0.002)
        assert _count_interval(0, 15)[0] == 0.0 and _count_interval(15, 15)[1] == 1.0

    def test_a_measured_baseline_brings_its_own_error(self, cv):
        """A coin is 50% by definition. "What chasing sides win at other grounds in the same seasons" is
        measured from 50-70 matches a season, so it has an error of its own, and the chasing test counts
        it: the gap is the same, the yardstick a little longer."""
        from models.claim_verifier import _count_interval, _count_z
        assert _count_z(40, 60, 0.5, 0.0) == _count_z(40, 60, 0.5)
        assert _count_z(40, 60, 0.5, 0.001) == pytest.approx(9.5 / np.sqrt(60 * 0.25 + 60 * 60 * 0.001))
        claim = "Wankhede is a chasing ground"
        r = cv.verify_claim(claim)
        assert r["parsed_intent"]["claim_type"] == "ground_chasing_bias"
        m = cv._ground_matches(cv.parse(claim))
        here, rest = m[m.venue_canonical == WANKHEDE], m[m.venue_canonical != WANKHEDE]
        n, k, base, var = len(here), float(here.chase_won.sum()), 0.0, 0.0
        for season, mine in here.groupby("season"):
            other = rest[rest.season == season].chase_won
            base += len(mine) / n * other.mean()
            var += (len(mine) / n) ** 2 * other.mean() * (1 - other.mean()) / len(other)
        st = r["statistics"]
        assert st["sample_size"] == n and r["primary_metric"]["baseline"] == pytest.approx(100 * base, abs=0.06)
        assert st["z_score"] == pytest.approx(_count_z(k, n, base, var), abs=0.006)
        assert 0 < abs(_count_z(k, n, base, var)) < abs(_count_z(k, n, base))
        lo, hi = _count_interval(k, n)
        assert (st["ci_low"], st["ci_high"]) == pytest.approx((100 * lo, 100 * hi), abs=0.06)

    def test_ruling_out_uses_the_curve_the_p_value_came_from(self, cv):
        """"Busted" needs the 95% range of the gap to stop short of the smallest gap worth calling. The
        range is rebuilt from the p-value, and a p-value from 8 matches came off Student's t, whose range
        is a fifth wider than the bell curve's. Here the gap is 2% give or take 1.35%: over 8 matches it
        could be as much as 5.2%, so a 5% gap is not ruled out; off the bell curve it would stop at 4.9%."""
        from models.claim_verifier import _t_to_p
        effect, se = 0.02, 0.0135
        pv = _t_to_p(effect / se, 8)
        assert cv._rules_out(effect, pv, 0.05) and not cv._rules_out(effect, pv, 0.05, 8)
        pv = _t_to_p(effect / se, 400)                       # with plenty of matches the curves agree
        assert cv._rules_out(effect, pv, 0.05) and cv._rules_out(effect, pv, 0.05, 400)

    def test_stratified_baseline(self):
        """The baseline is re-weighted to group A's mix: A is 3/4 powerplay, so the pool counts 3/4 too."""
        A = pd.DataFrame({"v": [1.0, 2.0, 3.0, 4.0], "phase": ["P", "P", "P", "D"]})
        B = pd.DataFrame({"v": [1.0, 3.0, 10.0, 20.0, 100.0, 100.0], "phase": ["P", "P", "D", "D", "M", "M"]})
        assert _Cmp(A, B, "v", ["phase"]).b == pytest.approx(0.75 * 2 + 0.25 * 15)
        assert _Cmp(A, B, "v", None).b == pytest.approx(B.v.mean())
        # A stratum with a single reference row is dropped from both sides.
        c = _Cmp(A, B.drop(index=3), "v", ["phase"])
        assert (c.a, c.b, c.covered_n, c.total_n) == (2.0, 2.0, 3, 4)

    def test_stratified_reference_needs_two_matches(self):
        a = pd.DataFrame({"v": [1, 2, 8, 9], "phase": ["P", "P", "D", "D"], "mcode": [0, 1, 0, 1]})
        b = pd.DataFrame({"v": [2, 3, 10, 10], "phase": ["P", "P", "D", "D"], "mcode": [2, 3, 2, 2]})
        c = _Cmp(a, b, "v", ["phase"])
        assert (c.a, c.b, c.covered_n, c.total_n) == (1.5, 2.5, 2, 4)
        empty = _Cmp(a[a.phase == "D"], b, "v", ["phase"])
        assert empty.covered_n == 0 and empty.total_n == 2
        assert np.isnan(empty.a) and np.isnan(empty.b)

    def test_matched_gap_ignores_spread_between_strata(self):
        """A row is judged against the baseline for its own stratum. Here every powerplay ball is 0 and
        every death ball is 2 in both groups, so the matched gap is exactly zero with no uncertainty;
        the spread between phases belongs to A's own average, not to the comparison."""
        A = pd.DataFrame({"v": [0.0] * 50 + [2.0] * 50, "phase": ["P"] * 50 + ["D"] * 50, "mcode": np.arange(100)})
        B = A.assign(mcode=np.arange(100, 200))
        c = _Cmp(A, B, "v", ["phase"])
        assert c.a == pytest.approx(c.b) and c.z == 0.0 and c.p == 1.0
        assert c.se_a == pytest.approx(0.1005, abs=1e-3)                   # A's own average is still uncertain
        # a real shift inside each stratum is measured against the within-stratum noise alone
        rng = np.random.default_rng(3)
        A2 = A.assign(v=A.v + 0.2 + rng.normal(0, 0.1, 100))
        B2 = B.assign(v=B.v + rng.normal(0, 0.1, 100))
        matched, raw = _Cmp(A2, B2, "v", ["phase"]), _Cmp(A2, B2, "v", None)
        assert matched.a - matched.b == pytest.approx(0.2, abs=0.05)
        assert abs(matched.z) > 5 > abs(raw.z)

    @pytest.mark.parametrize("text,hypothesis", [
        ("Dhoni is not clutch", "negative"),
        ("Kohli is not good against left-arm spin", "negative"),
        ("Kohli isn't that good against spin", "negative"),
        ("Dhoni is no longer a great finisher", "negative"),
        ("Rohit is not weak against pace", "positive"),
        ("AB de Villiers chokes under pressure", "negative"),
        ("Kohli keeps choking in chases", "negative"),
        ("Chepauk is not a high-scoring ground", "negative"),
        ("Rashid Khan is expensive in the death overs", "negative"),
        ("Bumrah is never expensive at the death", "positive"),
        ("Kohli is less effective against spin", "negative"),
        ("Kohli is surprisingly weak against left-arm spin", "negative"),
        ("Russell is ruthless at the death", "positive"),
        ("The Impact Player rule has lowered scoring since 2023", "negative"),
        ("Kohli is not the best death batsman", "negative"),
        ("Russell is far from the best death batter", "negative"),
        ("Dhoni is not the most clutch finisher", "negative"),
        ("Bumrah is not the most economical death bowler", "negative"),
        ("Rashid Khan is the worst death bowler", "negative"),
        ("Rashid Khan is not the worst death bowler", "positive"),
        ("Rashid Khan is the most expensive death bowler", "negative"),
        ("Rashid Khan is not the most expensive death bowler", "positive"),
        ("Hardik Pandya is the least economical death bowler", "negative"),
        ("Rohit Sharma is the biggest choker", "negative"),
        ("Rohit Sharma is not the biggest choker", "positive"),
        ("Kohli is at least as good against spin", "positive"),
        ("Kohli is just as good against spin as pace", "null"),
        ("Kohli is no different against leg-spin", "null"),
        ("The toss makes no difference at the Wankhede", "null"),
    ])
    def test_claim_direction_parsing(self, cv, text, hypothesis):
        assert cv.parse(text)["hypothesis"] == hypothesis

    def test_clutch_reads_the_claimed_direction(self, cv):
        """'Clutch' and 'chokes' about the same player are opposite claims and cannot both be right."""
        up = cv.verify_claim("AB de Villiers is clutch")
        down = cv.verify_claim("AB de Villiers chokes under pressure")
        assert up["verdict"] == "CONFIRMED" and down["verdict"] == "BUSTED"
        # the p-value is a test of the player's own match-to-match spread, not a rank percentile
        assert up["statistics"]["p_value"] < 0.05
        # a batter close to the average qualified batter is neither shown clutch nor shown to choke
        for text in ("Gautam Gambhir is clutch", "Gautam Gambhir chokes under pressure"):
            r = cv.verify_claim(text)
            assert r["verdict"] == "UNPROVEN" and r["statistics"]["p_value"] > 0.5, text
        # Dhoni sits above the average but not clearly: not shown clutch, and above the bottom tenth
        dhoni_up, dhoni_down = cv.verify_claim("Dhoni is clutch"), cv.verify_claim("Dhoni chokes under pressure")
        assert dhoni_up["verdict"] == "UNPROVEN" and dhoni_up["statistics"]["p_value"] > 0.05
        assert dhoni_down["verdict"] in ("UNPROVEN", "BUSTED")

    def test_ground_scoring(self, cv):
        """A claim about how fast runs come at a ground is not answered with who wins the chase."""
        for text in ("Eden Gardens is a batting paradise", "Chepauk is a low-scoring ground",
                     "Wankhede is a bowlers' graveyard", "Kotla is a bowler-friendly ground"):
            assert cv.classify(cv.parse(text)) == "ground_scoring", text
        assert cv.classify(cv.parse("Chasing is easy at Eden Gardens")) == "ground_chasing_bias"
        assert cv.classify(cv.parse("Everybody enjoys Eden Gardens")) is None
        hi = cv.verify_claim("The Chinnaswamy is a high-scoring ground")
        lo = cv.verify_claim("The Chinnaswamy is a low-scoring ground")
        bowl = cv.verify_claim("The Chinnaswamy is a bowlers' paradise")
        assert hi["statistics"]["sample_unit"] == "matches"
        assert hi["primary_metric"]["actual"] > hi["primary_metric"]["baseline"]
        assert hi["verdict"] in ("CONFIRMED", "PARTIALLY TRUE")
        assert lo["verdict"] == bowl["verdict"] == "BUSTED"

    def test_small_sample(self, cv):
        r = cv.verify_claim("Gayle struggles against Rashid Khan in the powerplay at Sharjah")
        assert r["verdict"] in VERDICTS
        tiny = cv.verify_claim("Rinku Singh struggles against left arm wrist spin at Dharamsala")
        assert tiny["verdict"] == "SMALL SAMPLE"

    def test_unsupported(self, cv):
        r = cv.verify_claim("Cricket is a beautiful game")
        assert r["parsed_intent"]["claim_type"] == "unsupported"
        with pytest.raises(ValueError):
            cv.verify_claim("   ")

    def test_featured_claims(self, cv):
        f = cv.get_featured_claims()
        assert len(f) == len(cv.FEATURED) == 12
        assert [r["claim"] for r in f] == cv.FEATURED
        for r in f:
            _check_schema(r)
        assert {"CONFIRMED", "PARTIALLY TRUE", "UNPROVEN"} <= {r["verdict"] for r in f}
        assert cv.get_featured_claims() is f  # cached

    def test_featured_v2_artifact_matches_live_verifier(self, cv, monkeypatch):
        from api.db import clean
        from models import jev_router

        monkeypatch.setattr(jev_router, "jev_enabled", lambda: False)
        payload = json.loads((DEFAULT_MODEL_DIR / "featured_claims.json").read_text(encoding="utf-8"))
        assert payload["schema_version"] == FEATURED_SCHEMA_VERSION == 2
        assert payload["claims"] == clean([cv.verify_claim(claim) for claim in cv.FEATURED])
