import { useEffect, useMemo, useRef, useState, type ComponentProps } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, ReferenceLine, ResponsiveContainer, Text, Tooltip, XAxis, YAxis } from "recharts";
import { GitCompareArrows, Sparkles, X } from "lucide-react";
import { RatingBar, fmtWpa } from "../components/ImpactCard";
import { PhaseControls, SeasonControls, windowFromQuery, windowLabel, windowParams, type SeasonPreset } from "../components/ImpactFilters";
import { MvpBreakdown, MvpExplainer, MvpRolePill } from "../components/MvpBreakdown";
import { PercentileGroup } from "../components/PercentileBar";
import { SearchCombobox, initials } from "../components/SearchCombobox";
import { ShareCardButton } from "../components/ShareCardButton";
import { AsyncBlock, C, Card, ChartLegend, EmptyState, PageHeader, Pill, SectionTitle, Segmented, Skeleton, SkeletonCard, Sparkline, axisProps, cx, tooltipProps } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, type Route } from "../lib/router";
import type { CompareParams, ComparePlayer, CompareResponse, CompareRole, Phase, Role } from "../types/api";
import { BOWLING_TYPES, PHASES } from "../types/api";

const MAX_PLAYERS = 4;
/** Slot colours, fixed by pick order so a player keeps the same colour on every chart. */
const SLOT_COLORS = [C.turf, C.amber, "#4F46E5", C.crimson];

const PRESETS: { label: string; role: CompareRole; ids: string[] }[] = [
  { label: "Gill vs Jaiswal vs Abhishek", role: "batting", ids: ["b4b99816", "6c19c6e5", "f29185a1"] },
  { label: "Bumrah vs Arshdeep vs Varun", role: "bowling", ids: ["462411b3", "244048f6", "5b7ab5a9"] },
  { label: "Kohli vs AB vs Rohit", role: "batting", ids: ["ba607b88", "c4487b84", "740742ef"] },
  { label: "SKY vs Buttler vs Gayle", role: "batting", ids: ["271f83cd", "99b75528", "db584dad"] },
  { label: "Bumrah vs Malinga vs Narine", role: "bowling", ids: ["462411b3", "a12e1d51", "9d430b40"] },
  { label: "Rashid vs Chahal vs Jadeja", role: "bowling", ids: ["5f547c8b", "57ee1fde", "fe93fd9d"] },
  { label: "Bumrah vs Kohli vs Narine", role: "overall", ids: ["462411b3", "ba607b88", "9d430b40"] },
  { label: "Bumrah vs SKY vs Russell", role: "overall", ids: ["462411b3", "271f83cd", "bbd41817"] },
];

const SEASON_PRESETS: SeasonPreset[] = [
  { label: "Career", window: null },
  { label: "2026", window: { from: 2026, to: 2026 } },
  { label: "2025", window: { from: 2025, to: 2025 } },
  { label: "Last 3 (2024–26)", window: { from: 2024, to: 2026 } },
  { label: "Impact Era (2023–26)", window: { from: 2023, to: 2026 } },
];

const BOWLING_TYPE_SHORT: Record<string, string> = {
  "Right-arm Pace": "RA pace",
  "Left-arm Pace": "LA pace",
  "Off-spin": "Off-spin",
  "Leg-spin": "Leg-spin",
  "Left-arm Orthodox": "LA orthodox",
  "Left-arm Wrist-spin": "LA wrist-spin",
};

function parseIds(raw: string | null): string[] {
  const seen = new Set<string>();
  for (const id of (raw ?? "").split(",").map((s) => s.trim())) if (id && seen.size < MAX_PLAYERS) seen.add(id);
  return [...seen];
}

const playerName = (p: ComparePlayer) => p.player.display_name || p.player.full_name || p.player.name;

