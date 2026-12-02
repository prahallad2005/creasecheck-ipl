import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ErrorBar, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowUpRight, FlaskConical, Swords } from "lucide-react";
import { useMeta } from "../components/Filters";
import { SearchCombobox } from "../components/SearchCombobox";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Field, FindingCard, PageHeader, Pill, SectionTitle, Segmented, Select, Skeleton, axisProps, cx, tooltipProps } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtProb, isNum, shortVenue } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, type Route } from "../lib/router";
import { strikeRate } from "../lib/stats";
import type { AdvantageLabel, MatchupBreakdownRow, MatchupParams, MatchupPredicted, MatchupResponse, Phase, SampleReliability } from "../types/api";
import { BOWLING_TYPES, PHASES } from "../types/api";

interface Picked {
  id: string;
  label: string;
}

/** Model probabilities and `league_baseline.dismissal_prob` are 0..1; every `*_pct` field is already per 100 balls. */
const prob = (v: number | null | undefined) => (isNum(v) ? v * 100 : null);

const ICONIC_MATCHUPS = [
  { label: "Kohli vs Bumrah", batter: { id: "ba607b88", label: "Virat Kohli" }, bowler: { id: "462411b3", label: "Jasprit Bumrah" } },
  { label: "Rohit vs Narine", batter: { id: "740742ef", label: "Rohit Sharma" }, bowler: { id: "9d430b40", label: "Sunil Narine" } },
  { label: "SKY vs Rashid", batter: { id: "271f83cd", label: "Suryakumar Yadav" }, bowler: { id: "5f547c8b", label: "Rashid Khan" } },
  { label: "Buttler vs Chahal", batter: { id: "99b75528", label: "Jos Buttler" }, bowler: { id: "57ee1fde", label: "Yuzvendra Chahal" } },
];

