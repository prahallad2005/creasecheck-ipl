"""Contracts and representative IPL queries for the resolver and Jev decision layer."""

from __future__ import annotations

import json
from threading import Event
from time import perf_counter
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import requests

from api import statsguru
from api.queries import Filters
from models import jev_router as jev
from models.entity_resolver import extract_entities

BUMRAH = "462411b3"
KOHLI = "ba607b88"
SKY = "271f83cd"
BHUVI = "2e81a32d"
CHEPAUK = "M. A. Chidambaram Stadium, Chennai"
WANKHEDE = "Wankhede Stadium, Mumbai"
MI = "Mumbai Indians"
CSK = "Chennai Super Kings"
RCB = "Royal Challengers Bengaluru"


@pytest.fixture(autouse=True)
def offline_by_default(monkeypatch):
    for env in ("TYPESAFE_API_KEY", "JEV_API_KEY", "JEV_BASE_URL", "JEV_MODEL"):
        monkeypatch.delenv(env, raising=False)
    jev._CACHE.clear()

    def forbidden(*args, **kwargs):
        raise AssertionError("An offline request must never reach requests.Session.post")

    monkeypatch.setattr(requests.Session, "post", forbidden)
    yield
    jev._CACHE.clear()


def assert_rules(decision, reason="no_api_key"):
    assert decision["source"] == "rules"
    assert decision["reason"] == reason
    assert decision["schema_version"] == "jev-v2"
    assert decision["cache_hit"] is False
    assert decision["model_returned"] is None
    assert decision["token_usage"] is None
    assert decision["applied_fields"] == []
    assert decision["answers"] == []


def assert_hash(target, tab, values=None):
    assert target.startswith("#/")
    url = urlsplit(target[1:])
    assert url.path.split("/")[1] == tab
    if values:
        params = {key: value[0] for key, value in parse_qs(url.query).items()}
        assert params.items() >= {key: str(value) for key, value in values.items()}.items()
    return url


