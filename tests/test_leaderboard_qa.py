"""Public Desk questions and natural-language route acceptance."""

import pytest
from fastapi.testclient import TestClient

from api.main import app
from models.leaderboard_qa import parse_open_question


client = TestClient(app)
BUMRAH_QUESTION = "who has the highest strike rate against bumrah"


def answer(question, **options):
    response = client.post("/api/fact-check", json={"claim": question, **options})
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["verdict"] == "ANSWER"
    assert report["answer_kind"] == "leaderboard"
    assert report["supported"] and report["is_leaderboard_answer"]
    board = report["leaderboard"]
    assert [row["value"] for row in board["rows"]] == [bar["value"] for bar in report["comparison_chart"]]
    return board


def test_bumrah_strike_rate_qualification_changes_the_leader():
    board = answer(BUMRAH_QUESTION)
    assert board["min_sample"] == 30
    assert board["sample_options"] == [20, 30, 50, 100]
    assert board["baseline_label"] == "Overall vs Jasprit Bumrah"
    assert len(board["rows"]) == 8 and board["total_qualified"] >= 8
    first = board["rows"][0]
    assert (first["label"], first["value"], first["runs"], first["balls"]) == ("JP Duminy", 212.1, 70, 33)
    high_volume = board["high_volume_leader"]
    assert (high_volume["label"], high_volume["value"], high_volume["balls"]) == ("Virat Kohli", 147.2, 108)
    qualified = answer(BUMRAH_QUESTION, min_balls=50)
    assert qualified["min_sample"] == 50
    assert (qualified["rows"][0]["label"], qualified["rows"][0]["value"]) == ("Virat Kohli", 147.2)
    assert qualified["baseline_value"] == board["baseline_value"]
    assert answer(BUMRAH_QUESTION + " with at least 50 balls")["rows"] == qualified["rows"]
    assert answer(BUMRAH_QUESTION, min_balls=100_000)["rows"] == []
    explored = client.get("/api/statsguru/query", params=qualified["statsguru_query"])
    assert explored.status_code == 200
    assert explored.json()["rows"][0]["player_id"] == "ba607b88"


@pytest.mark.parametrize(("question", "subject", "metric", "leader", "minimum"), [
    ("who has dismissed virat kohli the most", "bowler", "dismissals", "Sandeep Sharma", 1),
    ("who has the highest strike rate against spin", "batter", "strike_rate", "Sunil Narine", 250),
    ("who has the best economy in death overs", "bowler", "economy", "Sunil Narine", 250),
    ("who scored the most runs in 2025", "batter", "runs", "Sai Sudharsan", 1),
    ("which ground has the highest scoring rate", "ground", "run_rate", "Maharaja Yadavindra Singh International Cricket Stadium, Mullanpur", 250),
    ("which team has the best win percentage", "team", "win_pct", "Gujarat Titans", 10),
])
def test_leaderboard_questions(question, subject, metric, leader, minimum):
    board = answer(question)
    assert (board["subject_type"], board["metric_key"], board["rows"][0]["label"], board["min_sample"]) == (subject, metric, leader, minimum)
    values = [row["value"] for row in board["rows"]]
    assert values == sorted(values, reverse=metric != "economy")


def test_composable_filters_and_binary_claim():
    question = parse_open_question("Which bowler has the lowest economy against left-handers at Chepauk in death overs in playoffs in 2018–2022 for CSK against MI, min 50 balls?")
    assert question["subject_type"] == "bowler"
    assert question["ascending"]
    assert (question["phase"], question["batter_hand"], question["ground"], question["stage"]) == (
        "Death", "Left-hand", "M. A. Chidambaram Stadium, Chennai", "playoffs",
    )
    assert (question["seasons"], question["team"], question["opposition"], question["min_balls"]) == (
        (2018, 2022), "Chennai Super Kings", "Mumbai Indians", 50,
    )
    assert parse_open_question("Bumrah is the best death bowler") is None
    binary = client.post("/api/fact-check", json={"claim": "Dhoni is a better finisher than Pollard"}).json()
    assert binary["verdict"] != "ANSWER"
    assert binary["compare_ids"] == ["4a8a2e3b", "a757b0d8"]


@pytest.mark.parametrize(("text", "tab", "params"), [
    (BUMRAH_QUESTION, "fact-check", {"claim": BUMRAH_QUESTION}),
    ("Bowlers vs left-handers at Chepauk", "statsguru", {
        "discipline": "bowling", "batter_hand": "Left-hand", "ground": "M. A. Chidambaram Stadium, Chennai",
    }),
    ("Chase 48 off 24 at Wankhede, 5 wickets down", "war-room", {
        "innings": "2", "wickets": "5", "over": "16.0", "venue": "Wankhede Stadium, Mumbai",
    }),
])
def test_command_routes(text, tab, params):
    response = client.post("/api/jev/route", json={"text": text})
    assert response.status_code == 200
    route = response.json()
    assert route["status"] == "resolved"
    assert route["route_tab"] == tab
    assert params.items() <= route["route_query"].items()
    if tab == "war-room":
        assert int(route["route_query"]["target"]) - int(route["route_query"]["runs"]) == 48
