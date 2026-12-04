"""Player metadata predicates and explicit scope checks shared by the Desk queries."""

import re

from .common import IMPACT_SUB_START


PACE_NOUN = (r"(?:pace(?:[- ]bowl(?:ers?|ing))?|pacers?|pacem[ae]n|seam(?:ers?|[- ]bowlers?)|quicks?|"
             r"(?:fast[- ]medium|medium[- ]fast|fast|medium)[- ]bowl(?:ers?|ing)|medium[- ]pac(?:e|ers?))")
_ARM = r"{arm}[- ]arm(?:ers?)?[- ]+"
_WRIST = r"wrist[- ]spin(?:ners?|ning)?"
_FINGER = r"finger[- ]spin(?:ners?|ning)?"
_OFF = r"(?:off[- ]?(?:spin(?:ners?|ning)?|breaks?)|offies?)"
_LEG = r"(?:leg[- ]?(?:spin(?:ners?|ning)?|breaks?)|leggies?)"
_SPIN = r"spin(?:ners?|ning|[- ]bowling)?"
BOWLING_GROUPS = {
    "Left-arm Spin": ("Left-arm Orthodox", "Left-arm Wrist-spin"),
    "Right-arm Spin": ("Off-spin", "Leg-spin"),
    "Wrist Spin": ("Leg-spin", "Left-arm Wrist-spin"),
    "Finger Spin": ("Off-spin", "Left-arm Orthodox"),
}
_BOWLING = {
    _ARM.format(arm="left") + rf"(?:{_WRIST}|wrist|chinaman|unorthodox|{_LEG})|chinaman(?: bowlers?)?|slc": "Left-arm Wrist-spin",
    _ARM.format(arm="left") + rf"(?:orthodox(?:[- ]{_SPIN})?|{_FINGER})|slow[- ]left[- ]arm(?:[- ]{_SPIN})?|sla": "Left-arm Orthodox",
    _ARM.format(arm="right") + rf"(?:{_WRIST}|{_LEG})|{_LEG}": "Leg-spin",
    _ARM.format(arm="right") + rf"(?:{_FINGER}|{_OFF})|{_OFF}": "Off-spin",
    _ARM.format(arm="left") + _SPIN: "Left-arm Spin",
    _ARM.format(arm="right") + _SPIN: "Right-arm Spin",
    _ARM.format(arm="left") + rf"(?:{PACE_NOUN}|fast|medium|seam)|left[- ]armers?": "Left-arm Pace",
    _ARM.format(arm="right") + rf"(?:{PACE_NOUN}|fast|medium|seam)|right[- ]armers?": "Right-arm Pace",
    _WRIST: "Wrist Spin",
    _FINGER: "Finger Spin",
    rf"{_SPIN}|slow[- ]bowlers?": "Spin",
    PACE_NOUN + r"|(?:(?<=against )|(?<=facing )|(?<=versus )|(?<=vs ))seam": "Pace",
}
_BOWLING_PATTERN = re.compile("(?<![\\w-])(?:" + "|".join(
    f"(?P<b{i}>{pattern})" for i, pattern in enumerate(_BOWLING)
) + r")(?![\w-])", re.I)
_BOWLING_LABELS = tuple(_BOWLING.values())


def bowling_mentions(text: str):
    """Return disjoint style mentions with offsets, preferring specific styles."""
    for match in _BOWLING_PATTERN.finditer(text):
        yield match, _BOWLING_LABELS[int(match.lastgroup[1:])]


_YEAR = r"20\d{2}"
_IMPACT = r"impact(?:[- ]+(?:player|sub(?:stitute)?))?"
_ERA_PATTERNS = (
    (rf"\b(?:pre[- ]{_IMPACT}(?: (?:rule|era))?|before (?:the )?{_IMPACT}(?: rule| era)?)\b", "pre_impact"),
    (rf"\b(?:(?:since|after|post[- ])\s*(?:the )?{_IMPACT}(?: rule| era)?|{_IMPACT}[- ]era)\b", "impact"),
    (r"\b(?:last|past|recent) (\d+|one|two|three|four|five) (?:ipl )?(?:seasons?|years?)\b", "relative"),
    (r"\b(this|current|latest|last|previous) (?:ipl )?season\b", "season"),
    (r"\b(20\d0)s\b", "decade"),
    (rf"\b({_YEAR})\s*(?:-|to|through|and)\s*({_YEAR})\b", "range"),
    (rf"\b(since|from|after|post[- ]?|before|pre[- ]?|until|till|through|up to)\s*(?:ipl )?({_YEAR})\b", "bound"),
    (rf"\b({_YEAR})(?:\s+onwards)?\b", "year"),
)
_ERA_PATTERNS = tuple((re.compile(pattern, re.I), kind) for pattern, kind in _ERA_PATTERNS)


