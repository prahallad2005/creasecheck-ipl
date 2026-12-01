# CreaseCheck

Check the numbers behind what IPL commentators say.

CreaseCheck is every IPL ball from 2008 to 2026 in one cleaned directory, a search tool over it, and a set of models that test a claim like *"Kohli struggles against left-arm spin"* against the data and tell you whether it holds.

- **1,243 matches, 295,732 deliveries, 809 players, 36 grounds**, built from [Cricsheet](https://cricsheet.org/) ball-by-ball data.
- Every delivery is tagged with the bowler's style (right-arm pace, leg-spin, ...) and the batter's hand; only 8 deliveries have an unknown bowling style.
- Team renames (Delhi Daredevils → Delhi Capitals) and ground renames (Feroz Shah Kotla → Arun Jaitley Stadium) are merged, so a player's record at a ground is one row, not three.

## What you can ask it

Type a claim in plain English. Nicknames work (*VK*, *MSD*, *SKY*, *Chepauk*, *Kotla*, *leggie*).

| Claim | Verdict | What the data says |
|---|---|---|
| Rajiv Gandhi Stadium favours pace bowlers | **Confirmed** | In the same season and phase, pace goes for 8.29 an over there vs 8.33 for other styles; at other grounds pace costs 0.61 more, so the ground is worth 0.64 runs an over to pace |
| The Chinnaswamy is a high-scoring ground | **Confirmed** | 8.89 runs an over vs 8.42 at other grounds in the same seasons (103 matches) |
| Left-handers struggle against off-spin | **Confirmed** | Strike rate 117.4 vs 125.7 for right-handers in the same phases and seasons |
| Kohli struggles against left-arm spin | **Partially true** | Strike rate 115.9 vs 134.5 against other bowling, but he is not dismissed more often |
| Bumrah is the best death bowler | **Partially true** | 8.19 an over at the death vs a league 10.12; ranks #2 of 68, not #1 |
| Kohli struggles against right-arm pace | **Busted** | Strike rate 141.0 vs 131.1 against other bowling |
| Suryakumar Yadav dominates spin | **Busted** | Strike rate 134.1 against spin vs 159.3 against other bowling in the same phases |
| Rohit Sharma is weak against left-arm pace | **Unproven** | 131.7 vs 137.9 over 605 balls: a gap that size shows up by chance too often to call |
| Chepauk is a spinners' paradise | **Unproven** | As bowled, spin goes for 7.30 an over there vs 8.52 for other styles. In the same season and phase the gap is 0.70, and it is 0.50 at other grounds: the extra 0.20 could be chance |
| Winning the toss is a big advantage at the Wankhede | **Unproven** | Toss winners won 68 of 131 (51.9%): cannot be told apart from a coin flip |
| MS Dhoni is the most clutch finisher | **Unproven** | +0.71 wins added in high-pressure moments (#31 of 208 batters, vs −1.75 for an average batter over 234 matches), with a 95% interval of −4.20 to +5.63 that still reaches the top tenth |

### The five verdicts

| Verdict | Meaning |
|---|---|
| **Confirmed** | The gap is in the claimed direction, at least 5% in size, and too large to be chance (p < 0.05) |
| **Partially true** | Points the claimed way but is smaller or narrower than claimed, or one measure supports it and another does not |
| **Busted** | The data points the other way, or the sample is large enough to rule out a gap of even 5% |
| **Unproven** | Enough balls to judge, but the gap could be noise either way. "We cannot tell" is not "it is false" |
| **Small sample** | Too few balls or matches to say anything |

Every answer shows the actual number, the baseline it was compared against, the sample size, the p-value (how often a gap this big appears by chance) and a 95% interval, so you can disagree with the verdict and still use the numbers.

Baselines are matched, not raw. "Struggles against spin" is compared within the same phases, because spin is mostly bowled in the middle overs where everyone scores slower. "Loves the Chinnaswamy" is compared within the same seasons, because IPL scoring has risen from 7.9 runs an over in 2008-12 to 9.5 in 2023-26. "Favours spinners" is compared inside the same season and phase, and then against the same spin-to-pace gap at other grounds: spin is cheaper than pace almost everywhere because of when it is bowled, so a ground only favours it if the gap there is wider than usual. A bowler's economy is runs per legal ball, for the bowler and for the league alike: a wide or no-ball costs runs but is not counted as a ball.

### How sure is sure

- **Matches, not balls, are the unit of evidence.** Thirty balls on one evening share a pitch, the dew and the batter's form that day, so they are not thirty separate pieces of evidence. The error bars are worked out across matches. Counting every ball as independent would make them too narrow: by 10-20% for one player's record and by 50-90% for a whole-ground comparison, measured on this data. The test suite checks these error bars against a match bootstrap (whole matches re-drawn at random 1,000 times, the comparison redone each time). A test fails if the two differ by more than 15%; for the pace-and-spin gap at the 15 busiest grounds they were within 7% of each other.
- **A count of wins is counted in whole matches.** Toss and chasing claims rest on how many matches a side won, sometimes out of as few as 15. The usual bell-curve shortcut makes such a count look rarer than it is (10 toss wins in 15 read as a 1-in-5 fluke when the exact figure is nearer 1 in 3), so half a match is taken off the gap first, the standard continuity correction. At a ground where the toss does nothing, "the toss helps here" comes back Confirmed about 2% of the time and Partially true 3-7% of the time, whether the ground has 15 matches or 130.
- **"The best" needs a clear lead.** Whoever sits #1 of 128 in a table may be there partly by luck. "X is the best" is Confirmed only when X tops the table and is ahead of every rival by more than luck explains. Top of the table without that lead, or in the top tenth, is Partially true. It is Busted only when some rival is ahead by more than luck could explain across that many comparisons; otherwise it is Unproven.
- **"Not the best" and "the worst" are separate claims.** "X is not the best" is Confirmed when some rival is clearly ahead and Busted only when X is a clear #1, so it can never get the same verdict as "X is the best" by accident. "The worst" and "the most expensive" ask the same questions from the bottom of the table, and a player the data says is not even worse than average is never left as a possible "worst".
- **"No difference" has to be shown.** "The toss makes no difference here" is Confirmed only when the data can rule out a meaningful gap either way. Failing to find a gap in a small sample is Unproven.
- **"Clutch" and "chokes" are read in the direction claimed, and judged per match.** A career total grows with matches played, so the test is the player's average high-pressure contribution per match against the average qualified player's, using how much that player's own contribution swings from match to match. "Clutch" is Confirmed only when the player is clearly above average and sits in the top tenth of the field; clearly above average but short of the top tenth is Partially true. The top tenth is measured after taking luck out of the table, because a raw table's extremes are partly lucky players. "The most clutch" is a ranking claim and is read off career totals with the "needs a clear lead" rule above. The test leans slightly against batters. It uses the bell-curve shortcut, which assumes a player's good and bad nights are equally large, and a batter's are not: many small losses when he is out cheaply, a few big wins. Measured by re-drawing each player's matches, a batter with nothing special about him is called below average 4.4% of the time and above average 2.0% of the time, where an even test would give 2.5% each; for bowlers it is 3.0% each way. So "chokes" about a batter is flagged a little too easily and "clutch" a little too rarely.
- **A batter's two innings are compared on runs and on getting out.** A won chase ends the innings early, so "better when chasing" is read on runs per innings beside the batting average (runs per dismissal). When the two point opposite ways the answer is Unproven and says so.

## What is in the repo

| Folder | What it does |
|---|---|
| `pipeline/` | Downloads Cricsheet data, cleans names and grounds, tags bowling styles, writes the unified database |
| `data/unified/player_stats/` | **The directory itself as CSV**: every player's record `by_ground`, `by_bowling_type`, `by_innings`, `by_phase`, and `batter_vs_bowler`. Open these in Excel without running anything |
| `models/` | The fact-checker and the models behind it |
| `api/` | FastAPI server: search, leaderboards, franchise intelligence, player comparison & DNA, batch fact-checker, ground pages, model endpoints |
| `cli.py` | Terminal CLI (`uv run creasecheck verify / player / matchup / impact / ground`, with `--json`) |
| `web/` | React app with nine views: Fact-Checker (single & batch transcript), Players, Compare (6-axis DNA radar & archetypes), Teams, Impact & Clutch, War Room, Matchups, Grounds, Win Prob |
| `tests/` | Pipeline, model, API, and CLI tests |
| `ARCHITECTURE.md` | Data schema, model interfaces and the API contract |
| `LICENSE` | MIT License |

### The models

- **Win probability** (`models/win_probability.py`): the chance each side wins from any match state, fitted with match-weighted L2-regularized **Monotone I-Spline Logistic Regression** (plus a smooth 2D monotone I-spline for expected remaining runs). Because the objective is strictly convex over a convex box constraint and $C^2$-smooth everywhere, the fit has a unique deterministic global optimum with zero monotonicity violations and no tree or isotonic step discontinuities. It is tested by training a copy on 2008-2023 and scoring that copy on 2024-2026, which it never saw; the model the app uses is then refitted on every season.
- **Impact and clutch** (`models/impact_model.py`): credits every ball with the change in win probability it caused (Win Probability Added, WPA), and adjusts strike rates and economy rates for era, ground, phase and wickets in hand. The expected runs are scaled so that the league as a whole comes out exactly average: runs above average add up to zero across all players in each era, innings, phase and wickets-in-hand situation. Clutch WPA weights balls continuously: full weight inside the 20%-80% win-probability band (10%-90% in a death-overs chase), tapering smoothly to zero outside 10%-90% (5%-95% in a death-overs chase) so a single ball near the boundary never creates a cliff jump. A per-match ledger (`impact_match_ledger`) shows where each match's win went: the players' credits plus two small parts credited to nobody add up exactly to the result, and the test suite checks it.
- **Matchups** (`models/matchup_model.py`): expected runs and dismissal chance for a batter against a bowler or bowling style.
- **War Room** (`recommend_bowlers` in `models/impact_model.py`): given the two batters, the score and the bowlers available, ranks who should bowl the next over.
- **Fact-checker** (`models/claim_verifier.py` + `api/batch_claims.py`): parses a single claim into one of 13 patterns and tests it, or splits a full commentary transcript into claims and scores commentator accuracy.

## Run it

You need Python 3.11+ with [`uv`](https://docs.astral.sh/uv/) and Node.js 20+.

```bash
uv sync
cd web && npm install && cd ..

uv run python -m pipeline.ingest     # downloads Cricsheet data, builds data/unified/ (about 30 seconds)
uv run python -m models.train_all    # trains the models (about 4 minutes)
```

Then start both servers. On Windows:

```powershell
.\dev.ps1
```

Or by hand, in two terminals:

```bash
uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
cd web && npm run dev
```

Open http://127.0.0.1:5173.

### Terminal CLI

You can also query CreaseCheck directly from the command line (add `--json` to any command for machine-readable output):

```bash
uv run creasecheck verify "Virat Kohli struggles against left-arm spin in the middle overs"
uv run creasecheck player "Jasprit Bumrah"
uv run creasecheck matchup "Virat Kohli" --bowler "Jasprit Bumrah" --phase Powerplay
uv run creasecheck impact --role batting --sort clutch_wpa --limit 10
uv run creasecheck ground "Chepauk"
```

### Tests

```bash
uv run pytest -q
cd web && npm run build
```

## How good are the models, honestly

Each model is tested by training a copy on 2008-2023 and scoring it on 2024-2026, seasons that copy never saw. The models the app actually uses are then refitted on every season, those three included. So the scores below say how well the method predicts seasons it has not seen; they are not a test of the exact models you are running, which have no unseen seasons left to be tested on.

| Model | Result | Read it as |
|---|---|---|
| Win probability, chasing innings | AUC 0.920, Brier 0.122 | Strong. A coin flip scores 0.25 on Brier (lower is better) |
| Win probability, first innings | AUC 0.729, Brier 0.212 | Modest. Before the target is known there is much less to go on |
| Matchup model | 1-2% better than the league average at predicting a ball | Small. A single ball is mostly luck |

## Limitations

- **Head-to-head records barely move the matchup model.** When the model was fitted, the data said a batter's record against one specific bowler predicts almost nothing beyond what their records against that *style* of bowling already say, so it leans on style and phase instead. "Bumrah has Kohli's number" style claims are tested directly on the raw head-to-head balls by the fact-checker, with small samples flagged.
- **The win-probability model is slightly under-confident in the 2024-2026 hold-out.** Combined across both innings, the worst calibration bin gap on the unseen 2024-2026 seasons is 0.087 (well within 0.12), though modern run-rate inflation leaves mid-chase probabilities slightly conservative when trained only through 2023. The shipped model is refitted on all seasons through 2026.
- **WPA treats every batter as average and has a small batting-side baseline offset.** It does not know that Dhoni is at the crease, so it measures results against what an average batter would be expected to do from that position. Because wides (~0.08 wins/match) are charged to bowlers without being credited to batters, and the smooth model has slight mid-match drift, batters' summed WPA averages −0.127 wins per match (and an average batter's clutch figure over 234 matches is −1.75 wins). The fact-checker therefore compares every player against the average qualified player rather than zero. Career WPA is also noisy match to match: Dhoni's clutch WPA is +0.71 wins with a 95% interval of −4.20 to +5.63. Rankings in the middle of the table are not meaningful; the top and bottom are.
- **Refit sensitivity is now tiny (~25-30× smaller than tree/isotonic models).** Earlier gradient-boosted tree + isotonic calibration models wobbled by ~0.12 wins median and up to 1.26 wins max when 2 of 1,185 matches were dropped from training, flipping 15-16 of 211 clutch verdicts. Switching to strictly convex **Monotone I-Spline Logistic Regression** and a **continuous clutch leverage ramp** reduced drop-two refit movement to **0.002-0.005 wins median** and **<0.045 wins max** across all 446 qualified batters and bowlers (at most 3% of a player's own standard error; median rank move 0). Across 211 clutch test sentences, only **1 to 2 borderline sentences** (between Partially true and Unproven, p = 0.11-0.22) moved when two matches were dropped, and **zero Confirmed or Busted verdicts flipped** (208 of 211 unchanged across all refits).
- **Not all of a match's win is handed to players.** A match is worth one win, and two parts of it are credited to nobody; the ledger states both for every match. (1) Wides: a wide helps the batting side, but no batter earned it, so the bowler is charged and no batter is credited, about 0.077 wins a match. (2) The innings break: one model reads the first innings and a second reads the chase; their mean disagreement is essentially zero (−0.0018 wins), with a mean absolute gap of 0.052 wins.
- **42 of the 1,243 matches get no WPA.** Innings cut short by rain, targets revised by the rain rules and abandoned matches (the 2023 final among them) are left out, because the win model assumes a full 20 overs and misreads them. Those matches still count for runs, strike rates, economy rates and the context-adjusted numbers, and WPA per match divides by the matches that were scored. A tied match counts as half a win each; the Super Over that follows is not scored.
- **"Clutch" is one definition.** Here it weights balls continuously: full weight (1.0) inside the 20%-80% win-probability band (10%-90% in a death-overs chase), tapering linearly to zero outside 10%-90% (5%-95% in a death-overs chase). Another reasonable definition would rank players differently.
- **The fact-checker matches patterns, not meaning.** It handles 13 kinds of claim. Anything else comes back as "not a testable pattern" rather than a guess. It reads "best finisher in the death overs" as a clutch claim over the whole innings, not the death overs alone. Whether a claim is praise or criticism is decided by keywords ("struggles", "dominates", "not good", "less effective"), so sarcasm and unusual wording can be read the wrong way round; the answer always states which way it read the claim. A surname that is also an everyday word (More, Green, Little, Hope, Deep, White, Holder, Cutting) counts as the player only with the first name or a capital letter mid-sentence, so "Kohli scores more when chasing" is not read as Kohli against Ronit More. For a bowler, "when defending" means the innings he bowls in (the second), and he is judged on runs conceded per over there, not on his batting.
- **How the fact-checker counts a dismissal.** A batting average is runs divided by times out. For a claim about a batter at a ground, in a phase or in one innings, every way of getting out counts, including run-outs; the 55 of 14,655 dismissals where the batter was out before facing a ball that innings have no ball to be counted against and are left out. For a claim about a kind of bowling or one bowler, only dismissals credited to the bowler count (bowled, caught, lbw, stumped and the like), because a run-out says nothing about the bowling; the answer says so.
- **Ball-by-ball data has no fielding positions, pitch reports or ball tracking.** "Struggles against the short ball" or "weak outside off" cannot be checked.
- **Impact tables cover 295,557 of the 295,732 deliveries**: everything except the 175 Super Over balls. Their batting dismissal counts are lower than the main leaderboards' for some players, because they charge a dismissal only to a ball the batter faced: a run-out at the other end (up to 11 over a long career), a stumping off a wide or retiring out is not counted there.

## Data and credit

- Ball-by-ball data and the player register are from [Cricsheet](https://cricsheet.org/), made available under the [Open Data Commons Attribution License](https://opendatacommons.org/licenses/by/1-0/). The CSVs in `data/unified/player_stats/` are derived from it.
- Batting hand and bowling style come from a community export of public player profiles ([cricket-mcp](https://github.com/mavaali/cricket-mcp)), with hand-curated entries for 2025-2026 newcomers in [`pipeline/curated_styles.json`](pipeline/curated_styles.json).
