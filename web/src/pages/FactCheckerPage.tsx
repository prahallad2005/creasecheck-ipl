import { useEffect, useRef, useState, type FormEvent } from "react";
import { Bar, CartesianGrid, Cell, ComposedChart, LabelList, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowRight, ChevronDown, FileText, ListChecks, LoaderCircle, MessageSquareQuote, Scale, Sparkles } from "lucide-react";
import { getLatestJevRoute } from "../components/CommandPalette";
import { ReadStrip } from "../components/ReadStrip";
import { ShareCardButton } from "../components/ShareCardButton";
import { AsyncBlock, C, Card, ChartLegend, Delta, EmptyState, ErrorBanner, Pill, Skeleton, axisProps, cx, tooltipProps } from "../components/ui";
import { ConfidencePill, CopySummaryButton, VERDICT_STYLE, VerdictBadge, verdictStyle } from "../components/Verdict";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtP, fmtProb, isNum } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { href, navigate, type Route } from "../lib/router";
import type { BatchFactCheckResponse, BatchFactCheckResult, ClaimMetric, FactCheckResult, JevChip, JevDecision, JevRouteResponse, JevTranscriptTriageResponse, Verdict } from "../types/api";

const EXAMPLES = [
  "Virat Kohli struggles against left-arm spin in the middle overs",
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
  { value: "single", label: "Single claim", icon: MessageSquareQuote },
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
  era_scoring_shift: "Era scoring shift",
  player_clutch_wpa: "Clutch impact (WPA)",
  playoff_performance: "Playoff & knockout record",
  franchise_performance: "Franchise record & rivalry",
  player_pacing: "Innings pacing & settling",
  player_form_shift: "Career form shift",
  left_right_partnership: "Left-right batting partnership",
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
  const [text, setText] = useState(urlClaim);
  const [result, setResult] = useState<FactCheckResult | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);
  const reportRef = useRef<HTMLDivElement>(null);
  const ctrlRef = useRef<AbortController | null>(null);
  const featured = useAsync((s) => api.featuredClaims(s), "featured");
  const health = useAsync((s) => api.health(s), "health");
  const jevOn = health.data?.jev_enabled === true;
  const [mode, setMode] = useState<Mode>(route.query.get("mode") === "batch" ? "batch" : "single");
  const [showAllExamples, setShowAllExamples] = useState(false);
  const [batchText, setBatchText] = useState("");
  const [batch, setBatch] = useState<BatchFactCheckResponse | null>(null);
  const [batchError, setBatchError] = useState<unknown>(null);
  const [batchPending, setBatchPending] = useState(false);
  const [batchSubmitted, setBatchSubmitted] = useState("");
  const triage = useRunner<{ input: string; result: JevTranscriptTriageResponse }>();
  const [selectedLines, setSelectedLines] = useState<number[]>([]);
  const reviewed = triage.data?.input === batchText ? triage.data.result : null;
  const batchCtrlRef = useRef<AbortController | null>(null);

  const runBatch = (raw: string) => {
    const t = raw.trim();
    if (t.length < BATCH_MIN || t.length > BATCH_MAX) return;
    batchCtrlRef.current?.abort();
    const ctrl = new AbortController();
    batchCtrlRef.current = ctrl;
    setBatchPending(true);
    setBatchSubmitted(t);
    setBatchError(null);
    api
      .factCheckBatch(t, ctrl.signal)
      .then((r) => {
        if (ctrl.signal.aborted) return;
        setBatch(r);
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
    const lines = transcriptLines(input);
    if (!lines.length || lines.length > TRIAGE_MAX || input.trim().length > BATCH_MAX) return;
    triage.run(async signal => {
      const response = await api.jevTriageTranscript(lines, signal);
      if (!signal.aborted) setSelectedLines(response.lines.filter(line => line.is_testable).slice(0, VERIFY_MAX).map(line => line.index));
      return { input, result: response };
    });
  }

  function toggleLine(index: number) {
    setSelectedLines(current => current.includes(index) ? current.filter(line => line !== index) : [...current, index]);
  }


  const run = (claim: string) => {
    const c = claim.trim();
    if (c.length < 3 || c.length > 500) return;
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    setPending(true);
    setError(null);
    api
      .factCheck(c, ctrl.signal)
      .then((r) => {
        if (ctrl.signal.aborted) return;
        setResult(r);
        setPending(false);
        requestAnimationFrame(() => reportRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return;
        setError(e);
        setPending(false);
      });
  };

  // Deep link: #/fact-check?claim=... runs on arrival.
  useEffect(() => {
    if (urlClaim) {
      setMode("single");
      setText(urlClaim);
      run(urlClaim);
    }
    return () => ctrlRef.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlClaim]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim().length < 3) return;
    if (text.trim() === urlClaim) run(text);
    else navigate("fact-check", [], { claim: text.trim() });
  };

  const showFeatured = (c: FactCheckResult) => {
    ctrlRef.current?.abort();
    setPending(false);
    setMode("single");
    setText(c.claim);
    setResult(c);
    setError(null);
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
              <Sparkles size={12} /> Jev semantic router on
            </div>
          )}
          <h1 className="mt-2 font-editorial text-[clamp(2rem,5vw,3.25rem)] font-semibold leading-[1.07] tracking-tight">Test what the commentators say.</h1>
          <p className="mt-4 max-w-[56ch] text-[14px] leading-relaxed text-[#dee6db] sm:text-[15px]">
            {mode === "single"
              ? "Check a cricket claim against the IPL ball-by-ball archive. See the league baseline, the sample size and whether the difference holds up."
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
                  onClick={() => setMode(o.value)}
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
              placeholder="e.g. Kohli struggles against left-arm spin in the middle overs"
              className="h-11 min-w-0 flex-1 rounded-md bg-white px-2.5 text-sm text-ink outline-none placeholder:text-muted"
              aria-label="Claim to fact-check"
            />
            <button
              type="submit"
              disabled={pending || text.trim().length < 3}
              className="inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-md bg-turf px-5 text-sm font-bold text-white transition hover:bg-[#0a5e58] disabled:bg-[#477264]"
            >
              {pending ? <LoaderCircle size={18} className="animate-spin" /> : <ArrowRight size={17} />}
              {pending ? "Checking…" : "Fact-check"}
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
          onVerify={() => runBatch(reviewed.lines.filter(line => selectedLines.includes(line.index)).map(line => line.text).join("\n"))} />}
      </>}

      <div ref={reportRef} className="scroll-mt-[calc(var(--header-h,100px)+1rem)] empty:hidden">
        {mode === "single" ? (
          <>
            {error != null && <ErrorBanner error={error} onRetry={() => run(text)} />}
            {pending && !result && <ReportSkeleton />}
            {result && <VerdictReport r={result} dim={pending} arrival={result.claim === urlClaim ? arrival : null} />}
          </>
        ) : (
          <>
            {batchError != null && <ErrorBanner error={batchError} onRetry={() => runBatch(batchSubmitted)} />}
            {batchPending && !batch && <ReportSkeleton />}
            {batch && <BatchReport b={batch} dim={batchPending} />}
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
                const selected = result?.claim === c.claim;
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
                      <span className="num text-[11px] text-muted">
                        n={fmtInt(c.statistics?.sample_size)} {c.statistics?.sample_unit}
                      </span>
                    </div>
                    <div className="font-editorial text-[23px] font-semibold leading-[1.17] tracking-tight text-ink">“{c.claim}”</div>
                    <div className="mt-2 line-clamp-2 text-[13px] leading-relaxed text-ink-soft">{c.headline}</div>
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
  return isNum(value) ? `${fmtNum(value)}${metric.unit ?? ""}` : "—";
}

function VerdictShare({ report }: { report: FactCheckResult }) {
  const metric = report.primary_metric;
  return <ShareCardButton title={report.claim} eyebrow="CreaseCheck verdict" verdict={report.verdict}
    heroStat={metric ? metricValue(metric) : undefined} heroLabel={metric?.label}
    subStats={metric ? [{ label: "Baseline", value: metricValue(metric, true) }] : []}
    footer={report.headline} filename="creasecheck-verdict" />;
}

function claimEntities(report: FactCheckResult, arrival?: JevRouteResponse | null) {
  const entities = report.parsed_intent.entities;
  const links = new Map<string, string>();
  function add(tab: "players" | "teams" | "grounds", id: unknown, label = id) {
    if (typeof id === "string" && id && typeof label === "string" && label) links.set(href(tab, [id]), label);
  }
  add("players", entities.player_id, entities.player);
  add("players", entities.bowler_id, entities.bowler);
  for (const key of ["team", "opponent", "opposition"] as const) add("teams", entities[key]);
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
  return <ReadStrip decision={decision} chips={chips} summary={sarcasm?.type === "noul" || flip || intent.sarcastic ? <div className="flex flex-wrap items-center gap-2">
    {sarcasm?.type === "noul" && <span className="num">{fmtProb(sarcasm.noul, 0)} likely sarcastic</span>}
    {flip ? <Pill tone="amber">Sarcasm flip applied</Pill> : intent.sarcastic && <Pill tone="amber">Sarcasm considered in the reading</Pill>}
  </div> : undefined} />;
}

function VerdictReport({ r, dim, actions, arrival }: { r: FactCheckResult; dim?: boolean; actions?: React.ReactNode; arrival?: JevRouteResponse | null }) {
  const s = verdictStyle(r.verdict);
  const st = r.statistics;
  const chart = r.comparison_chart ?? [];
  const baselines = chart.map((c) => c.baseline).filter(isNum);
  const singleBaseline = baselines.length > 0 && baselines.every((b) => Math.abs(b - baselines[0]) < 1e-9) ? baselines[0] : null;
  const entities = claimEntities(r, arrival);
  const metric = r.primary_metric;
  const explanation = r.explanation.replace(/\s*\([^()]*\b(?:p\s*[=<>]|z\s*=|95% CI)[^()]*\)/gi, "");

  return (
    <Card className={cx("overflow-hidden p-0 transition-opacity", dim && "opacity-60")} pad={false}>
      <header className={cx("border-b px-4 py-4 sm:px-6 sm:py-5", s.bg, s.border)}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2"><VerdictBadge verdict={r.verdict} size="lg" /><ConfidencePill confidence={r.confidence} /></div>
          <div className="flex flex-wrap items-center gap-1.5">
            {r.supported !== false && <VerdictShare report={r} />}
            <CopySummaryButton result={r} />
            {actions}
          </div>
        </div>
        <p className="mt-3 text-sm font-medium text-ink-soft">“{r.claim}”</p>
        <h2 className="editorial-heading mt-1 text-[clamp(1.65rem,3vw,2.35rem)] text-ink">{r.headline}</h2>
        {metric && <div className="mt-3 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm text-ink-soft">
          <strong className={cx("num text-3xl font-semibold", s.text)}>{metricValue(metric)}</strong>
          <span className="font-semibold text-ink">{metric.label}</span>
          {isNum(metric.baseline) && <span>Baseline <strong className="num">{metricValue(metric, true)}</strong></span>}
          {st && <span className="num text-xs">{fmtInt(st.sample_size)} {st.sample_unit}</span>}
        </div>}
        {explanation && explanation !== r.headline && <p className="mt-2 max-w-[78ch] text-sm leading-relaxed text-ink-soft">{explanation}</p>}
        {entities.length > 0 && <nav aria-label="Resolved cricket entities" className="mt-3 flex flex-wrap gap-1.5">
          {entities.map(([url, label]) => <a key={url} href={url} className="inline-flex rounded-full border border-hair bg-paper px-2.5 py-1 text-xs font-semibold text-turf-strong hover:border-turf hover:underline">{label}</a>)}
        </nav>}
      </header>

      <div className="space-y-4 p-4 sm:p-6">
        <ClaimInterpretation report={r} arrival={arrival} />
        {chart.length > 0 && (
        <div className="min-w-0 rounded-xl border border-hair p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-bold">{r.chart_metric_label || r.primary_metric?.label} — tested split vs comparisons</div>
              <div className="text-xs text-muted">Highlighted bar is the split the claim is about.</div>
            </div>
            <ChartLegend
              items={[
                { label: "Tested split", color: s.color },
                { label: "Comparison", color: C.baseline },
                { label: "Baseline", color: C.ink, dashed: true },
              ]}
            />
          </div>
          <ResponsiveContainer width="100%" height={Math.max(220, chart.length * 44 + 40)}>
              <ComposedChart data={chart} layout="vertical" margin={{ top: 20, right: 49, bottom: 4, left: 0 }}>
                <CartesianGrid horizontal={false} stroke={C.grid} />
                <XAxis type="number" {...axisProps} domain={[0, "auto"]} />
                <YAxis type="category" dataKey="label" width="auto" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans, sans-serif", fill: C.inkSoft }} />
                <Tooltip
                  {...tooltipProps}
                  formatter={(v, name) => [fmtNum(Number(v)), name === "value" ? r.chart_metric_label || "Value" : "Baseline"]}
                  labelFormatter={(l, p) => {
                    const sample = p?.[0]?.payload?.sample;
                    return `${l}${isNum(sample) ? ` · n=${fmtInt(sample)}` : ""}`;
                  }}
                />
                <Bar dataKey="value" radius={[0, 6, 6, 0]} barSize={22} isAnimationActive={false}>
                  {chart.map((c) => (
                    <Cell key={c.label} fill={c.highlight ? s.color : C.baseline} />
                  ))}
                  <LabelList dataKey="value" position="right" formatter={(v) => fmtNum(Number(v))} style={{ fontSize: 11, fontFamily: "JetBrains Mono", fill: C.inkSoft }} />
                </Bar>
                {singleBaseline !== null ? (
                  <ReferenceLine x={singleBaseline} stroke={C.ink} strokeDasharray="4 3" label={{ value: `Baseline ${fmtNum(singleBaseline)}`, position: "top", fontSize: 10, fill: C.ink }} />
                ) : (
                  <Line dataKey="baseline" stroke={C.ink} strokeDasharray="4 3" dot={{ r: 3, fill: C.ink }} isAnimationActive={false} />
                )}
              </ComposedChart>
          </ResponsiveContainer>
        </div>
        )}
        {st && <details className="group rounded-xl border border-hair bg-paper px-3 py-3 sm:px-4">
          <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold text-ink [&::-webkit-details-marker]:hidden">
            <ChevronDown size={15} className="shrink-0 group-open:rotate-180" aria-hidden="true" />
            The stats (p-value, z-score &amp; methodology)
          </summary>
          <div className="mt-3 space-y-4 border-t border-hair pt-3">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <StatBox label="p-value" value={fmtP(st.p_value)} />
              <StatBox label="z-score" value={fmtNum(st.z_score, 2)} sub="vs baseline" />
              <StatBox label="Effect size" value={metric && isNum(metric.delta) ? `${fmtNum(metric.delta)}${metric.unit === "%" ? " pp" : metric.unit}` : "—"} sub="Actual minus baseline" />
              <StatBox label="95% CI" value={isNum(st.ci_low) && isNum(st.ci_high) ? `${fmtNum(st.ci_low)}–${fmtNum(st.ci_high)}` : "—"} sub={metric?.label} small />
            </div>
            {metric && isNum(st.ci_low) && isNum(st.ci_high) && <CIBar metric={metric} lo={st.ci_low} hi={st.ci_high} color={s.color} />}
            {r.secondary_metrics.length > 0 && <div className="grid gap-2 sm:grid-cols-3">{r.secondary_metrics.map(m => <MetricCard key={m.label} m={m} />)}</div>}
            <p className="max-w-[82ch] text-sm leading-relaxed text-ink-soft">{r.explanation}</p>
          </div>
        </details>}
      </div>
    </Card>
  );
}

function StatBox({ label, value, sub, accent, small }: { label: string; value: string; sub?: string; accent?: boolean; small?: boolean }) {
  return (
    <div className="rounded-xl border border-hair bg-chalk/60 p-3">
      <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-1 font-semibold leading-tight", small ? "text-[15px]" : "text-[20px]", accent ? "text-turf" : "text-ink")}>{value}</div>
      {sub && <div className="mt-0.5 truncate text-[11px] text-muted">{sub}</div>}
    </div>
  );
}

/** Draws the primary metric's 95% CI against the league baseline on one shared scale. */
function CIBar({ metric, lo, hi, color }: { metric: ClaimMetric; lo: number; hi: number; color: string }) {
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
        <span className="text-muted">Does the interval clear the league line?</span>
      </div>
      <div className="ci-ruler relative h-10">
        <div className="absolute inset-x-0 top-1/2 h-px bg-hair" />
        <div className="absolute top-1/2 h-2.5 -translate-y-1/2 rounded-full opacity-30" style={{ left: x(lo), width: `calc(${x(hi)} - ${x(lo)})`, background: color }} />
        {isNum(metric.actual) && <div className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow" style={{ left: x(metric.actual), background: color }} />}
        {isNum(metric.baseline) && (
          <div className="absolute top-0 h-full -translate-x-1/2 border-l-2 border-dashed border-ink" style={{ left: x(metric.baseline) }}>
            <span className="absolute -top-1 left-0 -translate-x-1/2 whitespace-nowrap rounded bg-white px-1 text-[10px] font-semibold text-ink">League</span>
          </div>
        )}
      </div>
      <div className="num mt-1 flex justify-between text-[11px] text-muted">
        <span>{fmtNum(a)}</span>
        <span>{fmtNum(b)}</span>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- Batch mode

function transcriptLines(text: string) {
  return text.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
}

function BatchForm({ text, setText, pending, onReview }: { text: string; setText: (text: string) => void; pending: boolean; onReview: (text: string) => void }) {
  const length = text.trim().length;
  const count = transcriptLines(text).length;
  const overLimit = length > BATCH_MAX || count > TRIAGE_MAX;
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
      <span className={cx("num text-xs sm:ml-auto", overLimit ? "text-red-200" : "text-white/75")}>{count}/{TRIAGE_MAX} lines · {fmtInt(length)}/{fmtInt(BATCH_MAX)} characters</span>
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
        <p className="mt-1 text-xs text-muted">{isJev ? "Jev classification" : "Keyword parser · deterministic fallback"} · Select up to {VERIFY_MAX} lines to verify.</p>
      </div>
      <button type="button" className="cc-action primary" disabled={pending || !canVerify} onClick={onVerify}>
        {pending ? <LoaderCircle size={14} className="animate-spin" /> : <ArrowRight size={14} />}Verify selected ({selected.length})
      </button>
    </div>
    <ul className="space-y-1.5">
      {data.lines.map(line => {
        const tone = line.is_sarcastic ? "amber" : line.is_testable ? "turf" : "slate";
        const checkable = probabilities.get(`line_${line.index}_testable`);
        const sarcastic = probabilities.get(`line_${line.index}_sarcastic`);
        const checked = selected.includes(line.index);
        return <li key={line.index}>
          <label className={cx("flex cursor-pointer items-start gap-2 rounded-lg border p-2.5", tone === "amber" ? "border-amber/30 bg-amber-soft/50" : tone === "turf" ? "border-turf/20 bg-turf-soft/50" : "border-hair bg-chalk")}>
            <input className="mt-1 h-4 w-4 shrink-0 accent-turf" type="checkbox" checked={checked}
              disabled={pending || (!checked && selected.length >= VERIFY_MAX)} onChange={() => onToggle(line.index)} />
            <span className="min-w-0 space-y-1">
              <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                <Pill tone={tone}>{line.is_sarcastic ? "Sarcastic" : line.is_testable ? "Checkable claim" : "Opinion / noise"}</Pill>
                {isNum(checkable) && <span className="num text-muted">{fmtProb(checkable, 0)} checkable</span>}
                {isNum(sarcastic) && <span className="num text-muted">{fmtProb(sarcastic, 0)} sarcastic</span>}
              </span>
              <span className="block break-words text-sm text-ink">{line.text}</span>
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

function BatchReport({ b, dim }: { b: BatchFactCheckResponse; dim?: boolean }) {
  const tested = b.results.filter((r) => r.tested);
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
                <span className="num text-[18px] font-semibold text-ink">{fmtInt(b.total_segments)}</span> <span className="text-muted">lines read</span>
              </span>
              <span>
                <span className="num text-[18px] font-semibold text-turf">{fmtInt(b.tested_claims)}</span> <span className="text-muted">claims tested</span>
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

      {tested.length === 0 ? (
        <EmptyState title="Nothing in this transcript could be tested" hint="Claims about a player against a bowling type, in a phase, at a ground, or a ground's chasing or scoring bias are the patterns CreaseCheck can test." />
      ) : (
        <div className="space-y-3">
          {tested.map((r, i) => (
            <BatchClaimCard key={`${r.segment_index}-${r.claim}`} r={r} index={i + 1} defaultOpen={i === 0} />
          ))}
        </div>
      )}

      {b.untested.length > 0 && (
        <details className="group rounded-xl border border-hair bg-white px-4 py-3">
          <summary className="flex cursor-pointer list-none items-center gap-2 text-[13px] font-semibold text-ink-soft">
            <ChevronDown size={15} className="transition-transform group-open:rotate-180" />
            {b.untested.length} {b.untested.length === 1 ? "line" : "lines"} skipped: no testable claim
          </summary>
          <ul className="mt-2 space-y-1 border-t border-hair pt-2">
            {b.untested.map((u, i) => (
              <li key={i} className="text-[13px] italic leading-relaxed text-muted">
                “{u}”
              </li>
            ))}
          </ul>
        </details>
      )}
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