def season_mentions(text: str, first: int, latest: int):
    """Resolve calendar bounds with the same Impact Player boundary as Grounds."""
    matches = []
    for pattern, kind in _ERA_PATTERNS:
        for match in pattern.finditer(text):
            if any(match.start() < end and start < match.end() for start, end, _, _ in matches):
                continue
            if kind == "pre_impact":
                bounds = None, IMPACT_SUB_START - 1
            elif kind == "impact":
                bounds = IMPACT_SUB_START, None
            elif kind == "relative":
                words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
                count = int(match[1]) if match[1].isdigit() else words[match[1]]
                bounds = (max(first, latest - count + 1), latest) if count else None
            elif kind == "season":
                year = latest - int(match[1] in {"last", "previous"})
                bounds = year, year
            elif kind == "decade":
                bounds = int(match[1]), int(match[1]) + 9
            elif kind == "range":
                bounds = tuple(map(int, match.groups()))
            elif kind == "bound":
                marker, year = match[1].strip("- "), int(match[2])
                if marker in {"until", "till", "through", "up to", "before", "pre"}:
                    bounds = None, year - int(marker in {"before", "pre"})
                else:
                    bounds = year + int(marker in {"after", "post"}), None
            else:
                year = int(match[1])
                bounds = year, None if match[0].endswith("onwards") else year
            matches.append((*match.span(), bounds, match[0]))
    return sorted(matches)


def named_archive_limit(text: str, *, entity_mask: str | None = None) -> tuple[str, str] | None:
    for pattern, reason in _CONDITIONS:
        if match := pattern.search(text if entity_mask is None else entity_mask):
            return text[match.start():match.end()], reason
    return None


def named_limit_outside_entities(text: str) -> tuple[str, str] | None:
    if named_archive_limit(text):
        from .entity_resolver import mask_entity_mentions

        return named_archive_limit(text, entity_mask=mask_entity_mentions(text))
    return None


PLAYER_STAT = re.compile(r"\b(?P<metric>(?:(?:batting|bowling|ball) )?strike[ -]rate|"
                         r"(?:batting |bowling )?averages?|economy)\b", re.I)
BATTING_AVERAGES = {"average", "averages", "batting average", "batting averages"}
BOWLING_STAT = re.compile(r"\b(?:economy|conced\w*|bowling)(?![\w-])", re.I)
OWN_STYLE = re.compile(r"\b(?:with|bowling)\s+(?:the\s+)?$", re.I)
FINISHER = re.compile(r"\bfinishers?\b", re.I)
PLAYER_RECORD = re.compile(r"\b(?:has|have|hits?|hit|scor(?:es?|ed)|takes?|took) (?:the )?most (?P<metric>sixes|runs|wickets)\b", re.I)
VENUE_COMPARISON = re.compile(
    r"\b(?:(?P<average>averages? (?:more|less|higher|lower)|(?:better|worse|higher|lower) (?:batting )?average)|"
    r"(?P<strike_rate>strikes? (?:faster|slower))|"
    r"(?P<economy>(?:has )?(?:an? )?(?:better|worse|lower|higher) economy))\s+at\b.*?\bthan (?:at )?", re.I
)
_TEAM_LOCATION = re.compile(r"\b(?:giv(?:e|es|ing)|gave)\s+away\b|\b(?P<location>at home|home|away)(?![\w-])", re.I)


def team_locations(text: str):
    return (match for match in _TEAM_LOCATION.finditer(text) if match["location"])


UNTESTABLE_PROSE = re.compile(
    r"\b(?:goat|murders?|king|unbeatable|rarely|slowly|picks?|master)\b|"
    r"\b(?:strikes?|strike[ -]rate|average|economy)\s+(?:is\s+)?(?:above|below|over|under)\s+\d", re.I
)


def missing_player_stat(text: str, entity_mask: str) -> bool:
    """Distinguish a missing named subject from an unavailable delivery filter."""
    if not (match := PLAYER_STAT.search(entity_mask)):
        return False
    prefix = _CLAIM_PHRASES[0].sub("", entity_mask[:match.start()]).strip()
    if "#" in prefix or not prefix:
        return False
    words = _RESIDUAL_WORD.findall(prefix.lower())
    if words and words[0] in {"player", "batter", "bowler"}:
        words = words[1:]
    return bool(words and words[0] not in _CLAIM_WORDS and words[0] not in _FILLER
                and not any(_QUALIFIER_NOUN.fullmatch(word) for word in words)
                and not re.search(r"\b(?:which|who|what|best|most|top)\b", text[:match.start()], re.I))


