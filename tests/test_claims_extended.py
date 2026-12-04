"""Claim patterns 14-18: playoffs, franchises, innings pacing, form shifts and left-right partnerships.

Runs against the real unified database, like tests/test_models.py. Verdicts are asserted only where the
data is decisive (a clear p-value or a fact of the record); elsewhere the tests pin the direction of the
numbers and the reading of the claim, so a new season of data does not break them for the wrong reason.
"""

from __future__ import annotations

import pytest

from models.claim_verifier import FINAL_WORD
from models.common import DEFAULT_DB, DEFAULT_MODEL_DIR

pytestmark = pytest.mark.skipif(not (DEFAULT_MODEL_DIR / "metrics.json").exists(),
                                reason="run `uv run python -m models.train_all` first")

VERDICTS = {"CONFIRMED", "PARTIALLY TRUE", "BUSTED", "UNPROVEN", "SMALL SAMPLE"}
NEW_TYPES = {"playoff_performance", "franchise_performance", "player_pacing", "player_form_shift"}


@pytest.fixture(scope="session")
def cv():
    from models.claim_verifier import ClaimVerifier
    return ClaimVerifier(DEFAULT_DB, DEFAULT_MODEL_DIR)


@pytest.mark.parametrize("match_id,innings,entries", [
    ("1529276", 2, {"fffa744b": 3, "271f83cd": 4}),
    ("734043", 1, {"4ec07775": 6, "271f83cd": 7}),
])
def test_two_end_batting_order_matches_scorecard(cv, match_id, innings, entries):
    from api.match_center import scorecard

    innings_card = next(row for row in scorecard(match_id)["innings"] if row["innings_num"] == innings)
    scorecard_order = {batter["player_id"]: i for i, batter in enumerate(innings_card["batting"], 1)}
    assert {pid: scorecard_order[pid] for pid in entries} == entries
    for frame in (cv.bat, cv.bowl):
        assert frame.bat_pos.dtype == "int8" and str(frame.order_bracket.dtype) == "category"
        balls = frame[(frame.match_id == match_id) & (frame.innings == innings)]
        assert not balls.empty
        for pid, pos in entries.items():
            rows = balls[balls.batter_id == pid]
            assert rows.bat_pos.unique().tolist() == [pos]
            assert rows.order_bracket.unique().tolist() == ["Top 1-3" if pos <= 3 else "Middle 4-6" if pos <= 6 else "Lower 7+"]
    assert cv.bowl.over_num.dtype == "int8"


@pytest.mark.parametrize("claim,allowed,sr,par,bpd,peer_bpd", [
    ("Suryakumar Yadav dominates spin", {"PARTIALLY TRUE"}, 134.1, 130.6, 35.9, 22.45),
    ("Heinrich Klaasen destroys spin", {"CONFIRMED"}, 174.7, 137.7, 35.9, 20.8),
    ("AB de Villiers dominates spin", {"CONFIRMED", "PARTIALLY TRUE"}, 131.2, 121.8, 27.4, 24.4),
    ("Andre Russell dominates spin", {"CONFIRMED", "PARTIALLY TRUE"}, 150.7, 117.0, 21.8, 19.1),
    ("Virat Kohli struggles against left-arm spin in the middle overs", {"PARTIALLY TRUE"}, 114.5, 132.2, 65.9, 22.9),
])
def test_dominance_and_struggle_weigh_scoring_and_survival(cv, claim, allowed, sr, par, bpd, peer_bpd):
    result = cv.verify_claim(claim)
    primary, context = result["comparison_lenses"]
    assert result["verdict"] in allowed
    assert result["comparator_label"] == primary["label"] == "Matched IPL peers"
    assert primary["is_verdict_basis"] and not context["is_verdict_basis"]
    assert primary["primary"] == result["primary_metric"]
    assert primary["primary"]["actual"] == pytest.approx(sr, abs=0.1)
    assert primary["primary"]["baseline"] == pytest.approx(par, abs=0.1)
    assert primary["secondary"]["actual"] == pytest.approx(bpd, abs=0.1)
    assert primary["secondary"]["baseline"] == pytest.approx(peer_bpd, abs=0.1)
    assert primary["covered_n"] == result["statistics"]["covered_n"] <= primary["total_n"]
    cells = result["context_breakdown"]["cells"]
    assert sum(row["sample"] for row in cells) == primary["covered_n"]
    assert all(row["small_sample"] == (row["sample"] < 60 or row["dismissals"] < 5) for row in cells)
    if claim.startswith("Suryakumar"):
        assert "60% longer" in result["verdict_line"] and "+8.5 SR" in result["verdict_line"]
        assert result["context_breakdown"]["subtype_chips"]
        assert len({bar["baseline"] for bar in result["comparison_chart"]}) > 1
    if claim.startswith("Heinrich"):
        assert f'{primary["secondary"]["relative_delta_pct"]}% longer' in result["verdict_line"]


