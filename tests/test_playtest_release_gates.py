"""Release gates for deterministic questions, simulator latency, and page handoffs."""

import json
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from threading import Event, Thread
from time import perf_counter
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pytest
from fastapi.testclient import TestClient

from api import compare, main
from api.compare import _compare_rate
from api.db import MANIFEST_PATH, MODEL_DIR
from api.main import app
from models import ball_simulator, season_simulator
from models.claim_verifier import ClaimVerifier
from models.common import connect
from models.season_baselines import season_baseline_responses
from models.season_simulator import SQUAD_SEASONS, SeasonAndImpactSubModel


client = TestClient(app)


@pytest.fixture(scope="module")
def verifier():
    return ClaimVerifier()


@pytest.fixture(scope="module")
def started_client():
    with TestClient(app) as api:
        yield api


@pytest.mark.parametrize("term", [
    "knuckle balls", "googlies", "wrong uns", "slower ones", "inswingers", "arm ball", "with the new ball",
])
def test_archive_guard_agrees_on_both_endpoints(monkeypatch, term):
    def should_not_parse(*args, **kwargs):
        raise AssertionError("The archive guard should run before parsing or remote routing")

    monkeypatch.setattr(ClaimVerifier, "parse", should_not_parse)
    monkeypatch.setattr(main.jev_router, "_decide", should_not_parse)
    for claim in (f"Bumrah {term} economy at the death", f"Best strike rate against {term}"):
        resolution = client.post("/api/jev/route", json={"text": claim}).json()
        assert resolution["route_tab"] == "fact-check"
        assert resolution["route_query"] == {"claim": claim}
        chip = next(c for c in resolution["chips"] if c["key"] == "unsupported_filter")
        assert chip["label"] == "Not in archive"
        assert term in chip["value"]
        desk = client.post("/api/fact-check", json={"claim": claim}).json()
        assert desk["unmatched"] and not desk["supported"]
        assert desk["unsupported_filter"] == term
        assert term in desk["headline"]


@pytest.mark.parametrize(("claim", "metric", "filters"), [
    ("best finishers against wrist spin at Chepauk since 2021", "strike_rate",
     {"phase": "Death", "bowling_type": "Wrist Spin", "ground": "M. A. Chidambaram Stadium, Chennai", "seasons": [2021, None]}),
    ("best left-handed overseas openers against off spin in powerplay since 2021", "strike_rate",
     {"openers": True, "batter_hand": "Left-hand", "batter_country": "Overseas",
      "bowling_type": "Off-spin", "phase": "Powerplay", "seasons": [2021, None]}),
    ("left-arm pacer best death economy since 2020", "economy",
     {"phase": "Death", "bowling_type": "Left-arm Pace", "seasons": [2020, None]}),
])
def test_telegraphic_rankings_keep_filters(claim, metric, filters):
    route = client.post("/api/jev/route", json={"text": claim}).json()
    assert route["route_tab"] == "fact-check"
    assert all(chip["key"] != "unsupported_filter" for chip in route["chips"])
    assert parse_qs(urlsplit(route["target_hash"][1:]).query)["claim"] == [claim]
    desk = client.post("/api/fact-check", json={"claim": claim}).json()
    assert desk["verdict"] == "ANSWER"
    assert desk["leaderboard"]["metric_key"] == metric
    assert desk["leaderboard"]["rows"]
    entities = desk["parsed_intent"]["entities"]
    assert {key: entities[key] for key in filters} == filters


def test_playoff_batting_average_is_runs_per_dismissal():
    claim = "Kohli average in playoffs against left-arm pace"
    route = client.post("/api/jev/route", json={"text": claim}).json()
    assert route["route_tab"] == "fact-check"
    assert route["route_query"] == {"claim": claim}
    response = client.post("/api/fact-check", json={"claim": claim}).json()
    with connect() as db:
        runs, balls, outs = db.execute("""
            SELECT sum(d.runs_batter), count(*) FILTER (WHERE d.is_batter_ball),
                   count(*) FILTER (WHERE d.is_bowler_wicket AND d.player_out_id = d.batter_id)
            FROM deliveries d JOIN match_stages s USING (match_id)
            WHERE d.batter_id = ? AND d.bowling_type = 'Left-arm Pace'
              AND s.is_playoff AND NOT d.is_super_over AND d.innings IN (1, 2)
        """, [response["parsed_intent"]["entities"]["player_id"]]).fetchone()
    assert response["primary_metric"]["label"] == "Batting average"
    assert response["primary_metric"]["actual"] == round(runs / outs, 2)
    assert response["secondary_metrics"][0]["actual"] == round(100 * runs / balls, 1)
    assert "averages" in response["headline"] and "(SR " in response["headline"]