# Vocabulary for editorial claims and metric requests. Filter phrases are consumed separately.
_CLAIM_WORDS = set("""
a about across after all all-time also am an and any are aren't as at against away be because been before being
between both but by can can't cannot could did didn't do does doesn't don't during either enough even ever every facing
far for from had hasn't hadn't has have haven't having he he's her hers him his how i if in into is isn't it its
just me might much must neither never no none nor not of off often on one only or our over per please so some totally
such than that that's the their them then there these they this those through since to too truly under until
up upon us very versus vs v want was wasn't way we were weren't when where which while who who's what whether
will with within without won't would you your
ipl t20 cricket career history era eras season seasons year years phase phases innings over overs ground grounds
venue venues stadium stadiums team teams side sides franchise franchises player players match matches game games
ball balls delivery deliveries batter batters batsman batsmen hitter hitters bowler bowlers run runs wicket wickets
bat bats batting batters' batsmen's bowler's bowlers' spinners' bowl bowls bowled bowling wicketkeeper wicketkeepers
keeper keepers opener openers finisher finishers paradise nightmare batting-order count counts
chase chases chaser chasers chasing chased defend defends defending defended home away toss target playoffs playoff final finals
knockout knockouts first second win wins winning won loss losses lose loses losing lost league
strike strikes striking sr rate rates average averages averaging avg economy economical econ expensive rpo
score scores scored scorer scorers scoring totals total sixes fours boundary boundaries dot dots percent percentage
pct ratio dismiss dismissed dismisses dismissing dismissal dismissals concede concedes conceded conceding
hit hits hitting out gets get getting takes take taking taken took got wpa raa impact impactful mvp
more most less least best worst better worse higher highest lower lowest fewer fewest top leading rank ranked
ranks biggest smallest largest greatest deadliest weakest poorest fastest slowest fast slow great good bad
strong weak reliable consistent dangerous destructive deadly lethal effective elite poor hard harder tough easy easier
successful excellent aggressive attacking crucial key clutch pressure unplayable vulnerable devastating
struggle struggles struggled struggling dominate dominates dominated dominating destroy destroys destroyed excel excels
thrives thrive thrived loves love like likes favour favours favor favors outperform outperforms smash smashes fail
fails failed choking choke chokes choker chokers flop flops deliver delivers prefer prefers suffer suffers
upsets bunny nemesis number numbers wood kryptonite owns own evenly matched opposite
improve improves improved improving decline declines declined declining change changes changed evolve evolves evolved
inflate inflates inflated inflating increase increases increased increasing reduce reduces reduced reducing
makes make difference different myth overrated overblown no matter matters performs perform performed advantage
finish finishes finishing explore show find list look stats stat statistics record records splits split profile
compare compared comparing comparison matchup matchups ranking rankings leaderboard scorecards metric metrics
pair pairs pairing pairings partnership partnerships combination combinations combo combos duo duos together
disrupt disrupts disruption rotation rotate rotates same slot order specialist spell spells early late start
starts starter starters explodes explode explosive settle settles settled set sets setting
crease limit group sample legal right equal equally nearly generally big trouble mixed unsettle
""".split())
_CLAIM_PHRASES = tuple(re.compile(pattern, re.I) for pattern in (
    r"^\s*(?:stats[ -]?guru|fact[ -]?check(?:er)?|verify|matchup lab|dna studio)\b",
    r"\b(?:left[- /]right|right[- /]left|lhb ?[-/] ?rhb|rhb ?[-/] ?lhb|lefty[- ]righty|righty[- ]lefty|"
    r"mixed[- ]hand\w*|same[- ]hand\w*)\b",
    r"\b(?:high|low|free)[- ]scoring\b|\brun[- ]?fest\b|\b(?:match[- ]winner|big[- ]match)(?:es|s)?\b",
    r"\b(?:as if|yeah[, ]+right|sure[, ]+he|said no one ever|of course he)\b|/s(?:\s|$)",
    r"\b(?:scor(?:e[sd]?|ing)|bat(?:s|ting)?|strikes?) (?:fast(?:er|est)?|slow(?:er|est)?|quick(?:er|est|ly)?)\b",
    r"\b(?:fast(?:er|est)?|slow(?:er|est)?|quick(?:er|est)?) (?:scor(?:e[rs]*|ing)|batt?(?:er|ing)|start(?:er|s|ing)?)\b",
    r"\b(?:batting|bowling|batter|bowler)[- ]friendly\b|\b(?:top|middle|lower) order\b",
    r"\b(?:at least|minimum(?: of)?|min|with)\s+\d+\s+(?:legal\s+)?(?:balls|deliveries|innings)\b",
    r"\b\d+\s*\+\s*(?:balls|deliveries|innings)\b|^\s*top\s+\d+\b|\b(?:no\.?\s*1|number one)\b|(?<!\w)#1\b",
    r"\b(?:bat(?:ting)?|bowl(?:ing)?|field(?:ing)?) (?:first|second)\b|\b(?:innings [12]|(?:1st|2nd) innings)\b",
    r"\b(?:head to head|h2h|strike[- ]rates?|dot[- ]balls?|wicket[- ]takers?|run[- ]scorers?|onwards)\b",
    r"\b(?:against the run of play|against (?:all|the) odds|against the grain|crunch (?:games|matches))\b",
    r"\b(?:slows? down|(?:after|first) (?:\d+|five|ten|fifteen|twenty|thirty) balls)\b",
))
_FILLER = set("always actually really ever clearly typically generally usually often just still consistently".split())
DECORATIVE_WORDS = re.compile(r"\b(?:" + "|".join(sorted(_FILLER)) + r")\b")
_RESIDUAL_WORD = re.compile(r"[\w]+(?:[-'][\w]+)*|\d+", re.UNICODE)
_TIME_UNKNOWN = re.compile(
    r"\b(?:recently|nowadays|lately|of late|these days|recent (?:seasons?|years?)|"
    r"(?:this|last|previous) year|(?:last|past) (?:few|several) (?:seasons?|years?)|"
    r"(?:in|during|since|after|before|across) (?:the )?[^,.!?]{1,42}? era)\b", re.I
)
_CLAIM_CONTEXT = re.compile(
    r"\b(?:in|during|on|under|with|since|before|after|from)\s+"
    r"(?:[\w'-]+\s+){0,5}(?:wins?|losses|rain|humidity|altitude|dew|"
    r"pitches?|surfaces?|tracks?|conditions?|night games?|day games?|"
    r"day matches|night matches|league stage|qualifiers?|eliminators?)\b",
    re.I,
)