@pytest.mark.parametrize("claim,own_label", [
    ("MS Dhoni slows down against spin", "His record vs pace"),
    ("Virat Kohli is a better batter when chasing", "Own record batting first"),
    ("Virat Kohli is better against pace than spin", "His record vs spin"),
])
def test_explicit_self_comparisons_test_the_player_split(cv, claim, own_label):
    r = cv.verify_claim(claim)
    basis, peers = r["comparison_lenses"]
    assert r["comparator_label"] == basis["label"] == own_label
    assert basis["is_verdict_basis"] and not peers["is_verdict_basis"]
    assert peers["label"] == "Matched IPL peers"
    if claim.startswith("MS Dhoni"):
        assert r["verdict"] == "CONFIRMED"


def test_narine_powerplay_hitter_uses_batting(cv):
    r = cv.verify_claim("Sunil Narine is a powerplay hitter")
    assert r["parsed_intent"]["entities"]["role"] == "batting"
    assert r["parsed_intent"]["claim_type"] == "player_in_phase"
    assert r["primary_metric"]["label"] == "Strike Rate"
    assert r["context_breakdown"]["cells"]
    assert r["verdict"] == "PARTIALLY TRUE"
    for text in (r["headline"], r["verdict_line"]):
        assert "170.1" in text and "out every 14 balls vs 25" in text
    basis, other_phases = r["comparison_lenses"]
    assert basis["sample"] == 690 and other_phases["sample"] == 438
    assert "comparable batting position" in other_phases["note"]
    assert basis["secondary_p_value"] < 0.05
    rank = next(metric for metric in r["secondary_metrics"] if metric["label"] == "Rank")
    assert (rank["actual"], rank["baseline"]) == (3, 83)


@pytest.mark.parametrize("style,expected,balls", [
    ("left-arm spin", "Left-arm Spin", 791),
    ("left-arm spinner", "Left-arm Spin", 791),
    ("left-arm spinners", "Left-arm Spin", 791),
    ("left arm spin", "Left-arm Spin", 791),
    ("left-arm orthodox", "Left-arm Orthodox", 677),
    ("slow left-arm", "Left-arm Orthodox", 677),
    ("SLA", "Left-arm Orthodox", 677),
    ("left-arm wrist-spin", "Left-arm Wrist-spin", 114),
    ("chinaman", "Left-arm Wrist-spin", 114),
])
def test_left_arm_spin_group_and_specific_styles(cv, style, expected, balls):
    result = cv.verify_claim(f"Virat Kohli struggles against {style} in the middle overs")
    assert result["parsed_intent"]["entities"]["bowling_type"] == expected
    assert result["statistics"]["sample_size"] == balls
    assert "matched IPL peers" in result["explanation"]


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
    for m in r["secondary_metrics"]:
        assert set(m) >= {"label", "actual", "baseline", "delta", "unit"}


