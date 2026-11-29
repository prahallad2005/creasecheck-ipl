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
| Chepauk is a spinners' paradise | **Confirmed** | Spin goes for 7.30 an over there vs 8.52 for other styles; the gap is wider than at other grounds |
| The Chinnaswamy is a high-scoring ground | **Confirmed** | 8.89 runs an over vs 8.42 at other grounds in the same seasons (103 matches) |
| Left-handers struggle against off-spin | **Confirmed** | Strike rate 117.4 vs 125.7 for right-handers in the same phases and seasons |
| Kohli struggles against left-arm spin | **Partially true** | Strike rate 115.9 vs 134.5 against other bowling, but he is not dismissed more often |
| Bumrah is the best death bowler | **Partially true** | 8.19 an over at the death vs a league 10.12; ranks #2 of 68, not #1 |
| Kohli struggles against right-arm pace | **Busted** | Strike rate 141.0 vs 131.1 against other bowling |
| Suryakumar Yadav dominates spin | **Busted** | Strike rate 134.1 against spin vs 159.3 against other bowling in the same phases |
| Rohit Sharma is weak against left-arm pace | **Unproven** | 131.7 vs 137.9 over 605 balls: a gap that size shows up by chance too often to call |
| Winning the toss is a big advantage at the Wankhede | **Unproven** | Toss winners won 68 of 131 (51.9%): cannot be told apart from a coin flip |
| MS Dhoni is the most clutch finisher | **Unproven** | +0.20 wins added in high-pressure moments, #70 of 208 batters, but the error bar is wide enough to reach the top tenth |

### The five verdicts

| Verdict | Meaning |
|---|---|
| **Confirmed** | The gap is in the claimed direction, at least 5% in size, and too large to be chance (p < 0.05) |
| **Partially true** | Points the claimed way but is smaller or narrower than claimed, or one measure supports it and another does not |
| **Busted** | The data points the other way, or the sample is large enough to rule out a gap of even 5% |
| **Unproven** | Enough balls to judge, but the gap could be noise either way. "We cannot tell" is not "it is false" |
| **Small sample** | Too few balls or matches to say anything |

Every answer shows the actual number, the baseline it was compared against, the sample size, the p-value (how often a gap this big appears by chance) and a 95% interval, so you can disagree with the verdict and still use the numbers.

Baselines are matched, not raw. "Struggles against spin" is compared within the same phases, because spin is mostly bowled in the middle overs where everyone scores slower. "Loves the Chinnaswamy" is compared within the same seasons, because IPL scoring has risen from 7.9 runs an over in 2008-12 to 9.5 in 2023-26. A bowler's economy is runs per legal ball, for the bowler and for the league alike: a wide or no-ball costs runs but is not counted as a ball.

### How sure is sure

- **Matches, not balls, are the unit of evidence.** Thirty balls on one evening share a pitch, the dew and the batter's form that day, so they are not thirty separate pieces of evidence. The error bars are worked out across matches. Counting every ball as independent would make them too narrow: by 10-20% for one player's record and by 50-90% for a whole-ground comparison, measured on this data. The test suite checks these error bars against a match bootstrap (whole matches re-drawn at random 1,000 times, the comparison redone each time); the two agree to within a few percent.
- **"The best" needs a clear lead.** Whoever sits #1 of 128 in a table may be there partly by luck. "X is the best" is Confirmed only when X tops the table and is ahead of every rival by more than luck explains. Top of the table without that lead, or in the top tenth, is Partially true. It is Busted only when some rival is ahead by more than luck could explain across that many comparisons; otherwise it is Unproven.
- **"Not the best" and "the worst" are separate claims.** "X is not the best" is Confirmed when some rival is clearly ahead and Busted only when X is a clear #1, so it can never get the same verdict as "X is the best" by accident. "The worst" and "the most expensive" ask the same questions from the bottom of the table, and a player the data says is not even worse than average is never left as a possible "worst".
- **"No difference" has to be shown.** "The toss makes no difference here" is Confirmed only when the data can rule out a meaningful gap either way. Failing to find a gap in a small sample is Unproven.
- **"Clutch" and "chokes" are read in the direction claimed.** The player's high-pressure record is tested against the average player's, using how much that player's own contribution swings from match to match.

## What is in the repo

| Folder | What it does |
|---|---|
| `pipeline/` | Downloads Cricsheet data, cleans names and grounds, tags bowling styles, writes the unified database |
| `data/unified/player_stats/` | **The directory itself as CSV**: every player's record `by_ground`, `by_bowling_type`, `by_innings`, `by_phase`, and `batter_vs_bowler`. Open these in Excel without running anything |
| `models/` | The fact-checker and the models behind it |
| `api/` | FastAPI server: search, leaderboards, ground pages, model endpoints |
| `web/` | React app with seven views: Fact-Checker, Players, Impact & Clutch, War Room, Matchups, Grounds, Win Prob |
| `tests/` | Pipeline, model and API tests |
| `ARCHITECTURE.md` | Data schema, model interfaces and the API contract |

