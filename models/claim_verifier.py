"""Commentator claim fact-checker (ARCHITECTURE.md Sections 3.3 and 6B).

A claim goes through three steps:

1. Parse: resolve nicknames, grounds, bowling styles, phases, innings and
   seasons with alias tables, then pick one of 18 archetypes from which
   entities are present and a few keywords.
2. Measure: compute the claim's metric and a fair baseline. Baselines are
   matched on the mix of phases or seasons, so "struggles against spin" is
   not confused with "spin is mostly bowled in the middle overs" and "loves
   Chinnaswamy" is not confused with "played there in high-scoring seasons".
3. Judge: a z-test (or binomial test) with an effect-size floor turns the gap
   into CONFIRMED / PARTIALLY TRUE / BUSTED, or SMALL SAMPLE below a minimum n.
   With 300,000 balls almost any gap is "significant", so the floor stops a
   1% difference from confirming a claim nobody would make about 1%.
   BUSTED is reserved for evidence against the claim: a significant gap the
   other way, or a sample tight enough to rule out a gap as large as the floor.
   When the sample clears the minimum but the gap could still be noise either
   way, the verdict is UNPROVEN, because "we cannot tell" is not "it is false".
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
from scipy.stats import norm as normal, t as student_t

from models.common import (
    BATTING_ORDER_CTES,
    DEFAULT_DB,
    DEFAULT_MODEL_DIR,
    ORDER_BRACKET_SQL,
    connect,
    load_matches,
    load_players,
)
from models.delivery_filters import (
    BATTING_AVERAGES, BOWLING_GROUPS, BOWLING_STAT, FILTER_LABELS, FINISHER, MATCHUP, OWN_STYLE,
    PLAYER_FILTER_COLUMNS, PLAYER_RECORD, PLAYER_STAT,
    UNTESTABLE_PROSE, VENUE_COMPARISON, applied_filter_chips, bowling_mentions,
    detect_residual_unsupported_qualifier, matchup_clauses, metadata_predicate, named_limit_outside_entities,
    missing_player_stat, player_filters, season_mentions, team_locations, unresolved_context, unsupported_scope,
)
from models.entity_resolver import _COMMON_NAMES, _directory, entity_mentions
from models.player_names import display_name

EFFECT_FLOOR = 0.05      # a relative gap below 5% is not a story, however significant
MIN_BALLS = 60
MIN_H2H_BALLS = 30
DISMISSAL_WORDS = re.compile(r"\b(number|bunny|nemesis|owns?|wood|gets? (?:him )?out|dismiss\w*|wickets?|kryptonite)\b",
                             re.I)
FEATURED_SCHEMA_VERSION = 2
DISMISSAL_EFFECT_FLOOR = 0.20
BAT_PEER_STRATA = ["phase", "order_bracket", "season"]
LEFT_RIGHT_STRATA = ["phase", "season", "batter_hand", "bowling_type"]
ORDER_LABELS = {"Top 1-3": "#1–3", "Middle 4-6": "#4–6", "Lower 7+": "#7+"}
MIN_MATCHES = 15
MIN_INNINGS = 10
QUALIFY_BALLS = 250      # leaderboard qualification for rank claims

PHASES = ("Powerplay", "Middle", "Death")
BOWLING_TYPES = ("Right-arm Pace", "Left-arm Pace", "Off-spin", "Leg-spin", "Left-arm Orthodox",
                 "Left-arm Wrist-spin")
CATEGORY_OF = {"Right-arm Pace": "Pace", "Left-arm Pace": "Pace", "Off-spin": "Spin", "Leg-spin": "Spin",
               "Left-arm Orthodox": "Spin", "Left-arm Wrist-spin": "Spin"}
LEFT_ARM_SPIN = "Left-arm Spin"
LEFT_ARM_SPIN_TYPES = set(BOWLING_GROUPS[LEFT_ARM_SPIN])

PLAYER_ALIASES = {
    "ba607b88": ["virat kohli", "kohli", "virat", "vk", "king kohli", "chiku"],
    "4a8a2e3b": ["ms dhoni", "m s dhoni", "dhoni", "msd", "mahi", "thala", "captain cool"],
    "740742ef": ["rohit sharma", "rohit", "hitman", "ro-hit"],
    "462411b3": ["jasprit bumrah", "bumrah", "boom boom", "boom", "jassi", "jasprit"],
    "271f83cd": ["suryakumar yadav", "suryakumar", "surya", "sky"],
    "c4487b84": ["ab de villiers", "de villiers", "abd", "ab dev", "mr 360", "mr. 360"],
    "db584dad": ["chris gayle", "gayle", "universe boss"],
    "bbd41817": ["andre russell", "russell", "dre russ", "dre-russ", "russ"],
    "5f547c8b": ["rashid khan", "rashid"],
    "9d430b40": ["sunil narine", "narine"],
    "57ee1fde": ["yuzvendra chahal", "chahal", "yuzi", "yuzvendra"],
    "fe93fd9d": ["ravindra jadeja", "jadeja", "jaddu", "sir jadeja", "sir ravindra jadeja"],
    "dbe50b21": ["hardik pandya", "hardik", "pandya"],
    "919a3be2": ["rishabh pant", "pant", "rishabh"],
    "b4b99816": ["shubman gill", "gill", "shubman"],
    "6c19c6e5": ["yashasvi jaiswal", "jaiswal", "yashasvi"],
    "235c2bb6": ["heinrich klaasen", "klaasen", "klassen"],
    "99b75528": ["jos buttler", "buttler", "jos"],
    "dcce6f09": ["david warner", "warner"],
    "b681e71e": ["glenn maxwell", "maxwell", "maxi", "big show"],
    "1dc12ab9": ["suresh raina", "raina", "mr ipl", "mr. ipl", "chinna thala"],
    "a12e1d51": ["lasith malinga", "malinga", "mali"],
    "495d42a5": ["ravichandran ashwin", "r ashwin", "ashwin"],
    "2e81a32d": ["bhuvneshwar kumar", "bhuvneshwar", "bhuvi"],
    "a818c1be": ["trent boult", "boult"],
    "3fb19989": ["mitchell starc", "starc"],
    "ded9240e": ["pat cummins", "cummins"],
    "12b610c2": ["travis head", "head"],
    "b0482a1d": ["tilak varma", "tilak"],
    "0a509d6b": ["rinku singh", "rinku"],
    "2e171977": ["axar patel", "axar"],
    "5b8c830e": ["krunal pandya", "krunal"],
    "a757b0d8": ["kieron pollard", "pollard", "polly"],
    "8ba8195d": ["virender sehwag", "sehwag", "viru"],
    "0a476045": ["shikhar dhawan", "dhawan", "gabbar"],
    "b17e2f24": ["kl rahul", "k l rahul", "kl"],
    "a4cc73aa": ["sanju samson", "samson", "sanju"],
    "8d2c70ad": ["kuldeep yadav", "kuldeep"],
    "5b7ab5a9": ["varun chakravarthy", "chakravarthy", "varun cv"],
    "ce820073": ["sandeep sharma"],
    "f986ca1a": ["harshal patel", "harshal"],
}
GROUND_ALIASES = {
    "M. Chinnaswamy Stadium": ["chinnaswamy", "bengaluru", "bangalore"],
    "Wankhede Stadium": ["wankhede", "mumbai"],
    "M. A. Chidambaram Stadium": ["chepauk", "chidambaram", "chennai"],
    "Arun Jaitley Stadium": ["kotla", "feroz shah kotla", "arun jaitley", "delhi"],
    "Eden Gardens": ["eden gardens", "eden", "kolkata"],
    "Narendra Modi Stadium": ["motera", "narendra modi stadium", "ahmedabad"],
    "Rajiv Gandhi International Stadium": ["uppal", "rajiv gandhi", "hyderabad"],
    "BRSABV Ekana Cricket Stadium": ["ekana", "lucknow"],
    "Punjab Cricket Association IS Bindra Stadium": ["mohali", "pca stadium", "bindra", "punjab cricket association stadium"],
    "Sawai Mansingh Stadium": ["sawai mansingh", "jaipur", "sms stadium"],
    "Dubai International Cricket Stadium": ["dubai"],
    "Sharjah Cricket Stadium": ["sharjah"],
    "Sheikh Zayed Stadium": ["abu dhabi", "zayed"],
    "Maharashtra Cricket Association Stadium": ["pune", "gahunje"],
    "Dr. DY Patil Sports Academy": ["dy patil", "navi mumbai"],
    "Brabourne Stadium": ["brabourne", "cci"],
    "Himachal Pradesh Cricket Association Stadium": ["dharamsala", "dharamshala"],
    "Maharaja Yadavindra Singh International Cricket Stadium": ["mullanpur", "new chandigarh"],
    "ACA-VDCA Cricket Stadium": ["vizag", "visakhapatnam"],
    "Barsapara Cricket Stadium": ["guwahati", "barsapara"],
}
# Franchise -> the ways a claim names it, former names included. The data already stores every match under
# the current name (Delhi Daredevils are Delhi Capitals, Kings XI Punjab are Punjab Kings).
TEAM_ALIASES = {
    "Chennai Super Kings": ["chennai super kings", "chennai superkings", "super kings", "csk"],
    "Mumbai Indians": ["mumbai indians", "mi"],
    "Royal Challengers Bengaluru": ["royal challengers bengaluru", "royal challengers bangalore",
                                    "royal challengers", "rcb"],
    "Kolkata Knight Riders": ["kolkata knight riders", "knight riders", "kkr"],
    "Sunrisers Hyderabad": ["sunrisers hyderabad", "sunrisers", "srh"],
    "Rajasthan Royals": ["rajasthan royals", "royals", "rajasthan", "rr"],
    "Delhi Capitals": ["delhi capitals", "delhi daredevils", "daredevils", "capitals", "dc", "dd"],
    "Punjab Kings": ["punjab kings", "kings xi punjab", "kings xi", "kxip", "pbks", "punjab"],
    "Gujarat Titans": ["gujarat titans", "titans", "gt"],
    "Lucknow Super Giants": ["lucknow super giants", "super giants", "lsg"],
    "Deccan Chargers": ["deccan chargers", "deccan", "chargers"],
    "Pune Warriors": ["pune warriors india", "pune warriors", "pwi"],
    "Rising Pune Supergiant": ["rising pune supergiants", "rising pune supergiant", "rps"],
    "Gujarat Lions": ["gujarat lions"],
    "Kochi Tuskers Kerala": ["kochi tuskers kerala", "kochi tuskers", "tuskers", "ktk"],
}
TEAM_SHORT = {"Chennai Super Kings": "CSK", "Mumbai Indians": "MI", "Royal Challengers Bengaluru": "RCB",
              "Kolkata Knight Riders": "KKR", "Sunrisers Hyderabad": "SRH", "Rajasthan Royals": "RR",
              "Delhi Capitals": "DC", "Punjab Kings": "PBKS", "Gujarat Titans": "GT", "Lucknow Super Giants": "LSG",
              "Deccan Chargers": "Deccan", "Pune Warriors": "PWI", "Rising Pune Supergiant": "RPS",
              "Gujarat Lions": "GL", "Kochi Tuskers Kerala": "Kochi"}
TEAM_ALIAS_LIST = sorted(((a, team) for team, names in TEAM_ALIASES.items() for a in names), key=lambda x: -len(x[0]))
HOME_VENUE_PREFIXES = {
    "Chennai Super Kings": ("M. A. Chidambaram Stadium",),
    "Mumbai Indians": ("Wankhede Stadium",),
    "Royal Challengers Bengaluru": ("M. Chinnaswamy Stadium",),
    "Kolkata Knight Riders": ("Eden Gardens",),
    "Sunrisers Hyderabad": ("Rajiv Gandhi International Stadium",),
    "Rajasthan Royals": ("Sawai Mansingh Stadium",),
    "Delhi Capitals": ("Arun Jaitley Stadium", "Feroz Shah Kotla"),
    "Punjab Kings": ("Punjab Cricket Association IS Bindra Stadium", "Maharaja Yadavindra Singh International",
                     "Himachal Pradesh Cricket Association Stadium"),
    "Gujarat Titans": ("Narendra Modi Stadium",),
    "Lucknow Super Giants": ("BRSABV Ekana Cricket Stadium",),
    "Deccan Chargers": ("Rajiv Gandhi International Stadium",),
    "Pune Warriors": ("Maharashtra Cricket Association Stadium", "Dr. DY Patil Sports Academy"),
    "Rising Pune Supergiant": ("Maharashtra Cricket Association Stadium",),
    "Gujarat Lions": ("Saurashtra Cricket Association Stadium", "Green Park"),
    "Kochi Tuskers Kerala": ("Nehru Stadium", "Holkar Cricket Stadium"),
}
_WIN_LOSS = re.compile(r"\b(?:win\w*|won|los(?:e[sd]?|ing|t|ses)|loss(?:es)?)\b", re.I)

MIN_PLAYOFF_BALLS = 60
MIN_FINAL_BALLS = 40
MIN_PLAYOFF_MATCHES = 5
MIN_FINAL_MATCHES = 3
MIN_TEAM_H2H = 8
MIN_TEAM_MATCHES = 10
PLAYOFF_STAGES = ("Qualifier 1", "Eliminator", "Qualifier 2", "Final", "Semi Final", "Elimination Final",
                  "3rd Place Play-Off")
PACING_BUCKETS = ((0, 10, "Balls 1-10"), (10, 20, "Balls 11-20"), (20, 30, "Balls 21-30"), (30, 10_000, "Balls 31+"))
ERA_BINS, ERA_LABELS = [2007, 2012, 2017, 2022, 2030], ["2008-12", "2013-17", "2018-22", "2023-26"]

# "final" is also the end of an innings ("the final overs", "final ball"), which is a phase, not a match
_NOT_INNINGS_END = r"(?!\s+(?:\d+\s+|two\s+|three\s+|four\s+|five\s+|six\s+)?(?:overs?|balls?|wickets?|deliver\w*)\b)"
PLAYOFF_WORDS = re.compile(r"\b(play[- ]?offs?|knock[- ]?outs?|qualifiers?|eliminators?|semi[- ]?finals?|"
                           r"elimination finals?|finals?" + _NOT_INNINGS_END + r")\b")
OTHER_PLAYOFF_WORDS = re.compile(r"\b(play[- ]?offs?|knock[- ]?outs?|qualifiers?|eliminators?|semi[- ]?finals?|"
                                 r"elimination finals?)\b")
FINAL_WORD = re.compile(r"\bfinals?" + _NOT_INNINGS_END + r"\b")
BATTING_AVERAGE_QUERY = re.compile(r"\b(?:batting average|average(?:\s+(?:in|at|against|during|vs)\b|(?=[?.!]*\s*$)))", re.I)
# a change over time needs both a word for the change and a point in time it is measured from
FORM_CHANGE = re.compile(r"\b(improv\w*|declin\w*|transform\w*|reinvent\w*|regress\w*|fallen off|fell off|"
                         r"falling off|dropped off|changed|evolved|better|worse|faster|slower|quicker|"
                         r"more aggressive|less aggressive|more attacking|stepped up|upped|lost (?:his|it)|"
                         r"gone downhill|got better|got worse)\b")
FORM_WHEN = re.compile(r"\b((?:since|after|from|post)\s+(?:the\s+)?(?:ipl\s+)?20[0-2]\d|impact[- ]player|"
                       r"recent (?:seasons?|years?)|recently|lately|of late|these days|nowadays|"
                       r"(?:last|past) (?:two|three|four|2|3|4) (?:seasons|years))\b")
FORM_UP = re.compile(r"\b(improv\w*|transform\w*|reinvent\w*|better|faster|quicker|more aggressive|"
                     r"more attacking|stepped up|upped|got better|evolved)\b")
FORM_DOWN = re.compile(r"\b(declin\w*|regress\w*|fallen off|fell off|falling off|dropped off|worse|slower|"
                       r"less aggressive|lost (?:his|it)|gone downhill|got worse)\b")
PACING_EARLY_FAST = re.compile(r"\b(fast starter|fast start\w*|starts? fast|quick starter|quick start\w*|"
                               r"starts? quick\w*|flying start\w*|from ball one|from ball 1|from the first ball|"
                               r"from the start|from the outset|from the word go|straight away|right away|"
                               r"attacks? early|goes? hard early)\b")
PACING_EARLY_SLOW = re.compile(r"\b(slow starter|slow start\w*|starts? slow\w*|takes? (?:his |some |a while |a long )?"
                               r"(?:time|a while) to (?:settle|get going|get in)|struggles? early|gets? out early|"
                               r"falls? early|dismissed early|vulnerable early|out early|slow early)\b")
PACING_EARLY_ANY = re.compile(r"\b(first (?:\d+|five|ten|fifteen|twenty) balls|early in (?:his|the|an|their) innings|"
                              r"early on|start of (?:his|the|an) innings|new to the crease|before he is set|"
                              r"before he's set)\b")
PACING_SET = re.compile(r"\b(after (?:\d+|ten|fifteen|twenty|thirty) balls|once (?:he is |he's |he gets |)set|"
                        r"when (?:he is |he's |)set|once settled|once in|gets? set|explod\w* after|"
                        r"late acceleration)\b")
PACING_SET_GENERIC = re.compile(r"\b(accelerat\w*|gears? up|shifts? gears?|changes? gears?|kicks? on|takes? off)\b")
EARLY_OUT = re.compile(r"\b(gets? out early|falls? early|dismissed early|vulnerable early|out early)\b")
NUM_WORDS = {"five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30}
# a franchise "choking" or "big-match" side is a claim about the knockouts even without the word "playoffs"
TEAM_BIG_MATCH = re.compile(r"\b(chok\w*|bottl\w*|big[- ]match\w*|big games?|big occasions?|crunch (?:games?|matches)|"
                            r"pressure (?:games?|matches)|when it matters)\b")
TEAM_ERA_WORDS = re.compile(r"\b(impact player|era|run rate|totals?|scores?|200|inflat\w*|batting has)\b")
# which way a knockout claim points: "big-match player" says better than usual, "chokes" says worse
KO_UP = re.compile(r"\b(clutch|big[- ]match\w*|thriv\w*|step\w* up|deliver\w*|rises?|dominat\w*|excel\w*|"
                   r"brilliant|best|better|loves?|great|stars?|wins?)\b")
KO_DOWN = re.compile(r"\b(chok\w*|fail\w*|flop\w*|struggl\w*|disappoint\w*|poor|worse|freez\w*|bottl\w*|"
                     r"crumbl\w*|wilt\w*|go(?:es)? missing|goes quiet|los\w+)\b")
# Pattern 18: a left-handed and a right-handed batter together at the crease, against two batters of the same hand.
# "Left right and centre" is an idiom for "everywhere", not a batting pair.
LR_PAIR = re.compile(r"\b(?:left[- ]right(?! and cent(?:re|er))|right[- ]left(?! and cent(?:re|er))|lhb ?[-/] ?rhb|"
                     r"rhb ?[-/] ?lhb|lefty[- ]righty|righty[- ]lefty|mixed[- ]hand\w*)\b")
# the spelled-out forms read as a pairing only beside a word that says so ("left-hand right-hand combination")
LR_PAIR_LONG = re.compile(r"\b(?:left[- ]hand\w*[- ](?:and[- ]|or[- ])?right[- ]hand\w*|"
                          r"right[- ]hand\w*[- ](?:and[- ]|or[- ])?left[- ]hand\w*)\b")
SAME_PAIR = re.compile(r"\b(?:same[- ]hand\w*|two left[- ]handers|two right[- ]handers)\b")
PAIR_WORDS = re.compile(r"\b(?:partnerships?|combinations?|combos?|pairs?|pairings?|duos?|at the crease|together)\b")
LR_DOT_CUE = re.compile(r"\b(?:dot[- ]?balls?|dots|rotat\w* (?:the )?strike|strike rotation)\b")
LR_DOTS_DOWN = re.compile(r"\b(?:reduc\w*|fewer|less|lower\w*|cuts?|minimi[sz]\w*|avoid\w*|rotat\w*|limit\w*)\b")
LR_DOTS_UP = re.compile(r"\b(?:more|increas\w*|higher|extra)\b")
LR_WORSE = re.compile(r"\b(?:struggl\w*|slower|worse|easier to bowl|easy to bowl|less effective|scores? less|"
                      r"fewer runs|stall\w*|stagnat\w*|disadvantage\w*)\b")
# "overrated" says the effect is smaller than people think: tested as "no difference", like "is a myth"
LR_NULL = re.compile(r"\b(?:overrated|overblown|myth)\b")

NEGATOR = re.compile(r"\b(not|never|isn't|aren't|wasn't|doesn't|don't|hasn't|haven't|hardly|no longer|far from)\b")
AGAINST = re.compile(r"\b(against|vs\.?|versus|facing|off)\b")

# (alias, bowling_type or category). Longest aliases are matched first.
PHASE_ALIASES = [
    ("power play", "Powerplay"), ("powerplay", "Powerplay"), ("first six overs", "Powerplay"),
    ("opening overs", "Powerplay"), ("pp", "Powerplay"), ("middle overs", "Middle"), ("middle phase", "Middle"),
    ("middle-overs", "Middle"), ("in the middle", "Middle"), ("in middle", "Middle"),
    ("death overs", "Death"), ("at the death", "Death"), ("death bowler", "Death"),
    ("death", "Death"), ("slog overs", "Death"), ("final overs", "Death"),
    ("last 5 overs", "Death"), ("last five overs", "Death"),
]

NEG_WORDS = ["struggle", "weak", "poor", "can't", "cannot", "cant ", "fail", "vulnerab", "trouble", "bad ",
             "worse", "slow", "falls to", "bunny", "nemesis", "suffer", "flop", "woeful", "tough",
             "hard to", "difficult", "doesn't like", "does not like", "dislike", "liability", "overrated",
             "low-scoring", "low scoring", "harder", " less", "lower", "fewer", "decline", "drop", "down",
             "choke", "choking", "bottle", "bottling", "crumbl", "wilt", "buckle", "cracks", "cracked", "freez",
             "froze", "expensive", "costly", "leak", "worst"]
# Words are matched as substrings, so a few carry a leading space to stay whole words: bare "king" sits
# inside "choking" and "striking", "less" inside "ruthless", "rise" inside "surprisingly", "love" in "gloves".
POS_WORDS = ["dominat", "destroy", " love", "feast", "thriv", "excel", "better", "best", "strong", "good",
             "flourish", "murder", "smash", " king", "master", "great", "brilliant", "boss", " owns", "owner",
             "high-scoring", "high scoring", "economical", "miserly",
             "has the wood", "has the number", "number over", "favour", "favor", "paradise", "heaven", "advantage",
             "more", "higher", "inflat", "increas", " rise", " rising", "up ", "explod", "explosive", "clutch", "match-winner",
             "match winner", "impact", "elite", "deadly", "lethal", "effective", "superb", "prefer", "easier",
             "loves", "tears", "dangerous", "destructive", "devastating", "crucial", "matters", "key", "big"]
NULL_WORDS = ["doesn't matter", "does not matter", "no advantage", "no difference", "makes no difference",
              "irrelevant", "is a myth", "lottery", "no impact", "no different", "just as good", "just as well",
              "equally good", "equally well", "equally effective"]
# "is not clutch", "isn't that good against spin", "less effective", "least economical": the judgement
# word after a negator means its opposite ("at least as good" is not a negation)
NEGATED = re.compile(r"\b(?:not|never|isn't|aren't|wasn't|ain't|no longer|hardly|far from|anything but|less|"
                     r"(?<!at )least)\s+"
                     r"(?:(?:a|an|the|that|so|very|really|as|been|exactly|particularly|especially|much of a)\s+)*"
                     r"([\w'-]+)")
SUPERLATIVE = re.compile(r"\b(most|best|greatest|highest|top|no\.? ?1|number one|#1|biggest|deadliest|finest|"
                         r"ultimate|unmatched|king of|worst|weakest|poorest|slowest|(?<!at )least)\b")
BOWLER_WORDS = re.compile(r"\b(bowl|bowler|bowling|bowls|economy|economical|wickets?|spell|death bowler|"
                          r"concede|concedes|defend)\w*")
# Match rate phrases before count nouns so that 'fewer runs per wicket' keeps its denominator.
_H2H_METRICS = tuple((metric, re.compile(rf"\b(?:{pattern})\b")) for metric, pattern in (
    ("bowling_avg", r"bowling (?:averages?|avg)|runs per wicket|"
                    r"averages? (?:less|fewer|lower|better|more|higher|worse) with the ball"),
    ("bowling_sr", r"(?:bowling|ball) (?:strike[ -]rate|sr)|balls per wicket|"
                   r"(?:a )?wicket every(?: (?:fewer|more|less) (?:legal )?balls)?"),
    ("wicket_frequency", r"(?:(?:takes?|gets?) wickets|dismiss(?:es)? batters) (?:more often|less often|faster|slower)|"
                         r"strikes? (?:more|less) often with the ball|wickets per ball|(?:more|less) frequent wicket[- ]taker"),
    ("economy", r"(?:bowling )?economy|econ|rpo|runs per over|(?:economical|restrictive|tighter)(?: bowler)?"),
    ("average", r"batting (?:averages?|avg)|runs per dismissal"),
    ("strike_rate", r"(?:batting )?(?:strike[ -]rate|sr)|(?:scores?|strikes?) (?:faster|slower)"),
    ("role_average", r"averages?|avg"),
    ("role_frequency", r"strikes? (?:more|less) often"),
    ("wickets", r"(?:total )?wickets|wicket[- ]takers?"),
    ("runs", r"(?:total )?runs|outscores?|outscored|outscoring"),
    ("sixes", r"(?:total )?sixes|six[- ]hitters?"),
    ("fours", r"(?:total )?fours"),
    ("boundaries", r"(?:total )?boundaries"),
    ("adjusted_economy", r"bowlers?"),
    ("adjusted_strike_rate", r"batters?|batsm[ae]n|openers?|finishers?|chasers?"),
    ("clutch", r"clutch(?: wpa)?"),
))
_H2H_BOWLING = {"bowling_avg", "bowling_sr", "economy", "wickets", "adjusted_economy"}
_H2H_WORDS = set("""
    a an the has have had is was were are be been being does do did not never isn't doesn't didn't
    it who which what show compare fact-check verify both and or between vs versus v than against off facing
    at in on over under during for from since through until before after while when with by as of to
    more most less least fewer fewest higher highest lower lowest greater better best worse worst faster slower
    take takes taken took get gets hit hits hitting score scores scored scoring
    all all-time time career ipl history overall only respectively
    often always usually generally consistently clearly really much significantly ever