ROUTES = {
    # 14: a playoff word with one player, or with a franchise; "choke" alone is a knockout claim for a side
    "MS Dhoni is a big-match player in the playoffs": "playoff_performance",
    "Virat Kohli chokes in the playoffs": "playoff_performance",
    "Shubman Gill performs in finals": "playoff_performance",
    "Jasprit Bumrah delivers in the playoffs": "playoff_performance",
    "Hardik Pandya bowls better in finals": "playoff_performance",
    "CSK are the best playoff side": "playoff_performance",
    "RCB choke in the playoffs": "playoff_performance",
    "Mumbai Indians win finals": "playoff_performance",
    "Delhi Capitals choke in big matches": "playoff_performance",
    # 15: franchises with no player named
    "MI dominate CSK": "franchise_performance",
    "Kings XI Punjab lose to CSK": "franchise_performance",
    "KKR and SRH are evenly matched": "franchise_performance",
    "Mumbai Indians love chasing at the Chinnaswamy": "franchise_performance",
    "Rajasthan Royals win more at Sawai Mansingh": "franchise_performance",
    "CSK are better defending": "franchise_performance",
    "RCB win more when they win the toss": "franchise_performance",
    "Chennai Super Kings are the most successful IPL franchise": "franchise_performance",
    "Punjab Kings are the worst franchise": "franchise_performance",
    "Sunrisers Hyderabad have improved since 2024": "franchise_performance",
    # 16: where in his innings a batter scores
    "KL Rahul is a slow starter": "player_pacing",
    "Suryakumar Yadav scores fast from ball one": "player_pacing",
    "Jos Buttler explodes after 15 balls": "player_pacing",
    "Glenn Maxwell gets out early": "player_pacing",
    # 17: a change since a named season
    "Virat Kohli's strike rate against spin improved since 2024": "player_form_shift",
    "Sunil Narine's batting improved since 2023": "player_form_shift",
    "Rohit Sharma has declined since 2020": "player_form_shift",
    "Rashid Khan's bowling has got worse since 2023": "player_form_shift",
}

# claims the first 13 patterns answer, which the new routing must leave alone
OLD_ROUTES = {
    "Virat Kohli struggles against left-arm spin": "player_vs_bowling_type",
    "Chepauk favours spinners": "ground_pace_vs_spin",
    "Bumrah is the best death bowler": "bowler_in_phase",
    "Dhoni finishes games when batting at the death": "player_in_phase",
}


class TestRouting:
    @pytest.mark.parametrize("claim,kind", list(ROUTES.items()))
    def test_new_patterns_route_and_fit_schema(self, cv, claim, kind):
        r = cv.verify_claim(claim)
        assert r["parsed_intent"]["claim_type"] == kind
        _check_schema(r)

    @pytest.mark.parametrize("claim,kind", list(OLD_ROUTES.items()))
    def test_old_patterns_keep_their_route(self, cv, claim, kind):
        assert cv.verify_claim(claim)["parsed_intent"]["claim_type"] == kind

    def test_final_over_is_not_a_final(self, cv):
        assert FINAL_WORD.search("dhoni in the final over") is None
        assert FINAL_WORD.search("dhoni in the final") is not None
        assert cv.verify_claim("MS Dhoni hits sixes in the final over")["parsed_intent"]["claim_type"] not in NEW_TYPES


class TestTeamParsing:
    @pytest.mark.parametrize("text,teams", [
        ("Kings XI Punjab", ["Punjab Kings"]),
        ("Royal Challengers Bangalore", ["Royal Challengers Bengaluru"]),
        ("Delhi Daredevils beat RCB", ["Delhi Capitals", "Royal Challengers Bengaluru"]),
        ("MI and DC", ["Mumbai Indians", "Delhi Capitals"]),
        ("Deccan Chargers", ["Deccan Chargers"]),
        ("Rising Pune Supergiant", ["Rising Pune Supergiant"]),
        ("Kochi Tuskers Kerala", ["Kochi Tuskers Kerala"]),
    ])
    def test_former_names_and_abbreviations(self, cv, text, teams):
        assert cv.parse(text)["teams"] == teams

    def test_short_lowercase_words_are_not_teams(self, cv):
        # "mi", "dc", "rr" and "gt" count only in capitals, so ordinary lowercase text is not read as a side
        assert cv.parse("dc and mi are fun")["teams"] == []
        assert cv.parse("punjab cricket association stadium")["teams"] == []