def unresolved_context(text: str, masked: str) -> tuple[str, str] | None:
    """Check contexts that can consist entirely of otherwise accepted words."""
    if match := _TIME_UNKNOWN.search(masked):
        return text[match.start():match.end()].strip(), "that period is not defined in the IPL archive"
    if match := _CLAIM_CONTEXT.search(masked):
        return text[match.start():match.end()].strip(), "that match condition cannot be applied to this test"
    return None

ROLE_VALUES = {
    "All-rounders": ("Allrounder", "Bowling Allrounder", "Batting Allrounder"),
    "Specialist bowlers": ("Bowler",),
    "Part-timers": ("Batter", "Opening Batter", "Top order Batter", "Middle order Batter",
                    "Wicketkeeper", "Wicketkeeper Batter"),
    "Wicketkeepers": ("Wicketkeeper", "Wicketkeeper Batter"),
}

_ROLE_WORDS = {
    "All-rounders": r"all[- ]?rounders?",
    "Specialist bowlers": r"(?:specialist|frontline|pure)[- ]bowlers?",
    "Part-timers": r"part[- ]timers?|(?:part[- ]time|occasional)[- ]bowlers?",
    "Wicketkeepers": r"wicket[- ]?keepers?|keepers?|wks?",
}
_COUNTRY_WORDS = {
    "Indian": r"indians?|domestic",
    "Overseas": r"overseas|foreign",
    "Australia": r"australian(?:s)?",
    "England": r"english",
    "South Africa": r"south african(?:s)?",
    "West Indies": r"west indian(?:s)?|west indies",
    "Afghanistan": r"afghans?",
    "Sri Lanka": r"sri lankan(?:s)?",
    "New Zealand": r"new zealand(?:ers?)?|kiwis?",
    "Bangladesh": r"bangladeshi(?:s)?",
    "Pakistan": r"pakistani(?:s)?",
    "Ireland": r"irish",
    "Zimbabwe": r"zimbabwean(?:s)?",
    "Namibia": r"namibian(?:s)?",
    "Nepal": r"nepali(?:s)?|nepalese",
    "Netherlands": r"dutch",
    "United States of America": r"americans?|(?:u\.?s\.?a|united states(?: of america)?)",
}
_METADATA = {
    kind: re.compile(r"(?<![\w-])(?:" + "|".join(f"(?P<f{i}>{pattern})" for i, pattern in enumerate(words.values()))
                     + r")(?![\w-])", re.I)
    for kind, words in (("role", _ROLE_WORDS), ("country", _COUNTRY_WORDS))
}
PLAYER_FILTER_COLUMNS = {f"{side}_{kind}": source for side in ("batter", "bowler")
                         for kind, source in (("role", "playing_role"), ("country", "country"))}