export default function ComparePage({ route }: { route: Route }) {
  const rawIds = route.query.get("ids");
  const requestedRole = route.query.get("role");
  const role: CompareRole = requestedRole === "overall" || requestedRole === "bowling" ? requestedRole : "batting";
  const window = windowFromQuery(route.query);
  const phase = PHASES.find(value => value.toLowerCase() === route.query.get("phase")?.toLowerCase());
  const ids = rawIds === null ? PRESETS[0].ids : parseIds(rawIds);
  const idsKey = ids.join(",");
  const ready = ids.length >= 2;
  const [presetsOpen, setPresetsOpen] = useState(false);

  const ground = route.query.get("ground") ?? undefined;
  const style = route.query.get("bowling_type") ?? undefined;
  const category = route.query.get("bowling_category") ?? undefined;
  const inningsParam = route.query.get("innings");
  const innings = inningsParam === "1" ? 1 : inningsParam === "2" ? 2 : undefined;
  const filters = { ...windowParams(window), phase, ground, bowling_type: style, bowling_category: category, innings } as const;
  const go = (nextIds: string[], nextRole: CompareRole, nextWindow = window, nextPhase?: Phase | null) => {
    const params = new URLSearchParams({ ids: nextIds.join(",") });
    if (nextRole !== "batting") params.set("role", nextRole);
    if (nextWindow) {
      params.set("season_from", String(nextWindow.from));
      params.set("season_to", String(nextWindow.to));
    }
    const chosenPhase = nextPhase === undefined ? phase : nextPhase;
    if (chosenPhase) params.set("phase", chosenPhase);
    for (const [key, value] of Object.entries({ ground, bowling_type: style, bowling_category: category, innings })) {
      if (value) params.set(key, String(value));
    }
    const next = `#/compare?${params}`;
    if (location.hash !== next) location.hash = next;
  };
  const comparisonKey = `compare:${idsKey}|${role}|${JSON.stringify(filters)}`;
  const cmp = useAsync(async (signal) => ({ key: comparisonKey, result: await api.comparePlayers({ ids, role, ...filters }, signal) }), comparisonKey, ready);
  const activeComparison = cmp.data?.key === comparisonKey ? cmp.data.result : null;
  // Names picked from search this session, so pills have a label before the comparison loads.
  const [picked, setPicked] = useState<Record<string, string>>({});
  // A lone id (arriving from a player profile) has no comparison to read its name from yet.
  const lone = useAsync((s) => api.player(ids[0], {}, s), ids[0] ?? "", ids.length === 1 && !picked[ids[0]]);

  const labels: Record<string, string> = { ...picked };
  if (lone.data && ids.length === 1) labels[lone.data.player.player_id] = lone.data.player.display_name || lone.data.player.full_name || lone.data.player.name;
  if (cmp.data) for (const p of cmp.data.result.players) labels[p.player.player_id] = playerName(p);

  const add = (id: string, name: string) => {
    if (ids.includes(id) || ids.length >= MAX_PLAYERS) return;
    setPicked((m) => ({ ...m, [id]: name }));
    go([...ids, id], role);
  };
  const remove = (id: string) => go(ids.filter((x) => x !== id), role);

  return (
    <div className="space-y-3">
      <PageHeader
        eyebrow="Compare"
        title="Player DNA, side by side"
        subtitle="Compare MVP points, IPL percentiles, phase splits and season trajectories."
        compact
      />

      <Card pad={false} className="p-2.5 sm:p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Segmented<CompareRole> ariaLabel="Comparison discipline"
            size="sm"
            value={role}
            onChange={(r) => go(ids, r)}
            options={[
              { value: "overall", label: "Overall / MVP" },
              { value: "batting", label: "Batting" },
              { value: "bowling", label: "Bowling" },
            ]}
          />
          {ids.map((id, i) => (
            <span key={id} className="inline-flex h-8 items-center gap-1.5 rounded-full border bg-white pl-1 pr-1.5 text-xs font-semibold text-ink" style={{ borderColor: SLOT_COLORS[i] }}>
              <span className="flex h-6 w-6 items-center justify-center rounded-full text-[11px] font-bold text-white" style={{ background: SLOT_COLORS[i] }}>
                {labels[id] ? initials(labels[id]) : "…"}
              </span>
              <span className="max-w-[180px] truncate">{labels[id] ?? <Skeleton className="inline-block h-3 w-20 align-middle" />}</span>
              <button onClick={() => remove(id)} className="rounded-full p-0.5 text-muted hover:bg-chalk hover:text-ink" aria-label={`Remove ${labels[id] ?? id}`}>
                <X size={14} />
              </button>
            </span>
          ))}
          {ids.length < MAX_PLAYERS && (
            <div className="w-full sm:w-48">
              <SearchCombobox
                include={["players"]}
                placeholder="Add another player…"
                onSelect={(h) => h.kind === "player" && add(h.player.player_id, h.player.display_name || h.player.full_name || h.player.name)}
              />
            </div>
          )}
          <div className="ml-auto flex items-center gap-2">
            <span className="num text-xs text-muted">{ids.length}/{MAX_PLAYERS} players</span>
            {ids.length > 0 && <button type="button" className="cc-action" onClick={() => go([], role)}>Clear</button>}
          </div>
        </div>

        <div className="mt-3 space-y-2 border-t border-hair pt-3">
          <SeasonControls window={window} presets={SEASON_PRESETS} onChange={next => go(ids, role, next)} />
          <PhaseControls phase={phase} onChange={next => go(ids, role, window, next ?? null)} />
        </div>

        <div className={cx("mt-2 gap-2 border-t border-hair pt-2", ids.length ? "flex flex-wrap items-center" : "grid")}>
          <button type="button" className="cc-action sm:hidden" aria-expanded={presetsOpen} aria-controls="compare-presets" onClick={() => setPresetsOpen(open => !open)}>
            <Sparkles size={12} /> Presets
          </button>
          <div className="hidden items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted sm:flex">
            <Sparkles size={12} /> Presets
          </div>
          <div id="compare-presets" className={cx(ids.length
            ? cx(presetsOpen ? "flex" : "hidden sm:flex", "flex-wrap gap-1.5")
            : cx(presetsOpen ? "grid" : "hidden sm:grid", "gap-2 sm:grid-cols-2 lg:grid-cols-3"))}>
            {PRESETS.map((p) => {
              const active = p.role === role && p.ids.join(",") === idsKey;
              return (
                <button
                  key={p.label}
                  onClick={() => { go(p.ids, p.role); setPresetsOpen(false); }}
                  aria-pressed={active}
                  className={cx(
                    "inline-flex flex-wrap items-center gap-1.5 border text-left font-semibold transition-colors",
                    ids.length ? "rounded-full px-2.5 py-1 text-[11px]" : "justify-between rounded-lg px-3 py-2.5 text-xs",
                    active ? "border-ink bg-ink text-white" : "border-hair bg-white text-ink-soft hover:border-ink hover:text-ink",
                  )}
                >
                  {p.label}
                  <span className={cx("rounded px-1 text-[10px] uppercase tracking-wider", active ? "bg-white/15" : "bg-chalk text-muted")}>{p.role === "overall" ? "Overall / MVP" : p.role}</span>
                </button>
              );
            })}
          </div>
        </div>
      </Card>

      {!ready ? (
        <EmptyState
          icon={<GitCompareArrows size={22} />}
          title={ids.length ? "Add one more player" : "Choose players to compare"}
          hint="Search above or start from a preset. Up to four players at once."
        />
      ) : (
        <AsyncBlock
          state={{ ...cmp, data: activeComparison }}
          skeleton={
            <div className="space-y-5">
              <div className={cx("grid gap-3 md:grid-cols-2", ids.length === 3 && "lg:grid-cols-3", ids.length === 4 && "xl:grid-cols-4")}>
                {ids.map((id) => (
                  <SkeletonCard key={id} height="h-48" />
                ))}
              </div>
              <SkeletonCard height="h-96" />
            </div>
          }
        >
          {(d) => <CompareBody d={d} ids={ids} career={!window} filters={filters}
            hasExtraScope={Boolean(d.filters?.ground || d.filters?.innings || d.filters?.bowling_type || d.filters?.bowling_category)}
            seasonPhaseScope={[windowLabel(window), d.phase].filter(Boolean).join(" · ")}
            extraScope={[ground, category ?? style, innings && `Innings ${innings}`].filter(Boolean).join(" · ")} />}
        </AsyncBlock>
      )}
    </div>
  );
}