export default function MatchupPage({ route }: { route: Route }) {
  const q = route.query;
  const meta = useMeta();
  const seed = !q.has("batter") && !q.has("bowler") && !q.has("bowling_type") ? ICONIC_MATCHUPS[0] : null;
  const batterId = q.get("batter");
  const bowlerId = q.get("bowler");
  const [batter, setBatter] = useState<Picked | null>(batterId ? { id: batterId, label: q.get("batter_name") ?? batterId } : seed?.batter ?? null);
  const [mode, setMode] = useState<"bowler" | "type">(q.get("bowling_type") && !q.get("bowler") ? "type" : "bowler");
  const [bowler, setBowler] = useState<Picked | null>(bowlerId ? { id: bowlerId, label: q.get("bowler_name") ?? bowlerId } : seed?.bowler ?? null);
  const [bowlingType, setBowlingType] = useState(q.get("bowling_type") ?? "Left-arm Orthodox");
  const [venue, setVenue] = useState(q.get("venue") ?? "");
  const [phase, setPhase] = useState<Phase>((PHASES as string[]).includes(q.get("phase") ?? "") ? (q.get("phase") as Phase) : "Middle");
  const [innings, setInnings] = useState<1 | 2>(q.get("innings") === "2" ? 2 : 1);

  const ready = !!batter && (mode === "type" ? !!bowlingType : !!bowler);
  const params: MatchupParams = {
    batter_id: batter?.id ?? "",
    bowler_id: mode === "bowler" ? bowler?.id : undefined,
    bowling_type: mode === "type" ? bowlingType : undefined,
    venue_canonical: venue || undefined,
    phase,
    innings,
  };
  const key = JSON.stringify(params);
  const res = useAsync(async (signal) => ({ key, matchup: await api.matchup(params, signal) }), key, ready);
  const matchup = res.data?.key === key ? res.data.matchup : null;
  const types = (meta?.bowling_types?.length ? meta.bowling_types : BOWLING_TYPES).filter((t) => t !== "Unknown");

  return (
    <div>
      <PageHeader
        eyebrow="Matchup Lab"
        title="Batter vs bowler"
        compact
        subtitle="Raw head-to-head numbers are noisy. The lab blends them with an Empirical-Bayes prior and a ball-outcome model, then shows how much it trusts the matchup's own history."
      />

      <div className="mb-3 flex flex-wrap gap-2" aria-label="Iconic matchups">
        {ICONIC_MATCHUPS.map((pair) => (
          <a key={pair.label}
            href={href("matchup", [], { batter: pair.batter.id, batter_name: pair.batter.label, bowler: pair.bowler.id, bowler_name: pair.bowler.label, venue, phase, innings })}
            className={cx("cc-action !rounded-full", mode === "bowler" && batter?.id === pair.batter.id && bowler?.id === pair.bowler.id && "primary")}>
            {pair.label}
          </a>
        ))}
      </div>
      <Card className="mb-4">
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-[1.3fr_1.5fr_1.2fr_auto_auto] lg:items-end">
          <Field label="Batter">
            <SearchCombobox
              include={["players"]}
              placeholder="Search a batter…"
              selectedLabel={matchup?.batter.full_name ?? batter?.label}
              onClear={() => setBatter(null)}
              onSelect={(h) => h.kind === "player" && setBatter({ id: h.player.player_id, label: h.player.full_name || h.player.name })}
            />
          </Field>
          <div className="flex min-w-0 flex-col gap-1">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Opponent</span>
              <Segmented
                size="sm"
                value={mode}
                onChange={setMode}
                options={[
                  { value: "bowler", label: "Specific Bowler" },
                  { value: "type", label: "Bowling Type" },
                ]}
              />
            </div>
            {mode === "bowler" ? (
              <SearchCombobox
                include={["players"]}
                placeholder="Search a bowler…"
                selectedLabel={matchup?.opponent.label ?? bowler?.label}
                onClear={() => setBowler(null)}
                onSelect={(h) => h.kind === "player" && setBowler({ id: h.player.player_id, label: h.player.full_name || h.player.name })}
              />
            ) : (
              <Select value={bowlingType} onChange={setBowlingType} options={types} />
            )}
          </div>
          <Field label="Ground (optional)">
            <Select value={venue} onChange={setVenue} placeholder="Any ground" options={[...new Set([...(meta?.grounds ?? []), ...(venue ? [venue] : [])])]} />
          </Field>
          <Field label="Phase">
            <Segmented size="sm" value={phase} onChange={setPhase} options={PHASES.map((p) => ({ value: p, label: p }))} />
          </Field>
          <Field label="Innings">
            <Segmented
              size="sm"
              value={innings}
              onChange={setInnings}
              options={[
                { value: 1, label: "1st" },
                { value: 2, label: "2nd" },
              ]}
            />
          </Field>
        </div>
      </Card>

      {!ready && (
        <EmptyState
          icon={<FlaskConical size={24} />}
          title="Pick a batter and an opponent to run the model"
          hint="Try a batter against Left-arm Orthodox in the middle overs, or open any matchup straight from a player's profile."
        />
      )}
      {ready && res.error != null && <ErrorBanner error={res.error} onRetry={res.reload} />}
      {ready && !res.error && !matchup && <ResultSkeleton />}
      {ready && matchup && (
        <div className={cx("transition-opacity", res.loading && "opacity-60")}>
          <MatchupResult r={matchup} />
        </div>
      )}
    </div>
  );
}

function ResultSkeleton() {
  return (
    <div className="space-y-5">
      <Skeleton className="h-36 w-full rounded-2xl" />
      <div className="grid gap-4 md:grid-cols-3">
        <Skeleton className="h-72 rounded-2xl" />
        <Skeleton className="h-72 rounded-2xl" />
        <Skeleton className="h-72 rounded-2xl" />
      </div>
    </div>
  );
}

