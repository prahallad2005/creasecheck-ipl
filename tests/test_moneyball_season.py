"""Integration checks for WAR, the Impact Player engine, and IPL seasons."""

import json
from collections import Counter
from time import perf_counter

import numpy as np
import pandas as pd
import pytest

from models.ball_simulator import _sample_innings
from models.common import DEFAULT_MODEL_DIR
from models.ipl_moneyball import IPLMoneyballModel, _aging_deltas, _player_dobs
from models.season_simulator import SeasonAndImpactSubModel, _draws, _runs_from_ball_tables

MI = "Mumbai Indians"
CSK = "Chennai Super Kings"
RCB = "Royal Challengers Bengaluru"
BUMRAH = "462411b3"
KOHLI = "ba607b88"
SURYAVANSHI = "470f446b"
SAMSON = "a4cc73aa"
BHUVI = "2e81a32d"
JADEJA = "fe93fd9d"
KRUNAL = "5b8c830e"
CHAWLA = "98ae73b1"
DHONI = "4a8a2e3b"
KLAASEN = "235c2bb6"
GILL = "b4b99816"
ABHISHEK = "f29185a1"
ERA = "impact_sub"


@pytest.fixture(scope="module")
def moneyball():
    return IPLMoneyballModel.load()


@pytest.fixture(scope="module")
def season():
    return SeasonAndImpactSubModel.load()


def test_war_artifact_schema_calibration_and_auction_values(moneyball):
    path = DEFAULT_MODEL_DIR / "ipl_war.parquet"
    fields = {
        "player_id", "full_name", "country", "nationality_known", "is_overseas", "primary_role",
        "batting_hand", "bowling_type", "first_season", "last_season", "seasons_active", "matches",
        "batting_war", "bowling_war", "total_war", "war_per_season", "recent_war_per_season",
        "raw_recent_war_per_season", "prior_war_per_season", "age", "career_stage",
        "age_curve_multiplier", "projected_3yr_war", "scarcity_multiplier", "fair_auction_cr",
        "recent_fair_cr", "win_now_fair_cr", "archetype", "value_tier", "trajectory",
        "trajectory_delta", "availability_factor", "season_war_json", "war_percentile", "value_score",
        "dna_pp_bat", "dna_middle_bat", "dna_death_bat", "dna_pp_bowl", "dna_middle_spin", "dna_death_bowl",
        "bat_boundary_pct", "bat_dot_pct", "bowl_dot_pct", "bowl_wicket_rate",
    }
    frame = pd.read_parquet(path)
    assert fields <= set(frame)
    assert frame.player_id.is_unique
    assert set(frame.primary_role) == {"Batter", "Bowler", "All-Rounder"}
    assert not frame.loc[frame.country == "India", "is_overseas"].any()
    assert not frame.loc[frame.country == "Unknown", "is_overseas"].any()
    assert frame.loc[frame.nationality_known & (frame.country != "India"), "is_overseas"].all()
    np.testing.assert_allclose(frame.batting_war + frame.bowling_war, frame.total_war)
    assert frame[["fair_auction_cr", "recent_fair_cr"]].min().min() >= 0.30
    assert frame.nlargest(5, "recent_fair_cr").recent_fair_cr.between(17, 24).all()
    assert frame.scarcity_multiplier.between(0.98, 1.12).all()
    assert frame.availability_factor.between(0, 1).all()
    assert frame.war_percentile.between(0, 100).all()
    assert frame.filter(like="dna_").apply(lambda col: col.between(0, 100)).to_numpy().all()
    np.testing.assert_allclose(frame.value_score, 10 * frame.projected_3yr_war / frame.recent_fair_cr)
    bumrah = frame.set_index("player_id").loc[BUMRAH]
    assert 0.80 <= bumrah.recent_war_per_season <= 0.95
    assert bumrah.war_lo <= bumrah.recent_war_per_season <= bumrah.war_hi
    assert bumrah.fair_cr_lo <= bumrah.recent_fair_cr <= bumrah.fair_cr_hi
    assert bumrah.archetype == "Death Specialist" and bumrah.bowl_death_share >= 0.30
    active = frame[frame.last_season.ge(2024) & frame.recent_balls.ge(120)]
    assert active.short_name.str.len().le(14).all() and active.short_name.str.casefold().is_unique
    assert active.archetype.value_counts().ge(8).all()
    assert frame.set_index("player_id").loc[["5b7ab5a9", "9418198b"], "short_name"].tolist() == [
        "Varun C.", "Prabhsimran",
    ]
    assert 60 <= moneyball.metrics["runs_per_win"] <= 90
    assert 15 <= moneyball.metrics["death_runs_per_win"] <= 25
    assert set(moneyball.metrics["replacement_raa_per_ball"]) == {
        "batting:domestic", "batting:overseas", "bowling:domestic", "bowling:overseas",
    }
    assert moneyball.metrics["recent_core_spend_cr"] == pytest.approx(950, abs=0.1)
    assert moneyball.metrics["win_now_core_spend_cr"] == pytest.approx(950, abs=0.1)
    assert moneyball.metrics["recent_core_overseas"] <= 40
    for nationality, expected in (("india", False), ("overseas", True)):
        board = moneyball.get_war_leaderboard("Bowler", nationality, limit=10)
        assert len(board) == 10
        assert all(row["is_overseas"] is expected and row["primary_role"] == "Bowler" for row in board)
        assert [row["recent_fair_cr"] for row in board] == sorted(
            (row["recent_fair_cr"] for row in board), reverse=True,
        )


