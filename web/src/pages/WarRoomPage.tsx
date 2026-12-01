import { lazy, Suspense, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowLeftRight, History, LoaderCircle, Play, Shield, Sparkles, Target, X } from "lucide-react";
import { useMeta } from "../components/Filters";
import { SearchCombobox } from "../components/SearchCombobox";
import { C, Card, EmptyState, ErrorBanner, Field, PageHeader, Pill, SectionTitle, Segmented, Select, Skeleton, axisProps, cx, inputCls, tooltipProps } from "../components/ui";
import { api } from "../lib/api";
import { fmtNum, isNum, shortVenue } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href } from "../lib/router";
import type { BowlerRecommendation, InningsNum, RecommendBowlerRequest, RecommendBowlerResponse } from "../types/api";

interface Picked {
  id: string;
  label: string;
}

const MIN_BOWLERS = 3;
const MAX_BOWLERS = 6;

/**
 * One-click scenarios. Names are resolved through `/api/search` at click time, so the
 * preset always uses whatever player ids the current database holds.
 */
interface Preset {
  id: string;
  title: string;
  blurb: string;
  venue: string;
  striker: string;
  nonStriker: string;
  bowlers: string[];
  innings: InningsNum;
  over: number;
  runs: number;
  wickets: number;
  target: number | null;
}

const PRESETS: Preset[] = [
  {
    id: "wankhede-death",
    title: "Death overs at Wankhede",
    blurb: "Dhoni & Jadeja need 37 off 18 against the MI attack.",
    venue: "wankhede",
    striker: "ms dhoni",
    nonStriker: "ravindra jadeja",
    bowlers: ["jasprit bumrah", "trent boult", "hardik pandya", "piyush chawla"],
    innings: 2,
    over: 17,
    runs: 168,
    wickets: 5,
    target: 205,
  },
  {
    id: "chepauk-middle",
    title: "Middle overs at Chepauk",
    blurb: "Kohli & Maxwell at 84/2 after 10, CSK's spinners and seamers to choose from.",
    venue: "chepauk",
    striker: "virat kohli",
    nonStriker: "glenn maxwell",
    bowlers: ["ravindra jadeja", "moeen ali", "deepak chahar", "matheesha pathirana", "tushar deshpande"],
    innings: 1,
    over: 10,
    runs: 84,
    wickets: 2,
    target: null,
  },
  {
    id: "chinnaswamy-pp",
    title: "Powerplay at Chinnaswamy",
    blurb: "Rohit & SKY at 24/1 after 2 overs on the flattest deck in the league.",
    venue: "chinnaswamy",
    striker: "rohit sharma",
    nonStriker: "suryakumar yadav",
    bowlers: ["mohammed siraj", "josh hazlewood", "yuzvendra chahal", "harshal patel"],
    innings: 1,
    over: 2,
    runs: 24,
    wickets: 1,
    target: null,
  },
];

const pct = (v: number | null | undefined, digits = 0) => (isNum(v) ? `${(v * 100).toFixed(digits)}%` : "—");
const pts = (v: number | null | undefined) => (isNum(v) ? `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)} pts` : "—");
const intOr = (s: string) => (s.trim() === "" ? NaN : Number(s));

const ImpactSubView = lazy(() => import("./ImpactSubView"));

type WarView = "bowler" | "impact-sub";

const HEADERS: Record<WarView, { title: string; subtitle: string }> = {
  bowler: {
    title: "Who bowls the next over?",
    subtitle: "Set the match situation and up to six bowlers. The model simulates the coming over for each one against these two batters at this ground, then ranks them by the bowling side's win probability once the over is done.",
  },
  "impact-sub": {
    title: "Who comes on as the Impact Sub?",
    subtitle: "Since 2023 each side may swap one player mid-match for a named substitute. Give the match state and up to five candidates: the engine plays out the rest of the match with each one and ranks them by how much they lift your win chance.",
  },
};

