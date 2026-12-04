"""Tests for the player-aware win probability and bowling analytics artifacts."""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from models.bowling_analytics import BowlingAnalyticsModel, _matched_comparison, _partner_pressure
from models.common import BOWLING_TYPES, DEFAULT_MODEL_DIR, PHASES
from models.player_aware_wp import PlayerAwareWinProbModel, _skill_history, _state_skills

ABD, RUSSELL = "c4487b84", "bbd41817"
BUMRAH, MALINGA, NARINE, RASHID = "462411b3", "a12e1d51", "9d430b40", "5f547c8b"
VENUE = "Wankhede Stadium, Mumbai"


@pytest.fixture(scope="module")
def wp():
    return PlayerAwareWinProbModel.load()


@pytest.fixture(scope="module")
def bowling():
    return BowlingAnalyticsModel.load()


@pytest.mark.parametrize("innings,target", [(1, None), (2, 182)])
def test_win_probability_responds_to_current_and_remaining_players(wp, innings, target):
    args = (innings, 12.0, 110, 4, VENUE, target)
    base = wp.predict_state_player_aware(*args)
    strong = wp.predict_state_player_aware(*args, striker_id=ABD, non_striker_id=RUSSELL)
    weak = wp.predict_state_player_aware(*args, striker_id=BUMRAH, non_striker_id=MALINGA)
    deep = wp.predict_state_player_aware(*args, remaining_batter_ids=[ABD, RUSSELL])
    shallow = wp.predict_state_player_aware(*args, remaining_batter_ids=[BUMRAH, MALINGA])
    hard_attack = wp.predict_state_player_aware(*args, remaining_bowler_ids=[BUMRAH, NARINE])
    soft_attack = wp.predict_state_player_aware(*args, remaining_bowler_ids=[ABD, RUSSELL])

    assert base["context_win_prob"] == base["player_aware_win_prob"]
    assert base["player_skill_delta"] == 0.0
    assert strong["batting_win_prob"] > base["batting_win_prob"] > weak["batting_win_prob"]
    assert deep["batting_win_prob"] > shallow["batting_win_prob"]
    assert hard_attack["batting_win_prob"] < soft_attack["batting_win_prob"]
    assert hard_attack["skill_breakdown"]["remaining_bowling_strength"] > 0
    assert strong["batting_win_prob"] + strong["bowling_win_prob"] == pytest.approx(1)
    assert strong["player_skill_delta"] == pytest.approx(strong["batting_win_prob"] - strong["context_win_prob"])
    breakdown = strong["skill_breakdown"]
    assert breakdown["striker"]["player_id"] == ABD
    assert breakdown["non_striker"]["player_id"] == RUSSELL
    assert breakdown["crease_batting_skill"] == pytest.approx(
        0.6 * breakdown["striker"]["bat_skill"] + 0.4 * breakdown["non_striker"]["bat_skill"],
    )
    assert all(-0.35 <= skill <= 0.35 for role in wp.skills.values() for skill in role.values())


@pytest.mark.parametrize("innings,target", [(1, None), (2, 185)])
def test_win_probability_score_and_wicket_monotonicity(wp, innings, target):
    players = {"striker_id": BUMRAH, "non_striker_id": MALINGA,
               "remaining_batter_ids": [BUMRAH, MALINGA], "remaining_bowler_ids": [NARINE, RASHID]}

    def predict(runs, wickets, chase=target):
        return wp.predict_state_player_aware(innings, 14.3, runs, wickets, VENUE, chase, **players)["batting_win_prob"]

    assert all(np.diff([predict(runs, 4) for runs in range(70, 201, 5)]) >= 0)
    for total in (25, 85, 140, 175, 250):
        assert all(np.diff([predict(total, wickets) for wickets in range(11)]) <= 0)
    if innings == 2:
        assert all(np.diff([predict(146, 4, chase) for chase in range(140, 251, 5)]) <= 0)