def test_recent_war_shrinks_across_season_counts(moneyball):
    frame = moneyball.war
    active = frame[frame.availability_factor > 0]
    np.testing.assert_allclose(active.recent_war_per_season, active.batting_year1_war + active.bowling_year1_war)
    assert (active.weighted_recent_balls <= active.recent_balls).all()
    for report in moneyball.metrics["backtest"].values():
        if "selected_k" in report:
            assert report["selected_k"] in (300, 600, 900)
    rookie, veteran = frame.set_index("player_id").loc[[SURYAVANSHI, KOHLI]].itertuples()
    assert rookie.recent_seasons == 2
    assert rookie.prior_war_per_season < rookie.recent_war_per_season < rookie.raw_recent_war_per_season
    assert veteran.recent_seasons == 4
    assert veteran.recent_war_per_season != pytest.approx(veteran.raw_recent_war_per_season)
    assert rookie.prior_war_per_season < veteran.recent_war_per_season < veteran.raw_recent_war_per_season
    assert abs(rookie.recent_war_per_season - rookie.raw_recent_war_per_season) > abs(
        veteran.recent_war_per_season - veteran.raw_recent_war_per_season,
    )
    assert (frame.loc[frame.availability_factor == 0, "recent_war_per_season"] == 0).all()


def test_recency_availability_and_modern_auction_ranking(moneyball):
    frame = moneyball.war.set_index("player_id")
    assert moneyball.metrics["season_weights"] == {"2023": .30, "2024": .55, "2025": .80, "2026": 1.0}
    assert frame.loc[CHAWLA, "last_season"] == 2024
    assert frame.loc[DHONI, "last_season"] == 2025
    assert 0 < frame.loc[CHAWLA, "availability_factor"] < frame.loc[DHONI, "availability_factor"] < 0.58
    assert 0.60 <= frame.loc[BUMRAH, "availability_factor"] <= 0.75
    for sort in ("recent_fair_cr", "win_now_fair_cr"):
        top = {row["player_id"] for row in moneyball.get_war_leaderboard(sort=sort, limit=30)}
        assert top.isdisjoint({CHAWLA, DHONI})
        assert {BUMRAH, KLAASEN, GILL, ABHISHEK} <= top
    top10 = {row["player_id"] for row in moneyball.get_war_leaderboard(limit=10)}
    assert {BUMRAH, KLAASEN, GILL, SURYAVANSHI} <= top10
    assert top10.isdisjoint({BHUVI, JADEJA, KRUNAL})
    assert frame.loc[BHUVI, "win_now_fair_cr"] - frame.loc[BHUVI, "recent_fair_cr"] >= 4
    assert frame.loc[BHUVI, "age_curve_multiplier"] < 0.74 < frame.loc[GILL, "age_curve_multiplier"]
    assert frame.loc[DHONI, "availability_factor"] < frame.loc[BHUVI, "availability_factor"]

    sample = frame.loc[BUMRAH]
    seasons = json.loads(sample.season_war_json)
    assert [row["season"] for row in seasons] == list(range(2022, 2027))
    assert [row["balls"] for row in seasons if row["season"] == 2023] == [0]
    expected_delta = (seasons[3]["war"] + seasons[4]["war"] - seasons[1]["war"] - seasons[2]["war"]) / 2
    assert sample.trajectory_delta == pytest.approx(expected_delta, abs=0.00011)