export default function WarRoomPage() {
  const [view, setViewState] = useState<WarView>("bowler");
  // Each studio mounts on first visit and stays mounted, so switching back keeps its inputs and results.
  const [seen, setSeen] = useState<Set<WarView>>(() => new Set([view]));
  const setView = (v: WarView) => {
    setViewState(v);
    setSeen((s) => (s.has(v) ? s : new Set(s).add(v)));
  };
  return (
    <div>
      <PageHeader eyebrow="War Room" title={HEADERS[view].title} subtitle={HEADERS[view].subtitle} />
      <div className="no-scrollbar mb-5 overflow-x-auto">
        <Segmented
          value={view}
          onChange={setView}
          options={[
            { value: "bowler", label: <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><Target size={14} /> Next-Over Bowler Optimizer</span> },
            { value: "impact-sub", label: <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><ArrowLeftRight size={14} /> Impact Sub Engine</span> },
          ]}
        />
      </div>
      {seen.has("bowler") && (
        <div className={view === "bowler" ? undefined : "hidden"}>
          <BowlerOptimizer />
        </div>
      )}
      {seen.has("impact-sub") && (
        <div className={view === "impact-sub" ? undefined : "hidden"}>
          <Suspense fallback={<Skeleton className="h-[480px] rounded-2xl" />}>
            <ImpactSubView />
          </Suspense>
        </div>
      )}
    </div>
  );
}