def test_win_probability_boundaries_and_unknown_players(wp):
    args = (2, 9.2, 80, 3, VENUE, 180)
    unknown = wp.predict_state_player_aware(*args, striker_id="debutant", remaining_bowler_ids=["debutant"])
    expected = wp.context.predict_state(*args)
    for key in ("batting_win_prob", "bowling_win_prob", "venue_par_score", "expected_final_score",
                "required_run_rate", "current_run_rate"):
        assert unknown[key] == expected[key]
    assert unknown["skill_breakdown"]["striker"]["bat_skill"] == 0
    assert unknown["skill_breakdown"]["remaining_bowlers"][0]["bowl_skill"] == 0

    players = {"striker_id": ABD, "non_striker_id": RUSSELL, "remaining_batter_ids": [ABD, RUSSELL]}
    for over, runs, wickets, chance in [(17.0, 180, 5, 1.0), (17.0, 172, 10, 0.0),
                                         (20.0, 177, 5, 0.0), (20.0, 179, 5, 0.5)]:
        state = wp.predict_state_player_aware(2, over, runs, wickets, VENUE, 180, **players)
        assert state["context_win_prob"] == state["player_aware_win_prob"] == chance
    for over, wickets in ((19.2, 10), (20.0, 4)):
        state = wp.predict_state_player_aware(1, over, 164, wickets, VENUE, **players)
        assert state["player_skill_delta"] == 0
        assert state["expected_final_score"] == 164


def _ball(day, match, ball=1, **fields):
    return {
        "date": pd.Timestamp(day), "match_id": match, "innings": 1, "phase": "Powerplay",
        "over_num": (ball - 1) // 6, "ball_in_over": (ball - 1) % 6 + 1,
        "batting_team": "A", "bowling_team": "B", "batter_id": "bat", "non_striker_id": "partner",
        "bowler_id": "bowl", "is_batter_ball": True, "is_legal_ball": True, "is_bowler_wicket": False,
        "team_wickets_before": 0, "runs_batter": 4, "runs_conceded": 4, "player_out_id": None,
        "wicket_kind": None, **fields,
    }


def test_skill_priors_exclude_all_same_date_matches():
    deliveries = pd.DataFrame([
        _ball("2020-01-01", "one"), _ball("2020-01-01", "two"), _ball("2020-01-02", "three"),
    ])
    lineups = {m: ({"A": {"bat", "partner"}, "B": {"bowl"}}, {}) for m in deliveries.match_id}
    history, latest = _skill_history(deliveries)
    skills = _state_skills(deliveries, history, lineups)
    np.testing.assert_array_equal(skills[:2], 0)
    assert skills[2, 0] == pytest.approx(0.6 * 2 * (4 - 1.18) / 182)
    assert skills[2, 2] == pytest.approx(2 * (1.26 - 4 - 10 * 0.045) / 182)
    assert latest["bat"]["bat"] > skills[2, 0] / 0.6
    edited = deliveries.copy()
    edited.loc[1, ["runs_batter", "runs_conceded"]] = 0
    edited_history, _ = _skill_history(edited)
    edited_skills = _state_skills(edited, edited_history, lineups)
    np.testing.assert_array_equal(edited_skills[:2], skills[:2])
    assert edited_skills[2, 0] < skills[2, 0]
    assert edited_skills[2, 2] > skills[2, 2]


def test_state_skills_update_after_dismissal_and_weight_unbowled_quota():
    past, today = pd.Timestamp("2020-01-01"), pd.Timestamp("2020-01-02")
    first = _ball(past, "one")
    current = [_ball(today, "two", ball, player_out_id="bat" if ball == 1 else None,
                     wicket_kind="bowled" if ball == 1 else None, team_wickets_before=int(ball > 1),
                     batter_id="bat" if ball == 1 else "next_bat", bowler_id="bowl" if ball <= 24 else "other")
               for ball in range(1, 26)]
    lineups = {"two": ({"A": {"bat", "partner", "next_bat"}, "B": {"bowl", "other"}}, {})}
    history = {"bat": {past: [("bat", 36, 0)]}, "bowl": {past: [("bowl", 36, 0), ("other", -18, 0)]}}
    skills = _state_skills(pd.DataFrame([first, *current]), history, lineups)
    assert skills[1, 1] == pytest.approx(0.2 / 3)
    assert skills[2, 1] == 0
    assert skills[1, 2] == pytest.approx((0.2 - 0.1) / 2)
    assert skills[2, 2] == pytest.approx((23 * 0.2 - 24 * 0.1) / 47)
    assert skills[25, 2] == pytest.approx(-0.1)