def test_all_rounders_require_recent_workload(moneyball):
    war = moneyball.war
    allrounders = war[war.primary_role.eq("All-Rounder") & war.recent_balls.gt(0)]
    secondary = allrounders[["recent_batting_balls", "recent_bowling_balls"]].min(axis=1)
    assert (secondary >= 100).all()
    assert (secondary / allrounders.recent_balls >= 0.18).all()
    assert moneyball.metrics["replacement_raa_per_ball"]["bowling:domestic"] >= -0.12


def test_recent_age_projections(moneyball):
    frame = moneyball.war
    active = frame[frame.recent_seasons > 0]
    assert active.age.notna().mean() > 0.90
    assert frame.age.notna().mean() > 0.90
    assert frame.age_curve_multiplier.between(0.38, 1.15).all()
    young, veteran = frame.set_index("player_id").loc[[SURYAVANSHI, KOHLI]].itertuples()
    assert young.age == 15.0 and young.career_stage == "Ascending"
    assert 37 <= veteran.age < 38 and veteran.career_stage == "Veteran"
    assert 1 > young.age_curve_multiplier > veteran.age_curve_multiplier
    assert veteran.win_now_fair_cr > veteran.recent_fair_cr
    unknown = frame[frame.age.isna()]
    assert len(unknown) > 0
    assert unknown.career_stage.eq("Unknown").all() and unknown.age_curve_multiplier.between(0, 1).all()
    for row in (young, veteran):
        forecast = json.loads(row.annual_forecast_json)
        returns = [year["return_probability"] for year in forecast]
        assert returns == sorted(returns, reverse=True)
        assert returns[0] == pytest.approx(row.availability_factor, abs=0.000005)
        assert forecast[0]["expected_war"] == pytest.approx(row.recent_war_per_season, abs=0.000005)
        assert sum(year["expected_war"] for year in forecast) == pytest.approx(row.projected_3yr_war, abs=0.000015)
    np.testing.assert_allclose(
        frame.projected_3yr_war, 3 * frame.recent_war_per_season * frame.age_curve_multiplier,
    )


def test_player_dob_matching_and_missing_metadata(tmp_path):
    players = pd.DataFrame({
        "player_id": ["direct", "fallback", SURYAVANSHI, "unknown"],
        "cricinfo_id": ["10", "11", None, None],
    })
    path = tmp_path / "player_meta.csv"
    path.write_text(
        "cricsheet_id,cricinfo_id,dob\n"
        "direct,,1990-04-12\n"
        "other,10,1991-05-13\n"
        "fallback,,invalid\n"
        "different,11,2001-06-14\n",
        encoding="utf-8",
    )
    dob = _player_dobs(players, path)
    assert dob.tolist()[:3] == list(pd.to_datetime(["1990-04-12", "2001-06-14", "2011-03-27"]))
    assert pd.isna(dob.iloc[3])
    fallback = _player_dobs(players, tmp_path / "missing.csv")
    assert fallback.dropna().tolist() == [pd.Timestamp("2011-03-27")]


def test_aging_deltas_use_consecutive_seasons_and_smaller_workloads():
    seasons = pd.DataFrame([
        ("a", 2023, 20, 4.0), ("a", 2024, 10, 5.0),
        ("b", 2023, 50, 20.0), ("b", 2024, 100, 30.0),
        ("c", 2023, 20, -1.0), ("c", 2025, 200, 80.0),
    ], columns=["player_id", "season", "balls", "raa"])
    deltas = _aging_deltas(seasons, pd.Series(1998, index=["a", "b", "c"]), "raa")
    assert deltas.index.tolist() == [25]
    assert deltas.loc[25, "pair_balls"] == 60
    expected_delta = (10 * 0.3 - 50 * 0.1) / 60 + (24 / 70 - 23 / 90)
    assert deltas.loc[25, "rate_delta"] == pytest.approx(expected_delta)