class TestPlayoffs:
    def test_stage_table(self, cv):
        st = cv.stages
        assert int((st.stage != "League").sum()) == 74
        assert int((st.stage == "Final").sum()) == 19
        assert cv.d[cv.d.playoff].match_id.nunique() == 74
        assert cv.d[cv.d.stage == "Final"].match_id.nunique() == 19

    def test_finals_vs_playoffs_reading(self, cv):
        assert cv.verify_claim("Shubman Gill performs in finals")["parsed_intent"]["entities"]["stage"] == "Final"
        assert cv.verify_claim("Virat Kohli chokes in the playoffs")["parsed_intent"]["entities"]["stage"] == "Playoffs"
        # "the final" beside another knockout word is the knockouts as a whole
        r = cv.verify_claim("MS Dhoni is clutch in playoffs and finals")
        assert r["parsed_intent"]["entities"]["stage"] == "Playoffs"

    def test_player_baseline_is_same_seasons(self, cv):
        r = cv.verify_claim("MS Dhoni is a big-match player in the playoffs")
        labels = [b["label"] for b in r["comparison_chart"]]
        assert labels[:2] == ["Playoffs", "League stage (same seasons)"]
        assert r["statistics"]["sample_unit"] == "balls"
        assert r["statistics"]["total_n"] >= 300
        assert 250 <= r["statistics"]["covered_n"] < r["statistics"]["total_n"]

    def test_bowler_uses_economy(self, cv):
        r = cv.verify_claim("Jasprit Bumrah delivers in the playoffs")
        assert r["parsed_intent"]["entities"]["role"] == "bowling"
        assert r["primary_metric"]["label"] == "Economy"

    def test_choke_and_thrive_point_opposite_ways(self, cv):
        # DC have won 2 of 11 decided playoff matches against 62% in league games of the same seasons
        choke = cv.verify_claim("Delhi Capitals choke in the playoffs")
        thrive = cv.verify_claim("Delhi Capitals thrive in the playoffs")
        assert choke["primary_metric"]["actual"] < 50
        assert choke["verdict"] in ("CONFIRMED", "PARTIALLY TRUE")
        assert thrive["verdict"] == "BUSTED"

    def test_team_counts_finals(self, cv):
        r = cv.verify_claim("Mumbai Indians win finals")
        finals_won = next(m for m in r["secondary_metrics"] if m["label"] == "Finals won")
        assert finals_won["actual"] == 5
        assert r["statistics"]["sample_unit"] == "matches"

    def test_null_phrasing(self, cv):
        r = cv.verify_claim("MS Dhoni is no different in the playoffs")
        assert r["parsed_intent"]["hypothesis"] == "null"
        _check_schema(r)


class TestFranchise:
    def test_rivalry_is_symmetric(self, cv):
        a = cv.verify_claim("MI dominate CSK")
        b = cv.verify_claim("CSK dominate MI")
        assert a["statistics"]["sample_size"] == b["statistics"]["sample_size"] >= 30
        assert a["primary_metric"]["actual"] + b["primary_metric"]["actual"] == pytest.approx(100, abs=0.2)
        assert a["primary_metric"]["delta"] == pytest.approx(-b["primary_metric"]["delta"], abs=0.2)
        assert a["statistics"]["p_value"] == pytest.approx(b["statistics"]["p_value"], abs=1e-3)
        assert a["parsed_intent"]["entities"]["team"] == "Mumbai Indians"
        assert b["parsed_intent"]["entities"]["team"] == "Chennai Super Kings"

    def test_rivalry_chart_by_era(self, cv):
        r = cv.verify_claim("MI dominate CSK")
        labels = {b["label"] for b in r["comparison_chart"]}
        assert {"2008-12", "2013-17", "2018-22", "2023-26"} <= labels

    def test_team_at_ground(self, cv):
        r = cv.verify_claim("Rajasthan Royals win more at Sawai Mansingh")
        e = r["parsed_intent"]["entities"]
        assert e["split"] == "ground" and "Sawai Mansingh" in e["ground"]
        assert any(b["highlight"] and "Sawai Mansingh" in b["label"] for b in r["comparison_chart"])
        assert r["primary_metric"]["actual"] > r["primary_metric"]["baseline"]

    def test_chasing_at_ground_filters_innings(self, cv):
        r = cv.verify_claim("Mumbai Indians love chasing at the Chinnaswamy")
        assert r["parsed_intent"]["entities"]["ground"] == "M. Chinnaswamy Stadium, Bengaluru"
        assert "chasing" in r["primary_metric"]["label"]

    def test_toss_and_innings_splits(self, cv):
        assert cv.verify_claim("RCB win more when they win the toss")["parsed_intent"]["entities"]["split"] == "toss"
        r = cv.verify_claim("CSK are better defending")
        assert r["parsed_intent"]["entities"]["split"] == "innings"
        assert r["primary_metric"]["label"] == "Win % batting first"

    def test_superlative_needs_top_of_table(self, cv):
        # CSK win more than half their games but GT have the best win rate
        r = cv.verify_claim("Chennai Super Kings are the most successful IPL franchise")
        assert r["verdict"] == "PARTIALLY TRUE"
        rank = next(m for m in r["secondary_metrics"] if m["label"] == "Rank by win %")
        assert rank["actual"] == 2
        assert cv.verify_claim("Punjab Kings are the worst franchise")["verdict"] == "BUSTED"

    def test_team_form_compares_before_and_after(self, cv):
        r = cv.verify_claim("CSK have declined since 2023")
        e = r["parsed_intent"]["entities"]
        assert e["split"] == "era" and e["split_season"] == 2023
        assert r["primary_metric"]["actual"] < r["primary_metric"]["baseline"]
        assert any(not b["highlight"] for b in r["comparison_chart"])      # seasons before the split are shown