function CompareBody({ d, ids, seasonPhaseScope, extraScope, hasExtraScope, career, filters }: {
  d: CompareResponse; ids: string[]; seasonPhaseScope: string; extraScope: string; hasExtraScope: boolean;
  career: boolean; filters: Omit<CompareParams, "ids" | "role">;
}) {
  const [showCharts, setShowCharts] = useState(false);
  useEffect(() => {
    // Let the scoped result and player cards paint before mounting the charts.
    let frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() => setShowCharts(true));
    });
    return () => cancelAnimationFrame(frame);
  }, []);
  // Colour follows the URL order, not the response order, so a player's colour matches their pill.
  const players = useMemo(() => {
    const byId = new Map(d.players.map((p) => [p.player.player_id, p]));
    const ordered = ids.map((id) => byId.get(id)).filter((p): p is ComparePlayer => !!p);
    return ordered.length === d.players.length ? ordered : d.players;
  }, [d.players, ids]);
  const colorOf = (i: number) => SLOT_COLORS[i % SLOT_COLORS.length];
  const series = players.map((p, i) => ({ id: p.player.player_id, name: playerName(p), color: colorOf(i) }));
  const scope = hasExtraScope ? `${seasonPhaseScope} · ${extraScope}` : seasonPhaseScope;
  const mvpScope = hasExtraScope ? `All-ground ${seasonPhaseScope} MVP` : undefined;
  const leaderScope = d.role === "overall" && mvpScope ? mvpScope : scope;
  const label = d.role === "overall" ? "MVP points" : d.role === "batting" ? "runs" : "wickets";
  const digits = d.role === "overall" ? 1 : 0;
  const ranked = players.flatMap(player => {
    const value = d.role === "overall" ? player.mvp?.mvp_points : d.role === "batting" ? player.batting_summary?.runs : player.bowling_summary?.wickets;
    return isNum(value) ? [{ player, value }] : [];
  }).sort((a, b) => b.value - a.value);
  const [leader, runner] = ranked;
  const leaders = leader ? ranked.filter(p => p.value === leader.value) : [];

  const fmtLeader = (v: number) => (digits === 0 ? fmtInt(v) : fmtNum(v, digits));
  const fmtGap = (v: number) => (digits === 0 ? `${v >= 0 ? "+" : "−"}${fmtInt(Math.abs(v))}` : fmtSigned(v, digits));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {leader && <p className="min-w-0 grow rounded-lg border border-turf/25 bg-turf-soft px-3 py-2 text-sm font-semibold">
          {leaders.length > 1 ? `${leaders.map(p => playerName(p.player)).join(" and ")} share the lead in ${leaderScope} at ${fmtLeader(leader.value)} ${label}.`
            : `${playerName(leader.player)} leads in ${leaderScope} among these players at ${fmtLeader(leader.value)} ${label}${runner ? ` (${fmtGap(leader.value - runner.value)} over ${playerName(runner.player)})` : ""}.`}
        </p>}
        <ShareCardButton
          title={series.map((player) => player.name).join(" vs ")}
          eyebrow={d.role === "overall" ? mvpScope ?? `${scope} · MVP comparison` : `${scope} · ${d.role} comparison`}
          subStats={players.map((player) => ({
            label: playerName(player),
            value: d.role === "overall" ? `${fmtNum(player.mvp?.mvp_points, 1)} MVP pts`
              : d.role === "batting" ? `${fmtInt(player.batting_summary?.runs)} runs` : `${fmtInt(player.bowling_summary?.wickets)} wickets`,
          }))}
          filename="creasecheck-player-comparison"
        />
      </div>
      <p className="text-xs text-muted">TrueSR · strike rate vs context par. RAA · runs above average. WPA · win probability added.</p>
      <div className={cx("grid gap-3 md:grid-cols-2", players.length === 3 && "lg:grid-cols-3", players.length === 4 && "xl:grid-cols-4")}>
        {players.map((p, i) => (
          <DnaCard key={p.player.player_id} p={p} role={d.role} color={colorOf(i)} qualifyBalls={d.dna_basis.qualify_balls}
            scope={scope} mvpScope={mvpScope} career={career && !hasExtraScope} phase={d.phase}
            leading={leaders.some(({ player }) => player === p)}
            profileLink={href("players", [p.player.player_id], { ...filters, ids: ids.join(","), role: d.role })} />
        ))}
      </div>
      {showCharts ? <>
        <RadarSection d={d} players={players} series={series} hasExtraScope={hasExtraScope}
          seasonPhaseScope={seasonPhaseScope} extraScope={extraScope} />
        {d.role === "overall" ? <MvpPhaseSection d={d} players={players} series={series} allGrounds={hasExtraScope} /> :
          <div className={cx("grid gap-5", d.role === "batting" && "lg:grid-cols-2")}>
            <PhaseSection d={d} players={players} series={series} />
            {d.role === "batting" && <BowlingTypeSection d={d} players={players} series={series} />}
          </div>}
      </> : <SkeletonCard height="h-96" />}
      <SeasonSection d={d} players={players} series={series} mvpScope={mvpScope} />
      {showCharts && d.formula && <MvpExplainer formula={d.formula} />}
    </div>
  );
}