### The models

- **Win probability** (`models/win_probability.py`): the chance each side wins from any match state. Trained on 2008-2023 and scored on 2024-2026, which it never saw.
- **Impact and clutch** (`models/impact_model.py`): credits every ball with the change in win probability it caused (Win Probability Added, WPA), and adjusts strike rates and economy rates for era, ground, phase and wickets in hand. Clutch WPA counts only the balls where the match was in the balance.
- **Matchups** (`models/matchup_model.py`): expected runs and dismissal chance for a batter against a bowler or bowling style.
- **War Room** (`recommend_bowlers` in `models/impact_model.py`): given the two batters, the score and the bowlers available, ranks who should bowl the next over.
- **Fact-checker** (`models/claim_verifier.py`): parses a claim into one of 13 patterns and tests it.

## Run it

You need Python 3.11+ with [`uv`](https://docs.astral.sh/uv/) and Node.js 20+.

```bash
uv sync
cd web && npm install && cd ..

uv run python -m pipeline.ingest     # downloads Cricsheet data, builds data/unified/ (about 30 seconds)
uv run python -m models.train_all    # trains the models (about 2 minutes)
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

### Tests

```bash
uv run pytest -q
cd web && npm run build
```

## How good are the models, honestly

Measured on 2024-2026, seasons the models were not trained on.

| Model | Result | Read it as |
|---|---|---|
| Win probability, chasing innings | AUC 0.90, Brier 0.129 | Good. A coin flip scores 0.25 on Brier (lower is better) |
| Win probability, first innings | AUC 0.72, Brier 0.214 | Modest. Before the target is known there is much less to go on |
| Matchup model | 1-2% better than the league average at predicting a ball | Small. A single ball is mostly luck |

## Limitations

- **Head-to-head records barely move the matchup model.** When the model was fitted, the data said a batter's record against one specific bowler predicts almost nothing beyond what their records against that *style* of bowling already say, so it leans on style and phase instead. "Bumrah has Kohli's number" style claims are tested directly on the raw head-to-head balls by the fact-checker, with small samples flagged.
- **The win-probability model is not sharp in the middle.** When it says 35% in a chase, the side actually won 23% of the time in 2024-2026; when it says 75%, they won 88%. It is under-confident in recent seasons, most likely because scoring jumped after it was trained. Everything built on it (WPA, clutch, War Room) inherits this.
- **WPA treats every batter as average.** It does not know that Dhoni is at the crease, so it measures results against what an average batter would be expected to do from that position. A player's career WPA is also noisy: Dhoni's clutch WPA is +0.20 wins with a 95% interval of roughly -4.6 to +5.0. Rankings in the middle of the table are not meaningful; the top and bottom are. That is why "most clutch" claims about mid-table players come back Unproven, not Busted.
- **"Clutch" is one definition.** Here it means balls faced or bowled when the win probability was between 20% and 80%, or in a tight death-overs chase. Another reasonable definition would rank players differently.
- **The fact-checker matches patterns, not meaning.** It handles 13 kinds of claim. Anything else comes back as "not a testable pattern" rather than a guess. It reads "best finisher in the death overs" as a clutch claim over the whole innings, not the death overs alone. Whether a claim is praise or criticism is decided by keywords ("struggles", "dominates", "not good", "less effective"), so sarcasm and unusual wording can be read the wrong way round; the answer always states which way it read the claim. A surname that is also an everyday word (More, Green, Little, Hope, Deep, White, Holder, Cutting) counts as the player only with the first name or a capital letter mid-sentence, so "Kohli scores more when chasing" is not read as Kohli against Ronit More. For a bowler, "when defending" means the innings he bowls in (the second), and he is judged on runs conceded per over there, not on his batting.
- **Ball-by-ball data has no fielding positions, pitch reports or ball tracking.** "Struggles against the short ball" or "weak outside off" cannot be checked.
- **Impact tables cover 295,557 of the 295,732 deliveries.** Matches with no result or a revised target are left out, so dismissal counts there can differ by one or two from the main leaderboards.

## Data and credit

- Ball-by-ball data and the player register are from [Cricsheet](https://cricsheet.org/), made available under the [Open Data Commons Attribution License](https://opendatacommons.org/licenses/by/1-0/). The CSVs in `data/unified/player_stats/` are derived from it.
- Batting hand and bowling style come from a community export of public player profiles ([cricket-mcp](https://github.com/mavaali/cricket-mcp)), with hand-curated entries for 2025-2026 newcomers in [`pipeline/curated_styles.json`](pipeline/curated_styles.json).
