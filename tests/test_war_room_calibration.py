"""Calibrate War Room chase forecasts against regulation IPL deliveries."""

import numpy as np
import pandas as pd
import pytest

from models.ball_simulator import BallSimulatorModel, _sample_innings
from models.common import clean_match_ids, load_deliveries, overs_to_balls
from models.player_aware_wp import PlayerAwareWinProbModel
from models.win_probability import WinProbabilityModel


WANKHEDE = "Wankhede Stadium, Mumbai"
CHASE_CHECKPOINTS = (60, 36, 24, 18, 12, 6)
REQUIRED_RATE_BANDS = (0, 6, 9, 12, 15, 18, np.inf)
WICKETS_DOWN_BANDS = (-1, 1, 4, 7, 9)
SIMULATIONS_PER_STATE = 16


@pytest.fixture(scope="module")
def models():
    return WinProbabilityModel.load(), PlayerAwareWinProbModel.load(), BallSimulatorModel.load()


def _calibration_grid(context, simulator, *, use_pressure=True):
    archive = load_deliveries()
    states = archive.loc[
        (archive.innings == 2) & archive.match_id.isin(clean_match_ids())
        & archive.balls_remaining_before.isin(CHASE_CHECKPOINTS)
        & archive.batting_team_won.notna() & (archive.runs_required_before > 0)
        & (archive.team_wickets_before < 10)
    ].drop_duplicates(["match_id", "balls_remaining_before"])
    states = states.merge(
        context.match_context[["match_id", "era_par_score", "venue_par_score", "venue_chase_win_rate"]],
        on="match_id",
        validate="many_to_one",
    )
    states["baseline"] = context.batting_win_prob(
        2, states.balls_remaining_before, states.team_runs_before, states.team_wickets_before,
        states.era_par_score, states.venue_par_score, states.venue_chase_win_rate, states.target_runs,
    )
    # Compare the context-only model with league-average batting and bowling.
    # Each archived state in the bucket contributes equally to both forecasts.
    plan = [0] * 20
    tables = simulator._simulation_tables(
        [None] * 11, [None], [simulator._bowling_type(None)], plan, None, 2, "all_time",
    )
    pressure = simulator._scenario_chase_pressure(tables) if use_pressure else None
    runs_per_over = 6 * states.runs_required_before / states.balls_remaining_before
    states["rate_band"] = pd.cut(runs_per_over, REQUIRED_RATE_BANDS)
    states["wicket_band"] = pd.cut(states.team_wickets_before, WICKETS_DOWN_BANDS)
    results = []
    for (balls, rate, wickets), bucket in states.groupby(
        ["balls_remaining_before", "rate_band", "wicket_band"], observed=True,
    ):
        if len(bucket) < 40:
            continue
        repeated = bucket.loc[bucket.index.repeat(SIMULATIONS_PER_STATE)]
        target = repeated.target_runs.to_numpy().astype(int)
        forecast = _sample_innings(
            tables, 11, 1, plan, len(repeated), 581 + int(balls), target=target - 1,
            start_wickets=repeated.team_wickets_before.to_numpy(),
            live_start=(120 - balls, repeated.team_runs_before.to_numpy()), chase_pressure=pressure,
        )
        results.append((balls, str(rate), str(wickets), len(bucket), float(bucket.batting_team_won.mean()),
                        bucket.baseline.mean(), float(np.mean(forecast.runs >= target))))
    return pd.DataFrame(results, columns=["balls", "rate", "wickets", "n", "archive", "baseline", "simulator"])


def test_calibration_grid(models):
    context, _, simulator = models
    grid = _calibration_grid(context, simulator)
    assert len(grid) >= 40
    for name in ("baseline", "simulator"):
        error = (grid[name] - grid.archive).abs()
        worst = grid.loc[error.idxmax()].to_dict()
        assert error.max() <= 0.10, (name, float(error.max()), worst)
        assert error.mean() <= 0.06, (name, float(error.mean()))


# Default RCB 2016 and SRH 2024 War Room selections after three wickets.
RCB_ORDER = ("b17e2f24", "4329fbb5", "bd17b45f", "ffe699c0", "0a3d54b9", "85aae393", "57ee1fde", "957532de")
SRH_ATTACK = ("ded9240e", "2e81a32d", "ce794613", "1e66c162", "f9e6e7ef", "aad0c365")
MI_ORDER = ("740742ef", "271f83cd", "dbe50b21", "c740ea83")
CSK_ATTACK = ("efc04be7", "2ed569a0", "fcc21ace", "765a4731", "59559bc2")