function BowlerOptimizer() {
  const meta = useMeta();
  const [striker, setStriker] = useState<Picked | null>(null);
  const [nonStriker, setNonStriker] = useState<Picked | null>(null);
  const [venue, setVenue] = useState("");
  const [innings, setInnings] = useState<InningsNum>(1);
  const [over, setOver] = useState("15");
  const [runs, setRuns] = useState("120");
  const [wickets, setWickets] = useState("3");
  const [target, setTarget] = useState("");
  const [bowlers, setBowlers] = useState<Picked[]>([]);
  const [submitted, setSubmitted] = useState<RecommendBowlerRequest | null>(null);
  const [presetBusy, setPresetBusy] = useState<string | null>(null);
  const [presetError, setPresetError] = useState<string | null>(null);

  const res = useAsync((s) => api.recommendBowler(submitted!, s), JSON.stringify(submitted), submitted !== null);

  const overN = intOr(over);
  const runsN = intOr(runs);
  const wktsN = intOr(wickets);
  const targetN = intOr(target);
  const problems: string[] = [];
  if (!striker) problems.push("Pick a striker.");
  if (!venue) problems.push("Pick a venue.");
  if (!Number.isInteger(overN) || overN < 0 || overN > 19) problems.push("Overs completed must be 0–19.");
  if (!Number.isInteger(runsN) || runsN < 0) problems.push("Runs must be 0 or more.");
  if (!Number.isInteger(wktsN) || wktsN < 0 || wktsN > 9) problems.push("Wickets must be 0–9.");
  if (innings === 2) {
    if (!Number.isInteger(targetN) || targetN < 1) problems.push("Second innings needs a target.");
    else if (Number.isInteger(runsN) && runsN >= targetN) problems.push("The target is already reached.");
  }
  if (bowlers.length < MIN_BOWLERS) problems.push(`Add at least ${MIN_BOWLERS} candidate bowlers (${bowlers.length} so far).`);

  const buildRequest = (): RecommendBowlerRequest => ({
    striker_id: striker!.id,
    non_striker_id: nonStriker?.id ?? null,
    bowler_ids: bowlers.map((b) => b.id),
    venue_canonical: venue,
    innings,
    over: overN,
    runs: runsN,
    wickets: wktsN,
    target: innings === 2 ? targetN : null,
  });

  const addBowler = (p: Picked) => {
    if (bowlers.length >= MAX_BOWLERS || bowlers.some((b) => b.id === p.id)) return;
    if (p.id === striker?.id || p.id === nonStriker?.id) return;
    setBowlers([...bowlers, p]);
  };

  const runPreset = async (p: Preset) => {
    setPresetBusy(p.id);
    setPresetError(null);
    try {
      const one = async (q: string) => {
        const r = await api.search(q, 5);
        const hit = r.players[0];
        if (!hit) throw new Error(`No player found for “${q}”`);
        return { id: hit.player_id, label: hit.full_name || hit.name };
      };
      const [ground, s, ns, ...bs] = await Promise.all([
        api.search(p.venue, 5).then((r) => {
          const g = r.grounds[0];
          if (!g) throw new Error(`No ground found for “${p.venue}”`);
          return g.venue_canonical;
        }),
        one(p.striker),
        one(p.nonStriker),
        ...p.bowlers.map(one),
      ]);
      const uniq = bs.filter((b, i) => bs.findIndex((x) => x.id === b.id) === i && b.id !== s.id && b.id !== ns.id).slice(0, MAX_BOWLERS);
      setStriker(s);
      setNonStriker(ns);
      setVenue(ground);
      setInnings(p.innings);
      setOver(String(p.over));
      setRuns(String(p.runs));
      setWickets(String(p.wickets));
      setTarget(p.target != null ? String(p.target) : "");
      setBowlers(uniq);
      setSubmitted({
        striker_id: s.id,
        non_striker_id: ns.id,
        bowler_ids: uniq.map((b) => b.id),
        venue_canonical: ground,
        innings: p.innings,
        over: p.over,
        runs: p.runs,
        wickets: p.wickets,
        target: p.target,
      });
    } catch (e) {
      setPresetError(e instanceof Error ? e.message : "Couldn't load that scenario.");
    } finally {
      setPresetBusy(null);
    }
  };

  return (
    <div>
      <div className="grid gap-3 sm:grid-cols-3">
        {PRESETS.map((p) => (
          <button
            key={p.id}
            onClick={() => runPreset(p)}
            disabled={presetBusy !== null}
            className="group rounded-2xl border border-hair bg-white p-4 text-left shadow-sm transition hover:-translate-y-0.5 hover:border-turf hover:shadow-md disabled:cursor-wait disabled:opacity-70"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-turf">
                <Sparkles size={12} /> Iconic scenario
              </span>
              {presetBusy === p.id ? <LoaderCircle size={15} className="animate-spin text-turf" /> : <Play size={14} className="text-muted group-hover:text-turf" />}
            </div>
            <div className="mt-1.5 text-[15px] font-bold text-ink">{p.title}</div>
            <div className="mt-1 text-[12px] leading-snug text-ink-soft">{p.blurb}</div>
          </button>
        ))}
      </div>
      {presetError && <div className="mt-2 text-[12px] font-medium text-crimson">{presetError}</div>}

      <Card className="mt-6">
        <SectionTitle icon={<Target size={16} />} title="Custom situation" subtitle="Overs completed is how many full overs have been bowled; the model plans the next one." />
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Striker">
              <SearchCombobox include={["players"]} placeholder="Search batter on strike…" selectedLabel={striker?.label} onClear={() => setStriker(null)} onSelect={(h) => h.kind === "player" && setStriker({ id: h.player.player_id, label: h.player.full_name || h.player.name })} />
            </Field>
            <Field label="Non-striker (optional)">
              <SearchCombobox include={["players"]} placeholder="Search other batter…" selectedLabel={nonStriker?.label} onClear={() => setNonStriker(null)} onSelect={(h) => h.kind === "player" && setNonStriker({ id: h.player.player_id, label: h.player.full_name || h.player.name })} />
            </Field>
            <Field label="Venue" className="sm:col-span-2">
              <Select value={venue} onChange={setVenue} options={meta?.grounds ?? (venue ? [venue] : [])} placeholder={meta ? "Choose a ground" : "Loading grounds…"} />
            </Field>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <Field label="Innings" className="col-span-2 sm:col-span-1">
              <Segmented
                value={innings}
                onChange={(v) => setInnings(v)}
                options={[
                  { value: 1, label: "1st" },
                  { value: 2, label: "2nd" },
                ]}
              />
            </Field>
            <Field label="Overs done (0–19)">
              <input className={inputCls} type="number" inputMode="numeric" min={0} max={19} value={over} onChange={(e) => setOver(e.target.value)} />
            </Field>
            <Field label="Runs">
              <input className={inputCls} type="number" inputMode="numeric" min={0} value={runs} onChange={(e) => setRuns(e.target.value)} />
            </Field>
            <Field label="Wickets (0–9)">
              <input className={inputCls} type="number" inputMode="numeric" min={0} max={9} value={wickets} onChange={(e) => setWickets(e.target.value)} />
            </Field>
            <Field label="Target" className={cx(innings === 1 && "opacity-50")}>
              <input
                className={inputCls}
                type="number"
                inputMode="numeric"
                min={1}
                value={innings === 2 ? target : ""}
                disabled={innings === 1}
                placeholder={innings === 1 ? "1st innings" : "e.g. 190"}
                onChange={(e) => setTarget(e.target.value)}
              />
            </Field>
          </div>
        </div>

        <div className="mt-5 border-t border-hair pt-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">
              Candidate bowlers · {bowlers.length}/{MAX_BOWLERS}
            </span>
            {bowlers.length > 0 && (
              <button onClick={() => setBowlers([])} className="text-[11px] font-semibold text-muted hover:text-crimson">
                Clear all
              </button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {bowlers.map((b) => (
              <span key={b.id} className="inline-flex items-center gap-1.5 rounded-full border border-turf/25 bg-turf-soft/60 py-1 pl-3 pr-1.5 text-[12px] font-semibold text-turf">
                {b.label}
                <button onClick={() => setBowlers(bowlers.filter((x) => x.id !== b.id))} className="rounded-full p-0.5 hover:bg-white/80" aria-label={`Remove ${b.label}`}>
                  <X size={12} />
                </button>
              </span>
            ))}
            {bowlers.length < MAX_BOWLERS && (
              <div className="w-full sm:w-72">
                <SearchCombobox
                  include={["players"]}
                  variant="global"
                  placeholder={bowlers.length ? "Add another bowler…" : "Add a bowler…"}
                  onSelect={(h) => h.kind === "player" && addBowler({ id: h.player.player_id, label: h.player.full_name || h.player.name })}
                />
              </div>
            )}
          </div>
        </div>

        <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
          <div className="text-[12px] text-muted">{problems.length ? problems[0] : "Ready. The batters face six simulated balls from each candidate."}</div>
          <button
            onClick={() => setSubmitted(buildRequest())}
            disabled={problems.length > 0 || res.loading}
            className="inline-flex items-center gap-2 rounded-lg bg-ink px-4 py-2 text-[13px] font-semibold text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {res.loading ? <LoaderCircle size={15} className="animate-spin" /> : <Shield size={15} />} Recommend a bowler
          </button>
        </div>
      </Card>

      <div className="mt-6">
        {!submitted ? (
          <EmptyState icon={<Shield size={22} />} title="No situation simulated yet" hint="Pick a scenario above, or build your own and press Recommend a bowler." />
        ) : res.error != null ? (
          <ErrorBanner error={res.error} onRetry={res.reload} />
        ) : !res.data ? (
          <ResultsSkeleton />
        ) : (
          <div className={cx("transition-opacity", res.loading && "opacity-60")}>
            <Results d={res.data} />
          </div>
        )}
      </div>
    </div>
  );
}

function ResultsSkeleton() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-28 w-full" />
      <div className="grid gap-3 md:grid-cols-2">
        {Array.from({ length: 4 }, (_, i) => (
          <Skeleton key={i} className="h-44" />
        ))}
      </div>
    </div>
  );
}