def test_squad_defaults_and_auction_constraints(moneyball):
    squads = moneyball.get_default_squads()
    assert len(squads) == 10
    players = moneyball.war.set_index("player_id")
    for squad in squads.values():
        assert len(set(squad["xi_ids"])) == 11
        assert set(squad["bowling_options"]) <= set(squad["xi_ids"])
        assert len(squad["bowling_options"]) >= 5
        assert players.loc[squad["xi_ids"], "is_overseas"].sum() <= 4
    mi = squads[MI]
    assert mi["home_venue"] == "Wankhede Stadium, Mumbai"
    assert BUMRAH in mi["xi_ids"]
    assert players.loc[mi["xi_ids"], "is_overseas"].sum() == 4
    result = moneyball.optimize_squad_gaps(MI, mi["xi_ids"], mi["home_venue"], budget_cr=7,
                                          role_filter="Bowler", limit=12)
    assert len(result["detected_gaps"]) == 3
    assert result["overseas_slots_available"] == 0
    assert len(result["recommendations"]) == 12
    for player in result["recommendations"]:
        assert player["player_id"] not in mi["xi_ids"]
        assert player["is_overseas"] is False
        assert player["primary_role"] == "Bowler"
        assert .30 <= player["fair_auction_cr"] <= 7
        assert player["fit_reason"].endswith(".")
    assert not moneyball.optimize_squad_gaps(MI, mi["xi_ids"], mi["home_venue"], budget_cr=.1)["recommendations"]

    chennai = moneyball.optimize_squad_gaps(MI, mi["xi_ids"], squads["Chennai Super Kings"]["home_venue"])
    bengaluru = moneyball.optimize_squad_gaps(MI, mi["xi_ids"], squads[RCB]["home_venue"])
    assert chennai["detected_gaps"] != bengaluru["detected_gaps"]
    empty_xi = moneyball.optimize_squad_gaps(MI, [], mi["home_venue"], max_overseas_add=1, limit=100)
    assert sum(r["is_overseas"] for r in empty_xi["recommendations"]) == 1
    overseas = players[players.is_overseas].head(5).index.tolist()
    illegal_xi = moneyball.optimize_squad_gaps(MI, overseas, mi["home_venue"])
    assert illegal_xi["detected_gaps"][0]["gap"] == "Overseas Cap Exceeded"


@pytest.mark.parametrize("impact_sub_id", [None, KLAASEN])
def test_csk_keeper_swap_preserves_xi_validity(moneyball, impact_sub_id):
    squad = moneyball.get_default_squads()[CSK]
    xi, venue = squad["xi_ids"], squad["home_venue"]
    result = moneyball.evaluate_roster(CSK, xi, venue, swap_slot_player_id=SAMSON, impact_sub_id=impact_sub_id)
    assert [player["player_id"] for player in result["xi_players"] if player["is_keeper"]] == [SAMSON]
    assert result["validity"]["has_keeper"] and result["validity"]["has_20_overs"]
    assert result["suggested_swaps"]
    for player in result["suggested_swaps"]:
        replacement = player["player_id"]
        swapped_xi = [replacement if player_id == SAMSON else player_id for player_id in xi]
        swapped = moneyball.evaluate_roster(CSK, swapped_xi, venue, swap_slot_player_id=replacement,
                                           impact_sub_id=impact_sub_id)
        assert swapped["validity"]["has_keeper"] and swapped["validity"]["has_20_overs"]
        assert swapped["validity"]["cap_compliant"] and swapped["validity"]["overseas_compliant"]