def _agreement_inputs():
    from api.main import app
    from fastapi.testclient import TestClient

    # Reconstruct the replay takeover. Reuse the fixed checkpoint from the
    # pre-change replay after two seeded overs, so the fixture cannot drift.
    response = TestClient(app).get("/api/matches/1529281/war-room-state?innings=2&over=12")
    response.raise_for_status()
    replay = response.json()
    order = [replay["striker_id"], replay["non_striker_id"], *replay["available_batter_ids"]]
    quota = {row["player_id"]: row["overs_left"] for row in replay["bowlers"]}
    last = replay["previous_over_bowler_id"]
    yield ("replay takeover", 11, 67, 2, 156, replay["venue_canonical"], order, quota, "impact_sub", last, None)
    order = ("872b03f7", "3241e3fd", "1c84109e", "ebcfef83", "e5437608", "8cf9814c", "80b2fb19", "c33d8116")
    quota = {"e4cdf230": 2, "7c3b3b78": 0, "eaa76d3c": 2, "9d430b40": 2, "5b7ab5a9": 2, "5d2eea49": 3}
    yield ("replay after two overs", 13, 83, 3, 156, replay["venue_canonical"], order, quota, "impact_sub", "7c3b3b78", None)

    for over, runs, wickets, target in (
        (16, 170, 3, 221), (17, 178, 3, 221), (10, 83, 2, 175), (14, 115, 4, 177),
        (16, 129, 5, 172), (17, 155, 6, 176), (18, 159, 5, 185), (18.3, 173, 6, 187),
        (19, 177, 7, 188), (19, 198, 5, 203), (19.3, 181, 8, 190),
    ):
        bowlers = SRH_ATTACK if (over, runs) in ((16, 170), (17, 178)) else CSK_ATTACK
        batters = RCB_ORDER if bowlers is SRH_ATTACK else MI_ORDER
        quotas = {pid: max(1, (27 - int(over) - i) // 5) for i, pid in enumerate(bowlers)}
        next_bowler = None if bowlers is SRH_ATTACK or int(over) == 10 else bowlers[0]
        yield (f"{target - runs} off {120 - overs_to_balls(over)}", over, runs, wickets, target, WANKHEDE,
               batters, quotas, "all_time", None, next_bowler)


def test_player_aware_and_play_out_agree(models):
    _, live, simulator = models
    gaps = {}
    for name, over, runs, wickets, target, venue, order, quotas, era, last, next_bowler in _agreement_inputs():
        state = dict(innings=2, over=over, runs=runs, wickets=wickets, target=target, venue_canonical=venue,
                     striker_id=order[0], non_striker_id=order[1], next_bowler_id=next_bowler)
        remaining = order[2:11 - wickets]
        player_aware = live.predict_state_player_aware(
            **state, remaining_batter_ids=remaining, bowler_overs_left=quotas,
        )["player_aware_win_prob"]
        monte_carlo = simulator.simulate_innings(
            **state, era=era, next_batter_ids=remaining,
            bowler_quotas=[{"player_id": pid, "overs_left": left} for pid, left in quotas.items()],
            last_bowler_id=last, n_sims=2000, seed=42, allow_shared_players=True,
        )["chase_win_prob"]
        gaps[name] = (abs(player_aware - monte_carlo), player_aware, monte_carlo)
    assert len(gaps) >= 12
    assert max(gap[0] for gap in gaps.values()) <= 0.10, gaps


def test_chase_odds_boundaries_and_monotonicity(models):
    context, live, _ = models
    for predict in (
        lambda over, runs, wickets, target: context.predict_state(2, over, runs, wickets, WANKHEDE, target)["batting_win_prob"],
        lambda over, runs, wickets, target: live.predict_state_player_aware(
            2, over, runs, wickets, WANKHEDE, target, *RCB_ORDER[:2],
            remaining_batter_ids=list(RCB_ORDER[2:]), bowler_overs_left=dict.fromkeys(SRH_ATTACK, 1),
        )["player_aware_win_prob"],
    ):
        for over in (9.5, 14, 16, 17, 18.4, 19.5):
            assert np.all(np.diff([predict(over, 152, 4, target) for target in range(153, 230, 4)]) <= 0)
            assert np.all(np.diff([predict(over, 152, wickets, 190) for wickets in range(11)]) <= 0)
        assert predict(18, 190, 7, 190) == 1
        assert predict(18, 170, 10, 190) == 0
        assert predict(20, 170, 7, 190) == 0