def test_player_aware_holdout_metrics(wp):
    metrics = json.loads((DEFAULT_MODEL_DIR / "player_aware_wp_metrics.json").read_text(encoding="utf-8"))
    assert metrics == wp.metrics
    assert max(metrics["train_seasons"]) == 2023
    assert metrics["test_seasons"] == [2024, 2025, 2026]
    assert metrics["sample_counts"]["test_matches"] > 150
    assert metrics["sample_counts"]["matches_with_starting_lineups"] >= metrics["sample_counts"]["test_matches"]
    for innings in (1, 2):
        assert metrics["sample_counts"][f"innings{innings}_test_states"] > 20_000
        for kind in ("auc", "brier"):
            base, aware = (metrics[model][f"innings{innings}_{kind}"] for model in ("context_only", "player_aware"))
            assert 0 < base < 1 and 0 < aware < 1
            assert metrics[f"{kind}_delta_inn{innings}"] == pytest.approx(aware - base, abs=1.1e-6)
    assert metrics["player_aware"]["innings2_brier"] < metrics["context_only"]["innings2_brier"]


def test_bowling_quadrants_centered_and_filterable(bowling):
    assert bowling.metrics["matches"] > 1_200
    assert bowling.metrics["actual_expected_deltas"] == pytest.approx({"runs": 0, "wickets": 0, "dots": 0}, abs=1e-8)
    top_economy = {row["player_id"] for row in bowling.get_bowler_quadrants(min_balls=1_500, limit=10)}
    for pid in (BUMRAH, NARINE, RASHID):
        row = bowling.get_bowler_profile(pid)
        expected = "All-Round Elite" if row["true_wicket_delta"] >= 0 else "Defensive Strangler"
        assert row["bowler_quadrant"] == expected
        assert row["bowler_quadrant"] == "All-Round Elite" or pid in top_economy
        assert row["balls"] > 1_500
        assert row["true_econ_delta"] < 0
        assert row["true_econ_delta"] == pytest.approx(row["raw_econ"] - row["expected_econ"], abs=0.0002)
        assert row["true_sr_delta"] == pytest.approx(row["raw_sr"] - row["expected_sr"], abs=0.0002)
    spinners = bowling.get_bowler_quadrants(quadrant="All-Round Elite", bowling_category="Spin", min_balls=500, limit=5)
    assert len(spinners) == 5
    assert all(row["balls"] >= 500 and row["bowling_category"] == "Spin" and
               row["bowler_quadrant"] == "All-Round Elite" for row in spinners)
    assert all(np.diff([row["true_econ_delta"] for row in spinners]) >= 0)
    with pytest.raises(KeyError):
        bowling.get_bowler_profile("no-such-bowler")
    with pytest.raises(ValueError):
        bowling.get_bowler_quadrants(sort="no-such-statistic")


@pytest.mark.parametrize("player", [BUMRAH, NARINE, RASHID])
def test_bowler_spell_and_partner_pressure(bowling, player):
    profile = bowling.get_bowler_profile(player)
    spells = profile["spell_overs"]
    assert [row["bowler_over_num"] for row in spells] == [1, 2, 3, 4]
    assert sum(row["balls"] for row in spells) == profile["balls"]
    assert sum(row["wickets"] for row in spells) == profile["wickets"]
    for row in spells:
        assert row["economy"] == pytest.approx(row["runs_conceded"] * 6 / row["balls"], abs=0.0001)
        assert 0 <= row["dot_pct"] <= 100
    assert profile["econ_over_1"] == spells[0]["economy"]
    assert profile["econ_over_4"] == spells[3]["economy"]
    assert profile["spell_fade_econ"] == pytest.approx(spells[3]["economy"] - spells[0]["economy"], abs=0.0002)
    assert 50 < profile["tight_overs_followed"] <= profile["overs_followed"]
    for key in ("partner_wicket_lift", "overall_partner_lift"):
        assert math.isfinite(profile[key]) and abs(profile[key]) < 50


