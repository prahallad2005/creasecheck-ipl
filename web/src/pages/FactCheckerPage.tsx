import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowRight, ChevronDown, FileText, ListChecks, LoaderCircle, MessageSquareQuote, Scale, Sparkles } from "lucide-react";
import { getLatestJevRoute } from "../components/CommandPalette";
import { ReadStrip } from "../components/ReadStrip";
import { ShareCardButton } from "../components/ShareCardButton";
import { AsyncBlock, C, Card, ChartLegend, Delta, EmptyState, ErrorBanner, Pill, Skeleton, cx } from "../components/ui";
import { comparisonCaption, ConfidencePill, CopySummaryButton, VERDICT_STYLE, VerdictBadge, VerdictCompareLink, verdictMetricDigits, verdictStyle } from "../components/Verdict";
import { api } from "../lib/api";
import { fmtCount, fmtInt, fmtNum, fmtP, fmtProb, fmtSigned, isNum } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { href, navigate, replaceRoute, type Route } from "../lib/router";
import type { BatchFactCheckResponse, BatchFactCheckResult, ClaimContext, ClaimMetric, FactCheckResult, JevChip, JevDecision, JevRouteResponse, JevTranscriptTriageResponse, LeaderboardAnswer, Verdict } from "../types/api";

const EXAMPLES = [
  "Who has the highest strike rate against Bumrah?",
  "Virat Kohli struggles against left-arm spin in the middle overs",
  "Who has dismissed Virat Kohli the most?",
  "Chinnaswamy is a chasing ground",
  "Scoring exploded in the Impact Player era",
  "MS Dhoni is the most clutch finisher",
  "Rashid Khan's economy got worse since 2023",
  "Suryakumar Yadav scores fast from ball one",
  "Delhi Capitals choke in big matches",
  "CSK dominate at Chepauk",
  "Left-right combinations score faster against spin",
];

/**
 * Two one-click transcripts, each mixing filler with testable lines, chosen so the
 * scorecard shows a spread of verdicts rather than a wall of one colour.
 */
const SAMPLE_TRANSCRIPTS: { label: string; text: string }[] = [
  {
    label: "Chinnaswamy pre-match",
    text: [
      "Good evening and welcome to a packed M. Chinnaswamy Stadium! Teams love chasing at the Chinnaswamy, so the toss could be crucial tonight.",
      "Virat Kohli struggles against left-arm spin in the middle overs, and the opposition know it.",
      "Suryakumar Yadav dominates spin, he just walks across and sweeps everything.",
      "What a noise from the crowd here.",
      "Left-handers struggle against off-spin; expect an early change of bowling.",
      "And at the other end, Jasprit Bumrah is the best death bowler in the IPL.",
    ].join("\n"),
  },
  {
    label: "Wankhede talking points",
    text: [
      "Welcome back to Wankhede, what an atmosphere!",
      "- Winning the toss is a big advantage at the Wankhede",
      "- The Impact Player era since 2023 has inflated IPL scoring",
      "- MS Dhoni is the most clutch finisher in IPL history",
      "- Jos Buttler struggles in the powerplay",
      "- Andre Russell is the most destructive batter at the death",
      "- Sandeep Sharma has Virat Kohli's number",
      "- Chepauk is a spinners' paradise",
      "- Lovely weather for cricket tonight, folks.",
    ].join("\n"),
  },
];

const BATCH_MIN = 5;
const BATCH_MAX = 4000;
const TRIAGE_MAX = 20;
const VERIFY_MAX = 12;
const VERDICT_ORDER: Verdict[] = ["CONFIRMED", "PARTIALLY TRUE", "BUSTED", "UNPROVEN", "SMALL SAMPLE"];

type Mode = "single" | "batch";

const MODES: { value: Mode; label: string; icon: typeof Scale }[] = [
  { value: "single", label: "Question or claim", icon: MessageSquareQuote },
  { value: "batch", label: "Commentary transcript", icon: ListChecks },
];

/** Readable names for `parsed_intent.claim_type` (the handlers in models/claim_verifier.py). */
const CLAIM_TYPE_LABEL: Record<FactCheckResult["parsed_intent"]["claim_type"], string> = {
  player_vs_bowling_type: "Player vs bowling type",
  player_at_ground: "Player at a ground",
  player_in_phase: "Player in a phase",
  player_innings_split: "First vs second innings",
  ground_chasing_bias: "Ground chasing bias",
  ground_toss_impact: "Toss impact",
  ground_pace_vs_spin: "Pace vs spin at a ground",
  ground_scoring: "High- or low-scoring ground",
  batting_hand_vs_bowling_type: "Batting hand vs bowling type",
  bowler_in_phase: "Bowler in a phase",
  batter_vs_bowler: "Batter vs bowler",
  player_comparison: "Two-player comparison",
  era_scoring_shift: "Era scoring shift",
  player_clutch_wpa: "Clutch impact (WPA)",
  playoff_performance: "Playoff & knockout record",
  franchise_performance: "Franchise record & rivalry",
  player_pacing: "Innings pacing & settling",
  player_form_shift: "Career form shift",
  left_right_partnership: "Left-right batting partnership",
  leaderboard: "Leaderboard question",
  unsupported: "Not a testable pattern",
};

/** Which way the keyword parser read the claim, shown so a misread ("not good" taken as praise) is visible. */
const HYPOTHESIS_LABEL: Record<FactCheckResult["parsed_intent"]["hypothesis"], string> = {
  positive: "praise / more than usual",
  negative: "criticism / less than usual",
  null: "no difference",
};