FILTER_LABELS = {"playing_role": tuple(_ROLE_WORDS), "country": tuple(_COUNTRY_WORDS)}

MATCHUP = re.compile(r"(?<![\w-])(?:against|versus|vs\.?|facing|off(?![- ]?(?:spin|break)))(?![\w-])\s+", re.I)
_SCOPE_BREAK = re.compile(r"\b(?:against|versus|vs\.?|facing|off(?![- ]?(?:spin|break))|at|in|during|on|while|when|with|under|"
                          r"than|as|since|before|after|from|for|but|because|if|minimum|min)\b|[?!;,]", re.I)
_SIDE_WORD = re.compile(r"\b(bowlers?|spinners?|pacers?|seamers?|batters?|batsm[ae]n|hitters?)\b", re.I)


def player_filters(text: str, *, bowler_subject: bool = False) -> tuple[dict, list[tuple[int, int]], str | None]:
    """Assign a role or country to the striker or bowler using its local clause."""
    filters, spans = {}, []
    for kind, words in (("role", _ROLE_WORDS), ("country", _COUNTRY_WORDS)):
        labels = tuple(words)
        for match in _METADATA[kind].finditer(text):
            label = labels[int(match.lastgroup[1:])]
            previous = list(_SCOPE_BREAK.finditer(text, 0, match.start()))
            marker = previous[-1][0].casefold().rstrip(".") if previous else ""
            opponent = marker in {"against", "versus", "vs", "facing", "off"}
            tail = text[match.end():]
            boundary = _SCOPE_BREAK.search(tail)
            nearby = tail[:boundary.start()] if boundary else tail
            noun = _SIDE_WORD.search(nearby)
            if label in {"Specialist bowlers", "Part-timers"}:
                bowler = True
            elif label == "Wicketkeepers":
                bowler = False
            elif noun:
                bowler = not noun[0].casefold().startswith(("bat", "hit"))
            elif re.match(r"\s*(?:wicket[- ]?keepers?|keepers?|wks?)\b", nearby, re.I):
                bowler = False
            else:
                bowler = bowler_subject != opponent
            key = f"{'bowler' if bowler else 'batter'}_{kind}"
            if key in filters and filters[key] != label:
                return filters, spans, match[0]
            filters[key] = label
            spans.append(match.span())
    return filters, spans, None


def metadata_predicate(kind: str, label: str) -> tuple[str, tuple[str, ...]]:
    """Return the comparison and archive values used by both pandas and SQL."""
    if kind.endswith("_role"):
        return "in", ROLE_VALUES[label]
    if label == "Overseas":
        return "outside", ("India",)
    return "in", ("India" if label == "Indian" else label,)