const ADV_ORDER: AdvantageLabel[] = ["Strong Bowler Edge", "Slight Bowler Edge", "Even Contest", "Slight Batter Edge", "Strong Batter Edge"];
const ADV_COLOR: Record<AdvantageLabel, string> = {
  "Strong Bowler Edge": C.crimson,
  "Slight Bowler Edge": "#F87171",
  "Even Contest": C.slate,
  "Slight Batter Edge": "#2DD4BF",
  "Strong Batter Edge": C.turf,
};
const REL_TONE: Record<SampleReliability, "turf" | "amber" | "slate" | "crimson"> = { High: "turf", Medium: "amber", Low: "crimson", "Prior Only": "slate" };

function AdvantageMeter({ label, score }: { label: AdvantageLabel; score: number }) {
  // advantage_score is signed, batter-positive. Map roughly [-1, 1] onto the track.
  const s = isNum(score) ? Math.max(-1, Math.min(1, score)) : 0;
  const pos = ((s + 1) / 2) * 100;
  const color = ADV_COLOR[label] ?? C.slate;
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-[22px] font-extrabold tracking-tight" style={{ color }}>
          {label}
        </span>
        <span className="num text-xs text-muted">score {isNum(score) ? (score > 0 ? "+" : "") + score.toFixed(2) : "—"}</span>
      </div>
      <div className="relative mt-3 h-3 rounded-full" style={{ background: `linear-gradient(90deg, ${C.crimson}, #FCA5A5 30%, #E2E8F0 50%, #99F6E4 70%, ${C.turf})` }}>
        <div className="absolute top-1/2 h-5 w-5 -translate-x-1/2 -translate-y-1/2 rounded-full border-[3px] border-white shadow-md" style={{ left: `${pos}%`, background: color }} />
      </div>
      <div className="mt-1.5 grid grid-cols-5 gap-0.5 break-words text-[9px] font-semibold text-muted sm:text-[10px]">
        {ADV_ORDER.map((l, i) => (
          <span key={l} className={cx(i === 0 ? "text-left" : i === 4 ? "text-right" : "text-center", l === label && "text-ink")}>
            {l.replace(" Edge", "").replace("Contest", "")}
          </span>
        ))}
      </div>
    </div>
  );
}