class TestPacing:
    def test_slow_starter(self, cv):
        r = cv.verify_claim("KL Rahul is a slow starter")
        e = r["parsed_intent"]["entities"]
        assert e["mode"] == "early" and e["balls"] == 10
        assert r["primary_metric"]["actual"] < r["primary_metric"]["baseline"]
        assert [b["label"] for b in r["comparison_chart"]] == ["Balls 1-10", "Balls 11-20", "Balls 21-30", "Balls 31+"]
        assert r["comparison_chart"][0]["highlight"] and not r["comparison_chart"][-1]["highlight"]

    def test_fast_from_ball_one(self, cv):
        r = cv.verify_claim("Suryakumar Yadav scores fast from ball one")
        assert r["verdict"] == "CONFIRMED"
        assert r["primary_metric"]["actual"] > r["primary_metric"]["baseline"]
        # "fast" here is about scoring, not fast bowling
        assert r["parsed_intent"]["entities"]["bowling_type"] is None

    def test_slow_starter_claim_on_a_fast_starter_is_busted(self, cv):
        assert cv.verify_claim("Suryakumar Yadav is a slow starter")["verdict"] == "BUSTED"

    def test_negated_cue_is_a_no_difference_claim(self, cv):
        # "not a slow starter" says he keeps up, not that he is fast; KL is slightly slower but not clearly
        r = cv.verify_claim("KL Rahul is not a slow starter")
        assert r["verdict"] != "BUSTED"

    def test_explodes_after_n_balls(self, cv):
        r = cv.verify_claim("Jos Buttler explodes after 15 balls")
        e = r["parsed_intent"]["entities"]
        assert e["mode"] == "set" and e["balls"] == 15
        assert "after 15 balls" in r["primary_metric"]["label"]

    def test_early_dismissal(self, cv):
        r = cv.verify_claim("Glenn Maxwell gets out early")
        assert r["parsed_intent"]["entities"]["mode"] == "early_dismissal"
        assert r["primary_metric"]["actual"] > r["primary_metric"]["baseline"]

    def test_against_bowling_filter(self, cv):
        r = cv.verify_claim("KL Rahul is a slow starter against spin")
        assert r["parsed_intent"]["entities"]["bowling_type"] == "Spin"
        assert r["statistics"]["sample_size"] < cv.verify_claim("KL Rahul is a slow starter")["statistics"]["sample_size"]