def test_roster_swaps_preserve_bowling_coverage_and_prioritize_repairs(moneyball):
    squad = moneyball.get_default_squads()[CSK]
    xi, venue = squad["xi_ids"], squad["home_venue"]
    slot, first_bowler, second_bowler, third_bowler = squad["bowling_options"][:4]
    batters = {first_bowler: KOHLI, second_bowler: GILL}
    five_bowlers = [batters.get(player_id, player_id) for player_id in xi]
    valid = moneyball.evaluate_roster(CSK, five_bowlers, venue, swap_slot_player_id=slot)
    assert valid["validity"]["bowling_options_count"] == 5
    assert valid["suggested_swaps"]
    for player in valid["suggested_swaps"]:
        swapped_xi = [player["player_id"] if player_id == slot else player_id for player_id in five_bowlers]
        swapped = moneyball.evaluate_roster(CSK, swapped_xi, venue)
        assert swapped["validity"]["has_20_overs"]

    for original_xi, outgoing, flag in (
        (five_bowlers, third_bowler, "has_20_overs"),
        (xi, SAMSON, "has_keeper"),
    ):
        invalid_xi = [SURYAVANSHI if player_id == outgoing else player_id for player_id in original_xi]
        invalid = moneyball.evaluate_roster(CSK, invalid_xi, venue, swap_slot_player_id=SURYAVANSHI)
        assert not invalid["validity"][flag]
        top_replacement = invalid["suggested_swaps"][0]["player_id"]
        repaired_xi = [top_replacement if player_id == SURYAVANSHI else player_id for player_id in invalid_xi]
        repaired = moneyball.evaluate_roster(CSK, repaired_xi, venue)
        assert repaired["validity"][flag]


def test_historical_impact_player_audit(season):
    records = season.get_impact_sub_history()
    assert {row["team"] for row in records} == set(season.teams)
    assert sum(row["matches_2023_26"] for row in records) == 2 * 293
    for row in records:
        assert 0 < row["impact_sub_matches"] <= row["matches_2023_26"]
        assert row["usage_pct"] == pytest.approx(100 * row["impact_sub_matches"] / row["matches_2023_26"], abs=.01)
        assert row["batter_sub_pct"] + row["bowler_sub_pct"] == pytest.approx(100)
        assert len(row["most_used_subs"]) == 3
        assert row["avg_sub_runs"] >= 0 and row["avg_sub_wickets"] >= 0
        for name in ("win_pct_with_sub", "win_pct_without_sub"):
            assert row[name] is None or 0 <= row[name] <= 100


def test_sampler_matches_ball_simulator_at_start(season):
    batters = tuple(season.squads[RCB]["xi_ids"])
    bowlers = tuple(season.squads[MI]["bowling_options"])
    venue = season.squads[MI]["home_venue"]
    plan = season._plan(bowlers)
    tables = season._tables(batters, bowlers, plan, venue, 2, ERA)
    target = np.full(128, 206)
    original = _sample_innings(tables, len(batters), len(bowlers), plan, 128, 764, target=target - 1)
    scores, wickets, nrr_balls, _ = _runs_from_ball_tables(tables, plan, _draws(764, 128), target=target)
    np.testing.assert_array_equal(scores, original.runs)
    np.testing.assert_array_equal(wickets, original.wickets)
    np.testing.assert_array_equal(nrr_balls, np.where(wickets == 10, 120, original.bowler_balls.sum(axis=1)))


