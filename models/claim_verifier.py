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
from scipy.stats import norm as normal, t as student_t

from models.common import (
    DEFAULT_DB,
    DEFAULT_MODEL_DIR,
    connect,
    load_matches,
    load_players,
)

EFFECT_FLOOR = 0.05      # a relative gap below 5% is not a story, however significant
MIN_BALLS = 60
MIN_H2H_BALLS = 30
DISMISSAL_WORDS = re.compile(r"\b(number|bunny|nemesis|owns?|wood|gets? (?:him )?out|dismiss\w*|wickets?|kryptonite)\b",
                             re.I)
FEATURED_SCHEMA_VERSION = 1
MIN_MATCHES = 15
MIN_INNINGS = 10
QUALIFY_BALLS = 250      # leaderboard qualification for rank claims

PHASES = ("Powerplay", "Middle", "Death")
BOWLING_TYPES = ("Right-arm Pace", "Left-arm Pace", "Off-spin", "Leg-spin", "Left-arm Orthodox",
                 "Left-arm Wrist-spin")
CATEGORY_OF = {"Right-arm Pace": "Pace", "Left-arm Pace": "Pace", "Off-spin": "Spin", "Leg-spin": "Spin",
               "Left-arm Orthodox": "Spin", "Left-arm Wrist-spin": "Spin"}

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
# words that look like a surname match but are ordinary English in a claim
AMBIGUOUS_WORDS = {"head", "jos", "kl", "boom", "russ", "mali", "polly", "viru", "surya"}
# Surnames that are also everyday words in a cricket sentence: "scores more" (Ronit More), "a green top"
# (Cameron Green), "little to offer" (Josh Little), "bats deep" (Akash Deep), "no hope" (Shai Hope), "white
# ball" (Cameron White), "record holder" (Jason Holder). Lower-cased text cannot tell the word from the player,
# so a bare one names the player only where the writer's capital letter says so (see _capital_names_player);
# the full name always works. A miss is the cheaper mistake: an unrecognised surname gets asked again with the
# first name, while a wrong match answers confidently about someone the reader never mentioned. The second
# line is not in the league's data today, but would break "the chase", "the best" or "short ball" the day a
# player of that name faces 30 balls.
COMMON_WORD_SURNAMES = {"more", "little", "green", "deep", "hope", "hopes", "white", "cutting", "holder",
                        "chase", "best", "short", "ball", "king", "young", "wood", "stone", "cook", "bell"}