class TestFormShift:
    def test_kohli_spin_is_judged_against_the_league(self, cv):
        # his strike rate against spin rose, but the league's rose more: the claim is about the gap
        r = cv.verify_claim("Virat Kohli's strike rate against spin improved since 2024")
        e = r["parsed_intent"]["entities"]
        assert e["bowling_type"] == "Spin" and e["split_season"] == 2024 and e["role"] == "batting"
        raw = next(m for m in r["secondary_metrics"] if m["label"].startswith("Strike Rate from"))
        assert raw["actual"] > raw["baseline"]
        assert r["primary_metric"]["actual"] < 0
        assert r["verdict"] in ("BUSTED", "UNPROVEN")

    def test_narine_batting(self, cv):
        r = cv.verify_claim("Sunil Narine's batting improved since 2023")
        e = r["parsed_intent"]["entities"]
        assert e["role"] == "batting" and e["split_season"] == 2023
        assert e["seasons"][0] == 2023
        assert r["verdict"] != "CONFIRMED"
        labels = {m["label"] for m in r["secondary_metrics"]}
        assert any(lab.startswith("True SR") for lab in labels)

    def test_bowler_lower_is_better(self, cv):
        r = cv.verify_claim("Rashid Khan's bowling has got worse since 2023")
        assert r["parsed_intent"]["entities"]["role"] == "bowling"
        assert r["primary_metric"]["actual"] > 0      # economy up against the league
        assert r["verdict"] == "CONFIRMED"

    def test_season_chart_marks_the_split(self, cv):
        r = cv.verify_claim("Rohit Sharma has declined since 2020")
        hl = {b["label"]: b["highlight"] for b in r["comparison_chart"]}
        assert hl.get("2019") is False and hl.get("2021") is True

    def test_negated_form_claim_is_not_the_opposite_claim(self, cv):
        pos = cv.verify_claim("Rohit Sharma has declined since 2020")
        neg = cv.verify_claim("Rohit Sharma hasn't declined since 2020")
        assert pos["primary_metric"]["actual"] == neg["primary_metric"]["actual"]
        _check_schema(neg)


@pytest.mark.parametrize("claim", [
    "Gujarat Lions choke in the playoffs",        # never played a decided knockout: still a valid response
    "Kochi Tuskers Kerala dominate Pune Warriors",
    "Shubman Gill explodes after 30 balls in the final",
])
def test_thin_records_still_fit_schema(cv, claim):
    r = cv.verify_claim(claim)
    assert r["parsed_intent"]["claim_type"] in NEW_TYPES
    assert r["verdict"] in VERDICTS
    assert r["comparison_chart"]


class TestJevIntegration:
    def test_defaults_to_deterministic_without_api_key(self, cv, monkeypatch):
        monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
        monkeypatch.delenv("JEV_API_KEY", raising=False)
        r = cv.verify_claim("Virat Kohli struggles against left-arm spin")
        assert r["parsed_intent"]["router"] == "deterministic"
        assert "sarcastic" not in r["parsed_intent"]

    def test_sarcasm_flips_literal_polarity_when_jev_enabled(self, cv, monkeypatch):
        monkeypatch.setenv("JEV_API_KEY", "test-key")
        import models.jev_router as jr
        monkeypatch.setattr(jr, "route_claim_with_jev", lambda text, types, timeout=2.5: {
            "is_testable_claim": 0.95,
            "claim_type": "player_vs_bowling_type",
            "claim_type_confidence": 0.94,
            "hypothesis": "negative",
            "hypothesis_confidence": 0.91,
            "is_superlative": 0.05,
            "is_sarcastic": 0.92,
        })
        r = cv.verify_claim("Yeah right, Virat Kohli totally loves facing left-arm spin")
        assert r["parsed_intent"]["router"] == "jev"
        assert r["parsed_intent"]["sarcastic"] is True
        assert r["parsed_intent"]["hypothesis"] == "negative"
        assert r["verdict"] in ("CONFIRMED", "PARTIALLY TRUE")

    def test_falls_back_cleanly_when_jev_returns_none(self, cv, monkeypatch):
        monkeypatch.setenv("JEV_API_KEY", "test-key")
        import models.jev_router as jr
        monkeypatch.setattr(jr, "route_claim_with_jev", lambda text, types, timeout=2.5: None)
        r = cv.verify_claim("Suryakumar Yadav scores fast from ball one")
        assert r["parsed_intent"]["router"] == "deterministic"
        assert r["verdict"] == "CONFIRMED"


LR = "left_right_partnership"
HANDS = ["Right-hand", "Left-hand"]


