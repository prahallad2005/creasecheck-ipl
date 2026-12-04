import pytest

from models.claim_verifier import BOWLING_TYPES, ClaimVerifier
from models.common import connect
from models.delivery_filters import named_archive_limit


@pytest.mark.parametrize("term", [
    "knuckle ball", "knuckle balls", "knuckleball", "slower balls", "slower ones", "slower deliveries",
    "cutters", "off-cutter", "leg-cutters", "off cutters", "leg cutter", "googly", "googlies",
    "wrong'un", "wrong uns", "wrong-uns", "wrong’uns", "doosras", "carrom balls", "flippers", "sliders",
    "top-spinner", "top spinners", "arm ball", "arm-balls", "inswingers", "in-swinger", "outswingers",
    "out-swinger", "reverse swing", "swinging", "seam movement", "wide yorkers", "yorker", "bouncers",
    "short balls", "short-pitched", "full tosses", "beamers", "length balls", "good length", "back of a length",
    "half-trackers", "half-volleys", "over the wicket", "round the wicket", "around the wicket",
    "with the new ball", "new ball", "old ball", "hard ball", "wet ball", "dew", "under lights", "turning pitches",
    "green top", "flat track", "dustbowl", "speed", "kph", "kmph", "mph", "velocity", "uncapped",
    "20th over", "over 17", "the first over", "twentieth over", "wagon wheel", "pitch map", "Hawk-Eye",
    "DRS", "umpire's call", "pull shot", "hook shot", "sweep", "reverse sweep", "scoop", "ramp", "cover drive",
    "cut shot", "slip", "third man", "fine leg", "deep mid-wicket",
])
def test_named_archive_limit_recognizes_delivery_qualifiers(term):
    phrase, reason = named_archive_limit(f"Bumrah {term} at the death since 2020?")
    assert phrase == term
    assert reason


@pytest.mark.parametrize("text", [
    "Best New Zealand pacers since 2020", "Best openers during the powerplay",
    "Best finishers against wrist spin at Chepauk since 2021",
    "Best left-handed overseas openers against off spin in powerplay since 2021",
    "Left-arm pacer best death economy since 2020", "Kohli average in playoffs against left-arm pace",
    "Who scores fastest against left-arm spin and leg-spin in the middle overs?",
    "Best all-rounders against pace in the last five overs", "Best teams at chasing and defending in the playoffs",
    "Scoring speed against right-arm fast bowling", "Who has the most sixes over 20 matches?",
])
def test_named_archive_limit_keeps_supported_ipl_language(text):
    assert named_archive_limit(text) is None


@pytest.fixture(scope="module")
def verifier():
    return ClaimVerifier()


def test_left_right_all_rounders_uses_only_matching_deliveries(verifier):
    report = verifier.verify("Left-right combinations score faster against all rounders")
    with connect(verifier.db_path) as db:
        matching = db.execute("""
            SELECT count(*) FROM deliveries d
            JOIN players p ON p.player_id = d.bowler_id
            JOIN players partner ON partner.player_id = d.non_striker_id
            WHERE NOT d.is_super_over AND d.innings IN (1, 2) AND d.is_batter_ball
              AND p.playing_role IN ('Allrounder', 'Bowling Allrounder', 'Batting Allrounder')
              AND d.bowling_type IN (SELECT unnest(?))
              AND d.batter_hand IN ('Left-hand', 'Right-hand')
              AND partner.batting_hand IN ('Left-hand', 'Right-hand') AND d.batter_hand <> partner.batting_hand
        """, [list(BOWLING_TYPES)]).fetchone()[0]
    assert report["parsed_intent"]["entities"]["bowler_role"] == "All-rounders"
    assert 0 < report["statistics"]["sample_size"] <= report["statistics"]["total_n"] == matching < 100_000
    assert "against all-rounders" in report["headline"]
    assert "against all-rounders" in report["explanation"]
    assert {"label": "Filter", "value": "All-rounders"} in report["applied_filters"]