_CONDITIONS = (
    (r"\b(?:(?:lofted[- ]+)?(?:helicopter|flick|chip|pull|hook|scoop|ramp|paddle|switch[- ]hit|reverse[- ]hit)[- ]shots?|"
     r"(?:lofted[- ]+)?(?:(?:straight|cover|square|on|off)[- ]drives?)|paddle[- ]sweeps?|dilscoops?|"
     r"switch[- ]hits?|open[- ]stance|(?:leg[- ]glance|upper[- ]cut|late[- ]cut|square[- ]cut)s?)\b",
     "shot type is not recorded in the IPL archive"),
    (r"\b(?:quicker[- ](?:ones?|balls?|deliveries)|toe[- ]crushers?|change[- ]ups?|hard[- ]lengths?|"
     r"away[- ]swingers?|wobble[- ]seam|bumpers?|slower[- ]bouncers?|back[- ]of[- ]the[- ]hand|yorker[- ]lengths?)\b",
     "delivery line, length and variation are not in the IPL archive"),
    (r"\b(?:cross[- ]seamers?|scrambled[- ]seam|nip[- ]backers?|zooters?|jaffas?|moonballs?|"
     r"tossing it up|split[- ]finger grips?)\b", "delivery line, length and variation are not in the IPL archive"),
    (r"\b(?:front[- ]foot|back[- ]foot|inside[- ]edges?|outside[- ]edges?|free[- ]hits?|no[- ]balls?|"
     r"direct[- ]hits?|run[- ]outs?|stumpings?)\b", "the Desk cannot apply this delivery event filter"),
    (r"\bmystery[- ]spin(?:ners?|ning)?\b", "mystery spin is not classified in the IPL archive"),
    (r"\b(?:as (?:the |an? )?(?:captain|impact[- ]sub(?:stitute)?)|while captaining|on debut|in (?:his|her|their) debut season)\b",
     "the Desk cannot apply this player-career filter"),
    (r"\b(?:\d{2,3}\s*\+?\s*(?:km\s*/\s*h|kph|kmph|mph)\b(?:\s+bowlers?)?|"
     r"(?:km\s*/\s*h|kph|kmph|mph|"
     r"(?<!scoring )(?<!run-up )(?:(?:ball|bowling)[- ])?speeds?|velocity|express pace)\b)",
     "ball speed is not in the IPL archive"),
    (r"\b(?:(?:with|under|in) (?:the )?)?dew(?:[- ]affected(?: (?:games?|matches?|innings))?)?\b",
     "dew is not recorded in the IPL archive"),
    (r"\b(?:uncapped|capped)(?:\s+(?:players?|bowlers?|batters?|spinners?|pacers?))?\b", "cap status is not in the IPL archive"),
    (r"\bsuper[- ]overs?\b", "the Desk uses regulation IPL deliveries"),
    (r"\b(?:last (?:four|4) overs|(?:the )?(?:first|last|final|penultimate|second|third|fourth|fifth|sixth|"
     r"seventh|eighth|ninth|tenth|eleventh|twelfth|(?:thir|four|fif|six|seven|eigh|nine)teenth|twentieth) over|"
     r"(?:the )?\d{1,2}(?:st|nd|rd|th) over|overs?\s+(?:no\.?\s*)?\d{1,2}(?:\s*[-–]\s*\d{1,2})?"
     r"(?!\s+(?:balls|deliveries|seasons|years|matches|games|runs|wickets|innings|percent)\b))\b",
     "the Desk can apply a batting phase, such as the death overs"),
    (r"\b(?:(?:day|night|afternoon|evening)[- ](?:games?|matches?)|day[-/]night (?:games?|matches?)|under (?:the )?(?:flood)?lights)\b",
     "time-of-day conditions are not available in the IPL archive"),
    (r"\b(?:knuckle[- ]?balls?|slower[- ](?:balls?|ones?|deliver(?:y|ies))|(?:(?:off|leg)[- ]?)?cutters?|"
     r"googl(?:y|ies)|wrong[- ’']uns?|doosras?|carrom[- ]balls?|flippers?|sliders?|top[- ]?spinners?|"
     r"arm[- ]balls?|(?:in|out)[- ]?swing(?:ers?|ing)?|reverse[- ]swing(?:ing)?|swinging|seam[- ]movement|"
     r"(?:wide[- ])?yorkers?|bouncers?|short[- ](?:balls?|pitched(?:[- ](?:balls?|deliveries))?)|"
     r"full[- ]toss(?:es)?|beamers?|(?:length|slot)[- ](?:balls?|deliver(?:y|ies))|good[- ]length|back[- ]of[- ](?:a[- ])?length|"
     r"half[- ](?:trackers?|volleys?)|(?:over|a?round)[- ]the[- ]wicket|"
     r"(?:outside|wide of|down) (?:the )?(?:(?:off|leg|middle)(?: stumps?)?|tramlines?)|"
     r"on (?:the )?(?:off|leg|middle) stumps?|"
     r"(?:off|leg|middle)[- ]stump line|(?:line and length|pitching outside leg))\b",
     "delivery line, length and variation are not in the IPL archive"),
    (r"\b(?:(?:with (?:the |a )?)?(?:new|old|hard|wet|soft|shiny|scuffed)[- ]balls?)\b",
     "ball condition is not recorded in the IPL archive"),
    (r"\b(?:(?:wet|dry|dusty|green|slow|flat|seaming|turning|two[- ]paced|damp)[- ](?:pitches?|tracks?|surfaces?)|"
     r"green[- ]tops?|rank[- ]turners?|dust[- ]?bowls?|rain[- ](?:affected|delays?|interruptions?)|"
     r"(?:in|under|after|during|with) (?:the )?rain|humidity|humid conditions|"
     r"overcast(?: conditions)?|cloud cover|windy conditions)\b",
     "pitch conditions are not recorded in the IPL archive"),
    (r"\b(?:wagon[- ]wheels?|pitch[- ]maps?|hawk[- ]?eye|ball[- ](?:tracking|trajectory)|"
     r"release[- ](?:height|point|angle)|spin[- ]rate|bounce[- ]height|drs|umpires?[’']s? call)\b",
     "ball tracking and review data are not in the IPL archive"),
    (r"\b(?:(?:pull|hook|cut|ramp|scoop|switch hit)[- ]shots?|(?:reverse[- ])?sweeps?|"
     r"slog[- ]sweeps?|scoops?|ramps?|(?:cover|straight|off|on|square)[- ]drives?|late[- ]cuts?|upper[- ]cuts?|"
     r"(?:on|from|with) (?:the )?(?:pulls?|hooks?))\b",
     "shot type is not recorded in the IPL archive"),
    (r"\b(?:(?:(?:first|second|third|leg|at|to|through|in|caught at) )?(?:slips?(?! (?:to|into|down)\b)|gully)|"
     r"third[- ](?:man|person)|(?:fine|square|short|long)[- ]leg|deep[- ](?:mid[- ]?wicket|cover|point|square)|"
     r"mid[- ]?wicket|mid[- ](?:on|off)|long[- ](?:on|off)|(?:backward|silly|cover)[- ]point|"
     r"extra[- ]cover|silly[- ](?:mid[- ]?on|mid[- ]?off)|(?:at|to|through) (?:point|cover)|"
     r"(?:after (?:a |the )?)?dropped[- ]catch(?:es)?|field[- ]spread|catch[- ](?:position|location))\b",
     "fielding positions and chances are not recorded in the IPL archive"),
)
_CONDITIONS = tuple((re.compile(r"(?<![\w-])(?:" + pattern + r")(?![\w-])", re.I), reason) for pattern, reason in _CONDITIONS)
_IDIOMS = re.compile(r"^(?:the run of play|all odds|the odds|the grain|type)\b")
_MATCHUP_RESUME = re.compile(r"\b(?:has|have|had|is|are|was|were|improv\w*|declin\w*|chang\w*)\b", re.I)
_VENUE = re.compile(r"\b(?i:at)\s+(?:(?i:the)\s+)?(?P<place>[A-Z][\w'’.-]*(?:\s+(?:[A-Z][\w'’.-]*|of|and))*)")