type Series = { id: string; name: string; color: string }[];

function CompareChart({ height, children }: { height: number; children: ComponentProps<typeof ResponsiveContainer>["children"] }) {
  const chart = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!chart.current || visible) return;
    if (typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        setVisible(true);
        observer.disconnect();
      }
    });
    observer.observe(chart.current);
    return () => observer.disconnect();
  }, [visible]);
  return <div ref={chart} style={{ height }}>
    {visible && <ResponsiveContainer width="100%" height={height}>{children}</ResponsiveContainer>}
  </div>;
}

// ---------------------------------------------------------------- DNA card

function DnaCard({ p, role, color, qualifyBalls, scope, mvpScope, career, phase, leading, profileLink }: {
  p: ComparePlayer; role: CompareRole; color: string; qualifyBalls: number; scope: string;
  mvpScope?: string; career: boolean; phase: Phase | null; leading: boolean;
  profileLink: string;
}) {
  const pl = p.player;
  const name = playerName(p);
  const span = career && pl.first_season && pl.last_season
    ? `IPL ${pl.first_season === pl.last_season ? pl.first_season : `${pl.first_season}–${pl.last_season}`}${phase ? ` · ${phase}` : ""}` : scope;
  const facts = [pl.batting_hand && pl.batting_hand !== "Unknown" ? `${pl.batting_hand} bat` : null, pl.bowling_type && pl.bowling_type !== "Unknown" ? pl.bowling_type : null, pl.country].filter(Boolean);
  const details = p.archetype_details.length ? p.archetype_details : p.archetypes.map((tag) => ({ tag, basis: null, percentile: null, reason: tag }));

  const bat = p.batting_summary;
  const bowl = p.bowling_summary;
  const seasonMetric = role === "overall" ? "mvp_points" : role === "batting" ? "runs" : "wickets";
  const seasonPoints = p.by_season.map(s => ({ label: `${s.season} ${role === "overall" ? "MVP points" : seasonMetric}`, value: s[seasonMetric] ?? null }));
  const summary: { label: string; value: string }[] =
    role === "overall" ? [
      { label: "Runs", value: fmtInt(bat?.runs) },
      { label: "Wickets", value: fmtInt(bowl?.wickets) },
      { label: "Matches", value: fmtInt(p.mvp?.matches) },
      { label: "Total RAA", value: fmtSigned(p.mvp?.total_raa, 1) },
      { label: "Total WPA", value: fmtWpa(p.mvp?.total_wpa) },
      { label: "Clutch WPA", value: fmtWpa(p.mvp?.clutch_wpa) },
    ] : role === "batting"
      ? [
          { label: "Runs", value: fmtInt(bat?.runs) },
          { label: "Avg", value: fmtNum(bat?.average) },
          { label: "SR", value: fmtNum(bat?.strike_rate) },
          { label: "Inns", value: fmtInt(bat?.innings) },
          { label: "4s / 6s", value: bat ? `${fmtInt(bat.fours)} / ${fmtInt(bat.sixes)}` : "—" },
          { label: "Boundary %", value: fmtPct(bat?.boundary_pct) },
        ]
      : [
          { label: "Wickets", value: fmtInt(bowl?.wickets) },
          { label: "Econ", value: fmtNum(bowl?.economy, 2) },
          { label: "Avg", value: fmtNum(bowl?.average) },
          { label: "Balls/wkt", value: fmtNum(bowl?.strike_rate) },
          { label: "Overs", value: fmtNum(bowl?.overs, 1) },
          { label: "Dot %", value: fmtPct(bowl?.dot_pct) },
        ];

  return (
    <Card pad={false} className="@container relative overflow-hidden p-3 sm:p-3.5">
      <div className="absolute inset-x-0 top-0 h-1" style={{ background: color }} />
      <div className="flex items-start gap-3">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-[15px] font-extrabold text-white" style={{ background: color }}>
          {initials(name)}
        </span>
        <div className="min-w-0 flex-1">
          <a href={profileLink} className="block font-editorial text-[21px] font-semibold leading-[1.08] tracking-tight text-ink hover:underline" title={`Open ${name}'s profile`}>
            {name}
          </a>
          <div className="mt-1 text-[12px] leading-snug text-muted">{facts.join(" · ")}</div>
          <div className="mt-1 text-[11px] font-semibold text-turf">{span}</div>
        </div>
      </div>

      <div className="mt-2.5 grid grid-cols-3 gap-x-3 gap-y-2 border-y border-hair py-2">
        {summary.map((s) => (
          <div key={s.label} className="min-w-0">
            <div className="truncate text-[10px] font-semibold uppercase tracking-wider text-muted">{s.label}</div>
            <div className={cx("num mt-0.5 truncate text-[16px] font-semibold",
              leading && ((role === "batting" && s.label === "Runs") || (role === "bowling" && s.label === "Wickets")) ? "text-turf-strong" : "text-ink")}>{s.value}</div>
          </div>
        ))}
      </div>

      {p.mvp ? <div className={cx("mt-2.5 rounded-lg border p-2.5", role === "overall" && leading ? "border-turf/45 bg-turf-soft" : "border-turf/20 bg-turf-soft/60")}>
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="eyebrow text-turf">{mvpScope ?? "CreaseCheck MVP"}</span>
          {p.mvp.is_season_mvp ? <Pill tone="amber">{phase ? `#1 ${phase} Season MVP` : "#1 Season MVP"}</Pill> : p.mvp.mvp_rank !== null
            ? <span title={`Rank of ${p.mvp.mvp_pool_size} eligible players`}><Pill tone="turf">#{p.mvp.mvp_rank} MVP</Pill></span>
            : <Pill>Below match minimum</Pill>}
        </div>
        <div className="my-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs text-muted">
          <span><strong className="num text-xl text-turf">{fmtNum(p.mvp.mvp_points, 1)}</strong> MVP Points</span>
          <span><strong className="num text-sm text-ink">{fmtNum(p.mvp.mvp_per_match, 2)}</strong> / Match</span>
        </div>
        {mvpScope && role === "overall" && <p className="mb-2 text-[11px] text-muted">Matches, RAA and WPA also use this all-ground scope.</p>}
        <MvpBreakdown points={p.mvp} showValues />
      </div> : <div className="mt-2.5 rounded-lg border border-dashed border-hair p-2 text-xs text-muted">No MVP data in this scope.</div>}

      <div className="mt-2 flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-muted">{role === "overall" ? "Role" : "Playing traits"}</div>
          <div className="flex flex-wrap gap-1">
          {role === "overall" && p.mvp ? <MvpRolePill role={p.mvp.role_tag} /> : details.length === 0 ? (
            <span className="text-[11px] text-muted">{p.dna_qualified ? "No standout trait" : `Under ${fmtInt(qualifyBalls)} balls`}</span>
          ) : (
            details.map(a => <span key={a.tag} title={a.reason} className="cursor-help"><Pill>{a.tag}</Pill></span>)
          )}
          </div>
        </div>
        {seasonPoints.length > 1 && <div className="shrink-0"><Sparkline points={seasonPoints} color={color} /></div>}
      </div>

      {role !== "overall" && <ImpactStrip p={p} role={role} allGrounds={Boolean(mvpScope)} />}
      {role === "overall" && p.impact && <div className="mt-2 grid gap-1 rounded-lg border border-hair px-2.5 py-2 text-xs">
        {mvpScope && <span className="text-muted">All-ground impact</span>}
        {p.impact.batting && <div className="flex items-center gap-2"><span>Bat impact</span><RatingBar value={p.impact.batting.impact_rating} wide /></div>}
        {p.impact.bowling && <div className="flex items-center gap-2"><span>Bowl impact</span><RatingBar value={p.impact.bowling.impact_rating} wide /></div>}
      </div>}
    </Card>
  );
}