def test_kohli_overseas_spin_scope(verifier):
    report = verifier.verify("Virat Kohli struggles against overseas spinners")
    entities = report["parsed_intent"]["entities"]
    with connect(verifier.db_path) as db:
        matching = db.execute("""
            SELECT count(*) FROM deliveries d JOIN players p ON p.player_id = d.bowler_id
            WHERE NOT d.is_super_over AND d.innings IN (1, 2) AND d.is_batter_ball
              AND d.batter_id = ? AND d.bowling_category = 'Spin' AND p.country <> 'India'
        """, [entities["player_id"]]).fetchone()[0]
    assert entities["bowler_country"] == "Overseas"
    assert entities["bowling_type"] == "Spin"
    assert 0 < report["statistics"]["sample_size"] <= report["statistics"]["total_n"] == matching
    assert "overseas spinners" in report["headline"]


@pytest.mark.parametrize(("claim", "key", "label"), [
    ("who scores fastest against allrounder", "bowler_role", "All-rounders"),
    ("who scores fastest against frontline bowlers", "bowler_role", "Specialist bowlers"),
    ("who scores fastest against part time bowlers", "bowler_role", "Part-timers"),
    ("best keepers in IPL", "batter_role", "Wicketkeepers"),
    ("best domestic death bowlers", "bowler_country", "Indian"),
    ("best overseas death bowlers", "bowler_country", "Overseas"),
    ("best death bowler against Australian batters", "batter_country", "Australia"),
    ("best English batter", "batter_country", "England"),
    ("who scores fastest against South African pacers", "bowler_country", "South Africa"),
    ("who scores fastest against West Indian bowlers", "bowler_country", "West Indies"),
    ("who scores fastest against Afghan spinners", "bowler_country", "Afghanistan"),
    ("who scores fastest against Sri Lankan bowlers", "bowler_country", "Sri Lanka"),
    ("who scores fastest against New Zealand bowlers", "bowler_country", "New Zealand"),
])
def test_metadata_aliases(verifier, claim, key, label):
    from models.leaderboard_qa import parse_open_question

    question = parse_open_question(claim, verifier)
    assert not question.get("unsupported_filter")
    assert question[key] == label


@pytest.mark.parametrize(("claim", "key", "label", "scope", "batting"), [
    ("best Indian death bowlers", "bowler_country", "Indian", "p.country = 'India' AND d.phase = 'Death'", False),
    ("best overseas death bowlers", "bowler_country", "Overseas", "p.country <> 'India' AND d.phase = 'Death'", False),
    ("who has the highest strike rate against Indian spinners", "bowler_country", "Indian",
     "p.country = 'India' AND d.bowling_category = 'Spin'", True),
    ("who scores fastest against all rounders", "bowler_role", "All-rounders",
     "p.playing_role IN ('Allrounder', 'Bowling Allrounder', 'Batting Allrounder')", True),
    ("who scores fastest against specialist bowlers", "bowler_role", "Specialist bowlers", "p.playing_role = 'Bowler'", True),
    ("who scores fastest against part-timers", "bowler_role", "Part-timers",
     "p.playing_role NOT IN ('Bowler', 'Allrounder', 'Bowling Allrounder', 'Batting Allrounder')", True),
    ("best overseas batter against spin", "batter_country", "Overseas", "p.country <> 'India' AND d.bowling_category = 'Spin'", True),
    ("best wicketkeeper batter in IPL", "batter_role", "Wicketkeepers",
     "p.playing_role IN ('Wicketkeeper', 'Wicketkeeper Batter')", True),
])
def test_leaderboards_match_the_archive(verifier, claim, key, label, scope, batting):
    report = verifier.verify(claim)
    assert report["verdict"] == "ANSWER"
    assert report["parsed_intent"]["entities"][key] == label
    assert {"label": "Filter" if key.endswith("_role") else "Nationality", "value": label} in report["applied_filters"]
    board = report["leaderboard"]
    player = "batter_id" if batting else "bowler_id"
    filtered = "batter_id" if key.startswith("batter_") else "bowler_id"
    runs, balls, factor = ("runs_batter", "is_batter_ball", 100) if batting else ("runs_conceded", "is_legal_ball", 6)
    with connect(verifier.db_path) as db:
        expected = db.execute(f"""
            SELECT d.{player}, sum(d.{runs}), count(*) FILTER (WHERE d.{balls}) AS balls,
                   round({factor}.0 * sum(d.{runs}) / count(*) FILTER (WHERE d.{balls}), 1)
            FROM deliveries d JOIN players p ON p.player_id = d.{filtered}
            WHERE NOT d.is_super_over AND d.innings IN (1, 2) AND {scope}
            GROUP BY d.{player} HAVING balls >= ?
            ORDER BY {factor}.0 * sum(d.{runs}) / count(*) FILTER (WHERE d.{balls}) {'DESC' if batting else 'ASC'},
                     balls DESC, d.{player} LIMIT 8
        """, [board["min_sample"]]).fetchall()
    assert expected
    assert [(r["id"], r["runs"], r["balls"], r["value"]) for r in board["rows"]] == expected