// ---------- Results ----------

function Results({ d }: { d: RecommendBowlerResponse }) {
  const ms = d.match_state;
  const bowlWp = ms.current_bowling_win_prob;
  const ballsLeft = 120 - Math.floor(ms.over) * 6 - Math.round((ms.over % 1) * 10);
  const situation =
    ms.innings === 2 && isNum(ms.target)
      ? `${ms.runs}/${ms.wickets} after ${ms.over} overs · need ${ms.target - ms.runs} off ${ballsLeft}`
      : `${ms.runs}/${ms.wickets} after ${ms.over} overs · 1st innings`;
  const batters = [d.striker?.full_name, d.non_striker?.full_name].filter(Boolean).join(" & ");

  return (
    <div className="space-y-5">
      <Card className="relative overflow-hidden">
        <div className="pointer-events-none absolute -right-20 -top-20 h-56 w-56 rounded-full bg-turf-soft opacity-50 blur-2xl" />
        <div className="relative flex flex-wrap items-center gap-6">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <Pill tone="ink">{ms.phase}</Pill>
              <Pill>
                <a href={href("grounds", [ms.venue_canonical])} className="hover:underline">
                  {shortVenue(ms.venue_canonical)}
                </a>
              </Pill>
              <Pill>{ms.balls_in_simulated_over} balls simulated</Pill>
            </div>
            <div className="mt-2 text-[20px] font-extrabold leading-tight text-ink">{batters || "Batters"}</div>
            <div className="num mt-0.5 text-[13px] text-ink-soft">{situation}</div>
          </div>
          <div className="w-full sm:w-72">
            <div className="flex items-baseline justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Bowling side win prob. now</span>
              <span className="num text-[28px] font-extrabold text-turf">{pct(bowlWp, 1)}</span>
            </div>
            <div className="mt-2 flex h-2.5 overflow-hidden rounded-full bg-amber-soft">
              <div className="h-full bg-turf" style={{ width: `${Math.max(0, Math.min(1, bowlWp)) * 100}%` }} />
            </div>
            <div className="mt-1 flex justify-between text-[10px] font-semibold text-muted">
              <span>Bowling {pct(bowlWp)}</span>
              <span>Batting {pct(1 - bowlWp)}</span>
            </div>
          </div>
        </div>
      </Card>

      <div className="grid gap-3 md:grid-cols-2">
        {d.recommendations.map((r) => (
          <BowlerCard key={r.bowler_id} r={r} best={r.rank === 1} worst={r.rank === d.recommendations.length && d.recommendations.length > 2} />
        ))}
      </div>

      <SwingChart recs={d.recommendations} />
    </div>
  );
}