function ImpactStrip({ p, role, allGrounds }: { p: ComparePlayer; role: Role; allGrounds: boolean }) {
  if (!p.impact) {
    return <div className="mt-2.5 rounded-lg border border-dashed border-hair px-2.5 py-2 text-[11px] text-muted">Impact numbers appear once the impact model is trained.</div>;
  }
  const block = role === "batting" ? p.impact.batting : p.impact.bowling;
  if (!block) return <div className="mt-2.5 rounded-lg border border-dashed border-hair px-2.5 py-2 text-[11px] text-muted">No {role} impact on record.</div>;
  const delta = "true_sr_delta" in block ? block.true_sr_delta : block.true_econ_delta;
  const deltaGood = isNum(delta) && Math.abs(delta) >= 0.005 ? (role === "batting" ? delta > 0 : delta < 0) : null;
  const tone = (v: number | null) => (isNum(v) && Math.abs(v) >= 0.005 ? (v > 0 ? "text-emerald-700" : "text-crimson") : "text-ink");

  const cells: { label: string; value: string; cls: string; help: string }[] = [
    {
      label: role === "batting" ? "TrueSR" : "TrueEcon",
      value: fmtSigned(delta, role === "batting" ? 1 : 2),
      cls: deltaGood === null ? "text-ink" : deltaGood ? "text-emerald-700" : "text-crimson",
      help:
        role === "batting"
          ? "Strike rate above (+) or below (−) what an average batter would have managed in the same match situations."
          : "Economy above (+) or below (−) what an average bowler would have conceded in the same situations. Negative is better.",
    },
    { label: "RAA", value: fmtSigned(block.raa, 0), cls: tone(block.raa), help: "Runs above average: runs gained over a league-average player in the same situations." },
    { label: "Total WPA", value: fmtWpa(block.total_wpa), cls: tone(block.total_wpa), help: "Win probability added, summed over every ball. 1.00 is one whole win created." },
    { label: "Clutch WPA", value: fmtWpa(block.clutch_wpa), cls: tone(block.clutch_wpa), help: "Win probability added on high-pressure balls only, where the result swung most." },
  ];

  return (
    <div className="mt-2.5 rounded-lg border border-hair bg-chalk/60 p-2.5">
      {allGrounds && <p className="mb-1.5 text-[11px] text-muted">All-ground impact</p>}
      <div className="grid grid-cols-2 gap-2 @[22rem]:grid-cols-4">
        {cells.map((c) => (
          <div key={c.label} className="min-w-0 cursor-help" title={c.help}>
            <div className="truncate text-[9.5px] font-semibold uppercase tracking-wider text-muted">{c.label}</div>
            <div className={cx("num mt-0.5 truncate text-[14px] font-semibold", c.cls)}>{c.value}</div>
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex items-center gap-2" title="Impact Rating: percentile (0–100) among qualified players, combining the numbers above.">
        <span className="shrink-0 text-[9.5px] font-semibold uppercase tracking-wider text-muted">Impact</span>
        <RatingBar value={block.impact_rating} wide />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- Charts

function SeriesLegend({ series }: { series: Series }) {
  return <ChartLegend items={series.map((s) => ({ label: s.name, color: s.color }))} />;
}

function RadarSection({ d, players, series, hasExtraScope, seasonPhaseScope, extraScope }: {
  d: CompareResponse; players: ComparePlayer[]; series: Series;
  hasExtraScope: boolean; seasonPhaseScope: string; extraScope: string;
}) {
  const b = d.dna_basis;
  const [focusId, setFocusId] = useState<string>(players[0]?.player.player_id ?? "");
  const focus = players.find((p) => p.player.player_id === focusId) ?? players[0];
  const focusColor = series.find((s) => s.id === focus?.player.player_id)?.color ?? C.turf;
  const missing = players.map((player) => ({
    name: playerName(player),
    axes: d.radar_axes.filter((axis) => !isNum(player.dna[axis.key])).map((axis) => axis.label),
  })).filter((player) => player.axes.length > 0);
  const data = d.radar_axes
    .filter((axis) => players.every((player) => isNum(player.dna[axis.key])))
    .map((axis) => Object.fromEntries([
      ["axis", axis.label],
      ...players.map((player) => [player.player.player_id, player.dna[axis.key]]),
    ]));
  const unqualified = players.filter((p) => !p.dna_qualified);
  const peers = d.role === "overall" ? "players" : d.role === "batting" ? "batters" : "bowlers";
  const qualification = d.role === "overall" ? `${b.qualify_matches}+ matches` : `${fmtInt(b.qualify_balls)}+ balls`;
  const splitNote = d.role === "overall" ? "" : ` (${fmtInt(b.split_min_balls)}+ for split metrics)`;
  // Split-based axes (vs spin, vs pace, death, powerplay) qualify on the smaller split threshold.
  const isSplitAxis = (key: string) => /mastery|death|powerplay/.test(key);
  const scopeNote = hasExtraScope
    ? `All grounds · ${seasonPhaseScope} — player cards show ${extraScope} splits.` : `${seasonPhaseScope}.`;

  return (
    <Card>
      <SectionTitle
        title="DNA radar & percentile breakdown"
        subtitle={`${scopeNote} 100 is best among IPL ${peers} with ${qualification}${splitNote}.`}
        right={<SeriesLegend series={series} />}
      />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] lg:gap-8">
        <div className="min-w-0">
        {data.length >= 3 ? <CompareChart height={320}>
          <RadarChart data={data} outerRadius="57%" margin={{ top: 12, right: 26, bottom: 12, left: 26 }}>
            <PolarGrid stroke={C.grid} />
            <PolarAngleAxis dataKey="axis" tick={({ x, y, textAnchor, payload }) => (
              <Text x={x} y={y} width={64} textAnchor={textAnchor} verticalAnchor="middle" fill={C.inkSoft} fontSize={11}>{String(payload.value)}</Text>
            )} />
            <PolarRadiusAxis domain={[0, 100]} tickCount={5} angle={90} tick={{ fill: C.muted, fontSize: 10, fontFamily: "JetBrains Mono" }} axisLine={false} />
            <Tooltip
              {...tooltipProps}
              formatter={(value, name) => [`${fmtNum(Number(value), 0)}th pct`, String(name)]}
            />
            {series.map((s) => (
              <Radar key={s.id} name={s.name} dataKey={s.id} stroke={s.color} fill={s.color} fillOpacity={0.12} strokeWidth={2} dot={{ r: 2.5, fill: s.color }} isAnimationActive={false} />
            ))}
          </RadarChart>
        </CompareChart> : <EmptyState title="Fewer than three shared radar axes qualify" />}
        {missing.length > 0 && <ul className="space-y-1 border-t border-hair pt-2 text-xs text-muted">
          {missing.map((player) => <li key={player.name}><strong className="text-ink">{player.name}</strong> · Insufficient sample or data for {player.axes.join(", ")}.</li>)}
        </ul>}
        </div>
        <div className="min-w-0 self-center">
          {players.length > 1 && (
            <div className="no-scrollbar mb-3 overflow-x-auto">
              <Segmented ariaLabel="Player to highlight"
                size="sm"
                value={focus?.player.player_id ?? ""}
                onChange={setFocusId}
                options={series.map((s) => ({
                  value: s.id,
                  label: (
                    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                      <span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />
                      {s.name}
                    </span>
                  ),
                }))}
              />
            </div>
          )}
          {focus && (
            <PercentileGroup
              title={
                <span className="inline-flex items-center gap-2 normal-case tracking-normal">
                  <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: focusColor }} />
                  <span className="text-[13px] text-ink">{playerName(focus)}</span>
                </span>
              }
              valueHeader={hasExtraScope ? "All grounds" : "Selected scope"}
              rows={d.radar_axes.map((ax) => ({
                key: ax.key,
                label: ax.label,
                description: ax.description,
                value: dnaRawValue(focus, d.role, ax.key),
                percentile: focus.dna[ax.key],
                missing:
                  ax.key === "clutch_impact" && !b.clutch_available ? "Impact data unavailable" : isSplitAxis(ax.key) ? `Under ${fmtInt(b.split_min_balls)} balls` : "Insufficient data",
              }))}
              footer={
                unqualified.length > 0 ? (
                  <span className="text-amber">
                    {unqualified.map((p) => playerName(p)).join(", ")} {unqualified.length === 1 ? "is" : "are"} below the {qualification} peer threshold.
                  </span>
                ) : undefined
              }
            />
          )}
        </div>
      </div>
    </Card>
  );
}

function dnaRawValue(p: ComparePlayer, role: CompareRole, key: string): string {
  const value = p.dna_values[key];
  if (key === "clutch_impact" || key === "peak_impact") return fmtWpa(value, 3);
  if (key === "boundary_power" || key === "dot_pressure") return fmtPct(value, 1);
  if (key === "strike_threat") return isNum(value) && value > 0 ? `${fmtNum(1 / value, 1)} balls/wkt` : "—";
  return fmtNum(value, role === "bowling" || key === "mvp_per_match" ? 2 : 1);
}

/**
 * Builds grouped-bar rows: one row per category, one numeric field per player.
 * Splits under the API's minimum ball count are blanked rather than drawn, since a strike rate off 20 balls is noise.
 */
function groupedRows<R extends { balls: number }>(
  categories: string[],
  players: ComparePlayer[],
  rowsOf: (p: ComparePlayer) => R[],
  match: (r: R, cat: string) => boolean,
  metric: (r: R) => number | null | undefined,
  minBalls: number,
  label: (cat: string) => string = (c) => c,
) {
  return categories.map((cat) => {
    const row: Record<string, string | number | null> = { cat: label(cat) };
    for (const p of players) {
      const r = rowsOf(p).find((x) => match(x, cat));
      const v = r ? metric(r) : null;
      row[p.player.player_id] = r && r.balls >= minBalls && isNum(v) ? v : null;
      row[`${p.player.player_id}__balls`] = r?.balls ?? 0;
    }
    return row;
  });
}

type BarDatum = Record<string, string | number | null>;

function GroupedBars({ data, series, digits, signed = false, mvp = false }: {
  data: BarDatum[]; series: Series; digits: number; signed?: boolean; mvp?: boolean;
}) {
  return (
    <CompareChart height={280}>
      <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }} barCategoryGap="22%">
        <CartesianGrid vertical={false} stroke={C.grid} />
        <XAxis dataKey="cat" {...axisProps} interval="preserveStartEnd" tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 11 }} />
        <YAxis {...axisProps} domain={signed ? ["auto", "auto"] : [0, "auto"]} />
        {signed && <ReferenceLine y={0} stroke={C.muted} />}
        <Tooltip
          {...tooltipProps}
          formatter={(v, n, item) => {
            const row = item.payload as BarDatum;
            const id = String(item.dataKey);
            const value = signed ? fmtSigned(Number(v), digits) : fmtNum(Number(v), digits);
            if (mvp) return [`${value} pts · RAA ${fmtSigned(Number(row[id + "__raa"]), 1)} · WPA ${fmtWpa(Number(row[id + "__wpa"]))}`, String(n)];
            return [`${value} (${fmtInt(Number(row[id + "__balls"]))} balls)`, String(n)];
          }}
        />
        {series.map((s) => (
          <Bar key={s.id} dataKey={s.id} name={s.name} fill={s.color} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        ))}
      </BarChart>
    </CompareChart>
  );
}