""".split())
_H2H_WORDS_PATTERN = re.compile(r"\b[\w]+(?:[-'][\w]+)*\b")
_RUNS_CONCEDED = re.compile(r"\b(?:conced(?:e|es|ed|ing)|giv(?:e|es|ing) away|gave away)\b")
_H2H_VERSUS = re.compile(r"\b(?:vs\.?|versus)\s")
_H2H_METRIC_QUERY = re.compile(r"^\s*#+\s+(?:vs\.?|versus)\s+#+[\s:,-]+(?P<metric>\w.*)")


def is_two_player_metric_query(entity_mask: str) -> bool:
    query = _H2H_METRIC_QUERY.search(entity_mask.lower())
    return bool(query and any(pattern.search(query["metric"]) for _, pattern in _H2H_METRICS))


# "Eden Gardens is a batting paradise" is a claim about how fast runs come, not about who wins the chase
GROUND_SCORING = re.compile(
    r"(high[- ]scoring|low[- ]scoring|run[- ]?fest|batting (paradise|heaven|track|wicket|beauty)|"
    r"(batters?|batsm[ae]n|bowlers?)'?s?'? (paradise|heaven|graveyard|nightmare)|graveyard|"
    r"(batting|batter|batsman|bowler|bowling)[- ]friendly|flat (track|deck|pitch|wicket)|\broad\b|belter|"
    r"featherbed|(small|short|big|long|large) boundar|runs? (flow|galore)|\bscor|\btotals?\b|run[- ]rate|\bsix|"
    r"(hard|tough|difficult|easy) to (score|bat))")
# the phrasings above that mean runs are scarce, whatever the generic positive/negative words say
GROUND_LOW_SCORING = re.compile(
    r"(low[- ]scoring|bowlers?'?s?'? (paradise|heaven)|(bowler|bowling)[- ]friendly|graveyard for bat|"
    r"(batters?|batsm[ae]n)'?s?'? (graveyard|nightmare)|(big|long|large) boundar|"
    r"(hard|tough|difficult) to (score|bat))")


def _norm(text: str) -> str:
    t = text.translate(str.maketrans("’‘–—−", "''---"))
    t = re.sub(r"[^\w\s'\-.#/+=<>]", " ", t)
    return " " + re.sub(r"\s+", " ", t).strip() + " "


def _find(text: str, phrase: str) -> int:
    if phrase not in text:
        return -1
    m = re.search(r"(?<![\w-])" + re.escape(phrase) + r"(?![\w-])", text)
    return m.start() if m else -1


def _z_to_p(z: float) -> float:
    return float(2 * normal.sf(abs(z))) if np.isfinite(z) else 1.0


def _count_z(k: float, n: int, base: float, base_var: float = 0.0) -> float:
    """z for k wins in n matches against a rate of `base`, with half a match taken off the gap.

    Wins come in whole matches, so the bell curve makes a count look rarer than it is unless the gap is
    first shrunk by half a match (the continuity correction). Without it 10 toss wins in 15 read as
    p = 0.20, enough for "partially true"; counted exactly the figure is 0.30, which is what this gives.

    `base_var` is the variance of `base` itself when it was measured rather than known. A coin is 50%
    by definition; "what chasing sides win elsewhere in the same seasons" comes from 50-70 matches a
    season and has an error of its own. Left out, pretend grounds made of random matches were called
    different from the league 5.9% of the time at the busiest ground's size; with it, 3.1-4.1%.
    """
    if not n or not 0 < base < 1:
        return 0.0
    gap = k - n * base
    return math.copysign(max(abs(gap) - 0.5, 0.0), gap) / math.sqrt(n * base * (1 - base) + n * n * base_var)


def _count_interval(k: float, n: int) -> tuple[float, float]:
    """The 95% range for a win rate seen as k wins in n matches.

    It holds every rate that _count_z would not call different from k in n at p < 0.05, so for a fixed
    baseline the interval and the test cannot disagree. The textbook rate +/- 1.96 * sqrt(rate * (1 -
    rate) / n) can: it collapses to a single point at 0 or n wins and can run below 0% or above 100%.
    (This is the Wilson score interval with a continuity correction.)
    """
    if not n:
        return float("nan"), float("nan")
    z = normal.isf(0.025)

    def edge(a: float, side: int) -> float:
        return (2 * a + z * z + side * z * math.sqrt(z * z + 4 * a * (1 - a / n))) / (2 * (n + z * z))

    return (max(edge(k - 0.5, -1), 0.0) if k > 0 else 0.0), (min(edge(k + 0.5, 1), 1.0) if k < n else 1.0)


def _r(x, nd=1):
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return x
    return None if not math.isfinite(f) else round(f, nd)


def _t_to_p(z: float, units: int) -> float:
    """Two-sided p-value for a statistic built on `units` independent units (matches, innings).

    Student's t rather than the normal curve: with 8 matches a z of 2.1 is p = 0.07, not 0.04.
    """
    if not np.isfinite(z) or units < 2:
        return 1.0
    return float(2 * student_t.sf(abs(z), units - 1))


def _match_se(parts: list[tuple[np.ndarray, np.ndarray]]) -> tuple[float, int]:
    """Standard error of an estimate with matches, not balls, as the independent unit.

    `parts` holds (match codes, each row's pull on the estimate) for every group of rows feeding it.
    The pulls are summed inside a match before squaring, so whatever the balls of one match share
    (the pitch, the dew, a batter's form that day) is counted once instead of once per ball.
    Returns the standard error and the number of matches.
    """
    codes = np.concatenate([c for c, _ in parts])
    pull = np.concatenate([i for _, i in parts])
    if not len(codes):
        return float("nan"), 0
    per_match = np.bincount(codes, weights=pull)
    g = int((np.bincount(codes) > 0).sum())
    if g < 2:
        return float("nan"), g
    return math.sqrt(g / (g - 1) * float((per_match ** 2).sum())), g


class _Cmp:
    """Mean of `val` in group A against a baseline pool matched on `strata` mix.

    When the rows carry a match code (`mcode`, set on every delivery), the standard errors treat
    matches as the independent unit. Measured on this data, the ball-level formula understated them
    by 10-20% for one player's balls and by 50-90% for whole-ground or whole-era comparisons, which
    is the difference between "significant" and not for a borderline claim. The larger of the two
    errors is used, so a lucky run of matches cannot make a result look tighter than the balls allow.
    Frames with one row per match or innings have no `mcode` and each row is its own unit.
    """

    def __init__(self, A: pd.DataFrame, B: pd.DataFrame, val: str, strata: list[str] | None,
                 *, keep_influence: bool = False):
        self.total_n = len(A)
        x = A[val].to_numpy()
        y = B[val].to_numpy()
        ca = A.mcode.to_numpy() if "mcode" in A else None
        cb = B.mcode.to_numpy() if "mcode" in B else None
        if strata:
            ia, ib, size = self._codes(A, B, strata)
            na = np.bincount(ia, minlength=size)
            nb = np.bincount(ib, minlength=size)
            supported = (na > 0) & (nb >= 2)
            supported[0] = False  # missing stratum labels
            use_b = supported[ib]
            y, ib = y[use_b], ib[use_b]
            if cb is not None:
                cb = cb[use_b]
                # Pick any reference match in each cell. A second match is
                # present if any row disagrees with that representative.
                representative = np.zeros(size, dtype=cb.dtype)
                representative[ib] = cb
                supported &= np.bincount(ib[cb != representative[ib]], minlength=size) > 0
                keep = supported[ib]
                if not keep.all():
                    y, ib, cb = y[keep], ib[keep], cb[keep]
            self.covered = supported[ia]
            x, ia = x[self.covered], ia[self.covered]
            if ca is not None:
                ca = ca[self.covered]
            y = y.astype(float, copy=False)
            means = np.bincount(ib, weights=y, minlength=size) / np.maximum(nb, 1)
            mu = means[ia]
            weights = na / np.maximum(nb, 1) / max(len(x), 1)
            pull_b = (y - means[ib]) * weights[ib]
            correction = (nb / np.maximum(nb - 1, 1))[ib]
            self.b = float(mu.mean()) if len(mu) else float("nan")
        else:
            self.covered = np.ones(len(x), dtype=bool)
            self.b = float(y.mean()) if len(y) else float("nan")
            mu = self.b
            correction = len(y) / max(len(y) - 1, 1)
            pull_b = (y - self.b) / max(len(y), 1)
        self.n = self.covered_n = len(x)
        self.reference_n = len(y)
        self.a = float(x.mean()) if self.n else float("nan")
        pull_a = (x - self.a) / max(self.n, 1)
        # Center the contrast within its strata so fluctuations in the mix add no uncertainty.
        pull_d = (x - mu - (self.a - self.b)) / max(self.n, 1) if np.isfinite(self.b) else pull_a
        units = self.n
        small = self.n / (self.n - 1) if self.n > 1 else float("nan")
        va, vd = float((pull_a ** 2).sum()) * small, float((pull_d ** 2).sum()) * small
        vb = float((pull_b ** 2 * correction).sum())
        se_a = math.sqrt(va) if np.isfinite(va) else float("nan")
        se = math.sqrt(vd + vb) if np.isfinite(vd) else float("nan")
        if ca is not None and self.n:
            m_se_a, units = _match_se([(ca, pull_a)])
            if cb is not None:
                m_se, _ = _match_se([(ca, pull_d), (cb, -pull_b)])
            else:
                m_se = math.sqrt(_match_se([(ca, pull_d)])[0] ** 2 + vb)
            # one match is one reading: there is no spread to estimate, so nothing can be concluded
            se_a = max(se_a, m_se_a) if units >= 2 else float("nan")
            se = max(se, m_se) if units >= 2 else float("nan")
        self.units = units
        self.se_a = se_a
        self.se = se          # error of the gap a - b, for gaps compared across periods (_form_shift)
        # an error of 1e-12 is rounding left over from a spread of exactly zero, not a measurement
        self.z = (self.a - self.b) / se if np.isfinite(se) and se > 1e-12 and np.isfinite(self.b) else 0.0
        self.p = _t_to_p(self.z, units) if self.z else 1.0
        self.rel = (self.a - self.b) / self.b if self.b and np.isfinite(self.b) else 0.0
        if keep_influence:
            self.influence = [(ca, pull_d), (cb, -pull_b)]

    @staticmethod
    def _codes(a: pd.DataFrame, b: pd.DataFrame, strata: list[str]):
        """Pack the small cricket dimensions into integers, with zero reserved for missing values."""
        if strata == BAT_PEER_STRATA and "_bat_peer_cell" in a and "_bat_peer_cell" in b:
            ac = a["_bat_peer_cell"].to_numpy(dtype=np.intp)
            bc = b["_bat_peer_cell"].to_numpy(dtype=np.intp)
            return ac, bc, int(max(ac.max(initial=0), bc.max(initial=0))) + 1
        ac, bc = np.zeros(len(a), dtype=np.intp), np.zeros(len(b), dtype=np.intp)
        missing_a, missing_b = None, None
        size = 1
        for key in strata:
            left, right = a[key], b[key]
            if (isinstance(left.dtype, pd.CategoricalDtype) and isinstance(right.dtype, pd.CategoricalDtype)
                    and left.cat.categories.equals(right.cat.categories)):
                lc, rc = left.cat.codes.to_numpy(), right.cat.codes.to_numpy()
                width = len(left.cat.categories)
            elif (isinstance(left.dtype, np.dtype) and left.dtype.kind in "iu"
                  and isinstance(right.dtype, np.dtype) and right.dtype.kind in "iu" and len(a) and len(b)):
                lo, hi = min(int(left.min()), int(right.min())), max(int(left.max()), int(right.max()))
                if hi - lo <= 100:
                    lc, rc = left.to_numpy(dtype=np.intp) - lo, right.to_numpy(dtype=np.intp) - lo
                    width = hi - lo + 1
                else:
                    lc, labels = pd.factorize(left)
                    rc, width = labels.get_indexer(right), len(labels)
            else:
                lc, labels = pd.factorize(left)
                rc, width = labels.get_indexer(right), len(labels)
            if lc.min(initial=0) < 0:
                missing_a = lc < 0 if missing_a is None else missing_a | (lc < 0)
            if rc.min(initial=0) < 0:
                missing_b = rc < 0 if missing_b is None else missing_b | (rc < 0)
            width = max(width, 1)
            ac *= width
            bc *= width
            ac += lc
            bc += rc
            size *= width
        ac += 1
        bc += 1
        if missing_a is not None:
            ac[missing_a] = 0
        if missing_b is not None:
            bc[missing_b] = 0
        return ac, bc, size + 1


def _metric(label, actual, baseline, unit="", nd=1):
    a, b = _r(actual, nd), _r(baseline, nd)
    return {"label": label, "actual": a, "baseline": b,
            "delta": None if a is None or b is None else round(a - b, nd), "unit": unit}


class ClaimVerifier:
    def __init__(self, db_path: str | Path = DEFAULT_DB, model_dir: str | Path = DEFAULT_MODEL_DIR,
                 impact_provider: Callable[[], object] | None = None) -> None:
        self.db_path = db_path
        self.model_dir = Path(model_dir)
        self._impact_provider = impact_provider
        categories = {"match_id", "batter_id", "non_striker_id", "bowler_id", "batting_team", "bowling_team",
                      "venue_canonical", "phase", "bowling_type", "bowling_category", "batter_hand",
                      "player_out_id", "wicket_kind"}
        with connect(db_path) as con:
            deliveries = con.sql(
                f"""
                WITH {BATTING_ORDER_CTES}
                SELECT match_id, season::SMALLINT AS season, venue_canonical, innings::TINYINT AS innings,
                       phase, batting_team, bowling_team, batter_id, batter_hand, non_striker_id, bowler_id,
                       bowling_type, bowling_category, runs_batter::SMALLINT AS runs_batter,
                       runs_total::SMALLINT AS runs_total, runs_conceded::SMALLINT AS bowler_runs,
                       is_legal_ball, is_batter_ball, is_six, is_dot,
                       (is_four OR is_six) AS is_boundary, is_bowler_wicket,
                       player_out_id, wicket_kind,
                       date_diff('day', DATE '2000-01-01', date)::INTEGER AS match_day,
                       over_num::TINYINT AS over_num, ball_in_over::SMALLINT AS ball_in_over,
                       bat_pos, {ORDER_BRACKET_SQL} AS order_bracket
                FROM deliveries AS d
                JOIN batting_order AS o USING (match_id, innings)
                WHERE o.player_id = d.batter_id AND innings IN (1, 2) AND NOT is_super_over
                """
            ).to_arrow_table()
        # Encode repeated labels before creating pandas objects for nearly 300,000 deliveries.
        d = pa.table({
            name: column.dictionary_encode() if name in categories else column
            for name, column in zip(deliveries.column_names, deliveries.columns)
        }).to_pandas(split_blocks=True, use_threads=False)
        del deliveries
        # Sorting compact columns leaves DuckDB's limited buffer pool available to other requests.
        d["match_id"] = d.match_id.cat.reorder_categories(sorted(d.match_id.cat.categories))
        d = d.sort_values(["match_day", "match_id", "innings", "over_num", "ball_in_over"], ignore_index=True)
        d = d.drop(columns=["match_day", "ball_in_over"])
        d["order_bracket"] = d["order_bracket"].astype("category")
        d["_bat_peer_cell"] = _Cmp._codes(d, d.iloc[:0], BAT_PEER_STRATA)[0]
        d["mcode"] = d.match_id.cat.codes.astype(np.intp)
        d["rpb"] = d.runs_batter
        d["out"], d["bout"] = self._dismissals_on_faced_balls(d)
        for short, flag in (("isdot", "is_dot"), ("bnd", "is_boundary"), ("six", "is_six"), ("bwk", "is_bowler_wicket")):
            d[short] = d[flag].astype("int8")
        d["brun"] = d.bowler_runs
        d["rt"] = d.runs_total
        # Balls faced before the current ball in the same innings.
        ib = d.is_batter_ball.astype("int16")
        d["bfb"] = (ib.groupby([d.mcode, d.innings, d.batter_id], observed=True, sort=False).cumsum() - ib)
        self.stages = self._load_stages(db_path)
        stage = self.stages.set_index("match_id")["stage"] if len(self.stages) else pd.Series(dtype=object)
        d["stage"] = d["match_id"].map(stage).astype("string").fillna("League").astype("category")
        d["playoff"] = d["stage"] != "League"
        self.matches = load_matches(db_path)
        self.first_season, self.latest_season = int(self.matches.season.min()), int(self.matches.season.max())
        pl = load_players(db_path).set_index("player_id")
        self.pl = pl
        # The delivery frames share the player-ID dictionaries. Store each filter's flags once
        # per player ID and reuse the existing delivery codes to index them.
        self._metadata_filters = {}
        self._nullable_player_ids = {field for field in ("batter_id", "bowler_id") if d[field].hasnans}
        for key, source in PLAYER_FILTER_COLUMNS.items():
            player_ids = d[f"{key.split('_')[0]}_id"].cat.categories
            metadata = pl[source].reindex(player_ids).astype("category")
            predicates = {}
            for label in FILTER_LABELS[source]:
                test, values = metadata_predicate(key, label)
                flags = metadata.isin(values)
                if test == "outside":
                    flags = metadata.notna() & ~flags
                predicates[label] = pa.array(flags.to_numpy(dtype=np.uint8))
            self._metadata_filters[key] = predicates
        bat_cols = ["match_id", "mcode", "season", "venue_canonical", "innings", "phase", "batting_team", "bowling_team",
                    "batter_id", "batter_hand", "bowler_id", "bowling_type", "bowling_category",
                    "player_out_id", "wicket_kind",
                    "rpb", "out", "bout", "isdot", "bnd", "six", "bfb", "stage", "playoff",
                    "bat_pos", "order_bracket", "_bat_peer_cell"]
        folded = self._per_legal_ball(d)
        bowl_cols = ["match_id", "mcode", "season", "venue_canonical", "innings", "phase", "batting_team", "bowling_team",
                     "batter_id", "batter_hand", "bowler_id", "bowling_type", "bowling_category",
                     "isdot", "bnd", "six", "bwk", "brun", "rt", "stage", "playoff",
                     "bat_pos", "order_bracket", "over_num", "_bat_peer_cell"]
        folded_cols = ["brun", "bwk", "rt"]
        self.bowl = d.loc[folded.index, [col for col in bowl_cols if col not in folded_cols]].join(folded[folded_cols])
        bat_mask = d["is_batter_ball"]
        self.bat = d.loc[bat_mask, bat_cols].copy()
        # the partner's hand, for left-right partnership claims; both hands are known on 99.99% of faced balls
        self.bat["non_striker_hand"] = d.loc[bat_mask, "non_striker_id"].map(pl["batting_hand"]).astype("category")
        self.bat_balls = self.bat.groupby("batter_id", observed=True).size()
        self.bowl_balls = self.bowl.groupby("bowler_id", observed=True).size()
        d_cols = ["match_id", "season", "venue_canonical", "innings", "phase", "bowler_id",
                  "bowling_type", "bowling_category", "stage", "playoff",
                  "runs_total", "bowler_runs", "is_legal_ball", "is_batter_ball", "is_bowler_wicket",
                  "player_out_id", "wicket_kind", "brun", "bwk", "out", "bout"]
        self.d = d[d_cols].copy()
        del d
        self._impact = None
        self._featured: list[dict] | None = None

    # ------------------------------------------------------------------ frames
    @staticmethod
    def _load_stages(db_path) -> pd.DataFrame:
        """Which stage of the season each match was (League, Qualifier 1, Final, ...).

        An older database without the table gets an empty frame, so every match reads as League and the
        playoff claims answer "small sample" rather than the whole verifier failing to start.
        """
        try:
            with connect(db_path) as con:
                return con.execute("SELECT match_id, stage, is_playoff FROM match_stages").df()
        except Exception:      # noqa: BLE001 - missing table or file: no stages known
            return pd.DataFrame({"match_id": pd.Series(dtype=str), "stage": pd.Series(dtype=str),
                                 "is_playoff": pd.Series(dtype=bool)})

    @staticmethod
    def _dismissals_on_faced_balls(d: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        """Every dismissal, carried by a ball the dismissed batter faced, so batting rates stay per ball faced.

        A batting average is runs per dismissal, and a batter can be out on a ball he did not face: run
        out at the non-striker's end, or stumped or run out off a wide (617 of 14,655 dismissals).
        Counting only the balls he faced would lose those and make his average too high. Each one is
        moved to the last ball he faced in that innings, in the same phase when he faced one there, so
        the plain mean of `out` over balls faced is dismissals per ball and runs / `out` is the average
        a scorecard gives. Retired hurt is not a dismissal; retired out is.

        `bout` is the same idea for the dismissals a bowler is credited with (no run-outs), used when a
        claim is about a kind of bowling or one bowler: a stumping off a wide moves to the last ball the
        batter faced from that same bowler in the innings.

        What cannot be placed is left out: a batter out before facing a ball that innings (55 of the
        617) has no ball to carry it, and nor has one stumped off a wide from a bowler he never faced
        that innings (6 of 13,460 bowler-credited dismissals).
        """
        n = len(d)
        pos = np.arange(n)
        faced = d.is_batter_ball.to_numpy(bool)
        who = d.player_out_id.to_numpy(object)
        gone = d.player_out_id.notna().to_numpy() & ~d.wicket_kind.isin(["retired hurt", "retired not out"]).to_numpy()
        striker = gone & (who == d.batter_id.to_numpy(object))
        credited = d.is_bowler_wicket.to_numpy(bool) & striker
        fb = d.loc[faced, ["mcode", "innings", "batter_id", "phase", "bowler_id"]].assign(pos=pos[faced])

        def last_faced(rows: np.ndarray, keys: list[str]) -> np.ndarray:
            """Row number of the last ball the dismissed batter faced sharing `keys` with each dismissal; -1 if none."""
            last = fb.groupby(keys, observed=True).pos.max()
            asked = d.loc[rows, [k for k in keys if k != "batter_id"]].assign(batter_id=who[rows])[keys]
            return last.reindex(pd.MultiIndex.from_frame(asked)).fillna(-1).to_numpy(int)

        def carried(rows: np.ndarray, tiers: list[list[str]]) -> np.ndarray:
            at = np.where(faced[rows] & striker[rows], pos[rows], -1)      # out on a ball he faced: it stays there
            for keys in tiers:
                todo = at < 0
                if todo.any():
                    at[todo] = last_faced(rows[todo], keys)
            out = np.zeros(n, dtype=np.int8)
            np.add.at(out, at[at >= 0], 1)
            return out

        inn = ["mcode", "innings", "batter_id"]
        return (carried(np.flatnonzero(gone), [inn + ["phase"], inn]),
                carried(np.flatnonzero(credited), [inn + ["bowler_id", "phase"], inn + ["bowler_id"]]))

    @staticmethod
    def _per_legal_ball(d: pd.DataFrame) -> pd.DataFrame:
        """One row per legal ball, carrying what the wides and no-balls bowled before it cost.

        An over is six legal balls however many deliveries it takes, so economy is runs per legal ball.
        Averaging over deliveries flatters a bowler who bowls wides, because each wide is one more
        "ball" to spread the runs over, and two bowlers cannot then be compared on one scale. With the
        extras folded into the legal ball that followed them, six times the plain mean of `brun` is the
        economy rate and 1 / mean of `bwk` is balls per wicket, so _Cmp and _rank apply as they are.

        A bowler whose only delivery in an innings was a wide has no legal ball to carry it. That happens
        once in the data (a one-run wide that won a chase in 2012) and that run is left out.
        """
        spell = [d.mcode, d.innings, d.bowler_id]          # rows arrive ball by ball, so "next" is in the same over
        legal = d.is_legal_ball.astype("int16")
        groups = legal.groupby(spell, sort=False, observed=True)
        before = groups.cumsum() - legal
        last = groups.transform("sum") - 1
        # a wide that ends the innings has no ball after it: it joins the bowler's last legal ball instead
        slot = np.minimum(before, last).rename("slot")
        cols = ["brun", "bwk", "rt"]
        out = d.loc[d.is_legal_ball, ["mcode", "innings", "bowler_id", *cols]].copy()
        sums = d[cols].groupby(spell + [slot], sort=False, observed=True).transform("sum")
        out[cols] = sums.loc[out.index]
        return out

    def _name(self, pid: str) -> str:
        r = self.pl.loc[pid]
        return str(r["full_name"] or r["name"])

    def _short(self, pid: str) -> str:
        r = self.pl.loc[pid]
        return display_name(pid, r["full_name"], r["name"])

    # ------------------------------------------------------------------ parsing
    def parse(self, claim_text: str, *, bowler_subject: bool | None = None, ranking_mask=()) -> dict:
        raw = claim_text
        written = _norm(raw)
        t = written.lower()
        index = _directory(self.db_path)
        player_mentions, team_mentions, ground_mentions = entity_mentions(written, index)
        players = list(dict.fromkeys((player.player_id for player, _, _ in player_mentions)))
        teams = [(start, team) for team, start, _ in team_mentions]
        seen = list(dict.fromkeys(team for _, team in teams))
        grounds = list(dict.fromkeys(ground for ground, _, _ in ground_mentions))
        ground, gpos, _ = ground_mentions[0] if ground_mentions else (None, -1, -1)
        entity_mask = t
        for group in (player_mentions, team_mentions, ground_mentions):
            for _, start, end in group:
                entity_mask = entity_mask[:start] + "#" * (end - start) + entity_mask[end:]
        player_order = self._PLAYER_ORDER.search(entity_mask)
        comparison_metric = metric_phrase = None
        inverse_rate = False
        if len(players) == 2:
            both_bowlers = all(self._is_bowler(pid, {"text": "", "bowler_words": False}) for pid in players)
            versus = _H2H_VERSUS.search(entity_mask)
            role_hint = {"text": entity_mask, "bowler_words": bool(BOWLER_WORDS.search(entity_mask))}
            if player_order or is_two_player_metric_query(entity_mask) or (
                versus and self._is_bowler(players[0], role_hint) == self._is_bowler(players[1], role_hint)
            ):
                comparison_metric = "adjusted_economy" if both_bowlers else "adjusted_strike_rate"
                for candidate, pattern in _H2H_METRICS:
                    if metric_phrase := pattern.search(entity_mask):
                        comparison_metric = candidate
                        break
                if comparison_metric == "role_average":
                    comparison_metric = "bowling_avg" if both_bowlers else "average"
                elif comparison_metric == "wicket_frequency" or comparison_metric == "role_frequency" and both_bowlers:
                    comparison_metric, inverse_rate = "bowling_sr", True

        work = entity_mask
        periods = season_mentions(work, self.first_season, self.latest_season)
        seasons = periods[0][2] if periods else None
        for start, end, _, _ in periods:
            work = work[:start] + "#" * (end - start) + work[end:]

        subject = MATCHUP.split(t, maxsplit=1)[0]
        bowler_words = bool(BOWLER_WORDS.search(subject))
        if bowler_subject is None:
            bowler_subject = comparison_metric in _H2H_BOWLING if comparison_metric else (
                self._is_bowler(players[0], {"text": subject, "bowler_words": bowler_words}) if players else bowler_words
            )
        metadata, metadata_spans, conflict = player_filters(work, bowler_subject=bowler_subject)
        for start, end in metadata_spans:
            work = work[:start] + "#" * (end - start) + work[end:]

        btypes: list[tuple[int, str]] = []
        for match, label in list(bowling_mentions(work)):
            start, end = match.span()
            btypes.append((start, label))
            work = work[:start] + "#" * (end - start) + work[end:]
        if match := re.search(r"\b(?:against|facing|versus|vs\.?)\s+(?:the\s+)?(fast)\b", work):
            start, end = match.span(1)
            btypes.append((start, "Pace"))
            work = work[:start] + "#" * (end - start) + work[end:]
        btypes.sort()

        phase_matches = []
        for alias, phase in PHASE_ALIASES:
            while (pos := _find(work, alias)) >= 0:
                phase_matches.append((pos, phase, alias))
                work = work[:pos] + "#" * len(alias) + work[pos + len(alias):]
        metric_match = PLAYER_STAT.search(entity_mask)
        metric = ({"bowling_avg": "bowling average", "bowling_sr": "bowling strike rate",
                   "average": "batting average"}.get(comparison_metric) if comparison_metric
                  else metric_match["metric"].replace("-", " ") if metric_match else None)
        average = metric in BATTING_AVERAGES
        if average and player_order and len(players) == 1:
            if middle := re.search(r"\b(?:in|than)\s+(?:the\s+)?(middle)\b(?![- ]order\b)", work):
                start, end = middle.span(1)
                phase_matches.append((start, "Middle", middle[1]))
                work = work[:start] + "#" * (end - start) + work[end:]
        phase_matches.sort()
        phases = list(dict.fromkeys(match[1] for match in phase_matches))
        phase = next(iter(phases), None)
        if not phase and len(players) == 2 and player_order and FINISHER.search(entity_mask):
            phase = "Death"

        # `innings` is the innings the player's side bats in: "chasing" is 2, "defending" and "setting a target"
        # are 1, and with a player named "bowling first" is 2 seen from the other side. Where a claim names
        # both ("better batting first than chasing") the one said first is its subject. "Second innings" names
        # the innings itself and is kept apart, because for a bowler that is the innings he bowls in (_as_bowler).
        bats_1 = r"batting first|bat first|set\w* (?:a |the )?target|defend\w*"
        bats_2 = r"chas\w*|batting second|bat second|run chase"
        if players:
            bats_1 += r"|bowl\w* second|field\w* second"
            bats_2 += r"|bowl\w* first|field\w* first"
        said = [(m.start(), n) for n, pat in ((1, bats_1), (2, bats_2))
                for m in [re.search(rf"\b(?:{pat})\b", t)] if m]
        role = min(said)[1] if said else (2 if re.search(r"\btarget\b", t) else None)
        both_innings = len({value for _, value in said}) == 2
        m = re.search(r"\b(first|1st|second|2nd) innings\b", t)
        innings_named = None if not m else 1 if m.group(1) in ("first", "1st") else 2
        innings = role or innings_named

        hand = None
        hand_left = re.search(r"\b(left[- ]?hand\w*|lefties|left[- ]handers|lhb|southpaws?)\b", work)
        hand_right = re.search(r"\b(right[- ]?hand\w*|righties|rhb)\b", work)
        if hand_left:
            hand = "Left-hand"
        elif hand_right:
            hand = "Right-hand"

        # "impact player" is the rule's name, and "biggest" only amplifies ("biggest choker"): neither is praise
        votes = t
        for start, end, _, _ in reversed(periods):
            votes = votes[:start] + " " + votes[end:]
        votes = votes.replace("impact player", " ").replace("biggest", "most")
        neg = sum(votes.count(w) for w in NEG_WORDS)
        pos_ = sum(votes.count(w) for w in POS_WORDS)
        negated_sup = bare_sup = False
        for m in NEGATED.finditer(votes):
            # move the negated word's votes to the other side
            word = m.group(1)
            flip = sum(w.strip() in word for w in POS_WORDS) - sum(w.strip() in word for w in NEG_WORDS)
            neg, pos_ = neg + flip, pos_ - flip
            if SUPERLATIVE.match(votes, m.start(1)):
                negated_sup = True
                # "not the most clutch": "most" carries no judgement itself, so the whole reading turns over
                bare_sup = bare_sup or flip == 0
        null = any(w in t for w in NULL_WORDS)
        hypothesis = "null" if null else ("negative" if (neg > pos_) != bare_sup else "positive")
        scope_text = work
        for match in (hand_left, hand_right):
            if match:
                scope_text = scope_text[:match.start()] + "#" * len(match[0]) + scope_text[match.end():]
        for pattern in (PLAYOFF_WORDS, r"\b(?:first|1st|second|2nd) innings\b", rf"\b(?:{bats_1}|{bats_2})\b"):
            scope_text = re.sub(pattern, lambda match: "#" * len(match[0]), scope_text)
        for pattern in ranking_mask:
            scope_text = re.sub(pattern, lambda match: "#" * len(match[0]), scope_text)
        assertion = ""
        comparison_want = 0
        if comparison_metric and player_order:
            assertion = re.split(r"\bthan\b", scope_text, maxsplit=1)[0]
            comparison_want = self._comparison_direction(comparison_metric, assertion, inverse_rate)
        if metric_phrase:
            start, end = metric_phrase.span()
            scope_text = scope_text[:start] + "#" * (end - start) + scope_text[end:]
        clauses = list(matchup_clauses(t))
        opponent_teams = [(pos, value) for pos, value in sorted(teams) if any(start <= pos < end for _, start, end in clauses)]
        own_teams = [(pos, value) for pos, value in sorted(teams)
                     if re.search(r"\bfor\s+(?:the\s+)?$", t[:pos])]
        opponent_styles = [(pos, style) for pos, style in btypes if any(start <= pos < end for _, start, end in clauses)]
        own_style = btypes[0][1] if (btypes and not average and (
            metric == "economy" or not opponent_styles and (
                BOWLING_STAT.search(entity_mask) or OWN_STYLE.search(entity_mask[:btypes[0][0]]))
        )) else None
        comparison = VENUE_COMPARISON.search(entity_mask)
        comparison_ground = None
        if comparison and len(players) == 1 and len(grounds) == 2:
            if (comparison.start() < ground_mentions[0][1] < comparison.end() <= ground_mentions[1][1]
                    and re.fullmatch(r"\s*(?:the\s+)?", t[comparison.end():ground_mentions[1][1]])):
                comparison_ground = grounds[1]
        locations = [match["location"].split()[-1] for match in team_locations(entity_mask)
                     if not re.search(r"\b(?:straight|right)\s*$", t[:match.start()])]
        team_location = locations[0] if locations else None
        batting_location = bool(average and len(players) == 1 and team_location)
        problem = unsupported_scope(written, t, scope_text, ground_mentions, conflict)
        if not problem and comparison and not batting_location and len(grounds) < 2 and len(players) == 1:
            tail = t[comparison.end():].strip(" .?")
            if tail and "#" not in tail:
                problem = (tail, "the Desk could not resolve both comparison venues")
        if not problem and team_location and not batting_location and (
            not seen or players or len(set(locations)) > 1 or ranking_mask or not _WIN_LOSS.search(entity_mask)
        ):
            problem = (team_location, "use home or away with one franchise win-rate claim")
        home_venues = []
        if team_location and seen:
            home_venues = sorted({venue for venue in index.grounds.values()
                                  if venue.startswith(HOME_VENUE_PREFIXES.get(seen[0], ()))})
            if not home_venues:
                problem = problem or (team_location, "this franchise has no mapped home venue")
        context_problem = unresolved_context(t, scope_text)
        untestable = False
        record = PLAYER_RECORD.search(entity_mask)
        if comparison_metric and not problem and not context_problem:
            # Every remaining word must be comparison syntax or part of the selected metric.
            # Generic 'better' is valid, but cannot stand in for a different requested measure.
            remainder = _RUNS_CONCEDED.sub("", scope_text) if comparison_metric in {"bowling_avg", "economy"} else scope_text
            untestable = (
                comparison_metric == "role_frequency"
                or metric_phrase is None and player_order and not re.search(r"\b(?:better|worse|outperform\w*)\b", assertion)
                or any(word[0] not in _H2H_WORDS for word in _H2H_WORDS_PATTERN.finditer(remainder))
            )
        elif not problem:
            residual = detect_residual_unsupported_qualifier(t, scope_text)
            untestable = not ranking_mask and (
                bool((players or seen or grounds) and UNTESTABLE_PROSE.search(entity_mask))
                or not players and not seen and missing_player_stat(t, entity_mask)
                or bool(residual and players and not (PLAYER_STAT.search(entity_mask) or MATCHUP.search(t)
                                                      or re.search(r"\b(?:bowls?|hits?|in|on|at|with|under)\b", t)))
            )
            problem = context_problem if untestable else residual or context_problem
            if problem:
                phrase, reason = problem
                pattern = r"\s+".join(map(re.escape, phrase.split())).replace(r"\-", r"[-–—−]").replace("'", "['’‘]")
                original = re.search(pattern, raw, re.I)
                problem = (original[0] if original else phrase, reason)
        if ranking_mask and len(grounds) > 1:
            problem = problem or ("multiple grounds", "the Desk can apply one venue to a leaderboard")
        if not ranking_mask and (len(grounds) > 1 and not comparison_ground
                                 or comparison and not comparison_ground and not batting_location
                                 or len(players) > 2 and player_order
                                 or record and not comparison_metric and (
                                     len(players) != 1 or NEGATOR.search(entity_mask[:record.start()]))):
            untestable = True
        if not problem and periods and (seasons is None or any(period[2] != seasons for period in periods)):
            period = next((period for period in periods if period[2] != seasons), periods[0])
            problem = (period[3], "the Desk can apply one valid season range at a time")
        if seasons and all(bound is not None for bound in seasons):
            seasons = tuple(sorted(seasons))
        phase_comparison = average and len(players) == 1 and len(phases) == 2 and player_order
        if not problem and len(phases) > 1 and not phase_comparison:
            extra = next(match[2] for match in phase_matches if match[1] != phase)
            problem = (extra, "the Desk can apply one phase to this test")
        if not problem and len({style for _, style in btypes}) > 1 and (ranking_mask or comparison_metric):
            problem = (btypes[1][1], "the Desk can apply one bowling style to this comparison")
        if not problem and own_style and len({style for _, style in btypes}) > 1:
            problem = (btypes[1][1], "the Desk can apply one style to a bowler's economy")
        style_comparison = (len(players) == 1 and len({style for _, style in btypes}) == 2 and player_order
                            and re.search(r"\bthan\b", t[btypes[0][0]:btypes[1][0]]))
        if len({value for _, value in opponent_styles}) > 1 and not style_comparison:
            start, end = next((start, end) for _, start, end in clauses if start <= opponent_styles[1][0] < end)
            problem = problem or (t[start:end].strip(" ."), "the Desk can apply one bowling style per matchup")
        if len({value for _, value in opponent_teams}) > 1:
            problem = problem or (opponent_teams[1][1], "the Desk can apply one opposing team per matchup")
        if len({value for _, value in own_teams}) > 1:
            problem = problem or (own_teams[1][1], "the Desk can apply one player's team per matchup")
        matchup_hand = hand and any(start <= match.start() < end for _, start, end in clauses
                                   for match in (hand_left, hand_right) if match)
        # Keep the public claim parser's existing open-range representation.
        if seasons and not ranking_mask:
            seasons = (seasons[0] or 0, seasons[1] or 10_000)
        # Preserve the hint for a sentence-initial surname that also reads as an everyday word.
        first_word = t.split()[0] if t.split() else ""
        unread = [index.players[first_word].player_id] if (not players and first_word in _COMMON_NAMES
                                                           and first_word in index.players) else []
        return {
            "text": t, "players": players, "ground": ground, "ground_pos": gpos,
            "comparison_ground": comparison_ground, "venue_metric": comparison.lastgroup if comparison_ground else None,
            "team_location": team_location, "home_venues": home_venues, "untestable": untestable,
            "metric": metric, "batting_average": average, "own_style": own_style,
            "comparison_metric": comparison_metric, "comparison_want": comparison_want,
            "record_metric": record["metric"].lower() if record else None,
            "bowling": [b for _, b in btypes], "phase": phase, "other_phase": phases[1] if phase_comparison else None,
            "innings": innings, "hand": hand,
            "seasons": seasons, "hypothesis": hypothesis, "superlative": bool(SUPERLATIVE.search(t)),
            "negated_superlative": negated_sup, "bowler_words": bool(BOWLER_WORDS.search(t)),
            "innings_named": innings_named, "both_innings": both_innings, "unread_names": unread, "teams": seen, "raw": raw,
            "team": own_teams[0][1] if own_teams else None,
            "opposition": opponent_teams[0][1] if opponent_teams else None,
            "matchup_hand": hand if matchup_hand else None,
            "matchup_style": opponent_styles[0][1] if opponent_styles else None,
            **metadata, "unsupported_filter": problem,
        }

    def _is_bowler(self, pid: str, p: dict) -> bool:
        if p.get("metric") in {"bowling average", "bowling strike rate"}:
            return True
        subject = p["text"]
        bowling_words = p["bowler_words"]
        if p.get("matchup_style") or any(p.get(key) for key in PLAYER_FILTER_COLUMNS):
            subject = MATCHUP.split(subject, maxsplit=1)[0]
            bowling_words = bool(BOWLER_WORDS.search(subject))
        if metric := PLAYER_STAT.search(subject):
            explicit = metric["metric"].replace("-", " ")
            if explicit in {"strike rate", "batting strike rate"} | BATTING_AVERAGES:
                return False
            if explicit in {"economy", "bowling strike rate", "ball strike rate", "bowling average"}:
                return True
        if re.search(r"\b(?:batter|batsman|hitter|opener|striker|batting)\b", subject):
            return False
        bb = int(self.bowl_balls.get(pid, 0))
        fb = int(self.bat_balls.get(pid, 0))
        if bowling_words and bb >= 120:
            return True
        return bb > 1.5 * fb

    @staticmethod
    def _as_bowler(p: dict) -> dict:
        """The same claim with `innings` turned into the innings the bowler bowls in.

        A bowler bowls while the other side bats, so "defending" (his side batted first) is the second
        innings of the match for him and "chasing" is the first. Filtering his balls by the batting
        side's innings would answer the opposite question. "In the second innings" already names the
        innings he bowls in, so it is kept as said.
        """
        inn = p["innings_named"] or (3 - p["innings"] if p["innings"] else None)
        return {**p, "innings": inn, "innings_named": inn, "bowler_scope": True}

    _BOWLING_INNINGS = {1: "bowling first", 2: "defending a total"}

    _PLAYER_ORDER = re.compile(
        r"\b(?:better|best|worse|worst|faster|slower|tighter|higher|lower|greater|more|most|less|fewer|fewest|"
        r"wicket every)\b.*\bthan\b|\b(?:outperform\w*|outscores?|outscored|outscoring)\b", re.I
    )

    @staticmethod
    def _comparison_direction(metric: str, assertion: str, inverse_rate: bool) -> int:
        less = re.search(r"\b(?:lower|less|fewer|least|fewest|lowest)\b", assertion)
        more = re.search(r"\b(?:higher|greater|highest|more|most)\b", assertion)
        worse = re.search(r"\b(?:worse|worst|slower)\b", assertion)
        if inverse_rate:
            want = 1 if less or worse else -1
        elif metric in _H2H_BOWLING - {"wickets"}:
            quality = re.search(r"\b(?:economical|restrictive)\b", assertion)
            want = 1 if worse or (less if quality else more) else -1
        else:
            want = -1 if less or worse else 1
        if re.search(r"\b(?:not|never|doesn't|didn't)\s+(?:(?:a|an|the|have|take|score|hit|concede)\s+)*"
                     r"(?:better|worse|higher|lower|more|less|fewer|faster|slower|outperform\w*|outscore\w*)\b", assertion):
            want = -want
        return want

    def classify(self, p: dict) -> str | None:
        t = p["text"]
        if p["team_location"]:
            return "player_home_away" if p["batting_average"] and p["players"] else "team_venue_record"
        if p["record_metric"] and len(p["players"]) == 1:
            return "player_count_record"
        if p["comparison_ground"]:
            return "player_venue_comparison"
        if p["comparison_metric"]:
            return "player_comparison"
        if len(p["players"]) == 1 and p["own_style"]:
            return "bowler_style_economy"
        if len(p["players"]) == 1 and p["batting_average"] and self._PLAYER_ORDER.search(t):
            if len(set(p["bowling"])) == 2:
                return "player_vs_bowling_type"
            if p["both_innings"]:
                return "player_innings_split"
        if p["other_phase"]:
            return "player_in_phase"
        newer = self._classify_extended(p)
        if newer:
            return newer
        if len(p["players"]) == 1 and p["metric"] and (
            ((not p["seasons"] or p["seasons"][0] == p["seasons"][1]) and not self._PLAYER_ORDER.search(t)
             and not (p["phase"] or p["ground"] or p["innings"] or MATCHUP.search(t)))
            or p["metric"] in {"bowling strike rate", "ball strike rate", "bowling average"}
        ):
            return "player_stat"
        if re.search(r"\b(clutch|finisher|match[- ]winner|highest[- ]impact|most impactful|impact player of|"
                     r"pressure|big moments?|big[- ]match|win probability|wpa|chokers?)\b", t) and p["players"]:
            return "player_clutch_wpa"
        if re.search(r"\b(impact player|era|scoring|run rate|totals?|scores?|200|inflat\w*|batting has|"
                     r"high[- ]scoring|run[- ]fest)\b", t) and not p["players"] and not p["ground"] and not p["hand"]:
            return "era_scoring_shift"
        if not p["players"]:
            if p["hand"] and (p["bowling"] or p.get("bowler_role") or p.get("bowler_country")):
                return "batting_hand_vs_bowling_type"
            if p["ground"]:
                if "toss" in t:
                    return "ground_toss_impact"
                if p["bowling"] or re.search(r"\b(spin|pace|seam|turn|turner|bounce|seamers|spinners)\w*", t):
                    return "ground_pace_vs_spin"
                if re.search(r"\b(chas\w*|batting second|bat second|defend\w*|batting first|bat first|target|"
                             r"bowl\w* first|field\w* first|second innings|2nd innings|dew)\b", t):
                    return "ground_chasing_bias"
                if GROUND_SCORING.search(t):
                    return "ground_scoring"
                # a ground with no recognisable angle: better to say so than to answer a different question
                return None
            return None
        if len(p["players"]) >= 2:
            return "batter_vs_bowler"
        pid = p["players"][0]
        bowler = self._is_bowler(pid, p)
        if (p["bowling"] or p.get("bowler_role") or p.get("bowler_country") or p["opposition"]) and not bowler:
            return "player_vs_bowling_type"
        if bowler and p["phase"]:
            return "bowler_in_phase"
        if p["ground"] and (p["ground_pos"] >= 0):
            return "player_at_ground"
        if p["phase"]:
            return "bowler_in_phase" if bowler else "player_in_phase"
        if p["innings"]:
            return "player_innings_split"
        if bowler and (p["matchup_hand"] or p["opposition"] or any(p.get(key) for key in PLAYER_FILTER_COLUMNS)):
            return "bowler_in_phase"
        if p["bowling"]:
            return "player_vs_bowling_type"
        return None

    def _classify_extended(self, p: dict) -> str | None:
        """Patterns 14-18: playoffs, franchises, how an innings is paced, form changing over time, and
        left-right batting partnerships.

        They are tried before the original thirteen because each needs a cue the older patterns would
        otherwise swallow: "Kohli in the playoffs" has no phase or ground, "MI dominate CSK" has no player,
        "Rahul is a slow starter" names no phase, and "Narine's batting improved since 2023" would be
        read as "Narine since 2023". A claim without one of these cues reaches the old rules unchanged.
        A left-right pairing goes first of all: "left-hand right-hand combinations" would otherwise be read
        as a claim about left-handers, and it is a league-wide claim only while no player is named.
        """
        t, players, teams = p["text"], p["players"], p["teams"]
        if not players and self._lr_cue(t):
            return "left_right_partnership"
        if PLAYOFF_WORDS.search(t) and (len(players) == 1 or (not players and teams)):
            return "playoff_performance"
        if len(players) == 1:
            if FORM_CHANGE.search(t) and FORM_WHEN.search(t) and not re.search(r"\bthan\b", t):
                return "player_form_shift"
            if not p["bowler_words"] and not p["batting_average"] and self._pacing_cue(p):
                return "player_pacing"
            return None
        if players or not teams:
            return None
        if TEAM_BIG_MATCH.search(t) and not p["innings"] and not p["ground"]:
            return "playoff_performance"
        if len(teams) >= 2:
            return "franchise_performance"
        # a franchise with a bowling style, a batting hand or a scoring angle is a question the ground and
        # era patterns already answer, so it is left to them
        if p["bowling"] or p["hand"] or GROUND_SCORING.search(t) or TEAM_ERA_WORDS.search(t):
            return None
        return "franchise_performance"

    @staticmethod
    def _lr_cue(t: str) -> bool:
        if LR_PAIR.search(t):
            return True
        return bool((LR_PAIR_LONG.search(t) or SAME_PAIR.search(t)) and PAIR_WORDS.search(t))

    @staticmethod
    def _pacing_cue(p: dict) -> bool:
        t = p["text"]
        if any(r.search(t) for r in (PACING_EARLY_FAST, PACING_EARLY_SLOW, PACING_EARLY_ANY, PACING_SET)):
            return True
        # "accelerates at the death" is a phase claim; on its own, acceleration is about the innings' shape
        return bool(PACING_SET_GENERIC.search(t)) and not p["phase"]

    # ------------------------------------------------------------------ public
    def can_verify(self, text: str) -> bool:
        from .leaderboard_qa import is_open_leaderboard_question

        if is_open_leaderboard_question(text):
            return True
        p = self.parse(text)
        if not p["untestable"] and self.classify(p):
            return True
        return bool(p["players"] and (named_limit_outside_entities(text)
                                      or p["unsupported_filter"] and MATCHUP.search(p["text"])))

    def _jev_entities_ready(self, kind: str, p: dict) -> bool:
        """Guard Jev fallback routing so a handler is only invoked when its required entities exist."""
        if kind == "player_comparison":
            return bool(p["comparison_metric"])
        if kind == "batter_vs_bowler":
            return len(p["players"]) >= 2
        if kind in ("player_vs_bowling_type", "player_at_ground", "player_in_phase", "player_innings_split",
                    "bowler_in_phase", "player_clutch_wpa", "player_pacing", "player_form_shift"):
            if not p["players"]:
                return False
            if kind == "player_vs_bowling_type":
                return bool(p["bowling"])
            if kind == "player_at_ground":
                return bool(p["ground"])
            if kind in ("player_in_phase", "bowler_in_phase"):
                return bool(p["phase"])
            return True
        if kind == "playoff_performance":
            return bool(p["players"] or p["teams"])
        if kind == "franchise_performance":
            return bool(p["teams"])
        if kind in ("ground_chasing_bias", "ground_toss_impact", "ground_pace_vs_spin", "ground_scoring"):
            return bool(p["ground"])
        if kind == "batting_hand_vs_bowling_type":
            return bool(p["hand"] and p["bowling"])
        # compares every left-right ball in scope with every same-hand one: no player or ground is required
        return kind in ("era_scoring_shift", "left_right_partnership")

    def verify_claim(self, claim_text: str, min_balls: int | None = None) -> dict:
        if not claim_text or not claim_text.strip():
            raise ValueError("claim text is empty")
        if problem := named_limit_outside_entities(claim_text):
            return self._unsupported(claim_text, {"unsupported_filter": problem})
        from models import jev_router
        from models.leaderboard_qa import leaderboard_answer, parse_open_question

        if question := parse_open_question(claim_text, self):
            return leaderboard_answer(claim_text, question, self, min_balls)

        p = self.parse(claim_text)
        if p["unsupported_filter"] or p["untestable"]:
            return self._unsupported(claim_text, p)
        kind = self.classify(p)
        rule_kind = kind
        jev = None
        handlers = {
            "player_vs_bowling_type": self._player_vs_type, "player_at_ground": self._player_at_ground,
            "player_in_phase": self._player_in_phase, "player_innings_split": self._innings_split,
            "batter_vs_bowler": self._batter_vs_bowler, "bowler_in_phase": self._bowler_in_phase,
            "player_comparison": lambda parsed: self._player_comparison(parsed, min_balls),
            "ground_chasing_bias": self._ground_chasing, "ground_toss_impact": self._ground_toss,
            "ground_pace_vs_spin": self._ground_pace_spin, "batting_hand_vs_bowling_type": self._hand_vs_type,
            "era_scoring_shift": self._era_shift, "player_clutch_wpa": self._clutch,
            "ground_scoring": self._ground_scoring, "playoff_performance": self._playoffs,
            "franchise_performance": self._franchise, "player_pacing": self._pacing,
            "player_form_shift": self._form_shift, "left_right_partnership": self._left_right,
            "player_count_record": self._player_count_record, "player_venue_comparison": self._player_venue_comparison,
            "player_stat": self._player_stat, "team_venue_record": self._team_venue_record,
            "bowler_style_economy": self._bowler_style_economy,
            "player_home_away": lambda parsed: self._batting_average_comparison(parsed, "player_home_away"),
        }
        router_used = "deterministic"
        sarcastic = False
        has_jev = jev_router.jev_enabled()
        deterministic = {"player_comparison", "player_count_record", "player_venue_comparison", "player_stat",
                         "team_venue_record", "bowler_style_economy", "player_home_away"}
        average_comparison = p["batting_average"] and kind in {
            "player_vs_bowling_type", "player_at_ground", "player_in_phase", "player_innings_split",
            "player_comparison", "batter_vs_bowler", "player_form_shift", "playoff_performance",
        }
        if kind == "playoff_performance" and not self._PLAYER_ORDER.search(p["text"]):
            average_comparison = False
        if has_jev and kind not in deterministic and not average_comparison:
            jev = jev_router.route_claim_with_jev(claim_text, [key for key in handlers if key not in deterministic
                                                               or key == "player_comparison"])
            if jev is not None:
                router_used = "jev"
                sarcastic = bool(jev.get("is_sarcastic", 0.0) >= 0.65)
                if sarcastic or jev.get("hypothesis_confidence", 0.0) >= 0.75:
                    p = {**p, "hypothesis": jev["hypothesis"]}
                if jev.get("is_superlative", 0.0) >= 0.80:
                    p = {**p, "superlative": True}
                if kind is None and jev.get("is_testable_claim", 0.0) >= 0.55:
                    cand = jev.get("claim_type")
                    if (
                        cand in handlers
                        and jev.get("claim_type_confidence", 0.0) >= 0.75
                        and self._jev_entities_ready(cand, p)
                    ):
                        kind = cand
                elif kind is not None and jev.get("is_testable_claim", 1.0) < 0.15 and jev.get("claim_type") == "unsupported":
                    kind = None
        if jev:
            decision = dict(jev.get("decision") or {"source": "jev"})
        else:
            reason = kind if kind in deterministic or average_comparison else "jev_unavailable" if has_jev else "no_api_key"
            decision = jev_router._rules(reason)
        decision.update(router=router_used, rule_claim_type=rule_kind, resolved_claim_type=kind)
        handler = handlers.get(kind)
        comparison_ids = p["players"] if len(p["players"]) == 2 else []
        metadata = {key: p[key] for key in PLAYER_FILTER_COLUMNS if key in p}
        match_level = kind in {"ground_chasing_bias", "ground_scoring", "ground_toss_impact",
                               "era_scoring_shift", "player_clutch_wpa", "franchise_performance", "team_venue_record"} or (
                                   kind == "playoff_performance" and not p["players"]
                               )
        team_h2h = kind in {"franchise_performance", "team_venue_record"} and len(p["teams"]) >= 2
        target = (next(iter(metadata.values()), None) or p["matchup_hand"] or p["matchup_style"]
                  or (p["team"] if kind != "franchise_performance" else None)
                  or (p["opposition"] if not team_h2h else None))
        if target and match_level:
            p["unsupported_filter"] = (target, "that filter cannot be applied to this comparison")
            return self._unsupported(claim_text, p)
        if kind == "player_comparison" and p["comparison_metric"] == "clutch":
            if clutch_filter := (target or p["phase"] or p["hand"] or next(iter(p["bowling"]), None)):
                p["unsupported_filter"] = (clutch_filter, "that filter is unavailable for match-level clutch WPA")
                return self._unsupported(claim_text, p)
        if handler is None:
            out = self._unsupported(claim_text, p)
            if comparison_ids:
                out["compare_ids"] = comparison_ids
            out["parsed_intent"]["router"] = router_used
            out["decision"] = decision
            if sarcastic:
                out["parsed_intent"]["sarcastic"] = True
            return out
        res = self._batting_average_comparison(p, kind, min_balls) if average_comparison else handler(p)
        res["claim"] = claim_text
        st = res.get("statistics") or {}
        if (res["verdict"] == "SMALL SAMPLE" and st.get("sample_size", 0) < 30
                and kind not in deterministic and not average_comparison):
            n = st.get("sample_size", 0)
            unit = st.get("sample_unit", "balls")
            res["headline"] = (f"Small sample: only {n} matching {unit} in IPL history, too few to judge this claim."
                               if n else f"Small sample: no matching {unit} in IPL history for this combination.")
            if kind == "left_right_partnership" and (matchup := self._bowling_matchup(p)):
                res["headline"] = res["headline"][:-1] + f" against {matchup}."
        ents = res["parsed_intent"]["entities"]
        ents.update(metadata)
        if p["team"]:
            ents.setdefault("team", p["team"])
        if p["opposition"]:
            ents.setdefault("opponent", p["opposition"])
        if p["matchup_hand"]:
            ents.setdefault("batting_hand", p["matchup_hand"])
        if p["matchup_style"] and not ents.get("bowling_type"):
            ents["bowling_type"] = p["matchup_style"]
        if comparison_ids and (kind == "player_comparison"
                               or set(comparison_ids) != {ents.get("player_id"), ents.get("bowler_id")}):
            res["compare_ids"] = comparison_ids
        ents.setdefault("phase", p["phase"])
        ents.setdefault("innings", p["innings"])
        if p["seasons"]:
            ents.setdefault("seasons", list(p["seasons"]))
        res["applied_filters"] = applied_filter_chips({
            **ents, "batter_hand": ents.get("batting_hand"),
            "opposition": ents.get("opponent") if not ents.get("opponent_player_id") else None,
            "opponent_name": self._short(ents["bowler_id"]) if ents.get("bowler_id") else None,
            "compared_with": self._short(comparison_ids[1]) if kind == "player_comparison" and comparison_ids else None,
        })
        res["parsed_intent"]["claim_type"] = kind
        for key, label in (("player_id", "display_name"), ("bowler_id", "bowler_display_name"),
                           ("opponent_player_id", "opponent_display_name")):
            if ents.get(key):
                ents[label] = self._short(ents[key])
        res["parsed_intent"]["router"] = router_used
        res["decision"] = decision
        if sarcastic:
            res["parsed_intent"]["sarcastic"] = True
        order = ["claim", "parsed_intent", "verdict", "confidence", "headline", "explanation", "primary_metric",
                 "secondary_metrics", "statistics", "comparison_chart", "chart_metric_label"]
        return {k: res.get(k) for k in order} | {k: v for k, v in res.items() if k not in order}

    def verify(self, claim_text: str) -> dict:
        return self.verify_claim(claim_text)

    FEATURED = [
        "Suryakumar Yadav dominates spin",
        "Virat Kohli struggles against left-arm spin in the middle overs",
        "Heinrich Klaasen destroys spin",
        "AB de Villiers dominates spin",
        "Jasprit Bumrah is the best death bowler in the IPL",
        "Andre Russell is the most destructive batter at the death",
        "Chepauk is a spinners' paradise",
        "The Impact Player era since 2023 has inflated IPL scoring",
        "Sandeep Sharma has Virat Kohli's number",
        "Left-handers struggle against off-spin",
        "Sunil Narine is a powerplay hitter",
        "Virat Kohli is a better batter when chasing",
    ]

    def get_featured_claims(self) -> list[dict]:
        if self._featured is None:
            self._featured = [self.verify_claim(c) for c in self.FEATURED]
        return self._featured

    def _season_filter(self, df: pd.DataFrame, p: dict) -> pd.DataFrame:
        if p["seasons"]:
            lo, hi = p["seasons"]
            if lo is not None:
                df = df[df.season >= lo]
            if hi is not None:
                df = df[df.season <= hi]
        return df

    def _scope(self, df: pd.DataFrame, p: dict, phase=True, ground=True, innings=True, *, matchup_style=True) -> pd.DataFrame:
        df = self._season_filter(df, p)
        if phase and p["phase"]:
            df = df[df.phase == p["phase"]]
        if ground and p["ground"]:
            df = df[df.venue_canonical == p["ground"]]
        if innings and p["innings"]:
            df = df[df.innings == p["innings"]]
        if p.get("opposition"):
            field = "batting_team" if p.get("bowler_scope") else "bowling_team"
            df = df[df[field] == p["opposition"]]
        if p.get("team"):
            field = "bowling_team" if p.get("bowler_scope") else "batting_team"
            df = df[df[field] == p["team"]]
        if p.get("matchup_hand"):
            df = df[df.batter_hand == p["matchup_hand"]]
        if matchup_style and p.get("matchup_style"):
            df = df[self._bowl_mask(df, p["matchup_style"])]
        mask = None
        for key, predicates in self._metadata_filters.items():
            if label := p.get(key):
                field = f"{key.split('_')[0]}_id"
                ids = df[field].cat.codes.to_numpy()
                codes = pa.array(ids, mask=ids < 0 if field in self._nullable_player_ids else None)
                flags = pc.take(predicates[label], codes)
                if flags.null_count:
                    flags = flags.fill_null(0)
                # Bytes can be viewed as NumPy booleans without unpacking an Arrow bitmap.
                selected = flags.to_numpy().view(np.bool_)
                mask = selected if mask is None else mask & selected
        return df if mask is None else df[mask]

    @staticmethod
    def _bowl_mask(df: pd.DataFrame, b: str) -> pd.Series:
        if styles := BOWLING_GROUPS.get(b):
            return df.bowling_type.isin(styles)
        return df.bowling_category == b if b in ("Pace", "Spin") else df.bowling_type == b

    @staticmethod
    def _bowl_label(b: str) -> str:
        return b.lower()

    @staticmethod
    def _bowling_matchup(p: dict, style: str | None = None) -> str:
        role, country = p.get("bowler_role"), p.get("bowler_country")
        nationality = {"Indian": "Indian", "Overseas": "overseas", "Australia": "Australian", "England": "English",
                       "South Africa": "South African", "West Indies": "West Indian", "Afghanistan": "Afghan",
                       "Sri Lanka": "Sri Lankan"}.get(country, country)
        if not (role or nationality):
            group = style.lower() if style else ""
        elif role:
            group = role.lower() + (f" bowling {style.lower()}" if style else "")
        else:
            group = {"Spin": "spinners", "Pace": "pacers", None: "bowlers"}.get(style)
            if group is None:
                group = f"{style.lower()} bowlers"
        if nationality:
            group = f"{nationality} {group}"
        if opponent := p.get("opposition"):
            opponent = TEAM_SHORT.get(opponent, opponent)
            group = f"{group} from {opponent}" if group else opponent
        return group

    @staticmethod
    def _includes_bowling_type(group: str, style: str) -> bool:
        return style == group or CATEGORY_OF[style] == group or style in BOWLING_GROUPS.get(group, ())

    def _decide(self, n: int, min_n: int, cmp_rel: float, p_val: float, want: int, sec: list | None = None,
                floor: float = EFFECT_FLOOR, units: int | None = None) -> tuple[str, str]:
        """want=+1 claim says actual > baseline, -1 says lower, 0 says no difference.

        `units` is the number of independent units (matches, innings) behind a p-value that came from
        Student's t; leave it out for a p-value from the normal curve (see _rules_out).
        """
        if n < min_n:
            return "SMALL SAMPLE", "Low"
        if want == 0:
            if p_val < 0.05 and abs(cmp_rel) >= floor:
                return "BUSTED", "High" if p_val < 0.01 else "Medium"
            # "No difference" is confirmed only when the 95% interval sits inside +/- floor, i.e. the data
            # can rule out a gap that size either way. Merely failing to find a gap in a noisy sample
            # would confirm "no difference" for any player with few enough balls.
            if self._rules_out(abs(cmp_rel), p_val, floor, units):
                return "CONFIRMED", "Medium" if n >= 3 * min_n else "Low"
            if p_val < 0.05:
                return "PARTIALLY TRUE", "Low"      # a real gap, but one smaller than the floor
            return "UNPROVEN", "Low"
        s = np.sign(cmp_rel) * want
        support = s > 0 and p_val < 0.05 and abs(cmp_rel) >= floor
        weak = s > 0 and p_val < 0.20
        contra = s < 0 and p_val < 0.05
        sec_support = any(np.sign(r) * w > 0 and pv < 0.05 and abs(r) >= floor for r, pv, w in (sec or []))
        sec_contra = any(np.sign(r) * w < 0 and pv < 0.05 and abs(r) >= floor for r, pv, w in (sec or []))
        if support and not sec_contra:
            return "CONFIRMED", "High" if p_val < 0.01 and n >= 3 * min_n else "Medium"
        if contra and abs(cmp_rel) >= floor:
            return "BUSTED", "Medium" if sec_support else "High"
        if support or weak or sec_support:
            return "PARTIALLY TRUE", "Medium" if (p_val < 0.10 or sec_support) else "Low"
        if contra:
            return "BUSTED", "High"
        # Not significant either way. The claim is busted only if the sample is tight enough to rule
        # out a gap as large as the floor; otherwise the data cannot tell, which is not the same as false.
        if self._rules_out(cmp_rel * want, p_val, floor, units):
            return "BUSTED", "Medium"
        return "UNPROVEN", "Medium" if n >= 3 * min_n else "Low"

    @staticmethod
    def _rules_out(effect: float, p_val: float, floor: float, units: int | None = None) -> bool:
        """True when the 95% interval of `effect` (signed so positive supports the claim) sits below `floor`.

        The standard error is recovered from the two-sided p-value, so this works for every archetype
        without each one having to pass its own interval. It has to be read back off the same curve
        the p-value came from: Student's t on `units` matches or innings where one was used, else the
        normal curve. Reading a t-based p-value off the normal curve draws the interval too narrow
        (by more than a tenth at 8 matches), which rules claims out on records too short to do it. The p-values for
        counts of wins come from the normal curve after a continuity correction, which widens the
        interval, so those err on the side of not ruling out.
        """
        if not np.isfinite(effect) or effect == 0 or not 0 < p_val < 1:
            return False
        curve = student_t(units - 1) if units is not None and units >= 2 else normal
        se = abs(effect) / curve.isf(p_val / 2)
        return effect + curve.isf(0.025) * se < floor

    @staticmethod
    def _stat_block(n, unit, z, p_val, actual, se, scale=1.0):
        lo = hi = None
        if se is not None and np.isfinite(se):
            lo, hi = (actual - 1.96 * se) * scale, (actual + 1.96 * se) * scale
        return {"sample_size": int(n), "sample_unit": unit, "p_value": _r(p_val, 4), "z_score": _r(z, 2),
                "ci_low": _r(lo, 1), "ci_high": _r(hi, 1)}

    def _comparison_stats(self, compare, scale=1.0, unit="balls"):
        return self._stat_block(compare.n, unit, compare.z, compare.p, compare.a, compare.se_a, scale) | {
            "covered_n": compare.covered_n, "total_n": compare.total_n,
        }

    @staticmethod
    def _fmt_p(p_val):
        return "p < 0.001" if p_val < 0.001 else f"p = {p_val:.3f}"

    def _bat_secondaries(self, A, B, strata, out="out", scoring=None, hazard=None):
        """Average, dot-ball and boundary rates beside a strike rate. `out` picks which dismissals count:
        "out" is every way of being out, "bout" only those a bowler is credited with (see
        _dismissals_on_faced_balls), which is the fair count when the claim is about a kind of bowling."""
        c_out = hazard if hazard is not None else _Cmp(A, B, out, strata)
        c_rpb = scoring if scoring is not None else _Cmp(A, B, "rpb", strata)
        c_dot = _Cmp(A, B, "isdot", strata)
        c_bnd = _Cmp(A, B, "bnd", strata)
        avg_a = c_rpb.a / c_out.a if c_out.a > 0 else None
        avg_b = c_rpb.b / c_out.b if c_out.b > 0 else None
        mets = [
            _metric("Average", avg_a, avg_b),
            _metric("Dot Ball %", 100 * c_dot.a, 100 * c_dot.b, "%"),
            _metric("Boundary %", 100 * c_bnd.a, 100 * c_bnd.b, "%"),
            self._bpd(c_out),
        ]
        return mets, c_out

    def _result(self, entities, hypothesis, verdict, confidence, headline, explanation, primary, secondary,
                statistics, chart, chart_label, *, verdict_line=None, comparator_label=None, comparison_lenses=None,
                context_breakdown=None):
        if comparison_lenses is None and comparator_label and statistics and primary:
            comparison_lenses = [{
                "label": comparator_label, "primary": primary,
                "secondary": next((m for m in secondary if m["label"].lower()
                                   in ("balls per dismissal", "balls per wicket")), None),
                "sample": statistics["sample_size"], "sample_unit": statistics["sample_unit"],
                "covered_n": statistics.get("covered_n", statistics["sample_size"]),
                "total_n": statistics.get("total_n", statistics["sample_size"]),
                "z_score": statistics["z_score"], "p_value": statistics["p_value"],
                "note": "", "is_verdict_basis": True,
            }]
        line = verdict_line or re.sub(r"\s*\([\d,]+ balls\)(?=\.)", "",
                                     re.sub(r"^[^:]+:\s*", "", headline, count=1))
        if verdict == "SMALL SAMPLE" and statistics and not statistics["sample_size"]:
            line = "There are no comparable IPL records for this claim."
        return {
            "parsed_intent": {"claim_type": None, "entities": entities, "hypothesis": hypothesis},
            "verdict": verdict, "confidence": confidence, "headline": headline, "explanation": explanation,
            "primary_metric": primary, "secondary_metrics": secondary, "statistics": statistics,
            "comparison_chart": chart, "chart_metric_label": chart_label,
            "verdict_line": line,
            "comparator_label": comparator_label,
            "comparison_lenses": comparison_lenses or [],
            "context_breakdown": context_breakdown,
        }

    def _unsupported(self, claim_text: str, p: dict) -> dict:
        hint = ""
        for pid in p.get("unread_names", []):
            given, *_, surname = self._name(pid).split()
            hint += (f" If you meant the player {given} {surname}, write the first name too: '{surname.lower()}' "
                     "on its own is read as the everyday word.")
        result = {
            "claim": claim_text,
            "parsed_intent": {"claim_type": "unsupported", "entities": {
                "player": self._name(p["players"][0]) if p.get("players") else None,
                "bowling_type": p["bowling"][0] if p.get("bowling") else None, "ground": p.get("ground"),
                "phase": p.get("phase"), "innings": p.get("innings")}, "hypothesis": p.get("hypothesis", "null")},
            "verdict": "SMALL SAMPLE", "confidence": "Low",
            "headline": "This claim could not be matched to a testable pattern.",
            "explanation": ("Name a player, ground, bowling style, phase or era, e.g. 'Kohli struggles against "
                            "left-arm spin', 'Chepauk favours spinners' or 'Bumrah is the best death bowler'." + hint),
            "primary_metric": None, "secondary_metrics": [], "statistics": None, "comparison_chart": [],
            "chart_metric_label": None, "supported": False, "unmatched": True,
            "verdict_line": "This claim could not be matched to a testable pattern.",
            "comparator_label": None, "comparison_lenses": [], "context_breakdown": None,
        }
        if scope := p.get("unsupported_filter"):
            target, reason = scope
            headline = f"Cannot filter by '{target}' — {reason}."
            result.update(headline=headline, verdict_line=headline, unsupported_filter=target, unsupported_reason=reason, explanation=(
                f"'{target}' cannot be applied to this query. "
                "Try a bowling style, player role (all-rounders, specialists, part-timers or wicketkeepers), "
                "nationality, phase, IPL venue, season, or a specific player or team." + hint
            ))
        elif p.get("comparison_metric"):
            headline = "Unable to test this two-player comparison."
            result.update(headline=headline, verdict_line=headline,
                          explanation="The claim did not resolve to one supported IPL metric and scope.")
        return result

    @staticmethod
    def _want(p: dict) -> int:
        return {"positive": 1, "negative": -1, "null": 0}.get(p["hypothesis"], 1)

    # ------------------------------------------------------------------ archetypes
    @staticmethod
    def _bpd(hazard, bowler=False):
        metric = _metric("Balls per wicket" if bowler else "Balls per dismissal",
                         1 / hazard.a if hazard.a > 0 else None, 1 / hazard.b if hazard.b > 0 else None)
        metric["relative_delta_pct"] = round(100 * (hazard.b / hazard.a - 1)) if hazard.a > 0 and hazard.b > 0 else None
        return metric

    @staticmethod
    def _lens(label, primary, secondary, compare, note, is_basis, unit="balls", hazard=None):
        return {"label": label, "primary": primary, "secondary": secondary, "sample": compare.n,
                "total_n": compare.total_n, "covered_n": compare.covered_n, "sample_unit": unit,
                "z_score": _r(compare.z, 2), "p_value": _r(compare.p, 4), "note": note,
                "secondary_p_value": _r(hazard.p, 4) if hazard is not None else None,
                "is_verdict_basis": is_basis}

    @staticmethod
    def _cell(label, group, reference, strata, val="rpb", out="bout"):
        bowler = val == "brun"
        scale = 6 if bowler else 100
        unit = "RPO" if bowler else "%" if val == "isdot" else "SR"
        c = _Cmp(group, reference, val, strata)
        rate = _metric(label, scale * c.a, scale * c.b, unit, nd=2 if bowler else 1)
        hazard = _Cmp(group, reference, out, strata)
        secondary = ClaimVerifier._bpd(hazard, bowler)
        dismissals = int(group.loc[hazard.covered, out].sum())
        return {"label": label, "sample": c.n, "total_n": c.total_n, "actual": rate["actual"],
                "peer": rate["baseline"], "delta": rate["delta"], "unit": unit,
                "good_when": "lower" if bowler or val == "isdot" else "higher",
                "secondary_label": "Balls / wicket" if bowler else "Balls / out",
                "secondary_actual": secondary["actual"], "secondary_peer": secondary["baseline"],
                "dismissals": dismissals, "small_sample": c.n < MIN_BALLS or dismissals < 5}

    def _context(self, title, subtitle, groups, strata, val="rpb", out="bout"):
        cells = [self._cell(label, a, b, strata, val, out) for label, a, b in groups if len(a)]
        return {"title": title, "subtitle": subtitle, "cells": sorted(cells, key=lambda c: -c["total_n"])}

    def _joint_batting_verdict(self, scoring, survival, want):
        if scoring.n < MIN_BALLS or not want:
            return self._decide(scoring.n, MIN_BALLS, scoring.rel, scoring.p, want, units=scoring.units)
        scoring_evidence = want * scoring.rel
        survival_evidence = -want * survival.rel
        score_support = scoring_evidence >= EFFECT_FLOOR and scoring.p < 0.05
        survival_support = survival_evidence >= DISMISSAL_EFFECT_FLOOR and survival.p < 0.05
        if score_support and survival_support:
            return "CONFIRMED", "High" if scoring.p < 0.01 and survival.p < 0.01 else "Medium"
        if score_support or survival_support:
            return "PARTIALLY TRUE", "Medium"
        if want < 0 and scoring_evidence <= -EFFECT_FLOOR and scoring.p < 0.05:
            return "BUSTED", "High" if scoring.p < 0.01 else "Medium"
        if survival_evidence <= -DISMISSAL_EFFECT_FLOOR and survival.p < 0.05 and scoring_evidence <= 0:
            return "BUSTED", "High"
        verdict, confidence = self._decide(scoring.n, MIN_BALLS, scoring.rel, scoring.p, want, units=scoring.units)
        rules_out_survival = self._rules_out(survival_evidence, survival.p, DISMISSAL_EFFECT_FLOOR, survival.units)
        if verdict == "BUSTED" and not rules_out_survival:
            return "UNPROVEN", "Low"
        if verdict == "PARTIALLY TRUE" and scoring_evidence < EFFECT_FLOOR:
            return "UNPROVEN", "Low"
        return verdict, confidence

    def _player_metric_observations(self, p: dict, metric: str) -> tuple[str, list]:
        from .leaderboard_qa import _delivery_scope, _metadata_conditions, _observations

        bowling = metric in {"wickets", "economy", "bowling_sr", "bowling_avg"}
        if bowling:
            p = self._as_bowler(p)
        question = {
            **p, "subject_type": "bowler" if bowling else "batter", "metric_key": metric,
            "vs_batter_id": None, "vs_bowler_id": None, "batter_hand": p["hand"],
            "bowling_type": p["matchup_style"] or next(iter(p["bowling"]), None), "stage": self._stat_stage(p),
        }
        where, params = _delivery_scope(question)
        observations = _observations(question)
        if not bowling:
            scope, values = _metadata_conditions(question, "batter", "id")
            if scope:
                observations = f"SELECT * FROM ({observations}) AS batters WHERE {' AND '.join(scope)}"
                params.extend(values)
        return f"WITH scoped AS NOT MATERIALIZED (SELECT d.* FROM deliveries d WHERE {where}), observations AS ({observations})", params

    def _player_count_record(self, p: dict) -> dict:
        pid = p["players"][0]
        metric = p["record_metric"]
        column = "outs" if metric == "wickets" else metric
        cte, params = self._player_metric_observations(p, metric)
        with connect(self.db_path) as con:
            rows = con.execute(f"""
                {cte}, totals AS (
                    SELECT id, sum({column}) AS total, count(DISTINCT match_id) AS matches
                    FROM observations WHERE id IS NOT NULL GROUP BY id
                )
                SELECT id, total, matches, rank() OVER (ORDER BY total DESC) AS rank
                FROM totals ORDER BY total DESC, matches DESC, id
            """, params).fetchall()
        name = self._short(pid)
        scope = f" at {p['ground'].split(',')[0]}" if p["ground"] else ""
        if p["phase"]:
            scope += f" in the {p['phase'].lower()} overs"
        if p["seasons"]:
            season = applied_filter_chips({"seasons": p["seasons"]})[0]["value"]
            scope += f" ({season})"
        player = next((row for row in rows if row[0] == pid), (pid, 0, 0, None))
        rival = next((row for row in rows if row[0] != pid), None)
        _, count, sample, rank = player
        tied = bool(rival and count == rival[1])
        if not rows or rows[0][1] == 0:
            verdict, confidence = "SMALL SAMPLE", "Low"
            line = f"No {metric} were recorded{scope}."
        elif rank == 1:
            verdict, confidence = "CONFIRMED", "High"
            if tied:
                line = f"{name} jointly leads{scope} with {count:,} {metric}, tied with {self._short(rival[0])}."
            elif rival:
                line = (f"{name} leads{scope} with {count:,} {metric}, ahead of "
                        f"#2 {self._short(rival[0])} ({rival[1]:,}).")
            else:
                line = f"{name} leads{scope} with {count:,} {metric}."
        else:
            verdict, confidence = "BUSTED", "High"
            place = f" and ranks #{rank}" if rank else ""
            line = (f"{self._short(rival[0])} leads{scope} with {rival[1]:,} {metric}. "
                    f"{name} has {count:,}{place}.")
        selected = rows[:5]
        if all(row[0] != pid for row in selected):
            selected.append(player)
        chart = [{"label": self._short(key), "value": total, "baseline": None, "sample": matches, "highlight": key == pid}
                 for key, total, matches, _ in selected]
        return self._result(
            {"player": name, "player_id": pid, "ground": p["ground"], "stage": self._stat_stage(p)}, p["hypothesis"],
            verdict, confidence, line, "The ranking counts all recorded deliveries in the selected IPL scope.",
            _metric(metric.title(), count, rival[1] if rival else None, nd=0),
            [_metric("Rank", rank, 1, nd=0)], self._stat_block(sample, "matches", None, None, None, None),
            chart, metric.title(), verdict_line=line, comparator_label=self._short(rival[0]) if rival else None,
        )

    @staticmethod
    def _stat_stage(p: dict) -> str | None:
        if FINAL_WORD.search(p["text"]) and not OTHER_PLAYOFF_WORDS.search(p["text"]):
            return "final"
        return "playoffs" if PLAYOFF_WORDS.search(p["text"]) else None

    def _player_rate_rows(self, p: dict, metric: str, grounds: list[str] | None = None) -> pd.DataFrame:
        cte, params = self._player_metric_observations({**p, "grounds": grounds}, metric)
        with connect(self.db_path) as con:
            return con.execute(f"""
                {cte}
                SELECT venue_canonical, o.match_id, sum(runs) AS runs, sum(balls) AS balls, sum(outs) AS outs
                FROM observations o JOIN matches m ON m.match_id = o.match_id
                WHERE id = ? GROUP BY 1, 2
            """, [*params, p["players"][0]]).df()

    @staticmethod
    def _measured_rate(rows: pd.DataFrame, metric: str) -> tuple[float | None, float, int]:
        numerator, denominator, factor = {
            "average": ("runs", "outs", 1), "strike_rate": ("runs", "balls", 100),
            "economy": ("runs", "balls", 6), "bowling_sr": ("balls", "outs", 1),
            "bowling_avg": ("runs", "outs", 1),
        }[metric]
        total = rows[denominator].sum()
        if not total:
            return None, float("nan"), int(rows.balls.sum())
        rate = rows[numerator].sum() / total
        pulls = (rows[numerator] - rate * rows[denominator]).to_numpy() / total
        se, _ = _match_se([(np.arange(len(rows)), pulls)])
        return factor * rate, factor * se, int(rows.balls.sum())

    def _player_stat(self, p: dict) -> dict:
        from .leaderboard_qa import METRICS

        metric = {"bowling strike rate": "bowling_sr", "ball strike rate": "bowling_sr",
                  "bowling average": "bowling_avg", "economy": "economy",
                  "strike rate": "strike_rate", "batting strike rate": "strike_rate"}.get(p["metric"], "average")
        pid = p["players"][0]
        rows = self._player_rate_rows(p, metric)
        value, _, balls = self._measured_rate(rows, metric)
        name = self._short(pid)
        label = "Bowling SR" if metric == "bowling_sr" else METRICS[metric].label
        name_of_metric = label if metric == "bowling_sr" else label.lower()
        unit = f" {METRICS[metric].unit}" if METRICS[metric].unit else ""
        season = f" in {p['seasons'][0]}" if p["seasons"] and p["seasons"][0] == p["seasons"][1] else ""
        line = (f"{name}'s {name_of_metric}{season} was {value:.2f}{unit} across {balls:,} balls." if value is not None
                else f"{name} has no measurable {name_of_metric}{season} in this scope.")
        return self._result(
            {"player": name, "player_id": pid, "ground": p["ground"], "stage": self._stat_stage(p),
             "innings": self._as_bowler(p)["innings"] if metric in {"economy", "bowling_sr", "bowling_avg"} else p["innings"]},
            p["hypothesis"], "ANSWER" if value is not None else "SMALL SAMPLE", "High" if value is not None else "Low",
            line, f"The IPL archive has {len(rows):,} matching matches.", _metric(label, value, None, unit, nd=2),
            [], self._stat_block(balls, "balls", None, None, None, None), [], label, verdict_line=line,
        )

    def _bowler_style_economy(self, p: dict) -> dict:
        pid, style = p["players"][0], p["own_style"]
        cte, params = self._player_metric_observations(p, "economy")
        with connect(self.db_path) as con:
            groups = {mine: (float(runs), int(balls)) for mine, runs, balls in con.execute(f"""
                {cte}
                SELECT id = ? AS mine, sum(runs), sum(balls)
                FROM observations WHERE id IS NOT NULL GROUP BY mine
            """, [*params, pid]).fetchall()}
        runs, balls = groups.get(True, (0, 0))
        peer_runs, peer_balls = groups.get(False, (0, 0))
        actual = 6 * runs / balls if balls else None
        baseline = 6 * peer_runs / peer_balls if peer_balls else None
        name = self._short(pid)
        scope = f"bowling {style.lower()}"
        if p["phase"]:
            scope += f" in the {p['phase'].lower()} overs"
        line = (f"{name} conceded {actual:.2f} runs per over {scope} across {balls:,} legal balls."
                if balls else f"{name} has no recorded legal balls {scope} in this IPL scope.")
        explanation = "Bowling economy is runs charged to the bowler per six legal balls."
        if baseline is not None:
            explanation += f" Other IPL bowlers using this style in the same scope conceded {baseline:.2f} per over."
        return self._result(
            {"player": name, "player_id": pid, "role": "bowling", "bowling_type": style, "ground": p["ground"],
             "innings": self._as_bowler(p)["innings"], "stage": self._stat_stage(p)},
            p["hypothesis"], "ANSWER" if balls >= MIN_BALLS else "SMALL SAMPLE",
            "High" if balls >= MIN_BALLS else "Low", line, explanation,
            _metric("Economy", actual, baseline, " rpo", nd=2), [],
            self._stat_block(balls, "balls", None, None, None, None), [], "Economy",
            verdict_line=line, comparator_label=f"Other IPL {style.lower()} bowlers",
        )

    def _batting_average_comparison(self, p: dict, kind: str, min_balls: int | None = None) -> dict:
        pid = p["players"][0]
        name = self._short(pid)
        style = next(iter(p["bowling"]), None)
        stage = self._stat_stage(p)
        scope = self._average_observations(p, kind, style, stage)
        if kind == "player_vs_bowling_type" and style:
            scope = scope[scope.bowling_type.isin(BOWLING_TYPES)]
        mine = scope[scope.batter_id == pid]
        entities = {"player": name, "player_id": pid, "role": "batting", "ground": p["ground"],
                    "bowling_type": style, "stage": stage}
        dismissal = "credited_outs" if style or kind == "batter_vs_bowler" else "outs"
        if kind == "player_comparison":
            rival = p["players"][1]
            first, second = (name, mine), (self._short(rival), scope[scope.batter_id == rival])
            entities.update(opponent=self._short(rival), opponent_player_id=rival)
        elif kind == "batter_vs_bowler":
            rival = p["players"][1]
            first = f"against {self._short(rival)}", mine[mine.bowler_id == rival]
            second = "against other bowlers of the same style", mine[
                (mine.bowler_id != rival) & self._bowl_mask(mine, self.pl.loc[rival, "bowling_type"])
            ]
            entities["bowler_id"] = rival
        elif kind == "player_vs_bowling_type" and style:
            target = self._bowl_mask(mine, style)
            first = f"against {style.lower()}", mine[target]
            other = next((value for value in p["bowling"][1:] if value != style), None)
            if other or self._PLAYER_ORDER.search(p["text"]):
                rest = mine[~target]
                second = (f"against {other.lower()}", rest[self._bowl_mask(rest, other)]) if other else (
                    "against other styles", rest
                )
            else:
                peers = scope[scope.batter_id != pid]
                second = "for IPL peers against the same style", peers[self._bowl_mask(peers, style)]
        elif kind == "player_at_ground":
            at_ground = mine.venue_canonical == p["ground"]
            first, second = (f"at {p['ground'].split(',')[0]}", mine[at_ground]), ("elsewhere", mine[~at_ground])
        elif kind == "player_in_phase" and p["other_phase"]:
            first = f"in the {p['phase'].lower()} overs", mine[mine.phase == p["phase"]]
            second = f"in the {p['other_phase'].lower()} overs", mine[mine.phase == p["other_phase"]]
        elif kind == "player_innings_split":
            innings = p["innings"]
            labels = {1: "batting first", 2: "chasing"}
            first, second = (labels[innings], mine[mine.innings == innings]), (labels[3 - innings], mine[mine.innings != innings])
        elif kind == "player_home_away":
            venues = mine[["batting_team", "venue_canonical"]].drop_duplicates()
            locations = {(team, venue): "Home" if venue.startswith(HOME_VENUE_PREFIXES[team]) else "Away"
                         for team, venue in venues.itertuples(index=False, name=None) if team in HOME_VENUE_PREFIXES}
            location = pd.MultiIndex.from_frame(mine[["batting_team", "venue_canonical"]]).map(locations)
            first, second = ("at home", mine[location == "Home"]), ("away", mine[location == "Away"])
            if p["team_location"] == "away":
                first, second = second, first
            entities["team_location"] = p["team_location"].title()
        elif kind == "player_form_shift":
            year = self._split_year(p["text"])
            first, second = (f"since {year}", mine[mine.season >= year]), (f"before {year}", mine[mine.season < year])
        elif kind == "playoff_performance":
            postseason = mine.stage.eq("Final") if stage == "final" else mine.playoff
            played = mine[postseason]
            first = ("in finals" if stage == "final" else "in the playoffs"), played
            second = "in the league stage", mine[mine.stage.eq("League") & mine.season.isin(played.season)]
        else:
            phase = f"in the {p['phase'].lower()} overs" if p["phase"] else "in this scope"
            first, second = (phase, mine), ("for IPL peers in the same scope", scope[scope.batter_id != pid])
        want = self._want(p)
        if p["hypothesis"] == "positive" and not (
            self._PLAYER_ORDER.search(p["text"]) or FORM_CHANGE.search(p["text"])
            or re.search(r"\b(?:best|worst|high(?:er|est)?|low(?:er|est)?|more|less)\b", p["text"])
        ):
            want = 0
        if kind == "player_form_shift":
            want = self._cue_want(p, FORM_UP, FORM_DOWN)
        return self._average_result(entities, p, first, second, dismissal, want, min_balls or MIN_BALLS)

    def _average_observations(self, p: dict, kind: str, style: str | None, stage: str | None) -> pd.DataFrame:
        from .leaderboard_qa import _delivery_scope, _metadata_conditions

        # Attribute dismissals to the player out at the delivery where they happened,
        # including batters dismissed before facing a ball and wickets off wides.
        question = {
            **p, "metric_key": "average", "subject_type": "batter", "batter_hand": p["hand"],
            "vs_batter_id": None, "vs_bowler_id": None,
            "bowling_type": None if kind == "player_vs_bowling_type" else style,
            "stage": None if kind == "playoff_performance" else stage,
            "innings": None if kind == "player_innings_split" else p["innings"],
            "ground": None if kind == "player_at_ground" else p["ground"],
            "phase": None if kind == "player_in_phase" and p["other_phase"] else p["phase"],
            "seasons": None if kind == "player_form_shift" else p["seasons"],
        }
        where, params = _delivery_scope(question)
        compare_peers = (
            kind == "player_in_phase" and not p["other_phase"]
            or kind == "player_vs_bowling_type" and (
                not style or len(p["bowling"]) == 1 and not self._PLAYER_ORDER.search(p["text"])
            )
        )
        if not compare_peers:
            ids = p["players"][:2]
            params.extend((ids, ids))
            where += " AND (d.batter_id IN (SELECT unnest(?)) OR d.player_out_id IN (SELECT unnest(?)))"
        filters, values = _metadata_conditions(question, "batter", "batter_id")
        batter_filter = "WHERE " + " AND ".join(filters) if filters else ""
        dimensions = "match_id, season, innings, phase, venue_canonical, batting_team, bowler_id, bowling_type, bowling_category"
        with connect(self.db_path) as con:
            frame = con.execute(f"""
                WITH scoped AS (
                    SELECT {dimensions}, batter_id, player_out_id, runs_batter, is_batter_ball, is_bowler_wicket, wicket_kind
                    FROM deliveries d WHERE {where}
                ), events AS (
                    SELECT {dimensions}, batter_id, runs_batter AS runs, is_batter_ball::INT AS balls,
                           0 AS outs, 0 AS credited_outs FROM scoped
                    UNION ALL
                    SELECT {dimensions}, player_out_id, 0, 0, 1, is_bowler_wicket::INT FROM scoped
                    WHERE player_out_id IS NOT NULL AND wicket_kind NOT IN ('retired hurt', 'retired not out')
                ), totals AS (
                    SELECT {dimensions}, batter_id, sum(runs) AS runs, sum(balls) AS balls,
                           sum(outs) AS outs, sum(credited_outs) AS credited_outs
                    FROM events {batter_filter} GROUP BY ALL
                )
                SELECT totals.*, coalesce(s.stage, 'League') AS stage
                FROM totals LEFT JOIN match_stages s USING (match_id)
            """, [*params, *values]).df()
        frame["mcode"] = pd.factorize(frame.match_id)[0]
        frame["playoff"] = frame.stage.ne("League")
        return frame

    def _average_result(self, entities, p, first, second, dismissal, want, min_balls):
        (label_a, a), (label_b, b) = first, second
        outs_a, outs_b = (int(group[dismissal].sum()) for group in (a, b))
        avg_a = a.runs.sum() / outs_a if outs_a else None
        avg_b = b.runs.sum() / outs_b if outs_b else None
        balls_a, balls_b = (int(group.balls.sum()) for group in (a, b))
        size = min(balls_a, balls_b)
        z = pv = se = delta = None
        verdict, confidence = "SMALL SAMPLE", "Low"
        if avg_a is not None and avg_b is not None and min(a.mcode.nunique(), b.mcode.nunique()) >= 2:
            delta = avg_a - avg_b
            se, matches = _match_se([
                (group.mcode.to_numpy(), sign * (group.runs - average * group[dismissal]).to_numpy() / outs)
                for group, average, outs, sign in ((a, avg_a, outs_a, 1), (b, avg_b, outs_b, -1))
            ])
            z = delta / se if se > 1e-12 else 0.0
            pv = _t_to_p(z, matches)
            verdict, confidence = self._decide(size, min_balls, delta / max(avg_b, 0.01), pv, want, units=matches)
        if not want and p["hypothesis"] != "null" and avg_a is not None:
            verdict, confidence = "ANSWER", "High"
        values = [f"{avg:.2f}" if avg is not None else "unavailable" for avg in (avg_a, avg_b)]
        if entities.get("opponent_player_id"):
            line = f"{label_a} vs {label_b}: {values[0]} vs {values[1]} batting average."
        else:
            line = f"{entities['player']}'s batting average was {values[0]} {label_a} and {values[1]} {label_b}."
        count = "bowler-credited dismissals" if dismissal == "credited_outs" else "dismissals"
        explanation = (f"Batting average divides runs by {count}. "
                       f"The two records cover {balls_a:,} and {balls_b:,} balls, with {outs_a:,} and {outs_b:,} dismissals.")
        chart = [{"label": label, "value": _r(value, 2), "baseline": None, "sample": balls, "highlight": i == 0}
                 for i, (label, value, balls) in enumerate(((label_a, avg_a, balls_a), (label_b, avg_b, balls_b)))]
        stats = self._stat_block(size, "balls", z, pv, delta, se)
        stats["interval_target"] = "gap"
        return self._result(
            entities, p["hypothesis"], verdict, confidence, line, explanation, _metric("Batting average", avg_a, avg_b, nd=2),
            [], stats, chart, "Batting average", verdict_line=line, comparator_label=label_b,
        )

    def _player_venue_comparison(self, p: dict) -> dict:
        from .leaderboard_qa import METRICS

        pid = p["players"][0]
        metric = p["venue_metric"]
        grounds = [p["ground"], p["comparison_ground"]]
        rows = self._player_rate_rows({**p, "ground": None}, metric, grounds)
        groups = [rows[rows.venue_canonical == ground] for ground in grounds]
        (a, a_se, a_balls), (b, b_se, b_balls) = [self._measured_rate(group, metric) for group in groups]
        sample, units = min(a_balls, b_balls), min(map(len, groups))
        verdict, confidence, z, pv = "SMALL SAMPLE", "Low", None, None
        if a is not None and b is not None and units >= 2:
            se = math.hypot(a_se, b_se)
            z = (a - b) / se if se > 1e-12 else 0.0
            pv = _t_to_p(z, units)
            direction = VENUE_COMPARISON.search(p["text"])[metric]
            want = -1 if re.search(r"\b(?:less|lower|slower|worse)\b", direction) else 1
            if metric == "economy" and re.search(r"\b(?:better|worse)\b", direction):
                want = -want
            verdict, confidence = self._decide(sample, MIN_BALLS, (a - b) / b if b else 0.0, pv, want, units=units)
            if verdict == "PARTIALLY TRUE":
                verdict, confidence = "UNPROVEN", "Low"
        name = self._short(pid)
        label = METRICS[metric].label
        display = [ground.split(",")[0] for ground in grounds]
        values = [f"{value:.2f}" if value is not None else "unavailable" for value in (a, b)]
        line = f"{name}'s {label.lower()} was {values[0]} at {display[0]} and {values[1]} at {display[1]}."
        chart = [{"label": place, "value": _r(value, 2), "baseline": None, "sample": balls, "highlight": i == 0}
                 for i, (place, value, balls) in enumerate(zip(display, (a, b), (a_balls, b_balls), strict=True))]
        return self._result(
            {"player": name, "player_id": pid, "ground": grounds[0], "comparison_ground": grounds[1],
             "stage": self._stat_stage(p)}, p["hypothesis"], verdict, confidence, line,
            f"The two venue records cover {a_balls:,} balls at {display[0]} and {b_balls:,} at {display[1]}.",
            _metric(label, a, b, METRICS[metric].unit, nd=2), [],
            self._stat_block(sample, "balls", z, pv, a, a_se), chart, label,
            verdict_line=line, comparator_label=display[1],
        )

    def _player_vs_type(self, p: dict) -> dict:
        pid, b = p["players"][0], next(iter(p["bowling"]), None)
        scope = self._scope(self.bat, p, matchup_style=False)
        if b:
            scope = scope[scope.bowling_type.isin(BOWLING_TYPES)]
        mine, others = scope[scope.batter_id == pid], scope[scope.batter_id != pid]
        tgt = mine[self._bowl_mask(mine, b)] if b else mine
        peers = others[self._bowl_mask(others, b)] if b else others
        named_other = next((bt for bt in p["bowling"][1:] if bt != b), None)
        own_primary = bool(named_other or re.search(
            r"\b(?:slows? down|speeds? up|prefer\w*|(?:better|worse|faster|slower|more|less)\b.*\bthan)\b", p["text"]))
        if b is None:
            unfiltered = self._scope(self.bat[self.bat.batter_id == pid], {
                **p, "bowler_role": None, "bowler_country": None, "opposition": None,
            })
            rest = unfiltered[~unfiltered.index.isin(mine.index)]
        elif named_other:
            rest = mine[self._bowl_mask(mine, named_other) & ~self._bowl_mask(mine, b)]
        else:
            rest = mine[~self._bowl_mask(mine, b)]
        peer_label = "Matched IPL peers"
        own_style = named_other or {"Spin": "Pace", "Pace": "Spin"}.get(b)
        own_label = f"His record vs {self._bowl_label(own_style)}" if own_style else "Record vs other bowling"
        own_strata = ["phase", "order_bracket"]
        peer_sr, peer_out = _Cmp(tgt, peers, "rpb", BAT_PEER_STRATA), _Cmp(tgt, peers, "bout", BAT_PEER_STRATA)
        own_sr, own_out = _Cmp(tgt, rest, "rpb", own_strata), _Cmp(tgt, rest, "bout", own_strata)
        c, hazard, baseline, strata = ((own_sr, own_out, rest, own_strata) if own_primary else
                                       (peer_sr, peer_out, peers, BAT_PEER_STRATA))
        secs, _ = self._bat_secondaries(tgt, baseline, strata, out="bout", scoring=c, hazard=hazard)
        want = self._want(p)
        verdict, conf = (self._decide(c.n, MIN_BALLS, c.rel, c.p, want, units=c.units) if own_primary
                         else self._joint_batting_verdict(c, hazard, want))
        peer_metric = _metric("Strike Rate", 100 * peer_sr.a, 100 * peer_sr.b)
        own_metric = _metric("Strike Rate", 100 * own_sr.a, 100 * own_sr.b)
        primary, comparator = (own_metric, own_label) if own_primary else (peer_metric, peer_label)
        peer_note = "Other IPL batters against the same bowling, matched by phase, batting order and season."
        own_note = "The same batter against different bowling in the same phases and batting positions."
        if np.isfinite(peer_sr.b) and np.isfinite(own_sr.b):
            peer_gap, own_gap = peer_sr.a - peer_sr.b, own_sr.a - own_sr.b
            if peer_gap * own_gap < 0:
                own_note += " His own scoring split and his edge over peers point in different directions."
            else:
                own_note += " Both baselines put his scoring on the same side of par."
        lenses = [
            self._lens(peer_label, peer_metric, self._bpd(peer_out), peer_sr, peer_note, not own_primary,
                       hazard=peer_out),
            self._lens(own_label, own_metric, self._bpd(own_out), own_sr, own_note, own_primary, hazard=own_out),
        ]
        if own_primary:
            lenses.reverse()

        context = self._context("Where it holds, where it doesn't",
                                "Strike rate and balls per dismissal against peers facing the same style.",
                                ((f"{phase} · {ORDER_LABELS[order]}", g,
                                  peers[(peers.phase == phase) & (peers.order_bracket == order)])
                                 for (phase, order), g in tgt.groupby(["phase", "order_bracket"], observed=True)),
                                ["season"])
        chart, chips = [], []
        for bt in BOWLING_TYPES:
            a = mine[mine.bowling_type == bt]
            if len(a) < 12:
                continue
            matchup = _Cmp(a, others[others.bowling_type == bt], "rpb", BAT_PEER_STRATA)
            highlight = self._includes_bowling_type(b, bt)
            metric = _metric("Strike Rate", 100 * matchup.a, 100 * matchup.b)
            chart.append({"label": bt, "value": metric["actual"], "baseline": metric["baseline"],
                          "sample": matchup.n, "highlight": highlight})
            if highlight and b in ("Pace", "Spin", LEFT_ARM_SPIN) and metric["delta"] is not None:
                chips.append({"label": bt, "delta": metric["delta"], "unit": "SR", "sample": matchup.n,
                              "small_sample": matchup.n < MIN_BALLS})
        if chips:
            context["subtype_chips"] = chips

        name, lab = self._short(pid), self._bowling_matchup(p, b)
        if not c.n:
            line = f"There are too few comparable balls to judge {name} against {lab}."
        elif own_primary:
            direction = "slower" if c.a < c.b else "faster" if c.a > c.b else "at the same rate"
            other_style = self._bowl_label(own_style) if own_style else "other bowling"
            line = (f"{name} scores {direction} against {lab} ({100 * c.a:.1f} SR) "
                    f"than against {other_style} ({100 * c.b:.1f}).")
        else:
            gap = abs(primary["delta"])
            scoring = ("scores around peer par" if abs(c.rel) < EFFECT_FLOOR else
                       f"scores {gap:.1f} SR {'above' if c.a > c.b else 'below'} peer par")
            if hazard.a > 0 and hazard.b > 0 and abs(hazard.rel) >= DISMISSAL_EFFECT_FLOOR:
                survival = self._bpd(hazard)["relative_delta_pct"]
                middle = next((cell for cell in context["cells"] if cell["label"] == "Middle · #4–6"
                               and not cell["small_sample"] and (cell["delta"] or 0) >= 5), None)
                extra = f", with {middle['delta']:+.1f} SR at #4–6 in the middle overs" if middle and abs(c.rel) < EFFECT_FLOOR else ""
                survival_text = (f"lasts {survival:.0f}% longer per dismissal" if survival > 0 else
                                 f"faces {abs(survival):.0f}% fewer balls per dismissal")
                if c.rel < -EFFECT_FLOOR and survival > 0:
                    line = (f"{name} is tied down by {lab} at {gap:.1f} SR below par, "
                            f"but {survival_text}.")
                else:
                    line = f"{name} {scoring} against {lab} and {survival_text}{extra}."
            else:
                line = f"{name} {scoring} against {lab}."
        where = f" in the {p['phase'].lower()} overs" if p["phase"] else ""
        expl = (f"{name} struck at {100 * c.a:.1f} against {lab}{where}, compared with {100 * c.b:.1f} "
                f"for {comparator[0].lower() + comparator[1:]}. " if c.n else "")
        if c.n:
            dismissals = int(tgt.loc[hazard.covered, "bout"].sum())
            expl += f"The comparison covers {c.n:,} balls and {dismissals} bowler-credited dismissals (run-outs not counted). "
        if c.n < c.total_n:
            expl += f"{c.total_n - c.n:,} balls had no comparable reference and were left out of both rates. "
        expl += "The verdict is based on scoring." if own_primary else "The verdict weighs scoring and how often the batter gets out."
        stats = self._comparison_stats(c, 100)
        return self._result(
            {"player": self._name(pid), "player_id": pid, "bowling_type": b, "ground": p["ground"], "role": "batting"},
            p["hypothesis"], verdict, conf, f"{self._vword(verdict)}: {line}", expl, primary, secs, stats, chart,
            "Strike Rate", verdict_line=line, comparator_label=comparator, comparison_lenses=lenses,
            context_breakdown=context)

    def _player_at_ground(self, p: dict) -> dict:
        pid = p["players"][0]
        g = p["ground"]
        if self._is_bowler(pid, p):
            return self._bowler_at_ground(p)
        mine = self._scope(self.bat[self.bat.batter_id == pid], p, ground=False)
        here, away = mine[mine.venue_canonical == g], mine[mine.venue_canonical != g]
        c = _Cmp(here, away, "rpb", ["season"])
        secs, c_out = self._bat_secondaries(here, away, ["season"])
        # does the ground flatter everyone? all batters here against all batters elsewhere, season by season,
        # each season counting as much as it does in his own balls here (the same matching as his own gap)
        lg = self._scope(self.bat, p, ground=False)
        lg = lg[lg.batter_id != pid]
        lg_here, lg_away = lg[lg.venue_canonical == g], lg[lg.venue_canonical != g]
        here_peers = _Cmp(here, lg_here, "rpb", BAT_PEER_STRATA)
        away_peers = _Cmp(here, lg_away, "rpb", BAT_PEER_STRATA)
        ground_boost = here_peers.b / away_peers.b - 1 if away_peers.b > 0 and np.isfinite(here_peers.b) else 0.0
        adj_rel = (1 + c.rel) / (1 + ground_boost) - 1 if c.n else 0.0
        rpb_avg_here = c.a / c_out.a if c_out.a > 0 else None
        rpb_avg_away = c.b / c_out.b if c_out.b > 0 else None
        want = self._want(p)
        # "loves batting here" is about output: strike rate, backed by average
        avg_rel = (rpb_avg_here / rpb_avg_away - 1) if rpb_avg_here and rpb_avg_away else 0.0
        verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, want, sec=[(-c_out.rel, c_out.p, want)], units=c.units)
        if verdict == "CONFIRMED" and np.sign(adj_rel) * want <= 0:
            verdict, conf = "PARTIALLY TRUE", "Medium"
        name, gname = self._short(pid), g.split(",")[0]
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} strikes at "
                    f"{100 * c.a:.1f} at {gname} vs {100 * c.b:.1f} elsewhere in the same seasons ({c.n} balls).")
        expl = (f"{name} has faced {c.n} balls at {gname}, scoring at {100 * c.a:.1f}"
                + (f" with an average of {rpb_avg_here:.1f}" if rpb_avg_here else "")
                + f", against a season-matched {100 * c.b:.1f}"
                + (f" and average {rpb_avg_away:.1f}" if rpb_avg_away else "")
                + f" elsewhere (z = {c.z:.2f}, {self._fmt_p(c.p)}). "
                f"The ground itself lifts every batter's strike rate by {100 * ground_boost:+.1f}%, so relative to the "
                f"venue {name} is {100 * adj_rel:+.1f}% {'better' if adj_rel >= 0 else 'worse'} than usual.")
        top = mine.groupby("venue_canonical", observed=True).agg(n=("rpb", "size"), sr=("rpb", "mean")).query("n >= 60")
        top = top.sort_values("n", ascending=False).head(7)
        if g not in top.index and len(here):
            top.loc[g] = [len(here), here.rpb.mean()]
        overall = 100 * mine.rpb.mean() if len(mine) else None
        chart = [{"label": v.split(",")[0], "value": _r(100 * r.sr), "baseline": _r(overall), "sample": int(r.n),
                  "highlight": v == g} for v, r in top.iterrows()]
        context = self._context("Scoring by phase at this ground", "Peers at the same ground, batting position and season.",
                                ((ph, a, lg_here[lg_here.phase == ph])
                                 for ph, a in here.groupby("phase", observed=True)), ["order_bracket", "season"])
        primary = _metric("Strike Rate", 100 * c.a, 100 * c.b)
        return self._result(
            {"player": self._name(pid), "player_id": pid, "ground": g, "bowling_type": None},
            p["hypothesis"], verdict, conf, headline, expl,
            primary,
            secs + [_metric("Venue-adjusted SR edge", 100 * adj_rel, 0.0, "%"),
                    {"label": "Average edge", "actual": _r(100 * avg_rel), "baseline": 0.0,
                     "delta": _r(100 * avg_rel), "unit": "%"}],
            self._comparison_stats(c, 100), chart, "Strike Rate",
            comparator_label="Own record at other grounds", context_breakdown=context,
            comparison_lenses=[
                self._lens("Own record at other grounds", primary, secs[-1], c,
                           "The same player at other grounds in matching seasons.", True),
                self._lens("Matched IPL peers", _metric("Strike Rate", 100 * here_peers.a, 100 * here_peers.b),
                           self._bpd(_Cmp(here, lg_here, "out", BAT_PEER_STRATA)), here_peers,
                           "Other batters at this venue in the same phase, batting position and season.", False),
            ])

    def _bowler_at_ground(self, p: dict) -> dict:
        p = self._as_bowler(p)
        pid = p["players"][0]
        g = p["ground"]
        scope = self._scope(self.bowl, p, ground=False)
        mine = scope[scope.bowler_id == pid]
        here, away = mine[mine.venue_canonical == g], mine[mine.venue_canonical != g]
        c = _Cmp(here, away, "brun", ["season"])
        w = _Cmp(here, away, "bwk", ["season"])
        want = self._want(p)
        verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, -want, sec=[(w.rel, w.p, want)], units=c.units)
        name, gname = self._short(pid), g.split(",")[0]
        if p["innings"]:
            gname += " when " + self._BOWLING_INNINGS[p["innings"]]
        econ = lambda x: 6 * x
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} concedes "
                    f"{econ(c.a):.2f} an over at {gname} vs {econ(c.b):.2f} elsewhere ({c.n} balls).")
        expl = (f"Over {c.n} balls at {gname}, {name} concedes {econ(c.a):.2f} runs an over and takes a wicket "
                f"every {1 / w.a:.0f} balls" if w.a > 0 else f"Over {c.n} balls at {gname}, {name} concedes "
                f"{econ(c.a):.2f} an over")
        expl += f", against a season-matched {econ(c.b):.2f} elsewhere (z = {c.z:.2f}, {self._fmt_p(c.p)})."
        top = mine.groupby("venue_canonical", observed=True).agg(n=("brun", "size"), r=("brun", "mean")).query("n >= 60")
        top = top.sort_values("n", ascending=False).head(7)
        chart = [{"label": v.split(",")[0], "value": _r(6 * r.r), "baseline": _r(6 * mine.brun.mean()),
                  "sample": int(r.n), "highlight": v == g} for v, r in top.iterrows()]
        peers = scope[(scope.bowler_id != pid) & (scope.venue_canonical == g)]
        context = self._context("Bowling by phase at this ground", "Peers at the same ground, opposing batting position and season.",
                                ((ph, a, peers[peers.phase == ph])
                                 for ph, a in here.groupby("phase", observed=True)),
                                ["order_bracket", "season"], "brun", "bwk")
        primary = _metric("Economy", econ(c.a), econ(c.b), nd=2)
        peer = _Cmp(here, peers, "brun", BAT_PEER_STRATA)
        return self._result(
            {"player": self._name(pid), "player_id": pid, "ground": g, "bowling_type": None, "innings": p["innings"]},
            p["hypothesis"], verdict, conf, headline, expl,
            primary,
            [_metric("Balls per Wicket", 1 / w.a if w.a > 0 else None, 1 / w.b if w.b > 0 else None)],
            self._comparison_stats(c, 6), chart, "Economy (runs per over)",
            comparator_label="Own record at other grounds", context_breakdown=context,
            comparison_lenses=[
                self._lens("Own record at other grounds", primary, self._bpd(w, True), c,
                           "The same bowler at other grounds in matching seasons.", True),
                self._lens("Matched IPL peers", _metric("Economy", econ(peer.a), econ(peer.b), nd=2),
                           self._bpd(_Cmp(here, peers, "bwk", BAT_PEER_STRATA), True), peer,
                           "Other bowlers at this venue in the same phase, opposing batting position and season.", False),
            ])

    def _rank(self, df: pd.DataFrame, key: str, val: str, min_n: int, higher_better: bool, pid: str,
              strata: list[str] | None = None):
        """Rank on an era-adjusted rate: each ball minus that season's average, added back
        to the all-seasons average. Without it 'best ever' lists fill with 2024-26 players,
        because a death-overs strike rate of 180 was elite in 2012 and ordinary in 2025."""
        excess = df[val] - df.groupby(strata or ["season"], observed=True)[val].transform("mean")
        df = df.assign(_adj=excess + df[val].mean())
        by = df.groupby(key, observed=True)
        agg = by.agg(n=(val, "size"), m=("_adj", "mean"), raw=(val, "mean"), sd=("_adj", "std"))
        # each player's standard error, across matches (see _Cmp) and never below the ball-level one
        dev = (df["_adj"] - by["_adj"].transform("mean")).groupby([df[key], df["mcode"]], observed=True).sum()
        g = dev.groupby(level=0, observed=True).size()
        m_se = np.sqrt(g / (g - 1).clip(lower=1) * (dev ** 2).groupby(level=0, observed=True).sum()) / agg.n
        agg["se"] = np.maximum(agg.sd / np.sqrt(agg.n), m_se.reindex(agg.index))
        agg = agg[agg.n >= min_n].sort_values("m", ascending=not higher_better)
        rank = int(list(agg.index).index(pid)) + 1 if pid in agg.index else None
        return agg, rank

    @staticmethod
    def _lead_z(m: pd.Series, se: pd.Series, pid: str, higher_better: bool) -> float | None:
        """How clearly `pid` is separated from the rest of a ranking table.

        The gap to each rival is divided by its standard error; the smallest is returned, signed so
        positive means `pid` is ahead of everybody. Above +1.96 the player is clear of every rival;
        when negative, its size says how convincingly the strongest rival beats them.
        """
        if pid not in m.index or len(m) < 2:
            return None
        gap = (m[pid] - m.drop(pid)) * (1 if higher_better else -1)
        z = (gap / np.sqrt(se[pid] ** 2 + se.drop(pid) ** 2)).to_numpy(float)
        z = z[np.isfinite(z)]
        return float(z.min()) if len(z) else None

    @staticmethod
    def _beaten_bar(total: int) -> float:
        """z a rival must lead by before the subject counts as clearly beaten.

        Somebody in a table of 70 is ahead of anyone by luck alone, so the usual 1.96 would call almost
        every player "clearly beaten". The bar is raised for the number of rivals looked at (Bonferroni).
        """
        return float(normal.isf(0.05 / max(total - 1, 1)))

    def _rank_verdict(self, rank, total, n, min_n, z_gap=None, negated=False):
        """Verdict for "X is the best", or with `negated` for "X is not the best".

        `rank` counts from the end of the table the claim names and `z_gap` (_lead_z) is the lead towards
        that end, so "X is the worst" is the same question asked from the bottom.
        """
        if n < min_n or rank is None:
            return "SMALL SAMPLE", "Low"
        clear_first = rank == 1 and z_gap is not None and z_gap >= 1.96
        beaten = rank > 1 and z_gap is not None and -z_gap >= self._beaten_bar(total)
        sure_first = "High" if clear_first and z_gap >= 2.58 and total >= 20 else "Medium"
        sure_beaten = "High" if rank > max(15, 0.25 * total) else "Medium"
        if negated:
            # "not the best" is shown only when a rival is clearly ahead, and refuted only by a clear #1
            if clear_first:
                return "BUSTED", sure_first
            return ("CONFIRMED", sure_beaten) if beaten else ("UNPROVEN", "Low")
        if rank == 1:
            # tops the table; without a clear lead that could be luck
            return ("CONFIRMED", sure_first) if clear_first else ("PARTIALLY TRUE", "Medium")
        # "the best" is literally false at #2, but top five or top tenth of a big field is elite company
        if rank <= max(5, math.ceil(0.10 * total)):
            return "PARTIALLY TRUE", "Medium"
        if beaten:
            return "BUSTED", sure_beaten
        return "UNPROVEN", "Low"                    # down the table, yet no rival is clearly ahead

    def _rank_note(self, rank, total, z_gap, worst=False) -> str:
        """One sentence on how settled a rank is, for the explanation of a "the best" / "the worst" claim."""
        if rank is None or z_gap is None:
            return ""
        end, past = ("worst", "further down") if worst else ("best", "ahead")
        count = f" Counting from the bottom of the table that is #{rank}." if worst else ""
        if rank == 1:
            return count + (f" The gap to the next {end} is too large to be luck." if z_gap >= 1.96 else
                            f" The gap to the next {end} is small enough to be luck, so 'the {end}' is not settled.")
        if -z_gap >= self._beaten_bar(total):
            return count + f" At least one rival is {past} by more than luck can explain."
        return count + (f" No rival is {past} by more than luck could explain, so the order at the "
                        f"{'bottom' if worst else 'top'} is not settled.")

    def _superlative(self, p: dict, want: int, rank, m: pd.Series, se: pd.Series, pid: str, higher_better: bool,
                     n: int, min_n: int, plain: tuple[str, str] | None = None) -> tuple[str, str, str]:
        """Verdict, confidence and closing note for a claim that names one end of a ranking table.

        "The best" and "not the best" are about the top; "the most expensive" and "not the worst" are
        about the bottom. `rank` arrives counted from the top and is turned round for the bottom, and
        the lead over rivals is measured towards whichever end the claim names.

        `plain` is the verdict on the same sentence without its superlative ("is the worst" -> "is
        worse than average"). It settles what the table leaves open: singling out one rival who is
        clearly past the player takes dozens of comparisons, the average takes one. A player the data
        says is not even worse than average cannot be the worst, so "the worst" is never let off
        more lightly than "bad" would be; and one clearly worse than average is not the best.
        """
        negated = p["negated_superlative"]
        top = (want > 0) != negated
        end = "best" if top else "worst"
        if rank is not None and not top:
            rank = len(m) - rank + 1
        z_gap = self._lead_z(m, se, pid, higher_better == top)
        verdict, conf = self._rank_verdict(rank, len(m), n, min_n, z_gap, negated)
        note = self._rank_note(rank, len(m), z_gap, worst=not top)
        if verdict == "UNPROVEN" and plain and plain[0] == ("CONFIRMED" if negated else "BUSTED"):
            verdict, conf = plain
            note += (f" Being clearly {'worse' if top else 'better'} than the average player is enough to rule out "
                     f"'the {end}'." if negated else
                     f" Against the average player even the weaker claim ({'better' if top else 'worse'} than "
                     f"average) is ruled out, so 'the {end}' is too.")
        return verdict, conf, note

    def _player_in_phase(self, p: dict) -> dict:
        pid = p["players"][0]
        ph = p["phase"]
        scope = self._scope(self.bat, p)
        mine = scope[scope.batter_id == pid]
        others = scope[scope.batter_id != pid]
        strata = ["order_bracket", "season"]
        c = _Cmp(mine, others, "rpb", strata)
        secs, c_out = self._bat_secondaries(mine, others, strata, scoring=c)
        want = self._want(p)
        min_q = 150 if ph == "Death" else 250
        agg, rank = self._rank(scope, "batter_id", "rpb", min_q, True, pid)
        rank_note = ""
        verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, want, sec=[(-c_out.rel, c_out.p, want)], units=c.units)
        if p["superlative"] and want:
            verdict, conf, rank_note = self._superlative(p, want, rank, agg.m, agg.se, pid, True, c.n, MIN_BALLS,
                                                         (verdict, conf))
        name = self._short(pid)
        rank_txt = (f"ranks #{rank} of {len(agg)} batters with {min_q}+ balls by era-adjusted strike rate" if rank
                    else "is not ranked (too few balls)")
        lg_all = 100 * scope.rpb.mean()
        line = f"{name} strikes at {100 * c.a:.1f} in the {ph.lower()} overs vs {100 * c.b:.1f} for matched IPL peers"
        if verdict == "PARTIALLY TRUE" and c_out.a > 0 and c_out.b > 0 and c_out.rel * want > 0:
            line += f", but is out every {1 / c_out.a:.0f} balls vs {1 / c_out.b:.0f}" if want > 0 else (
                f", but lasts {1 / c_out.a:.0f} balls per dismissal vs {1 / c_out.b:.0f}")
        line += "."
        headline = f"{self._vword(verdict)}: {line}"
        expl = (f"In {c.n} {ph.lower()}-over balls {name} scores at {100 * c.a:.1f}, against {100 * c.b:.1f} for all "
                f"other batters in the same phase, batting positions and seasons (z = {c.z:.2f}, {self._fmt_p(c.p)}). By strike rate he "
                f"{rank_txt}." + rank_note)
        verdict_reason = None
        if (verdict == "BUSTED" and not p["superlative"] and want and c.p >= 0.05
                and self._rules_out(c.rel * want, c.p, EFFECT_FLOOR, c.units)):
            direction = "slowdown" if want < 0 else "increase in scoring rate"
            verdict_reason = (
                f"The data rules out a {EFFECT_FLOOR:.0%} or larger {direction} "
                "relative to the league strike rate at the 95% confidence level."
            )
            expl += f" {verdict_reason}"
        top = agg.head(8).copy()
        if pid not in top.index and pid in agg.index:
            top.loc[pid] = agg.loc[pid]
        chart = [{"label": self._short(i), "value": _r(100 * r.m), "baseline": _r(lg_all), "sample": int(r.n),
                  "highlight": i == pid} for i, r in top.iterrows()]
        context = self._context("Batting position against pace and spin", "Peers in the same phase, batting position and season.",
                                ((f"{ORDER_LABELS[order]} · {style}", a,
                                  others[(others.order_bracket == order) & (others.bowling_category == style)])
                                 for (order, style), a in mine[mine.bowling_category.isin(["Pace", "Spin"])].groupby(
                                     ["order_bracket", "bowling_category"], observed=True)), ["season"], out="out")
        primary = _metric("Strike Rate", 100 * c.a, 100 * c.b)
        other_phases = self._scope(self.bat[self.bat.batter_id == pid], p, phase=False)
        other_phases = other_phases[other_phases.phase != ph]
        own = _Cmp(mine, other_phases, "rpb", strata)
        result = self._result(
            {"player": self._name(pid), "player_id": pid, "phase": ph, "bowling_type": None, "ground": p["ground"],
             "role": "batting"},
            p["hypothesis"], verdict, conf, headline, expl, primary,
            secs + [{"label": "Rank", "actual": rank, "baseline": len(agg), "delta": None, "unit": ""}],
            self._comparison_stats(c, 100), chart, "Era-adjusted Strike Rate", verdict_line=line,
            comparator_label="Matched IPL peers", context_breakdown=context, comparison_lenses=[
                self._lens("Matched IPL peers", primary, secs[-1], c, "Same phase, batting position and season.", True,
                           hazard=c_out if verdict == "PARTIALLY TRUE" and not p["superlative"] else None),
                self._lens("His record in other phases", _metric("Strike Rate", 100 * own.a, 100 * own.b),
                           None, own, "Only balls with a comparable batting position in another phase.", False),
            ])
        if verdict_reason:
            result["verdict_reason"] = verdict_reason
        return result

    def _bowler_in_phase(self, p: dict) -> dict:
        p = self._as_bowler(p)
        pid = p["players"][0]
        ph = p["phase"]
        phase_label = f" in the {ph.lower()} overs" if ph else ""
        when = f" when {self._BOWLING_INNINGS[p['innings']]}" if p["innings"] else ""
        scope = self._scope(self.bowl, p)
        mine = scope[scope.bowler_id == pid]
        others = scope[scope.bowler_id != pid]
        strata = ["over_num", "order_bracket", "season"]
        c = _Cmp(mine, others, "brun", strata)
        if c.n < max(MIN_BALLS, 0.8 * c.total_n):
            broader = _Cmp(mine, others, "brun", ["order_bracket", "season"])
            if broader.n > c.n:
                strata, c = ["order_bracket", "season"], broader
        w = _Cmp(mine, others, "bwk", strata)
        dot = _Cmp(mine, others, "isdot", strata)
        want = self._want(p)
        econ_a, econ_b = 6 * c.a, 6 * c.b
        min_q = 300
        rank_strata = ["season", "over_num"] if ph == "Death" else ["season"]
        rank_label = "Season- and over-adjusted Economy" if ph == "Death" else "Era-adjusted Economy"
        agg, rank = self._rank(scope, "bowler_id", "brun", min_q, False, pid, rank_strata)
        rank_note = ""
        verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, -want, sec=[(w.rel, w.p, want)], units=c.units)
        if p["superlative"] and want:
            verdict, conf, rank_note = self._superlative(p, want, rank, agg.m, agg.se, pid, False, c.n, MIN_BALLS,
                                                         (verdict, conf))
        name = self._short(pid)
        rank_txt = (f"ranks #{rank} of {len(agg)} bowlers with {min_q}+ {ph.lower() + ' ' if ph else ''}balls by {rank_label.lower()}"
                    if rank else "is not ranked (too few balls)")
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} concedes "
                    f"{econ_a:.2f} an over{phase_label}{when} vs a league {econ_b:.2f}, and {rank_txt}.")
        matched = "the exact over, opposing batting position and season" if "over_num" in strata else "opposing batting position and season"
        expl = (f"{name} concedes {econ_a:.2f} runs an over across {c.n} comparable balls{when}. "
                f"Other bowlers concede {econ_b:.2f} matched by {matched}. He {rank_txt}.")
        expl += rank_note
        top = agg.head(8).copy()
        if pid not in top.index and pid in agg.index:
            top.loc[pid] = agg.loc[pid]
        lg_all = 6 * scope.brun.mean()
        chart = [{"label": self._short(i), "value": _r(6 * r.m, 2), "baseline": _r(lg_all, 2),
                  "sample": int(r.n), "highlight": i == pid} for i, r in top.iterrows()]
        contexts = [(f"Against {ORDER_LABELS[order]}", a, others[others.order_bracket == order])
                    for order, a in mine.groupby("order_bracket", observed=True)]
        if ph == "Death":
            contexts += [(f"Over {over + 1}", a, others[others.over_num == over])
                         for over, a in mine.groupby("over_num", observed=True)]
        context = self._context("Where the bowling edge comes from", f"Peers matched by {matched}.",
                                contexts, strata, "brun", "bwk")
        primary = _metric("Economy", econ_a, econ_b, nd=2)
        other_phases = self._scope(self.bowl[self.bowl.bowler_id == pid], p, phase=False)
        own = _Cmp(mine, other_phases[other_phases.phase != ph], "brun", ["order_bracket", "season"])
        return self._result(
            {"player": self._name(pid), "player_id": pid, "phase": ph, "bowling_type": None, "ground": p["ground"],
             "innings": p["innings"], "role": "bowling"},
            p["hypothesis"], verdict, conf, headline, expl, primary,
            [_metric("Balls per Wicket", 1 / w.a if w.a > 0 else None, 1 / w.b if w.b > 0 else None),
             _metric("Dot Ball %", 100 * dot.a, 100 * dot.b, "%"),
             {"label": "Rank", "actual": rank, "baseline": len(agg), "delta": None, "unit": ""}],
            self._comparison_stats(c, 6), chart, rank_label,
            comparator_label="Matched IPL peers", context_breakdown=context, comparison_lenses=[
                self._lens("Matched IPL peers", primary, self._bpd(w, True), c,
                           f"Peers matched by {matched}.", True),
            ] + ([self._lens("Own record in other phases", _metric("Economy", 6 * own.a, 6 * own.b, nd=2),
                             None, own, "Economy can change with the stage of the innings.", False)] if ph else []))

    def _innings_split(self, p: dict) -> dict:
        pid = p["players"][0]
        # "Better when defending" and "better when bowling first" say which innings, not which skill: both are
        # as true of a batter. So those words alone do not make an all-rounder a bowler here; it takes a
        # bowling word of its own ("economy", "his bowling") or a record that is mostly bowling.
        own_words = re.sub(r"\b(defend\w*|(bowl|field)\w* (first|second))\b", " ", p["text"])
        if self._is_bowler(pid, {**p, "text": own_words, "bowler_words": bool(BOWLER_WORDS.search(own_words))}):
            return self._bowler_innings_split(self._as_bowler(p))
        want_inn = p["innings"]
        scope = self._scope(self.bat, p, innings=False)
        mine = scope[scope.batter_id == pid]
        peers = scope[(scope.batter_id != pid) & (scope.innings == want_inn)]
        per = mine.groupby(["match_id", "innings"], observed=True).agg(runs=("rpb", "sum"), balls=("rpb", "size"),
                                                         out=("out", "sum")).reset_index()
        a = per[per.innings == want_inn]
        b = per[per.innings != want_inn]
        c = _Cmp(a, b, "runs", None)
        sr_a = 100 * a.runs.sum() / max(a.balls.sum(), 1)
        sr_b = 100 * b.runs.sum() / max(b.balls.sum(), 1)
        avg_a = a.runs.sum() / a.out.sum() if a.out.sum() else None
        avg_b = b.runs.sum() / b.out.sum() if b.out.sum() else None
        avg_rel = avg_a / avg_b - 1 if avg_a and avg_b else None
        mt = self.matches.set_index("match_id")
        team = mine.groupby("match_id", observed=True)["batting_team"].first()
        won = (mt.loc[team.index, "winner"] == team).groupby(
            mine.groupby("match_id")["innings"].first()).mean() if len(team) else pd.Series(dtype=float)
        want = self._want(p)
        verdict, conf = self._decide(c.n, MIN_INNINGS, c.rel, c.p, want, units=c.units)
        # A chase that is won stops the innings, so runs per innings sells short a batter who is still in
        # when the target is reached. The batting average (runs per dismissal) does not have that problem,
        # so a verdict either way needs the two not to disagree. An average that differs the other way by
        # less than the smallest gap worth calling (EFFECT_FLOOR) is no disagreement: it says "about level".
        split_view = (verdict in ("CONFIRMED", "PARTIALLY TRUE", "BUSTED") and want != 0 and avg_rel is not None
                      and avg_rel * c.rel < 0 and abs(avg_rel) >= EFFECT_FLOOR)
        if split_view:
            verdict, conf = "UNPROVEN", "Low"
        name = self._short(pid)
        lab = {1: "batting first", 2: "chasing"}[want_inn]
        other = {1: "chasing", 2: "batting first"}[want_inn]
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} scores "
                    f"{c.a:.1f} runs an innings {lab} vs {c.b:.1f} {other} ({c.n} vs {len(b)} innings).")
        expl = (f"{name} scores {c.a:.1f} runs per innings {lab} (strike rate {sr_a:.1f}"
                + (f", average {avg_a:.1f}" if avg_a else "") + f") against {c.b:.1f} {other} (strike rate {sr_b:.1f}"
                + (f", average {avg_b:.1f}" if avg_b else "") + f"); z = {c.z:.2f}, {self._fmt_p(c.p)}. "
                f"His team won {100 * won.get(want_inn, float('nan')):.0f}% of matches when he batted {lab}. "
                + ("Runs per innings and batting average (runs per dismissal) point opposite ways here. A chase "
                   "that is won ends the innings early, which holds down runs per innings but not the average, "
                   "so the split cannot be called either way." if split_view else
                   "A chase that is won ends the innings early, so runs per innings is read beside the batting "
                   "average, which counts runs per dismissal instead."))
        chart = [
            {"label": "Batting first", "value": _r(per[per.innings == 1].runs.mean()), "baseline": _r(per.runs.mean()),
             "sample": int((per.innings == 1).sum()), "highlight": want_inn == 1},
            {"label": "Chasing", "value": _r(per[per.innings == 2].runs.mean()), "baseline": _r(per.runs.mean()),
             "sample": int((per.innings == 2).sum()), "highlight": want_inn == 2},
        ]
        balls = mine[mine.innings == want_inn]
        peer = _Cmp(balls, peers, "rpb", BAT_PEER_STRATA)
        context = self._context("Scoring by phase", f"Peers {lab}, matched by phase, batting position and season.",
                                ((ph, g, peers[peers.phase == ph]) for ph, g in balls.groupby("phase", observed=True)),
                                ["order_bracket", "season"], out="out")
        comparator = f"Own record {other}"
        primary = _metric("Runs per Innings", c.a, c.b)
        return self._result(
            {"player": self._name(pid), "player_id": pid, "innings": want_inn, "bowling_type": None,
             "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl, primary,
            [_metric("Strike Rate", sr_a, sr_b), _metric("Average", avg_a, avg_b),
             _metric("Team Win %", 100 * won.get(want_inn, float("nan")),
                     100 * won.get(3 - want_inn, float("nan")), "%")],
            self._comparison_stats(c, unit="innings"), chart, "Runs per Innings",
            comparator_label=comparator, context_breakdown=context,
            comparison_lenses=[
                self._lens(comparator, primary, _metric("Batting average", avg_a, avg_b), c,
                           "The verdict compares this batter’s runs per innings in the two innings.", True, "innings"),
                self._lens("Matched IPL peers", _metric("Strike Rate", 100 * peer.a, 100 * peer.b),
                           self._bpd(_Cmp(balls, peers, "out", BAT_PEER_STRATA)), peer,
                           f"Other batters {lab} in the same phase, batting position and season.", False),
            ])

    def _bowler_innings_split(self, p: dict) -> dict:
        """A bowler's economy in one innings of the match against his own in the other.

        The two halves are matched on season and phase, because a bowler used at the death when defending
        and in the powerplay when bowling first would otherwise be compared across different jobs. The
        league's own split is shown beside it: if everyone is cheaper in the second innings, his being
        cheaper there says little about him.
        """
        pid, inn = p["players"][0], p["innings"]
        scope = self._scope(self.bowl, p, innings=False)
        mine = scope[scope.bowler_id == pid]
        a, b = mine[mine.innings == inn], mine[mine.innings != inn]
        c = _Cmp(a, b, "brun", ["season", "phase"])
        w = _Cmp(a, b, "bwk", ["season", "phase"])
        want = self._want(p)
        verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, -want, sec=[(w.rel, w.p, want)], units=c.units)
        name = self._short(pid)
        lab, other = self._BOWLING_INNINGS[inn], self._BOWLING_INNINGS[3 - inn]
        rest = scope[scope.bowler_id != pid]
        lg_a, lg_b = 6 * rest[rest.innings == inn].brun.mean(), 6 * rest[rest.innings != inn].brun.mean()
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} concedes "
                    f"{6 * c.a:.2f} an over {lab} vs a like-for-like {6 * c.b:.2f} {other} "
                    f"({c.n} vs {len(b)} balls).")
        expl = (f"Over {c.n} balls {lab}, {name} concedes {6 * c.a:.2f} runs an over"
                + (f" and takes a wicket every {1 / w.a:.0f} balls" if w.a > 0 else "")
                + f". His balls {other} cost {6 * b.brun.mean():.2f} an over as bowled, and {6 * c.b:.2f} once they "
                f"are weighted to the same seasons and phases of the innings "
                f"(z = {c.z:.2f}, {self._fmt_p(c.p)}). All other bowlers together concede {lg_a:.2f} {lab} and "
                f"{lg_b:.2f} {other}.")
        own = 6 * mine.brun.mean()
        chart = [{"label": self._BOWLING_INNINGS[i].capitalize(), "value": _r(6 * mine[mine.innings == i].brun.mean(), 2),
                  "baseline": _r(own, 2), "sample": int((mine.innings == i).sum()), "highlight": i == inn}
                 for i in (1, 2)]
        peers = rest[rest.innings == inn]
        peer = _Cmp(a, peers, "brun", BAT_PEER_STRATA)
        context = self._context("Economy by phase", f"Peers {lab}, matched by phase, opposing batting position and season.",
                                ((ph, g, peers[peers.phase == ph]) for ph, g in a.groupby("phase", observed=True)),
                                ["order_bracket", "season"], "brun", "bwk")
        comparator = f"Own record {other}"
        primary = _metric("Economy", 6 * c.a, 6 * c.b, nd=2)
        return self._result(
            {"player": self._name(pid), "player_id": pid, "innings": inn, "bowling_type": None, "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl, primary,
            [_metric("Balls per Wicket", 1 / w.a if w.a > 0 else None, 1 / w.b if w.b > 0 else None),
             _metric("League Economy", lg_a, lg_b, nd=2)],
            self._comparison_stats(c, 6), chart, "Economy (runs per over)",
            comparator_label=comparator, context_breakdown=context,
            comparison_lenses=[
                self._lens(comparator, primary, self._bpd(w, True), c,
                           "The verdict compares this bowler’s economy in the two innings.", True),
                self._lens("Matched IPL peers", _metric("Economy", 6 * peer.a, 6 * peer.b, nd=2),
                           self._bpd(_Cmp(a, peers, "bwk", BAT_PEER_STRATA), True), peer,
                           f"Other bowlers {lab} in the same phase, opposing batting position and season.", False),
            ])

    def _archive_player_comparison(self, p: dict, min_balls: int | None) -> dict:
        from .leaderboard_qa import METRICS

        ids = p["players"][:2]
        names = [self._short(pid) for pid in ids]
        key = p["comparison_metric"]
        metric = METRICS[key]
        label = {"bowling_avg": "Bowling Average", "bowling_sr": "Bowling SR", "strike_rate": "Strike Rate"}.get(key, metric.label)
        bowling = key in _H2H_BOWLING
        cte, params = self._player_metric_observations(p, key)
        stage = self._stat_stage(p)
        entities = {"player": names[0], "player_id": ids[0], "opponent": names[1], "opponent_player_id": ids[1],
                    "role": "bowling" if bowling else "batting", "ground": p["ground"],
                    "bowling_type": next(iter(p["bowling"]), None), "stage": stage, "playoffs": bool(stage),
                    "delivery_innings": self._as_bowler(p)["innings"] if bowling else p["innings"]}
        want = p["comparison_want"]
        if metric.count:
            with connect(self.db_path) as con:
                rows = con.execute(f"""
                    {cte}
                    SELECT id, sum({metric.sql}) AS total, count(DISTINCT match_id) AS matches
                    FROM observations WHERE id IN (SELECT unnest(?)) GROUP BY id
                """, [*params, ids]).fetchall()
            totals = {pid: (int(total), matches) for pid, total, matches in rows}
            (a, a_matches), (b, b_matches) = [totals.get(pid, (0, 0)) for pid in ids]
            verdict = "SMALL SAMPLE" if not rows else "ANSWER" if not want else (
                "CONFIRMED" if (a - b) * want > 0 else "BUSTED"
            )
            line = f"{names[0]} vs {names[1]}: {a:,} vs {b:,} {label.lower()}."
            explanation = (f"These are recorded IPL totals in the selected scope, across "
                           f"{a_matches:,} matches for {names[0]} and {b_matches:,} for {names[1]}.")
            chart = [{"label": name, "value": total, "baseline": None, "sample": matches, "highlight": i == 0}
                     for i, (name, (total, matches)) in enumerate(zip(names, ((a, a_matches), (b, b_matches))))]
            stats = self._stat_block(min(a_matches, b_matches), "matches", None, None, None, None)
            return self._result(entities, p["hypothesis"], verdict, "High" if rows else "Low", line, explanation,
                                _metric(label, a, b, unit=f" {metric.unit}", nd=0), [], stats, chart, label,
                                verdict_line=line, comparator_label=names[1])

        numerator, denominator, factor = {
            "bowling_avg": ("runs", "outs", 1), "bowling_sr": ("balls", "outs", 1),
            "strike_rate": ("runs", "balls", 100), "economy": ("runs", "balls", 6),
        }[key]
        with connect(self.db_path) as con:
            rows = con.execute(f"""
                {cte}
                SELECT id, match_id, sum(runs) AS runs, sum(balls) AS balls, sum(outs) AS outs
                FROM observations WHERE id IN (SELECT unnest(?)) GROUP BY id, match_id
            """, [*params, ids]).df()
        rows["mcode"] = pd.factorize(rows.match_id)[0]
        groups = [rows[rows.id.eq(pid)] for pid in ids]
        balls = [int(group.balls.sum()) for group in groups]
        exposures = [int(group[denominator].sum()) for group in groups]
        rates = [float(factor * group[numerator].sum() / count) if count else None
                 for group, count in zip(groups, exposures)]
        size = min(balls)
        delta = se = z = pv = None
        matches = 0
        verdict, confidence = "SMALL SAMPLE", "Low"
        if size >= (min_balls or MIN_H2H_BALLS) and min(exposures) and min(map(len, groups)) >= 2:
            delta = rates[0] - rates[1]
            se, matches = _match_se([
                (group.mcode.to_numpy(), sign * (factor * group[numerator] - rate * group[denominator]).to_numpy() / count)
                for group, rate, count, sign in zip(groups, rates, exposures, (1, -1))
            ])
            z = delta / se if se > 1e-12 else 0.0
            pv = _t_to_p(z, matches)
            # Judge the recorded IPL rates. The match-clustered check describes how stable the gap is.
            if not want:
                verdict, confidence = "ANSWER", "High"
            elif abs(delta) < EFFECT_FLOOR * max(*rates, 0.01):
                verdict = "UNPROVEN"
            else:
                verdict = "CONFIRMED" if delta * want > 0 else "BUSTED"
                confidence = "High" if pv < 0.01 else "Medium" if pv < 0.05 else "Low"
        values = [f"{rate:.2f}" if rate is not None else "unavailable" for rate in rates]
        unit = f" {metric.unit}" if metric.unit else ""
        reading = f"{label if key == 'bowling_sr' else label.lower()} ({metric.unit})" if denominator == "outs" else (
            metric.unit or label.lower()
        )
        line = f"{names[0]} vs {names[1]}: {values[0]} vs {values[1]} {reading}."
        definition = {
            "bowling_avg": "Bowling average divides runs charged to the bowler by bowler-credited wickets.",
            "bowling_sr": "Bowling SR divides legal balls by bowler-credited wickets.",
            "economy": "Economy is runs charged to the bowler per six legal balls.",
            "strike_rate": "Strike rate is runs scored per 100 balls faced.",
        }[key]
        explanation = (f"{definition} The two IPL records cover {balls[0]:,} and {balls[1]:,} balls. "
                       "The verdict compares the recorded rates, with gaps below 5% treated as inconclusive. "
                       "Confidence reflects uncertainty across matches.")
        chart = [{"label": name, "value": _r(rate, 2), "baseline": None, "sample": n, "highlight": i == 0}
                 for i, (name, rate, n) in enumerate(zip(names, rates, balls))]
        stats = self._stat_block(size, "balls", z, pv, delta, se)
        stats.update(comparison_matches=matches, interval_target="gap")
        return self._result(entities, p["hypothesis"], verdict, confidence, line, explanation,
                            _metric(label, *rates, unit=unit, nd=2), [], stats, chart, label,
                            verdict_line=line, comparator_label=names[1])

    def _player_comparison(self, p: dict, min_balls: int | None = None) -> dict:
        metric = p["comparison_metric"]
        if metric not in {"adjusted_economy", "adjusted_strike_rate", "clutch"}:
            return self._archive_player_comparison(p, min_balls)
        ids = p["players"][:2]
        names = [self._short(pid) for pid in ids]
        wpa = metric == "clutch"
        bowler = metric == "adjusted_economy" or (wpa and all(self._is_bowler(pid, p) for pid in ids))
        role = "bowling" if bowler else "batting"
        style = next(iter(p["bowling"]), None)
        stage = ("Final" if FINAL_WORD.search(p["text"]) and not OTHER_PLAYOFF_WORDS.search(p["text"])
                 else "Playoffs" if PLAYOFF_WORDS.search(p["text"]) else None)
        scope = self._as_bowler(p) if bowler else p
        if wpa:
            mp = self._impact_model().t["impact_match_performances"]
            frame = self._season_filter(mp[mp.role == role], p)
            if p["ground"]:
                frame = frame[frame.venue_canonical == p["ground"]]
            if scope["innings"]:
                column = "innings1_team" if (scope["innings"] == 1) != bowler else "innings2_team"
                frame = frame[frame.team.eq(frame.match_id.map(self.matches.set_index("match_id")[column]))]
            frame = frame.assign(
                mcode=pd.factorize(frame.match_id)[0],
                stage=frame.match_id.map(self.stages.set_index("match_id")["stage"]).fillna("League"),
            )
            key, value, label, unit, scale = "player_id", "clutch_wpa", "Clutch WPA / match", " pp", 100
            strata = ["season"]
        else:
            frame = self._scope(self.bowl if bowler else self.bat, scope)
            if style:
                frame = frame[self._bowl_mask(frame, style)]
            if p["hand"]:
                frame = frame[frame.batter_hand == p["hand"]]
            if bowler:
                key, value, label, unit, scale = "bowler_id", "brun", "Economy", " rpo", 6
            else:
                key, value, label, unit, scale = "batter_id", "rpb", "Strike Rate", "", 100
            strata = ["season", "phase"]
        if stage:
            frame = frame[frame.stage.eq("Final") if stage == "Final" else frame.stage.ne("League")]

        groups = [frame[frame[key].eq(pid)] for pid in ids]
        peers = frame[~frame[key].isin(ids)]
        readings = [_Cmp(group, peers, value, strata, keep_influence=True) for group in groups]
        first, second = readings
        parts = first.influence + [(codes, -pull) for codes, pull in second.influence]
        se, matches = _match_se(parts)
        par = np.mean([first.b, second.b])
        adjusted = [par + reading.a - reading.b for reading in readings]
        delta = (first.a - first.b) - (second.a - second.b)
        z = delta / se if np.isfinite(delta) and np.isfinite(se) and se > 1e-12 else 0.0
        pv = _t_to_p(z, matches) if z else 1.0
        want = p["comparison_want"]
        n = min(first.n, second.n)
        sample_unit = "matches" if wpa else "balls"
        minimum = 12 if wpa else (min_balls or MIN_H2H_BALLS)
        relative = delta / max(abs(par), 0.01) if np.isfinite(delta) else 0.0
        verdict, confidence = self._decide(n, minimum, relative, pv, want, units=matches)
        if want == 0 and n >= minimum:
            verdict, confidence = ("ANSWER", "High")
        if min(reading.units for reading in readings) < 2:
            verdict, confidence = "SMALL SAMPLE", "Low"

        secondary = []
        player_secondary = [None, None]
        if not wpa:
            hazard = "bwk" if bowler else "bout" if style else "out"
            counts = [_Cmp(group, peers, hazard, strata) for group in groups]
            secondary_label = "Balls per wicket" if bowler else "Balls per dismissal"
            bpd = lambda rate: 1 / rate if rate > 0 else None
            secondary.append(_metric(secondary_label, *(bpd(count.a) for count in counts)))
            player_secondary = [_metric(secondary_label, bpd(count.a), bpd(count.b)) for count in counts]
            if not bowler:
                secondary.append(_metric("Average", *(reading.a / count.a if count.a > 0 else None
                                                       for reading, count in zip(readings, counts))))
        primary = _metric(f"Adjusted {label}", *(scale * rate for rate in adjusted), unit=unit, nd=2)
        charts = [{"label": name, "value": _r(scale * rate, 2), "baseline": _r(scale * par, 2),
                   "sample": reading.n, "highlight": index == 0}
                  for index, (name, rate, reading) in enumerate(zip(names, adjusted, readings))]
        charts.append({"label": "Matched peer par", "value": _r(scale * par, 2),
                       "sample": len(peers), "highlight": False})
        lenses = [self._lens(name, _metric(label, scale * reading.a, scale * reading.b, unit, 2),
                             extra, reading, "Observed rate vs matched IPL peers.", False, sample_unit)
                  for name, reading, extra in zip(names, readings, player_secondary)]
        comparison = " vs ".join(names)
        headline = (f"{comparison}: {primary['actual']:.2f} vs {primary['baseline']:.2f} adjusted {label.lower()}."
                    if np.isfinite(delta) else f"{comparison}: too few comparable {sample_unit}.")
        matched = "season" if wpa else "season and phase"
        explanation = (f"Adjusted rates put both players on a common par using other IPL players matched by {matched}. "
                       f"The verdict tests the gap between {names[0]} and {names[1]} with uncertainty clustered by match. "
                       f"The comparison covers {first.n:,} and {second.n:,} {sample_unit}, respectively.")
        years = p["seasons"]
        period = None
        if years:
            lo, hi = years
            period = str(lo) if lo == hi else f"{lo}–{hi}" if lo and hi != 10_000 else f"since {lo}" if lo else f"through {hi}"
        split = [p["phase"], style, p["ground"], stage, period]
        if scope["innings"]:
            split.append(f"innings {scope['innings']}")
        if any(split):
            explanation += f" The selected split is {' · '.join(filter(None, split))}."
        stats = self._stat_block(n, sample_unit, z, pv, delta, se, scale)
        stats["comparison_matches"] = matches
        stats["interval_target"] = "gap"
        entities = {"player": self._name(ids[0]), "player_id": ids[0], "opponent": self._name(ids[1]),
                    "opponent_player_id": ids[1], "role": role, "ground": p["ground"], "bowling_type": style,
                    "stage": stage, "playoffs": bool(stage)}
        if scope["innings"]:
            entities["delivery_innings"] = scope["innings"]
        return self._result(entities, p["hypothesis"], verdict, confidence, headline, explanation, primary,
                            secondary, stats, charts, f"Adjusted {label}", comparator_label=names[1],
                            comparison_lenses=lenses)

    def _batter_vs_bowler(self, p: dict) -> dict:
        a_id, b_id = p["players"][:2]
        # honour any phase / ground / innings the claim names ("...at the death", "...at Wankhede")
        bb = self._scope(self.bat, p)
        if p["bowling"]:
            bb = bb[self._bowl_mask(bb, p["bowling"][0])]
        if PLAYOFF_WORDS.search(p["text"]):
            finals = FINAL_WORD.search(p["text"]) and not OTHER_PLAYOFF_WORDS.search(p["text"])
            bb = bb[bb.stage.eq("Final") if finals else bb.playoff]
        ab = bb[(bb.batter_id == a_id) & (bb.bowler_id == b_id)]
        ba = bb[(bb.batter_id == b_id) & (bb.bowler_id == a_id)]
        batter, bowler, h = (a_id, b_id, ab) if len(ab) >= len(ba) else (b_id, a_id, ba)
        subject_is_bowler = p["players"][0] == bowler
        want = self._want(p) * (-1 if subject_is_bowler else 1)
        btype = self.pl.loc[bowler, "bowling_type"]
        pool = bb[(bb.batter_id == batter) & (bb.bowling_type == btype) & (bb.bowler_id != bowler)]
        c = _Cmp(h, pool, "rpb", ["phase"])
        c_out = _Cmp(h, pool, "bout", ["phase"])      # the bowler's own wickets: a run-out is not his
        # "has his number", "bunny", "nemesis" are claims about getting him out, not about runs,
        # so dismissal rate leads and strike rate only backs it up (or tempers it)
        about_outs = bool(DISMISSAL_WORDS.search(p["text"]))
        if about_outs:
            verdict, conf = self._decide(c.n, MIN_H2H_BALLS, c_out.rel, c_out.p, -want, sec=[(c.rel, c.p, want)], units=c_out.units)
        else:
            verdict, conf = self._decide(c.n, MIN_H2H_BALLS, c.rel, c.p, want, sec=[(c_out.rel, c_out.p, -want)], units=c.units)
        bn, wn = self._short(batter), self._short(bowler)
        outs = int(h.bout.sum())
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {bn} strikes at "
                    f"{100 * c.a:.1f} against {wn} with {outs} dismissal{'s' if outs != 1 else ''} in {c.n} balls, vs {100 * c.b:.1f} against "
                    f"other {btype.lower()} bowlers.")
        expl = (f"Head to head, {wn} has bowled {c.n} balls to {bn}, conceding {int(h.rpb.sum())} runs and taking his "
                f"wicket {outs} times (one every {c.n / outs:.0f} balls). " if outs else
                f"Head to head, {wn} has bowled {c.n} balls to {bn} without dismissing him. ")
        expl += (f"Against other {btype.lower()} bowlers in the same phases {bn} strikes at {100 * c.b:.1f} and falls "
                 f"every {1 / c_out.b:.0f} balls (strike-rate z = {c.z:.2f}, {self._fmt_p(c.p)}; dismissal-rate "
                 f"z = {c_out.z:.2f})." if c_out.b > 0 else f"Baseline strike rate {100 * c.b:.1f}.")
        chart = []
        for s, g in h.groupby("season"):
            chart.append({"label": str(int(s)), "value": _r(100 * g.rpb.mean()), "baseline": _r(100 * c.b),
                          "sample": int(len(g)), "highlight": bool(g.bout.sum() > 0)})
        return self._result(
            {"player": self._name(batter), "player_id": batter, "bowler": self._name(bowler), "bowler_id": bowler,
             "bowling_type": btype, "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl, *self._h2h_metrics(about_outs, c, c_out, outs, h, pool),
            self._stat_block(c.n, "balls", *((c_out.z, c_out.p, c_out.a, c_out.se_a, 100) if about_outs else
                                             (c.z, c.p, c.a, c.se_a, 100))),
            chart, "Strike Rate by Season", comparator_label=f"Own record vs other {btype.lower()} bowlers")

    @staticmethod
    def _h2h_metrics(about_outs, c, c_out, outs, h, pool):
        sr = _metric("Strike Rate", 100 * c.a, 100 * c.b)
        dis = _metric("Dismissals", outs, c_out.b * c.n, nd=1)
        rest = [_metric("Balls per Dismissal", c.n / outs if outs else None, 1 / c_out.b if c_out.b > 0 else None),
                _metric("Dot Ball %", 100 * h.isdot.mean() if len(h) else None, 100 * pool.isdot.mean(), "%"),
                _metric("Boundary %", 100 * h.bnd.mean() if len(h) else None, 100 * pool.bnd.mean(), "%")]
        return (dis, [sr] + rest) if about_outs else (sr, [dis] + rest)

    def _ground_matches(self, p: dict) -> pd.DataFrame:
        m = self.matches
        m = m[m.winner.notna() & (m.result_type != "tie") & m.innings2_team.notna() & ~m.is_super_over.fillna(False)]
        m = self._season_filter(m, p)
        m = m.copy()
        m["chase_won"] = (m.winner == m.innings2_team).astype(float)
        m["toss_won"] = (m.winner == m.toss_winner).astype(float)
        m["era"] = pd.cut(m.season, [2007, 2012, 2017, 2022, 2030], labels=["2008-12", "2013-17", "2018-22", "2023-26"])
        return m

    def _ground_chasing(self, p: dict) -> dict:
        g = p["ground"]
        m = self._ground_matches(p)
        here, rest = m[m.venue_canonical == g], m[m.venue_canonical != g]
        w = here.groupby("season").size() / max(len(here), 1)
        # the baseline is other grounds' chase record in the same seasons, weighted by this ground's
        # matches per season. It is measured from a few dozen matches a season, so it carries an error
        # of its own, which the test counts (see _count_z)
        by_season = rest.groupby("season").chase_won.agg(["mean", "size"]).reindex(w.index)
        by_season["mean"] = by_season["mean"].fillna(rest.chase_won.mean())
        by_season["size"] = by_season["size"].fillna(len(rest)).clip(lower=1)
        base = float((w * by_season["mean"]).sum())
        base_var = float((w ** 2 * by_season["mean"] * (1 - by_season["mean"]) / by_season["size"]).sum())
        n, k = len(here), float(here.chase_won.sum())
        rate = k / n if n else float("nan")
        z = _count_z(k, n, base, base_var)
        pv = _z_to_p(z)
        t = p["text"]
        defend = bool(re.search(r"\b(defend\w*|batting first|bat first|tough to chase|hard to chase|difficult to "
                                r"chase|set(ting)? a target)\b", t))
        want = self._want(p)
        if defend:
            want = -want if not re.search(r"\b(tough|hard|difficult)\b", t) else -1
        verdict, conf = self._decide(n, MIN_MATCHES, (rate - base) / base, pv, want)
        gname = g.split(",")[0]
        ci_low, ci_high = _count_interval(k, n)
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: chasing sides win "
                    f"{100 * rate:.1f}% at {gname} vs a season-matched {100 * base:.1f}% league-wide ({n} matches).")
        rpo1 = here.innings1_runs.mean()
        expl = (f"Of {n} completed matches at {gname}, the chasing side won {int(k)} ({100 * rate:.1f}%), against "
                f"{100 * base:.1f}% at other grounds in the same seasons (z = {z:.2f}, {self._fmt_p(pv)}). "
                f"The average first-innings total here is {rpo1:.0f}.")
        chart = []
        for era, ge in here.groupby("era", observed=True):
            re_ = rest[rest.era == era]
            chart.append({"label": str(era), "value": _r(100 * ge.chase_won.mean()),
                          "baseline": _r(100 * re_.chase_won.mean()), "sample": int(len(ge)), "highlight": True})
        return self._result(
            {"player": None, "ground": g, "bowling_type": None},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Chase Win %", 100 * rate, 100 * base, "%"),
            [_metric("Avg 1st-innings total", rpo1, rest.innings1_runs.mean()),
             _metric("Toss winners choosing to field %",
                     100 * (here.toss_decision == "field").mean(), 100 * (rest.toss_decision == "field").mean(), "%"),
             _metric("Chase Win % vs 50/50", 100 * rate, 50.0, "%")],
            {"sample_size": n, "sample_unit": "matches", "p_value": _r(pv, 4), "z_score": _r(z, 2),
             "ci_low": _r(100 * ci_low), "ci_high": _r(100 * ci_high)}, chart, "Chase Win %",
            comparator_label="Other grounds in the same seasons")

    def _ground_scoring(self, p: dict) -> dict:
        """Is this a high- or low-scoring ground? The unit is the match, not the ball.

        Balls in one match share a pitch, a dew and two line-ups, so 30,000 balls at a ground are nowhere
        near 30,000 independent readings; a ball-level test would call almost any ground "significant".
        """
        g = p["ground"]
        d = self._scope(self.d, p, ground=False)
        per = d.groupby(["match_id", "season", "venue_canonical"], observed=True).agg(
            runs=("runs_total", "sum"), balls=("is_legal_ball", "sum")).reset_index()
        # a match rained off after a few overs says nothing about the pitch
        per = per[per.balls >= (24 if p["phase"] or p["innings"] else 60)]
        per = per.assign(rpo=6 * per.runs / per.balls)
        here, rest = per[per.venue_canonical == g], per[per.venue_canonical != g]
        c = _Cmp(here, rest, "rpo", ["season"])
        t = p["text"]
        want = self._want(p)
        if want and GROUND_LOW_SCORING.search(t):
            want = -1
        verdict, conf = self._decide(c.n, MIN_MATCHES, c.rel, c.p, want, units=c.units)
        gname = g.split(",")[0]
        scope = "".join([f" in the {p['phase'].lower()} overs" if p["phase"] else "",
                         {1: " batting first", 2: " chasing"}.get(p["innings"], "")])
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: teams score {c.a:.2f} an "
                    f"over{scope} at {gname} vs {c.b:.2f} at other grounds in the same seasons ({c.n} matches).")
        m = self._season_filter(self.matches, p)
        m = m[m.match_id.isin(per.match_id) & m.innings1_runs.notna()]
        m = m.assign(i1=m.innings1_runs.astype(float), big=(m.innings1_runs >= 200).astype(float))
        mh, mr = m[m.venue_canonical == g], m[m.venue_canonical != g]
        c_tot, c_big = _Cmp(mh, mr, "i1", ["season"]), _Cmp(mh, mr, "big", ["season"])
        bat = self._scope(self.bat, p, ground=False)
        bh, br = bat[bat.venue_canonical == g], bat[bat.venue_canonical != g]
        c_bnd, c_six = _Cmp(bh, br, "bnd", ["season"]), _Cmp(bh, br, "six", ["season"])
        expl = (f"Across {c.n} matches at {gname}, sides score {c.a:.2f} runs an over{scope}, against {c.b:.2f} at "
                f"other grounds in the same seasons: a gap of {100 * c.rel:+.1f}% (z = {c.z:.2f}, {self._fmt_p(c.p)}). "
                f"Seasons are matched because IPL scoring has climbed year on year, so a ground that hosted more "
                f"recent matches would otherwise look quicker than it is. The average first-innings total here is "
                f"{c_tot.a:.0f} against a season-matched {c_tot.b:.0f}.")
        per = per.assign(era=pd.cut(per.season, [2007, 2012, 2017, 2022, 2030],
                                    labels=["2008-12", "2013-17", "2018-22", "2023-26"]))
        chart = []
        for era, ge in per[per.venue_canonical == g].groupby("era", observed=True):
            re_ = per[(per.venue_canonical != g) & (per.era == era)]
            chart.append({"label": str(era), "value": _r(ge.rpo.mean(), 2), "baseline": _r(re_.rpo.mean(), 2),
                          "sample": int(len(ge)), "highlight": True})
        return self._result(
            {"player": None, "ground": g, "bowling_type": None},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Runs per Over", c.a, c.b, nd=2),
            [_metric("Avg 1st-innings total", c_tot.a, c_tot.b),
             _metric("200+ first innings %", 100 * c_big.a, 100 * c_big.b, "%"),
             _metric("Boundary %", 100 * c_bnd.a, 100 * c_bnd.b, "%"),
             _metric("Sixes per 100 balls", 100 * c_six.a, 100 * c_six.b)],
            self._comparison_stats(c, unit="matches"), chart, "Runs per Over",
            comparator_label="Other grounds in the same seasons")

    def _ground_toss(self, p: dict) -> dict:
        g = p["ground"]
        m = self._ground_matches(p)
        here, rest = m[m.venue_canonical == g], m[m.venue_canonical != g]
        n, k = len(here), float(here.toss_won.sum())
        rate = k / n if n else float("nan")
        z = _count_z(k, n, 0.5)
        pv = _z_to_p(z)
        want = self._want(p)
        verdict, conf = self._decide(n, MIN_MATCHES, (rate - 0.5) / 0.5, pv, want, floor=0.10)
        gname = g.split(",")[0]
        ci_low, ci_high = _count_interval(k, n)      # leaves out 50% exactly when the test gives p < 0.05
        field = here[here.toss_decision == "field"]
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: toss winners win "
                    f"{100 * rate:.1f}% of matches at {gname} ({int(k)} of {n}), vs a coin-flip 50%.")
        expl = (f"At {gname} the toss winner went on to win {int(k)} of {n} completed matches ({100 * rate:.1f}%; "
                f"z = {z:.2f}, {self._fmt_p(pv)} against 50%). Toss winners chose to field "
                f"{100 * len(field) / max(n, 1):.0f}% of the time and won {100 * field.toss_won.mean():.0f}% of those; "
                f"across all other grounds toss winners win {100 * rest.toss_won.mean():.1f}%.")
        chart = []
        for era, ge in here.groupby("era", observed=True):
            chart.append({"label": str(era), "value": _r(100 * ge.toss_won.mean()), "baseline": 50.0,
                          "sample": int(len(ge)), "highlight": True})
        return self._result(
            {"player": None, "ground": g, "bowling_type": None},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Toss Winner Win %", 100 * rate, 50.0, "%"),
            [_metric("Toss winner win % (all other grounds)", 100 * rest.toss_won.mean(), 50.0, "%"),
             _metric("Chose to field %", 100 * len(field) / max(n, 1), 100 * (rest.toss_decision == "field").mean(), "%"),
             _metric("Chase Win %", 100 * here.chase_won.mean(), 100 * rest.chase_won.mean(), "%")],
            {"sample_size": n, "sample_unit": "matches", "p_value": _r(pv, 4), "z_score": _r(z, 2),
             "ci_low": _r(100 * ci_low), "ci_high": _r(100 * ci_high)}, chart, "Toss Winner Win %",
            comparator_label="50% win rate")

    @staticmethod
    def _style_shift(groups: dict[str, pd.DataFrame], val: str) -> tuple[float, float, dict[str, float], int]:
        """(favoured - other styles) at a ground minus the same gap elsewhere, compared like for like.

        Spinners bowl mostly in the middle overs and quicks at the start and at the death, and how much
        each is used changes by ground and by season, so plain averages would read the timing of the
        overs as the pitch. The gap is taken inside each season and phase of the innings where both
        styles bowled both here and elsewhere, and those cells are averaged by how much the ground's own
        balls can say about each one: the harmonic mean of the two styles' ball counts here.

        `groups` maps "fh", "oh", "fr", "or" (favoured / other styles, here / the rest) to frames of
        legal balls. Returns the shift, its standard error with matches as the unit (see _Cmp), each
        group's like-for-like mean of `val`, and the favoured style's balls here in the cells used.

        One season and phase at one ground is about seven matches, so a cell's mean sits closer to its
        own balls than the truth does and the spread around it comes out too small: by m / (m - 1) for
        m matches. Each ball's pull is scaled up by the root of that, which needs two matches in the
        cell from every group. At the 15 busiest grounds the economy error was up to 16% narrower than
        1,000 resamples of whole matches gave; with the scaling it is within 7% of them.
        """
        keys = ["season", "phase"]
        sign = {"fh": 1, "oh": -1, "fr": -1, "or": 1}
        cell = pd.concat([x.groupby(keys, observed=True).agg(mean=(val, "mean"), size=(val, "size"),
                                                             var=(val, "var"), games=("mcode", "nunique"))
                          .add_prefix(k + "_") for k, x in groups.items()], axis=1)
        cell = cell.dropna(subset=[k + "_mean" for k in sign])
        cell = cell[(cell[[k + "_games" for k in sign]] >= 2).all(axis=1)]
        if cell.empty:
            return float("nan"), float("nan"), {k: float("nan") for k in sign}, 0
        w = 1 / (1 / cell.fh_size + 1 / cell.oh_size)
        w = w / w.sum()
        like = {k: float((w * cell[k + "_mean"]).sum()) for k in sign}
        parts, ball_var = [], 0.0
        for k, x in groups.items():
            idx = pd.MultiIndex.from_frame(x[keys])
            w_i = (w / cell[k + "_size"]).reindex(idx).to_numpy(float)       # NaN outside the cells used
            mean_i = cell[k + "_mean"].reindex(idx).to_numpy(float)
            ok = np.isfinite(w_i)
            m = cell[k + "_games"].reindex(idx).to_numpy(float)[ok]
            pull = sign[k] * w_i[ok] * (x[val].to_numpy(float)[ok] - mean_i[ok]) * np.sqrt(m / (m - 1))
            parts.append((x.mcode.to_numpy()[ok], pull))
            ball_var += float((w ** 2 * cell[k + "_var"].fillna(0.0) / cell[k + "_size"]).sum())
        m_se = _match_se(parts)[0]
        se = max(math.sqrt(ball_var), m_se) if np.isfinite(m_se) else float("nan")
        return (like["fh"] - like["oh"]) - (like["fr"] - like["or"]), se, like, int(cell.fh_size.sum())

    def _ground_pace_spin(self, p: dict) -> dict:
        g = p["ground"]
        t = p["text"]
        if p["bowling"]:
            fav = p["bowling"][0]
        else:
            fav = "Spin" if re.search(r"\b(spin|turn|turner|spinners?|slow)\w*", t) else "Pace"
        scope = self._scope(self.bowl, p, ground=False, phase=True, matchup_style=False)
        scope = scope[scope.bowling_category.isin(["Pace", "Spin"])]
        here, rest = scope[scope.venue_canonical == g], scope[scope.venue_canonical != g]
        rest = rest[rest.season.isin(here.season.unique())]
        f_mask = lambda df: self._bowl_mask(df, fav)
        o_mask = lambda df: ~self._bowl_mask(df, fav) & df.bowling_category.isin(("Pace", "Spin"))
        fh, oh = here[f_mask(here)], here[o_mask(here)]
        fr, orr = rest[f_mask(rest)], rest[o_mask(rest)]
        groups = {"fh": fh, "oh": oh, "fr": fr, "or": orr}
        units = here.mcode.nunique()

        def shift(val):
            d_, se_, like_, n_ = self._style_shift(groups, val)
            z_ = d_ / se_ if np.isfinite(se_) and se_ > 0 and np.isfinite(d_) else 0.0
            return d_, se_, like_, n_, z_, (_t_to_p(z_, units) if z_ else 1.0)

        # runs per legal ball: does the ground move the gap between the favoured style and the rest?
        did, se, like, n_used, z, pv = shift("brun")
        want = self._want(p)  # positive: favoured style is relatively cheaper here
        rel = -did / max(like["or"], 1e-9) if np.isfinite(did) else 0.0
        # wickets are the other half of "favours": the same like-for-like shift, in wickets per ball
        wk, _, wk_like, _, wk_z, wk_p = shift("bwk")
        wk_rel = wk / max(wk_like["fr"], 1e-9) if np.isfinite(wk) else 0.0
        # A "paradise" promises a substantial ground effect. The ordinary
        # "favours spin" claim still uses the standard effect-size threshold.
        floor = 0.10 if re.search(r"\bparadise\b", t) else EFFECT_FLOOR
        verdict, conf = self._decide(n_used, 300, rel, pv, want, sec=[(wk_rel, wk_p, want)], floor=floor, units=units)
        gname = g.split(",")[0]
        lab = self._bowl_label(fav)
        share_here = len(fh) / max(len(here), 1)
        share_rest = len(fr) / max(len(rest), 1)
        econ = lambda x: 6 * x.brun.sum() / max(len(x), 1)
        gap_here, gap_rest = 6 * (like["fh"] - like["oh"]), 6 * (like["fr"] - like["or"])
        modest_edge = (verdict == "BUSTED" and floor > EFFECT_FLOOR and want > 0 and
                       0 < rel < floor and econ(fh) < econ(oh))
        if modest_edge:
            verdict, conf = "PARTIALLY TRUE", "Low"
        # the 95% range of the shift, off the same curve as its p-value, so it leaves out zero exactly
        # when p < 0.05
        half = 6 * float(student_t.isf(0.025, units - 1)) * se if units >= 2 and np.isfinite(se) else float("nan")
        if n_used:
            headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: like for like, {lab} "
                        f"goes for {6 * like['fh']:.2f} an over at {gname} vs {6 * like['oh']:.2f} for other styles "
                        f"(a gap of {gap_here:+.2f}); elsewhere the gap is {gap_rest:+.2f}.")
            if modest_edge:
                headline = (f"{self._vword(verdict)}: {lab.capitalize()} is cheaper than other styles at {gname} "
                            f"({econ(fh):.2f} vs {econ(oh):.2f} runs per over), but its extra edge over other grounds "
                            f"is just {abs(6 * did):.2f} runs per over after matching season and phase.")
            expl = (f"Compared inside the same season and phase of the innings, {lab} concedes {6 * like['fh']:.2f} "
                    f"runs an over at {gname} and the other styles {6 * like['oh']:.2f} (a gap of {gap_here:+.2f}); "
                    f"at other grounds in the same seasons the gap is {gap_rest:+.2f}, so the ground shifts it by "
                    f"{6 * did:+.2f} runs an over"
                    + (f", give or take {half:.2f}" if np.isfinite(half) else "")
                    + f" (z = {z:.2f}, {self._fmt_p(pv)}). The comparison is made phase by "
                    f"phase because spin is bowled mostly in the middle overs and pace at the start and the death; "
                    f"as bowled, {lab} goes for {econ(fh):.2f} here and the other styles {econ(oh):.2f}. "
                    f"{lab.capitalize()} bowls {100 * share_here:.0f}% of the balls here vs {100 * share_rest:.0f}% "
                    f"elsewhere, and against the other styles its wickets come {abs(100 * wk_rel):.0f}% "
                    f"{'more' if wk_rel >= 0 else 'less'} often here than elsewhere (z = {wk_z:.2f}, "
                    f"{self._fmt_p(wk_p)}).")
        else:
            headline = f"Small sample: too few balls of {lab} and of other styles at {gname} to compare."
            expl = (f"{lab.capitalize()} and the other styles have not both bowled in the same season and phase of "
                    f"the innings at {gname} and elsewhere, so there is nothing to compare like for like.")
        if modest_edge or (verdict == "BUSTED" and floor > EFFECT_FLOOR and want * rel >= 0):
            expl += (f" Calling it a paradise implies an economy edge of at least {floor:.0%}. "
                     "The matched comparison rules out an edge that large.")
        chart = []
        for bt in BOWLING_TYPES:
            gh, gr = here[here.bowling_type == bt], rest[rest.bowling_type == bt]
            if len(gh) >= 60:
                chart.append({"label": bt, "value": _r(econ(gh), 2), "baseline": _r(econ(gr), 2),
                              "sample": int(len(gh)), "highlight": self._includes_bowling_type(fav, bt)})
        cap = lab.capitalize()
        return self._result(
            {"player": None, "ground": g, "bowling_type": fav},
            p["hypothesis"], verdict, conf, headline, expl,
            # the headline number is the thing the test is on: how far this ground moves the gap between
            # the style and the rest, against no movement at all. The interval below is that number's own.
            _metric(f"Shift in the {lab} economy gap at this ground, like for like", 6 * did, 0.0, nd=2),
            [_metric(f"{cap} economy edge vs other styles, like for like", gap_here, gap_rest, nd=2),
             _metric(f"{cap} economy, like for like", 6 * like["fh"], 6 * like["fr"], nd=2),
             _metric("Other styles economy, like for like", 6 * like["oh"], 6 * like["or"], nd=2),
             _metric(f"{cap} economy as bowled", econ(fh), econ(fr), nd=2),
             _metric(f"{cap} balls per wicket", 1 / fh.bwk.mean() if len(fh) and fh.bwk.mean() else None,
                     1 / fr.bwk.mean() if len(fr) and fr.bwk.mean() else None),
             _metric(f"{cap} share of balls", 100 * share_here, 100 * share_rest, "%")],
            {"sample_size": n_used, "sample_unit": "balls", "p_value": _r(pv, 4), "z_score": _r(z, 2),
             "ci_low": _r(6 * did - half, 2), "ci_high": _r(6 * did + half, 2)},
            chart, "Economy (runs per over)", comparator_label="No shift in the economy gap")

    def _hand_vs_type(self, p: dict) -> dict:
        hand = p["hand"]
        b = next(iter(p["bowling"]), None)
        other_hand = "Right-hand" if hand == "Left-hand" else "Left-hand"
        scope = self._scope(self.bat, p, matchup_style=False)
        scope = scope[scope.bowling_type.isin(BOWLING_TYPES)]
        scoped = scope[self._bowl_mask(scope, b)] if b else scope
        tgt = scoped[scoped.batter_hand == hand]
        base = scoped[scoped.batter_hand == other_hand]
        c = _Cmp(tgt, base, "rpb", BAT_PEER_STRATA)
        secs, c_out = self._bat_secondaries(tgt, base, BAT_PEER_STRATA, out="bout", scoring=c)
        want = self._want(p)
        verdict, conf = self._decide(c.n, 500, c.rel, c.p, want, sec=[(c_out.rel, c_out.p, -want)], units=c.units)
        hl, lab = hand.lower().replace("-hand", "-handers"), self._bowling_matchup(p, b)
        ohl = other_hand.lower().replace("-hand", "-handers")
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {hl} strike at "
                f"{100 * c.a:.1f} against {lab} vs {100 * c.b:.1f} for {ohl} matched by phase, position and season.")
        expl = (f"Over {c.n:,} balls of {lab} to {hl}, the strike rate is {100 * c.a:.1f} with a dismissal every "
                f"{1 / c_out.a if c_out.a > 0 else float('nan'):.0f} balls. "
                f"{ohl.capitalize()} facing the same style in matching phases, batting positions and seasons "
                f"strike at {100 * c.b:.1f}.")
        chart = []
        for bt in BOWLING_TYPES:
            a_ = scope[(scope.batter_hand == hand) & (scope.bowling_type == bt)]
            o_ = scope[(scope.batter_hand == other_hand) & (scope.bowling_type == bt)]
            if len(a_) >= 100:
                split = _Cmp(a_, o_, "rpb", BAT_PEER_STRATA)
                chart.append({"label": bt, "value": _r(100 * split.a), "baseline": _r(100 * split.b),
                              "sample": split.n, "highlight": self._includes_bowling_type(b, bt)})
        return self._result(
            {"player": None, "batting_hand": hand, "bowling_type": b, "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Strike Rate", 100 * c.a, 100 * c.b), secs,
            self._comparison_stats(c, 100), chart, f"Strike Rate ({hl} vs {ohl})",
            comparator_label=f"Matched {ohl}")

    @staticmethod
    def _lr_want(p: dict, dots: bool) -> int:
        """+1: the claim says a left-right pair makes batting easier, -1 harder, 0 no difference.

        The generic praise and criticism lists read this claim the wrong way round: "left-right pairs trouble
        spinners" praises the batters with a word from the negative list. So the direction comes from the
        partnership's own cues, read for the batting side, and is turned over when the subject is the
        same-hand pair ("same-hand partnerships score slower"). A negated claim ("left-right pairs don't
        disrupt pace") denies an advantage rather than asserting a disadvantage, so it is tested as no
        difference: read as "left-right pairs score slower", a gap too small to matter would bust it.
        """
        t = p["text"]
        if p["hypothesis"] == "null" or LR_NULL.search(t) or NEGATOR.search(t):
            return 0
        if dots:
            want = -1 if LR_DOTS_UP.search(t) and not LR_DOTS_DOWN.search(t) else 1
        else:
            want = -1 if LR_WORSE.search(t) else 1
        same, lr = SAME_PAIR.search(t), LR_PAIR.search(t) or LR_PAIR_LONG.search(t)
        if same and (not lr or same.start() < lr.start()):
            want = -want
        return want

    def _left_right(self, p: dict) -> dict:
        """Pattern 18: balls faced with a left-hander and a right-hander at the crease, against same-hand pairs.

        The pairs are compared ball by ball inside the same phase, season, bowling type and striker's hand.
        The striker's hand matters most: left-handers face 50% of left-right balls but 18% of same-hand ones,
        so an unmatched comparison would credit left-handers' own scoring rate to the partnership.
        """
        t = p["text"]
        dots = bool(LR_DOT_CUE.search(t))
        want = self._lr_want(p, dots)
        b = p["bowling"][0] if p["bowling"] else None
        hands = ("Right-hand", "Left-hand")
        scope = self._scope(self.bat, p, matchup_style=False)
        scope = scope[scope.bowling_type.isin(BOWLING_TYPES) & scope.batter_hand.isin(hands)
                      & scope.non_striker_hand.isin(hands)]
        stage = None
        if PLAYOFF_WORDS.search(t):
            stage = "Final" if FINAL_WORD.search(t) and not OTHER_PLAYOFF_WORDS.search(t) else "Playoffs"
            scope = scope[scope.stage.eq("Final") if stage == "Final" else scope.playoff]
        mixed = scope.batter_hand != scope.non_striker_hand
        allow = self._bowl_mask(scope, b) if b else pd.Series(True, index=scope.index)
        lr, same = scope[mixed & allow], scope[~mixed & allow]
        strata = LEFT_RIGHT_STRATA
        lab = self._bowling_matchup(p, b)
        out = "bout" if lab else "out"
        c_sr, c_dot = _Cmp(lr, same, "rpb", strata), _Cmp(lr, same, "isdot", strata)
        c_bnd, c_out = _Cmp(lr, same, "bnd", strata), _Cmp(lr, same, out, strata)
        if dots:      # fewer dot balls is the batting side's gain
            c, cmp_want, sec = c_dot, -want, [(c_sr.rel, c_sr.p, want)]
        else:
            c, cmp_want, sec = c_sr, want, [(c_dot.rel, c_dot.p, -want), (c_bnd.rel, c_bnd.p, want)]
        verdict, conf = self._decide(c.n, 500, c.rel, c.p, cmp_want, sec=sec, units=c.units)
        ll, rr = same[same.batter_hand == "Left-hand"], same[same.batter_hand == "Right-hand"]
        c_ll = _Cmp(ll, rr, "rpb", [s for s in strata if s != "batter_hand"])

        lo, hi = p["seasons"] or (None, None)
        when = ("" if not p["seasons"] else f"in {lo}" if lo == hi else f"since {lo}" if hi >= 10_000
                else f"through {hi}" if lo == 0 else f"in {lo}-{hi}")
        where = " ".join(x for x in [f"against {lab}" if lab else "",
                                     f"in the {p['phase'].lower()} overs" if p["phase"] else "",
                                     f"at {p['ground'].split(',')[0]}" if p["ground"] else "",
                                     {1: "batting first", 2: "while chasing"}.get(p["innings"], ""), when] if x)
        sp = f" {where}" if where else ""
        matched = "phase, season, " + ("" if b in BOWLING_TYPES else "bowling type ") + "and striker's hand"
        word = verdict.title() if verdict != "SMALL SAMPLE" else "Small sample"
        if dots:
            headline = (f"{word}: left-right pairs play out {100 * c_dot.a:.1f}% dot balls{sp} vs "
                        f"{100 * c_dot.b:.1f}% for same-hand pairs, matched on {matched} ({c.n:,} balls).")
        else:
            headline = (f"{word}: left-right pairs strike at {100 * c_sr.a:.1f}{sp} vs {100 * c_sr.b:.1f} for "
                        f"same-hand pairs, matched on {matched} ({c.n:,} balls).")
        left_lr = 100 * (lr.batter_hand == "Left-hand").mean() if len(lr) else float("nan")
        left_same = 100 * (same.batter_hand == "Left-hand").mean() if len(same) else float("nan")
        expl = (f"Over {c.n:,} balls{sp} faced with a left-hander and a right-hander at the crease ({c.units} "
                f"matches), the striker scores at {100 * c_sr.a:.1f} runs per 100 balls, with {100 * c_dot.a:.1f}% "
                f"dot balls and {100 * c_bnd.a:.1f}% boundaries. The {len(same):,} balls faced by same-hand pairs, "
                f"reweighted to the left-right balls' mix of {matched}, give {100 * c_sr.b:.1f}, "
                f"{100 * c_dot.b:.1f}% and {100 * c_bnd.b:.1f}%. The test on "
                f"{'dot-ball rate' if dots else 'strike rate'} gives z = {c.z:.2f}, {self._fmt_p(c.p)}, with "
                f"matches as the independent unit. ")
        if c_out.a > 0 and c_out.b > 0:
            expl += (f"A dismissal{' credited to the bowler' if lab else ''} comes every {1 / c_out.a:.0f} balls "
                     f"vs {1 / c_out.b:.0f}. ")
        if len(lr) and len(same):
            expl += (f"Matching on the striker's own hand matters: left-handers face {left_lr:.0f}% of left-right "
                     f"balls but {left_same:.0f}% of same-hand ones; unmatched, the strike rates are "
                     f"{100 * lr.rpb.mean():.1f} and {100 * same.rpb.mean():.1f}. ")
        if len(ll) and len(rr):
            expl += (f"Within same-hand pairs, two left-handers strike at {100 * c_ll.a:.1f} vs "
                     f"{100 * c_ll.b:.1f} for two right-handers in matched phases and seasons.")

        val = "isdot" if dots else "rpb"
        chart = []

        def bar(label: str, g_lr: pd.DataFrame, g_same: pd.DataFrame, highlight: bool) -> None:
            if len(g_lr) >= 100 and len(g_same) >= 100:
                split = _Cmp(g_lr, g_same, val, strata)
                chart.append({"label": label, "value": _r(100 * split.a),
                              "baseline": _r(100 * split.b), "sample": split.n,
                              "highlight": bool(highlight)})

        if b and not p["phase"]:
            for ph in PHASES:
                bar(ph, lr[lr.phase == ph], same[same.phase == ph], False)
        else:
            all_lr, all_same = scope[mixed], scope[~mixed]
            for grp in ("Off-spin", "Leg-spin", "Left-arm Orthodox", "Pace"):
                cat = "Pace" if grp == "Pace" else CATEGORY_OF[grp]
                pick = (lambda df: df.bowling_category == "Pace") if grp == "Pace" else (lambda df: df.bowling_type == grp)
                bar(grp, all_lr[pick(all_lr)], all_same[pick(all_same)],
                    b in (grp, cat) or (grp == "Pace" and CATEGORY_OF.get(b) == "Pace"))
        label = "Dot Ball %" if dots else "Strike Rate"
        primary = (_metric("Dot Ball %", 100 * c_dot.a, 100 * c_dot.b, "%") if dots
                   else _metric("Strike Rate", 100 * c_sr.a, 100 * c_sr.b))
        secs = [
            _metric("Strike Rate", 100 * c_sr.a, 100 * c_sr.b) if dots
            else _metric("Dot Ball %", 100 * c_dot.a, 100 * c_dot.b, "%"),
            _metric("Boundary %", 100 * c_bnd.a, 100 * c_bnd.b, "%"),
            _metric("Dismissals per 100 balls", 100 * c_out.a, 100 * c_out.b),
            _metric("Strike Rate, unmatched", 100 * lr.rpb.mean() if len(lr) else None,
                    100 * same.rpb.mean() if len(same) else None),
            _metric("Same-hand split: Left-Left vs Right-Right Strike Rate", 100 * c_ll.a, 100 * c_ll.b),
        ]
        context = self._context("Partnerships by bowling style", "Matches phase, season, striker hand and bowling style.",
                                ((bt, a, same[same.bowling_type == bt])
                                 for bt, a in lr.groupby("bowling_type", observed=True)), strata, val, out)
        raw = _Cmp(lr, same, val, None)
        return self._result(
            {"player": None, "partnership": "Left-Right vs Same-Hand", "bowling_type": b, "ground": p["ground"],
             "metric": label, **({"stage": stage} if stage else {})},
            {1: "positive", -1: "negative", 0: "null"}[want], verdict, conf, headline, expl, primary, secs,
            self._comparison_stats(c, 100), chart,
            f"{label} (Left-Right vs Same-Hand pairs)", comparator_label="Matched same-hand pairs",
            context_breakdown=context, comparison_lenses=[
                self._lens("Matched same-hand pairs", primary, None, c,
                           "Same phase, season, striker hand and bowling style.", True),
                self._lens("All same-hand pairs", _metric(label, 100 * raw.a, 100 * raw.b, primary["unit"]),
                           None, raw, "The overall rates reflect which batter was on strike and what they faced.", False),
            ])

    def _era_shift(self, p: dict) -> dict:
        t = p["text"]
        years = [int(y) for y in re.findall(r"\b(20[0-2]\d)\b", t)]
        split = years[0] if years and not (p["seasons"] and p["seasons"][0] == 0) else 2023
        if p["seasons"] and p["seasons"][0] == 0:
            split = p["seasons"][1] + 1
        d = self.bowl if not p["phase"] else self.bowl[self.bowl.phase == p["phase"]]
        new, old = d[d.season >= split], d[d.season < split]
        c = _Cmp(new, old, "rt", None)
        rpo_new, rpo_old = 6 * c.a, 6 * c.b
        rel = rpo_new / rpo_old - 1 if rpo_old else 0.0
        want = self._want(p)
        verdict, conf = self._decide(c.n, 5000, rel, c.p, want, units=c.units)
        m = self.matches
        i1n, i1o = m[m.season >= split].innings1_runs, m[m.season < split].innings1_runs
        bn, bo = self.bat[self.bat.season >= split], self.bat[self.bat.season < split]
        ph = f" in the {p['phase'].lower()} overs" if p["phase"] else ""
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: teams score "
                    f"{rpo_new:.2f} an over{ph} since {split} vs {rpo_old:.2f} before ({100 * rel:+.1f}%).")
        expl = (f"From {split} onward IPL sides have scored {rpo_new:.2f} runs an over{ph}, against {rpo_old:.2f} in "
                f"2008-{split - 1} (z = {c.z:.1f}, {self._fmt_p(c.p)}). The average first-innings total moved from "
                f"{i1o.mean():.0f} to {i1n.mean():.0f}, and {100 * (i1n >= 200).mean():.0f}% of first innings now reach "
                f"200 vs {100 * (i1o >= 200).mean():.0f}% before.")
        chart = []
        for s, g in d.groupby("season"):
            chart.append({"label": str(int(s)), "value": _r(6 * g.rt.mean(), 2),
                          "baseline": _r(rpo_old, 2), "sample": len(g), "highlight": s >= split})
        se_rpo = c.se_a * 6
        return self._result(
            {"player": None, "ground": None, "bowling_type": None, "seasons": [split, int(self.d.season.max())]},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Runs per Over", rpo_new, rpo_old, nd=2),
            [_metric("Avg 1st-innings total", i1n.mean(), i1o.mean()),
             _metric("200+ first innings %", 100 * (i1n >= 200).mean(), 100 * (i1o >= 200).mean(), "%"),
             _metric("Boundary %", 100 * bn.bnd.mean(), 100 * bo.bnd.mean(), "%"),
             _metric("Sixes per 100 balls", 100 * bn.six.mean(), 100 * bo.six.mean())],
            {"sample_size": len(new), "sample_unit": "balls", "p_value": _r(c.p, 4),
             "z_score": _r(c.z, 2), "ci_low": _r(rpo_new - 1.96 * se_rpo, 2), "ci_high": _r(rpo_new + 1.96 * se_rpo, 2)},
            chart, "Runs per Over", comparator_label=f"IPL before {split}")

    def _impact_model(self):
        if self._impact is None:
            if self._impact_provider is None:
                from models.impact_model import ImpactModel
                self._impact = ImpactModel.load(self.model_dir)
            else:
                self._impact = self._impact_provider()
        return self._impact

    @staticmethod
    def _field_spread(f: pd.DataFrame) -> tuple[float, float]:
        """The average player's per-match figure, and how much players truly differ from one another.

        `f` has one row per qualified player: `sum`, `size` (matches) and `std` of a per-match number.
        The raw spread of players' per-match figures overstates how much they differ, because every
        figure also carries that player's own match-to-match luck: for clutch WPA, luck alone would
        produce most of the spread in the table. Taking the average luck out leaves the spread that
        would remain if every player had an unlimited number of matches.
        """
        f = f[f["size"] >= 2]
        if len(f) < 2:
            return (float((f["sum"] / f["size"]).mean()) if len(f) else 0.0), 0.0
        rate = f["sum"] / f["size"]
        true_var = float(rate.var(ddof=1)) - float((f["std"] ** 2 / f["size"]).mean())
        return float(rate.mean()), math.sqrt(true_var) if np.isfinite(true_var) and true_var > 0 else 0.0

    def _clutch(self, p: dict) -> dict:
        """Is this player clutch (or a choker, or simply high-impact)? Judged per match, shown as career wins.

        A career total grows with the number of matches played, so comparing one player's total with
        the field's average total mostly measures how long he has played. The test is therefore on WPA
        per scored match: the player's own match-to-match swing gives the error bar, the average
        qualified player gives the baseline, and the "top tenth" is where the best tenth of players
        would start if luck were taken out of the table (see _field_spread; a normal spread is assumed).
        The figures shown stay on the familiar scale of wins over the player's own number of matches.
        "The most clutch" is a different claim, about the end of the career-total table, and keeps to it.

        Known lean, for batters only: a batter's match figures are lopsided (many small minuses, a few
        big pluses), and the t-test assumes they are not. Reshuffling each batter's own record around
        zero, the test called "below average" 4.4% of the time and "above average" 2.0%, where it is
        built for 2.5% each; bowlers came out even (3.0% each way). So a batter's "chokes" verdict is a
        little easier to earn by luck than his "clutch" one. Two standard repairs (Johnson's skew
        adjustment, a bootstrap of the t statistic) left the low side at 4.1-4.3%, so the test is kept
        and the lean is stated in the README instead.
        """
        pid = p["players"][0]
        t = p["text"]
        im = self._impact_model()
        bowler = self._is_bowler(pid, p) or "bowler" in t
        role = "bowling" if bowler else "batting"
        who = "bowler" if bowler else "batter"
        clutch = bool(re.search(r"\b(clutch|finisher|pressure|big moments?|nerve|big[- ]match|choker)\w*", t))
        metric = "clutch_wpa" if clutch else "total_wpa"
        lo, hi = p["seasons"] if p["seasons"] else (None, None)
        board = im._filtered(role, QUALIFY_BALLS, lo, hi)
        board = board.sort_values(metric, ascending=False).reset_index(drop=True)
        total = len(board)
        row = board[board.player_id == pid]
        mp = im.t["impact_match_performances"]
        mp = mp[mp.role == role]
        if lo is not None:
            mp = self._season_filter(mp, p)
        mine = mp[mp.player_id == pid]
        col = "clutch_wpa" if clutch else "wpa_added"
        n = len(mine)
        name = self._short(pid)
        label = "Clutch WPA" if clutch else "Total WPA"
        rate = float(mine[col].mean()) if n else float("nan")
        se = float(mine[col].std(ddof=1) / math.sqrt(n)) if n > 1 else float("nan")
        se_tot = se * n                                   # the same error on the scale of his career total
        want = self._want(p)
        avg = edge = None
        z_own, pv, rank_note, in_tenth = 0.0, 1.0, "", False
        if row.empty:
            verdict, conf, rank, val = "SMALL SAMPLE", "Low", None, float(mine[col].sum())
        else:
            rank = int(row.index[0]) + 1
            val = float(row.iloc[0][metric])
            f = mp[mp.player_id.isin(board.player_id)].groupby("player_id")[col].agg(["sum", "size", "std"])
            avg, tau = self._field_spread(f)
            if np.isfinite(se) and se > 0:
                z_own = float((rate - avg) / se)
                pv = _t_to_p(z_own, n)
            if want == 0:
                verdict, conf = ("BUSTED", "High" if pv < 0.01 else "Medium") if pv < 0.05 else ("UNPROVEN", "Low")
            else:
                # everything below is read in the claimed direction: "is clutch" looks up the table,
                # "chokes under pressure" looks down it
                edge = avg + want * 1.2816 * tau          # where the claimed tenth of players starts, per match
                in_tenth = (rate - edge) * want >= 0
                proven = pv < 0.05 and (rate - avg) * want > 0
                refuted = pv < 0.05 and (rate - avg) * want < 0
                reaches = np.isfinite(se) and (rate + want * 1.96 * se - edge) * want >= 0
                if proven:
                    verdict = "CONFIRMED" if in_tenth else "PARTIALLY TRUE"
                    conf = "High" if in_tenth and pv < 0.01 else "Medium"
                elif refuted or not reaches:
                    # clearly on the wrong side of average, or measured tightly enough to rule out the claimed tenth
                    verdict, conf = "BUSTED", "High" if refuted else "Medium"
                elif in_tenth and pv < 0.20:
                    verdict, conf = "PARTIALLY TRUE", "Low"     # looks like the claimed tenth, but luck could do it
                else:
                    verdict, conf = "UNPROVEN", "Low"           # not shown special, not shown ordinary
                if p["superlative"]:
                    # "the most clutch" is a claim about the end of the table, not about the claimed tenth
                    plain = (verdict, conf)
                    verdict, conf, rank_note = self._superlative(
                        p, want, rank, board.set_index("player_id")[metric], f["std"] * np.sqrt(f["size"]), pid,
                        True, n, 10, plain)
                    if (verdict, conf) != plain:
                        edge = None                             # the tenth-of-the-field sentences no longer apply
        mean_val = float(board[metric].mean()) if total else None
        par = n * avg if avg is not None else mean_val          # what the average player adds over as many matches
        leader = board.iloc[0] if total else None
        what = "clutch" if clutch else "overall impact"
        tenth = "top" if want > 0 else "bottom"
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} ranks #{rank} of "
                    f"{total} qualified {who}s for {what} "
                    f"({label} {val:+.2f}; leader {self._short(leader.player_id)} {leader[metric]:+.2f})."
                    if rank else f"Small sample: {name} has too few balls to be ranked.")
        if rank:
            expl = (f"Win Probability Added (WPA) credits each ball with the change in win chances it caused; "
                    f"{'clutch WPA weights each ball by how much was at stake: in full while the win probability is between 20% and 80% (10% and 90% in a death-overs chase), tapering smoothly to nothing outside 10% to 90% (5% to 95% in a death-overs chase)' if clutch else 'total WPA sums every ball'}. "
                    f"Across {n} matches {name} has added {val:+.2f} wins of {label[0].lower() + label[1:]}"
                    + (f" (95% CI {val - 1.96 * se_tot:+.2f} to {val + 1.96 * se_tot:+.2f})" if np.isfinite(se_tot) else "")
                    + f", which ranks #{rank} of {total} by career total. Totals grow with matches played, so the "
                    f"test is per match: {100 * rate:+.2f} wins per 100 matches against {100 * avg:+.2f} for the average "
                    f"qualified {who}, who would have added {par:+.2f} over as many matches "
                    f"(z = {z_own:.2f}, {self._fmt_p(pv)}).")
            if edge is not None:
                bar = (f"the {tenth} tenth of the field, which starts at {n * edge:+.2f} over {n} matches once luck "
                       f"is taken out of the table")
                if verdict == "UNPROVEN":
                    expl += (f" That interval includes the average {who}'s figure and also reaches {bar}, so the "
                             f"numbers neither show {name} stands out here nor show the opposite.")
                elif verdict == "PARTIALLY TRUE" and conf == "Low":
                    expl += (f" His figure sits in {bar}, but the interval still includes the average {who}'s, so "
                             f"luck alone could have put {name} there.")
                elif verdict == "PARTIALLY TRUE":
                    expl += (f" That is reliably {'above' if want > 0 else 'below'} the average {who}, but short of {bar}.")
                elif verdict == "BUSTED" and conf == "Medium":
                    expl += (f" Even the {'top' if want > 0 else 'bottom'} of that interval falls short of {bar}, so "
                             f"the record is tight enough to rule the claim out.")
            expl += rank_note
            # Measured by refitting the win model without two matches (README, Limitations). The interval
            # above is match-to-match luck only, so the reader is told what it leaves out.
            expl += (" One caution: WPA comes from a fitted model. Refitting it without two of its matches moves a "
                     "typical career figure by about 0.005 wins or less and the most-moved by under 0.05, which the "
                     "interval does not include; that is tiny next to match-to-match luck, but a verdict sitting "
                     "right on a line can still change.")
        else:
            expl = f"{name} has fewer than {QUALIFY_BALLS} balls in this role, so no ranking is possible."
        top = board.head(8)
        chart = [{"label": self._short(r.player_id) if r.player_id in self.pl.index else r.full_name,
                  "value": _r(getattr(r, metric), 2), "baseline": _r(mean_val, 2), "sample": int(r.matches),
                  "highlight": r.player_id == pid} for r in top.itertuples()]
        if rank and rank > 8:
            r = row.iloc[0]
            chart.append({"label": name, "value": _r(r[metric], 2), "baseline": _r(mean_val, 2),
                          "sample": int(r.matches), "highlight": True})
        secs = []
        if not row.empty:
            r = row.iloc[0]
            other = "total_wpa" if clutch else "clutch_wpa"
            secs = [
                # the figure the verdict is judged on, per 100 matches so it is not a row of zeros
                _metric(f"{label} per 100 matches", 100 * rate, 100 * avg, nd=2),
                _metric("Total WPA" if clutch else "Clutch WPA", r[other], board[other].mean(), nd=2),
                _metric("Runs above average" if not bowler else "Runs saved above average",
                        r["batting_raa" if not bowler else "bowling_raa"],
                        board["batting_raa" if not bowler else "bowling_raa"].mean()),
                {"label": "Rank", "actual": rank, "baseline": total, "delta": None, "unit": ""},
            ]
        return self._result(
            {"player": self._name(pid), "player_id": pid, "role": role, "bowling_type": None, "ground": None},
            p["hypothesis"], verdict, conf, headline, expl, _metric(label, val, par, nd=2), secs,
            {"sample_size": n, "sample_unit": "matches", "p_value": _r(pv, 4), "z_score": _r(z_own, 2),
             "ci_low": _r(val - 1.96 * se_tot, 2) if np.isfinite(se_tot) else None,
             "ci_high": _r(val + 1.96 * se_tot, 2) if np.isfinite(se_tot) else None},
            chart, label, comparator_label="Average qualified player over the same number of matches")

    # ------------------------------------------------------------------ patterns 14-17
    @staticmethod
    def _vword(verdict: str) -> str:
        return verdict.title() if verdict != "SMALL SAMPLE" else "Small sample"

    def _cue_want(self, p: dict, plus: re.Pattern, minus: re.Pattern) -> int:
        """Direction of a claim read from its first directional cue ("slow starter" -1, "improved" +1).

        The generic word votes in parse() do not know that "slow" is the claim's whole point and not a
        complaint, or that "improved" is praise. A negator in the four words before the cue ("is not a slow
        starter", "hasn't declined") makes it a claim of no difference: "not slow" says he keeps up, not
        that he is fast, so reading it as the opposite claim would bust it whenever he is merely average.
        A claim with no cue keeps the generic reading.
        """
        if p["hypothesis"] == "null":
            return 0
        t = p["text"]
        hits = sorted([(m.start(), 1) for m in plus.finditer(t)] + [(m.start(), -1) for m in minus.finditer(t)])
        if not hits:
            return self._want(p)
        pos, sign = hits[0]
        before = " ".join(t[:pos].split()[-4:])
        return 0 if NEGATOR.search(before) else sign

    @staticmethod
    def _against_bowling(t: str) -> str | None:
        """A bowling style the claim restricts to with "against"/"vs" ("slow starter against spin").

        "Fast" is also a bowling alias, and "scores fast from ball one" is about scoring, so a style
        counts only when it follows one of these words.
        """
        m = AGAINST.search(t)
        if not m:
            return None
        tail = t[m.end():]
        found = [(match.start(), style) for match, style in bowling_mentions(tail)]
        return min(found)[1] if found else None

    def _team_frame(self, p: dict) -> pd.DataFrame:
        """Decided matches (a winner, not a tie, no super over) with stage and era. A copy, never the cache."""
        m = self.matches
        m = m[m.winner.notna() & (m.result_type != "tie") & m.innings2_team.notna()
              & ~m.is_super_over.fillna(False).astype(bool)]
        m = self._season_filter(m, p)
        m = m.copy()
        stage = self.stages.set_index("match_id")["stage"] if len(self.stages) else pd.Series(dtype=object)
        m["stage"] = m.match_id.map(stage).fillna("League")
        m["playoff"] = m.stage != "League"
        m["era"] = pd.cut(m.season, ERA_BINS, labels=ERA_LABELS)
        return m

    @staticmethod
    def _team_rows(m: pd.DataFrame, team: str) -> pd.DataFrame:
        """One row per match the side played, seen from its side: won, batted second, won the toss, opponent."""
        r = m[(m.team1 == team) | (m.team2 == team)].copy()
        r["won"] = (r.winner == team).astype(float)
        r["chasing"] = r.innings2_team == team
        r["toss"] = r.toss_winner == team
        r["opp"] = np.where(r.team1 == team, r.team2, r.team1)
        return r

    @staticmethod
    def _season_matched(here: pd.DataFrame, rest: pd.DataFrame, col: str) -> tuple[float, float]:
        """`rest`'s rate of `col` weighted to `here`'s seasons, and that baseline's own variance.

        The same matching as _ground_chasing: each season counts as much as it does in `here`, and the
        baseline, measured from a few dozen matches, carries an error the test has to count (see _count_z).
        """
        if not len(here):
            return float("nan"), 0.0
        if not len(rest):
            return 0.5, 0.0
        w = here.groupby("season").size() / len(here)
        by = rest.groupby("season")[col].agg(["mean", "size"]).reindex(w.index)
        by["mean"] = by["mean"].fillna(rest[col].mean())
        by["size"] = by["size"].fillna(len(rest)).clip(lower=1)
        base = float((w * by["mean"]).sum())
        return base, float((w ** 2 * by["mean"] * (1 - by["mean"]) / by["size"]).sum())

    @staticmethod
    def _rate_test(k: float, n: int, base: float, base_var: float = 0.0):
        """Win rate, z, p, 95% range and relative gap for k wins in n matches against `base`."""
        if not n or not np.isfinite(base):
            return float("nan"), 0.0, 1.0, float("nan"), float("nan"), 0.0
        rate = k / n
        z = _count_z(k, n, base, base_var)
        lo, hi = _count_interval(k, n)
        rel = (rate - base) / base if base else 0.0
        return rate, z, _z_to_p(z), lo, hi, rel

    @staticmethod
    def _count_stats(n, z, pv, lo, hi):
        return {"sample_size": int(n), "sample_unit": "matches", "p_value": _r(pv, 4), "z_score": _r(z, 2),
                "ci_low": _r(100 * lo), "ci_high": _r(100 * hi)}

    # --- 14: playoffs
    def _playoffs(self, p: dict) -> dict:
        t = p["text"]
        # "the final" alone means finals; beside "qualifier" or "playoffs" it is part of the knockouts as a whole
        finals = bool(FINAL_WORD.search(t)) and not OTHER_PLAYOFF_WORDS.search(t)
        return self._player_playoffs(p, finals) if p["players"] else self._team_playoffs(p, finals)

    def _playoff_batting_average(self, p, pid, po, league, finals):
        stage = "Finals" if finals else "Playoffs"
        style = p["matchup_style"]
        dismissal = "bout" if style else "out"
        outs = [int(frame[dismissal].sum()) for frame in (po, league)]
        averages = [float(frame.rpb.sum()) / count if count else None for frame, count in zip((po, league), outs)]
        strike_rates = [100 * frame.rpb.mean() if len(frame) else None for frame in (po, league)]
        scope = stage.lower() + (f" against {style.lower()}" if style else "")
        name = self._short(pid)
        if averages[0] is not None:
            headline = f"{name} averages {averages[0]:.2f} in the {scope} (SR {strike_rates[0]:.1f})."
        elif len(po):
            headline = f"{name} was never dismissed in the {scope} (SR {strike_rates[0]:.1f})."
        else:
            headline = f"{name} has no recorded batting deliveries in the {scope}."
        explanation = (f"{name} scored {po.rpb.sum():,} runs from {len(po):,} balls with {outs[0]} "
                       f"{'dismissal' if outs[0] == 1 else 'dismissals'}. "
                       "Batting average divides runs by dismissals. The comparison uses league games from the same seasons.")
        chart = [{"label": label, "value": _r(value, 2) if value is not None else None,
                  "baseline": _r(averages[1], 2) if averages[1] is not None else None, "sample": len(frame),
                  "highlight": i == 0}
                 for i, (label, value, frame) in enumerate(zip((stage, "League stage"), averages, (po, league)))]
        return self._result(
            {"player": self._name(pid), "player_id": pid, "role": "batting", "stage": stage,
             "bowling_type": style, "ground": p["ground"]},
            "null", "ANSWER" if len(po) else "SMALL SAMPLE", "High" if len(po) else "Low", headline, explanation,
            _metric("Batting average", *averages, nd=2), [_metric("Strike Rate", *strike_rates)],
            None, chart, "Batting average", verdict_line=headline, comparator_label="Own league-stage record",
        )

    def _player_playoffs(self, p: dict, finals: bool) -> dict:
        """A player's playoff (or final) balls against his own league-stage balls in the same seasons.

        Playoffs come at the end of a season and only in some seasons, so the league-stage baseline is
        matched on season and phase: a batter who reached the playoffs in high-scoring 2024 is compared
        with his own 2024 league games, not with 2009. Everyone's knockout scoring shifts a little too
        (stronger attacks, slower end-of-season pitches), so his gap is also set against the league-wide
        knockout shift in his own mix of seasons and phases; a "big-match player" who merely matches that
        shift is only partly one.
        """
        pid = p["players"][0]
        bowler = self._is_bowler(pid, p)
        q = self._as_bowler(p) if bowler else p
        average_requested = not bowler and p["batting_average"]
        scope = self._scope(self.bowl if bowler else self.bat, q, ground=bool(average_requested))
        mine = scope[scope["bowler_id" if bowler else "batter_id"] == pid]
        is_po = (lambda f: f.stage == "Final") if finals else (lambda f: f.playoff)
        po = mine[is_po(mine)]
        lg = mine[~mine.playoff & mine.season.isin(po.season.unique())]
        if average_requested:
            return self._playoff_batting_average(p, pid, po, lg, finals)
        strata = BAT_PEER_STRATA
        val = "brun" if bowler else "rpb"
        c = _Cmp(po, lg, val, strata)
        want = self._cue_want(p, KO_UP, KO_DOWN)
        min_n = MIN_FINAL_BALLS if finals else MIN_PLAYOFF_BALLS
        # what knockouts do to everyone's numbers, in this player's own mix of seasons and phases
        w = po.groupby(strata, observed=True).size() / max(len(po), 1)
        cp = scope[is_po(scope)].groupby(strata, observed=True)[val].mean().reindex(w.index)
        cl = scope[~scope.playoff].groupby(strata, observed=True)[val].mean().reindex(w.index)
        ok = cp.notna() & cl.notna()
        den = float((w * cl)[ok].sum()) if ok.any() else 0.0
        shift = float((w * cp)[ok].sum()) / den - 1 if den > 0 else 0.0
        adj_rel = (1 + c.rel) / (1 + shift) - 1 if c.n else 0.0
        name = self._short(pid)
        what = "finals" if finals else "playoffs"
        games = f"{c.units} {'final' if finals else 'playoff match'}{'s' if finals and c.units != 1 else ''}"
        if not finals and c.units != 1:
            games = f"{c.units} playoff matches"
        if bowler:
            wk, dot = _Cmp(po, lg, "bwk", strata), _Cmp(po, lg, "isdot", strata)
            verdict, conf = self._decide(c.n, min_n, c.rel, c.p, -want, sec=[(wk.rel, wk.p, want)], units=c.units)
            if verdict == "CONFIRMED" and np.sign(adj_rel) * -want <= 0:
                verdict, conf = "PARTIALLY TRUE", "Medium"
            headline = (f"{self._vword(verdict)}: {name} concedes {6 * c.a:.2f} an over in the {what} vs "
                        f"{6 * c.b:.2f} in league games of the same seasons ({c.n} balls).")
            expl = (f"In {games} {name} has bowled {c.n} legal balls at an economy of {6 * c.a:.2f}"
                    + (f", a wicket every {1 / wk.a:.0f} balls" if wk.a > 0 else ", without a wicket")
                    + f". In league games of the same seasons and phases he concedes {6 * c.b:.2f}"
                    + (f" and takes a wicket every {1 / wk.b:.0f} balls" if wk.b > 0 else "")
                    + f" (z = {c.z:.2f}, {self._fmt_p(c.p)}). Across the league, knockout overs in the same seasons "
                    f"and phases cost {100 * shift:+.1f}% against league overs, so measured against that "
                    f"{name} is {100 * abs(adj_rel):.1f}% {'tighter' if adj_rel <= 0 else 'more expensive'} than usual.")
            primary = _metric("Economy", 6 * c.a, 6 * c.b, nd=2)
            secs = [_metric("Balls per Wicket", 1 / wk.a if wk.a > 0 else None, 1 / wk.b if wk.b > 0 else None),
                    _metric("Dot Ball %", 100 * dot.a, 100 * dot.b, "%"),
                    _metric("Economy edge after the league-wide knockout shift", 100 * -adj_rel, 0.0, "%"),
                    _metric("League-wide knockout shift in economy", 100 * shift, 0.0, "%")]
            scale, nd, label = 6, 2, "Economy (runs per over)"
        else:
            secs, c_out = self._bat_secondaries(po, lg, strata)
            verdict, conf = self._decide(c.n, min_n, c.rel, c.p, want, sec=[(-c_out.rel, c_out.p, want)], units=c.units)
            if verdict == "CONFIRMED" and np.sign(adj_rel) * want <= 0:
                verdict, conf = "PARTIALLY TRUE", "Medium"
            avg_a = c.a / c_out.a if c_out.a > 0 else None
            avg_b = c.b / c_out.b if c_out.b > 0 else None
            headline = (f"{self._vword(verdict)}: {name} strikes at {100 * c.a:.1f} in the {what} vs "
                        f"{100 * c.b:.1f} in league games of the same seasons ({c.n} balls).")
            expl = (f"In {games} {name} has faced {c.n} balls at a strike rate of {100 * c.a:.1f}"
                    + (f" and an average of {avg_a:.1f}" if avg_a else "")
                    + f". In league games of the same seasons and phases he strikes at {100 * c.b:.1f}"
                    + (f" and averages {avg_b:.1f}" if avg_b else "")
                    + f" (z = {c.z:.2f}, {self._fmt_p(c.p)}). Across the league, knockout scoring in the same seasons "
                    f"and phases runs {100 * shift:+.1f}% against league games, so measured against that {name} is "
                    f"{100 * abs(adj_rel):.1f}% {'better' if adj_rel >= 0 else 'worse'} than usual.")
            primary = _metric("Strike Rate", 100 * c.a, 100 * c.b)
            secs = secs + [_metric("SR edge after the league-wide knockout shift", 100 * adj_rel, 0.0, "%"),
                           _metric("League-wide knockout shift in SR", 100 * shift, 0.0, "%")]
            scale, nd, label = 100, 1, "Strike Rate"
        bar = lambda lab, f, hl: {"label": lab, "value": _r(scale * f[val].mean(), nd), "baseline": _r(scale * c.b, nd),
                                  "sample": int(len(f)), "highlight": hl}
        chart = []
        if len(po):
            chart.append(bar("Finals" if finals else "Playoffs", po, True))
        if len(lg):
            chart.append(bar("League stage (same seasons)", lg, False))
        for st in PLAYOFF_STAGES:
            g = mine[mine.stage == st]
            if len(g) >= 12 and not (finals and st == "Final"):      # the Finals bar is already first
                chart.append(bar(st, g, not finals))
        if not chart:
            chart = [{"label": "Career", "value": _r(scale * mine[val].mean(), nd) if len(mine) else None,
                      "baseline": None, "sample": int(len(mine)), "highlight": False}]
        return self._result(
            {"player": self._name(pid), "player_id": pid, "role": "bowling" if bowler else "batting",
             "stage": "Final" if finals else "Playoffs", "team": None, "bowling_type": None, "ground": None},
            p["hypothesis"], verdict, conf, headline, expl, primary, secs,
            self._comparison_stats(c, scale), chart, label,
            comparator_label="Own league-stage record")

    def _team_playoffs(self, p: dict, finals: bool) -> dict:
        """A franchise's record in decided knockout matches (or finals): against a coin flip, and against
        its own league-stage record in the same seasons, which is the fairer bar for "chokers"."""
        team = p["teams"][0]
        rows = self._team_rows(self._team_frame(p), team)
        po = rows[rows.stage == "Final"] if finals else rows[rows.playoff]
        lg = rows[~rows.playoff]
        n, k = len(po), float(po.won.sum())
        rate, z, pv, lo, hi, rel = self._rate_test(k, n, 0.5)
        base, base_var = self._season_matched(po, lg, "won")
        _, z2, p2, _, _, rel2 = self._rate_test(k, n, base, base_var)
        want = self._cue_want(p, KO_UP, KO_DOWN)
        min_n = MIN_FINAL_MATCHES if finals else MIN_PLAYOFF_MATCHES
        verdict, conf = self._decide(n, min_n, rel, pv, want, sec=[(rel2, p2, want)], floor=0.10)
        short, what = TEAM_SHORT.get(team, team), ("finals" if finals else "playoff matches")
        fr = rows[rows.stage == "Final"]
        titles, played = int(fr.won.sum()), len(fr)
        lg_rate = 100 * lg.won.mean() if len(lg) else None
        if n:
            headline = (f"{self._vword(verdict)}: {team} have won {int(k)} of {n} {what} ({100 * rate:.1f}%), vs a "
                        f"coin-flip 50% and {100 * base:.1f}% in their league games of the same seasons.")
            expl = (f"{team} ({short}) won {int(k)} of {n} decided {what} ({100 * rate:.1f}%; z = {z:.2f}, "
                    f"{self._fmt_p(pv)} against 50%). In league games of the same seasons they won {100 * base:.1f}%, "
                    f"so against their own standard the knockout record is {100 * rel2:+.1f}% (z = {z2:.2f}, "
                    f"{self._fmt_p(p2)}). They have reached {played} final{'s' if played != 1 else ''} and won "
                    f"{titles}. Abandoned matches and ties are left out, because neither side won them in normal play.")
        else:
            headline = f"Small sample: {team} have no decided {what} in the data."
            expl = f"{team} have not played a decided {'final' if finals else 'playoff match'} in the seasons asked about."
        chart = []
        if n:
            chart.append({"label": "Finals" if finals else "All playoffs", "value": _r(100 * rate),
                          "baseline": _r(100 * base), "sample": n, "highlight": True})
        for st in PLAYOFF_STAGES:
            g = rows[rows.stage == st]
            if len(g) and not (finals and st == "Final"):
                chart.append({"label": st, "value": _r(100 * g.won.mean()), "baseline": _r(100 * base),
                              "sample": int(len(g)), "highlight": not finals})
        if len(lg):
            chart.append({"label": "League stage", "value": _r(lg_rate), "baseline": 50.0, "sample": int(len(lg)),
                          "highlight": False})
        if not chart:
            chart = [{"label": short, "value": None, "baseline": 50.0, "sample": 0, "highlight": True}]
        return self._result(
            {"player": None, "team": team, "stage": "Final" if finals else "Playoffs", "ground": None,
             "bowling_type": None},
            p["hypothesis"], verdict, conf, headline, expl,
            _metric("Final Win %" if finals else "Playoff Win %", 100 * rate if n else None, 50.0, "%"),
            [_metric("Win % vs own league record (same seasons)", 100 * rate if n else None,
                     100 * base if n else None, "%"),
             _metric("League-stage Win % (all seasons)", lg_rate, 50.0, "%"),
             {"label": "Finals won", "actual": titles, "baseline": played, "delta": None, "unit": ""}],
            self._count_stats(n, z, pv, lo, hi), chart, "Win %", comparator_label="50% win rate")

    # --- 15: franchises
    def _team_venue_record(self, p: dict) -> dict:
        team, location = p["teams"][0], p["team_location"]
        home = location == "home"
        rows = self._team_rows(self._team_frame(p), team)
        at_home = rows.venue_canonical.isin(p["home_venues"])
        rows = rows[at_home if home else rows.venue_canonical.notna() & ~at_home]
        if p["ground"]:
            rows = rows[rows.venue_canonical == p["ground"]]
        if len(p["teams"]) >= 2:
            rows = rows[rows.opp == p["teams"][1]]
        if p["innings"]:
            rows = rows[rows.chasing == (p["innings"] == 2)]
        stage = self._stat_stage(p)
        if stage:
            rows = rows[rows.stage == "Final"] if stage == "final" else rows[rows.playoff]
        n, wins = len(rows), int(rows.won.sum())
        rate, z, pv, lo, hi, rel = self._rate_test(wins, n, 0.5)
        want = -1 if re.search(r"\b(?:los(?:e[sd]?|ing|t|ses)|loss(?:es)?)\b", p["text"]) else self._want(p)
        verdict, confidence = self._decide(n, MIN_TEAM_MATCHES, rel, pv, want, floor=0.10)
        short = TEAM_SHORT.get(team, team)
        venue = p["ground"] or (p["home_venues"][0] if home and len(p["home_venues"]) == 1 else None)
        location_label = "at home" if home else "away"
        where = f"{location_label} ({venue.split(',')[0]})" if venue else location_label
        line = (f"{short} won {wins} of {n} decided matches {where} ({100 * rate:.1f}%), with {n - wins} losses."
                if n else f"{short} have no decided IPL matches {where} in this scope.")
        locations = ", ".join(ground.split(",")[0] for ground in p["home_venues"])
        explanation = (f"{team}'s mapped home venues: {locations}. "
                       + ("The record uses matches at these venues." if home else
                          "The away record uses matches outside these venues, including neutral grounds."))
        return self._result(
            {"player": None, "team": team, "ground": venue, "team_location": location.title(), "stage": stage,
             "opponent": p["teams"][1] if len(p["teams"]) >= 2 else None},
            p["hypothesis"], verdict, confidence, line, explanation,
            _metric("Win %", 100 * rate if n else None, 50, "%"),
            [_metric("Wins", wins, None, nd=0), _metric("Losses", n - wins, None, nd=0)],
            self._count_stats(n, z, pv, lo, hi), [], "Win %", verdict_line=line, comparator_label="50% win rate",
        )

    def _franchise(self, p: dict) -> dict:
        if len(p["teams"]) >= 2:
            return self._team_h2h(p)
        if FORM_CHANGE.search(p["text"]) and FORM_WHEN.search(p["text"]):
            return self._team_form(p)
        if p["ground"]:
            return self._team_split(p, "ground")
        if re.search(r"\btoss\b", p["text"]):
            return self._team_split(p, "toss")
        if p["innings"]:
            return self._team_split(p, "innings")
        return self._team_overall(p)

    def _team_h2h(self, p: dict) -> dict:
        """The first-named side's record against the second. A rivalry has no "home" baseline, so the bar is
        a coin flip; beside it, the record each side's form against everyone else would predict (log5),
        which says whether the rivalry is lopsided beyond one side simply being better in those seasons."""
        a, b = p["teams"][:2]
        m = self._team_frame(p)
        ra = self._team_rows(m, a)
        h = ra[ra.opp == b]
        n, k = len(h), float(h.won.sum())
        rate, z, pv, lo, hi, rel = self._rate_test(k, n, 0.5)
        verdict, conf = self._decide(n, MIN_TEAM_H2H, rel, pv, self._want(p), floor=0.10)
        seasons = h.season.unique()
        rb = self._team_rows(m, b)
        pa = ra[(ra.opp != b) & ra.season.isin(seasons)].won.mean()
        pb = rb[(rb.opp != a) & rb.season.isin(seasons)].won.mean()
        den = pa * (1 - pb) + pb * (1 - pa) if np.isfinite(pa) and np.isfinite(pb) else float("nan")
        log5 = pa * (1 - pb) / den if np.isfinite(den) and den > 0 else float("nan")
        latest = int(m.season.max()) if len(m) else 0
        recent = h[h.season >= latest - 2]
        ko = h[h.playoff]
        sa, sb = TEAM_SHORT.get(a, a), TEAM_SHORT.get(b, b)
        wl = lambda f: f"{int(f.won.sum())}-{len(f) - int(f.won.sum())}"
        if n:
            headline = (f"{self._vword(verdict)}: {sa} have won {int(k)} of {n} decided matches against {sb} "
                        f"({100 * rate:.1f}%), vs a coin-flip 50%.")
            expl = (f"In {n} decided meetings {a} beat {b} {int(k)} times and lost {n - int(k)} ({100 * rate:.1f}%; "
                    f"z = {z:.2f}, {self._fmt_p(pv)} against 50%)."
                    + (f" From each side's results against everyone else in the seasons they met, {sa} would be "
                       f"expected to win {100 * log5:.1f}% of these games." if np.isfinite(log5) else "")
                    + (f" Since {latest - 2}: {wl(recent)}." if len(recent) else "")
                    + (f" In the playoffs: {wl(ko)}." if len(ko) else "")
                    + " Abandoned matches and ties are left out.")
        else:
            headline = f"Small sample: {sa} and {sb} have never played a decided match in these seasons."
            expl = f"{a} and {b} have no decided meeting in the data."
        chart = [{"label": str(era), "value": _r(100 * g.won.mean()), "baseline": 50.0, "sample": int(len(g)),
                  "highlight": True} for era, g in h.groupby("era", observed=True)]
        if len(ko):
            chart.append({"label": "Playoffs", "value": _r(100 * ko.won.mean()), "baseline": 50.0,
                          "sample": int(len(ko)), "highlight": True})
        if not chart:
            chart = [{"label": f"{sa} v {sb}", "value": None, "baseline": 50.0, "sample": 0, "highlight": True}]
        return self._result(
            {"player": None, "team": a, "opponent": b, "ground": None, "bowling_type": None},
            p["hypothesis"], verdict, conf, headline, expl,
            _metric(f"{sa} Win % vs {sb}", 100 * rate if n else None, 50.0, "%"),
            [_metric("Win % vs expected from form against others (log5)", 100 * rate if n else None,
                     100 * log5, "%"),
             _metric(f"Win % since {latest - 2}", 100 * recent.won.mean() if len(recent) else None, 50.0, "%"),
             _metric("Playoff Win % in this rivalry", 100 * ko.won.mean() if len(ko) else None, 50.0, "%"),
             {"label": "Wins - losses", "actual": int(k), "baseline": n - int(k), "delta": None, "unit": ""}],
            self._count_stats(n, z, pv, lo, hi), chart, f"{sa} Win %", comparator_label="50% win rate")

    def _team_split(self, p: dict, mode: str) -> dict:
        """A franchise's win rate in one situation against its own rate in the rest, season by season.

        "MI love chasing at the Chinnaswamy" is MI's chase record there against MI's chase record at other
        grounds in the same seasons; "CSK are better defending" is CSK batting first against CSK batting
        second. Comparing a side with itself takes out how good it was; matching seasons takes out which
        years the situation happened to come up in.
        """
        team = p["teams"][0]
        short = TEAM_SHORT.get(team, team)
        rows = self._team_rows(self._team_frame(p), team)
        if mode == "ground":
            g = p["ground"]
            gname = g.split(",")[0]
            if p["innings"]:
                rows = rows[rows.chasing == (p["innings"] == 2)]
            role = {1: " batting first", 2: " chasing"}.get(p["innings"], "")
            here, rest = rows[rows.venue_canonical == g], rows[rows.venue_canonical != g]
            sit, other, label = f"at {gname}{role}", f"at other grounds{role}", f"Win % at {gname}{role}"
        elif mode == "toss":
            here, rest = rows[rows.toss], rows[~rows.toss]
            sit, other, label = "after winning the toss", "after losing it", "Win % after winning the toss"
        else:
            chase = p["innings"] == 2
            here, rest = rows[rows.chasing == chase], rows[rows.chasing != chase]
            sit, other = ("chasing", "batting first") if chase else ("batting first", "chasing")
            label = f"Win % {sit}"
        n, k = len(here), float(here.won.sum())
        base, base_var = self._season_matched(here, rest, "won")
        rate, z, pv, lo, hi, rel = self._rate_test(k, n, base, base_var)
        verdict, conf = self._decide(n, MIN_TEAM_MATCHES, rel, pv, self._want(p))
        if n:
            headline = (f"{self._vword(verdict)}: {short} win {100 * rate:.1f}% {sit} vs a season-matched "
                        f"{100 * base:.1f}% {other} ({n} matches).")
            expl = (f"{team} won {int(k)} of {n} decided matches {sit} ({100 * rate:.1f}%), against {100 * base:.1f}% "
                    f"{other} in the same seasons (z = {z:.2f}, {self._fmt_p(pv)}). The comparison is with {short} "
                    f"themselves, so how strong the side was in those years cancels out.")
        else:
            headline = f"Small sample: {team} have no decided matches {sit} in these seasons."
            expl = f"{team} have no decided matches {sit} in the data."
        chart = []
        if mode == "ground":
            overall = 100 * rows.won.mean() if len(rows) else None
            top = rows.groupby("venue_canonical").won.agg(["mean", "size"])
            top = top[top["size"] >= 5].sort_values("size", ascending=False).head(7)
            if p["ground"] not in top.index and n:
                top.loc[p["ground"]] = [here.won.mean(), n]
            chart = [{"label": v.split(",")[0], "value": _r(100 * r["mean"]), "baseline": _r(overall),
                      "sample": int(r["size"]), "highlight": v == p["ground"]} for v, r in top.iterrows()]
        else:
            for era, g in rows.groupby("era", observed=True):
                gh, gr = g[g.index.isin(here.index)], g[g.index.isin(rest.index)]
                if len(gh):
                    chart.append({"label": str(era), "value": _r(100 * gh.won.mean()),
                                  "baseline": _r(100 * gr.won.mean()) if len(gr) else None,
                                  "sample": int(len(gh)), "highlight": True})
        if not chart:
            chart = [{"label": short, "value": _r(100 * rate) if n else None, "baseline": _r(100 * base),
                      "sample": n, "highlight": True}]
        return self._result(
            {"player": None, "team": team, "ground": p["ground"] if mode == "ground" else None,
             "bowling_type": None, "split": mode},
            p["hypothesis"], verdict, conf, headline, expl,
            _metric(label, 100 * rate if n else None, 100 * base if n else None, "%"),
            [_metric(f"Win % {other} (all seasons)", 100 * rest.won.mean() if len(rest) else None, 50.0, "%"),
             _metric("Overall Win %", 100 * rows.won.mean() if len(rows) else None, 50.0, "%")],
            self._count_stats(n, z, pv, lo, hi), chart, "Win %", comparator_label=f"Own win rate {other}")

    def _team_form(self, p: dict) -> dict:
        """"SRH have improved since 2024": the side's win rate from the split season on against before it.

        parse() reads "since 2024" as a season filter, which would leave nothing to compare with, so the
        frame here takes every season. The earlier record is measured, not known, so its own error counts.
        """
        team = p["teams"][0]
        split = self._split_year(p["text"])
        rows = self._team_rows(self._team_frame({**p, "seasons": None}), team)
        here, rest = rows[rows.season >= split], rows[rows.season < split]
        n, k = len(here), float(here.won.sum())
        base = float(rest.won.mean()) if len(rest) else 0.5
        base_var = base * (1 - base) / len(rest) if len(rest) else 0.0
        rate, z, pv, lo, hi, rel = self._rate_test(k, n, base, base_var)
        verdict, conf = self._decide(n, MIN_TEAM_MATCHES, rel, pv, self._cue_want(p, FORM_UP, FORM_DOWN))
        short = TEAM_SHORT.get(team, team)
        latest = int(rows.season.max()) if len(rows) else split
        if n and len(rest):
            headline = (f"{self._vword(verdict)}: {short} have won {100 * rate:.1f}% of decided matches from {split} "
                        f"vs {100 * base:.1f}% before ({n} matches since).")
            expl = (f"From {split} to {latest} {team} won {int(k)} of {n} decided matches ({100 * rate:.1f}%); before "
                    f"{split} they won {int(rest.won.sum())} of {len(rest)} ({100 * base:.1f}%; z = {z:.2f}, "
                    f"{self._fmt_p(pv)}). Abandoned matches and ties are left out.")
        else:
            headline = f"Small sample: {team} have no decided matches on one side of {split}."
            expl = f"{team} need decided matches both before and from {split} for this comparison."
        chart = [{"label": str(int(s)), "value": _r(100 * g.won.mean()), "baseline": _r(100 * base),
                  "sample": int(len(g)), "highlight": bool(s >= split)} for s, g in rows.groupby("season")]
        if not chart:
            chart = [{"label": short, "value": None, "baseline": 50.0, "sample": 0, "highlight": True}]
        return self._result(
            {"player": None, "team": team, "ground": None, "bowling_type": None, "split": "era",
             "seasons": [split, latest], "split_season": split},
            p["hypothesis"], verdict, conf, headline, expl,
            _metric(f"Win % from {split}", 100 * rate if n else None, 100 * base if len(rest) else None, "%"),
            [_metric("Overall Win %", 100 * rows.won.mean() if len(rows) else None, 50.0, "%")],
            self._count_stats(n, z, pv, lo, hi), chart, "Win %", comparator_label=f"Own win rate before {split}")

    def _team_overall(self, p: dict) -> dict:
        """A franchise's whole record against a coin flip; "the most successful" also needs it top of the table."""
        team = p["teams"][0]
        m = self._team_frame(p)
        rows = self._team_rows(m, team)
        n, k = len(rows), float(rows.won.sum())
        rate, z, pv, lo, hi, rel = self._rate_test(k, n, 0.5)
        want = self._want(p)
        verdict, conf = self._decide(n, MIN_TEAM_MATCHES, rel, pv, want, floor=0.10)
        table = []
        for tm in sorted(set(m.team1) | set(m.team2)):
            r = self._team_rows(m, tm)
            if len(r) >= 30 or (tm == team and len(r)):
                table.append((tm, float(r.won.mean()), len(r)))
        table.sort(key=lambda x: -x[1])
        rank = next((i + 1 for i, (tm, _, _) in enumerate(table) if tm == team), None)
        note = ""
        if p["superlative"] and want and rank and verdict != "SMALL SAMPLE":
            top = want > 0
            pos = rank if top else len(table) - rank + 1
            side, word = ("top", "best") if top else ("bottom", "worst")
            if pos == 1:
                if verdict != "CONFIRMED":
                    verdict, conf = "PARTIALLY TRUE", "Medium"
                note = f" They head the table of {len(table)} franchises by win rate from the {side}."
            elif pos <= 3:
                verdict, conf = "PARTIALLY TRUE", "Medium"
                note = f" They rank #{pos} of {len(table)} from the {side}, so not quite the {word}."
            else:
                verdict, conf = "BUSTED", "Medium"
                note = f" They rank #{pos} of {len(table)} from the {side}."
        fr = rows[rows.stage == "Final"]
        titles = int(fr.won.sum())
        short = TEAM_SHORT.get(team, team)
        if n:
            headline = (f"{self._vword(verdict)}: {short} have won {int(k)} of {n} decided matches "
                        f"({100 * rate:.1f}%), rank #{rank} of {len(table)} franchises.")
            expl = (f"{team} won {int(k)} of {n} decided matches ({100 * rate:.1f}%; z = {z:.2f}, {self._fmt_p(pv)} "
                    f"against 50%), with {titles} title{'s' if titles != 1 else ''} from {len(fr)} "
                    f"final{'s' if len(fr) != 1 else ''}." + note)
        else:
            headline = f"Small sample: {team} have no decided matches in these seasons."
            expl = f"{team} have no decided matches in the data."
        chart = [{"label": TEAM_SHORT.get(tm, tm), "value": _r(100 * r), "baseline": 50.0, "sample": int(c),
                  "highlight": tm == team} for tm, r, c in table[:10]]
        if rank and rank > 10:
            tm, r, c = table[rank - 1]
            chart.append({"label": TEAM_SHORT.get(tm, tm), "value": _r(100 * r), "baseline": 50.0,
                          "sample": int(c), "highlight": True})
        if not chart:
            chart = [{"label": short, "value": None, "baseline": 50.0, "sample": 0, "highlight": True}]
        return self._result(
            {"player": None, "team": team, "ground": None, "bowling_type": None},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Win %", 100 * rate if n else None, 50.0, "%"),
            [{"label": "Rank by win %", "actual": rank, "baseline": len(table), "delta": None, "unit": ""},
             {"label": "Titles", "actual": titles, "baseline": len(fr), "delta": None, "unit": ""},
             _metric("Playoff Win %", 100 * rows[rows.playoff].won.mean() if rows.playoff.any() else None,
                     50.0, "%")],
            self._count_stats(n, z, pv, lo, hi), chart, "Win %", comparator_label="50% win rate")

    # --- 16: pacing
    def _pacing(self, p: dict) -> dict:
        """How a batter scores at each stage of his innings, against other batters at the same stage.

        Early balls come mostly in the powerplay for openers and in the middle overs for the middle order,
        and scoring rates differ a lot between the two, so every comparison matches phase, order and season:
        "slow starter" means slower than other batters on their first balls in the same overs and years,
        not slower than his own later hitting, which is true of every batter.
        """
        pid = p["players"][0]
        t = p["text"]
        bt = self._against_bowling(t)
        scope = self._scope(self.bat, p)
        if bt:
            scope = scope[self._bowl_mask(scope, bt)]
        mine, others = scope[scope.batter_id == pid], scope[scope.batter_id != pid]
        strata = BAT_PEER_STRATA
        num = lambda s: int(s) if s.isdigit() else NUM_WORDS.get(s, 0)
        m_first = re.search(r"\bfirst (\d+|five|ten|fifteen|twenty) balls", t)
        m_after = re.search(r"\bafter (\d+|ten|fifteen|twenty|thirty) balls", t)
        early_n = max(num(m_first.group(1)), 1) if m_first else 10
        set_k = max(num(m_after.group(1)), 1) if m_after else 15
        early_cue = any(r.search(t) for r in (PACING_EARLY_FAST, PACING_EARLY_SLOW, PACING_EARLY_ANY))
        set_mode = bool(PACING_SET.search(t)) or (bool(PACING_SET_GENERIC.search(t)) and not early_cue)
        out_mode = bool(EARLY_OUT.search(t)) and not set_mode
        fast = re.compile(PACING_EARLY_FAST.pattern + r"|\b(scores? fast|explod\w*|accelerat\w*|gears? up|"
                          r"kicks? on|takes? off|shifts? gears?|changes? gears?)\b")
        want = self._cue_want(p, fast, PACING_EARLY_SLOW)
        name = self._short(pid)
        vs = f" against {self._bowl_label(bt)}" if bt else ""
        band = lambda f, lo, hi: f[(f.bfb >= lo) & (f.bfb < hi)]
        c_early = _Cmp(band(mine, 0, early_n), band(others, 0, early_n), "rpb", strata)
        c_eout = _Cmp(band(mine, 0, early_n), band(others, 0, early_n), "out", strata)
        c_set = _Cmp(band(mine, 10, 30), band(others, 10, 30), "rpb", strata)
        if set_mode:
            a_mine, a_oth = band(mine, set_k, 10_000), band(others, set_k, 10_000)
            c = _Cmp(a_mine, a_oth, "rpb", strata)
            c_jump = _Cmp(a_mine, band(mine, 0, 10), "rpb", strata)
            peer_jump = _Cmp(a_oth, band(others, 0, 10), "rpb", strata)
            c_sout = _Cmp(a_mine, a_oth, "out", strata)
            verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, want, units=c.units)
            headline = (f"{self._vword(verdict)}: after {set_k} balls {name} strikes at {100 * c.a:.1f}{vs} vs "
                        f"{100 * c.b:.1f} for other batters at the same point ({c.n} balls).")
            expl = (f"Once {name} has faced {set_k} balls{vs} he scores at {100 * c.a:.1f} across {c.n} balls, against "
                    f"{100 * c.b:.1f} for other batters past the same mark in matching phases, positions and seasons "
                    f"(z = {c.z:.2f}, {self._fmt_p(c.p)}). Compared with his own first ten balls he goes "
                    f"{100 * c_jump.rel:+.0f}% faster; other batters go {100 * peer_jump.rel:+.0f}% faster between "
                    f"the same stages.")
            primary = _metric(f"Strike Rate after {set_k} balls", 100 * c.a, 100 * c.b)
            secs = [_metric("Strike Rate balls 1-10", 100 * c_early.a, 100 * c_early.b),
                    _metric("Acceleration vs own start", 100 * c_jump.rel, 100 * peer_jump.rel, "%"),
                    _metric("Balls per Dismissal once set", 1 / c_sout.a if c_sout.a > 0 else None,
                            1 / c_sout.b if c_sout.b > 0 else None)]
            focus = lambda lo, hi: hi > set_k
        elif out_mode:
            c = c_eout
            verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, -want, units=c.units)
            headline = (f"{self._vword(verdict)}: {name} is out {100 * c.a:.1f} times per 100 balls in his first "
                        f"{early_n}{vs} vs {100 * c.b:.1f} for other batters ({c.n} balls).")
            expl = (f"In the first {early_n} balls of his innings{vs} {name} has been dismissed "
                    f"{int(band(mine, 0, early_n).out.sum())} times in {c.n} balls ({100 * c.a:.1f} per 100), against "
                    f"{100 * c.b:.1f} per 100 for other batters on their first {early_n} balls in matching phases, "
                    f"positions and seasons (z = {c.z:.2f}, {self._fmt_p(c.p)}).")
            primary = _metric(f"Dismissals per 100 balls (balls 1-{early_n})", 100 * c.a, 100 * c.b, nd=2)
            secs = [_metric(f"Strike Rate balls 1-{early_n}", 100 * c_early.a, 100 * c_early.b),
                    _metric("Strike Rate balls 11-30", 100 * c_set.a, 100 * c_set.b)]
            focus = lambda lo, hi: lo < early_n
        else:
            c = c_early
            verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, want, units=c.units)
            headline = (f"{self._vword(verdict)}: {name} strikes at {100 * c.a:.1f} in his first {early_n} balls{vs} "
                        f"vs {100 * c.b:.1f} for other batters at the same stage ({c.n} balls).")
            expl = (f"On the first {early_n} balls of his innings{vs} {name} scores at {100 * c.a:.1f} across {c.n} "
                    f"balls, {'slower' if c.a < c.b else 'faster'} than the {100 * c.b:.1f} other batters manage on "
                    f"their first {early_n} balls in matching phases, positions and seasons (z = {c.z:.2f}, {self._fmt_p(c.p)}). "
                    f"Once settled (balls 11-30) he strikes at {100 * c_set.a:.1f} against {100 * c_set.b:.1f}, and he "
                    f"is out {100 * c_eout.a:.1f} times per 100 early balls against {100 * c_eout.b:.1f}.")
            primary = _metric(f"Strike Rate balls 1-{early_n}", 100 * c.a, 100 * c.b)
            jump = (c_set.a / c.a - 1) if c.a > 0 else None
            peer = (c_set.b / c.b - 1) if c.b > 0 else None
            secs = [_metric("Strike Rate balls 11-30", 100 * c_set.a, 100 * c_set.b),
                    _metric("Jump once settled", 100 * jump if jump is not None else None,
                            100 * peer if peer is not None else None, "%"),
                    _metric(f"Dismissals per 100 balls (balls 1-{early_n})", 100 * c_eout.a, 100 * c_eout.b, nd=2)]
            focus = lambda lo, hi: lo < early_n
        chart = []
        for lo, hi, lab in PACING_BUCKETS:
            am = band(mine, lo, hi)
            if len(am) >= 6:
                cb = _Cmp(am, band(others, lo, hi), "rpb", strata)
                chart.append({"label": lab, "value": _r(100 * cb.a), "baseline": _r(100 * cb.b), "sample": int(cb.n),
                              "highlight": bool(focus(lo, hi))})
        if not chart:
            chart = [{"label": "All balls", "value": _r(100 * mine.rpb.mean()) if len(mine) else None,
                      "baseline": None, "sample": int(len(mine)),
                      "highlight": True}]
        context = self._context("How the innings builds", "Peers at the same point in their innings, matched by phase, batting position and season.",
                                ((lab, band(mine, lo, hi), band(others, lo, hi))
                                 for lo, hi, lab in PACING_BUCKETS), strata, out="out")
        if set_mode:
            own, other = c_jump, "Own first ten balls"
        else:
            val = "out" if out_mode else "rpb"
            own = _Cmp(band(mine, 0, early_n), band(mine, early_n, 10_000), val, strata)
            other = "Own later balls"
        return self._result(
            {"player": self._name(pid), "player_id": pid, "bowling_type": bt, "ground": p["ground"],
             "mode": "set" if set_mode else "early_dismissal" if out_mode else "early",
             "balls": set_k if set_mode else early_n},
            p["hypothesis"], verdict, conf, headline, expl, primary, secs,
            self._comparison_stats(c, 100), chart, "Strike Rate",
            comparator_label="Matched IPL peers", context_breakdown=context,
            comparison_lenses=[
                self._lens("Matched IPL peers", primary, None, c, "Same phase, batting position and season.", True),
                self._lens(other, _metric(primary["label"], 100 * own.a, 100 * own.b, nd=2 if out_mode else 1),
                           None, own, "The batter’s own scoring or dismissal rate at a different point in the innings.", False),
            ])

    # --- 17: form shift
    def _split_year(self, t: str) -> int:
        """The first season of the "after" period a form claim names; "recently" means the last three seasons."""
        latest = int(self.d.season.max())
        m = re.search(r"\b(?:since|from|post)\s+(?:the\s+)?(?:ipl\s+)?(20[0-2]\d)\b", t)
        if m:
            return int(m.group(1))
        m = re.search(r"\bafter\s+(?:the\s+)?(?:ipl\s+)?(20[0-2]\d)\b", t)
        if m:
            return int(m.group(1)) + 1
        if re.search(r"\bimpact[- ]player\b", t):
            return 2023
        m = re.search(r"\b(?:last|past) (two|three|four|2|3|4) (?:seasons|years)\b", t)
        if m:
            k = {"two": 2, "three": 3, "four": 4}.get(m.group(1)) or int(m.group(1))
            return latest - k + 1
        return latest - 2

    def _form_shift(self, p: dict) -> dict:
        """Has a player changed since a given season, once the league's own change is taken out?

        Strike rates have climbed every season since 2022, so "Kohli scores faster since 2024" would be
        true of almost everybody. The test is a difference in differences: his gap to other players in the
        same phases and seasons after the split, minus the same gap before it. Each gap is measured with
        match-clustered errors (_Cmp), and the two periods share no matches, so their errors add.
        """
        pid = p["players"][0]
        t = p["text"]
        split = self._split_year(t)
        latest = int(self.d.season.max())
        q = {**p, "seasons": None}
        bat_words = re.search(r"\b(bat\w*|strike rate|sr|scor\w*|runs|hitting|average)\b", t)
        bowler = (not bat_words) and (p["bowler_words"] or self._is_bowler(pid, p))
        bt = None if bowler else self._against_bowling(t)
        if bowler:
            scope, col, val = self._scope(self.bowl, self._as_bowler(q)), "bowler_id", "brun"
        else:
            scope, col, val = self._scope(self.bat, q), "batter_id", "rpb"
            if bt:
                scope = scope[self._bowl_mask(scope, bt)]
        mine, others = scope[scope[col] == pid], scope[scope[col] != pid]
        strata = BAT_PEER_STRATA
        c_new = _Cmp(mine[mine.season >= split], others[others.season >= split], val, strata)
        c_old = _Cmp(mine[mine.season < split], others[others.season < split], val, strata)
        did = (c_new.a - c_new.b) - (c_old.a - c_old.b)
        se = math.sqrt(c_new.se ** 2 + c_old.se ** 2) if np.isfinite(c_new.se) and np.isfinite(c_old.se) else float("nan")
        units = c_new.units + c_old.units
        z = did / se if np.isfinite(se) and se > 1e-12 and np.isfinite(did) else 0.0
        pv = _t_to_p(z, units) if z else 1.0
        base = (c_new.b + c_old.b) / 2
        rel = did / base if base and np.isfinite(base) and np.isfinite(did) else 0.0
        want = self._cue_want(p, FORM_UP, FORM_DOWN)
        if want and not FORM_UP.search(t) and not FORM_DOWN.search(t):
            # "has changed" / "transformed his game": a shift either way is what the claim says
            want = int(np.sign(rel * (-1 if bowler else 1))) or 1
        want_eff = -want if bowler else want
        verdict, conf = self._decide(min(c_new.n, c_old.n), MIN_BALLS, rel, pv, want_eff, units=units)
        name = self._short(pid)
        scale, nd = (6, 2) if bowler else (100, 1)
        lab = "Economy" if bowler else "Strike Rate"
        word = "economy" if bowler else "strike rate"
        vs = f" against {self._bowl_label(bt)}" if bt else ""
        where = "".join([f" in the {p['phase'].lower()} overs" if p["phase"] else "",
                         f" at {p['ground'].split(',')[0]}" if p["ground"] else ""])
        f = lambda x: f"{scale * x:.{nd}f}" if np.isfinite(x) else "n/a"
        g = lambda x: f"{scale * x:+.{nd}f}" if np.isfinite(x) else "n/a"
        headline = (f"{self._vword(verdict)}: {name}'s {word}{vs}{where} went from {f(c_old.a)} to {f(c_new.a)} "
                    f"from {split}; against the league the shift is {g(did)}.")
        expl = (f"Before {split} {name}'s {word}{vs}{where} was {f(c_old.a)} across {c_old.n} balls, against "
                f"{f(c_old.b)} for other players in the same phases, batting positions and seasons ({g(c_old.a - c_old.b)}). From "
                f"{split} to {latest} it is {f(c_new.a)} across {c_new.n} balls, against {f(c_new.b)} "
                f"({g(c_new.a - c_new.b)}). The league moved too, so the claim is judged on the change in his gap "
                f"to the league: {g(did)} (z = {z:.2f}, {self._fmt_p(pv)})."
                + (" For a bowler, lower is better." if bowler else ""))
        primary = _metric(f"League-adjusted {lab} shift", scale * did, 0.0, nd=nd)
        secs = [_metric(f"{lab} from {split} (vs before)", scale * c_new.a, scale * c_old.a, nd=nd),
                _metric(f"{'True Economy' if bowler else 'True SR'} from {split} (vs before)",
                        scale * (c_new.a - c_new.b), scale * (c_old.a - c_old.b), nd=nd),
                _metric(f"League {lab} in his phases (from {split} vs before)", scale * c_new.b, scale * c_old.b,
                        nd=nd)]
        chart = []
        for s, gs in mine.groupby("season"):
            if len(gs) >= 12:
                cs = _Cmp(gs, others[others.season == s], val, ["phase", "order_bracket"])
                chart.append({"label": str(int(s)), "value": _r(scale * cs.a, nd), "baseline": _r(scale * cs.b, nd),
                              "sample": int(cs.n), "highlight": bool(s >= split)})
        if not chart:
            chart = [{"label": "Career", "value": _r(scale * mine[val].mean(), nd) if len(mine) else None,
                      "baseline": None, "sample": int(len(mine)), "highlight": True}]
        context = self._context("Before and after, by phase", "Each period uses peers in the same phase, batting position and season.",
                                ((f"{phase} · {'From' if newer else 'Before'} {split}", a,
                                  others[((others.season >= split) == newer) & (others.phase == phase)])
                                 for (newer, phase), a in mine.groupby([mine.season >= split, "phase"], observed=True)),
                                strata, val, "bwk" if bowler else "out")
        raw = _Cmp(mine[mine.season >= split], mine[mine.season < split], val, None)
        stats = self._stat_block(c_new.n + c_old.n, "balls", z, pv, did, se, scale)
        basis = {"label": "No change vs matched peers", "primary": primary, "secondary": None,
                 "sample": c_new.n + c_old.n, "sample_unit": "balls", "covered_n": c_new.n + c_old.n,
                 "total_n": len(mine), "p_value": stats["p_value"], "z_score": stats["z_score"],
                 "note": "The verdict tracks how the gap to peers changed.", "is_verdict_basis": True}
        return self._result(
            {"player": self._name(pid), "player_id": pid, "role": "bowling" if bowler else "batting",
             "bowling_type": bt, "ground": p["ground"], "seasons": [split, latest], "split_season": split},
            p["hypothesis"], verdict, conf, headline, expl, primary, secs,
            stats, chart, lab, comparator_label="No change vs matched peers", context_breakdown=context,
            comparison_lenses=[
                basis,
                self._lens(f"Own record before {split}", _metric(lab, scale * raw.a, scale * raw.b, nd=nd),
                           None, raw, "The raw change includes any league-wide change in scoring.", False),
            ])
