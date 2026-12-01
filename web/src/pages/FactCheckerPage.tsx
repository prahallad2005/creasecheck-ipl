import { useEffect, useRef, useState, type FormEvent } from "react";
import { Bar, CartesianGrid, Cell, ComposedChart, LabelList, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowRight, ChevronDown, FileText, ListChecks, LoaderCircle, MessageSquareQuote, Scale, Sparkles } from "lucide-react";
import { AsyncBlock, C, Card, ChartLegend, Delta, EmptyState, ErrorBanner, Pill, Skeleton, axisProps, cx, tooltipProps } from "../components/ui";
import { PitchIllustration } from "../components/PitchIllustration";
import { ConfidencePill, CopySummaryButton, VERDICT_STYLE, VerdictBadge, verdictStyle } from "../components/Verdict";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtP, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { navigate, type Route } from "../lib/router";
import type { BatchFactCheckResponse, BatchFactCheckResult, ClaimMetric, FactCheckResult, Verdict } from "../types/api";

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
  const urlClaim = route.query.get("claim") ?? "";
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
  const batchCtrlRef = useRef<AbortController | null>(null);

  const runBatch = (raw: string) => {
    const t = raw.trim();
    if (t.length < BATCH_MIN || t.length > BATCH_MAX) return;
    batchCtrlRef.current?.abort();
    const ctrl = new AbortController();
    batchCtrlRef.current = ctrl;
    setBatchPending(true);
    setBatchError(null);
    api
      .factCheckBatch(t, ctrl.signal)
      .then((r) => {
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

  const run = (claim: string) => {
    const c = claim.trim();
    if (!c) return;
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    setPending(true);
    setError(null);
    api
      .factCheck(c, ctrl.signal)
      .then((r) => {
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
    navigate("fact-check", [], { claim: text.trim() });
    if (text.trim() === urlClaim) run(text);
  };

  const showFeatured = (c: FactCheckResult) => {
    setMode("single");
    setText(c.claim);
    setResult(c);
    setError(null);
    requestAnimationFrame(() => reportRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };

  return (
    <div className="space-y-10">
      {/* Hero */}
      <section className="claim-desk relative isolate overflow-hidden rounded-xl text-white">
        <PitchIllustration />
        <div className="claim-workbench relative">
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
          <h1 className="desk-headline editorial-heading">
            Test what the<br /><em>commentators say.</em>
          </h1>
          <p className="mt-4 max-w-[56ch] text-[14px] leading-relaxed text-[#dee6db] sm:text-[15px]">
            {mode === "single"
              ? "Check a cricket claim against the IPL ball-by-ball archive. See the league baseline, the sample size and whether the difference holds up."
              : "Paste a stretch of commentary. CreaseCheck splits it into lines, skips the filler, tests every checkable claim and scores how much of it held up."}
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
            <BatchForm text={batchText} setText={setBatchText} pending={batchPending} onRun={runBatch} />
          ) : (
          <>
          <form onSubmit={submit} className="claim-input mt-3 flex flex-col gap-1 rounded-lg bg-white p-1.5 sm:flex-row">
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="e.g. Kohli struggles against left-arm spin in the middle overs"
              className="h-11 min-w-0 flex-1 rounded-md bg-white px-2.5 text-sm text-ink outline-none placeholder:text-muted"
              aria-label="Claim to fact-check"
            />
            <button
              type="submit"
              disabled={pending || !text.trim()}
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
      <div ref={reportRef} className="scroll-mt-[calc(var(--header-h,100px)+1rem)] empty:hidden">
        {mode === "single" ? (
          <>
            {error != null && <ErrorBanner error={error} onRetry={() => run(text)} />}
            {pending && !result && <ReportSkeleton />}
            {result && <VerdictReport r={result} dim={pending} />}
          </>
        ) : (
          <>
            {batchError != null && <ErrorBanner error={batchError} onRetry={() => runBatch(batchText)} />}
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
          <span className="text-xs text-muted">Commentator claims, checked against the live dataset.</span>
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

function MetricCard({ m, primary }: { m: ClaimMetric; primary?: boolean }) {
  const unit = m.unit ?? "";
  // For dot % and economy, a higher number is worse for a batter; we keep arrows neutral-coloured
  // except on the primary metric, where the claim's own direction is already captured by the verdict.
  return (
    <div className={cx("rounded-xl border p-4", primary ? "border-ink bg-ink text-white" : "border-hair bg-white")}>
      <div className={cx("text-[11px] font-semibold uppercase tracking-wider", primary ? "text-slate-300" : "text-muted")}>{m.label}</div>
      <div className="mt-1.5 flex items-baseline gap-2">
        <span className={cx("num font-semibold leading-none", primary ? "text-[32px]" : "text-[24px]")}>
          {fmtNum(m.actual)}
          <span className="text-[0.55em]">{unit}</span>
        </span>
      </div>
      <div className={cx("mt-2 flex items-center justify-between gap-2 text-xs", primary ? "text-slate-300" : "text-muted")}>
        <span>
          League <span className="num">{fmtNum(m.baseline)}{unit}</span>
        </span>
        <span className={primary ? "rounded bg-white/10 px-1.5 py-0.5" : undefined}>
          <Delta delta={m.delta} unit={unit} goodWhen="neutral" />
        </span>
      </div>
    </div>
  );
}

function VerdictReport({ r, dim, actions }: { r: FactCheckResult; dim?: boolean; actions?: React.ReactNode }) {
  const s = verdictStyle(r.verdict);
  const st = r.statistics ?? { sample_size: 0, sample_unit: "balls", p_value: null, z_score: null, ci_low: null, ci_high: null };
  const chart = r.comparison_chart ?? [];
  const baselines = chart.map((c) => c.baseline).filter(isNum);
  const singleBaseline = baselines.length > 0 && baselines.every((b) => Math.abs(b - baselines[0]) < 1e-9) ? baselines[0] : null;
  const entities = Object.entries(r.parsed_intent?.entities ?? {}).filter(([, v]) => v !== null && v !== undefined && v !== "");

  return (
    <Card className={cx("overflow-hidden p-0 transition-opacity", dim && "opacity-60")} pad={false}>
      <div className={cx("border-b px-6 py-6", s.bg, s.border)}>
        <div className="flex flex-wrap items-center gap-3">
          <VerdictBadge verdict={r.verdict} size="lg" />
          <ConfidencePill confidence={r.confidence} />
          <span className="text-xs text-ink-soft">{s.blurb}</span>
          <span className="ml-auto flex items-center gap-1.5">
            <CopySummaryButton result={r} />
            {actions}
          </span>
        </div>
        <div className="mt-4 text-[13px] font-medium text-ink-soft">“{r.claim}”</div>
        <h2 className="editorial-heading mt-2 max-w-[46ch] text-[clamp(1.65rem,3vw,2.5rem)] text-ink">{r.headline}</h2>
        <p className="mt-2 max-w-4xl text-[14px] leading-relaxed text-ink-soft">{r.explanation}</p>
        {entities.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Parsed as</span>
            <Pill tone="ink">{CLAIM_TYPE_LABEL[r.parsed_intent.claim_type] ?? String(r.parsed_intent.claim_type).replace(/_/g, " ")}</Pill>
            <Pill>
              <span className="text-slate-400">read as:</span> {HYPOTHESIS_LABEL[r.parsed_intent.hypothesis] ?? r.parsed_intent.hypothesis}
            </Pill>
            {r.parsed_intent.router === "jev" && (
              <Pill tone="turf" className="border-turf/30">
                <Sparkles size={11} /> Jev Semantic Router
              </Pill>
            )}
            {r.parsed_intent.sarcastic && <Pill tone="amber">Sarcasm detected</Pill>}
            {entities.map(([k, v]) => (
              <Pill key={k}>
                <span className="text-slate-400">{k.replace(/_/g, " ")}:</span> {String(v)}
              </Pill>
            ))}
          </div>
        )}
      </div>

      <div className="grid gap-5 p-4 sm:p-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatBox label="Sample" value={fmtInt(st.sample_size)} sub={st.sample_unit} />
            <StatBox label="p-value" value={fmtP(st.p_value)} sub={isNum(st.p_value) ? (st.p_value < 0.05 ? "significant at 5%" : "not significant") : undefined} accent={isNum(st.p_value) && st.p_value < 0.05} />
            <StatBox label="z-score" value={fmtNum(st.z_score, 2)} sub="vs baseline" />
            <StatBox label="95% CI" value={isNum(st.ci_low) && isNum(st.ci_high) ? `${fmtNum(st.ci_low)}–${fmtNum(st.ci_high)}` : "—"} sub={r.primary_metric?.label} small />
          </div>
          {r.primary_metric && <MetricCard m={r.primary_metric} primary />}
          <div className="grid gap-3 sm:grid-cols-3">
            {(r.secondary_metrics ?? []).map((m) => (
              <MetricCard key={m.label} m={m} />
            ))}
          </div>
          {r.primary_metric && isNum(st.ci_low) && isNum(st.ci_high) && <CIBar metric={r.primary_metric} lo={st.ci_low} hi={st.ci_high} color={s.color} />}
        </div>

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
                { label: "League baseline", color: C.ink, dashed: true },
              ]}
            />
          </div>
          {chart.length === 0 ? (
            <EmptyState title="No comparison data" hint="This claim type has no split chart." />
          ) : (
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
                  <ReferenceLine x={singleBaseline} stroke={C.ink} strokeDasharray="4 3" label={{ value: `League ${fmtNum(singleBaseline)}`, position: "top", fontSize: 10, fill: C.ink }} />
                ) : (
                  <Line dataKey="baseline" stroke={C.ink} strokeDasharray="4 3" dot={{ r: 3, fill: C.ink }} isAnimationActive={false} />
                )}
              </ComposedChart>
            </ResponsiveContainer>
          )}
        </div>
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

function BatchForm({ text, setText, pending, onRun }: { text: string; setText: (t: string) => void; pending: boolean; onRun: (t: string) => void }) {
  const len = text.trim().length;
  const tooLong = len > BATCH_MAX;
  const canRun = !pending && len >= BATCH_MIN && !tooLong;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (canRun) onRun(text);
      }}
      className="mt-4"
    >
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          // Ctrl/Cmd+Enter runs it, since plain Enter has to stay a newline in a transcript.
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && canRun) {
            e.preventDefault();
            onRun(text);
          }
        }}
        rows={7}
        placeholder={"Paste commentary, one remark per line. For example:\nWelcome to Eden Gardens!\nAndre Russell is the most destructive batter at the death.\nChepauk is a spinners' paradise."}
        className="w-full resize-y rounded-xl border border-white/15 bg-white px-4 py-3 text-[14px] leading-relaxed text-ink outline-none placeholder:text-slate-400 focus:ring-4 focus:ring-teal-400/30"
        aria-label="Commentary transcript to fact-check"
      />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button
          type="submit"
          disabled={!canRun}
          className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-turf px-5 text-[14px] font-bold text-white transition hover:bg-teal-600 disabled:opacity-60"
        >
          {pending ? <LoaderCircle size={17} className="animate-spin" /> : <ListChecks size={17} />}
          {pending ? "Checking transcript…" : "Check transcript"}
        </button>
        {SAMPLE_TRANSCRIPTS.map((t) => (
          <button
            key={t.label}
            type="button"
            onClick={() => {
              setText(t.text);
              onRun(t.text);
            }}
            className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/5 px-3 py-1.5 text-xs text-slate-200 transition hover:border-teal-300/50 hover:bg-white/10"
          >
            <FileText size={12} /> Sample: {t.label}
          </button>
        ))}
        <span className={cx("num ml-auto text-[11px]", tooLong ? "font-semibold text-red-300" : "text-slate-400")}>
          {len.toLocaleString()} / {BATCH_MAX.toLocaleString()}
        </span>
      </div>
    </form>
  );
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
    <div className="flex items-center gap-3 rounded-2xl border border-hair bg-white py-3 pl-3 pr-3 transition hover:shadow-[0_10px_24px_-18px_rgba(15,23,42,0.45)]" style={{ borderLeft: `4px solid ${s.color}` }}>
      <button type="button" onClick={() => setOpen(true)} className="flex min-w-0 flex-1 items-center gap-3 text-left" aria-expanded={false}>
        <span className="num w-6 shrink-0 text-center text-[12px] font-semibold text-muted">{index}</span>
        <span className="shrink-0">
          <VerdictBadge verdict={r.verdict} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[14px] font-bold text-ink">“{r.claim}”</span>
          <span className="block truncate text-[12px] text-ink-soft">{r.headline}</span>
        </span>
        <span className="num hidden shrink-0 text-[11px] text-muted md:inline">p {fmtP(r.statistics?.p_value)}</span>
        <ChevronDown size={16} className="shrink-0 text-muted" />
      </button>
      <CopySummaryButton result={r} compact />
    </div>
  );
}