function ChartMode({ mode, onChange }: { mode: "raw" | "peers"; onChange: (mode: "raw" | "peers") => void }) {
  return <Segmented ariaLabel="Split comparison basis" size="sm" value={mode} onChange={onChange}
    options={[{ value: "raw", label: "Raw rates" }, { value: "peers", label: "vs Matched Peers" }]} />;
}

function MvpPhaseSection({ d, players, series, allGrounds }: {
  d: CompareResponse; players: ComparePlayer[]; series: Series; allGrounds: boolean;
}) {
  const data: BarDatum[] = PHASES.map(phase => {
    const row: BarDatum = { cat: phase };
    for (const player of players) {
      const point = player.impact_by_phase.find(p => p.phase === phase);
      const id = player.player.player_id;
      row[id] = point?.mvp_points ?? null;
      row[id + "__raa"] = point?.total_raa ?? null;
      row[id + "__wpa"] = point?.total_wpa ?? null;
    }
    return row;
  });
  return <Card>
    <SectionTitle title="MVP points by phase" subtitle={[
      allGrounds && "All grounds.",
      d.phase && `${d.phase} is selected above. This chart shows all phases for the same seasons.`,
    ].filter(Boolean).join(" ") || undefined}
      right={<SeriesLegend series={series} />} />
    {players.some(p => p.impact_by_phase.length) ? <GroupedBars data={data} series={series} digits={1} signed mvp />
      : <EmptyState title="Phase impact is unavailable" />}
  </Card>;
}