def matchup_clauses(text: str):
    for marker in MATCHUP.finditer(text):
        start = marker.end()
        boundary = _SCOPE_BREAK.search(text, start)
        end = boundary.start() if boundary else len(text)
        if resumed := _MATCHUP_RESUME.search(text, start + 1, end):
            end = resumed.start()
        if not text[start:end].strip(" ."):
            continue
        yield marker, start, end


def unsupported_scope(raw: str, text: str, masked: str, grounds: list,
                      conflict: str | None = None) -> tuple[str, str] | None:
    """Check each matchup target against the text actually consumed by the parser."""
    if conflict:
        return conflict, "the Desk can apply only one role and one nationality per side of a matchup"

    for marker, start, end in matchup_clauses(text):
        target = text[start:end].strip(" .")
        if _IDIOMS.match(target):
            continue
        if marker[0].strip() == "off" and (
            re.search(r"\b(?:take[sn]?|took|taking|kick\w*|fall\w*|fell|drop\w*|dropped|start\w*|come[sn]?|came|hit\w* it)\s*$", text[:marker.start()])
            or re.match(r"(?:\d|to a (?:fast|slow) start\b|the mark\b|the field\b|his pads\b)", target)
            or re.match(r"spin(?:ners?|ning)?\b", target) and "#" in masked[marker.start():start]
        ):
            continue
        scope = masked[start:end]
        compound = re.search(r"#+\s+(?:and|or)\s+(?![# ])", scope)
        residual = detect_residual_unsupported_qualifier(text[start:end], scope) if compound or "#" not in scope else None
        if residual and compound:
            target = target[:target.index(residual[0]) + len(residual[0])]
        elif residual:
            target = residual[0]
        if "#" not in scope or compound and residual:
            written = re.search(r"\s+".join(map(re.escape, target.split())), raw, re.I)
            if written:
                target = written[0]
            return target, "that matchup filter is not available in the IPL archive"

    # Preserve proper-name casing when reporting venues. A recognized ground elsewhere in the
    # sentence cannot license a second, unknown location.
    for match in _VENUE.finditer(raw):
        place = match["place"].strip(". ")
        normalized = place.lower().replace("’", "'")
        boundary = _SCOPE_BREAK.search(normalized)
        if boundary:
            place, normalized = place[:boundary.start()].strip(), normalized[:boundary.start()].strip()
        if not normalized or re.match(r"(?:death|crease|power(?: )?play|dusk|night|noon|ipl|least|most|home|first|last|"
                                      r"start|end|number|full strength)\b", normalized):
            continue
        # Limit the check to the clause after "at", rather than looking for a venue anywhere.
        if not any(start <= match.start("place") < end for _, start, end in grounds):
            return place, "that venue is not in the IPL archive"
    return None