class TestLeftRightPartnership:
    """Pattern 18: balls faced with a left-hander and a right-hander at the crease, against same-hand pairs."""

    @pytest.mark.parametrize("claim", [
        "Left-right batting combinations score faster against spin",
        "Left-right pairs disrupt leg-spin in the middle overs",
        "Left-right combinations reduce dot balls",
        "Left-right partnerships make no difference",
        "LHB-RHB pairs trouble off-spinners",
        "A left-hand right-hand combination is harder to bowl to at Chepauk",
        "Lefty-righty partnerships score faster since 2023",
        "Same-hand partnerships score slower against spin",
    ])
    def test_routes_and_fits_schema(self, cv, claim):
        r = cv.verify_claim(claim)
        assert r["parsed_intent"]["claim_type"] == LR
        assert r["parsed_intent"]["entities"]["partnership"] == "Left-Right vs Same-Hand"
        _check_schema(r)

    @pytest.mark.parametrize("claim,kind", [
        # an idiom for "everywhere", not a batting pair
        ("Kohli hits it left right and centre", None),
        # one batting hand with a bowling style stays the older pattern
        ("Left-handers struggle against off-spin", "batting_hand_vs_bowling_type"),
        # "same" with no pairing word is not a partnership claim
        ("Left-handers and right-handers score at the same rate against spin", None),
    ])
    def test_other_claims_keep_their_route(self, cv, claim, kind):
        got = cv.verify_claim(claim)["parsed_intent"]["claim_type"]
        assert got != LR
        if kind:
            assert got == kind

    def test_named_players_are_not_a_league_claim(self, cv):
        assert cv.classify(cv.parse("Virat Kohli and Rohit Sharma are a great left-right combination")) != LR

    def test_partner_hand_is_joined(self, cv):
        both = cv.bat.batter_hand.isin(HANDS) & cv.bat.non_striker_hand.isin(HANDS)
        assert both.mean() > 0.999
        mixed = (cv.bat.batter_hand != cv.bat.non_striker_hand)[both]
        assert 0.4 < mixed.mean() < 0.6

    def test_score_faster_against_spin(self, cv):
        r = cv.verify_claim("Left-right batting combinations score faster against spin")
        ents = r["parsed_intent"]["entities"]
        assert ents["bowling_type"] == "Spin" and ents["metric"] == "Strike Rate"
        assert r["parsed_intent"]["hypothesis"] == "positive"
        pm = r["primary_metric"]
        assert pm["label"] == "Strike Rate" and pm["actual"] > pm["baseline"]
        assert pm["delta"] / pm["baseline"] < 0.05
        assert r["verdict"] == "PARTIALLY TRUE"
        # a bowling filter with no phase: the chart splits the claim by phase
        assert [b["label"] for b in r["comparison_chart"]] == ["Powerplay", "Middle", "Death"]
        labels = {m["label"] for m in r["secondary_metrics"]}
        assert {"Dot Ball %", "Boundary %", "Dismissals per 100 balls",
                "Same-hand split: Left-Left vs Right-Right Strike Rate"} <= labels

    def test_disrupt_leg_spin_middle_overs(self, cv):
        r = cv.verify_claim("Left-right pairs disrupt leg-spin in the middle overs")
        ents = r["parsed_intent"]["entities"]
        assert ents["bowling_type"] == "Leg-spin" and ents["phase"] == "Middle"
        assert r["parsed_intent"]["hypothesis"] == "positive"
        pm = r["primary_metric"]
        assert pm["actual"] > pm["baseline"]
        assert r["verdict"] in ("CONFIRMED", "PARTIALLY TRUE", "UNPROVEN")
        # a phase filter: the chart splits by bowling style and marks only leg-spin
        chart = {b["label"]: b["highlight"] for b in r["comparison_chart"]}
        assert set(chart) == {"Off-spin", "Leg-spin", "Left-arm Orthodox", "Pace"}
        assert [k for k, v in chart.items() if v] == ["Leg-spin"]

    def test_actual_strike_rate_matches_raw_deliveries(self, cv):
        """The left-right number uses only balls with comparable same-hand observations."""
        from models.common import load_deliveries, load_players
        d = load_deliveries(DEFAULT_DB)
        hand = load_players(DEFAULT_DB).set_index("player_id")["batting_hand"]
        d = d[d.is_batter_ball & (d.phase == "Middle") & (d.bowling_type == "Leg-spin")]
        ns = d.non_striker_id.map(hand)
        known = d.batter_hand.isin(HANDS) & ns.isin(HANDS)
        lr, same = d[known & (d.batter_hand != ns)], d[known & (d.batter_hand == ns)]
        keys = ["phase", "season", "batter_hand", "bowling_type"]
        matches = same.groupby(keys, observed=True).match_id.nunique()
        lr = lr.join(matches[matches >= 2].rename("reference_matches"), on=keys, how="inner")
        r = cv.verify_claim("Left-right pairs disrupt leg-spin in the middle overs")
        assert r["statistics"]["sample_size"] == len(lr)
        assert r["primary_metric"]["actual"] == round(100 * lr.runs_batter.mean(), 1)

    def test_reduce_dot_balls(self, cv):
        r = cv.verify_claim("Left-right combinations reduce dot balls")
        pm = r["primary_metric"]
        assert pm["label"] == "Dot Ball %" and pm["unit"] == "%"
        assert r["chart_metric_label"].startswith("Dot Ball %")
        assert r["parsed_intent"]["hypothesis"] == "positive"     # fewer dots: the batting side gains
        assert r["secondary_metrics"][0]["label"] == "Strike Rate"
        # across every ball the dot-ball gap is well under the 5% floor, so it cannot be confirmed
        assert abs(pm["actual"] - pm["baseline"]) / pm["baseline"] < 0.05
        assert r["verdict"] != "CONFIRMED"

    def test_no_difference(self, cv):
        r = cv.verify_claim("Left-right partnerships make no difference")
        assert r["parsed_intent"]["hypothesis"] == "null"
        # over ~145,000 balls the matched strike-rate gap is about 1% and its 95% range sits inside +/- 5%
        assert r["statistics"]["sample_size"] > 100_000
        assert r["verdict"] == "CONFIRMED"

    def test_negated_claim_is_tested_as_no_difference(self, cv):
        r = cv.verify_claim("Left-right pairs don't disrupt pace bowlers in the powerplay")
        assert r["parsed_intent"]["claim_type"] == LR
        assert r["parsed_intent"]["hypothesis"] == "null"

    def test_same_hand_subject_turns_the_claim_over(self, cv):
        lr = cv.verify_claim("Left-right batting combinations score faster against spin")
        same = cv.verify_claim("Same-hand partnerships score slower against spin")
        assert same["parsed_intent"]["hypothesis"] == "positive"
        assert same["verdict"] == lr["verdict"]
        assert same["primary_metric"] == lr["primary_metric"]

    def test_baseline_is_matched_on_striker_hand(self, cv):
        r = cv.verify_claim("Left-right partnerships make no difference")
        raw = next(m for m in r["secondary_metrics"] if m["label"] == "Strike Rate, unmatched")
        assert raw["actual"] != r["primary_metric"]["actual"]
        assert r["statistics"]["covered_n"] < r["statistics"]["total_n"]
        assert raw["baseline"] != r["primary_metric"]["baseline"]
        assert "striker's own hand" in r["explanation"]

    def test_jev_can_route_here_without_entities(self, cv, monkeypatch):
        claim = "Mixed batting pairs unsettle bowlers"
        assert cv.classify(cv.parse(claim)) is None
        assert cv._jev_entities_ready(LR, cv.parse(claim))
        monkeypatch.setenv("JEV_API_KEY", "test-key")
        import models.jev_router as jr
        monkeypatch.setattr(jr, "route_claim_with_jev", lambda text, types, timeout=2.5: {
            "is_testable_claim": 0.9, "claim_type": LR, "claim_type_confidence": 0.9,
            "hypothesis": "positive", "hypothesis_confidence": 0.5, "is_superlative": 0.0, "is_sarcastic": 0.0,
        })
        r = cv.verify_claim(claim)
        assert r["parsed_intent"]["router"] == "jev"
        assert r["parsed_intent"]["claim_type"] == LR
        _check_schema(r)
