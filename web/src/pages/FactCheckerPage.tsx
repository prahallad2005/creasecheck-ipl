import { useEffect, useRef, useState, type FormEvent } from "react";
import { Bar, CartesianGrid, Cell, ComposedChart, LabelList, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowRight, LoaderCircle, Scale, Sparkles } from "lucide-react";
import { AsyncBlock, C, Card, ChartLegend, Delta, EmptyState, ErrorBanner, Pill, Skeleton, axisProps, cx, tooltipProps } from "../components/ui";
import { ConfidencePill, VerdictBadge, verdictStyle } from "../components/Verdict";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtP, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { navigate, type Route } from "../lib/router";
import type { ClaimMetric, FactCheckResult } from "../types/api";

const EXAMPLES = [
  "Virat Kohli struggles against left-arm spin in the middle overs",
  "Chinnaswamy is a chasing ground",
  "Scoring exploded in the Impact Player era",
  "MS Dhoni is the most clutch finisher",
];

/** Readable names for `parsed_intent.claim_type` (the handlers in models/claim_verifier.py). */
const CLAIM_TYPE_LABEL: Record<FactCheckResult["parsed_intent"]["claim_type"], string> = {
  player_vs_bowling_type: "Player vs bowling type",
  player_at_ground: "Player at a ground",
  player_in_phase: "Player in a phase",
  player_innings_split: "Batting first vs chasing",
  ground_chasing_bias: "Ground chasing bias",
  ground_toss_impact: "Toss impact",
  ground_pace_vs_spin: "Pace vs spin at a ground",
  ground_scoring: "High- or low-scoring ground",
  batting_hand_vs_bowling_type: "Batting hand vs bowling type",
  bowler_in_phase: "Bowler in a phase",
  batter_vs_bowler: "Batter vs bowler",
  era_scoring_shift: "Era scoring shift",
  player_clutch_wpa: "Clutch impact (WPA)",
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
    setText(c.claim);
    setResult(c);
    setError(null);
    requestAnimationFrame(() => reportRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };

  return (
    <div className="space-y-10">
      {/* Hero */}
      <section className="relative overflow-hidden rounded-3xl border border-hair bg-ink px-5 py-10 text-white sm:px-10 sm:py-14">
        <div
          className="pointer-events-none absolute inset-0 opacity-[0.07]"
          style={{ backgroundImage: "repeating-linear-gradient(90deg, #fff 0 1px, transparent 1px 64px)" }}
        />
        <div className="pointer-events-none absolute -right-24 -top-24 h-72 w-72 rounded-full bg-turf opacity-30 blur-3xl" />
        <div className="relative max-w-3xl">
          <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/5 px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.16em] text-teal-200">
            <Scale size={13} /> Commentator claim fact-checker
          </div>
          <h1 className="text-3xl font-extrabold leading-[1.1] tracking-tight sm:text-[44px]">
            Test what the commentators say<span className="text-teal-300">.</span>
          </h1>
          <p className="mt-3 max-w-2xl text-[15px] leading-relaxed text-slate-300">
            Type a claim in plain English. CreaseCheck parses it, pulls every relevant IPL delivery, compares it to the league baseline and runs the significance test.
          </p>
          <form onSubmit={submit} className="mt-7 flex flex-col gap-2 sm:flex-row">
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="e.g. Kohli struggles against left-arm spin in the middle overs"
              className="h-12 min-w-0 flex-1 rounded-xl border border-white/15 bg-white px-4 text-[15px] text-ink outline-none placeholder:text-slate-400 focus:ring-4 focus:ring-teal-400/30"
              aria-label="Claim to fact-check"
            />
            <button
              type="submit"
              disabled={pending || !text.trim()}
              className="inline-flex h-12 items-center justify-center gap-2 rounded-xl bg-turf px-6 text-[15px] font-bold text-white transition hover:bg-teal-600 disabled:opacity-60"
            >
              {pending ? <LoaderCircle size={18} className="animate-spin" /> : <Sparkles size={17} />}
              {pending ? "Checking…" : "Fact-check"}
            </button>
          </form>
          <div className="mt-4 flex flex-wrap gap-2">
            {EXAMPLES.map((ex) => (
              <button
                key={ex}
                onClick={() => {
                  setText(ex);
                  navigate("fact-check", [], { claim: ex });
                }}
                className="rounded-full border border-white/15 bg-white/5 px-3 py-1 text-xs text-slate-200 transition hover:border-teal-300/50 hover:bg-white/10"
              >
                {ex}
              </button>
            ))}
          </div>
        </div>
      </section>

      {/* Report */}
      <div ref={reportRef} className="scroll-mt-32">
        {error != null && <ErrorBanner error={error} onRetry={() => run(text)} />}
        {pending && !result && <ReportSkeleton />}
        {result && <VerdictReport r={result} dim={pending} />}
      </div>

      {/* Featured */}
      <section>
        <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-turf">The myth board</div>
            <h2 className="text-xl font-extrabold tracking-tight">Iconic commentator claims, freshly verified</h2>
          </div>
          <span className="text-xs text-muted">Each verdict is recomputed from the live dataset.</span>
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
                      "group flex flex-col rounded-2xl border bg-white p-4 text-left transition hover:-translate-y-0.5 hover:shadow-[0_12px_28px_-18px_rgba(15,23,42,0.4)]",
                      selected ? "border-ink ring-1 ring-ink" : "border-hair",
                    )}
                  >
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <VerdictBadge verdict={c.verdict} />
                      <span className="num text-[11px] text-muted">
                        n={fmtInt(c.statistics?.sample_size)} {c.statistics?.sample_unit}
                      </span>
                    </div>
                    <div className="text-[15px] font-bold leading-snug text-ink">“{c.claim}”</div>
                    <div className="mt-2 line-clamp-2 text-[13px] leading-relaxed text-ink-soft">{c.headline}</div>
                    <div className={cx("mt-auto flex items-center gap-1 pt-3 text-xs font-semibold", s.text)}>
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