def test_live_impact_candidates_ranked_and_fast(season):
    batters = season.squads[RCB]["xi_ids"]
    bowlers = season.squads[MI]["bowling_options"]
    venue = season.squads[RCB]["home_venue"]
    available = set(batters) | set(bowlers)
    batting = [row["player_id"] for row in season.moneyball.get_war_leaderboard("Batter")
               if row["player_id"] not in available][:3]
    bowling = [row["player_id"] for row in season.moneyball.get_war_leaderboard("Bowler")
               if row["player_id"] not in available][:2]
    candidates = batting + bowling
    start = perf_counter()
    result = season.recommend_impact_sub(batters, bowlers, candidates, "auto", venue, 2, 12.3, 114, 4, 204)
    assert perf_counter() - start < 2.5
    assert {r["player_id"] for r in result["recommendations"]} == set(candidates)
    gains = [row["wp_gain_vs_no_sub"] for row in result["recommendations"]]
    assert gains == sorted(gains, reverse=True)
    assert gains[0] > 0
    for row in result["recommendations"]:
        baseline = result["no_sub_win_prob_by_side"][row["side"]]
        assert 0 <= row["expected_win_prob"] <= 1
        assert row["wp_gain_vs_no_sub"] == pytest.approx(row["expected_win_prob"] - baseline, abs=2e-6)
        assert row["projected_impact_runs_or_wkts"] >= 0
        assert row["tactical_rationale"].endswith(".")
    again = season.recommend_impact_sub(batters, bowlers, candidates, "auto", venue, 2, 12.3, 114, 4, 204)
    assert again["recommendations"] == result["recommendations"]

    first = season.recommend_impact_sub(batters, bowlers, batting, "batting", venue, 1, 13.3, 117, 4)
    assert 0 < first["no_sub_win_prob"] < 1
    assert {r["replaced_player_id"] for r in first["recommendations"]} == {batters[-1]}
    tied = season.recommend_impact_sub(batters, bowlers, candidates, "auto", venue, 2, 20, 203, 4, 204)
    assert tied["no_sub_win_prob"] == .5
    assert tied["recommendations"] == []
    with pytest.raises(ValueError, match="live state"):
        season.recommend_impact_sub(batters, bowlers, batting, "batting", venue, 2, 19.6, 180, 4, 190)


def test_full_season_invariants_and_runtime(season):
    result = season.simulate_season(n_seasons=300)
    standings = result["standings"]
    assert len(standings) == 10
    assert result["league_matches"] == 70 and result["playoff_matches"] == 4
    assert Counter(home for home, _ in season.fixtures) == Counter({i: 7 for i in range(10)})
    assert Counter(away for _, away in season.fixtures) == Counter({i: 7 for i in range(10)})
    for name, total in (("title_prob", 1), ("playoff_prob", 4), ("top2_prob", 2), ("final_prob", 2)):
        assert sum(row[name] for row in standings) == pytest.approx(total)
    assert sum(row["avg_points"] for row in standings) == pytest.approx(140)
    assert all(row["title_prob"] <= row["final_prob"] <= row["playoff_prob"] for row in standings)
    assert [row["title_prob"] for row in standings] == sorted((r["title_prob"] for r in standings), reverse=True)
    assert all(len(row["key_xi"]) == 11 and np.isfinite(row["avg_nrr"]) for row in standings)
    assert season.simulate_season(n_seasons=500)["runtime_ms"] < 1500
    assert season.simulate_season(n_seasons=100, era="pre_impact_sub")["era"] == "pre_impact_sub"


def test_bumrah_injury_changes_only_mumbais_match_distributions(season, monkeypatch):
    replay = season._pair_samples
    computed = []

    def record(keys, squads, era):
        computed.extend(keys)
        return replay(keys, squads, era)

    monkeypatch.setattr(season, "_pair_samples", record)
    result = season.simulate_season(n_seasons=300, overrides={"team": MI, "remove_player_id": BUMRAH})
    mumbai_index = season.teams.index(MI)
    assert computed and all(mumbai_index in key[:2] for key in computed)
    deltas = {row["team"]: row for row in result["baseline_comparison"]}
    assert deltas[MI]["avg_wins_delta"] < 0
    assert deltas[MI]["title_prob_delta"] < 0
    assert sum(r["title_prob_delta"] for r in deltas.values()) == pytest.approx(0, abs=1e-5)
    injured_xi = next(row["key_xi"] for row in result["standings"] if row["team"] == MI)
    ids = {row["player_id"] for row in injured_xi}
    assert BUMRAH not in ids
    assert result["overrides_applied"]["replacement_player_id"] in ids
    assert result["overrides_applied"]["replacement_from_reserves"]
    assert BUMRAH in season.squads[MI]["xi_ids"]
    calls = len(computed)
    explicit = season.simulate_season(n_seasons=300, overrides={
        "team": MI, "remove_player_id": BUMRAH,
        "replacement_player_id": result["overrides_applied"]["replacement_player_id"],
    })
    assert explicit["baseline_comparison"] == result["baseline_comparison"]
    assert not explicit["overrides_applied"]["replacement_from_reserves"]
    assert len(computed) == calls