export default function FactCheckerPage({ route }: { route: Route }) {
  const arrival = getLatestJevRoute();
  const urlClaim = route.query.get("claim") ?? arrival?.route_query.claim ?? "";
  const thresholdParam = Number(route.query.get("min_balls"));
  const minBalls = Number.isInteger(thresholdParam) && thresholdParam > 0 && thresholdParam <= 100_000 ? thresholdParam : undefined;
  const mode: Mode = route.query.get("mode") === "batch" ? "batch" : "single";
  const [text, setText] = useState(urlClaim);
  const [result, setResult] = useState<FactCheckResult | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);
  const reportRef = useRef<HTMLDivElement>(null);
  const ctrlRef = useRef<AbortController | null>(null);
  const featured = useAsync((s) => api.featuredClaims(s), "featured");
  const health = useAsync((s) => api.health(s), "health");
  const featuredMatch = featured.data?.find(item =>
    claimKey(item.claim) === claimKey(urlClaim));
  const report = (result && (!urlClaim || claimKey(result.claim) === claimKey(urlClaim)) ? result : null) ?? featuredMatch ?? null;
  const jevOn = health.data?.jev_enabled === true;
  const [showAllExamples, setShowAllExamples] = useState(false);
  const [batchText, setBatchText] = useState("");
  const [batch, setBatch] = useState<BatchFactCheckResponse | null>(null);
  const [batchError, setBatchError] = useState<unknown>(null);
  const [batchPending, setBatchPending] = useState(false);
  const triage = useRunner<{ input: string; result: JevTranscriptTriageResponse }>();
  const [selectedLines, setSelectedLines] = useState<number[]>([]);
  const reviewed = triage.data?.input === batchText ? triage.data.result : null;
  const batchCtrlRef = useRef<AbortController | null>(null);

  const [batchIndices, setBatchIndices] = useState<number[]>([]);
  const retryBatch = useRef<(() => void) | null>(null);
  const runBatch = (raw: string, indices: number[]) => {
    const t = raw.trim();
    if (t.length < BATCH_MIN || t.length > BATCH_MAX) return;
    batchCtrlRef.current?.abort();
    const ctrl = new AbortController();
    batchCtrlRef.current = ctrl;
    setBatchPending(true);
    retryBatch.current = () => runBatch(raw, indices);
    setBatchError(null);
    api
      .factCheckBatch(t, ctrl.signal)
      .then((r) => {
        if (ctrl.signal.aborted) return;
        setBatch(r);
        setBatchIndices(indices);
        setBatchPending(false);
        requestAnimationFrame(() => reportRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return;
        setBatchError(e);
        setBatchPending(false);
      });
  };
  useEffect(() => () => batchCtrlRef.current?.abort(), []);

  function reviewTranscript(input: string) {
    const text = input.trim();
    if (text.length < BATCH_MIN || text.length > BATCH_MAX) return;
    triage.run(async signal => {
      const response = await api.jevTriageTranscript([text], signal);
      if (!signal.aborted) setSelectedLines(response.lines.filter(line => line.is_testable).slice(0, VERIFY_MAX).map(line => line.index));
      return { input, result: response };
    });
  }

  function toggleLine(index: number) {
    setSelectedLines(current => current.includes(index) ? current.filter(line => line !== index) : [...current, index]);
  }


  const run = (claim: string, minimum?: number) => {
    const c = claim.trim();
    if (c.length < 3 || c.length > 500) return;
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    setPending(true);
    setError(null);
    api
      .factCheck(c, ctrl.signal, minimum)
      .then((r) => {
        if (ctrl.signal.aborted) return;
        setResult(r);
        setPending(false);
        if (minimum === undefined) requestAnimationFrame(() => reportRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return;
        setError(e);
        setPending(false);
      });
  };

  useEffect(() => {
    if (urlClaim && mode === "single") {
      setText(urlClaim);
      setError(null);
      setPending(false);
      if (!featuredMatch && !featured.loading) run(urlClaim, minBalls);
    }
    return () => ctrlRef.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlClaim, featured.loading, featuredMatch, minBalls, mode]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim().length < 3) return;
    if (text.trim() === urlClaim) { if (featuredMatch) showFeatured(featuredMatch); else run(text, minBalls); }
    else navigate("fact-check", [], { claim: text.trim() });
  };

  const showFeatured = (c: FactCheckResult) => {
    ctrlRef.current?.abort();
    setPending(false);
    setText(c.claim);
    setResult(c);
    setError(null);
    if (mode === "batch" || claimKey(c.claim) !== claimKey(urlClaim)) replaceRoute("fact-check", [], { claim: c.claim });
    requestAnimationFrame(() => reportRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };

  return (
    <div className="space-y-6">
      {/* Hero */}
      <section className="surface-night rounded-2xl px-4 py-5 sm:px-7 sm:py-6">
        <div className="max-w-4xl">
          <div className="desk-kicker inline-flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[.15em] text-[#c8d6be]">
            <Scale size={15} /> The fact-check desk
          </div>
          {jevOn && (
            <div
              className="mb-3 ml-2 inline-flex items-center gap-1.5 rounded-full border border-teal-300/30 bg-teal-300/10 px-3 py-1 text-[11px] font-semibold text-teal-200"
              title="A TypeSafe key is set: claims are first classified by Jev, with the keyword parser as the fallback."
            >
              <Sparkles size={12} /> Jev available for new claims
            </div>
          )}
          <h1 className="mt-2 font-editorial text-[clamp(2rem,5vw,3.25rem)] font-semibold leading-[1.07] tracking-tight">Test what the commentators say.</h1>
          <p className="mt-4 max-w-[56ch] text-[14px] leading-relaxed text-[#dee6db] sm:text-[15px]">
            {mode === "single"
              ? "Fact-check a commentary claim or ask an open-ended IPL question. Get ranked answers, sample sizes and baselines from the ball-by-ball archive."
              : "Paste a transcript, review the classification of each line and choose which claims to verify."}
          </p>
          <div className="mt-6 inline-flex flex-wrap border-b border-white/25" role="radiogroup" aria-label="Fact-check mode">
            {MODES.map((o) => {
              const Icon = o.icon;
              const on = mode === o.value;
              return (
                <button
                  key={o.value}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => {
                    if (on) return;
                    replaceRoute("fact-check", [], o.value === "batch" ? { mode: "batch" } : { claim: result?.claim });
                  }}
                  className={cx("-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 py-2 text-xs font-semibold transition-colors", on ? "border-[#c8dfab] text-white" : "border-transparent text-[#cad6cc] hover:text-white")}
                >
                  <Icon size={14} className={on ? "text-[#c8dfab]" : undefined} />
                  {o.label}
                </button>
              );
            })}
          </div>
          {mode === "batch" ? (
            <BatchForm text={batchText} setText={setBatchText} pending={triage.loading || batchPending} onReview={reviewTranscript} />
          ) : (
          <>
          <form onSubmit={submit} className="claim-input mt-3 flex flex-col gap-1 rounded-lg bg-white p-1.5 sm:flex-row">
            <input
              value={text}
              maxLength={500}
              onChange={(e) => setText(e.target.value)}
              placeholder="e.g. Who has the highest strike rate against Bumrah?"
              className="h-11 min-w-0 flex-1 rounded-md bg-white px-2.5 text-sm text-ink outline-none placeholder:text-muted"
              aria-label="IPL question or claim"
            />
            <button
              type="submit"
              disabled={pending || text.trim().length < 3}
              className="inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-md bg-turf px-5 text-sm font-bold text-white transition hover:bg-[#0a5e58] disabled:bg-[#477264]"
            >
              {pending ? <LoaderCircle size={18} className="animate-spin" /> : <ArrowRight size={17} />}
              {pending ? "Checking…" : "Ask the Desk"}
            </button>
          </form>
          <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2">
            {(showAllExamples ? EXAMPLES : EXAMPLES.slice(0, 2)).map((ex) => (
              <button
                key={ex}
                onClick={() => {
                  setText(ex);
                  navigate("fact-check", [], { claim: ex });
                }}
                className="text-left text-xs leading-relaxed text-[#d6e1d1] underline decoration-white/30 underline-offset-4 hover:text-white hover:decoration-white"
              >
                {ex}
              </button>
            ))}
            <button type="button" aria-expanded={showAllExamples} onClick={() => setShowAllExamples(!showAllExamples)} className="inline-flex items-center gap-1 text-xs font-semibold text-[#dcebd3] hover:underline">
              {showAllExamples ? "Fewer examples" : "More examples"} <ChevronDown size={13} className={showAllExamples ? "rotate-180" : undefined} />
            </button>
          </div>
          </>
          )}
        </div>
      </section>

      {/* Report */}
      {mode === "batch" && <>
        {triage.error != null && <ErrorBanner error={triage.error} onRetry={() => reviewTranscript(batchText)} compact />}
        {reviewed && <TranscriptTriage data={reviewed} selected={selectedLines} onToggle={toggleLine} pending={batchPending || triage.loading}
          onVerify={() => {
            const selected = reviewed.lines.filter(line => selectedLines.includes(line.index));
            runBatch(selected.map(line => line.text).join("\n"), selected.map(line => line.index));
          }} />}
      </>}

      <div ref={reportRef} className="scroll-mt-[calc(var(--header-h,120px)+1rem)] empty:hidden">
        {mode === "single" ? (
          <>
            {error != null && <ErrorBanner error={error} onRetry={() => run(urlClaim || text, minBalls)} />}
            {(pending || (Boolean(urlClaim) && featured.loading)) && !report && <ReportSkeleton />}
            {report?.leaderboard ? <LeaderboardReport report={report} board={report.leaderboard} pending={pending} minimum={minBalls}
              onMinimum={value => replaceRoute("fact-check", [], { claim: report.claim, min_balls: value })} />
              : report && <VerdictReport r={report} dim={pending} arrival={claimKey(report.claim) === claimKey(urlClaim) ? arrival : null} />}
          </>
        ) : (
          <>
            {batchError != null && <ErrorBanner error={batchError} onRetry={() => retryBatch.current?.()} />}
            {batchPending && !batch && <ReportSkeleton />}
            {batch && <BatchReport b={batch} dim={batchPending} indices={batchIndices} />}
          </>
        )}
      </div>

      {/* Featured */}
      <section>
        <div className="mb-4 flex flex-wrap items-end justify-between gap-2 border-b border-ink/60 pb-3">
          <div>
            <h2 className="editorial-heading text-[clamp(2rem,3vw,2.7rem)]">The Myth Board</h2>
          </div>
          <span className="text-xs text-muted">Curated commentary claims tested against the IPL archive.</span>
        </div>
        <AsyncBlock
          state={featured}
          skeleton={
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {Array.from({ length: 6 }, (_, i) => (
                <Card key={i}>
                  <Skeleton className="mb-3 h-5 w-24" />
                  <Skeleton className="mb-2 h-4 w-full" />
                  <Skeleton className="h-4 w-2/3" />
                </Card>
              ))}
            </div>
          }
          isEmpty={(d) => d.length === 0}
          empty={<EmptyState title="No featured claims yet" hint="Run the model trainer to generate the curated claim board." />}
        >
          {(claims) => (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {claims.map((c) => {
                const s = verdictStyle(c.verdict);
                const selected = report?.claim === c.claim;
                return (
                  <button
                    key={c.claim}
                    onClick={() => showFeatured(c)}
                    className={cx(
                      "group flex min-w-0 flex-col rounded-lg border bg-paper p-5 text-left transition hover:border-turf hover:shadow-md",
                      selected ? "border-ink ring-1 ring-ink" : "border-hair",
                    )}
                  >
                    <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                      <VerdictBadge verdict={c.verdict} />
                      {c.statistics && <span className="num text-[11px] text-muted">{fmtCount(c.statistics.sample_size, c.statistics.sample_unit)}</span>}
                    </div>
                    <div className="font-editorial text-[23px] font-semibold leading-[1.17] tracking-tight text-ink">“{c.claim}”</div>
                    <div className="mt-2 line-clamp-2 text-[13px] leading-relaxed text-ink-soft">
                      {(c.verdict_line || c.headline).replace(/^(?:Partially True|Confirmed|Busted|Unproven|Small Sample):\s*/i, "").replace(/^[a-z]/, (ch) => ch.toUpperCase())}
                    </div>
                    <div className={cx("mt-auto flex items-center gap-1 pt-5 text-xs font-semibold", s.text)}>
                      See the evidence <ArrowRight size={13} className="transition group-hover:translate-x-0.5" />
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </AsyncBlock>
      </section>
    </div>
  );
}

function ReportSkeleton() {
  return (
    <Card className="p-6">
      <div className="flex gap-3">
        <Skeleton className="h-10 w-44" />
        <Skeleton className="h-10 w-32" />
      </div>
      <Skeleton className="mt-5 h-7 w-3/4" />
      <Skeleton className="mt-3 h-4 w-full" />
      <div className="mt-6 grid gap-3 md:grid-cols-4">
        {Array.from({ length: 4 }, (_, i) => (
          <Skeleton key={i} className="h-24" />
        ))}
      </div>
      <Skeleton className="mt-6 h-64 w-full" />
    </Card>
  );
}

function MetricCard({ m }: { m: ClaimMetric }) {
  if (m.label === "Rank" && isNum(m.actual) && isNum(m.baseline)) {
    return <div className="rounded-lg border border-hair bg-paper p-3">
      <div className="text-xs font-semibold text-muted">Rank</div>
      <div className="num mt-1 text-xl font-semibold">#{fmtInt(m.actual)} of {fmtInt(m.baseline)}</div>
    </div>;
  }
  return <div className="rounded-lg border border-hair bg-paper p-3">
    <div className="text-xs font-semibold text-muted">{m.label}</div>
    <div className="num mt-1 text-xl font-semibold leading-none">{metricValue(m)}</div>
    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
      <span>Baseline <span className="num">{metricValue(m, true)}</span></span>
      <Delta delta={m.delta} unit={m.unit} goodWhen="neutral" />
    </div>
  </div>;
}

function metricValue(metric: ClaimMetric, baseline = false) {
  const value = baseline ? metric.baseline : metric.actual;
  return isNum(value) ? `${fmtNum(value, verdictMetricDigits(metric.label))}${metric.unit ?? ""}` : "—";
}

function VerdictShare({ report }: { report: FactCheckResult }) {
  const metric = report.primary_metric;
  return <ShareCardButton title={report.claim} eyebrow="CreaseCheck verdict" verdict={report.verdict}
    heroStat={metric ? metricValue(metric) : undefined} heroLabel={metric?.label}
    subStats={metric && isNum(metric.baseline) ? [{ label: report.comparator_label || "Reference", value: metricValue(metric, true) }] : []}
    footer={report.verdict_line || report.headline} filename="creasecheck-verdict" />;
}

function claimEntities(report: FactCheckResult, arrival?: JevRouteResponse | null) {
  const entities = report.parsed_intent.entities;
  const links = new Map<string, string>();
  const pair = report.compare_ids ?? [entities.player_id, entities.bowler_id].filter((id): id is string => typeof id === "string");
  const [from, to] = Array.isArray(entities.seasons) ? entities.seasons : [];
  const profileContext = pair.length === 2 ? {
    ids: pair.join(","), phase: entities.phase, ground: entities.ground, innings: entities.innings,
    season_from: from >= 2008 ? from : undefined, season_to: to <= 2026 ? to : undefined,
    batter: typeof entities.bowler_id === "string" ? pair[0] : undefined,
    bowler: typeof entities.bowler_id === "string" ? pair[1] : undefined,
    batter_name: typeof entities.display_name === "string" ? entities.display_name : undefined,
    bowler_name: typeof entities.bowler_display_name === "string" ? entities.bowler_display_name : undefined,
  } : undefined;
  function add(tab: "players" | "teams" | "grounds", id: unknown, label = id) {
    if (typeof id === "string" && id && typeof label === "string" && label) {
      const role = id === entities.bowler_id || entities.role === "bowling" ? "bowling" : entities.player_id ? "batting" : undefined;
      links.set(href(tab, [id], tab === "players" && profileContext ? { ...profileContext, role } : undefined), label);
    }
  }
  add("players", entities.player_id, entities.display_name ?? entities.player);
  add("players", entities.bowler_id, entities.bowler_display_name ?? entities.bowler);
  add("players", entities.opponent_player_id, entities.opponent_display_name ?? entities.opponent);
  for (const key of ["team", "opponent", "opposition"] as const) {
    if (key !== "opponent" || !entities.opponent_player_id) add("teams", entities[key]);
  }
  add("grounds", entities.ground);
  for (const player of arrival?.entities.players ?? []) add("players", player.player_id, player.display_name || player.full_name);
  for (const team of arrival?.entities.teams ?? []) add("teams", team);
  for (const ground of arrival?.entities.grounds ?? []) add("grounds", ground);
  return [...links];
}

function ClaimInterpretation({ report, arrival }: { report: FactCheckResult; arrival?: JevRouteResponse | null }) {
  const { parsed_intent: intent } = report;
  const decision: JevDecision = report.decision ?? {
    source: "rules", reason: "precomputed_claim", cache_hit: false, schema_version: "jev-v2",
    model_requested: "", model_returned: null, elapsed_ms: 0, question_count: 0, token_usage: null, applied_fields: [], answers: [],
  };
  const sarcasm = decision.source === "jev" ? decision.answers.find(answer => answer.name === "is_sarcastic" && answer.type === "noul") : null;
  const sarcasmProbability = sarcasm?.type === "noul" && sarcasm.noul >= 0.25 ? sarcasm.noul : null;
  const flip = ("sarcasm_flipped" in report && report.sarcasm_flipped === true) ||
    ("sarcasm_flipped" in intent && intent.sarcasm_flipped === true) ||
    ("sarcasm_flipped" in decision && decision.sarcasm_flipped === true);
  const chip = (key: string, label: string, value: JevChip["value"]): JevChip => ({ key, label, value, confidence: null, uncertain: false, alternatives: [] });
  const chips = [
    ...(arrival?.chips ?? []).filter(chip => !Object.hasOwn(intent.entities, chip.key)),
    chip("claim_type", "Claim type", CLAIM_TYPE_LABEL[intent.claim_type] ?? intent.claim_type),
    chip("hypothesis", "Direction", HYPOTHESIS_LABEL[intent.hypothesis] ?? intent.hypothesis),
    ...Object.entries(intent.entities).flatMap(([key, value]) =>
      ["phase", "innings", "bowling_type", "stage", "seasons"].includes(key) && value != null
        ? [chip(key, key.replaceAll("_", " "), Array.isArray(value) ? value.map(String) : String(value))] : []),
  ];
  return <ReadStrip decision={decision} chips={chips} summary={sarcasmProbability !== null || flip || intent.sarcastic ? <div className="flex flex-wrap items-center gap-2">
    {sarcasmProbability !== null && <span className="num">{fmtProb(sarcasmProbability, 0)} likely sarcastic</span>}
    {flip ? <Pill tone="amber">Sarcasm flip applied</Pill> : intent.sarcastic && <Pill tone="amber">Sarcasm considered in the reading</Pill>}
  </div> : undefined} />;
}

function claimKey(claim: string) {
  return claim.trim().replace(/[.!?]+$/, "").replace(/\s+/g, " ").toLowerCase();
}

function metricDelta(m: ClaimMetric) {
  const unit = m.unit === "%" ? " pp" : m.unit ? ` ${m.unit.trim()}` :
    /^strike rate/i.test(m.label) ? " SR" : /^economy/i.test(m.label) ? " RPO" : "";
  return fmtSigned(m.delta, unit === " RPO" ? 2 : verdictMetricDigits(m.label), unit);
}

function EvidenceStrip({ r }: { r: FactCheckResult }) {
  const basis = r.comparison_lenses?.find(lens => lens.is_verdict_basis);
  const context = r.comparison_lenses?.filter(lens => !lens.is_verdict_basis) ?? [];
  const metric = basis?.primary ?? r.primary_metric;
  if (!metric) return null;
  const hazard = basis?.secondary && /^balls per (dismissal|wicket)$/i.test(basis.secondary.label)
    ? basis.secondary : r.secondary_metrics.find(m => /^balls per (dismissal|wicket)$/i.test(m.label));
  const showHazard = hazard && (isNum(hazard.actual) || isNum(hazard.baseline));
  const wicket = hazard && /wicket/i.test(hazard.label);
  const survival = hazard?.relative_delta_pct;
  const sample = basis?.sample ?? r.statistics?.sample_size;
  const unit = basis?.sample_unit ?? r.statistics?.sample_unit ?? "balls";
  const label = basis?.label ?? r.comparator_label ?? "Reference";
  const ownRecord = /^(?:His record|Record vs)/.test(label);
  const hasBaseline = isNum(metric.baseline);
  const playerComparison = r.parsed_intent.claim_type === "player_comparison";

  return <section className={cx("grid gap-3", showHazard || context.length > 0 ? "sm:grid-cols-2" : "",
    showHazard && context.length > 0 && !playerComparison && "lg:grid-cols-3")} aria-label="Verdict evidence">
    <div className={cx("rounded-xl border border-turf/35 bg-turf-soft/55 p-3 sm:p-4", playerComparison && !showHazard && "sm:col-span-2")}>
      <div className="text-xs font-bold uppercase tracking-wider text-turf-strong">Verdict basis</div>
      {hasBaseline && <h3 className="mt-1 text-sm font-bold">{ownRecord ? label : comparisonCaption(label)}</h3>}
      <p className="num my-1 flex flex-wrap items-baseline gap-x-1.5 text-sm text-ink-soft">
        <strong className="text-xl text-ink">{metricValue(metric)}</strong>{hasBaseline && ` vs ${metricValue(metric, true)}`}
        {isNum(metric.delta) && <span className="font-semibold text-turf-strong">{metricDelta(metric)}</span>}
      </p>
      <p className="text-xs leading-relaxed text-muted">{metric.label}{sample != null && ` · ${fmtCount(sample, unit)}`}</p>
      {basis?.note && <p className="mt-1 text-xs leading-relaxed text-ink-soft">{basis.note}</p>}
      {basis && basis.covered_n < basis.total_n && <p className="mt-1 text-xs text-muted">{fmtCount(basis.total_n - basis.covered_n, unit)} without a match</p>}
    </div>
    {showHazard && <div className="rounded-xl border border-hair bg-chalk p-3 sm:p-4">
      <h3 className="text-sm font-bold">{wicket ? "Wicket threat" : "Getting out"}</h3>
      <p className="num my-1 text-sm text-ink-soft">
        <strong className="text-xl text-ink">{isNum(hazard.actual) ? `Every ${fmtNum(hazard.actual, 0)} balls` : "—"}</strong>
        {isNum(hazard.baseline) && ` vs ${fmtNum(hazard.baseline, 0)}`}
      </p>
      <p className="text-xs leading-relaxed text-muted">{hazard.label}{isNum(hazard.baseline) && ` ${comparisonCaption(label)}`}</p>
      {isNum(survival) && <p className="mt-1 text-xs font-semibold text-ink-soft">{fmtSigned(survival, 0, "%")} balls per {wicket ? "wicket" : "dismissal"}</p>}
    </div>}
    {context.map(lens => <div key={lens.label} className="rounded-xl border border-hair bg-chalk p-3 sm:p-4">
      <div className="text-xs font-bold uppercase tracking-wider text-muted">{playerComparison ? "Matched split" : "Context only"}</div>
      <h3 className="mt-1 text-sm font-bold">{lens.label}</h3>
      <p className="num my-1 text-sm text-ink-soft"><strong className="text-xl text-ink">{metricValue(lens.primary)}</strong> vs {metricValue(lens.primary, true)}</p>
      <p className="text-xs leading-relaxed text-muted">{lens.primary.label} · {fmtCount(lens.sample, lens.sample_unit)}</p>
      {playerComparison && lens.secondary && <p className="num mt-1 text-xs text-muted">{lens.secondary.label} {metricValue(lens.secondary)}</p>}
      <p className="mt-1 text-xs leading-relaxed text-ink-soft">{lens.note}</p>
    </div>)}
  </section>;
}

function ContextBreakdown({ context }: { context: ClaimContext }) {
  const main = context.cells.filter(cell => cell.sample >= 60);
  const small = context.cells.filter(cell => cell.sample < 60);
  return <section className="space-y-3">
    <div>
      <h3 className="text-base font-bold text-ink">{context.title}</h3>
      <p className="text-sm text-muted">{context.subtitle}</p>
    </div>
    {context.subtype_chips?.length ? <div className="flex flex-wrap gap-1.5">
      {context.subtype_chips.map(chip => <span key={chip.label} className="rounded-full border border-hair px-2.5 py-1 text-xs font-semibold">
        {chip.label} <span className="num">{fmtSigned(chip.delta, 1, ` ${chip.unit}`)}</span>
        {chip.small_sample && <span className="ml-1 font-normal text-muted">· small sample</span>}
      </span>)}
    </div> : null}
    {main.length > 0 && <ContextCells cells={main} />}
    {small.length > 0 && <details className="rounded-lg border border-hair px-3 py-2">
      <summary className="cursor-pointer text-xs font-semibold text-muted">Small samples · under 60 balls ({small.length})</summary>
      <div className="mt-2"><ContextCells cells={small} /></div>
    </details>}
  </section>;
}

function ContextCells({ cells }: { cells: ClaimContext["cells"] }) {
  const scale = Math.max(1, ...cells.map(cell => Math.abs(cell.delta ?? 0)));
  return <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
      {cells.map(cell => {
        const width = 46 * Math.abs(cell.delta ?? 0) / scale;
        const positive = (cell.delta ?? 0) >= 0;
        const good = cell.good_when === "higher" ? positive : !positive;
        const digits = cell.unit === "RPO" ? 2 : 1;
        return <div key={cell.label} className="min-w-0 rounded-lg border border-hair bg-paper p-3">
          <div className="flex flex-wrap items-center justify-between gap-1">
            <h4 className="text-sm font-bold">{cell.label}</h4>
            <Delta delta={cell.delta} unit={` ${cell.unit}`} digits={digits} goodWhen={cell.good_when === "higher" ? "up" : "down"} />
          </div>
          <p className="num mt-1 text-xs text-ink-soft">{fmtNum(cell.actual, digits)} vs {fmtNum(cell.peer, digits)} {cell.unit}</p>
          <div aria-hidden="true" className="relative my-2 h-2 rounded-full bg-chalk">
            <span className="absolute -inset-y-0.5 left-1/2 border-l border-ink-soft/50" />
            <span className={cx("absolute inset-y-0 rounded-full", good ? "bg-turf" : "bg-crimson")} style={{ left: `${positive ? 50 : 50 - width}%`, width: `${width}%` }} />
          </div>
          <p className="num text-xs text-muted">{cell.secondary_label} {fmtNum(cell.secondary_actual)} vs {fmtNum(cell.secondary_peer)}</p>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted">
            <span>{fmtCount(cell.sample, "balls")}{cell.sample < cell.total_n && ` of ${fmtInt(cell.total_n)}`}</span>
            {cell.small_sample && <span className="rounded-full bg-amber-soft px-2 py-0.5 font-semibold text-amber">Small sample</span>}
          </div>
        </div>;
      })}
    </div>;
}

function ClaimComparisonChart({ r, color }: { r: FactCheckResult; color: string }) {
  const chart = (r.comparison_chart ?? []).filter(row => isNum(row.value));
  if (!chart.length) return null;
  const marks = chart.flatMap(row => [row.value, row.baseline]).filter(isNum);
  const min = Math.min(0, ...marks);
  const max = Math.max(0, ...marks);
  const at = (v: number) => 3 + 94 * (v - min) / (max - min || 1);
  const matched = r.parsed_intent.claim_type === "player_comparison" || r.parsed_intent.claim_type === "player_vs_bowling_type";
  const peerLabel = r.leaderboard?.baseline_label ?? (matched ? "Matched IPL peers" : "Split reference");
  const digits = verdictMetricDigits(r.chart_metric_label);
  return <section className="min-w-0 rounded-xl border border-hair p-3 sm:p-4">
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-base font-bold">{r.chart_metric_label || r.primary_metric?.label}</h3>
      <ChartLegend items={[{ label: r.leaderboard ? "Ranked results" : "Claim split", color },
        ...(chart.some(row => isNum(row.baseline)) ? [{ label: peerLabel, color: C.ink, dashed: true }] : [])]} />
    </div>
    <div className="space-y-2">
      {chart.map((row, index) => <div key={`${row.label}:${index}`} className="grid min-w-0 gap-1 sm:grid-cols-[minmax(7rem,24%)_1fr] sm:items-center sm:gap-3">
        <span className={cx("text-xs leading-tight text-ink-soft", row.highlight && "font-bold text-ink")}>{row.label}</span>
        <div className="flex min-w-0 items-center gap-2">
          <div className="relative h-2.5 min-w-0 grow rounded-full bg-chalk" aria-hidden="true">
            <span className="absolute inset-y-0 rounded-full" style={{ background: row.highlight ? color : C.baseline,
              left: `${at(Math.min(0, row.value ?? 0))}%`, width: `${Math.abs(at(row.value ?? 0) - at(0))}%` }} />
            {isNum(row.baseline) && <span className="absolute -inset-y-0.5 border-l-2 border-dashed border-ink" style={{ left: `${at(row.baseline)}%` }} />}
          </div>
          <span className="num shrink-0 text-xs text-ink-soft">
            <strong className="text-ink">{fmtNum(row.value, digits)}</strong>{!r.leaderboard && isNum(row.baseline) && ` vs ${fmtNum(row.baseline, digits)}`}
            <span className="sr-only"> · {fmtInt(row.sample)} in sample</span>
          </span>
        </div>
      </div>)}
    </div>
  </section>;
}

function AppliedFilters({ filters }: { filters: FactCheckResult["applied_filters"] }) {
  if (!filters?.length) return null;
  return <ul className="mt-3 flex flex-wrap gap-1.5" aria-label="Applied filters">
    {filters.map(({ label, value }) => <li key={`${label}:${value}`}>
      <Pill tone="turf"><span className="font-normal">{label}: </span>{value}</Pill>
    </li>)}
  </ul>;
}

function LeaderboardReport({ report, board, pending, minimum, onMinimum }: {
  report: FactCheckResult; board: LeaderboardAnswer; pending: boolean; minimum?: number; onMinimum: (value: number) => void;
}) {
  const lead = board.rows[0];
  const volume = board.high_volume_leader;
  const comparison = board.compare_ids ?? [];
  const person = board.subject_type === "batter" || board.subject_type === "bowler";
  const value = (stat: number) => {
    if (board.metric_key === "dismissals") return fmtCount(stat, "dismissals");
    return `${fmtNum(stat, Number.isInteger(stat) && board.unit !== "%" ? 0 : 1)}${board.unit === "%" ? "%" : board.unit ? ` ${board.unit}` : ""}`;
  };
  return <Card pad={false} className="overflow-hidden border-t-4 border-t-turf">
    <header className="border-b border-turf/20 bg-turf-soft px-4 py-4 sm:px-6 sm:py-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2"><VerdictBadge verdict="ANSWER" size="lg" />
          {lead ? <Pill tone="turf">Top {board.rows.length} of {fmtInt(board.total_qualified)} qualified</Pill> : <Pill>No qualifiers</Pill>}</div>
        <div className="flex flex-wrap items-center gap-2">
          <ShareCardButton title={report.claim} eyebrow="CreaseCheck answer" verdict="ANSWER"
            heroLabel={lead ? `${lead.label} · ${board.metric_label}` : undefined} heroStat={lead ? value(lead.value) : undefined}
            subStats={board.rows.slice(1, 4).map(row => ({ label: row.label, value: value(row.value) }))}
            footer={report.headline} filename="creasecheck-answer" />
          <CopySummaryButton result={report} compact />
        </div>
      </div>
      <p className="mt-3 text-sm font-medium text-ink-soft">“{report.claim}”</p>
      <h2 className="editorial-heading mt-1 text-[clamp(1.55rem,3vw,2.25rem)]" aria-live="polite">{lead && <span className="mr-2 text-turf">#1</span>}{report.headline}</h2>
      <AppliedFilters filters={report.applied_filters} />
      {volume && <p className="mt-2 text-sm text-ink-soft">
        <strong>{fmtInt(volume.min_sample)}+ balls</strong> · <a className="font-semibold underline" href={href(volume.link_tab, [volume.link_id])}>{volume.label}</a>
        {` leads at ${value(volume.value)} (${board.subject_type === "batter" ? `${fmtInt(volume.runs)} off ` : ""}${fmtCount(volume.balls, "balls")}).`}
      </p>}
    </header>
    <div className="space-y-4 p-4 sm:p-6">
      {board.sample_options.length > 0 && <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Minimum balls">
        <span className="text-xs font-bold text-ink-soft">Min balls</span>
        {board.sample_options.map(option => <button key={option} type="button" aria-pressed={option === (minimum ?? board.min_sample)}
          onClick={() => { if (option !== (minimum ?? board.min_sample)) onMinimum(option); }}
          className="rounded-full border border-hair px-2.5 py-1 text-xs font-semibold hover:border-turf aria-pressed:border-turf/40 aria-pressed:bg-turf-soft aria-pressed:text-turf-strong">
          {fmtInt(option)}+
        </button>)}
        {pending && <span role="status" className="text-xs text-muted">Updating…</span>}
      </div>}
      <p className="text-sm text-ink-soft">{report.explanation}</p>
      <ClaimComparisonChart r={report} color={C.turf} />
      {lead && <div className="overflow-x-auto rounded-lg border border-hair">
        <table className="w-full whitespace-nowrap text-left text-xs">
          <caption className="sr-only">Ranked IPL {board.subject_type}s</caption>
          <thead className="bg-chalk text-muted"><tr>
            <th scope="col" className="px-3 py-2">Rank</th><th scope="col" className="px-3 py-2">{person ? "Player" : board.subject_type === "team" ? "Team" : "Ground"}</th>
            <th scope="col" className="px-3 py-2 text-right">{board.metric_label}</th>
            {person && <th scope="col" className="px-3 py-2 text-right">{board.subject_type === "batter" ? "Runs / outs" : "Runs / wickets"}</th>}
            {board.sample_unit === "balls" && <th scope="col" className="px-3 py-2 text-right">Balls</th>}
            <th scope="col" className="px-3 py-2 text-right">Matches</th>
          </tr></thead>
          <tbody className="divide-y divide-hair">
            {board.rows.map(row => <tr key={row.id} className={row.rank === 1 ? "bg-turf-soft/40" : undefined}>
              <td className="num px-3 py-2 text-muted">{row.rank}</td>
              <th scope="row" className="px-3 py-2"><a className="text-turf-strong hover:underline" href={href(row.link_tab, [row.link_id], board.subject_type === "bowler" ? { role: "bowling" } : undefined)}>{row.label}</a>
                {row.secondary_label && row.secondary_label !== "Unknown" && <span className="ml-2 hidden font-normal text-muted sm:inline">{row.secondary_label}</span>}
              </th>
              <td className="num px-3 py-2 text-right font-bold">{value(row.value)}</td>
              {person && <td className="num px-3 py-2 text-right">{fmtInt(row.runs)} / {fmtInt(row.wickets_or_outs)}</td>}
              {board.sample_unit === "balls" && <td className="num px-3 py-2 text-right">{fmtInt(row.balls)}</td>}
              <td className="num px-3 py-2 text-right">{fmtInt(row.matches)}</td>
            </tr>)}
          </tbody>
        </table>
      </div>}
      <div className="flex flex-wrap gap-2">
        {comparison.length >= 2 && board.compare_query && <a className="cc-action primary"
          href={href("compare", [], { ...board.compare_query, ids: comparison.join(",") })}>
          Compare Top {comparison.length} <ArrowRight size={14} /></a>}
        {board.statsguru_query && <a className="cc-action" href={href("statsguru", [], board.statsguru_query)}>Explore in Statsguru <ArrowRight size={14} /></a>}
      </div>
    </div>
  </Card>;
}

function VerdictReport({ r, dim, actions, arrival }: { r: FactCheckResult; dim?: boolean; actions?: React.ReactNode; arrival?: JevRouteResponse | null }) {
  const s = verdictStyle(r.verdict);
  const st = r.statistics;
  const metric = r.primary_metric;
  const basis = r.comparison_lenses?.find(lens => lens.is_verdict_basis);
  const entities = claimEntities(r, arrival);
  const compareLink = <VerdictCompareLink result={r} players={arrival?.entities.players.map(player => ({
    id: player.player_id, name: player.display_name || player.full_name,
  }))} />;
  if (r.unmatched || r.parsed_intent.claim_type === "unsupported") return (
    <Card className={cx("border-l-4 border-l-slate-300 bg-slate-50", dim && "opacity-60")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Pill>Unable to test</Pill>
          {r.unsupported_filter && <Pill>Not in archive: {r.unsupported_filter}</Pill>}
        </div>
        {actions}
      </div>
      <h2 className="editorial-heading mt-2 text-2xl">{r.claim}</h2>
      <p className="mt-3 max-w-[70ch] font-semibold text-ink">{r.headline}</p>
      <p className="mt-2 max-w-[70ch] text-sm text-ink-soft">{r.explanation}</p>
      {compareLink && <div className="mt-3">{compareLink}</div>}
    </Card>
  );
  const explanation = r.explanation.trim().replace(/\s*\([^()]*\b(?:p\s*[=<>]|z\s*=|95% CI)[^()]*\)/gi, "");
  const comparator = r.comparator_label ?? "Reference";

  return (
    <Card className={cx("overflow-hidden p-0 transition-opacity", dim && "opacity-60")} pad={false}>
      <header className={cx("border-b px-4 py-4 sm:px-6 sm:py-5", s.bg, s.border)}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2"><VerdictBadge verdict={r.verdict} size="lg" /><ConfidencePill confidence={r.confidence} /></div>
          <div className="flex flex-wrap items-center gap-1.5">
            {r.supported !== false && <VerdictShare report={r} />}
            <CopySummaryButton result={r} compact />
            {actions}
          </div>
        </div>
        <p className="mt-3 text-sm font-medium text-ink-soft">“{r.claim}”</p>
        <h2 className="editorial-heading mt-1 max-w-[54ch] text-[clamp(1.55rem,3vw,2.25rem)] text-ink">{r.verdict_line || r.headline}</h2>
        <AppliedFilters filters={r.applied_filters} />
      </header>

      <div className="space-y-5 p-4 sm:p-6">
        <EvidenceStrip r={r} />
        {compareLink}
        {r.context_breakdown?.cells.length ? <ContextBreakdown context={r.context_breakdown} /> : null}
        <ClaimComparisonChart r={r} color={s.color} />
        {explanation && <section>
          <h3 className="text-base font-bold text-ink">Why the verdict</h3>
          <p className="mt-1 max-w-[82ch] text-sm leading-relaxed text-ink-soft">{explanation}</p>
        </section>}
        {st && <details className="group rounded-xl border border-hair bg-paper px-3 py-3 sm:px-4">
          <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold text-ink [&::-webkit-details-marker]:hidden">
            <ChevronDown size={15} className="shrink-0 group-open:rotate-180" aria-hidden="true" />How sure are we?
          </summary>
          <div className="mt-3 space-y-4 border-t border-hair pt-3">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <StatBox label="p-value" value={fmtP(st.p_value)} sub={metric?.label} />
              <StatBox label="z-score" value={fmtNum(st.z_score, 2)} sub={comparator} />
              <StatBox label="Effect size" value={metric && isNum(metric.delta) ? metricDelta(metric) : "—"} />
              <StatBox label="95% CI" value={isNum(st.ci_low) && isNum(st.ci_high) ? `${fmtNum(st.ci_low)}–${fmtNum(st.ci_high)}` : "—"}
                sub={r.parsed_intent.claim_type === "player_comparison" ? "Player-to-player gap" : metric?.label} small />
            </div>
            {isNum(basis?.secondary_p_value) && <p className="text-xs text-muted">
              Dismissal-rate p-value <strong className="num text-ink">{fmtP(basis.secondary_p_value)}</strong>
            </p>}
            {metric && r.parsed_intent.claim_type !== "player_comparison" && isNum(st.ci_low) && isNum(st.ci_high) &&
              <CIBar metric={metric} lo={st.ci_low} hi={st.ci_high} color={s.color} comparator={comparator} />}
            {r.secondary_metrics.length > 0 && <div className="grid gap-2 sm:grid-cols-3">{r.secondary_metrics.map(m => <MetricCard key={m.label} m={m} />)}</div>}
          </div>
        </details>}
        <details className="group rounded-xl border border-hair bg-paper px-3 py-3 sm:px-4">
          <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold text-ink [&::-webkit-details-marker]:hidden">
            <ChevronDown size={15} className="shrink-0 group-open:rotate-180" aria-hidden="true" />How we read your claim
          </summary>
          <div className="mt-3 space-y-3 border-t border-hair pt-3">
            <ClaimInterpretation report={r} arrival={arrival} />
            {entities.length > 0 && <nav aria-label="Resolved cricket entities" className="flex flex-wrap gap-1.5">
              {entities.map(([url, label]) => <a key={url} href={url} className="inline-flex rounded-full border border-hair bg-paper px-2.5 py-1 text-xs font-semibold text-turf-strong hover:border-turf hover:underline">{label}</a>)}
            </nav>}
          </div>
        </details>
      </div>
    </Card>
  );
}

function StatBox({ label, value, sub, accent, small }: { label: string; value: string; sub?: string; accent?: boolean; small?: boolean }) {
  return (
    <div className="rounded-xl border border-hair bg-chalk/60 p-3">
      <div className="text-xs font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-1 font-semibold leading-tight", small ? "text-[15px]" : "text-[20px]", accent ? "text-turf" : "text-ink")}>{value}</div>
      {sub && <div className="mt-0.5 text-xs text-muted">{sub}</div>}
    </div>
  );
}

function CIBar({ metric, lo, hi, color, comparator }: { metric: ClaimMetric; lo: number; hi: number; color: string; comparator: string }) {
  const pts = [lo, hi, metric.actual, metric.baseline].filter(isNum);
  const min = Math.min(...pts);
  const max = Math.max(...pts);
  const pad = (max - min) * 0.25 || 1;
  const a = min - pad;
  const b = max + pad;
  const x = (v: number) => `${((v - a) / (b - a)) * 100}%`;
  return (
    <div className="rounded-xl border border-hair p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-1 text-xs">
        <span className="font-semibold text-ink">95% confidence interval · {metric.label}</span>
        {isNum(metric.baseline) && <span className="text-muted">{comparator} · {metricValue(metric, true)}</span>}
      </div>
      <div className="ci-ruler relative h-10">
        <div className="absolute inset-x-0 top-1/2 h-px bg-hair" />
        <div className="absolute top-1/2 h-2.5 -translate-y-1/2 rounded-full opacity-30" style={{ left: x(lo), width: `calc(${x(hi)} - ${x(lo)})`, background: color }} />
        {isNum(metric.actual) && <div className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow" style={{ left: x(metric.actual), background: color }} />}
        {isNum(metric.baseline) && (
          <div className="absolute top-0 h-full -translate-x-1/2 border-l-2 border-dashed border-ink" style={{ left: x(metric.baseline) }} />
        )}
      </div>
      <div className="num mt-1 flex justify-between text-xs text-muted">
        <span>{fmtNum(a)}</span>
        <span>{fmtNum(b)}</span>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- Batch mode

function BatchForm({ text, setText, pending, onReview }: { text: string; setText: (text: string) => void; pending: boolean; onReview: (text: string) => void }) {
  const length = text.trim().length;
  const overLimit = length > BATCH_MAX;
  const ready = !pending && length >= BATCH_MIN && !overLimit;
  return <form className="mt-3" onSubmit={event => { event.preventDefault(); if (ready) onReview(text); }}>
    <textarea value={text} rows={5} onChange={event => setText(event.target.value)}
      onKeyDown={event => { if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && ready) { event.preventDefault(); onReview(text); } }}
      className="w-full resize-y rounded-lg bg-white p-3 text-sm leading-relaxed text-ink outline-none focus:ring-2 focus:ring-turf"
      placeholder="Paste commentary, one remark per line." aria-label="Commentary transcript to fact-check" />
    <div className="mt-2 flex flex-wrap items-center gap-2">
      <button type="submit" className="cc-action primary" disabled={!ready}>
        {pending ? <LoaderCircle size={15} className="animate-spin" /> : <ListChecks size={15} />} Review lines
      </button>
      {SAMPLE_TRANSCRIPTS.map(sample => <button key={sample.label} type="button" disabled={pending}
        onClick={() => { setText(sample.text); onReview(sample.text); }}
        className="inline-flex items-center gap-1.5 rounded-full border border-white/25 px-2.5 py-1 text-xs text-white/90 hover:border-white/60 disabled:opacity-60">
        <FileText size={12} />{sample.label}
      </button>)}
      <span className={cx("num text-xs sm:ml-auto", overLimit ? "text-red-200" : "text-white/75")}>{fmtInt(length)}/{fmtInt(BATCH_MAX)} characters</span>
    </div>
  </form>;
}

function TranscriptTriage({ data, selected, onToggle, onVerify, pending }: {
  data: JevTranscriptTriageResponse; selected: number[]; onToggle: (index: number) => void; onVerify: () => void; pending: boolean;
}) {
  const isJev = data.decision.source === "jev";
  const canVerify = data.lines.filter(line => selected.includes(line.index)).map(line => line.text).join("\n").length >= BATCH_MIN;
  const probabilities = new Map(isJev ? data.decision.answers.flatMap(answer => answer.type === "noul" ? [[answer.name, answer.noul] as const] : []) : []);
  return <Card className="space-y-3">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div>
        <h2 className="font-editorial text-2xl font-semibold">Transcript triage</h2>
        <p className="mt-1 text-xs text-muted">{isJev ? "Jev classification" : "Keyword parser · deterministic fallback"} · {fmtCount(data.input_segments, "input segments")} · Select up to {VERIFY_MAX} to verify.</p>
      </div>
      <button type="button" className="cc-action primary" disabled={pending || !canVerify} onClick={onVerify}>
        {pending ? <LoaderCircle size={14} className="animate-spin" /> : <ArrowRight size={14} />}Verify selected ({selected.length})
      </button>
    </div>
    {data.input_segments > TRIAGE_MAX && <p className="text-xs text-amber">Showing the first {TRIAGE_MAX} segments. Split the transcript to review the rest.</p>}
    <ul className="space-y-1.5">
      {data.lines.map(line => {
        const checkable = probabilities.get(`line_${line.index}_testable`);
        const sarcastic = probabilities.get(`line_${line.index}_sarcastic`);
        const showSarcasm = isNum(sarcastic) ? sarcastic >= 0.25 : line.is_sarcastic;
        const tone = showSarcasm ? "amber" : line.is_testable ? "turf" : "slate";
        const checked = selected.includes(line.index);
        return <li key={line.index}>
          <label className={cx("flex cursor-pointer items-start gap-2 rounded-lg border p-2.5", tone === "amber" ? "border-amber/30 bg-amber-soft/50" : tone === "turf" ? "border-turf/20 bg-turf-soft/50" : "border-hair bg-chalk")}>
            <input className="mt-1 h-4 w-4 shrink-0 accent-turf" type="checkbox" checked={checked}
              disabled={pending || (!checked && selected.length >= VERIFY_MAX)} onChange={() => onToggle(line.index)} />
            <span className="min-w-0 space-y-1">
              <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                <Pill tone={tone}>{showSarcasm ? isNum(sarcastic) ? `${fmtProb(sarcastic, 0)} sarcastic` : "Sarcastic" : line.is_testable ? "Checkable claim" : "Opinion / noise"}</Pill>
                {line.is_testable && isNum(checkable) && <span className="num text-muted">{fmtProb(checkable, 0)} checkable</span>}
              </span>
              <span className="block break-words text-sm text-ink"><span className="num mr-2 text-xs text-muted">{line.index + 1}</span>{line.text}</span>
            </span>
          </label>
        </li>;
      })}
    </ul>
  </Card>;
}

/** Semicircle gauge: the arc fills to the accuracy score, coloured by how much of the commentary held up. */
function AccuracyGauge({ value }: { value: number | null }) {
  const r = 70;
  const len = Math.PI * r;
  const v = isNum(value) ? Math.max(0, Math.min(100, value)) : 0;
  const color = !isNum(value) ? C.baseline : v >= 70 ? C.turf : v >= 40 ? C.amber : C.crimson;
  return (
    <div className="relative mx-auto w-[184px]">
      <svg viewBox="0 0 184 104" className="w-full" aria-hidden>
        <path d={`M 22 92 A ${r} ${r} 0 0 1 162 92`} fill="none" stroke={C.grid} strokeWidth={14} strokeLinecap="round" />
        {isNum(value) && v > 0 && (
          <path d={`M 22 92 A ${r} ${r} 0 0 1 162 92`} fill="none" stroke={color} strokeWidth={14} strokeLinecap="round" strokeDasharray={`${(v / 100) * len} ${len}`} />
        )}
      </svg>
      <div className="absolute inset-x-0 bottom-0 text-center">
        <div className="num text-[34px] font-semibold leading-none" style={{ color: isNum(value) ? color : C.muted }}>
          {isNum(value) ? `${value.toFixed(1)}%` : "—"}
        </div>
        <div className="mt-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Accuracy</div>
      </div>
    </div>
  );
}

function BatchReport({ b, dim, indices }: { b: BatchFactCheckResponse; dim?: boolean; indices: number[] }) {
  const byIndex = new Map(b.results.map(result => [result.segment_index, result]));
  const segments = b.triage ?? b.results.map(result => ({ index: result.segment_index, text: result.segment_text })).sort((a, b) => a.index - b.index);
  const firstTested = segments.find(segment => byIndex.get(segment.index)?.tested)?.index;
  const counted = VERDICT_ORDER.map((v) => ({ v, n: b.counts[v] ?? 0 }));
  const totalCounted = counted.reduce((a, c) => a + c.n, 0);

  return (
    <div className={cx("space-y-4 transition-opacity", dim && "opacity-60")}>
      <Card className="overflow-hidden p-0" pad={false}>
        <div className="grid gap-6 p-6 md:grid-cols-[220px_1fr] md:items-center">
          <AccuracyGauge value={b.accuracy_score} />
          <div className="min-w-0">
            <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-turf">Transcript scorecard</div>
            <h2 className="mt-1 text-[22px] font-extrabold leading-snug tracking-tight text-ink">
              {isNum(b.accuracy_score)
                ? `${b.accuracy_score.toFixed(1)}% of the decided claims held up`
                : b.tested_claims > 0
                  ? "No claim could be decided either way"
                  : "No testable claims found"}
            </h2>
            <p className="mt-1 text-[13px] leading-relaxed text-ink-soft">
              Confirmed counts in full, Partially True counts half and Busted counts zero. Unproven and Small Sample lines are left out of the score, because the data can't call them either way.
            </p>
            <div className="mt-4 flex flex-wrap gap-x-6 gap-y-2 text-[13px]">
              <span>
                <span className="num text-[18px] font-semibold text-ink">{fmtCount(b.input_segments ?? b.total_segments, "segments")}</span> <span className="text-muted">submitted</span>
              </span>
              <span>
                <span className="num text-[18px] font-semibold text-turf">{fmtCount(b.tested_claims, "claims")}</span> <span className="text-muted">tested</span>
              </span>
              <span>
                <span className="num text-[18px] font-semibold text-ink-soft">{fmtInt(b.skipped_segments)}</span> <span className="text-muted">skipped as filler</span>
              </span>
              <span>
                <span className="num text-[18px] font-semibold text-ink">{fmtInt(b.decided_claims)}</span> <span className="text-muted">decided</span>
              </span>
            </div>
          </div>
        </div>
        <div className="border-t border-hair bg-chalk/60 px-6 py-4">
          {totalCounted > 0 && (
            <div className="mb-3 flex h-2 overflow-hidden rounded-full bg-slate-200">
              {counted
                .filter((c) => c.n > 0)
                .map((c) => (
                  <div key={c.v} className="h-full" style={{ width: `${(c.n / totalCounted) * 100}%`, background: VERDICT_STYLE[c.v].color }} title={`${c.v}: ${c.n}`} />
                ))}
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            {counted.map(({ v, n }) => {
              const st = VERDICT_STYLE[v];
              const Icon = st.icon;
              return (
                <span key={v} title={st.blurb} className={cx("inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12px] font-semibold", n > 0 ? cx(st.bg, st.text, st.border) : "border-hair bg-white text-muted opacity-70")}>
                  <Icon size={13} strokeWidth={2.5} />
                  {v === "PARTIALLY TRUE" ? "Partially True" : v === "SMALL SAMPLE" ? "Small Sample" : v.charAt(0) + v.slice(1).toLowerCase()}
                  <span className="num">{n}</span>
                </span>
              );
            })}
          </div>
        </div>
      </Card>

      {b.segments_over_cap.length > 0 && (
        <div className="rounded-xl border border-amber/30 bg-amber-soft/60 px-4 py-3 text-[13px] text-amber">
          Only the first {b.max_claims} lines are checked per transcript; {b.segments_over_cap.length} more {b.segments_over_cap.length === 1 ? "line was" : "lines were"} not read. Split a long transcript into parts to check the rest.
        </div>
      )}

      <div className="space-y-3">
        {segments.map(segment => {
          const item = byIndex.get(segment.index);
          const line = (indices[segment.index] ?? segment.index) + 1;
          return item?.tested
            ? <BatchClaimCard key={segment.index} r={{ ...item, claim: item.segment_text || segment.text }} index={line} defaultOpen={segment.index === firstTested} />
            : <div key={segment.index} className="flex flex-wrap items-center gap-2 rounded-lg border border-hair bg-chalk px-3 py-2 text-sm">
              <span className="num text-xs text-muted">{line}</span><Pill>Unable to test</Pill>
              <span className="min-w-0 flex-1 break-words">{item?.segment_text || segment.text}</span>
              {item?.headline && <p className="basis-full text-xs text-ink-soft">{item.headline}</p>}
            </div>;
        })}
      </div>
    </div>
  );
}

function BatchClaimCard({ r, index, defaultOpen }: { r: BatchFactCheckResult; index: number; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(!!defaultOpen);
  const s = verdictStyle(r.verdict);
  if (open) {
    return (
      <VerdictReport
        r={r}
        actions={
          <button
            type="button"
            onClick={() => setOpen(false)}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-semibold text-ink-soft hover:bg-white/70 hover:text-ink"
            aria-expanded
          >
            Collapse <ChevronDown size={13} className="rotate-180" />
          </button>
        }
      />
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-hair bg-paper p-3 transition hover:border-turf/40" style={{ borderLeft: `4px solid ${s.color}` }}>
      <button type="button" onClick={() => setOpen(true)} className="flex min-w-0 basis-full items-center gap-2 text-left sm:flex-1" aria-expanded={false}>
        <span className="num w-6 shrink-0 text-center text-[12px] font-semibold text-muted">{index}</span>
        <span className="shrink-0">
          <VerdictBadge verdict={r.verdict} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[14px] font-bold text-ink">“{r.claim}”</span>
          <span className="block truncate text-[12px] text-ink-soft">{r.headline}</span>
        </span>
        <ChevronDown size={16} className="shrink-0 text-muted" />
      </button>
      <VerdictShare report={r} />
      <CopySummaryButton result={r} compact />
    </div>
  );
}