GROUND_ALIASES = {
    "M. Chinnaswamy Stadium": ["chinnaswamy", "bengaluru", "bangalore"],
    "Wankhede Stadium": ["wankhede", "mumbai"],
    "M. A. Chidambaram Stadium": ["chepauk", "chidambaram", "chennai"],
    "Arun Jaitley Stadium": ["kotla", "feroz shah kotla", "arun jaitley", "delhi"],
    "Eden Gardens": ["eden gardens", "eden", "kolkata"],
    "Narendra Modi Stadium": ["motera", "narendra modi stadium", "ahmedabad"],
    "Rajiv Gandhi International Stadium": ["uppal", "rajiv gandhi", "hyderabad"],
    "BRSABV Ekana Cricket Stadium": ["ekana", "lucknow"],
    "Punjab Cricket Association IS Bindra Stadium": ["mohali", "pca stadium", "bindra"],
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
# Two-letter abbreviations are ordinary letters in lower case ("mi", "dc"), so they name a side only in capitals.
# "Punjab" stays a ground word in "Punjab Cricket Association Stadium".
TEAM_UPPER_ONLY = {"mi", "rr", "dc", "dd", "gt"}
TEAM_ALIAS_LIST = sorted(((a, team) for team, names in TEAM_ALIASES.items() for a in names), key=lambda x: -len(x[0]))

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
BOWLING_ALIASES = [
    ("left-arm wrist-spin", "Left-arm Wrist-spin"), ("left arm wrist spin", "Left-arm Wrist-spin"),
    ("left-arm wrist", "Left-arm Wrist-spin"), ("left arm wrist", "Left-arm Wrist-spin"),
    ("chinaman", "Left-arm Wrist-spin"),
    ("left-arm orthodox", "Left-arm Orthodox"), ("left arm orthodox", "Left-arm Orthodox"),
    ("left-arm spinners", "Left-arm Orthodox"), ("left arm spinners", "Left-arm Orthodox"),
    ("left-arm spinner", "Left-arm Orthodox"), ("left arm spinner", "Left-arm Orthodox"),
    ("left-arm spin", "Left-arm Orthodox"), ("left arm spin", "Left-arm Orthodox"),
    ("slow left-arm", "Left-arm Orthodox"), ("slow left arm", "Left-arm Orthodox"), ("sla", "Left-arm Orthodox"),
    ("left-arm pace", "Left-arm Pace"), ("left arm pace", "Left-arm Pace"), ("left-arm seam", "Left-arm Pace"),
    ("left arm seam", "Left-arm Pace"), ("left-arm quicks", "Left-arm Pace"), ("left arm quicks", "Left-arm Pace"),
    ("left-arm fast", "Left-arm Pace"), ("left arm fast", "Left-arm Pace"), ("left-armers", "Left-arm Pace"),
    ("right-arm pace", "Right-arm Pace"), ("right arm pace", "Right-arm Pace"),
    ("right-arm fast", "Right-arm Pace"), ("right arm fast", "Right-arm Pace"),
    ("leg-spinners", "Leg-spin"), ("leg spinners", "Leg-spin"), ("leg-spinner", "Leg-spin"),
    ("leg spinner", "Leg-spin"), ("leg-spin", "Leg-spin"), ("leg spin", "Leg-spin"), ("leggies", "Leg-spin"),
    ("leggie", "Leg-spin"), ("wrist spinners", "Leg-spin"), ("wrist-spin", "Leg-spin"), ("wrist spin", "Leg-spin"),
    ("off-spinners", "Off-spin"), ("off spinners", "Off-spin"), ("off-spinner", "Off-spin"),
    ("off spinner", "Off-spin"), ("off-spin", "Off-spin"), ("off spin", "Off-spin"), ("offies", "Off-spin"),
    ("offie", "Off-spin"), ("finger spin", "Off-spin"),
    ("spinners", "Spin"), ("spinner", "Spin"), ("spin bowling", "Spin"), ("spin", "Spin"), ("slow bowlers", "Spin"),
    ("fast bowlers", "Pace"), ("fast bowling", "Pace"), ("pace bowling", "Pace"), ("pacers", "Pace"),
    ("pacemen", "Pace"), ("seamers", "Pace"), ("quicks", "Pace"), ("pace", "Pace"), ("seam", "Pace"),
    ("fast", "Pace"),
]
PHASE_ALIASES = [
    ("power play", "Powerplay"), ("powerplay", "Powerplay"), ("first six overs", "Powerplay"),
    ("opening overs", "Powerplay"), ("pp", "Powerplay"), ("middle overs", "Middle"), ("middle phase", "Middle"),
    ("middle-overs", "Middle"), ("death overs", "Death"), ("at the death", "Death"), ("death bowler", "Death"),
    ("death", "Death"), ("slog overs", "Death"), ("final overs", "Death"), ("last four overs", "Death"),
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
             "more", "higher", "inflat", "increas", " rise", " rising", "up ", "explod", "clutch", "match-winner",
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
    t = text.lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"[^\w\s'\-.#/]", " ", t)
    return " " + re.sub(r"\s+", " ", t).strip() + " "


def _find(text: str, phrase: str) -> int:
    m = re.search(r"(?<![\w-])" + re.escape(phrase) + r"(?![\w-])", text)
    return m.start() if m else -1


def _capital_names_player(raw: str, word: str) -> bool:
    """Is `word` written with a capital letter somewhere a capital is a choice ("Kohli dominates Green")?

    A capital at the start of a sentence is automatic ("More runs are scored at the Wankhede"), and so is every
    capital in a headline or in all capitals, so neither is evidence that the writer meant a person.
    """
    if not any(w[:1].islower() for w in raw.split()):
        return False
    for m in re.finditer(r"(?<![\w-])" + re.escape(word.capitalize()) + r"(?![\w-])", raw):
        before = raw[:m.start()].rstrip()
        if before and before[-1] not in ".!?:;\"'(":
            return True
    return False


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

    def __init__(self, A: pd.DataFrame, B: pd.DataFrame, val: str, strata: list[str] | None):
        self.n = len(A)
        x = A[val].to_numpy(float)
        y = B[val].to_numpy(float)
        self.a = float(x.mean()) if self.n else float("nan")
        pull_a = (x - self.a) / self.n if self.n else x
        # pull_d: each A row's pull on the gap a - b. It differs from pull_a once the baseline is matched,
        # because A's own mix of strata sets the baseline's weights: a row is then judged against the
        # baseline for its own stratum, so a gap that only reflects A's mix adds no uncertainty.
        pull_d = pull_a
        # pull_b: each baseline row's pull on b; cnt_b: rows sharing its stratum (for the n/(n-1) correction)
        self.b, pull_b, cnt_b = float("nan"), np.zeros(len(y)), np.full(len(y), float(len(y)))
        if strata and self.n and len(y):
            # weight each baseline row by group A's share of its stratum, spread over the rows in it
            share = A.groupby(strata, observed=True).size() / self.n
            grp = B.groupby(strata, observed=True)[val]
            mean_i, cnt_i = grp.transform("mean").to_numpy(float), grp.transform("count").to_numpy(float)
            keys = B[strata[0]] if len(strata) == 1 else pd.MultiIndex.from_frame(B[strata])
            w_i = np.nan_to_num(share.reindex(keys).to_numpy(float))
            w_i = np.where(cnt_i >= 2, w_i / np.maximum(cnt_i, 1), 0.0)
            if w_i.sum() > 0:
                w_i = w_i / w_i.sum()
                self.b = float((w_i * y).sum())
                pull_b, cnt_b = w_i * (y - mean_i), cnt_i
                # strata with fewer than two baseline rows are left out of b, so they pull only on a
                per = grp.agg(["mean", "count"])
                keys_a = A[strata[0]] if len(strata) == 1 else pd.MultiIndex.from_frame(A[strata])
                used = np.nan_to_num(per["count"].reindex(keys_a).to_numpy(float)) >= 2
                mu = np.where(used, per["mean"].reindex(keys_a).to_numpy(float), self.b)
                pull_d = pull_a - (mu - self.b) / used.sum()
        if not np.isfinite(self.b) and len(y):
            self.b = float(y.mean())
            pull_b = (y - self.b) / len(y)
        units = self.n
        small = self.n / (self.n - 1) if self.n > 1 else float("nan")
        va, vd = float((pull_a ** 2).sum()) * small, float((pull_d ** 2).sum()) * small
        vb = float((pull_b ** 2 * cnt_b / np.maximum(cnt_b - 1, 1)).sum())
        se_a = math.sqrt(va) if np.isfinite(va) else float("nan")
        se = math.sqrt(vd + vb) if np.isfinite(vd) else float("nan")
        if "mcode" in A.columns and self.n > 1:
            ca = A["mcode"].to_numpy()
            m_se_a, units = _match_se([(ca, pull_a)])
            if "mcode" in B.columns:
                m_se, _ = _match_se([(ca, pull_d), (B["mcode"].to_numpy(), -pull_b)])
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
                """
                SELECT match_id, season::SMALLINT AS season, venue_canonical, innings::TINYINT AS innings,
                       phase, batting_team, bowling_team, batter_id, batter_hand, non_striker_id, bowler_id,
                       bowling_type, bowling_category, runs_batter::SMALLINT AS runs_batter,
                       runs_total::SMALLINT AS runs_total, runs_conceded::SMALLINT AS bowler_runs,
                       is_legal_ball, is_batter_ball, is_six, is_dot,
                       (is_four OR is_six) AS is_boundary, is_bowler_wicket,
                       player_out_id, wicket_kind,
                       date_diff('day', DATE '2000-01-01', date)::INTEGER AS match_day,
                       over_num::TINYINT AS over_num, ball_in_over::SMALLINT AS ball_in_over
                FROM deliveries
                WHERE innings IN (1, 2) AND NOT is_super_over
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
        d = d.drop(columns=["match_day", "over_num", "ball_in_over"])
        d["mcode"] = d.match_id.cat.codes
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
        pl = load_players(db_path).set_index("player_id")
        self.pl = pl
        bat_cols = ["match_id", "mcode", "season", "venue_canonical", "innings", "phase", "batting_team",
                    "batter_id", "batter_hand", "bowler_id", "bowling_type", "bowling_category",
                    "player_out_id", "wicket_kind",
                    "rpb", "out", "bout", "isdot", "bnd", "six", "bfb", "stage", "playoff"]
        folded = self._per_legal_ball(d)
        bowl_cols = ["match_id", "mcode", "season", "venue_canonical", "innings", "phase",
                     "batter_id", "batter_hand", "bowler_id", "bowling_type", "bowling_category",
                     "isdot", "bnd", "six", "bwk", "brun", "rt", "stage", "playoff"]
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
        self._build_aliases()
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

    def _build_aliases(self) -> None:
        involved = set(self.bat_balls[self.bat_balls >= 30].index) | set(self.bowl_balls[self.bowl_balls >= 30].index)
        alias: dict[str, str] = {}
        surname_count: dict[str, list[str]] = {}
        for pid in involved:
            if pid not in self.pl.index:
                continue
            r = self.pl.loc[pid]
            for nm in {str(r["full_name"] or ""), str(r["name"] or ""), str(r["unique_name"] or "")}:
                k = _norm(nm).strip()
                if len(k) >= 4:
                    alias.setdefault(k, pid)
            last = _norm(str(r["full_name"] or r["name"] or "")).split()
            if last:
                surname_count.setdefault(last[-1], []).append(pid)
        for sn, pids in surname_count.items():
            if len(pids) == 1 and len(sn) >= 4:
                alias.setdefault(sn, pids[0])
        for pid, names in PLAYER_ALIASES.items():
            if pid in self.pl.index:
                for nm in names:
                    alias[nm] = pid
        self.player_alias = sorted(alias.items(), key=lambda kv: -len(kv[0]))

        venues = self.matches.groupby("venue_canonical").size().sort_values(ascending=False)
        galias: dict[str, str] = {}
        for v in venues.index:
            name, _, city = v.partition(",")
            galias.setdefault(_norm(name).strip(), v)
        for prefix, names in GROUND_ALIASES.items():
            hits = [v for v in venues.index if v.startswith(prefix)]
            if hits:
                for nm in names:
                    galias[nm] = hits[0]
        self.ground_alias = sorted(galias.items(), key=lambda kv: -len(kv[0]))

    def _name(self, pid: str) -> str:
        r = self.pl.loc[pid]
        return str(r["full_name"] or r["name"])

    def _short(self, pid: str) -> str:
        for nm in PLAYER_ALIASES.get(pid, []):
            if " " in nm:
                return nm.title().replace("Ms ", "MS ").replace("Kl ", "KL ").replace("Ab ", "AB ")
        return str(self.pl.loc[pid]["name"] or self._name(pid))

    # ------------------------------------------------------------------ parsing
    def parse(self, claim_text: str) -> dict:
        raw = claim_text
        t = _norm(raw)
        # franchises first, so "Mumbai Indians" is not read as the Wankhede and "Super Kings" not as praise
        teams: list[tuple[int, str]] = []
        for alias, team in TEAM_ALIAS_LIST:
            if alias in TEAM_UPPER_ONLY and not re.search(r"(?<![\w-])" + alias.upper() + r"(?![\w-])", raw):
                continue
            tail = r"(?! cricket)" if alias == "punjab" else ""
            for m in list(re.finditer(r"(?<![\w-])" + re.escape(alias) + r"(?![\w-])" + tail, t)):
                teams.append((m.start(), team))
                t = t[:m.start()] + "#" * len(alias) + t[m.end():]
        seen: list[str] = []
        for _, team in sorted(teams):
            if team not in seen:
                seen.append(team)
        work = t

        players: list[tuple[int, str]] = []
        unread: list[str] = []      # players whose surname turned up only as what reads like an everyday word
        for nm, pid in self.player_alias:
            if nm in AMBIGUOUS_WORDS and not re.search(r"(?<![\w-])" + re.escape(nm) + r"(?![\w-])", raw.lower()):
                continue
            if nm in AMBIGUOUS_WORDS and nm == "head" and "travis" not in work:
                continue
            if nm in COMMON_WORD_SURNAMES and not (_capital_names_player(raw, nm)
                                                   or self._given_name_before(work, nm, pid)):
                if _find(work, nm) >= 0:
                    unread.append(pid)
                continue
            pos = _find(work, nm)
            if pos >= 0 and all(p != pid for _, p in players):
                players.append((pos, pid))
                work = work[:pos] + "#" * len(nm) + work[pos + len(nm):]
        players.sort()

        ground = None
        gpos = -1
        for nm, v in self.ground_alias:
            pos = _find(work, nm)
            if pos >= 0:
                ground, gpos = v, pos
                work = work[:pos] + "#" * len(nm) + work[pos + len(nm):]
                break

        btypes: list[tuple[int, str]] = []
        for nm, bt in BOWLING_ALIASES:
            pos = _find(work, nm)
            if pos >= 0:
                btypes.append((pos, bt))
                work = work[:pos] + "#" * len(nm) + work[pos + len(nm):]
        btypes.sort()

        phase = None
        for nm, ph in PHASE_ALIASES:
            if _find(work, nm) >= 0:
                phase = ph
                break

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
        m = re.search(r"\b(first|1st|second|2nd) innings\b", t)
        innings_named = None if not m else 1 if m.group(1) in ("first", "1st") else 2
        innings = role or innings_named

        hand = None
        if re.search(r"\b(left[- ]?hand\w*|lefties|left[- ]handers|lhb|southpaws?)\b", t):
            hand = "Left-hand"
        elif re.search(r"\b(right[- ]?hand\w*|righties|rhb)\b", t):
            hand = "Right-hand"

        years = [int(y) for y in re.findall(r"\b(20[0-2]\d)\b", t)]
        seasons = None
        if years:
            if len(years) >= 2 and re.search(r"(-|to|and|until|till)", t):
                seasons = (min(years), max(years))
            elif re.search(r"\b(since|after|from|post|onwards)\b", t):
                seasons = (years[0], 10_000)
            elif re.search(r"\b(before|pre|until|till)\b", t):
                seasons = (0, years[0] - 1)
            else:
                seasons = (years[0], years[0])

        # "impact player" is the rule's name, and "biggest" only amplifies ("biggest choker"): neither is praise
        votes = t.replace("impact player", " ").replace("biggest", "most")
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
        return {
            "text": t, "players": [p for _, p in players], "ground": ground, "ground_pos": gpos,
            "bowling": [b for _, b in btypes], "phase": phase, "innings": innings, "hand": hand,
            "seasons": seasons, "hypothesis": hypothesis, "superlative": bool(SUPERLATIVE.search(t)),
            "negated_superlative": negated_sup, "bowler_words": bool(BOWLER_WORDS.search(t)),
            "innings_named": innings_named, "unread_names": unread, "teams": seen, "raw": raw,
        }

    def _given_name_before(self, work: str, surname: str, pid: str) -> bool:
        """Is the surname preceded by the player's given name or a short form of it ("cameron green", "josh little")?"""
        first = _norm(self._name(pid)).split()[0]
        if len(first) < 3:
            return False
        return any(first.startswith(m.group(1)) or m.group(1).startswith(first)
                   for m in re.finditer(r"(?<![\w-])([a-z]{3,}) " + re.escape(surname) + r"(?![\w-])", work))

    def _is_bowler(self, pid: str, p: dict) -> bool:
        bb = int(self.bowl_balls.get(pid, 0))
        fb = int(self.bat_balls.get(pid, 0))
        if p["bowler_words"] and bb >= 120:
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
        return {**p, "innings": inn, "innings_named": inn}      # named now, so a second call changes nothing

    _BOWLING_INNINGS = {1: "bowling first", 2: "defending a total"}

    def classify(self, p: dict) -> str | None:
        t = p["text"]
        newer = self._classify_extended(p)
        if newer:
            return newer
        if re.search(r"\b(clutch|finisher|match[- ]winner|highest[- ]impact|most impactful|impact player of|"
                     r"pressure|big moments?|big[- ]match|win probability|wpa|chokers?)\b", t) and p["players"]:
            return "player_clutch_wpa"
        if re.search(r"\b(impact player|era|scoring|run rate|totals?|scores?|200|inflat\w*|batting has|"
                     r"high[- ]scoring|run[- ]fest)\b", t) and not p["players"] and not p["ground"] and not p["hand"]:
            return "era_scoring_shift"
        if not p["players"]:
            if p["hand"] and p["bowling"]:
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
        if p["bowling"] and not bowler:
            return "player_vs_bowling_type"
        if bowler and p["phase"]:
            return "bowler_in_phase"
        if p["ground"] and (p["ground_pos"] >= 0):
            return "player_at_ground"
        if p["phase"]:
            return "bowler_in_phase" if bowler else "player_in_phase"
        if p["innings"]:
            return "player_innings_split"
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
            if not p["bowler_words"] and self._pacing_cue(p):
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
    def _jev_entities_ready(self, kind: str, p: dict) -> bool:
        """Guard Jev fallback routing so a handler is only invoked when its required entities exist."""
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

    def verify_claim(self, claim_text: str) -> dict:
        if not claim_text or not claim_text.strip():
            raise ValueError("claim text is empty")
        from models import jev_router

        p = self.parse(claim_text)
        kind = self.classify(p)
        rule_kind = kind
        jev = None
        handlers = {
            "player_vs_bowling_type": self._player_vs_type, "player_at_ground": self._player_at_ground,
            "player_in_phase": self._player_in_phase, "player_innings_split": self._innings_split,
            "batter_vs_bowler": self._batter_vs_bowler, "bowler_in_phase": self._bowler_in_phase,
            "ground_chasing_bias": self._ground_chasing, "ground_toss_impact": self._ground_toss,
            "ground_pace_vs_spin": self._ground_pace_spin, "batting_hand_vs_bowling_type": self._hand_vs_type,
            "era_scoring_shift": self._era_shift, "player_clutch_wpa": self._clutch,
            "ground_scoring": self._ground_scoring, "playoff_performance": self._playoffs,
            "franchise_performance": self._franchise, "player_pacing": self._pacing,
            "player_form_shift": self._form_shift, "left_right_partnership": self._left_right,
        }
        router_used = "deterministic"
        sarcastic = False
        has_jev = jev_router.jev_enabled()
        if has_jev:
            jev = jev_router.route_claim_with_jev(claim_text, list(handlers))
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
            reason = "jev_unavailable" if has_jev else "no_api_key"
            decision = jev_router._rules(reason)
        decision.update(router=router_used, rule_claim_type=rule_kind, resolved_claim_type=kind)
        handler = handlers.get(kind)
        if handler is None:
            out = self._unsupported(claim_text, p)
            out["parsed_intent"]["router"] = router_used
            out["decision"] = decision
            if sarcastic:
                out["parsed_intent"]["sarcastic"] = True
            return out
        res = handler(p)
        res["claim"] = claim_text
        st = res.get("statistics") or {}
        if res["verdict"] == "SMALL SAMPLE" and st.get("sample_size", 0) < 30:
            n = st.get("sample_size", 0)
            unit = st.get("sample_unit", "balls")
            res["headline"] = (f"Small sample: only {n} matching {unit} in IPL history, too few to judge this claim."
                               if n else f"Small sample: no matching {unit} in IPL history for this combination.")
        ents = res["parsed_intent"]["entities"]
        ents.setdefault("phase", p["phase"])
        ents.setdefault("innings", p["innings"])
        if p["seasons"]:
            ents.setdefault("seasons", list(p["seasons"]))
        res["parsed_intent"]["claim_type"] = kind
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
        "Virat Kohli struggles against left-arm spin in the middle overs",
        "MS Dhoni is the most clutch finisher in IPL history",
        "Jasprit Bumrah is the best death bowler in the IPL",
        "Chepauk is a spinners' paradise",
        "Teams love chasing at the Chinnaswamy",
        "Winning the toss is a big advantage at the Wankhede",
        "Left-handers struggle against off-spin",
        "The Impact Player era since 2023 has inflated IPL scoring",
        "Sandeep Sharma has Virat Kohli's number",
        "Suryakumar Yadav dominates spin",
        "Virat Kohli is a better batter when chasing",
        "Andre Russell is the most destructive batter at the death",
    ]

    def get_featured_claims(self) -> list[dict]:
        if self._featured is None:
            self._featured = [self.verify_claim(c) for c in self.FEATURED]
        return self._featured

    def _season_filter(self, df: pd.DataFrame, p: dict) -> pd.DataFrame:
        if p["seasons"]:
            lo, hi = p["seasons"]
            df = df[(df.season >= lo) & (df.season <= hi)]
        return df

    def _scope(self, df: pd.DataFrame, p: dict, phase=True, ground=True, innings=True) -> pd.DataFrame:
        df = self._season_filter(df, p)
        if phase and p["phase"]:
            df = df[df.phase == p["phase"]]
        if ground and p["ground"]:
            df = df[df.venue_canonical == p["ground"]]
        if innings and p["innings"]:
            df = df[df.innings == p["innings"]]
        return df

    @staticmethod
    def _bowl_mask(df: pd.DataFrame, b: str) -> pd.Series:
        return df.bowling_category == b if b in ("Pace", "Spin") else df.bowling_type == b

    @staticmethod
    def _bowl_label(b: str) -> str:
        return {"Pace": "pace", "Spin": "spin"}.get(b, b.lower())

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
        # a clear result the other way outranks a supportive side metric: "SKY dominates spin"
        # is busted by a much lower strike rate even if he is dismissed less often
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

    @staticmethod
    def _fmt_p(p_val):
        return "p < 0.001" if p_val < 0.001 else f"p = {p_val:.3f}"

    def _bat_secondaries(self, A, B, strata, out="out"):
        """Average, dot-ball and boundary rates beside a strike rate. `out` picks which dismissals count:
        "out" is every way of being out, "bout" only those a bowler is credited with (see
        _dismissals_on_faced_balls), which is the fair count when the claim is about a kind of bowling."""
        c_out = _Cmp(A, B, out, strata)
        c_rpb = _Cmp(A, B, "rpb", strata)
        c_dot = _Cmp(A, B, "isdot", strata)
        c_bnd = _Cmp(A, B, "bnd", strata)
        avg_a = c_rpb.a / c_out.a if c_out.a > 0 else None
        avg_b = c_rpb.b / c_out.b if c_out.b > 0 else None
        mets = [
            _metric("Average", avg_a, avg_b),
            _metric("Dot Ball %", 100 * c_dot.a, 100 * c_dot.b, "%"),
            _metric("Boundary %", 100 * c_bnd.a, 100 * c_bnd.b, "%"),
            _metric("Balls per Dismissal", 1 / c_out.a if c_out.a > 0 else None,
                    1 / c_out.b if c_out.b > 0 else None),
        ]
        return mets, c_out

    def _result(self, entities, hypothesis, verdict, confidence, headline, explanation, primary, secondary,
                statistics, chart, chart_label):
        return {
            "parsed_intent": {"claim_type": None, "entities": entities, "hypothesis": hypothesis},
            "verdict": verdict, "confidence": confidence, "headline": headline, "explanation": explanation,
            "primary_metric": primary, "secondary_metrics": secondary, "statistics": statistics,
            "comparison_chart": chart, "chart_metric_label": chart_label,
        }

    def _unsupported(self, claim_text: str, p: dict) -> dict:
        hint = ""
        for pid in p.get("unread_names", []):
            given, *_, surname = self._name(pid).split()
            hint += (f" If you meant the player {given} {surname}, write the first name too: '{surname.lower()}' "
                     "on its own is read as the everyday word.")
        return {
            "claim": claim_text,
            "parsed_intent": {"claim_type": "unsupported", "entities": {
                "player": self._name(p["players"][0]) if p["players"] else None,
                "bowling_type": p["bowling"][0] if p["bowling"] else None, "ground": p["ground"],
                "phase": p["phase"], "innings": p["innings"]}, "hypothesis": p["hypothesis"]},
            "verdict": "SMALL SAMPLE", "confidence": "Low",
            "headline": "This claim could not be matched to a testable pattern.",
            "explanation": ("Name a player, ground, bowling style, phase or era, e.g. 'Kohli struggles against "
                            "left-arm spin', 'Chepauk favours spinners' or 'Bumrah is the best death bowler'." + hint),
            "primary_metric": None, "secondary_metrics": [], "statistics": None, "comparison_chart": [],
            "chart_metric_label": None, "supported": False,
        }

    @staticmethod
    def _want(p: dict) -> int:
        return {"positive": 1, "negative": -1, "null": 0}.get(p["hypothesis"], 1)

    # ------------------------------------------------------------------ archetypes
    def _player_vs_type(self, p: dict) -> dict:
        pid = p["players"][0]
        b = p["bowling"][0]
        mine = self._scope(self.bat[self.bat.batter_id == pid], p)
        mine = mine[mine.bowling_type.isin(BOWLING_TYPES)]
        tgt = mine[self._bowl_mask(mine, b)]
        rest = mine[~self._bowl_mask(mine, b)]
        strata = ["phase"]
        c = _Cmp(tgt, rest, "rpb", strata)
        # a run-out says nothing about the bowling being faced, so only bowler-credited dismissals count here
        secs, c_out = self._bat_secondaries(tgt, rest, strata, out="bout")
        want = self._want(p)
        verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, want, sec=[(c_out.rel, c_out.p, -want)], units=c.units)
        name, lab = self._short(pid), self._bowl_label(b)
        where = " ".join(x for x in [f"in the {p['phase'].lower()} overs" if p["phase"] else "",
                                     f"at {p['ground'].split(',')[0]}" if p["ground"] else "",
                                     {1: "batting first", 2: "while chasing"}.get(p["innings"], "")] if x)
        league = self._scope(self.bat, p)
        league = league[self._bowl_mask(league, b)]
        lg_sr = 100 * league.rpb.mean() if len(league) else None
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} strikes at "
                    f"{100 * c.a:.1f} against {lab}{' ' + where if where else ''}, vs {100 * c.b:.1f} against other "
                    f"bowling ({c.n} balls).")
        expl = (f"Across {c.n} balls against {lab}{' ' + where if where else ''}, {name} scores at a strike rate of "
                f"{100 * c.a:.1f} with {int(tgt.bout.sum())} dismissals (run-outs not counted); against other bowling types in the same phases "
                f"the expected rate is {100 * c.b:.1f} (z = {c.z:.2f}, {self._fmt_p(c.p)}). "
                f"Dismissal rate is one every {1 / c_out.a:.0f} balls vs {1 / c_out.b:.0f} otherwise"
                if c_out.a > 0 and c_out.b > 0 else
                f"Across {c.n} balls against {lab}, {name} strikes at {100 * c.a:.1f} vs {100 * c.b:.1f} "
                f"(z = {c.z:.2f}, {self._fmt_p(c.p)}).")
        if lg_sr:
            expl += f"; the league as a whole strikes at {lg_sr:.1f} against {lab} in this split."
        chart = []
        overall = 100 * mine.rpb.mean() if len(mine) else None
        for bt in BOWLING_TYPES:
            g = mine[mine.bowling_type == bt]
            if len(g) >= 12:
                chart.append({"label": f"vs {bt}", "value": _r(100 * g.rpb.mean()), "baseline": _r(overall),
                              "sample": int(len(g)), "highlight": bool(bt == b or CATEGORY_OF[bt] == b)})
        return self._result(
            {"player": self._name(pid), "player_id": pid, "bowling_type": b, "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl,
            _metric("Strike Rate", 100 * c.a, 100 * c.b), secs,
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 100), chart, "Strike Rate")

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
        w = here.groupby("season").size()
        lg_here = lg[lg.venue_canonical == g].groupby("season").rpb.mean().reindex(w.index)
        lg_away = lg[lg.venue_canonical != g].groupby("season").rpb.mean().reindex(w.index)
        both = lg_here.notna() & lg_away.notna()
        ground_boost = (float((w * lg_here)[both].sum() / (w * lg_away)[both].sum() - 1)
                        if both.any() and (w * lg_away)[both].sum() > 0 else 0.0)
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
        return self._result(
            {"player": self._name(pid), "player_id": pid, "ground": g, "bowling_type": None},
            p["hypothesis"], verdict, conf, headline, expl,
            _metric("Strike Rate", 100 * c.a, 100 * c.b),
            secs + [_metric("Venue-adjusted SR edge", 100 * adj_rel, 0.0, "%"),
                    {"label": "Average edge", "actual": _r(100 * avg_rel), "baseline": 0.0,
                     "delta": _r(100 * avg_rel), "unit": "%"}],
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 100), chart, "Strike Rate")

    def _bowler_at_ground(self, p: dict) -> dict:
        p = self._as_bowler(p)
        pid = p["players"][0]
        g = p["ground"]
        mine = self._scope(self.bowl[self.bowl.bowler_id == pid], p, ground=False)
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
        return self._result(
            {"player": self._name(pid), "player_id": pid, "ground": g, "bowling_type": None, "innings": p["innings"]},
            p["hypothesis"], verdict, conf, headline, expl,
            _metric("Economy", econ(c.a), econ(c.b), nd=2),
            [_metric("Balls per Wicket", 1 / w.a if w.a > 0 else None, 1 / w.b if w.b > 0 else None)],
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 6), chart, "Economy (runs per over)")

    def _rank(self, df: pd.DataFrame, key: str, val: str, min_n: int, higher_better: bool, pid: str):
        """Rank on an era-adjusted rate: each ball minus that season's average, added back
        to the all-seasons average. Without it 'best ever' lists fill with 2024-26 players,
        because a death-overs strike rate of 180 was elite in 2012 and ordinary in 2025."""
        excess = df[val] - df.groupby("season")[val].transform("mean")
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
        c = _Cmp(mine, others, "rpb", ["season"])
        secs, c_out = self._bat_secondaries(mine, others, ["season"])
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
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} strikes at "
                    f"{100 * c.a:.1f} in the {ph.lower()} overs vs a league {100 * c.b:.1f} and {rank_txt}.")
        expl = (f"In {c.n} {ph.lower()}-over balls {name} scores at {100 * c.a:.1f}, against {100 * c.b:.1f} for all "
                f"other batters in the same phase and seasons (z = {c.z:.2f}, {self._fmt_p(c.p)}). By strike rate he "
                f"{rank_txt}." + rank_note)
        top = agg.head(8).copy()
        if pid not in top.index and pid in agg.index:
            top.loc[pid] = agg.loc[pid]
        chart = [{"label": self._short(i), "value": _r(100 * r.m), "baseline": _r(lg_all), "sample": int(r.n),
                  "highlight": i == pid} for i, r in top.iterrows()]
        return self._result(
            {"player": self._name(pid), "player_id": pid, "phase": ph, "bowling_type": None, "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Strike Rate", 100 * c.a, 100 * c.b),
            secs + [{"label": "Rank", "actual": rank, "baseline": len(agg), "delta": None, "unit": ""}],
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 100), chart, "Era-adjusted Strike Rate")

    def _bowler_in_phase(self, p: dict) -> dict:
        p = self._as_bowler(p)
        pid = p["players"][0]
        ph = p["phase"]
        when = f" when {self._BOWLING_INNINGS[p['innings']]}" if p["innings"] else ""
        scope = self._scope(self.bowl, p)
        mine = scope[scope.bowler_id == pid]
        others = scope[scope.bowler_id != pid]
        c = _Cmp(mine, others, "brun", ["season"])
        w = _Cmp(mine, others, "bwk", ["season"])
        dot = _Cmp(mine, others, "isdot", ["season"])
        want = self._want(p)
        econ_a, econ_b = 6 * c.a, 6 * c.b
        min_q = 300
        agg, rank = self._rank(scope, "bowler_id", "brun", min_q, False, pid)
        rank_note = ""
        verdict, conf = self._decide(c.n, MIN_BALLS, c.rel, c.p, -want, sec=[(w.rel, w.p, want)], units=c.units)
        if p["superlative"] and want:
            verdict, conf, rank_note = self._superlative(p, want, rank, agg.m, agg.se, pid, False, c.n, MIN_BALLS,
                                                         (verdict, conf))
        name = self._short(pid)
        rank_txt = (f"ranks #{rank} of {len(agg)} bowlers with {min_q}+ {ph.lower()} balls by era-adjusted economy"
                    if rank else "is not ranked (too few balls)")
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {name} concedes "
                    f"{econ_a:.2f} an over in the {ph.lower()} overs{when} vs a league {econ_b:.2f}, and {rank_txt}.")
        expl = (f"In {c.n} {ph.lower()}-over balls{when} {name} concedes {econ_a:.2f} runs an over and takes a "
                f"wicket every {1 / w.a:.0f} balls, against {econ_b:.2f} and every {1 / w.b:.0f} balls for other "
                f"bowlers in the same phase and seasons (z = {c.z:.2f}, {self._fmt_p(c.p)}). He {rank_txt}."
                if w.a > 0 else f"In {c.n} balls{when} {name} concedes {econ_a:.2f} vs {econ_b:.2f} "
                f"(z = {c.z:.2f}, {self._fmt_p(c.p)}).")
        expl += rank_note
        top = agg.head(8).copy()
        if pid not in top.index and pid in agg.index:
            top.loc[pid] = agg.loc[pid]
        lg_all = 6 * scope.brun.mean()
        chart = [{"label": self._short(i), "value": _r(6 * r.m, 2), "baseline": _r(lg_all, 2),
                  "sample": int(r.n), "highlight": i == pid} for i, r in top.iterrows()]
        return self._result(
            {"player": self._name(pid), "player_id": pid, "phase": ph, "bowling_type": None, "ground": p["ground"],
             "innings": p["innings"]},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Economy", econ_a, econ_b, nd=2),
            [_metric("Balls per Wicket", 1 / w.a if w.a > 0 else None, 1 / w.b if w.b > 0 else None),
             _metric("Dot Ball %", 100 * dot.a, 100 * dot.b, "%"),
             {"label": "Rank", "actual": rank, "baseline": len(agg), "delta": None, "unit": ""}],
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 6), chart, "Era-adjusted Economy")

    def _innings_split(self, p: dict) -> dict:
        pid = p["players"][0]
        # "Better when defending" and "better when bowling first" say which innings, not which skill: both are
        # as true of a batter. So those words alone do not make an all-rounder a bowler here; it takes a
        # bowling word of its own ("economy", "his bowling") or a record that is mostly bowling.
        own_words = re.sub(r"\b(defend\w*|(bowl|field)\w* (first|second))\b", " ", p["text"])
        if self._is_bowler(pid, {**p, "bowler_words": bool(BOWLER_WORDS.search(own_words))}):
            return self._bowler_innings_split(self._as_bowler(p))
        want_inn = p["innings"]
        mine = self._scope(self.bat[self.bat.batter_id == pid], p, innings=False)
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
        return self._result(
            {"player": self._name(pid), "player_id": pid, "innings": want_inn, "bowling_type": None,
             "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Runs per Innings", c.a, c.b),
            [_metric("Strike Rate", sr_a, sr_b), _metric("Average", avg_a, avg_b),
             _metric("Team Win %", 100 * won.get(want_inn, float("nan")),
                     100 * won.get(3 - want_inn, float("nan")), "%")],
            self._stat_block(c.n, "innings", c.z, c.p, c.a, c.se_a), chart, "Runs per Innings")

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
                f"are weighted to the same seasons and phases of the innings, which is the fair comparison "
                f"(z = {c.z:.2f}, {self._fmt_p(c.p)}). All other bowlers together concede {lg_a:.2f} {lab} and "
                f"{lg_b:.2f} {other}.")
        own = 6 * mine.brun.mean()
        chart = [{"label": self._BOWLING_INNINGS[i].capitalize(), "value": _r(6 * mine[mine.innings == i].brun.mean(), 2),
                  "baseline": _r(own, 2), "sample": int((mine.innings == i).sum()), "highlight": i == inn}
                 for i in (1, 2)]
        return self._result(
            {"player": self._name(pid), "player_id": pid, "innings": inn, "bowling_type": None, "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Economy", 6 * c.a, 6 * c.b, nd=2),
            [_metric("Balls per Wicket", 1 / w.a if w.a > 0 else None, 1 / w.b if w.b > 0 else None),
             _metric("League Economy", lg_a, lg_b, nd=2)],
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 6), chart, "Economy (runs per over)")

    def _batter_vs_bowler(self, p: dict) -> dict:
        a_id, b_id = p["players"][:2]
        # honour any phase / ground / innings the claim names ("...at the death", "...at Wankhede")
        bb = self._scope(self.bat, p)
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
                    f"{100 * c.a:.1f} against {wn} with {outs} dismissals in {c.n} balls, vs {100 * c.b:.1f} against "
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
             "bowling_type": btype, "ground": None},
            p["hypothesis"], verdict, conf, headline, expl, *self._h2h_metrics(about_outs, c, c_out, outs, h, pool),
            self._stat_block(c.n, "balls", *((c_out.z, c_out.p, c_out.a, c_out.se_a, 100) if about_outs else
                                             (c.z, c.p, c.a, c.se_a, 100))),
            chart, "Strike Rate by Season")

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
        if p["seasons"]:
            lo, hi = p["seasons"]
            m = m[(m.season >= lo) & (m.season <= hi)]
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
             "ci_low": _r(100 * ci_low), "ci_high": _r(100 * ci_high)}, chart, "Chase Win %")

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
            self._stat_block(c.n, "matches", c.z, c.p, c.a, c.se_a), chart, "Runs per Over")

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
             "ci_low": _r(100 * ci_low), "ci_high": _r(100 * ci_high)}, chart, "Toss Winner Win %")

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
        fav_cat = fav if fav in ("Pace", "Spin") else CATEGORY_OF[fav]
        scope = self._scope(self.bowl, p, ground=False, phase=True)
        scope = scope[scope.bowling_category.isin(["Pace", "Spin"])]
        here, rest = scope[scope.venue_canonical == g], scope[scope.venue_canonical != g]
        rest = rest[rest.season.isin(here.season.unique())]
        f_mask = lambda df: self._bowl_mask(df, fav)
        o_mask = lambda df: df.bowling_category != fav_cat if fav in ("Pace", "Spin") else ~self._bowl_mask(df, fav)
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
        verdict, conf = self._decide(n_used, 300, rel, pv, want, sec=[(wk_rel, wk_p, want)], units=units)
        gname = g.split(",")[0]
        lab = self._bowl_label(fav)
        share_here = len(fh) / max(len(here), 1)
        share_rest = len(fr) / max(len(rest), 1)
        econ = lambda x: 6 * x.brun.sum() / max(len(x), 1)
        gap_here, gap_rest = 6 * (like["fh"] - like["oh"]), 6 * (like["fr"] - like["or"])
        # the 95% range of the shift, off the same curve as its p-value, so it leaves out zero exactly
        # when p < 0.05
        half = 6 * float(student_t.isf(0.025, units - 1)) * se if units >= 2 and np.isfinite(se) else float("nan")
        if n_used:
            headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: like for like, {lab} "
                        f"goes for {6 * like['fh']:.2f} an over at {gname} vs {6 * like['oh']:.2f} for other styles "
                        f"(a gap of {gap_here:+.2f}); elsewhere the gap is {gap_rest:+.2f}.")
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
        chart = []
        for bt in BOWLING_TYPES:
            gh, gr = here[here.bowling_type == bt], rest[rest.bowling_type == bt]
            if len(gh) >= 60:
                chart.append({"label": bt, "value": _r(econ(gh), 2), "baseline": _r(econ(gr), 2),
                              "sample": int(len(gh)), "highlight": bool(bt == fav or CATEGORY_OF[bt] == fav)})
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
            chart, "Economy (runs per over)")

    def _hand_vs_type(self, p: dict) -> dict:
        hand = p["hand"]
        b = p["bowling"][0]
        other_hand = "Right-hand" if hand == "Left-hand" else "Left-hand"
        scope = self._scope(self.bat, p)
        scope = scope[scope.bowling_type.isin(BOWLING_TYPES)]
        tgt = scope[(scope.batter_hand == hand) & self._bowl_mask(scope, b)]
        base = scope[(scope.batter_hand == other_hand) & self._bowl_mask(scope, b)]
        c = _Cmp(tgt, base, "rpb", ["phase", "season"])
        secs, c_out = self._bat_secondaries(tgt, base, ["phase", "season"], out="bout")
        want = self._want(p)
        verdict, conf = self._decide(c.n, 500, c.rel, c.p, want, sec=[(c_out.rel, c_out.p, -want)], units=c.units)
        hl, lab = hand.lower().replace("-hand", "-handers"), self._bowl_label(b)
        ohl = other_hand.lower().replace("-hand", "-handers")
        headline = (f"{verdict.title() if verdict != 'SMALL SAMPLE' else 'Small sample'}: {hl} strike at "
                    f"{100 * c.a:.1f} against {lab} vs {100 * c.b:.1f} for {ohl} in the same phases and seasons.")
        expl = (f"Over {c.n:,} balls of {lab} to {hl}, the strike rate is {100 * c.a:.1f} with a dismissal every "
                f"{1 / c_out.a:.0f} balls; {ohl} facing the same style in matched phases and seasons strike at "
                f"{100 * c.b:.1f} and fall every {1 / c_out.b:.0f} balls (z = {c.z:.2f}, {self._fmt_p(c.p)}).")
        chart = []
        for bt in BOWLING_TYPES:
            a_ = scope[(scope.batter_hand == hand) & (scope.bowling_type == bt)]
            o_ = scope[(scope.batter_hand == other_hand) & (scope.bowling_type == bt)]
            if len(a_) >= 100:
                chart.append({"label": bt, "value": _r(100 * a_.rpb.mean()), "baseline": _r(100 * o_.rpb.mean()),
                              "sample": int(len(a_)), "highlight": bool(bt == b or CATEGORY_OF[bt] == b)})
        return self._result(
            {"player": None, "batting_hand": hand, "bowling_type": b, "ground": p["ground"]},
            p["hypothesis"], verdict, conf, headline, expl, _metric("Strike Rate", 100 * c.a, 100 * c.b), secs,
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 100), chart, f"Strike Rate ({hl} vs {ohl})")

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
        scope = self._scope(self.bat, p)
        scope = scope[scope.bowling_type.isin(BOWLING_TYPES) & scope.batter_hand.isin(hands)
                      & scope.non_striker_hand.isin(hands)]
        mixed = scope.batter_hand != scope.non_striker_hand
        allow = self._bowl_mask(scope, b) if b else pd.Series(True, index=scope.index)
        lr, same = scope[mixed & allow], scope[~mixed & allow]
        strata = ["phase", "season", "batter_hand"] + ([] if b in BOWLING_TYPES else ["bowling_type"])
        out = "bout" if b else "out"      # against a bowling style, a run-out says nothing about the bowling
        c_sr, c_dot = _Cmp(lr, same, "rpb", strata), _Cmp(lr, same, "isdot", strata)
        c_bnd, c_out = _Cmp(lr, same, "bnd", strata), _Cmp(lr, same, out, strata)
        if dots:      # fewer dot balls is the batting side's gain
            c, cmp_want, sec = c_dot, -want, [(c_sr.rel, c_sr.p, want)]
        else:
            c, cmp_want, sec = c_sr, want, [(c_dot.rel, c_dot.p, -want), (c_bnd.rel, c_bnd.p, want)]
        verdict, conf = self._decide(c.n, 500, c.rel, c.p, cmp_want, sec=sec, units=c.units)
        ll, rr = same[same.batter_hand == "Left-hand"], same[same.batter_hand == "Right-hand"]
        c_ll = _Cmp(ll, rr, "rpb", [s for s in strata if s != "batter_hand"])

        lab = self._bowl_label(b) if b else None
        lo, hi = p["seasons"] or (None, None)
        when = ("" if lo is None else f"in {lo}" if lo == hi else f"since {lo}" if hi >= 10_000
                else f"before {hi + 1}" if lo == 0 else f"in {lo}-{hi}")
        where = " ".join(x for x in [f"against {lab}" if b else "",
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
            expl += (f"A dismissal{' credited to the bowler' if b else ''} comes every {1 / c_out.a:.0f} balls "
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
                chart.append({"label": label, "value": _r(100 * g_lr[val].mean()),
                              "baseline": _r(100 * g_same[val].mean()), "sample": int(len(g_lr)),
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
        return self._result(
            {"player": None, "partnership": "Left-Right vs Same-Hand", "bowling_type": b, "ground": p["ground"],
             "metric": label},
            {1: "positive", -1: "negative", 0: "null"}[want], verdict, conf, headline, expl, primary, secs,
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 100), chart,
            f"{label} (Left-Right vs Same-Hand pairs)")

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
            chart, "Runs per Over")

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
            mp = mp[(mp.season >= lo) & (mp.season <= (hi or 10_000))]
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
            chart, label)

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
        found = [(_find(tail, nm), bt) for nm, bt in BOWLING_ALIASES if _find(tail, nm) >= 0]
        return min(found)[1] if found else None

    def _team_frame(self, p: dict) -> pd.DataFrame:
        """Decided matches (a winner, not a tie, no super over) with stage and era. A copy, never the cache."""
        m = self.matches
        m = m[m.winner.notna() & (m.result_type != "tie") & m.innings2_team.notna()
              & ~m.is_super_over.fillna(False).astype(bool)]
        if p["seasons"]:
            lo, hi = p["seasons"]
            m = m[(m.season >= lo) & (m.season <= hi)]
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
        scope = self._scope(self.bowl if bowler else self.bat, q, ground=False)
        mine = scope[scope["bowler_id" if bowler else "batter_id"] == pid]
        is_po = (lambda f: f.stage == "Final") if finals else (lambda f: f.playoff)
        po = mine[is_po(mine)]
        lg = mine[~mine.playoff & mine.season.isin(po.season.unique())]
        strata = ["season", "phase"]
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
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, scale), chart, label)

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
            self._count_stats(n, z, pv, lo, hi), chart, "Win %")

    # --- 15: franchises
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
            self._count_stats(n, z, pv, lo, hi), chart, f"{sa} Win %")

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
            self._count_stats(n, z, pv, lo, hi), chart, "Win %")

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
            self._count_stats(n, z, pv, lo, hi), chart, "Win %")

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
            self._count_stats(n, z, pv, lo, hi), chart, "Win %")

    # --- 16: pacing
    def _pacing(self, p: dict) -> dict:
        """How a batter scores at each stage of his innings, against other batters at the same stage.

        Early balls come mostly in the powerplay for openers and in the middle overs for the middle order,
        and scoring rates differ a lot between the two, so every comparison is matched on phase and season:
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
        strata = ["phase", "season"]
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
                    f"{100 * c.b:.1f} for other batters past the same mark in the same phases and seasons "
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
                    f"{100 * c.b:.1f} per 100 for other batters on their first {early_n} balls in the same phases and "
                    f"seasons (z = {c.z:.2f}, {self._fmt_p(c.p)}).")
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
                    f"their first {early_n} balls in the same phases and seasons (z = {c.z:.2f}, {self._fmt_p(c.p)}). "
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
                      "baseline": _r(100 * others.rpb.mean()) if len(others) else None, "sample": int(len(mine)),
                      "highlight": True}]
        return self._result(
            {"player": self._name(pid), "player_id": pid, "bowling_type": bt, "ground": p["ground"],
             "mode": "set" if set_mode else "early_dismissal" if out_mode else "early",
             "balls": set_k if set_mode else early_n},
            p["hypothesis"], verdict, conf, headline, expl, primary, secs,
            self._stat_block(c.n, "balls", c.z, c.p, c.a, c.se_a, 100), chart, "Strike Rate")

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
        strata = ["phase", "season"]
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
                f"{f(c_old.b)} for other players in the same phases and seasons ({g(c_old.a - c_old.b)}). From "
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
                cs = _Cmp(gs, others[others.season == s], val, ["phase"])
                chart.append({"label": str(int(s)), "value": _r(scale * cs.a, nd), "baseline": _r(scale * cs.b, nd),
                              "sample": int(cs.n), "highlight": bool(s >= split)})
        if not chart:
            chart = [{"label": "Career", "value": _r(scale * mine[val].mean(), nd) if len(mine) else None,
                      "baseline": None, "sample": int(len(mine)), "highlight": True}]
        return self._result(
            {"player": self._name(pid), "player_id": pid, "role": "bowling" if bowler else "batting",
             "bowling_type": bt, "ground": p["ground"], "seasons": [split, latest], "split_season": split},
            p["hypothesis"], verdict, conf, headline, expl, primary, secs,
            self._stat_block(c_new.n + c_old.n, "balls", z, pv, did, se, scale), chart, lab)
