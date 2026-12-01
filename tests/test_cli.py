"""Tests for the `creasecheck` terminal command (cli.py) against the real unified DuckDB.

Most tests call `cli.main([...])` in-process, so the models load once for the whole file.
One test runs the installed command as a real subprocess to prove the entry point is wired.
Like tests/test_api.py: everything needs the database; anything that asks a model for a
number runs only when the models are trained (data/models/metrics.json exists).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import cli
from api.db import DB_PATH, METRICS_PATH

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="data/unified/ipl.duckdb not built")
models_trained = pytest.mark.skipif(not METRICS_PATH.exists(), reason="models not trained (metrics.json missing)")

REPO_ROOT = Path(__file__).resolve().parents[1]
KOHLI = "ba607b88"
BUMRAH = "462411b3"
WANKHEDE = "Wankhede Stadium, Mumbai"
CHEPAUK = "M. A. Chidambaram Stadium, Chennai"
KOHLI_CLAIM = "Virat Kohli struggles against left-arm spin in the middle overs"
UNKNOWN = "zzzzqq"


def _reject_constant(name: str) -> None:
    raise AssertionError(f"non-standard JSON constant {name} in --json output")


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    """Run the CLI in-process -> (exit code, stdout, stderr). Usage errors from argparse count as exit 2."""
    try:
        code = cli.main(list(argv))
    except SystemExit as exc:  # argparse exits by itself on a bad argument
        code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def run_json(capsys: pytest.CaptureFixture[str], *argv: str) -> dict:
    code, out, err = run(capsys, *argv, "--json")
    assert code == 0, err
    assert "\x1b" not in out, "colour codes leaked into --json output"
    # Strict parse: NaN/Infinity are not JSON, and jq or a browser would choke on them.
    return json.loads(out, parse_constant=_reject_constant)


def assert_plain(out: str) -> None:
    assert "\x1b" not in out, "colour codes printed to a pipe"
    assert out.isascii(), "non-ASCII characters in the report"
    assert "None" not in out and "nan" not in out.lower().split(), "a raw Python value leaked into the report"


# --------------------------------------------------------------------------- entry point


def test_help_lists_every_subcommand(capsys):
    code, out, _ = run(capsys, "--help")
    assert code == 0
    for name in ("verify", "player", "matchup", "impact", "ground"):
        assert name in out


def test_no_subcommand_is_a_usage_error(capsys):
    code, out, err = run(capsys)
    assert code == 2 and out == ""
    assert "COMMAND" in err


def test_unknown_subcommand_is_a_usage_error(capsys):
    code, _, err = run(capsys, "bogus")
    assert code == 2
    assert "invalid choice" in err


def test_installed_command_runs_as_a_subprocess():
    """`uv sync` installs a real `creasecheck` executable; run it the way a user would."""
    exe = Path(sys.executable).parent / ("creasecheck.exe" if sys.platform == "win32" else "creasecheck")
    if not exe.exists():
        pytest.skip("creasecheck is not installed in this environment (run `uv sync`)")
    ok = subprocess.run([str(exe), "ground", "wankhede", "--json"], capture_output=True, text=True, cwd=REPO_ROOT)
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["venue_canonical"] == WANKHEDE
    bad = subprocess.run([str(exe), "ground", UNKNOWN], capture_output=True, text=True, cwd=REPO_ROOT)
    assert bad.returncode == 2
    assert bad.stdout == "" and f"no ground matches '{UNKNOWN}'" in bad.stderr


def test_script_file_runs_directly():
    done = subprocess.run([sys.executable, str(REPO_ROOT / "cli.py"), "--help"], capture_output=True, text=True,
                          cwd=REPO_ROOT)
    assert done.returncode == 0, done.stderr
    assert "creasecheck" in done.stdout


# --------------------------------------------------------------------------- verify


@models_trained
def test_verify_prints_a_verdict_card(capsys):
    code, out, err = run(capsys, "verify", KOHLI_CLAIM)
    assert code == 0, err
    assert_plain(out)
    for label in ("Confidence:", "Claim", "Headline", "actual vs", "baseline", "p-value", "95% CI", "Sample size",
                  "EXPLANATION"):
        assert label in out, label
    assert "Virat Kohli" in out


@models_trained
def test_verify_takes_an_unquoted_claim(capsys):
    quoted = run(capsys, "verify", KOHLI_CLAIM)
    unquoted = run(capsys, "verify", *KOHLI_CLAIM.split())
    assert quoted == unquoted


@models_trained
def test_verify_json_matches_the_card(capsys):
    body = run_json(capsys, "verify", KOHLI_CLAIM)
    assert body["claim"] == KOHLI_CLAIM
    assert body["verdict"] and body["confidence"] and body["headline"] and body["explanation"]
    assert body["parsed_intent"]["entities"]["player_id"] == KOHLI
    stats = body["statistics"]
    assert stats["sample_size"] > 0 and 0 <= stats["p_value"] <= 1
    assert stats["ci_low"] <= body["primary_metric"]["actual"] <= stats["ci_high"]
    _, out, _ = run(capsys, "verify", KOHLI_CLAIM)
    assert body["verdict"] in out and f"Confidence: {body['confidence']}" in out
    assert f"{stats['sample_size']:,}" in out


@models_trained
def test_verify_untestable_claim_still_answers(capsys):
    """A claim with nothing to measure gets a card saying so, not a crash or an invented verdict."""
    code, out, err = run(capsys, "verify", "the weather is nice today")
    assert code == 0, err
    assert "not a claim this tool can test" in out
    assert "p-value" not in out
    body = run_json(capsys, "verify", "the weather is nice today")
    assert body["statistics"] is None and body["primary_metric"] is None


def test_verify_rejects_a_too_short_claim(capsys):
    code, out, err = run(capsys, "verify", "x")
    assert code == 2 and out == ""
    assert "at least 3 characters" in err


# --------------------------------------------------------------------------- player


def test_player_report(capsys):
    code, out, err = run(capsys, "player", "kohli")
    assert code == 0, err
    assert_plain(out)
    assert out.startswith("Virat Kohli")
    assert KOHLI in out
    for section in ("BATTING", "BATTING vs BOWLING TYPE", "BATTING BY PHASE", "TOP GROUNDS, BATTING"):
        assert section in out, section
    for row in ("Career", "Left-arm Orthodox", "Powerplay", "Middle", "Death", "M. Chinnaswamy Stadium"):
        assert row in out, row
    assert "Filtered" not in out


def test_player_accepts_an_id(capsys):
    by_id = run_json(capsys, "player", BUMRAH)
    by_name = run_json(capsys, "player", "jasprit", "bumrah")
    assert by_id["player"]["player_id"] == by_name["player"]["player_id"] == BUMRAH
    assert by_id["bowling_summary"] == by_name["bowling_summary"]


def test_player_json_matches_the_api(capsys):
    """The CLI calls the same functions as the web API, so the numbers must be identical."""
    from fastapi.testclient import TestClient

    from api.main import app

    body = run_json(capsys, "player", "kohli")
    api_body = TestClient(app).get(f"/api/players/{KOHLI}").json()
    assert body["batting_summary"] == api_body["batting_summary"]
    assert body["splits"]["by_phase"] == api_body["splits"]["by_phase"]
    assert body["impact_status"] in ("ok", "unavailable", "no_data")


def test_player_filters_are_resolved_and_applied(capsys):
    body = run_json(capsys, "player", "bumrah", "--ground", "wankhede", "--phase", "death", "--innings", "2",
                    "--bowling-type", "pace")
    assert body["filters"] == {"ground": WANKHEDE, "bowling_category": "Pace", "innings": 2, "phase": "Death"}
    overall, filtered = body["bowling_summary"]["overall"], body["bowling_summary"]["filtered"]
    assert 0 < filtered["balls"] < overall["balls"]

    code, out, err = run(capsys, "player", "bumrah", "--ground", "wankhede", "--phase", "death")
    assert code == 0, err
    assert "Filtered" in out and f"ground = {WANKHEDE}" in out and "phase = Death" in out


def test_player_bowling_type_ignores_case_and_punctuation(capsys):
    body = run_json(capsys, "player", "kohli", "--bowling-type", "left arm orthodox")
    assert body["filters"] == {"bowling_type": "Left-arm Orthodox"}


@models_trained
def test_player_includes_impact_when_models_are_trained(capsys):
    body = run_json(capsys, "player", "kohli")
    assert body["impact_status"] == "ok" and body["impact"]["player_id"] == KOHLI
    _, out, _ = run(capsys, "player", "kohli")
    assert "IMPACT" in out and "Clutch WPA" in out and "runs above average" in out


@pytest.mark.parametrize("argv, message", [
    (("player", UNKNOWN), f"no player matches '{UNKNOWN}'"),
    (("player", UNKNOWN, "--json"), f"no player matches '{UNKNOWN}'"),
    (("player", "kohli", "--ground", UNKNOWN), f"no ground matches '{UNKNOWN}'"),
    (("player", "kohli", "--bowling-type", "banana"), "Unknown bowling_type 'banana'"),
    (("player", "kohli", "--phase", "banana"), "Unknown phase 'banana'"),
    (("player", "kohli", "--innings", "3"), "invalid choice"),
])
def test_player_bad_input_exits_2(capsys, argv, message):
    code, out, err = run(capsys, *argv)
    assert code == 2
    assert out == "", "nothing should reach stdout on an error (a script piping --json must get no half-answer)"
    assert message in err


# --------------------------------------------------------------------------- matchup


@models_trained
def test_matchup_against_a_bowler(capsys):
    code, out, err = run(capsys, "matchup", "kohli", "--bowler", "bumrah")
    assert code == 0, err
    assert_plain(out)
    assert out.startswith("Virat Kohli") and "Jasprit Jasbirsingh Bumrah" in out
    for label in ("HEAD TO HEAD", "All IPL meetings", "PREDICTION (Empirical-Bayes)", "Strike rate", "95% CI",
                  "Dismissal % per ball", "Boundary %", "Dot ball %", "Advantage", "Reliability"):
        assert label in out, label
    assert "default is used" in out, "the report must say which phase/innings the prediction assumed"


@models_trained
def test_matchup_json_against_a_bowler(capsys):
    body = run_json(capsys, "matchup", "kohli", "--bowler", "bumrah")
    assert body["batter"]["player_id"] == KOHLI and body["opponent"]["id"] == BUMRAH
    assert body["model_status"] == "ok"
    predicted = body["predicted"]
    low, high = predicted["expected_strike_rate_ci"]
    assert low <= predicted["expected_strike_rate"] <= high
    assert 0 < predicted["dismissal_prob_per_ball"] < 1
    assert 0 < predicted["boundary_prob"] < 1 and 0 < predicted["dot_prob"] < 1
    assert predicted["advantage_label"]
    assert body["head_to_head"]["balls"] > 0
    _, out, _ = run(capsys, "matchup", "kohli", "--bowler", "bumrah")
    assert f"{predicted['expected_strike_rate']:.1f}" in out and predicted["advantage_label"] in out


@models_trained
def test_matchup_against_a_bowling_type_in_context(capsys):
    argv = ("matchup", "suryakumar", "yadav", "--bowling-type", "leg spin", "--ground", "chepauk", "--phase", "pp",
            "--innings", "2")
    body = run_json(capsys, *argv)
    assert body["opponent"]["type"] == "bowling_type" and body["opponent"]["bowling_type"] == "Leg-spin"
    assert body["context"]["phase"] == "Powerplay" and body["context"]["innings"] == 2
    assert body["context"]["venue_canonical"] == CHEPAUK
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    assert "vs Leg-spin bowling" in out
    assert f"Powerplay overs, 2nd innings, {CHEPAUK}" in out
    assert "With your filters" in out


def test_matchup_history_needs_no_model(capsys):
    """Head-to-head history comes straight from the database, so it prints whether or not models are trained."""
    body = run_json(capsys, "matchup", "kohli", "--bowler", "bumrah")
    assert body["head_to_head"]["balls"] > 0
    assert body["model_status"] in ("ok", "unavailable")
    code, out, err = run(capsys, "matchup", "kohli", "--bowler", "bumrah")
    assert code == 0, err
    assert "HEAD TO HEAD" in out


@pytest.mark.parametrize("argv, message", [
    (("matchup", UNKNOWN, "--bowler", "bumrah"), f"no batter matches '{UNKNOWN}'"),
    (("matchup", "kohli", "--bowler", UNKNOWN), f"no bowler matches '{UNKNOWN}'"),
    (("matchup", "kohli", "--bowler", "bumrah", "--ground", UNKNOWN), f"no ground matches '{UNKNOWN}'"),
    (("matchup", "kohli"), "one of the arguments --bowler --bowling-type is required"),
    (("matchup", "kohli", "--bowler", "bumrah", "--bowling-type", "Off-spin"), "not allowed with argument"),
    (("matchup", "kohli", "--bowling-type", "banana"), "Unknown bowling_type 'banana'"),
    (("matchup", "kohli", "--bowling-type", "pace"), "a matchup needs one bowling type"),
    (("matchup", "kohli", "--bowler", "bumrah", "--phase", "banana"), "Unknown phase 'banana'"),
])
def test_matchup_bad_input_exits_2(capsys, argv, message):
    code, out, err = run(capsys, *argv)
    assert code == 2
    assert out == ""
    assert message in err


# --------------------------------------------------------------------------- impact


@models_trained
def test_impact_default_leaderboard(capsys):
    code, out, err = run(capsys, "impact")
    assert code == 0, err
    assert_plain(out)
    assert "IMPACT & CLUTCH LEADERBOARD, BATTING" in out
    assert "sorted by WPA, at least 250 balls, top 15" in out
    for column in ("Player", "Exp SR", "SR +/-", "RAA", "WPA", "Clutch", "Rating"):
        assert column in out, column
    body = run_json(capsys, "impact")
    assert (body["role"], body["sort"], body["min_balls"]) == ("batting", "total_wpa", 250)
    players = body["players"]
    assert len(players) == 15
    wpa = [p["total_wpa"] for p in players]
    assert wpa == sorted(wpa, reverse=True)
    assert all(p["balls"] >= 250 for p in players)
    assert players[0]["full_name"] in out


@models_trained
def test_impact_bowling_sorted_by_economy_delta(capsys):
    argv = ("impact", "--role", "bowling", "--sort", "true_econ_delta", "--limit", "5", "--min-balls", "600")
    body = run_json(capsys, *argv)
    players = body["players"]
    assert body["role"] == "bowling" and len(players) == 5
    deltas = [p["true_econ_delta"] for p in players]
    assert deltas == sorted(deltas), "conceding fewer runs than expected is better, so lowest comes first"
    assert all(p["balls"] >= 600 for p in players)
    code, out, err = run(capsys, *argv)
    assert code == 0, err
    assert "LEADERBOARD, BOWLING" in out and "Exp Econ" in out and "negative is good" in out
    assert "sorted by Econ +/- (lowest first), at least 600 balls, top 5" in out


@models_trained
def test_impact_header_names_the_real_sort_for_the_role(capsys):
    """Asking batters to be sorted by the bowling delta gives the batting delta; the header must say so."""
    _, out, _ = run(capsys, "impact", "--role", "batting", "--sort", "true_econ_delta", "--limit", "3")
    assert "sorted by SR +/-" in out


@pytest.mark.parametrize("argv, message", [
    (("impact", "--sort", "banana"), "invalid choice"),
    (("impact", "--role", "fielding"), "invalid choice"),
    (("impact", "--limit", "0"), "must be between 1 and 500"),
    (("impact", "--limit", "many"), "'many' is not a whole number"),
    (("impact", "--min-balls", "-1"), "must be between 0 and 20000"),
])
def test_impact_bad_input_exits_2(capsys, argv, message):
    code, out, err = run(capsys, *argv)
    assert code == 2
    assert out == ""
    assert message in err


# --------------------------------------------------------------------------- ground


def test_ground_report_by_nickname(capsys):
    code, out, err = run(capsys, "ground", "chepauk")
    assert code == 0, err
    assert_plain(out)
    assert out.startswith(CHEPAUK)
    for label in ("IPL matches", "Average 1st-innings score", "Chasing side wins %", "PACE vs SPIN", "Pace", "Spin",
                  "Econ", "TOP BATTERS", "TOP BOWLERS"):
        assert label in out, label


def test_ground_json_matches_the_api(capsys):
    from urllib.parse import quote

    from fastapi.testclient import TestClient

    from api.main import app

    body = run_json(capsys, "ground", "wankhede")
    assert body["venue_canonical"] == WANKHEDE
    assert body["matches"] > 50 and body["avg_first_innings"] > 100
    assert 0 <= body["chase_win_pct"] <= 100
    assert body["top_batters"] and body["top_bowlers"]
    assert body == TestClient(app).get(f"/api/grounds/{quote(WANKHEDE, safe='')}").json()
    _, out, _ = run(capsys, "ground", "wankhede")
    assert f"{body['matches']} IPL matches" in out
    assert f"{body['avg_first_innings']:.1f}" in out and f"{body['chase_win_pct']:.1f}" in out
    assert body["top_batters"][0]["full_name"] in out and body["top_bowlers"][0]["full_name"] in out


def test_ground_accepts_the_full_name_in_any_case(capsys):
    assert run_json(capsys, "ground", WANKHEDE.upper())["venue_canonical"] == WANKHEDE


def test_unknown_ground_exits_2(capsys):
    for extra in ((), ("--json",)):
        code, out, err = run(capsys, "ground", UNKNOWN, *extra)
        assert code == 2
        assert out == ""
        assert err.strip() == f"creasecheck: error: no ground matches '{UNKNOWN}'."