def test_live_schema_noul_choice_and_score(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    monkeypatch.setenv("JEV_API_KEY", "ignored-fallback-key")
    monkeypatch.setenv("JEV_BASE_URL", "https://example.test/v1/systemone")
    monkeypatch.setenv("JEV_MODEL", "jev-test")
    calls = mock_jev(monkeypatch, {
        "is_testable_claim": 0.93, "is_sarcastic": 0.92, "is_superlative": 0.12,
        "claim_type": ("player_innings_split", 0.91, {"player_innings_split": 0.82, "unsupported": 0.18}),
        "hypothesis": "negative", "wording_strength": 3.45,
    })
    claim = "Brilliant at chasing, if the target is 40."
    result = jev.route_claim_with_jev(claim, ["player_innings_split"])
    assert jev.jev_enabled() is True
    assert len(calls) == 1
    _, url, request = calls[0]
    assert url == "https://example.test/v1/systemone"
    assert request["headers"] == {"Authorization": "Bearer test-key"}
    assert request["timeout"] == (0.6, 1.5)
    assert request["allow_redirects"] is False
    batch = request["json"]
    assert batch["state"] == claim
    assert batch["model"] == "jev-test"
    questions = batch["questions"]
    assert all("options" not in question for question in questions.values())
    assert set(questions["claim_type"]["criteria"]) == {"player_innings_split", "unsupported"}
    assert set(questions["hypothesis"]["criteria"]) == {"positive", "negative", "null"}
    assert set(questions["wording_strength"]["levels"]) == {"1", "5"}
    assert set(questions["is_testable_claim"]) == {"type", "instructions"}
    assert {key: value for key, value in result.items() if key != "decision"} == {
        "is_testable_claim": 0.93, "is_sarcastic": 0.92, "is_superlative": 0.12,
        "claim_type": "player_innings_split", "claim_type_confidence": 0.91,
        "hypothesis": "negative", "hypothesis_confidence": 0.95,
    }
    decision = result["decision"]
    assert decision["source"] == "jev"
    assert decision["model_requested"] == "jev-test"
    assert decision["model_returned"] == "jev-test-2026"
    assert decision["token_usage"] == {"input_tokens": 23, "output_tokens": 16}
    assert decision["question_count"] == 6
    answers = {answer["name"]: answer for answer in decision["answers"]}
    assert answers["claim_type"]["probabilities"] == {"player_innings_split": 0.82, "unsupported": 0.18}
    assert answers["claim_type"]["confidence"] == 0.91
    assert "confidence" not in answers["is_testable_claim"]
    assert answers["wording_strength"] == {
        "name": "wording_strength", "label": "Wording strength", "type": "score",
        "score": 3.45, "confidence": 0.81,
    }


def mock_jev(monkeypatch, values=None, *, fault=None):
    calls = []

    def post(session, url, **request):
        calls.append((session, url, request))
        if fault == "timeout":
            raise requests.Timeout("test deadline")
        answers = {}
        for name, question in request["json"]["questions"].items():
            kind = question["type"]
            choice = (values or {}).get(name)
            if kind == "choice":
                if isinstance(choice, tuple):
                    selected, confidence, probabilities = choice
                else:
                    selected = choice or next(iter(question["criteria"]))
                    confidence = 0.95
                    probabilities = {option: float(option == selected) for option in question["criteria"]}
                answers[name] = {"type": kind, "choice": selected, "confidence": confidence,
                                 "probabilities": probabilities}
            elif kind == "noul":
                answers[name] = {"type": kind, "noul": 0.9 if choice is None else choice}
            else:
                answers[name] = {"type": kind, "score": 3.0 if choice is None else choice, "confidence": 0.81}
        body = {"answers": answers, "model": request["json"]["model"] + "-2026",
                "usage": {"input_tokens": 23, "output_tokens": 16}}
        if callable(fault):
            fault(body)
        response = requests.Response()
        response.url = url
        response.status_code = 500 if fault == "500" else 200
        response._content = b"<!not JSON>" if fault == "json" else json.dumps(body).encode()
        return response

    monkeypatch.setattr(requests.Session, "post", post)
    return calls


def test_zero_outbound_across_all_surfaces():
    assert jev.jev_enabled() is False
    assert jev.route_claim_with_jev("Kohli always struggles against spin", ["player_vs_bowling_type"]) is None
    for result in (
        jev.route_command("Compare Kohli and Bumrah"),
        jev.compile_statsguru_query("Most runs at Chepauk"),
        jev.parse_scenario("Cheapest Bumrah twin under 8 Cr"),
        jev.triage_transcript_with_jev(["Bumrah always takes wickets at the death"]),
    ):
        assert_rules(result["decision"])


@pytest.mark.parametrize(("fault", "reason"), [
    ("timeout", "timeout_fallback"),
    ("500", "http_error_fallback"),
    ("json", "invalid_response_fallback"),
    (lambda body: body["answers"].pop("lens"), "invalid_response_fallback"),
    (lambda body: body["answers"]["destination"].pop("probabilities"), "invalid_response_fallback"),
    (lambda body: body["answers"]["destination"]["probabilities"].pop("moneyball_board"), "invalid_response_fallback"),
    (lambda body: body["answers"]["destination"].update(choice="elsewhere"), "invalid_response_fallback"),
    (lambda body: body["answers"]["destination"].update(confidence="0.9"), "invalid_response_fallback"),
    (lambda body: body["answers"]["is_question_or_claim"].update(noul=True), "invalid_response_fallback"),
    (lambda body: body["answers"]["is_question_or_claim"].update(noul=1.1), "invalid_response_fallback"),
    (lambda body: body.update(usage=[]), "invalid_response_fallback"),
])
def test_failed_response_falls_back_atomically_and_retries(monkeypatch, fault, reason):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    calls = mock_jev(monkeypatch, fault=fault)
    for _ in range(2):
        result = jev.route_command("Compare SKY and Kohli")
        assert result["destination"] == "compare"
        assert all(chip["confidence"] is None for chip in result["chips"])
        assert result["alternatives"] == []
        assert_rules(result["decision"], reason)
    assert len(calls) == 2
    assert not jev._CACHE
    calls = mock_jev(monkeypatch, {"destination": "compare", "lens": "unspecified"})
    recovered = jev.route_command("Compare SKY and Kohli")
    assert recovered["decision"]["source"] == "jev"
    assert recovered["decision"]["cache_hit"] is False
    assert len(calls) == 1


def test_invalid_score_rejects_legacy_claim_batch(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "secret")
    calls = mock_jev(monkeypatch, {"wording_strength": 7})
    assert jev.route_claim_with_jev("Bumrah is the best death bowler", ["bowler_in_phase"]) is None
    assert len(calls) == 1
    assert not jev._CACHE


def test_caller_deadline_bounds_a_slow_transport(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    release = Event()
    started = Event()
    finished = Event()

    def slow_post(*args, **kwargs):
        started.set()
        release.wait(5)
        finished.set()
        raise requests.Timeout

    monkeypatch.setattr(requests.Session, "post", slow_post)
    start = perf_counter()
    try:
        result = jev.triage_transcript_with_jev(["Kohli always scores more when chasing"], timeout=0.12)
        assert started.is_set()
        assert perf_counter() - start < 1.5
        assert_rules(result["decision"], "timeout_fallback")
        assert not jev._CACHE
    finally:
        release.set()
        if started.is_set():
            assert finished.wait(1)


def test_cache_partitions_context_model_and_task(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "secret")
    calls = mock_jev(monkeypatch, {"destination": "compare", "lens": "unspecified", "action": "unsupported"})
    first = jev.route_command("Compare SKY and Kohli", {"a": 1, "b": 2})
    first["decision"]["answers"][0]["confidence"] = 0
    cached = jev.route_command(" Compare SKY  and Kohli ", {"b": 2, "a": 1})
    assert cached["decision"]["cache_hit"] is True
    assert cached["decision"]["answers"][0]["confidence"] == 0.95
    assert len(calls) == 1
    assert not jev.route_command("Compare SKY and Kohli", {"a": 2})["decision"]["cache_hit"]
    assert not jev.parse_scenario("Compare SKY and Kohli", {"a": 1, "b": 2})["decision"]["cache_hit"]
    monkeypatch.setenv("JEV_MODEL", "jev-new")
    assert not jev.route_command("Compare SKY and Kohli", {"a": 1, "b": 2})["decision"]["cache_hit"]
    assert len(calls) == 4
    assert all(session is calls[0][0] for session, _, _ in calls)
    monkeypatch.delenv("TYPESAFE_API_KEY")
    assert_rules(jev.route_command("Compare SKY and Kohli", {"a": 1, "b": 2})["decision"])


def test_cache_ttl_and_lru_capacity(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    calls = mock_jev(monkeypatch)
    now = [100.0]
    monkeypatch.setattr(jev, "monotonic", lambda: now[0])
    questions = {"test": {"type": "noul", "instructions": "Is this testable?"}}

    def decision(i):
        return jev._decide("test-cache", str(i), questions)

    for i in range(256):
        assert not decision(i)["cache_hit"]
    assert decision(0)["cache_hit"]
    assert not decision(256)["cache_hit"]
    assert decision(0)["cache_hit"]
    assert not decision(1)["cache_hit"]
    assert len(jev._CACHE) == 256
    now[0] += 599.99
    assert decision(0)["cache_hit"]
    now[0] += 0.01
    assert not decision(0)["cache_hit"]
    assert len(calls) == 259


def test_exact_entity_bypasses_live_jev(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "secret")
    for text, destination in (("Bumrah", "entity_player"), ("Chepauk", "entity_ground"), ("MI", "entity_team")):
        result = jev.route_command(text)
        assert result["destination"] == destination
        assert_rules(result["decision"], "exact_entity")


def test_live_command_exposes_close_alternative_and_lens(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    probabilities = dict.fromkeys(jev.DESTINATIONS, 0.0)
    probabilities.update(moneyball_board=0.56, moneyball_auction=0.44)
    calls = mock_jev(monkeypatch, {
        "destination": ("moneyball_board", 0.92, probabilities), "lens": "1yr", "is_question_or_claim": 0.88,
    })
    result = jev.route_command("Auction valuations for next year")
    assert len(calls) == 1
    assert result["status"] == "clarify"
    assert result["destination"] == "moneyball_board"
    assert result["chips"][0]["confidence"] == 0.92
    assert result["chips"][0]["uncertain"] is True
    assert result["decision"]["applied_fields"] == ["destination", "lens"]
    assert result["route_query"]["lens"] == "1yr"
    assert result["alternatives"][0]["destination"] == "moneyball_auction"
    assert result["alternatives"][0]["prob"] == 0.44
    assert_hash(result["alternatives"][0]["target_hash"], "moneyball", {"mode": "auction"})


def test_live_statsguru_only_applies_legal_fields(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    calls = mock_jev(monkeypatch, {"discipline": "team", "group_by": "bowling_type",
                                   "sort_metric": "economy", "order": "asc"})
    result = jev.compile_statsguru_query("Team scoring by season at Chepauk")
    assert len(calls) == 1
    assert result["status"] == "clarify"
    assert result["params"] == {"ground": CHEPAUK, "discipline": "team", "group_by": "season",
                                "sort": "runs", "order": "asc"}
    assert result["unresolved"] == ["group_by", "sort"]
    assert result["decision"]["applied_fields"] == ["discipline", "order"]
    assert len(result["decision"]["answers"]) == 4


def test_live_scenario_applies_strategy_in_one_call(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    calls = mock_jev(monkeypatch, {"action": "find_twins", "strategy": "win_now"})
    result = jev.parse_scenario("Find options for Bumrah under 4 crore", {"team": MI})
    assert result["action"] == "find_twins"
    assert result["draft"] == {"max_cr": 4.0, "strategy": "win_now", "team": MI, "player_id": BUMRAH}
    assert result["decision"]["applied_fields"] == ["action", "strategy"]
    assert len(calls) == 1


@pytest.mark.parametrize("line_count", [20, 23])
def test_rules_transcript_handles_up_to_twenty_lines(line_count):
    lines = [f"Comment {i}" for i in range(line_count)]
    lines[19] = "Bumrah always takes wickets at the death"

    result = jev.triage_transcript_with_jev(lines)

    assert_rules(result["decision"])
    assert result["lines"] == [
        {"index": i, "text": line, "is_testable": i == 19, "is_sarcastic": False}
        for i, line in enumerate(lines[:20])
    ]


@pytest.mark.parametrize("line_count", [20, 23])
def test_live_transcript_batches_up_to_twenty_lines_in_one_call(monkeypatch, line_count):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    calls = mock_jev(monkeypatch, {"line_0_testable": 0.2, "line_0_sarcastic": 0.2,
                                   "line_1_testable": 0.55, "line_1_sarcastic": 0.65,
                                   "line_19_testable": 0.54, "line_19_sarcastic": 0.65})
    lines = ["Welcome to the stadium!", "Great work by Bumrah, he conceded runs at the death."]
    lines.extend(f"Comment {i}" for i in range(2, line_count))
    result = jev.triage_transcript_with_jev(lines)
    assert len(calls) == 1
    request = calls[0][2]["json"]
    assert json.loads(request["state"]) == lines[:20]
    assert set(request["questions"]) == {f"line_{i}_{kind}" for i in range(20) for kind in ("testable", "sarcastic")}
    assert all(question["type"] == "noul" for question in request["questions"].values())
    assert [(item["index"], item["text"]) for item in result["lines"]] == list(enumerate(lines[:20]))
    assert result["lines"][0] == {"index": 0, "text": lines[0], "is_testable": False, "is_sarcastic": False}
    assert result["lines"][1] == {"index": 1, "text": lines[1], "is_testable": True, "is_sarcastic": True}
    assert result["lines"][19] == {"index": 19, "text": lines[19], "is_testable": False, "is_sarcastic": True}
    assert result["decision"]["source"] == "jev"
    assert result["decision"]["question_count"] == 40
    assert result["decision"]["applied_fields"] == ["is_testable", "is_sarcastic"]


@pytest.mark.parametrize("season", [2008, 2016, 2026])
def test_ipl_title_query_routes_to_final_even_with_jev(monkeypatch, season):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    calls = mock_jev(monkeypatch)
    result = jev.route_command(f"who won ipl {season}")
    assert result["destination"] == "matches"
    assert_hash(result["target_hash"], "matches", {"season": str(season), "stage": "Final"})
    assert result["decision"]["elapsed_ms"] > 0
    assert calls == []


def test_live_transcript_filters_commentary_with_high_semantic_scores(monkeypatch):
    from api.main import app
    from fastapi.testclient import TestClient

    monkeypatch.setenv("JEV_API_KEY", "secret")
    calls = mock_jev(monkeypatch, {"line_0_testable": .83, "line_1_testable": .86})
    request = {"lines": ["What a noise from the crowd here!", "Expect an early change of bowling.",
                         "Teams love chasing at the Chinnaswamy, so the toss could be crucial tonight."]}
    client = TestClient(app)
    first = client.post("/api/jev/triage-transcript", json=request).json()
    cached = client.post("/api/jev/triage-transcript", json=request).json()
    assert len(calls) == 1 and first["decision"]["source"] == "jev"
    assert cached["decision"]["cache_hit"] and cached["decision"]["elapsed_ms"] > 0
    assert [(line["text"], line["is_testable"]) for line in first["lines"]] == [
        ("What a noise from the crowd here!", False), ("Expect an early change of bowling.", False),
        ("Teams love chasing at the Chinnaswamy", True), ("the toss could be crucial tonight.", False),
    ]


@pytest.mark.parametrize(("text", "destination", "tab", "rest", "query"), [
    ("Bumrah", "entity_player", "players", BUMRAH, {}),
    ("MSD", "entity_player", "players", "4a8a2e3b", {}),
    ("MI", "entity_team", "teams", MI, {}),
    ("Wankhede", "entity_ground", "grounds", WANKHEDE, {}),
    ("Compare SKY and ABD", "compare", "compare", None, {"ids": f"{SKY},c4487b84"}),
    ("Fact-check: Kohli always struggles against leg-spin", "fact_check", "fact-check", None,
     {"claim": "Kohli always struggles against leg-spin"}),
    ("Show me the best economy at Chepauk", "statsguru", "statsguru", None, {"sort": "economy", "ground": CHEPAUK}),
    ("Matchup: Pooran vs Chahal at Eden Gardens", "matchup", "matchups", None,
     {"batter": "3241e3fd", "bowler": "57ee1fde", "venue": "Eden Gardens, Kolkata"}),
    ("Find a twin for Bhuvi under 8 Cr", "moneyball_twins", "moneyball", None, {"player_id": BHUVI, "max_cr": 8.0}),
    ("Impact Sub for GT", "war_room", "war-room", None, {"team": "Gujarat Titans"}),
    ("Auction targets for LSG on the win-now lens", "moneyball_auction", "moneyball", None,
     {"team": "Lucknow Super Giants", "lens": "1yr"}),
    ("Open Varun Chakravarthy's player profile", "entity_player", "players", "5b7ab5a9", {}),
    ("Please write a haiku about rain", "unsupported", "", None, {}),
])
def test_command_utterances(text, destination, tab, rest, query):
    result = jev.route_command(text)
    assert result["status"] == ("resolved" if tab else "unsupported")
    assert result["destination"] == destination
    assert result["route_tab"] == ("matchup" if tab == "matchups" else tab)
    assert result["route_rest"] == ([rest] if rest else [])
    if tab:
        url = assert_hash(result["target_hash"], tab, query)
        assert unquote(url.path.split("/", 2)[-1]) == (rest or tab)
    else:
        assert result["target_hash"] == ""
    assert_rules(result["decision"], "exact_entity" if text in {"Bumrah", "MSD", "MI", "Wankhede"} else "no_api_key")


@pytest.mark.parametrize(("text", "destination", "tab", "query"), [
    ("Is Kohli slow in the middle overs?", "fact_check", "fact-check", {"claim": "Is Kohli slow in the middle overs?"}),
    ("Who are the best death bowlers since 2023?", "fact_check", "fact-check",
     {"claim": "Who are the best death bowlers since 2023?"}),
    ("Best death bowlers at Wankhede since 2023", "fact_check", "fact-check",
     {"claim": "Best death bowlers at Wankhede since 2023"}),
    ("Find cheaper replacements for Jasprit Bumrah", "moneyball_twins", "moneyball",
     {"tab": "twins", "player": BUMRAH, "twins": "cheaper"}),
    ("CSK vs MI in Chennai", "matches", "matches", {"team": CSK, "opponent": MI, "ground": CHEPAUK}),
    ("Virat Kohli struggles against left-arm spin", "fact_check", "fact-check",
     {"claim": "Virat Kohli struggles against left-arm spin"}),
    ("Compare Gill, Jaiswal and Abhishek", "compare", "compare", {"ids": "b4b99816,6c19c6e5,f29185a1"}),
    ("Simulate MI vs RCB", "simulator_match", "simulator", {"mode": "match", "team1": MI, "team2": RCB}),
])
def test_curated_home_and_palette_commands(text, destination, tab, query):
    result = jev.route_command(text)
    assert result["status"] == "resolved"
    assert result["destination"] == destination
    assert_hash(result["target_hash"], tab, query)
    reason = "leaderboard_question" if "best death bowlers" in text.lower() else "no_api_key"
    assert_rules(result["decision"], reason)


@pytest.mark.parametrize(("text", "action", "destination", "query"), [
    ("Cheapest Bumrah replacement under 8 Cr", "find_twins", "moneyball_twins",
     {"tab": "twins", "player": BUMRAH, "twins": "cheaper", "max_cr": 8}),
    ("Bumrah replacement under 8 Cr", "find_twins", "moneyball_twins",
     {"tab": "twins", "player": BUMRAH, "twins": "cheaper", "max_cr": 8}),
    ("Who can replace Bumrah for less than 8 crore?", "find_twins", "moneyball_twins",
     {"tab": "twins", "player": BUMRAH, "twins": "cheaper", "max_cr": 8}),
    ("Cheaper alternative to Bumrah under 8 cr", "find_twins", "moneyball_twins",
     {"tab": "twins", "player": BUMRAH, "twins": "cheaper", "max_cr": 8}),
    ("Who can replace Klaasen for less than ₹7.5 crore?", "find_twins", "moneyball_twins",
     {"tab": "twins", "player": "235c2bb6", "twins": "cheaper", "max_cr": 7.5}),
    ("Replace CSK's overseas death bowler under 6 Cr", "roster_swap", "moneyball_roster",
     {"tab": "roster", "team": CSK, "role": "Bowler", "nationality": "overseas", "specialty": "death", "max_cr": 6}),
    ("Replace Jamie Overton at CSK under 6 Cr", "roster_swap", "moneyball_roster",
     {"tab": "roster", "team": CSK, "remove_player_id": "59559bc2", "max_cr": 6}),
])
@pytest.mark.parametrize("mode", ["offline", "live", "timeout"])
def test_budget_replacement_routes(text, action, destination, query, mode, monkeypatch):
    if mode != "offline":
        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    if mode == "live":
        calls = mock_jev(monkeypatch, {
            "destination": destination, "lens": "unspecified", "is_question_or_claim": 0.98,
            "action": action, "strategy": "budget_value",
        })
    elif mode == "timeout":
        def timed_out(*args, **kwargs):
            raise requests.Timeout
        monkeypatch.setattr(requests.Session, "post", timed_out)
    command, scenario = jev.route_command(text), jev.parse_scenario(text)
    assert command["destination"] == destination
    assert scenario["action"] == action
    for result in (command, scenario):
        assert result["status"] == "resolved"
        assert_hash(result["target_hash"], "moneyball", query)
        if mode == "live":
            assert result["decision"]["source"] == "jev"
        else:
            assert_rules(result["decision"], "timeout_fallback" if mode == "timeout" else "no_api_key")
    if mode == "live":
        assert len(calls) == 2


@pytest.mark.parametrize(("prompt", "context", "action"), [
    ("Find cheaper replacements for Jasprit Bumrah", {"team": CSK}, "find_twins"),
    ("Find a cheaper replacement for Jasprit Bumrah", {"team": CSK}, "find_twins"),
    ("Find a cheaper replacement for Jasprit Bumrah", {"team": CSK, "xi_ids": [BUMRAH]}, "roster_swap"),
    ("Replace Jamie Overton with an overseas death bowler under 8 Cr", {"team": CSK, "xi_ids": []}, "find_twins"),
    ("Replace Jamie Overton with an overseas death bowler under 8 Cr", {"team": CSK}, "roster_swap"),
])
def test_roster_scenario_routes_replacement_by_xi_and_intent(prompt, context, action):
    result = jev.parse_scenario(prompt, {**context, "page": "roster"})
    assert result["status"] == "resolved"
    assert result["action"] == action
    if action == "find_twins" and "Bumrah" in prompt:
        assert result["target_hash"] == f"#/moneyball?tab=twins&player={BUMRAH}&twins=cheaper"
    assert_rules(result["decision"])


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize(("query", "action", "player_id"), [
    ("Who should MI sign to replace Hardik?", "find_twins", "dbe50b21"),
    ("Find a replacement for Hardik at MI", "find_twins", "dbe50b21"),
    ("Who should MI sign to replace Bumrah?", "roster_swap", BUMRAH),
    ("Who should CSK sign to replace Jamie Overton?", "roster_swap", "59559bc2"),
])
def test_named_replacement_player_is_always_the_outgoing_subject(monkeypatch, live, query, action, player_id):
    if live:
        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
        calls = mock_jev(monkeypatch, {
            "destination": "moneyball_roster", "lens": "unspecified",
            "action": "roster_swap", "strategy": "balanced",
        })
    scenario = jev.parse_scenario(query)
    command = jev.route_command(query)
    assert scenario["action"] == action and scenario["status"] == "resolved"
    assert command["status"] == "resolved"
    assert "add_player_id" not in scenario["draft"] and "add_player_id" not in command["route_query"]
    key, destination = ("player_id", "moneyball_twins") if action == "find_twins" else ("remove_player_id", "moneyball_roster")
    assert scenario["draft"][key] == player_id
    assert command["destination"] == destination and command["route_query"][key] == player_id
    if live:
        assert len(calls) == 2
        assert all(result["decision"]["source"] == "jev" for result in (scenario, command))


@pytest.mark.parametrize("context", [{"page": "roster", "team": CSK}, {"team": CSK}])
def test_budget_replacement_preserves_contextual_roster_constraints(context, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    calls = mock_jev(monkeypatch, {
        "destination": "moneyball_roster", "lens": "unspecified", "is_question_or_claim": 0.99,
        "action": "roster_swap", "strategy": "budget_value",
    })
    text = "Replace Jamie Overton with an overseas death bowler under 8 Cr"
    draft = {"team": CSK, "remove_player_id": "59559bc2", "role": "Bowler",
             "nationality": "overseas", "phase": "Death", "max_cr": 8}
    query = draft | {"tab": "roster", "specialty": "death"}

    scenario = jev.parse_scenario(text, context)
    assert scenario["status"] == "resolved"
    assert scenario["action"] == "roster_swap"
    assert scenario["draft"].items() >= draft.items()
    assert_hash(scenario["target_hash"], "moneyball", query)
    assert scenario["decision"]["source"] == "jev"

    command = jev.route_command(text, context)
    assert command["status"] == "resolved"
    assert command["destination"] == "moneyball_roster"
    assert_hash(command["target_hash"], "moneyball", query)
    assert command["decision"]["source"] == "jev"
    assert len(calls) == 2
    for _, _, request in calls:
        state = json.loads(request["json"]["state"])
        assert state["context"]["active_roster_player_membership"] == {"Jamie Overton": True}


def test_live_replacement_keeps_ranked_alternatives(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    probabilities = dict.fromkeys(jev.DESTINATIONS, 0.0)
    probabilities.update(moneyball_twins=0.55, moneyball_roster=0.30, moneyball_board=0.15)
    calls = mock_jev(monkeypatch, {"destination": ("moneyball_twins", 0.79, probabilities)})
    result = jev.route_command("Find cheaper replacements for Jasprit Bumrah", {"page": "roster", "team": CSK})
    assert result["decision"]["source"] == "jev"
    assert result["status"] == "clarify"
    assert result["destination"] == "moneyball_twins"
    assert [(row["destination"], row["prob"]) for row in result["alternatives"]] == [
        ("moneyball_roster", 0.30), ("moneyball_board", 0.15),
    ]
    state = json.loads(calls[0][2]["json"]["state"])
    assert state["context"]["active_roster_player_membership"] == {"Jasprit Bumrah": False}


@pytest.mark.parametrize(("text", "expected"), [
    ("Most runs at Chepauk since 2023", {"discipline": "batting", "sort": "runs", "ground": CHEPAUK, "season_from": 2023}),
    ("Best economy in overs 16–20 at Chepauk with at least 60 balls",
     {"discipline": "bowling", "order": "asc", "over_from": 16, "over_to": 20, "min_balls": 60}),
    ("Top wickets against left-handers in the middle overs in 2024–2026",
     {"sort": "wickets", "phase": "Middle", "batter_hand": "Left-hand", "season_from": 2024, "season_to": 2026}),
    ("Kohli runs against MI in matches he won", {"player_id": KOHLI, "opposition": MI, "result": "won"}),
    ("Partnerships at Jaipur with min 100 balls", {"discipline": "partnerships", "group_by": "pair",
                                                   "ground": "Sawai Mansingh Stadium, Jaipur", "min_balls": 100}),
    ("Win rate by team in the impact sub era", {"discipline": "team", "group_by": "team", "sort": "win_pct",
                                               "season_from": 2023, "season_to": 2026}),
    ("Highest individual innings in playoffs", {"group_by": "match_innings", "sort": "runs", "stage": "playoffs"}),
    ("Average team totals by season pre-impact", {"discipline": "team", "group_by": "season", "sort": "avg_total",
                                                   "season_from": 2008, "season_to": 2022}),
    ("Bhuvi economy in over 19 at Uppal", {"over_from": 19, "over_to": 19, "player_id": BHUVI,
                                          "ground": "Rajiv Gandhi International Stadium, Hyderabad"}),
    ("Most sixes in successful chases in 2025", {"innings": 2, "result": "won", "sort": "sixes",
                                                "season_from": 2025, "season_to": 2025}),
    ("Best average by venue for KL Rahul", {"player_id": "b17e2f24", "group_by": "ground", "sort": "average"}),
    ("Stats in last 3 seasons by bowling type", {"group_by": "bowling_type", "season_from": 2024, "season_to": 2026}),
    ("Powerplay runs versus left-arm orthodox in finals, at least 5 innings",
     {"phase": "Powerplay", "over_from": 1, "over_to": 6, "bowling_type": "Left-arm Orthodox",
      "bowling_category": "Spin", "stage": "final", "min_innings": 5}),
])
def test_statsguru_utterances(text, expected):
    result = jev.compile_statsguru_query(text)
    assert result["status"] == "resolved"
    assert result["params"].items() >= expected.items()
    assert_hash(result["target_hash"], "statsguru", expected)
    assert_rules(result["decision"])


def test_statsguru_preserves_compatible_filters_and_executes():
    base = {"ground": CHEPAUK, "min_balls": "60", "season_from": 2008, "season_to": 2022, "limit": "2"}
    result = jev.compile_statsguru_query("Best economy since 2023", base)
    params = result["params"]
    assert params["season_from"] == 2023
    assert "season_to" not in params
    assert params["ground"] == CHEPAUK
    assert params["min_balls"] == 60
    filters = Filters.build(**{k: v for k, v in params.items() if k in Filters.__dataclass_fields__})
    options = {k: v for k, v in params.items() if k not in Filters.__dataclass_fields__}
    data = statsguru.run_query(filters, **options)
    assert data["discipline"] == "bowling"
    assert len(data["rows"]) == 2


def test_statsguru_rejects_conflicting_constraints():
    result = jev.compile_statsguru_query("Highest individual innings average in overs 22-18 from 2026 to 2024")
    assert result["status"] == "clarify"
    assert result["params"]["sort"] == "runs"
    assert set(result["unresolved"]) == {"sort", "over_from", "season_from", "season_to"}
    assert "season_from" not in result["params"]
    assert "over_from" not in result["params"]
    assert result["params"]["over_to"] == 18


@pytest.mark.parametrize(("text", "action", "tab", "draft"), [
    ("What if MI lose Bumrah this season?", "season_whatif", "simulator", {"team": MI, "remove_player_id": BUMRAH}),
    ("Simulate MI vs CSK at Wankhede", "match_sim", "simulator", {"teams": [MI, CSK], "ground": WANKHEDE}),
    ("Under-25 Indian hidden gems under 6 Cr", "shortlist", "moneyball", {"max_age": 25, "nationality": "india", "max_cr": 6.0}),
    ("Find a similar player to Klaasen under 8 Cr", "find_twins", "moneyball", {"player_id": "235c2bb6"}),
    ("Pick an Impact Sub for DC at Kotla", "impact_sub", "war-room", {"team": "Delhi Capitals",
                                                                   "ground": "Arun Jaitley Stadium, Delhi"}),
    ("Auction targets: young domestic all rounders below ₹7.5 crore", "shortlist", "moneyball",
     {"role": "All-Rounder", "nationality": "india", "max_age": 25, "max_cr": 7.5}),
    ("What if RCB sign Pant?", "season_whatif", "simulator", {"team": RCB, "add_player_id": "919a3be2"}),
    ("Swap Hardik for Jadeja at MI", "roster_swap", "moneyball",
     {"team": MI, "remove_player_id": "dbe50b21", "add_player_id": "fe93fd9d"}),
    ("Simulate the IPL season", "season_whatif", "simulator", {"strategy": "balanced"}),
    ("Trade some baseball cards", "unsupported", "", {}),
])
def test_scenario_utterances(text, action, tab, draft):
    result = jev.parse_scenario(text)
    assert result["action"] == action
    assert result["status"] == ("resolved" if tab else "unsupported")
    assert result["draft"].items() >= draft.items()
    if tab:
        assert_hash(result["target_hash"], tab, {key: value for key, value in draft.items() if key != "teams"})
    else:
        assert result["target_hash"] == ""
    assert_rules(result["decision"])


def test_scenario_clarifies_missing_team_and_player():
    result = jev.parse_scenario("What if we drop our captain this season?")
    assert result["status"] == "clarify"
    assert result["unresolved"] == ["team", "player_id"]
    context = {"team": MI}
    assert jev.parse_scenario("Find a specialist replacement under 2 Cr", context)["unresolved"] == ["role_or_player"]


@pytest.mark.parametrize(("line", "testable", "sarcastic"), [
    ("Kohli averages more when chasing.", True, False),
    ("What a masterclass by Kohli, he scored another hundred.", True, False),
    ("Bumrah takes more wickets at the death.", True, False),
    ("Yeah, right, RCB never lose at Chinnaswamy.", True, True),
    ("Brilliant from Bumrah, he conceded 30 in an over.", True, True),
    ("What a genius, Jadeja gave away runs for fun.", True, True),
    ("It is a beautiful evening in Mumbai.", False, False),
    ("The crowd is having a great time at Chepauk.", False, False),
    ("The toss winner at Wankhede usually goes on to win.", True, False),
    ("SKY will score a hundred tomorrow.", False, False),
    ("Spinners get fewer wickets at Eden Gardens.", True, False),
    ("Sure, he is better at chasing, if the target is 40. /s", False, True),
    ("Left-handers strike at a better rate against off-spin.", True, False),
])
def test_transcript_utterances(line, testable, sarcastic):
    result = jev.triage_transcript_with_jev([line])
    assert result["lines"] == [{"index": 0, "text": line, "is_testable": testable, "is_sarcastic": sarcastic}]
    assert_rules(result["decision"])


@pytest.mark.parametrize(("query", "ids"), [
    ("Bumra", [BUMRAH]),
    ("How does Hazlewoood bowl?", ["03806cf8"]),
    ("Show me V Kohli and Suryakumar Yadav", [KOHLI, SKY]),
    ("Compare Padikkal and Mukesh Choudhary", ["2c25d4f5", "765a4731"]),
])
def test_player_resolution_uses_directory_not_just_aliases(query, ids):
    players = extract_entities(query)["players"]
    assert [p["player_id"] for p in players] == ids
    assert all(p["display_name"] and p["full_name"] and p["match_text"] in query for p in players)


def test_empty_queries_never_request_jev(monkeypatch):
    monkeypatch.setenv("JEV_API_KEY", "secret")
    assert_rules(jev.route_command(" ")["decision"], "empty_input")
    assert_rules(jev.compile_statsguru_query("")["decision"], "empty_input")
    assert_rules(jev.parse_scenario("")["decision"], "empty_input")
    assert_rules(jev.triage_transcript_with_jev([])["decision"], "empty_input")