function PhaseSection({ d, players, series }: { d: CompareResponse; players: ComparePlayer[]; series: Series }) {
  const bat = d.role === "batting";
  const [mode, setMode] = useState<"raw" | "peers">("raw");
  const data = groupedRows(
    PHASES,
    players,
    (p) => p.by_phase,
    (r, cat) => r.phase === cat,
    (r) => mode === "peers" ? r.peer_delta : bat ? r.strike_rate : r.economy,
    d.dna_basis.split_min_balls,
  );
  return (
    <Card>
      <SectionTitle
        title={bat ? "Strike rate by phase" : "Economy by phase"}
        right={<ChartMode mode={mode} onChange={setMode} />}
        subtitle={`Powerplay is overs 1–6, middle 7–15, death 16–20. ${bat ? "Higher is better." : "Lower is better."} Splits under ${d.dna_basis.split_min_balls} balls are left blank.`}
      />
      <div className="mb-2">
        <SeriesLegend series={series} />
      </div>
      <GroupedBars data={data} series={series} digits={bat ? 1 : 2} signed={mode === "peers"} />
    </Card>
  );
}

function BowlingTypeSection({ d, players, series }: { d: CompareResponse; players: ComparePlayer[]; series: Series }) {
  const [mode, setMode] = useState<"raw" | "peers">("raw");
  const data = groupedRows(
    BOWLING_TYPES,
    players,
    (p) => p.by_bowling_type,
    (r, cat) => r.bowling_type === cat,
    (r) => mode === "peers" ? r.peer_delta : r.strike_rate,
    d.dna_basis.split_min_balls,
    (c) => BOWLING_TYPE_SHORT[c] ?? c,
  );
  return (
    <Card>
      <SectionTitle title="Strike rate by bowling type" right={<ChartMode mode={mode} onChange={setMode} />}
        subtitle={mode === "peers" ? "Strike rate minus the matched IPL baseline." : `Minimum ${d.dna_basis.split_min_balls} balls per bowling style.`} />
      <div className="mb-2">
        <SeriesLegend series={series} />
      </div>
      <GroupedBars data={data} series={series} digits={1} signed={mode === "peers"} />
    </Card>
  );
}