function VerdictReport({ r, dim }: { r: FactCheckResult; dim?: boolean }) {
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
        </div>
        <div className="mt-4 text-[13px] font-medium text-ink-soft">“{r.claim}”</div>
        <h2 className="mt-1 text-[22px] font-extrabold leading-snug tracking-tight text-ink sm:text-[26px]">{r.headline}</h2>
        <p className="mt-2 max-w-4xl text-[14px] leading-relaxed text-ink-soft">{r.explanation}</p>
        {entities.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Parsed as</span>
            <Pill tone="ink">{CLAIM_TYPE_LABEL[r.parsed_intent.claim_type] ?? String(r.parsed_intent.claim_type).replace(/_/g, " ")}</Pill>
            <Pill>
              <span className="text-slate-400">read as:</span> {HYPOTHESIS_LABEL[r.parsed_intent.hypothesis] ?? r.parsed_intent.hypothesis}
            </Pill>
            {entities.map(([k, v]) => (
              <Pill key={k}>
                <span className="text-slate-400">{k.replace(/_/g, " ")}:</span> {String(v)}
              </Pill>
            ))}
          </div>
        )}
      </div>

      <div className="grid gap-6 p-6 lg:grid-cols-[1fr_1.15fr]">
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
              <ComposedChart data={chart} layout="vertical" margin={{ top: 4, right: 48, bottom: 4, left: 4 }}>
                <CartesianGrid horizontal={false} stroke={C.grid} />
                <XAxis type="number" {...axisProps} domain={[0, "auto"]} />
                <YAxis type="category" dataKey="label" width={150} {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans, sans-serif", fill: C.inkSoft }} />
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
      <div className="mb-3 flex items-center justify-between text-xs">
        <span className="font-semibold text-ink">95% confidence interval · {metric.label}</span>
        <span className="text-muted">Does the interval clear the league line?</span>
      </div>
      <div className="relative h-10">
        <div className="absolute inset-x-0 top-1/2 h-px bg-hair" />
        <div className="absolute top-1/2 h-2.5 -translate-y-1/2 rounded-full opacity-30" style={{ left: x(lo), width: `calc(${x(hi)} - ${x(lo)})`, background: color }} />
        {isNum(metric.actual) && <div className="absolute top-1/2 h-4 w-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow" style={{ left: x(metric.actual), background: color }} />}
        {isNum(metric.baseline) && (
          <div className="absolute top-0 h-full -translate-x-1/2 border-l-2 border-dashed border-ink" style={{ left: x(metric.baseline) }}>
            <span className="absolute -top-4 left-1 whitespace-nowrap text-[10px] font-semibold text-ink">League</span>
          </div>
        )}
      </div>
      <div className="num mt-1 flex justify-between text-[11px] text-muted">
        <span>{fmtNum(lo)}</span>
        <span>{fmtNum(hi)}</span>
      </div>
    </div>
  );
}