_QUALIFIER_NOUN = re.compile(r"(?:balls?|deliver(?:y|ies)|games?|matches?|innings|overs?|"
                             r"bowlers?|batters?|players?|spinners?|pacers?|seamers?|quicks?)", re.I)
_QUALIFIER_CONNECTOR = {"a", "an", "the", "in", "of", "and", "or"}


def mask_phrases(text: str, patterns) -> str:
    for pattern in patterns:
        text = re.sub(pattern, lambda match: "#" * len(match[0]), text)
    return text


def mask_delivery_filters(entity_mask: str, first: int, latest: int, *, extra_patterns=()) -> str:
    """Consume shared IPL filter grammar when no Desk parser is needed."""
    from .claim_verifier import PHASE_ALIASES, PLAYOFF_WORDS

    masked = entity_mask.lower().translate(str.maketrans("–—−’", "---'"))
    spans = [match.span() for match, _ in bowling_mentions(masked)]
    spans.extend((start, end) for start, end, _, _ in season_mentions(masked, first, latest))
    spans.extend(player_filters(masked)[1])
    for start, end in spans:
        masked = masked[:start] + "#" * (end - start) + masked[end:]
    phases = sorted((re.escape(alias) for alias, _ in PHASE_ALIASES), key=len, reverse=True)
    return mask_phrases(masked, (
        r"(?<![\w-])(?:" + "|".join(phases) + r"|middle(?! order\b))(?![\w-])", PLAYOFF_WORDS,
        r"\b(?:left[- ]?hand(?:ed|ers?)?|right[- ]?hand(?:ed|ers?)?|lefties|righties|lhb|rhb|southpaws?)\b",
        r"\b(?:bowl(?:ing)?|field(?:ing)?|bat(?:ting)?) (?:first|second)\b",
        *extra_patterns,
    ))


def detect_residual_unsupported_qualifier(text: str, parsed_context: str, *,
                                          entity_mask: str | None = None, extra_patterns=()) -> tuple[str, str] | None:
    """Check every token left after the caller masks its entity and filter matches.

    Both masks are aligned with text. The entity-only mask keeps named limits visible
    when a qualifier overlaps a filter, such as 'mystery spin'.
    """
    if entity_mask is not None and (problem := named_archive_limit(text, entity_mask=entity_mask)):
        return problem
    masked = mask_phrases(parsed_context.lower().replace("’", "'"), (*extra_patterns, *_CLAIM_PHRASES))
    words = list(_RESIDUAL_WORD.finditer(masked))
    unknown = [word[0] not in _CLAIM_WORDS and word[0] not in _FILLER for word in words]
    for i, word in enumerate(words):
        if not unknown[i]:
            continue
        end = word.end()
        pending = end
        for j, following in enumerate(words[i + 1:], i + 1):
            if not masked[pending:following.start()].isspace():
                break
            pending = following.end()
            if unknown[j] or _QUALIFIER_NOUN.fullmatch(following[0]):
                end = pending
            elif following[0] not in _QUALIFIER_CONNECTOR:
                break
        return text[word.start():end], "that qualifier cannot be applied to this IPL query"
    return None


def applied_filter_chips(entities: dict) -> list[dict[str, str]]:
    chips = []
    if entities.get("openers"):
        chips.append({"label": "Batting order", "value": "Openers"})
    for key, label in (
        ("batter_role", "Filter"), ("bowler_role", "Filter"),
        ("batter_country", "Nationality"), ("bowler_country", "Nationality"),
        ("phase", "Phase"), ("bowling_type", "Bowling"), ("ground", "Ground"),
        ("comparison_ground", "Compared with"), ("team_location", "Venue scope"),
        ("batter_hand", "Batting hand"), ("stage", "Stage"), ("team", "Team"),
        ("opposition", "Against"), ("opponent_name", "Against"), ("compared_with", "Compared with"),
    ):
        if value := entities.get(key):
            opposite = {"batter_role": "bowler_role", "bowler_role": "batter_role",
                        "batter_country": "bowler_country", "bowler_country": "batter_country"}.get(key)
            if opposite and entities.get(opposite):
                label = f"{key.split('_')[0].title()} {label.lower()}"
            chips.append(dict(label=label, value=value.title() if key == "stage" else value))
    if innings := entities.get("innings"):
        chips.append(dict(label="Innings", value="First" if innings == 1 else "Second"))
    if seasons := entities.get("seasons"):
        start, stop = seasons
        value = (str(start) if start == stop else f"Through {stop}" if not start else
                 f"Since {start}" if stop is None or stop >= 10_000 else f"{start}–{stop}")
        chips.append(dict(label="Seasons", value=value))
    return chips