type SeasonMetric = "runs" | "strike_rate" | "wickets" | "economy" | "mvp_points";

function SeasonSection({ d, players, series, mvpScope }: {
  d: CompareResponse; players: ComparePlayer[]; series: Series; mvpScope?: string;
}) {
  const { role } = d;
  const mvp = { value: "mvp_points", label: "MVP Points", digits: 1, baseline: "league_mvp_avg" } as const;
  const options: { value: SeasonMetric; label: string; digits: number; baseline?: "league_sr" | "league_econ" | "league_mvp_avg" }[] =
    role === "overall" ? [mvp] : role === "batting"
      ? [
          { value: "runs", label: "Runs", digits: 0 },
          { value: "strike_rate", label: "Strike rate", digits: 1, baseline: "league_sr" },
          mvp,
        ]
      : [
          { value: "wickets", label: "Wickets", digits: 0 },
          { value: "economy", label: "Economy", digits: 2, baseline: "league_econ" },
          mvp,
        ];
  const [picked, setPicked] = useState<SeasonMetric | null>(null);
  const opt = options.find(o => o.value === picked) ?? options[0];
  const metric = opt.value;
  const seasons = players.flatMap(p => p.by_season.map(s => s.season));
  const first = Math.min(...seasons);
  const last = Math.max(...seasons);
  const data = Array.from({ length: seasons.length ? last - first + 1 : 0 }, (_, index) => {
    const season = first + index;
    const row: Record<string, number | null> = { season };
    for (const player of players) {
      const point = player.by_season.find(s => s.season === season);
      row[player.player.player_id] = point?.[metric] ?? null;
      if (opt.baseline && isNum(point?.[opt.baseline])) row.league = point[opt.baseline] ?? null;
    }
    return row;
  });
  const showLeague = data.some(row => isNum(row.league));
  const single = data.length === 1 ? data[0] : null;

  return (
    <Card>
      <SectionTitle title={single ? `IPL ${single.season} snapshot` : "Season trajectory"}
        subtitle={(metric === "mvp_points" && mvpScope) || (d.phase ? `${d.phase} only` : undefined)}
        right={options.length > 1 ? <Segmented ariaLabel="Comparison metric" size="sm" value={metric}
          onChange={setPicked} options={options} /> : undefined} />
      {single ? (
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {series.map(s => <div key={s.id} className="rounded-lg border border-hair bg-chalk/50 px-3 py-2">
            <div className="text-sm font-semibold" style={{ color: s.color }}>{s.name}</div>
            <div className="num text-xl font-bold">{fmtNum(single[s.id], opt.digits)} <span className="text-xs text-muted">{opt.label}</span></div>
          </div>)}
        </div>
      ) : data.length === 0 ? <EmptyState title="No season data" /> : <>
        <div className="mb-2">
          <SeriesLegend series={showLeague ? [...series, { id: "league", name: "IPL average (dashed)", color: C.muted }] : series} />
        </div>
        <LineChart responsive style={{ width: "100%", height: 300, minWidth: 0 }}
          data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
          <CartesianGrid vertical={false} stroke={C.grid} />
          <XAxis dataKey="season" {...axisProps} />
          <YAxis {...axisProps} domain={metric === "runs" || metric === "wickets" ? [0, "auto"] : ["auto", "auto"]} />
          <Tooltip {...tooltipProps} formatter={(v, n) => [fmtNum(Number(v), opt.digits), String(n)]} />
          {showLeague && <Line dataKey="league" name="IPL average" stroke={C.muted} strokeDasharray="5 4" dot={false} isAnimationActive={false} />}
          {series.map(s => (
            <Line key={s.id} type="monotone" dataKey={s.id} name={s.name} stroke={s.color} strokeWidth={2.25} dot={{ r: 2.5, fill: s.color }} isAnimationActive={false} />
          ))}
        </LineChart>
      </>}
    </Card>
  );
}