def test_partner_pressure_requires_an_immediately_following_other_bowler():
    overs = pd.DataFrame([
        ("m", 1, 4, "a", "Powerplay", 3, 0), ("m", 1, 5, "b", "Powerplay", 8, 1),
        ("m", 1, 6, "a", "Middle", 7, 0), ("m", 1, 8, "b", "Middle", 4, 0),
        ("n", 1, 4, "x", "Powerplay", 7, 0), ("n", 1, 5, "y", "Powerplay", 5, 0),
        ("n", 1, 6, "y", "Middle", 4, 5),
    ], columns=["match_id", "innings", "over_num", "bowler_id", "phase", "runs_conceded", "wickets"])
    result = _partner_pressure(overs)
    assert result.loc["a", "overs_followed"] == result.loc["a", "tight_overs_followed"] == 1
    assert result.loc["a", "partner_wicket_lift"] == 50
    assert result.loc["x", "overall_partner_lift"] == -50
    assert "y" not in result.index


def test_left_right_summary_covers_all_requested_segments(bowling):
    result = bowling.get_left_right_summary()
    assert set(result["by_phase"]) == set(PHASES)
    assert set(result["by_bowling_category"]) == {"Pace", "Spin"}
    assert set(result["by_bowling_type"]) == set(BOWLING_TYPES)
    assert set(result["by_era"]) == {"Pre-Impact Sub", "Impact Sub Era"}
    groups = [result["overall"], *(value for key, rows in result.items() if key != "overall" for value in rows.values())]
    for group in groups:
        assert 0 <= group["p_value"] <= 1 and group["clustered_se"] > 0 and group["match_clusters"] > 1
        assert 0 < group["matched_left_right_balls"] <= group["left_right"]["balls"]
        assert 0 < group["matched_same_hand_balls"] <= group["same_hand"]["balls"]
        assert group["rr"]["balls"] + group["ll"]["balls"] == group["same_hand"]["balls"]
        assert group["delta_sr"] == pytest.approx(group["matched_left_right_sr"] - group["matched_baseline_sr"], abs=0.0002)
        for combo in ("left_right", "same_hand", "rr", "ll"):
            for measure in ("boundary_pct", "dot_pct", "dismissal_rate_per_100"):
                assert 0 <= group[combo][measure] <= 100
    overall = result["overall"]
    assert overall["left_right"]["balls"] + overall["same_hand"]["balls"] == bowling.metrics["partnership_balls"]


def test_left_right_standardization_uses_overlap_and_lr_phase_weights():
    rows = [
        ("m1", 2020, "Powerplay", "LR", "Right-hand", "Right-arm Pace", 4),
        ("m1", 2020, "Powerplay", "RR", "Right-hand", "Right-arm Pace", 3),
        ("m2", 2020, "Powerplay", "RR", "Right-hand", "Right-arm Pace", 3),
        ("m2", 2020, "Middle", "LR", "Left-hand", "Off-spin", 1),
        ("m3", 2020, "Middle", "LR", "Left-hand", "Off-spin", 0),
        ("m2", 2020, "Middle", "LL", "Left-hand", "Off-spin", 0),
        ("m3", 2020, "Middle", "LL", "Left-hand", "Off-spin", 0),
        ("m3", 2020, "Middle", "RR", "Right-hand", "Off-spin", 6),
        ("m3", 2020, "Middle", "LL", "Left-hand", "Leg-spin", 6),
        ("m4", 2021, "Powerplay", "LR", "Right-hand", "Right-arm Pace", 6),
    ]
    balls = pd.DataFrame(rows, columns=["match_id", "season", "phase", "hand_pair", "batter_hand", "bowling_type", "runs_batter"])
    balls["mcode"] = pd.factorize(balls.match_id)[0]
    balls["combo"] = np.where(balls.hand_pair == "LR", "Left-Right", "Same-Hand")
    balls["is_boundary"], balls["dot"], balls["batter_out"] = False, False, False
    result = _matched_comparison(balls)
    assert result["left_right"]["balls"] == 4
    assert result["matched_left_right_balls"] == 3 and result["matched_same_hand_balls"] == 4
    assert result["match_clusters"] == 3
    assert result["matched_baseline_sr"] == 100
    assert result["delta_sr"] == pytest.approx(200 / 3, abs=0.0001)