@pytest.mark.parametrize(("url", "location"), [
    ("/fact-check", "/#/fact-check"),
    ("/compare?role=batting", "/#/compare?role=batting"),
    ("/grounds/Wankhede%20Stadium%2C%20Mumbai?name=a%23b", "/#/grounds/Wankhede%20Stadium%2C%20Mumbai?name=a%23b"),
])
def test_direct_spa_redirects_preserve_filters(url, location):
    response = client.get(url, follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["Location"] == location


def test_compare_rates_match_duckdb_rounding():
    assert _compare_rate(4533, 120) == 37.77
    assert _compare_rate(21, 8) == 2.63


@pytest.mark.parametrize("year", ["2026", "2025", "2024"])
def test_cold_season_what_if_reuses_baseline(started_client, monkeypatch, year):
    def unexpected_build(*args, **kwargs):
        raise AssertionError("A what-if should load the persisted baseline")

    monkeypatch.setattr(SeasonAndImpactSubModel, "_build_pair_cache", unexpected_build)
    model = main.registry.get("season")._season_context(year)
    model._override_pairs.cache_clear()
    pair_samples = model._pair_samples
    recomputed = []

    def track_pairs(keys, squads, era):
        recomputed.extend(keys)
        return pair_samples(keys, squads, era)

    monkeypatch.setattr(model, "_pair_samples", track_pairs)
    team = "Mumbai Indians"
    bumrah = "462411b3"
    request = {"squad_season": year, "overrides": {"team": team, "remove_player_id": bumrah}}
    response = started_client.post("/api/simulator/season", json=request)
    assert response.status_code == 200, response.text
    season = response.json()
    assert season["squad_season"] == int(year)
    assert season["runtime_ms"] < 500
    assert season["overrides_applied"]["remove_player_id"] == bumrah
    edited = next(row for row in season["standings"] if row["team"] == team)
    assert bumrah not in {row["player_id"] for row in edited["key_xi"]}
    team_number = model.teams.index(team)
    assert 0 < len(recomputed) < len(model.pairs[season["era"]])
    assert all(team_number in (left, right) for left, right, _ in recomputed)
    assert sum(row["title_prob"] for row in season["standings"]) == pytest.approx(1)
    assert sum(row["playoff_prob"] for row in season["standings"]) == pytest.approx(4)
    baseline = started_client.post("/api/simulator/season", json={"squad_season": year}).json()
    previous = next(row for row in baseline["standings"] if row["team"] == team)
    delta = next(row for row in season["baseline_comparison"] if row["team"] == team)
    assert delta["avg_wins_delta"] == round(edited["avg_wins"] - previous["avg_wins"], 6)


@pytest.mark.parametrize(("year", "team", "player_id"), [
    ("2025", "Royal Challengers Bengaluru", "03806cf8"),
    ("2026", "Mumbai Indians", "462411b3"),
    ("2025", "Mumbai Indians", "462411b3"),
    ("2024", "Mumbai Indians", "462411b3"),
    ("2024", "Kolkata Knight Riders", "9d430b40"),
    ("2022", "Gujarat Titans", "5f547c8b"),
])
def test_top_bowler_removal_lowers_playoff_odds(started_client, year, team, player_id):
    body = {"squad_season": year, "era": "pre_impact_sub" if int(year) < 2023 else "impact_sub"}
    baseline = started_client.post("/api/simulator/season", json=body).json()
    start = perf_counter()
    response = started_client.post("/api/simulator/season", json={
        **body, "overrides": {"team": team, "remove_player_id": player_id},
    })
    elapsed = perf_counter() - start
    assert response.status_code == 200, response.text
    scenario = response.json()
    assert elapsed < .5 and scenario["runtime_ms"] < 500
    assert (scenario["seed"], scenario["n_seasons"]) == (baseline["seed"], baseline["n_seasons"])
    before = next(row for row in baseline["standings"] if row["team"] == team)
    after = next(row for row in scenario["standings"] if row["team"] == team)
    delta = next(row for row in scenario["baseline_comparison"] if row["team"] == team)
    assert delta["playoff_prob_delta"] == round(after["playoff_prob"] - before["playoff_prob"], 6) <= 0
    assert delta["avg_wins_delta"] <= 0


def test_fast_pair_sampler_preserves_delivery_simulation(started_client):
    model = main.registry.get("season")._season_context("2026")
    home, away = list(model.squads.values())[:2]
    tables = []
    for batting, bowling in ((home, away), (away, home)):
        bowlers = tuple(bowling["bowling_options"])
        tables.append(model._tables(tuple(batting["batting_order"]), bowlers, model._plan(bowlers),
                                    home["home_venue"], 2, "impact_sub"))
    outcomes, deliveries, dots = (np.stack([table[i] for table in tables]) for i in range(3))
    hits, credits = tables[0][3:]
    draws = np.stack([season_simulator._draws(seed, 8) for seed in (11, 29)])
    # Force a fifth attempted delivery at the first legal slot on one trajectory.
    draws[0, 0, :, 0, 0] = 0.999999
    targets = np.full(16, 140, dtype=np.int16)
    expected_runs, _, expected_balls, _ = season_simulator._runs_from_ball_tables(
        (outcomes, deliveries, dots, hits, credits), None,
        np.concatenate(list(draws), axis=-1), target=targets, samples_per_group=8,
    )
    runs, balls = season_simulator._sample_pair_innings(
        (outcomes, deliveries, dots, hits, np.asarray(credits)), draws, targets,
    )
    np.testing.assert_array_equal(runs, expected_runs)
    np.testing.assert_array_equal(balls, expected_balls)


BOWLING_PHRASES = [
    ("left-arm pacer", "Left-arm Pace"), ("left arm seamers", "Left-arm Pace"),
    ("left-armer quick", "Left-arm Pace"), ("left arm fast bowler", "Left-arm Pace"),
    ("right-arm pacemen", "Right-arm Pace"), ("right arm medium pacer", "Right-arm Pace"),
    ("right-arm spinner", "Right-arm Spin"), ("offies", "Off-spin"),
    ("leg-spinner", "Leg-spin"), ("left-arm orthodox", "Left-arm Orthodox"),
    ("left arm wrist spinner", "Left-arm Wrist-spin"), ("finger spinners", "Finger Spin"),
    ("chinaman", "Left-arm Wrist-spin"), ("wrist spinner", "Wrist Spin"),
]
SCOPES = [
    ("in the powerplay at Chepauk since 2020", "Powerplay", "M. A. Chidambaram Stadium, Chennai", "Since 2020"),
    ("in the middle overs at Wankhede during the pre-Impact Player era", "Middle", "Wankhede Stadium, Mumbai", "Through 2022"),
    ("at the death at Eden Gardens in the last three seasons", "Death", "Eden Gardens, Kolkata", "2024–2026"),
]


@pytest.mark.parametrize(("style", "scope", "kind"), list(product(BOWLING_PHRASES, SCOPES, ("question", "claim"))))
def test_bowling_language_scope_matrix(verifier, style, scope, kind):
    phrase, bowling = style
    modifiers, phase, ground, seasons = scope
    text = (f"Which {phrase} really has the best economy {modifiers}?" if kind == "question"
            else f"Kohli always struggles against {phrase} {modifiers}.")
    result = verifier.verify_claim(text)
    assert result["parsed_intent"]["claim_type"] == ("leaderboard" if kind == "question" else "player_vs_bowling_type")
    chips = {chip["label"]: chip["value"] for chip in result["applied_filters"]}
    assert chips == {"Bowling": bowling, "Phase": phase, "Ground": ground, "Seasons": seasons}


@pytest.mark.parametrize(("text", "phrase"), [
    ("Which mystery spinner has the best economy in the powerplay?", "mystery spinner"),
    ("Which high-release pacer has the best economy in the powerplay?", "high-release"),
    ("Who has the best economy at Lord's since 2020?", "lord's"),
    ("Who hits most sixes against yorkers?", "yorkers"),
    ("Which uncapped Indian has the highest strike rate?", "uncapped"),
    ("Best death bowler at Wankhede in the Dhoni era", "dhoni era"),
    ("Best death bowler at Wankhede recently", "recently"),
    ("Kohli struggles against mystery spinner in the powerplay", "mystery spinner"),
    ("Kohli struggles against 145+ kph bowlers", "ball speed"),
    ("Kohli struggles against left-arm pacers in the Dhoni era", "dhoni era"),
])
def test_unbound_phrase_is_named(verifier, text, phrase):
    result = verifier.verify_claim(text)
    assert result["parsed_intent"]["claim_type"] == "unsupported"
    assert phrase in result["headline"].lower()


@pytest.mark.parametrize(("period", "expected"), [
    ("during the pre-Impact Player era", "Through 2022"),
    ("before the Impact Player rule", "Through 2022"),
    ("in the Impact Player era", "Since 2023"),
    ("since the Impact Player rule", "Since 2023"),
    ("in the impact sub era", "Since 2023"),
    ("in the past 5 years", "2022–2026"),
    ("this season", "2026"),
    ("last season", "2025"),
    ("in the 2010s", "2010–2019"),
    ("post-2020", "Since 2021"),
])
def test_era_phrases_on_claims_and_questions(verifier, period, expected):
    for text in (f"Best death bowler at Wankhede {period}", f"Kohli struggles against pace {period}"):
        result = verifier.verify_claim(text)
        assert {"label": "Seasons", "value": expected} in result["applied_filters"]


def test_command_and_batch_name_unavailable_cap_status():
    text = "Virat Kohli struggles against uncapped bowlers"
    route = client.post("/api/jev/route", json={"text": text}).json()
    assert route["route_query"]["claim"] == text
    assert any(chip["label"] == "Not in archive" and "cap status" in chip["value"] for chip in route["chips"])
    batch = client.post("/api/fact-check/batch", json={"text": text}).json()
    assert not batch["results"][0]["tested"]
    assert "cap status" in batch["results"][0]["headline"]


@pytest.mark.parametrize(("claim", "term"), [
    ("Bumrah slower balls economy at the death", "slower balls"),
    ("Kohli strike rate against yorkers", "yorkers"),
])
def test_command_preserves_archive_limits_when_rerouting(claim, term):
    response = client.post("/api/jev/route", json={"text": claim})
    assert response.status_code == 200, response.text
    route = response.json()
    assert (route["route_tab"], route["destination"], route["status"]) == ("fact-check", "fact_check", "resolved")
    assert route["route_query"] == {"claim": claim}
    target = urlsplit(route["target_hash"]).fragment
    assert urlsplit(target).path == "/fact-check"
    assert parse_qs(urlsplit(target).query) == {"claim": [claim]}
    assert not route["uncertain"] and not route["alternatives"]
    chip = next(chip for chip in route["chips"] if chip["key"] == "unsupported_filter")
    assert chip["label"] == "Not in archive" and chip["value"].startswith(f"{term} (")
    assert {chip["key"] for chip in route["chips"]} == {"destination", "players", "unsupported_filter"}


def test_command_statsguru_handoff_includes_broadcast_player_name():
    response = client.post("/api/jev/route", json={"text": "Bumrah economy by season"})
    assert response.status_code == 200, response.text
    route = response.json()
    assert route["route_tab"] == "statsguru"
    assert route["route_query"]["player_id"] == "462411b3"
    assert route["route_query"]["player_name"] == "Jasprit Bumrah"


@pytest.mark.parametrize(("claim", "phrase"), [
    ("Kohli helicopter shot strike rate", "helicopter shot"),
    ("Bumrah economy with quicker ones", "quicker ones"),
    ("Best economy with toe crushers at the death", "toe crushers"),
    ("Bumrah change-ups economy in the death overs", "change-ups"),
    ("Bumrah hard lengths economy since 2020", "hard lengths"),
    ("Kohli average against away swingers", "away swingers"),
    ("Bumrah wobble seam economy", "wobble seam"),
    ("Kohli flick shot strike rate", "flick shot"),
    ("Matchup Kohli against bumpers", "bumpers"),
    ("Arshdeep cross-seamers economy", "cross-seamers"),
    ("Bumrah arm ball economy", "arm ball"),
    ("Buttler ramp shot strike rate", "ramp shot"),
    ("Maxwell switch hit strike rate", "switch hit"),
    ("Shami economy on green tops", "green tops"),
    ("Kohli average with dew", "with dew"),
    ("Bumrah round the wicket economy", "round the wicket"),
    ("Kohli average at deep midwicket", "deep midwicket"),
    ("Ashton Turner strike rate on rank turners", "rank turners"),
    ("Rashid zooters economy", "zooters"),
    ("Rohit pull shot strike rate", "pull shot"),
    ("Shami economy when overcast", "overcast"),
    ("Shami scrambled seam economy", "scrambled seam"),
    ("Kohli average on two-paced pitches", "two-paced pitches"),
    ("Bumrah economy against the old ball", "old ball"),
    ("Kohli strike rate with the field spread", "field spread"),
    ("Arshdeep nip-backers economy", "nip-backers"),
    ("Narine economy tossing it up", "tossing it up"),
    ("Kohli strike rate after a dropped catch", "after a dropped catch"),
    ("Bumrah jaffas economy", "jaffas"),
    ("Kohli open stance strike rate", "open stance"),
    ("Ashwin split finger grip economy", "split finger grip"),
    ("Bumrah moonballs economy", "moonballs"),
    ("Kohli paddle sweep strike rate", "paddle sweep"),
    ("Narines mystery balls in powerplay", "mystery balls"),
    ("Ashwin pause in action economy", "pause in action"),
    ("Rohit lofted cover drive strike rate", "lofted cover drive"),
    ("Rashid Khan back-of-the-hand economy", "back-of-the-hand"),
    ("Bumrah slot balls economy", "slot balls"),
    ("Dhoni as captain strike rate in death", "as captain"),
    ("Kohli in day games vs night games", "day games"),
    ("Statsguru Bumrah economy on indigo surfaces", "indigo surfaces"),
    ("Compare Dhoni and Pollard in fog-delayed games", "fog-delayed games"),
    ("Kohli strike rate at Wankhede with a knuckle-cutter", "knuckle-cutter"),
    ("Who scores fastest against wrist spin in the middle overs with a parabola ball?", "parabola ball"),
    ("Bumrah bowls glitterbombs", "glitterbombs"),
    ("Bumrah seam economy", "seam"),
    ("Left-handers struggle against corkscrew deliveries", "corkscrew deliveries"),
])
def test_residual_qualifier_refuses_before_command_routing(monkeypatch, claim, phrase):
    def unexpected(*args, **kwargs):
        pytest.fail("An unsupported archive qualifier reached remote routing")

    monkeypatch.setattr(main.jev_router, "_decide", unexpected)
    route = client.post("/api/jev/route", json={"text": claim}).json()
    assert route["status"] == "resolved" and route["route_tab"] == "fact-check"
    assert route["summary"] == "Unable to test"
    assert route["route_query"] == {"claim": claim}
    assert any(chip["label"] == "Not in archive" and chip["value"].startswith(f"{phrase} (") for chip in route["chips"])
    desk = client.post("/api/fact-check", json={"claim": claim}).json()
    assert desk["unmatched"] and not desk["supported"]
    assert desk["unsupported_filter"] == phrase
    assert f"Cannot filter by '{phrase}'" in desk["headline"]
    assert phrase in desk["explanation"]


def _desk_handoff(claim):
    command = client.post("/api/jev/route", json={"text": claim})
    assert command.status_code == 200, command.text
    route = command.json()
    assert (route["status"], route["route_tab"]) == ("resolved", "fact-check")
    assert route["route_query"] == {"claim": claim}
    result = client.post("/api/fact-check", json=route["route_query"])
    assert result.status_code == 200, result.text
    return route, result.json()


@pytest.mark.parametrize(("claim", "name", "metric"), [
    ("Ashton Turner strike rate at the death", "Ashton Turner", "Strike Rate"),
    ("Matthew Short strike rate in the powerplay", "Matthew Short", "Strike Rate"),
    ("Shami economy at the death", "Mohammed Shami", "Economy"),
    ("Arshdeep economy at the death", "Arshdeep Singh", "Economy"),
    ("Shreyas strike rate in the middle overs", "Shreyas Iyer", "Strike Rate"),
    ("Abhishek strike rate in the powerplay", "Abhishek Sharma", "Strike Rate"),
    ("Faf strike rate in the powerplay", "Faf du Plessis", "Strike Rate"),
    ("de Kock strike rate in the powerplay", "Quinton de Kock", "Strike Rate"),
    ("Ruturaj strike rate in the powerplay", "Ruturaj Gaikwad", "Strike Rate"),
    ("Avesh economy at the death", "Avesh Khan", "Economy"),
    ("Yuvraj strike rate at the death", "Yuvraj Singh", "Strike Rate"),
    ("Cameron Green strike rate at the death", "Cameron Green", "Strike Rate"),
    ("Travis Head strike rate in the powerplay", "Travis Head", "Strike Rate"),
    ("Ronit More economy in the middle overs", "Ronit More", "Economy"),
])
def test_scoped_player_names_resolve_on_desk_and_command(claim, name, metric):
    route, result = _desk_handoff(claim)
    assert [player["display_name"] for player in route["entities"]["players"]] == [name]
    assert not result.get("unmatched")
    assert result["parsed_intent"]["entities"]["display_name"] == name
    assert result["primary_metric"]["label"] == metric


@pytest.mark.parametrize(("claim", "players"), [
    ("green tops", []), ("rank turners", []), ("averages more", []), ("more", []),
    ("More", []), ("green tops economy", []), ("rank turners economy", []),
    ("Kohli strike rate against short balls", ["Virat Kohli"]),
    ("Kohli averages more at Chinnaswamy than at Wankhede", ["Virat Kohli"]),
    ("Arshdeep nip-backers economy", ["Arshdeep Singh"]),
])
def test_qualifier_and_editorial_words_never_add_player_chips(claim, players):
    route = client.post("/api/jev/route", json={"text": claim}).json()
    assert [player["display_name"] for player in route["entities"]["players"]] == players
    assert next((chip["value"] for chip in route["chips"] if chip["key"] == "players"), []) == players


@pytest.mark.parametrize("claim", [
    "Bumrah is the GOAT", "Kohli is the king", "Kohli murders spin", "Bumrah is unbeatable",
    "Kohli rarely gets out", "Rohit starts slowly", "Bumrah picks wickets", "Dhoni is a master",
    "Kohli strikes above 150", "Jane Example strike rate at the death", "Zorgon economy in 2024",
])
def test_unmatched_prose_and_unknown_players_have_no_archive_chip(claim):
    route, result = _desk_handoff(claim)
    assert route["summary"] == "Unable to test"
    assert all(chip["label"] != "Not in archive" for chip in route["chips"])
    assert result["unmatched"] and not result["supported"]
    assert "could not be matched to a testable pattern" in result["headline"]
    assert "unsupported_filter" not in result


@pytest.mark.parametrize(("claim", "label", "actual", "baseline"), [
    ("Kohli averages more at Chinnaswamy than at Wankhede", "Batting average", 41.05, 46.07),
    ("Kohli strikes faster at Chinnaswamy than at Wankhede", "Strike rate", None, None),
    ("Bumrah has a better economy at Chinnaswamy than at Wankhede", "Economy", None, None),
])
def test_two_venue_claim_compares_both_archive_records(claim, label, actual, baseline):
    route, result = _desk_handoff(claim)
    grounds = ["M. Chinnaswamy Stadium, Bengaluru", "Wankhede Stadium, Mumbai"]
    assert route["entities"]["grounds"] == grounds
    assert all(chip["label"] != "Not in archive" for chip in route["chips"])
    assert result["parsed_intent"]["claim_type"] == "player_venue_comparison"
    assert result["verdict"] in {"CONFIRMED", "BUSTED", "UNPROVEN", "SMALL SAMPLE"}
    assert "Chinnaswamy" in result["headline"] and "Wankhede" in result["headline"]
    assert {chip["value"] for chip in result["applied_filters"]} >= set(grounds)
    metric = result["primary_metric"]
    assert metric["label"] == label
    assert metric["actual"] and metric["baseline"]
    if actual is not None:
        assert (metric["actual"], metric["baseline"]) == (actual, baseline)


def test_chaser_is_a_second_innings_comparison_on_both_endpoints():
    claim = "Kohli is a better chaser than Rohit Sharma"
    route, result = _desk_handoff(claim)
    assert route["entities"]["innings"] == 2
    assert result["parsed_intent"]["claim_type"] == "player_comparison"
    assert {"label": "Innings", "value": "Second"} in result["applied_filters"]
    same = client.post("/api/fact-check", json={"claim": "Kohli is better when chasing than Rohit Sharma"}).json()
    assert result["primary_metric"] == same["primary_metric"]


def test_home_and_away_win_rate_uses_the_franchises_home_venues(verifier):
    _, home = _desk_handoff("RCB always lose at home")
    _, away = _desk_handoff("RCB always lose away")
    overall = verifier.verify_claim("RCB always lose")
    assert {"label": "Ground", "value": "M. Chinnaswamy Stadium, Bengaluru"} in home["applied_filters"]
    assert {"label": "Venue scope", "value": "Home"} in home["applied_filters"]
    assert {"label": "Venue scope", "value": "Away"} in away["applied_filters"]
    assert [result["statistics"]["sample_size"] for result in (home, away, overall)] == [96, 184, 280]
    assert "49 of 96" in home["headline"] and "47 losses" in home["headline"]
    assert "94 of 184" in away["headline"] and "90 losses" in away["headline"]


def test_home_claim_fails_closed_without_a_mapping(monkeypatch, verifier):
    from models.claim_verifier import HOME_VENUE_PREFIXES

    monkeypatch.delitem(HOME_VENUE_PREFIXES, "Royal Challengers Bengaluru")
    result = verifier.verify_claim("RCB always lose at home")
    assert result["unmatched"] and result["unsupported_filter"] == "home"


@pytest.mark.parametrize(("claim", "metric", "verdict", "count", "rival"), [
    ("Rohit Sharma has the most sixes at Wankhede", "Sixes", "CONFIRMED", 124, "Kieron Pollard"),
    ("Kohli has the most sixes at Chinnaswamy", "Sixes", "CONFIRMED", 148, "Chris Gayle"),
    ("Kohli has the most sixes at Wankhede", "Sixes", "BUSTED", None, "Rohit Sharma"),
    ("Kohli has the most runs at Chinnaswamy in the powerplay since 2020", "Runs", None, None, None),
    ("Bumrah has the most wickets at Wankhede at the death since 2020", "Wickets", None, None, None),
])
def test_scoped_superlatives_check_counts_and_rank(claim, metric, verdict, count, rival):
    _, result = _desk_handoff(claim)
    assert result["parsed_intent"]["claim_type"] == "player_count_record"
    assert result["primary_metric"]["label"] == metric
    assert result["primary_metric"]["actual"] > 0
    assert result["verdict"] in {"CONFIRMED", "BUSTED"}
    if verdict:
        assert result["verdict"] == verdict
    if count:
        assert result["primary_metric"]["actual"] == count
    if rival:
        assert rival in result["headline"]
    if "since 2020" in claim:
        assert {"label": "Seasons", "value": "Since 2020"} in result["applied_filters"]
        phase = "Death" if metric == "Wickets" else "Powerplay"
        assert {"label": "Phase", "value": phase} in result["applied_filters"]


@pytest.mark.parametrize(("claim", "metric", "value", "season"), [
    ("Ben Cutting strike rate at the death", "Strike Rate", 178.5, None),
    ("Kohli strike rate in 2025", "Strike rate", 144.71, "2025"),
    ("Bumrah economy in 2024", "Economy", 6.48, "2024"),
    ("Kohli average in 2025", "Batting average", 54.75, "2025"),
])
def test_explicit_batting_strike_rate_and_single_season_player_stats(claim, metric, value, season):
    _, result = _desk_handoff(claim)
    assert result["primary_metric"]["label"] == metric
    assert result["primary_metric"]["actual"] == value
    if season:
        assert result["verdict"] == "ANSWER"
        assert {"label": "Seasons", "value": season} in result["applied_filters"]


@pytest.mark.parametrize("claim", [
    *[row["claim"] for row in json.loads((MODEL_DIR / "featured_claims.json").read_text(encoding="utf-8"))["claims"]],
    "Dewald Brevis strike rate in the death overs",
    "Matthew Short strike rate in the powerplay",
    "best batters against wrist spin in middle overs since 2020",
    "best finishers against wrist spin at Chepauk since 2021",
    "best left-handed overseas openers against off spin in powerplay since 2021",
    "Kohli average in playoffs against left-arm pace",
    "left-arm pacer best death economy since 2020",
    "MS Dhoni is a better finisher than Kieron Pollard in the death overs",
    "Left-right combinations score faster against all rounders",
])
def test_residual_qualifier_preserves_supported_archive_claims(claim):
    desk = client.post("/api/fact-check", json={"claim": claim}).json()
    assert desk["parsed_intent"]["claim_type"] != "unsupported", desk["headline"]
    route = client.post("/api/jev/route", json={"text": claim}).json()
    assert not any(chip["key"] == "unsupported_filter" for chip in route["chips"]), route["chips"]


@pytest.mark.parametrize(("query", "tab"), [
    ("Virat Kohli", "players"), ("MI vs CSK", "matches"), ("Wankhede", "grounds"),
    ("War Room", "war-room"), ("Auction", "moneyball"), ("Season Simulator", "simulator"),
    ("Compare Dhoni and Pollard", "compare"), ("Matchup Kohli vs Bumrah", "matchup"),
    ("Statsguru Bumrah death", "statsguru"),
])
def test_residual_qualifier_preserves_command_navigation(query, tab):
    route = client.post("/api/jev/route", json={"text": query}).json()
    assert route["status"] == "resolved" and route["route_tab"] == tab
    assert not any(chip["key"] == "unsupported_filter" for chip in route["chips"])


@pytest.mark.parametrize(("question", "expected", "statsguru"), [
    ("Who has the highest strike rate against Bumrah before 2023?", None, {"vs_bowler_id": "462411b3", "season_to": 2022}),
    ("who scores fastest against wrist spin in the middle overs", None, None),
    ("which overseas batter scores fastest against off spin in the middle overs", None, None),
    ("who scores fastest against spin in middle overs", {"role": "batting", "phase": "Middle", "bowling_category": "Spin"}, {}),
    ("which left-arm pacer has the best death economy since 2020",
     {"role": "bowling", "phase": "Death", "season_from": 2020, "bowling_type": "Left-arm Pace"}, {}),
    ("best death bowler at Wankhede since 2023",
     {"role": "bowling", "phase": "Death", "season_from": 2023, "ground": "Wankhede Stadium, Mumbai"}, {}),
])
def test_desk_compares_only_faithfully_supported_filters(question, expected, statsguru):
    response = client.post("/api/fact-check", json={"claim": question})
    assert response.status_code == 200, response.text
    board = response.json()["leaderboard"]
    assert board["compare_query"] == expected
    if expected is None:
        assert board["compare_ids"] is None
    else:
        assert board["compare_ids"] == [row["id"] for row in board["rows"][:3]]
    if statsguru is None:
        assert board["statsguru_query"] is None
    else:
        assert statsguru.items() <= board["statsguru_query"].items()


def test_every_default_season_forecast_is_precomputed(monkeypatch):
    assert set(season_baseline_responses(MODEL_DIR, MANIFEST_PATH)) == set(SQUAD_SEASONS)
    season_model = SeasonAndImpactSubModel.load()

    def unexpected(*args):
        pytest.fail("A default season forecast attempted to build a match-pair cache")

    monkeypatch.setattr(season_model, "_season_context", unexpected)
    for season in SQUAD_SEASONS:
        forecast = season_model.simulate_season(squad_season=season)
        assert (forecast["squad_season"], forecast["n_seasons"], forecast["era"]) == (int(season), 300, "impact_sub")
        assert sum(row["title_prob"] for row in forecast["standings"]) == pytest.approx(1, abs=.0001)


def test_cold_and_warm_seasons_bypass_the_simulator_lock(started_client):
    locked, release = Event(), Event()

    def hold_simulator():
        with main.registry._call_locks["season"]:
            locked.set()
            release.wait(3)

    holder = Thread(target=hold_simulator)
    holder.start()
    try:
        assert locked.wait(1)
        for season in ("2016", "2018", "2019", "2020", "2026", "2027"):
            for attempt in ("first", "repeat"):
                start = perf_counter()
                squads = started_client.get("/api/simulator/squads", params={"season": season})
                elapsed = perf_counter() - start
                assert squads.status_code == 200, squads.text
                assert elapsed < .050, (season, attempt, "squads", elapsed)
                start = perf_counter()
                forecast = started_client.post("/api/simulator/season", json={"squad_season": season})
                elapsed = perf_counter() - start
                assert forecast.status_code == 200, forecast.text
                assert elapsed < .100, (season, attempt, "forecast", elapsed)
                assert squads.json()["season"] == season
                assert forecast.json()["squad_season"] == int(season)
        assert holder.is_alive()
    finally:
        release.set()
        holder.join()


def test_home_team_and_featured_replay_are_warm(started_client):
    for cached, path in [
        (main.tm.team_detail, "/api/teams/Mumbai Indians"),
        (main._win_curve, "/api/matches/1529281/win-curve"),
    ]:
        hits = cached.cache_info().hits
        start = perf_counter()
        response = started_client.get(path)
        elapsed = perf_counter() - start
        assert response.status_code == 200, response.text
        assert cached.cache_info().hits == hits + 1
        assert elapsed < .3, (path, elapsed)


def test_compare_label_uses_resolved_player_name(verifier):
    result = verifier.verify_claim("MS Dhoni is a better finisher than kieron Pollard in the death overs")
    assert result["verdict"] == "UNPROVEN"
    assert "173.99 vs 171.17" in result["headline"]
    assert "vs Kieron Pollard" in result["headline"]
    assert result["comparator_label"] == "Kieron Pollard"
    assert result["comparison_chart"][1]["label"] == "Kieron Pollard"
    assert {"label": "Compared with", "value": "Kieron Pollard"} in result["applied_filters"]
    assert all(chip["label"] != "Against" for chip in result["applied_filters"])


@pytest.mark.parametrize(("claim", "label", "actual", "baseline", "verdict"), [
    ("Kohli averages more against pace than spin", "Batting average", 36.85, 56.10, "BUSTED"),
    ("Kohli averages more against spin than pace", "Batting average", 56.10, 36.85, "CONFIRMED"),
    ("Kohli has a higher average against pace than against spin", "Batting average", 36.85, 56.10, "BUSTED"),
    ("Kohli scores faster against pace than spin", "Strike Rate", 140.8, 127.5, "CONFIRMED"),
    ("Kohli strikes higher against pace than spin", "Strike Rate", 140.8, 127.5, "CONFIRMED"),
])
def test_style_comparison_honors_the_requested_batting_metric(claim, label, actual, baseline, verdict):
    _, result = _desk_handoff(claim)
    metric = result["primary_metric"]
    assert (metric["label"], metric["actual"], metric["baseline"], result["verdict"]) == (label, actual, baseline, verdict)


@pytest.mark.parametrize(("claim", "label", "actual", "baseline", "verdict"), [
    ("Chahal has a better bowling average than Narine", "Bowling Average", 23.25, 25.42, "CONFIRMED"),
    ("Narine has a better bowling average than Chahal", "Bowling Average", 25.42, 23.25, "BUSTED"),
    ("Chahal takes wickets more often than Narine", "Bowling SR", 17.33, 22.47, "CONFIRMED"),
    ("Bumrah has a better bowling strike rate than Malinga", "Bowling SR", 19.42, 16.63, "BUSTED"),
    ("Jadeja has a better bowling average than Ashwin", "Bowling Average", 30.36, 30.22, "UNPROVEN"),
    ("Chahal averages less with the ball than Narine", "Bowling Average", 23.25, 25.42, "CONFIRMED"),
    ("Chahal has a higher bowling avg than Narine", "Bowling Average", 23.25, 25.42, "BUSTED"),
    ("Narine has a worse bowling average than Chahal", "Bowling Average", 25.42, 23.25, "CONFIRMED"),
    ("Narine averages more with the ball than Chahal", "Bowling Average", 25.42, 23.25, "CONFIRMED"),
    ("Chahal takes wickets faster than Narine", "Bowling SR", 17.33, 22.47, "CONFIRMED"),
    ("Chahal strikes more often with the ball than Narine", "Bowling SR", 17.33, 22.47, "CONFIRMED"),
    ("Chahal has more wickets per ball than Narine", "Bowling SR", 17.33, 22.47, "CONFIRMED"),
    ("Chahal is a more frequent wicket-taker than Narine", "Bowling SR", 17.33, 22.47, "CONFIRMED"),
    ("Bumrah has a lower bowling SR than Malinga", "Bowling SR", 19.42, 16.63, "BUSTED"),
    ("Chahal strikes more often than Narine", "Bowling SR", 17.33, 22.47, "CONFIRMED"),
    ("Chahal dismisses batters more often than Narine", "Bowling SR", 17.33, 22.47, "CONFIRMED"),
    ("Chahal takes a wicket every fewer balls than Narine", "Bowling SR", 17.33, 22.47, "CONFIRMED"),
    ("Narine concedes fewer runs per wicket than Chahal", "Bowling Average", 25.42, 23.25, "BUSTED"),
    ("Narine has a better runs per wicket than Chahal", "Bowling Average", 25.42, 23.25, "BUSTED"),
    ("Narine gives away fewer runs per wicket than Chahal", "Bowling Average", 25.42, 23.25, "BUSTED"),
    ("Does Narine give away fewer runs per wicket than Chahal?", "Bowling Average", 25.42, 23.25, "BUSTED"),
    ("Is Narine giving away fewer runs per wicket than Chahal?", "Bowling Average", 25.42, 23.25, "BUSTED"),
    ("Bumrah averages less than Malinga", "Bowling Average", 23.75, 19.80, "BUSTED"),
    ("Bumrah has a better average than Malinga", "Bowling Average", 23.75, 19.80, "BUSTED"),
    ("Bumrah averages more than Malinga", "Bowling Average", 23.75, 19.80, "CONFIRMED"),
    ("Chahal averages less than Narine", "Bowling Average", 23.25, 25.42, "CONFIRMED"),
])
def test_two_bowler_comparisons_use_requested_archive_metric(claim, label, actual, baseline, verdict):
    _, result = _desk_handoff(claim)
    intent = result["parsed_intent"]
    assert intent["claim_type"] == "player_comparison"
    assert intent["entities"]["role"] == "bowling"
    assert result["verdict"] == verdict
    unit = "runs/wicket" if label == "Bowling Average" else "balls/wicket"
    metric = result["primary_metric"]
    assert (metric["label"], metric["actual"], metric["baseline"], metric["unit"].strip()) == (label, actual, baseline, unit)
    headline_label = label if label == "Bowling SR" else label.lower()
    assert f"{actual:.2f} vs {baseline:.2f} {headline_label} ({unit})" in result["headline"]
    assert result["chart_metric_label"] == label
    assert [(row["label"], row["value"]) for row in result["comparison_chart"]] == [
        (intent["entities"]["display_name"], actual),
        (intent["entities"]["opponent_display_name"], baseline),
    ]
    assert result["comparison_lenses"][0]["primary"] == metric


@pytest.mark.parametrize(("claim", "label", "actual", "baseline", "verdict"), [
    ("Chahal has more wickets than Narine", "Wickets", 233, 207, "CONFIRMED"),
    ("Narine has more wickets than Chahal", "Wickets", 207, 233, "BUSTED"),
    ("Narine has taken more wickets than Chahal", "Wickets", 207, 233, "BUSTED"),
    ("Narine takes fewer wickets than Chahal", "Wickets", 207, 233, "CONFIRMED"),
    ("Chahal is a better wicket-taker than Narine", "Wickets", 233, 207, "CONFIRMED"),
    ("Chahal vs Narine: total wickets", "Wickets", 233, 207, "ANSWER"),
    ("Chahal vs Narine: most wickets", "Wickets", 233, 207, "ANSWER"),
    ("Bumrah has more wickets than Malinga", "Wickets", 187, 170, "CONFIRMED"),
    ("Kohli has scored more runs than Rohit", "Runs", 9336, 7329, "CONFIRMED"),
    ("Rohit has more runs than Kohli", "Runs", 7329, 9336, "BUSTED"),
    ("Kohli outscores Rohit", "Runs", 9336, 7329, "CONFIRMED"),
    ("Gayle has hit more sixes than Rohit", "Sixes", 357, 324, "CONFIRMED"),
    ("Gayle is a better six-hitter than Rohit", "Sixes", 357, 324, "CONFIRMED"),
    ("Rohit hit more fours than Gayle", "Fours", 661, 405, "CONFIRMED"),
    ("Rohit has more boundaries than Gayle", "Boundaries", 985, 762, "CONFIRMED"),
])
def test_two_player_comparisons_use_recorded_counts(claim, label, actual, baseline, verdict):
    _, result = _desk_handoff(claim)
    assert result["parsed_intent"]["claim_type"] == "player_comparison"
    assert result["parsed_intent"]["entities"]["role"] == ("bowling" if label == "Wickets" else "batting")
    assert result["verdict"] == verdict
    metric = result["primary_metric"]
    assert (metric["label"], metric["actual"], metric["baseline"]) == (label, actual, baseline)
    assert [row["value"] for row in result["comparison_chart"]] == [actual, baseline]
    assert f"{actual:,} vs {baseline:,} {label.lower()}" in result["headline"]


@pytest.mark.parametrize("claim", [
    "Kohli has more catches than Rohit",
    "Bumrah has more maidens than Malinga",
    "Kohli has more fifties than Rohit",
    "Kohli has more hundreds than Rohit",
    "Bumrah has more hat-tricks than Malinga",
    "Kohli has more player of the match awards than Rohit",
    "Bumrah has a better dot ball percentage than Malinga",
    "Chahal has more wickets per match than Narine",
    "Kohli has more runs and more catches than Rohit",
    "Kohli strikes more often than Rohit",
])
def test_two_player_comparisons_reject_unavailable_metrics(claim, monkeypatch):
    def unexpected_remote(*args, **kwargs):
        pytest.fail("A two-player comparison must resolve locally")

    monkeypatch.setattr(main.jev_router, "_decide", unexpected_remote)
    _, result = _desk_handoff(claim)
    assert result["unmatched"] and not result["supported"]
    assert result["parsed_intent"]["claim_type"] == "unsupported"
    assert result["primary_metric"] is None
    assert not result["comparison_chart"]
    assert "Unable to test" in result["headline"]


@pytest.mark.parametrize(("claim", "label", "style"), [
    ("Kohli strike rate against spin", "Strike Rate", "Spin"),
    ("SKY average against pace", "Batting average", "Pace"),
    ("Bumrah economy against pace", "Economy", "Pace"),
])
def test_style_queries_route_directly_to_desk(claim, label, style, monkeypatch):
    def unexpected_remote(*args, **kwargs):
        pytest.fail("An explicit player and bowling style must resolve locally")

    monkeypatch.setattr(main.jev_router, "_decide", unexpected_remote)
    monkeypatch.setattr(main.jev_router, "jev_enabled", lambda: False)
    _, result = _desk_handoff(claim)
    assert result["primary_metric"]["label"] == label
    assert {"label": "Bowling", "value": style} in result["applied_filters"]


def test_pollard_spin_struggle_is_busted_by_scoring_evidence(monkeypatch):
    monkeypatch.setattr(main.jev_router, "jev_enabled", lambda: False)
    _, result = _desk_handoff("Pollard struggles against spin")
    assert result["verdict"] == "BUSTED"
    assert result["primary_metric"]["delta"] == 23.0
    assert "23.0 SR above peer par" in result["verdict_line"]


@pytest.mark.parametrize("claim", [
    "Gayle has a better batting strike rate than Rohit",
    "Gayle has a higher SR than Rohit",
    "Gayle scores faster than Rohit",
    "Gayle strikes faster than Rohit",
])
def test_explicit_batting_strike_rate_comparisons_use_the_archive_rate(claim):
    _, result = _desk_handoff(claim)
    assert result["parsed_intent"]["entities"]["role"] == "batting"
    assert result["verdict"] == "CONFIRMED"
    metric = result["primary_metric"]
    assert (metric["label"], metric["actual"], metric["baseline"]) == ("Strike Rate", 148.96, 132.92)


@pytest.mark.parametrize("claim", [
    "Bumrah has a better economy than Malinga",
    "Bumrah concedes fewer runs per over than Malinga",
    "Bumrah gives away fewer runs per over than Malinga",
    "Bumrah is a tighter bowler than Malinga",
    "Bumrah is more restrictive than Malinga",
    "Bumrah is more economical than Malinga",
    "Bumrah has lower rpo than Malinga",
    "Bumrah has lower econ than Malinga",
])
def test_explicit_economy_comparisons_use_spaced_rpo(claim):
    _, result = _desk_handoff(claim)
    metric = result["primary_metric"]
    assert (metric["label"], metric["actual"], metric["baseline"], metric["unit"]) == ("Economy", 7.34, 7.14, " rpo")
    assert "7.34 vs 7.14 rpo" in result["headline"]


@pytest.mark.parametrize(("quality", "verdict"), [("more economical", "CONFIRMED"), ("less economical", "BUSTED")])
def test_economical_claims_follow_the_comparative_direction(quality, verdict):
    _, result = _desk_handoff(f"Narine is {quality} than Chahal")
    assert result["primary_metric"]["actual"] < result["primary_metric"]["baseline"]
    assert result["verdict"] == verdict


@pytest.mark.parametrize(("claim", "actual", "baseline"), [
    ("Kohli averages more in the powerplay than in the death overs", 45.75, 26.22),
    ("Kohli averages more when chasing than defending", 42.89, 38.46),
    ("Kohli averages more at home than away", 41.05, 40.05),
    ("Kohli has a higher batting average than Rohit Sharma", 40.42, 29.91),
    ("Kohli has a better average than Rohit Sharma", 40.42, 29.91),
    ("Kohli has more runs per dismissal than Rohit Sharma", 40.42, 29.91),
    ("Kohli has a higher batting average at Chinnaswamy than at Wankhede", 41.05, 46.07),
])
def test_batting_average_comparisons_keep_both_requested_scopes(claim, actual, baseline):
    _, result = _desk_handoff(claim)
    metric = result["primary_metric"]
    assert (metric["label"], metric["actual"], metric["baseline"]) == ("Batting average", actual, baseline)


@pytest.mark.parametrize(("claim", "style", "economy"), [
    ("Jadeja economy with left-arm spin", "Left-arm Spin", 7.71),
    ("Chahal leg-spin economy", "Leg-spin", 8.05),
    ("Chahal economy with the leg-break", "Leg-spin", 8.05),
    ("Chahal economy with legbreak", "Leg-spin", 8.05),
    ("Rashid Khan economy bowling leg-spin", "Leg-spin", 7.28),
    ("Ashwin off-spin economy", "Off-spin", 7.20),
    ("Ashwin economy with the off-break", "Off-spin", 7.20),
    ("Ashwin economy with offbreak", "Off-spin", 7.20),
    ("Bumrah pace economy", "Pace", 7.34),
    ("Jadeja with left-arm spin", "Left-arm Spin", 7.71),
    ("Bumrah leg-spin economy", "Leg-spin", None),
])
def test_own_style_uses_bowling_economy_on_desk_and_command(claim, style, economy):
    route, result = _desk_handoff(claim)
    assert (route["entities"]["bowling_type"] or route["entities"]["bowling_category"]) == style
    assert all(chip["key"] != "unsupported_filter" for chip in route["chips"])
    assert result["parsed_intent"]["entities"]["role"] == "bowling"
    assert {"label": "Bowling", "value": style} in result["applied_filters"]
    assert style.lower() in result["headline"]
    metric = result["primary_metric"]
    assert (metric["label"], metric["actual"]) == ("Economy", economy)
    assert metric["baseline"] > 0
    if economy is None:
        assert result["verdict"] == "SMALL SAMPLE"
        assert result["statistics"]["sample_size"] == 0
        assert "no recorded legal balls" in result["headline"]
    else:
        assert result["verdict"] == "ANSWER"
        assert result["statistics"]["sample_size"] > 0


def test_dated_season_what_if_reaches_the_same_2025_squads_from_command_and_prompt(started_client, monkeypatch):
    def no_remote(*args, **kwargs):
        pytest.fail("An explicit franchise what-if should resolve locally")

    monkeypatch.setattr(main.jev_router, "_decide", no_remote)
    what_if = "2025 RCB without Hazlewood"
    team, removed = "Royal Challengers Bengaluru", "03806cf8"
    route = started_client.post("/api/jev/route", json={"text": what_if}).json()
    assert (route["status"], route["route_tab"]) == ("resolved", "simulator")
    assert {"mode": "season", "squad_season": "2025", "whatif": what_if}.items() <= route["route_query"].items()
    assert parse_qs(urlsplit(route["target_hash"][1:]).query)["squad_season"] == ["2025"]
    parsed = started_client.post("/api/jev/scenario", json={"text": what_if, "context": {"page": "season"}}).json()
    assert (parsed["status"], parsed["action"], parsed["squad_season"]) == ("resolved", "season_whatif", "2025")
    for draft in (route["route_query"], parsed["draft"]):
        assert (draft["team"], draft["remove_player_id"], draft["squad_season"]) == (team, removed, "2025")
        response = started_client.post("/api/simulator/season", json={
            "squad_season": draft["squad_season"], "era": "impact_sub",
            "overrides": {field: draft[field] for field in ("team", "remove_player_id")},
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["squad_season"] == 2025
        assert result["overrides_applied"]["replacement_player_name"] == "Nuwan Thushara"
        delta = next(row for row in result["baseline_comparison"] if row["team"] == team)
        assert round(100 * delta["title_prob_delta"], 1) == -1.7
    undated = "What if RCB lose Hazlewood?"
    route = started_client.post("/api/jev/route", json={"text": undated}).json()
    assert route["route_tab"] == "simulator"
    assert route["route_query"]["mode"] == "season"
    assert route["route_query"]["whatif"] == undated
    assert "squad_season" not in route["route_query"]


def test_undated_season_what_if_can_run_in_the_selected_squad_season(started_client):
    response = started_client.post("/api/jev/scenario", json={
        "text": "What if Mumbai Indians lose Jasprit Bumrah?", "context": {"page": "season"},
    })
    assert response.status_code == 200, response.text
    scenario = response.json()
    assert (scenario["status"], scenario["action"]) == ("resolved", "season_whatif")
    assert "squad_season" not in scenario
    draft = scenario["draft"]
    assert (draft["team"], draft["remove_player_id"]) == ("Mumbai Indians", "462411b3")
    response = started_client.post("/api/simulator/season", json={
        "squad_season": "2026", "era": "impact_sub",
        "overrides": {field: draft[field] for field in ("team", "remove_player_id")},
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["squad_season"] == 2026
    assert result["overrides_applied"]["removed_player_name"] == "Jasprit Bumrah"


@pytest.mark.parametrize(("player", "team"), [
    ("Arshdeep Singh", "Punjab Kings"),
    ("Mohammed Shami", "Lucknow Super Giants"),
    ("Rishabh Pant", "Lucknow Super Giants"),
    ("Kieron Pollard", "Mumbai Indians"),
])
def test_command_player_search_uses_2026_squad_or_latest_playing_team(player, team):
    response = client.get("/api/search", params={"q": player, "limit": 1})
    assert response.status_code == 200, response.text
    result, = response.json()["players"]
    assert (result["display_name"], result["latest_team"]) == (player, team)


def test_ground_and_team_do_not_turn_rhetorical_praise_into_a_filter():
    route, result = _desk_handoff("CSK are unbeatable at Chepauk")
    assert route["summary"] == "Unable to test"
    assert all(chip["key"] != "unsupported_filter" for chip in route["chips"])
    assert result["unmatched"] and "unsupported_filter" not in result
    assert result["headline"] == "This claim could not be matched to a testable pattern."


def test_finisher_comparison_defaults_only_unspecified_phase_to_death():
    route, result = _desk_handoff("Dhoni is a better finisher than Pollard")
    assert route["entities"]["phase"] == "Death"
    assert {"label": "Phase", "value": "Death"} in result["applied_filters"]
    _, explicit = _desk_handoff("Dhoni is a better finisher than Pollard in the death overs")
    assert result["primary_metric"] == explicit["primary_metric"]
    _, middle = _desk_handoff("Dhoni is a better finisher than Pollard in the middle overs")
    assert {"label": "Phase", "value": "Middle"} in middle["applied_filters"]
    route, powerplay = _desk_handoff("Dhoni is a better finisher than Pollard in the opening overs")
    assert route["entities"]["phase"] == "Powerplay"
    assert {"label": "Phase", "value": "Powerplay"} in powerplay["applied_filters"]


@pytest.mark.parametrize(("claim", "label", "value"), [
    ("Kohli strike rate", "Strike rate", 134.80),
    ("Bumrah economy", "Economy", 7.34),
])
def test_unscoped_player_questions_report_ipl_career_rates(claim, label, value):
    _, result = _desk_handoff(claim)
    assert result["verdict"] == "ANSWER"
    assert result["primary_metric"]["label"] == label
    assert result["primary_metric"]["actual"] == value
    assert not result["applied_filters"]


def test_dismissal_leader_uses_integer_counts(verifier):
    result = verifier.verify_claim("who has dismissed virat kohli the most")
    assert "Sandeep Sharma" in result["headline"]
    assert "7 dismissals" in result["headline"]
    assert "7.0 dismissals" not in result["headline"]


def test_short_style_question_defaults_to_economy(verifier):
    result = verifier.verify_claim("best left-arm seamer in the powerplay")
    assert result["leaderboard"]["metric_key"] == "economy"
    assert {"label": "Bowling", "value": "Left-arm Pace"} in result["applied_filters"]


def test_compare_peer_scope_respects_ground_phase_and_season():
    ids = "4a8a2e3b,a757b0d8,ba607b88,740742ef"
    scope = {"ground": "Wankhede Stadium, Mumbai", "phase": "Death", "season_from": 2018, "season_to": 2023}
    response = client.get("/api/players/compare", params={"ids": ids, "role": "batting", **scope})
    assert response.status_code == 200, response.text
    compare = response.json()
    assert list(player["player"]["player_id"] for player in compare["players"]) == ids.split(",")
    assert scope.items() <= compare["filters"].items()
    dhoni = compare["players"][0]
    death = next(row for row in dhoni["by_phase"] if row["phase"] == "Death")
    assert death["balls"] == dhoni["batting_summary"]["balls"] == death["peer_covered_balls"] == 69
    assert death["peer_sr"] == pytest.approx(167.31)
    right_arm = next(row for row in dhoni["by_bowling_type"] if row["bowling_type"] == "Right-arm Pace")
    assert right_arm["peer_covered_balls"] == 46
    assert right_arm["peer_sr"] == pytest.approx(167.28)


def test_parallel_compare_requests_share_one_phase_response(started_client, monkeypatch):
    builds = []
    build = compare.compare
    scope = {
        "ids": "740742ef,4a8a2e3b,a757b0d8", "role": "batting", "ground": "Wankhede Stadium, Mumbai",
        "phase": "Death", "innings": 1, "season_from": 2021, "season_to": 2022,
    }

    def count_builds(players, role, filters):
        builds.append(filters)
        return build(players, role, filters)

    def request(params):
        response = started_client.get("/api/players/compare", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    monkeypatch.setattr(compare, "compare", count_builds)
    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(request, [scope] * 4))
    assert len(builds) == 1
    assert responses[1:] == responses[:1] * 3
    assert request(scope) == responses[0]
    assert len(builds) == 1
    other = request(scope | {"phase": "Powerplay"})
    assert len(builds) == 2
    assert other["players"][0]["by_season"] != responses[0]["players"][0]["by_season"]


@pytest.mark.parametrize(("role", "extra"), [
    ("batting", {"ground": "Wankhede Stadium, Mumbai", "innings": 2}),
    ("overall", {"ground": "Wankhede Stadium, Mumbai", "innings": 2}),
    ("batting", {"bowling_category": "Spin"}),
    ("bowling", {"bowling_type": "Left-arm Pace"}),
])
def test_compare_keeps_delivery_totals_distinct_from_dna_and_mvp(started_client, role, extra):
    players = "4a8a2e3b,a757b0d8" if role != "bowling" else "ba607b88,462411b3"
    base = {"ids": players, "role": role, "phase": "Death", "season_from": 2023}
    unfiltered = started_client.get("/api/players/compare", params=base)
    assert unfiltered.status_code == 200, unfiltered.text
    start = perf_counter()
    scoped = started_client.get("/api/players/compare", params=base | extra)
    elapsed = perf_counter() - start
    assert scoped.status_code == 200, scoped.text
    assert elapsed < 1, (role, extra, elapsed)
    assert extra.items() <= scoped.json()["filters"].items()
    splits = scoped.json()["players"]
    career = unfiltered.json()["players"]
    assert any(split["batting_summary"] != broad["batting_summary"] or split["bowling_summary"] != broad["bowling_summary"]
               for split, broad in zip(splits, career, strict=True))
    for split, broad in zip(splits, career, strict=True):
        for field in ("dna", "dna_values", "mvp"):
            assert split[field] == broad[field]


def test_war_room_wide_commentary_matches_delivery_chip(monkeypatch):
    def sample(*args, capture_state=False, **kwargs):
        def wide(runs, score):
            return ball_simulator._Delivery(
                over=19, bowler=0, striker=0, partner=1, legal_balls=114, legal=False, wide=True,
                no_ball=False, free_hit=False, bat_runs=0, charged_extras=runs, byes=0, dismissed=None,
                credited_wicket=False, score=score, wickets=0,
            )

        events = [wide(1, 151), wide(3, 154)]
        return (events, 1, 0) if capture_state else events

    monkeypatch.setattr(ball_simulator, "_sample_matchday_innings", sample)
    response = client.post("/api/tactics/simulate-over", json={
        "innings": 1, "over": 19, "runs": 150, "wickets": 0, "venue_canonical": "Wankhede Stadium, Mumbai",
        "striker_id": "ba607b88", "non_striker_id": "4a8a2e3b", "bowler_id": "462411b3", "n_sims": 10,
    })
    assert response.status_code == 200, response.text
    balls = response.json()["balls"]
    assert [ball["outcome"] for ball in balls] == ["WD", "WD"]
    assert balls[0]["commentary"].endswith(", 1 wide.")
    assert balls[1]["commentary"].endswith(", 3 wides.")


def test_season_save_advance_stops_before_users_fixture():
    response = client.post("/api/simulator/season/save/init", json={"seed": 23})
    assert response.status_code == 200, response.text
    save = response.json()
    first = save["fixtures"][0]
    team = next(row["team"] for row in save["standings"] if row["team"] not in {first["home"], first["away"]})
    index = next(i for i, row in enumerate(save["fixtures"]) if team in {row["home"], row["away"]})
    request = {"until_user_fixture": True, "focus_team": team}
    response = client.post("/api/simulator/season/save/advance", json={"save": save, **request})
    assert response.status_code == 200, response.text
    stopped = response.json()
    assert stopped["next_fixture_index"] == len(stopped["completed_fixtures"]) == index
    response = client.post("/api/simulator/season/save/advance", json={"save": stopped, **request})
    assert response.status_code == 200, response.text
    assert response.json() == stopped