function BowlerCard({ r, best, worst }: { r: BowlerRecommendation; best: boolean; worst: boolean }) {
  const up = r.expected_wp_swing >= 0;
  return (
    <div className={cx("flex flex-col rounded-2xl border bg-white p-4 shadow-sm", best ? "border-emerald-300 ring-2 ring-emerald-500/20" : "border-hair")}>
      <div className="flex items-start gap-3">
        <span className={cx("num flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-[15px] font-extrabold", best ? "bg-emerald-600 text-white" : "bg-chalk text-ink-soft")}>#{r.rank}</span>
        <div className="min-w-0 flex-1">
          <a href={href("players", [r.bowler_id])} className="block truncate text-[15px] font-bold text-ink hover:text-turf hover:underline">
            {r.full_name}
          </a>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
            {r.bowling_type && <Pill>{r.bowling_type}</Pill>}
            {best && <Pill tone="turf">Best option</Pill>}
            {worst && <Pill tone="crimson">Avoid here</Pill>}
          </div>
        </div>
        <span
          className={cx(
            "num shrink-0 rounded-full border px-2.5 py-1 text-[12px] font-bold",
            up ? "border-emerald-200 bg-emerald-50 text-emerald-700" : "border-crimson/20 bg-crimson-soft text-crimson",
          )}
          title="Change in the bowling side's win probability over this over"
        >
          ΔWP {pts(r.expected_wp_swing)}
        </span>
      </div>

      <div className="mt-3 grid grid-cols-3 gap-2">
        <Metric label="Exp. runs" value={fmtNum(r.expected_over_runs, 1)} />
        <Metric label="Wicket chance" value={pct(r.expected_wicket_prob)} />
        <Metric label="Bowl WP after" value={pct(r.expected_bowling_win_prob_after, 1)} accent={best} />
      </div>

      <div className="mt-3 flex items-center gap-1.5 text-[12px] text-ink-soft">
        <History size={13} className="shrink-0 text-muted" />
        {r.historical_h2h_balls > 0 ? (
          <span className="num">
            Head-to-head vs these batters: {r.historical_h2h_balls} balls · SR {fmtNum(r.historical_h2h_sr)} · {r.historical_h2h_dismissals} {r.historical_h2h_dismissals === 1 ? "dismissal" : "dismissals"}
          </span>
        ) : (
          <span>No head-to-head history with these batters.</span>
        )}
      </div>
      <p className="mt-2 rounded-lg bg-chalk px-3 py-2 text-[12px] leading-relaxed text-ink-soft">{r.tactical_rationale}</p>
    </div>
  );
}