@pytest.mark.parametrize(("text", "target"), [
    ("Left-right combinations score faster against 145+ kph bowlers", "145+ kph bowlers"),
    ("Virat Kohli struggles against uncapped bowlers", "uncapped bowlers"),
    ("MS Dhoni dominates yorkers at the death", "yorkers"),
    ("Virat Kohli struggles at Lord's", "Lord's"),
    ("who has the highest strike rate against 145+ kph bowlers", "145+ kph bowlers"),
    ("which batter scores fastest against mystery spinners", "mystery spinners"),
    ("Left-right combinations score faster facing left-arm spin at MCG", "MCG"),
    ("Kohli struggles against spin at Wankhede with dew", "with dew"),
    ("who has the best economy in night games at Wankhede", "night games"),
    ("Best death bowler at Wankhede at Lord's", "Lord's"),
    ("who hits the most sixes off bouncers", "bouncers"),
    ("who scores fastest in Super Overs", "Super Overs"),
    ("Kohli struggles versus spin and mystery bowlers at Wankhede", "spin and mystery bowlers"),
])
def test_explicit_unsupported_scope_never_returns_evidence(verifier, text, target):
    report = verifier.verify(text)
    assert report["supported"] is False and report["unmatched"] is True
    assert report["unsupported_filter"] == target
    assert target in report["headline"]
    assert "bowling style" in report["explanation"]
    assert report["statistics"] is None
    assert "leaderboard" not in report


@pytest.mark.parametrize("phrase", [
    "against the run of play", "against all odds", "at the death", "at the crease", "in the IPL", "in IPL history",
    "in the middle overs", "in the powerplay", "in crunch games", "in big matches", "in the chase",
    "in the first innings", "in the second innings", "in 2023",
])
def test_normal_scopes_and_idioms_remain_supported(verifier, phrase):
    report = verifier.verify(f"Left-right combinations score faster {phrase}")
    assert not report.get("unmatched")


def test_all_featured_claims_pass_the_scope_guard(verifier):
    assert len(verifier.FEATURED) == 12
    assert all(not report.get("unmatched") for report in verifier.get_featured_claims())


def test_verdict_filters_compose_in_bowling_phase_and_player_comparison(verifier):
    bowl = verifier.verify("Bumrah is the best Indian death bowler against overseas batters")
    assert not bowl.get("unmatched")
    assert bowl["parsed_intent"]["claim_type"] == "bowler_in_phase"
    assert {("Bowler nationality", "Indian"), ("Batter nationality", "Overseas"), ("Phase", "Death")} <= {
        (chip["label"], chip["value"]) for chip in bowl["applied_filters"]
    }
    assert bowl["parsed_intent"]["entities"]["bowler_country"] == "Indian"
    assert bowl["parsed_intent"]["entities"]["batter_country"] == "Overseas"
    unfiltered = verifier.verify("Bumrah is the best death bowler")
    assert 0 < bowl["statistics"]["total_n"] < unfiltered["statistics"]["total_n"]

    compare = verifier.verify("Dhoni is better than Pollard against all-rounders")
    assert compare["parsed_intent"]["claim_type"] == "player_comparison"
    assert compare["parsed_intent"]["entities"]["bowler_role"] == "All-rounders"
    assert compare["statistics"]["sample_size"] < verifier.verify("Dhoni is better than Pollard")["statistics"]["sample_size"]


def test_standalone_leaderboard_execution_checks_scope(verifier):
    from models.leaderboard_qa import leaderboard_answer, parse_open_question

    text = "who scores fastest against Mystery Spinners"
    report = leaderboard_answer(text, parse_open_question(text), verifier)
    assert report["unmatched"] and report["unsupported_filter"] == "Mystery Spinners"