function MatchupResult({ r }: { r: MatchupResponse }) {
  const h = r.historical;
  const p = r.predicted;
  const lb = r.league_baseline;
  const histDismissPct = h.balls > 0 ? (h.dismissals / h.balls) * 100 : null;
  const histBPD = h.dismissals > 0 ? h.balls / h.dismissals : null;
  const lbBPD = isNum(lb.dismissal_prob) && lb.dismissal_prob > 0 ? 1 / lb.dismissal_prob : null;
  const ci = p?.expected_strike_rate_ci ?? [null, null];

  const srData = [
    { name: "Historical", value: h.strike_rate ?? strikeRate(h), err: [0, 0] as [number, number], fill: C.inkSoft },
    {
      name: "Expected",
      value: p?.expected_strike_rate ?? null,
      err: isNum(ci[0]) && isNum(ci[1]) && isNum(p?.expected_strike_rate) ? ([p.expected_strike_rate - ci[0], ci[1] - p.expected_strike_rate] as [number, number]) : ([0, 0] as [number, number]),
      fill: C.turf,
    },
    { name: "League", value: lb.strike_rate ?? null, err: [0, 0] as [number, number], fill: C.baseline },
  ];
  const pctData = [
    { metric: "Boundary %", Historical: h.boundary_pct, Expected: prob(p?.boundary_prob), League: lb.boundary_pct },
    { metric: "Dot %", Historical: h.dot_pct, Expected: prob(p?.dot_prob), League: lb.dot_pct },
    { metric: "Dismissal %", Historical: histDismissPct, Expected: prob(p?.dismissal_prob_per_ball), League: prob(lb.dismissal_prob) },
  ];

  const { by_phase: byPhase, by_ground: byGround, by_innings: byInnings } = r.breakdown;

  return (
    <div className="space-y-5">
      <FindingCard>
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
          <div>
            <div className="mb-4 flex flex-wrap items-center gap-2 text-[13px]">
              <a href={href("players", [r.batter.player_id])} className="font-bold text-ink hover:text-turf hover:underline">
                {r.batter.full_name}
              </a>
              <span className="text-muted">vs</span>
              {r.opponent.type === "bowler" && r.opponent.id ? (
                <a href={href("players", [r.opponent.id])} className="font-bold text-ink hover:text-turf hover:underline">
                  {r.opponent.label}
                </a>
              ) : (
                <span className="font-bold text-ink">{r.opponent.label}</span>
              )}
              {r.opponent.bowling_type && r.opponent.type === "bowler" && <Pill>{r.opponent.bowling_type}</Pill>}
              <Pill tone="ink">{r.context.phase}</Pill>
              <Pill>Innings {r.context.innings}</Pill>
              {r.context.venue_canonical && <Pill tone="turf">{shortVenue(r.context.venue_canonical)}</Pill>}
            </div>
            {p ? (
              <AdvantageMeter label={p.advantage_label} score={p.advantage_score} />
            ) : (
              <div className="rounded-xl border border-amber/30 bg-amber-soft/60 px-4 py-3 text-[13px] text-ink-soft">
                <div className="font-bold text-amber">The matchup model isn't trained yet</div>
                <div className="mt-1">
                  {r.model_error ?? "Only the raw head-to-head numbers are shown."} Run <code className="num">uv run python -m models.train_all</code> to enable predictions.
                </div>
              </div>
            )}
            <div className="mt-4 flex flex-wrap gap-2">
              {r.opponent.type === "bowler" && r.opponent.id && <a className="cc-action" href={href("war-room", [], {
                batter: r.batter.player_id, batter_name: r.batter.full_name, bowler: r.opponent.id, bowler_name: r.opponent.label,
                venue: r.context.venue_canonical, innings: r.context.innings,
              })}>Open in War Room <ArrowUpRight size={14} /></a>}
              <a className="cc-action" href={href("simulator", [], { mode: "entry", player: r.batter.player_id })}>
                Entry-Point Optimizer <ArrowUpRight size={14} />
              </a>
            </div>
          </div>
          {p && <ShrinkageFunnel matchup={r} prediction={p} />}
        </div>
      </FindingCard>

      {p && <OutcomeStrip prediction={p} historical={h} />}

      <div className="grid gap-4 md:grid-cols-3">
        <CompareCard
          title="Raw historical"
          tone="ink"
          subtitle={`${fmtInt(h.balls)} balls · ${fmtInt(h.runs)} runs · ${fmtInt(h.dismissals)} outs`}
          rows={[
            { label: "Strike rate", value: fmtNum(h.strike_rate ?? strikeRate(h)) },
            { label: "Balls per dismissal", value: fmtNum(histBPD) },
            { label: "Average", value: fmtNum(h.average) },
            { label: "Boundary %", value: fmtPct(h.boundary_pct) },
            { label: "Dot %", value: fmtPct(h.dot_pct) },
          ]}
          warn={h.balls < 30 ? "Fewer than 30 balls: the raw numbers are mostly noise." : undefined}
        />
        <CompareCard
          title="Model expectation"
          tone="turf"
          subtitle="Empirical-Bayes + calibrated ball-outcome model"
          rows={[
            {
              label: "Expected strike rate",
              value: fmtNum(p?.expected_strike_rate),
              extra: isNum(ci[0]) && isNum(ci[1]) ? <CIStrip lo={ci[0]} hi={ci[1]} mid={p!.expected_strike_rate} base={lb.strike_rate} /> : null,
            },
            { label: "Expected balls per dismissal", value: fmtNum(p?.expected_balls_per_dismissal) },
            { label: "Dismissal prob / ball", value: fmtPct(prob(p?.dismissal_prob_per_ball), 2) },
            { label: "Boundary %", value: fmtPct(prob(p?.boundary_prob)) },
            { label: "Dot %", value: fmtPct(prob(p?.dot_prob)) },
          ]}
        />
        <CompareCard
          title="League baseline"
          tone="slate"
          subtitle={`Same phase & innings, all ${r.opponent.type === "bowler" ? "bowlers" : "batters"}`}
          rows={[
            { label: "Strike rate", value: fmtNum(lb.strike_rate) },
            ...(r.context_baseline ? [{ label: "Context par SR (edge is scored vs this)", value: fmtNum(r.context_baseline.strike_rate) }] : []),
            { label: "Balls per dismissal", value: fmtNum(lbBPD) },
            { label: "Dismissal prob / ball", value: fmtPct(prob(lb.dismissal_prob), 2) },
            { label: "Boundary %", value: fmtPct(lb.boundary_pct) },
            { label: "Dot %", value: fmtPct(lb.dot_pct) },
          ]}
        />
      </div>

      <Card>
        <SectionTitle
          title="Expected vs historical vs league"
          subtitle="The model's strike rate carries its 95% interval. Rates on the right are per 100 balls."
          right={
            <ChartLegend
              items={[
                { label: "Historical", color: C.inkSoft },
                { label: "Expected", color: C.turf },
                { label: "League", color: C.baseline },
              ]}
            />
          }
        />
        <div className="grid gap-6 lg:grid-cols-[1fr_1.4fr]">
          <div className="min-w-0">
            <div className="mb-1 text-xs font-semibold text-ink-soft">Strike rate</div>
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={srData} margin={{ top: 20, right: 8, bottom: 0, left: -12 }}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="name" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 12 }} />
                <YAxis {...axisProps} domain={[0, "auto"]} />
                <Tooltip {...tooltipProps} formatter={(v) => [fmtNum(Number(v)), "Strike rate"]} />
                <Bar dataKey="value" radius={[6, 6, 0, 0]} barSize={52} isAnimationActive={false}>
                  {srData.map((d) => (
                    <Cell key={d.name} fill={d.fill} />
                  ))}
                  <ErrorBar dataKey="err" width={10} strokeWidth={2} stroke={C.ink} direction="y" />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="min-w-0">
            <div className="mb-1 text-xs font-semibold text-ink-soft">Ball outcome rates (%)</div>
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={pctData} margin={{ top: 20, right: 8, bottom: 0, left: -12 }} barGap={3}>
                <CartesianGrid vertical={false} stroke={C.grid} />
                <XAxis dataKey="metric" {...axisProps} tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 12 }} />
                <YAxis {...axisProps} domain={[0, "auto"]} />
                <Tooltip {...tooltipProps} formatter={(v, n) => [fmtPct(Number(v)), String(n)]} />
                <Bar dataKey="Historical" fill={C.inkSoft} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                <Bar dataKey="Expected" fill={C.turf} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                <Bar dataKey="League" fill={C.baseline} radius={[4, 4, 0, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </Card>

      {(byPhase.length > 0 || byGround.length > 0 || byInnings.length > 0) && (
        <div className="grid gap-5 lg:grid-cols-2">
          {byPhase.length > 0 && <BreakdownCard title="Head-to-head by phase" rows={byPhase} keyOf={(r) => r.phase ?? "—"} />}
          {byInnings.length > 0 && <BreakdownCard title="Head-to-head by innings" rows={byInnings} keyOf={(r) => (r.innings_num ? `Innings ${r.innings_num}` : "—")} />}
          {byGround.length > 0 && (
            <div className="lg:col-span-2">
              <BreakdownCard title="Head-to-head by ground" rows={byGround} keyOf={(r) => r.venue_canonical ?? "—"} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ShrinkageFunnel({ matchup, prediction }: { matchup: MatchupResponse; prediction: MatchupPredicted }) {
  const weight = prediction.shrinkage_weight;
  const prior = matchup.context_baseline ?? matchup.league_baseline;
  return (
    <section aria-label="Empirical Bayes shrinkage" className="space-y-3 rounded-xl border border-hair bg-chalk p-3 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold text-ink">Empirical Bayes shrinkage</h3>
        <Pill tone={REL_TONE[prediction.sample_reliability]}>{prediction.sample_reliability}</Pill>
      </div>
      <ol className="space-y-2 border-l border-hair pl-3 text-xs">
        <li><strong>League prior</strong> <span className="num text-muted">· {fmtNum(matchup.league_baseline.strike_rate)} SR</span></li>
        <li><strong>{matchup.opponent.type === "bowler" ? "Batter & bowler priors" : "Batter & style priors"}</strong>
          <div className="text-muted">Wider player records adjust the context par of <span className="num">{fmtNum(prior.strike_rate)}</span> SR.</div>
        </li>
        <li><strong>Blended posterior</strong> <span className="num text-turf-strong">· {fmtNum(prediction.expected_strike_rate)} SR</span></li>
      </ol>
      <div className="flex h-2 overflow-hidden rounded-full bg-grid" aria-hidden="true">
        <span className="bg-turf" style={{ width: fmtProb(weight, 2) }} />
      </div>
      <div className="flex flex-wrap justify-between gap-x-2 text-xs text-muted">
        <span><strong className="num text-turf-strong">{fmtProb(weight)}</strong> sample weight · <span className="num">{fmtInt(matchup.historical.balls)} balls</span></span>
        <span><strong className="num">{fmtProb(1 - weight)}</strong> prior</span>
      </div>
      <p className="text-[11px] text-muted">With fewer head-to-head balls, the model gives more weight to the priors.</p>
    </section>
  );
}

/** Within-group proportions from the ball simulator’s all-IPL test sample soften sparse matchup splits. */
const OUTCOMES = [
  { label: "Dot", color: "#394959" },
  { label: "1", color: "#287965" },
  { label: "2", color: "#497ca0" },
  { label: "3", color: "#8567a7" },
  { label: "4", color: "#a86410" },
  { label: "6", color: "#bc7844" },
  { label: "Wicket", color: "#a73345" },
];

function OutcomeStrip({ prediction, historical }: { prediction: MatchupPredicted; historical: MatchupResponse["historical"] }) {
  const wicket = prediction.dismissal_prob_per_ball;
  const dotsWithWickets = Math.max(wicket, prediction.dot_prob);
  const boundary = Math.min(1 - dotsWithWickets, prediction.boundary_prob);
  const running = 1 - dotsWithWickets - boundary;
  const fours = historical.fours ?? 0;
  const sixes = historical.sixes ?? 0;
  const sixShare = (sixes + 20 * 0.37) / (fours + sixes + 20);
  const probabilities = [
    dotsWithWickets - wicket, running * 0.8615, running * 0.1338, running * 0.0047,
    boundary * (1 - sixShare), boundary * sixShare, wicket,
  ];

  return (
    <Card>
      <SectionTitle title="Estimated outcomes per ball"
        subtitle="Model totals set dots, dismissals and boundaries. IPL scoring shares split 1–3 runs, and the matchup’s boundary mix informs 4s and 6s." />
      <div className="flex h-4 overflow-hidden rounded-full bg-grid" aria-hidden="true">
        {OUTCOMES.map((outcome, index) => (
          <span key={outcome.label} className="h-full shrink-0" title={`${outcome.label} · ${fmtProb(probabilities[index], 1)}`}
            style={{ width: `${probabilities[index] * 100}%`, background: outcome.color }} />
        ))}
      </div>
      <ul className="mt-3 grid grid-cols-3 gap-1.5 sm:grid-cols-7">
        {OUTCOMES.map((outcome, index) => (
          <li key={outcome.label} className="flex min-w-0 flex-wrap items-center justify-between gap-x-1 rounded-md border border-hair px-2 py-1 text-xs">
            <span className="inline-flex items-center gap-1 text-muted"><span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: outcome.color }} />{outcome.label}</span>
            <strong className="num">{fmtProb(probabilities[index], 1)}</strong>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function CompareCard({ title, subtitle, rows, tone, warn }: { title: string; subtitle: string; rows: { label: string; value: string; extra?: React.ReactNode }[]; tone: "ink" | "turf" | "slate"; warn?: string }) {
  const head = tone === "turf" ? "bg-turf text-white" : tone === "ink" ? "bg-ink text-white" : "bg-slate-100 text-ink";
  return (
    <Card pad={false} className="overflow-hidden">
      <div className={cx("px-4 py-3", head)}>
        <div className="flex items-center gap-2 text-sm font-bold">
          {tone === "turf" && <Swords size={14} />}
          {title}
        </div>
        <div className={cx("mt-0.5 text-[11px]", tone === "slate" ? "text-muted" : "text-white/75")}>{subtitle}</div>
      </div>
      <div className="divide-y divide-hair">
        {rows.map((row) => (
          <div key={row.label} className="px-4 py-3">
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-[12px] text-ink-soft">{row.label}</span>
              <span className="num text-[18px] font-semibold text-ink">{row.value}</span>
            </div>
            {row.extra}
          </div>
        ))}
      </div>
      {warn && <div className="border-t border-amber/30 bg-amber-soft/50 px-4 py-2 text-[11px] text-ink-soft">{warn}</div>}
    </Card>
  );
}

function CIStrip({ lo, hi, mid, base }: { lo: number; hi: number; mid: number; base?: number | null }) {
  const pts = [lo, hi, mid, ...(isNum(base) ? [base] : [])];
  const a = Math.min(...pts) - 10;
  const b = Math.max(...pts) + 10;
  const x = (v: number) => `${((v - a) / (b - a)) * 100}%`;
  return (
    <div className="mt-2">
      <div className="relative h-5">
        <div className="absolute inset-x-0 top-1/2 h-px bg-hair" />
        <div className="absolute top-1/2 h-2 -translate-y-1/2 rounded-full bg-turf/25" style={{ left: x(lo), width: `calc(${x(hi)} - ${x(lo)})` }} />
        <div className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-turf ring-2 ring-white" style={{ left: x(mid) }} />
        {isNum(base) && <div className="absolute top-0 h-full border-l-2 border-dashed border-slate-400" style={{ left: x(base) }} title="League baseline" />}
      </div>
      <div className="num flex justify-between text-[10px] text-muted">
        <span>95% CI {fmtNum(lo)}</span>
        <span>{fmtNum(hi)}</span>
      </div>
    </div>
  );
}

function BreakdownCard({ title, rows, keyOf }: { title: string; rows: MatchupBreakdownRow[]; keyOf: (r: MatchupBreakdownRow) => string }) {
  return (
    <Card>
      <SectionTitle title={title} />
      <DataTable
        rows={rows}
        rowKey={keyOf}
        initialSort="balls"
        dense
        columns={[
          { key: "k", label: "Split", render: (r) => <span className="font-semibold">{keyOf(r)}</span> },
          { key: "balls", label: "Balls", align: "right", sortValue: (r) => r.balls, render: (r) => fmtInt(r.balls) },
          { key: "runs", label: "Runs", align: "right", sortValue: (r) => r.runs, render: (r) => fmtInt(r.runs) },
          { key: "outs", label: "Outs", align: "right", sortValue: (r) => r.dismissals, render: (r) => fmtInt(r.dismissals) },
          { key: "sr", label: "SR", align: "right", sortValue: (r) => strikeRate(r), render: (r) => <span className="font-semibold text-turf">{fmtNum(strikeRate(r))}</span> },
          { key: "dot", label: "Dot %", align: "right", sortValue: (r) => r.dot_pct, render: (r) => fmtPct(r.dot_pct) },
        ]}
      />
    </Card>
  );
}