function Metric({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return (
    <div className="rounded-lg border border-hair px-2.5 py-2">
      <div className="truncate text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-0.5 text-[17px] font-semibold", accent ? "text-emerald-700" : "text-ink")}>{value}</div>
    </div>
  );
}

function SwingChart({ recs }: { recs: BowlerRecommendation[] }) {
  const data = recs.map((r) => ({
    name: r.full_name.split(" ").slice(-1)[0] ?? r.full_name,
    full: r.full_name,
    swing: Number((r.expected_wp_swing * 100).toFixed(2)),
    runs: r.expected_over_runs,
    best: r.rank === 1,
  }));
  const height = Math.max(160, data.length * 44 + 40);
  return (
    <Card>
      <SectionTitle title="Win-probability swing vs expected runs" subtitle="Left: points of bowling-side win probability gained (green) or lost (red) over the over. Right: runs the model expects the over to cost." />
      <div className="grid gap-6 md:grid-cols-2">
        <div className="min-w-0">
          <div className="mb-1 text-xs font-semibold text-ink-soft">ΔWP (pts)</div>
          <ResponsiveContainer width="100%" height={height}>
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
              <CartesianGrid horizontal={false} stroke={C.grid} />
              <XAxis type="number" {...axisProps} tickFormatter={(v: number) => v.toFixed(1)} />
              <YAxis type="category" dataKey="name" {...axisProps} width={84} tick={{ ...axisProps.tick, fontSize: 11 }} />
              <ReferenceLine x={0} stroke={C.muted} />
              <Tooltip {...tooltipProps} labelFormatter={(_, p) => p?.[0]?.payload?.full ?? ""} formatter={(v) => [`${Number(v) >= 0 ? "+" : ""}${Number(v).toFixed(1)} pts`, "ΔWP"]} />
              <Bar dataKey="swing" radius={4} isAnimationActive={false}>
                {data.map((d) => (
                  <Cell key={d.full} fill={d.swing >= 0 ? (d.best ? "#059669" : C.turf) : C.crimson} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="min-w-0">
          <div className="mb-1 text-xs font-semibold text-ink-soft">Expected runs this over</div>
          <ResponsiveContainer width="100%" height={height}>
            <BarChart data={data} layout="vertical" margin={{ top: 4, right: 12, bottom: 0, left: 4 }}>
              <CartesianGrid horizontal={false} stroke={C.grid} />
              <XAxis type="number" {...axisProps} domain={[0, "dataMax + 1"]} tickFormatter={(v: number) => v.toFixed(0)} />
              <YAxis type="category" dataKey="name" {...axisProps} width={84} tick={{ ...axisProps.tick, fontSize: 11 }} />
              <Tooltip {...tooltipProps} labelFormatter={(_, p) => p?.[0]?.payload?.full ?? ""} formatter={(v) => [fmtNum(Number(v), 1), "Expected runs"]} />
              <Bar dataKey="runs" radius={4} isAnimationActive={false}>
                {data.map((d) => (
                  <Cell key={d.full} fill={d.best ? "#059669" : C.slate} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </Card>
  );
}
