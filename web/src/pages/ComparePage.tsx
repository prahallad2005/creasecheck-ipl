import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, ResponsiveContainer, Text, Tooltip, XAxis, YAxis } from "recharts";
import { GitCompareArrows, Sparkles, X } from "lucide-react";
import { RatingBar, fmtWpa } from "../components/ImpactCard";
import { PercentileGroup } from "../components/PercentileBar";
import { SearchCombobox, initials } from "../components/SearchCombobox";
import { AsyncBlock, C, Card, ChartLegend, EmptyState, PageHeader, SectionTitle, Segmented, Skeleton, SkeletonCard, axisProps, cx, tooltipProps } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtPct, fmtSigned, isNum } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, navigate, type Route } from "../lib/router";
import type { ComparePlayer, CompareResponse, Role } from "../types/api";
import { BOWLING_TYPES, PHASES } from "../types/api";

const MAX_PLAYERS = 4;
/** Slot colours, fixed by pick order so a player keeps the same colour on every chart. */
const SLOT_COLORS = [C.turf, C.amber, "#4F46E5", C.crimson];

const PRESETS: { label: string; role: Role; ids: string[] }[] = [
  { label: "Kohli vs AB de Villiers vs Rohit", role: "batting", ids: ["ba607b88", "c4487b84", "740742ef"] },
  { label: "SKY vs Jos Buttler vs Chris Gayle", role: "batting", ids: ["271f83cd", "99b75528", "db584dad"] },
  { label: "Bumrah vs Malinga vs Sunil Narine", role: "bowling", ids: ["462411b3", "a12e1d51", "9d430b40"] },
  { label: "Rashid Khan vs Chahal vs Jadeja", role: "bowling", ids: ["5f547c8b", "57ee1fde", "fe93fd9d"] },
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

/** The URL is the state: every change rewrites `#/compare?ids=…&role=…`, so any comparison can be shared as a link. */
function go(ids: string[], role: Role) {
  navigate("compare", [], { ids: ids.join(","), role });
}

const playerName = (p: ComparePlayer) => p.player.full_name || p.player.name;

export default function ComparePage({ route }: { route: Route }) {
  const ids = parseIds(route.query.get("ids"));
  const role: Role = route.query.get("role") === "bowling" ? "bowling" : "batting";
  const idsKey = ids.join(",");
  const ready = ids.length >= 2;

  const cmp = useAsync((s) => api.comparePlayers({ ids, role }, s), `${idsKey}|${role}`, ready);
  // Names picked from search this session, so pills have a label before the comparison loads.
  const [picked, setPicked] = useState<Record<string, string>>({});
  // A lone id (arriving from a player profile) has no comparison to read its name from yet.
  const lone = useAsync((s) => api.player(ids[0], {}, s), ids[0] ?? "", ids.length === 1 && !picked[ids[0]]);

  const labels: Record<string, string> = { ...picked };
  if (lone.data && ids.length === 1) labels[lone.data.player.player_id] = lone.data.player.full_name || lone.data.player.name;
  if (cmp.data) for (const p of cmp.data.players) labels[p.player.player_id] = playerName(p);

  const add = (id: string, name: string) => {
    if (ids.includes(id) || ids.length >= MAX_PLAYERS) return;
    setPicked((m) => ({ ...m, [id]: name }));
    go([...ids, id], role);
  };
  const remove = (id: string) => go(ids.filter((x) => x !== id), role);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Compare"
        title="Player DNA, side by side"
        subtitle="Pick two to four players and see how they differ: career numbers, percentile DNA against every IPL peer, phase and bowling-type splits, and how each career has moved season by season."
      />

      <Card>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Segmented
            value={role}
            onChange={(r) => go(ids, r)}
            options={[
              { value: "batting", label: "Batting" },
              { value: "bowling", label: "Bowling" },
            ]}
          />
          <span className="num text-xs text-muted">
            {ids.length}/{MAX_PLAYERS} players
          </span>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          {ids.map((id, i) => (
            <span key={id} className="inline-flex h-9 items-center gap-2 rounded-full border bg-white pl-1 pr-1.5 text-[13px] font-semibold text-ink" style={{ borderColor: SLOT_COLORS[i] }}>
              <span className="flex h-7 w-7 items-center justify-center rounded-full text-[11px] font-bold text-white" style={{ background: SLOT_COLORS[i] }}>
                {labels[id] ? initials(labels[id]) : "…"}
              </span>
              <span className="max-w-[180px] truncate">{labels[id] ?? <Skeleton className="inline-block h-3 w-20 align-middle" />}</span>
              <button onClick={() => remove(id)} className="rounded-full p-0.5 text-muted hover:bg-chalk hover:text-ink" aria-label={`Remove ${labels[id] ?? id}`}>
                <X size={14} />
              </button>
            </span>
          ))}
          {ids.length < MAX_PLAYERS && (
            <div className="w-full sm:w-[300px]">
              <SearchCombobox
                include={["players"]}
                placeholder={ids.length === 0 ? "Search a player to start…" : "Add another player…"}
                onSelect={(h) => h.kind === "player" && add(h.player.player_id, h.player.full_name || h.player.name)}
              />
            </div>
          )}
        </div>

        <div className="mt-4 border-t border-hair pt-4">
          <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted">
            <Sparkles size={12} /> Presets
          </div>
          <div className="flex flex-wrap gap-2">
            {PRESETS.map((p) => {
              const active = p.role === role && p.ids.join(",") === idsKey;
              return (
                <button
                  key={p.label}
                  onClick={() => go(p.ids, p.role)}
                  className={cx(
                    "inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12px] font-semibold transition-colors",
                    active ? "border-ink bg-ink text-white" : "border-hair bg-white text-ink-soft hover:border-ink hover:text-ink",
                  )}
                >
                  {p.label}
                  <span className={cx("rounded px-1 text-[10px] uppercase tracking-wider", active ? "bg-white/15" : "bg-chalk text-muted")}>{p.role === "batting" ? "bat" : "bowl"}</span>
                </button>
              );
            })}
          </div>
        </div>
      </Card>

      {!ready ? (
        <EmptyState
          icon={<GitCompareArrows size={22} />}
          title={ids.length === 0 ? "Pick at least two players" : "Add one more player"}
          hint="Search above or start from a preset. Up to four players at once."
        />
      ) : (
        <AsyncBlock
          state={cmp}
          skeleton={
            <div className="space-y-5">
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
                {ids.map((id) => (
                  <SkeletonCard key={id} height="h-80" />
                ))}
              </div>
              <SkeletonCard height="h-96" />
            </div>
          }
        >
          {(d) => <CompareBody d={d} ids={ids} />}
        </AsyncBlock>
      )}
    </div>
  );
}

function CompareBody({ d, ids }: { d: CompareResponse; ids: string[] }) {
  // Colour follows the URL order, not the response order, so a player's colour matches their pill.
  const players = useMemo(() => {
    const byId = new Map(d.players.map((p) => [p.player.player_id, p]));
    const ordered = ids.map((id) => byId.get(id)).filter((p): p is ComparePlayer => !!p);
    return ordered.length === d.players.length ? ordered : d.players;
  }, [d.players, ids]);
  const colorOf = (i: number) => SLOT_COLORS[i % SLOT_COLORS.length];
  const series = players.map((p, i) => ({ id: p.player.player_id, name: playerName(p), color: colorOf(i) }));

  return (
    <div className="space-y-5">
      <div className={cx("grid gap-4 md:grid-cols-2", players.length === 3 && "xl:grid-cols-3", players.length === 4 && "xl:grid-cols-4")}>
        {players.map((p, i) => (
          <DnaCard key={p.player.player_id} p={p} role={d.role} color={colorOf(i)} qualifyBalls={d.dna_basis.qualify_balls} />
        ))}
      </div>
      <RadarSection d={d} players={players} series={series} />
      <div className={cx("grid gap-5", d.role === "batting" && "lg:grid-cols-2")}>
        <PhaseSection d={d} players={players} series={series} />
        {d.role === "batting" && <BowlingTypeSection d={d} players={players} series={series} />}
      </div>
      <SeasonSection role={d.role} players={players} series={series} />
    </div>
  );
}

type Series = { id: string; name: string; color: string }[];

// ---------------------------------------------------------------- DNA card

function DnaCard({ p, role, color, qualifyBalls }: { p: ComparePlayer; role: Role; color: string; qualifyBalls: number }) {
  const pl = p.player;
  const name = playerName(p);
  const facts = [pl.batting_hand && pl.batting_hand !== "Unknown" ? `${pl.batting_hand} bat` : null, pl.bowling_type && pl.bowling_type !== "Unknown" ? pl.bowling_type : null, pl.country].filter(Boolean);
  const seasons = isNum(pl.first_season) ? (pl.first_season === pl.last_season || !isNum(pl.last_season) ? `${pl.first_season}` : `${pl.first_season}–${pl.last_season}`) : null;
  const details = p.archetype_details.length ? p.archetype_details : p.archetypes.map((tag) => ({ tag, basis: null, percentile: null, reason: tag }));

  const bat = p.batting_summary;
  const bowl = p.bowling_summary;
  const summary: { label: string; value: string }[] =
    role === "batting"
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
    <Card className="@container relative overflow-hidden">
      <div className="absolute inset-x-0 top-0 h-1" style={{ background: color }} />
      <div className="flex items-start gap-3">
        <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-[15px] font-extrabold text-white" style={{ background: color }}>
          {initials(name)}
        </span>
        <div className="min-w-0 flex-1">
          <a href={href("players", [pl.player_id])} className="block font-editorial text-[23px] font-semibold leading-[1.08] tracking-tight text-ink hover:underline" title={`Open ${name}'s profile`}>
            {name}
          </a>
          <div className="mt-1 text-[12px] leading-snug text-muted">{[...facts, seasons].filter(Boolean).join(" · ")}</div>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-3 gap-x-3 gap-y-3 border-y border-hair py-3">
        {summary.map((s) => (
          <div key={s.label} className="min-w-0">
            <div className="truncate text-[10px] font-semibold uppercase tracking-wider text-muted">{s.label}</div>
            <div className="num mt-0.5 truncate text-[16px] font-semibold text-ink">{s.value}</div>
          </div>
        ))}
      </div>

      <div className="mt-4 flex min-h-[26px] flex-wrap gap-1.5">
        {details.length === 0 ? (
          <span className="text-[11px] text-muted">{p.dna_qualified ? "No standout archetype" : `Under ${fmtInt(qualifyBalls)} balls: no DNA archetype`}</span>
        ) : (
          details.map((a) => (
            <span key={a.tag} title={a.reason} className="cursor-help rounded-full border px-2.5 py-0.5 text-[11px] font-semibold" style={{ borderColor: `${color}55`, background: `${color}12`, color }}>
              {a.tag}
            </span>
          ))
        )}
      </div>

      <ImpactStrip p={p} role={role} />
    </Card>
  );
}

function ImpactStrip({ p, role }: { p: ComparePlayer; role: Role }) {
  if (!p.impact) {
    return <div className="mt-4 rounded-lg border border-dashed border-hair px-3 py-2.5 text-[11px] text-muted">Impact numbers appear once the impact model is trained.</div>;
  }
  const block = role === "batting" ? p.impact.batting : p.impact.bowling;
  if (!block) return <div className="mt-4 rounded-lg border border-dashed border-hair px-3 py-2.5 text-[11px] text-muted">No {role} impact on record.</div>;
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
    <div className="mt-4 rounded-xl border border-hair bg-chalk/60 p-3">
      <div className="grid grid-cols-2 gap-2 @[22rem]:grid-cols-4">
        {cells.map((c) => (
          <div key={c.label} className="min-w-0 cursor-help" title={c.help}>
            <div className="truncate text-[9.5px] font-semibold uppercase tracking-wider text-muted">{c.label}</div>
            <div className={cx("num mt-0.5 truncate text-[14px] font-semibold", c.cls)}>{c.value}</div>
          </div>
        ))}
      </div>
      <div className="mt-2.5 flex items-center gap-2" title="Impact Rating: percentile (0–100) among qualified players, combining the numbers above.">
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

function RadarSection({ d, players, series }: { d: CompareResponse; players: ComparePlayer[]; series: Series }) {
  const b = d.dna_basis;
  const [focusId, setFocusId] = useState<string>(players[0]?.player.player_id ?? "");
  const focus = players.find((p) => p.player.player_id === focusId) ?? players[0];
  const focusColor = series.find((s) => s.id === focus?.player.player_id)?.color ?? C.turf;
  const data = d.radar_axes.map((ax) => {
    const row: Record<string, string | number | null> = { axis: ax.label };
    for (const p of players) {
      const v = p.dna[ax.key];
      // Radar polygons can't skip a vertex, so an unqualified axis sits at the centre; the tooltip says why.
      row[p.player.player_id] = isNum(v) ? v : 0;
      row[`${p.player.player_id}__raw`] = isNum(v) ? v : null;
    }
    return row;
  });
  const unqualified = players.filter((p) => !p.dna_qualified);
  const peers = d.role === "batting" ? "batters" : "bowlers";
  // Split-based axes (vs spin, vs pace, death, powerplay) qualify on the smaller split threshold.
  const isSplitAxis = (key: string) => /mastery|death|powerplay/.test(key);

  return (
    <Card>
      <SectionTitle
        title="DNA radar & percentile breakdown"
        subtitle={
          <>
            Percentiles from 0 to 100 against every IPL {peers} with at least <span className="num">{fmtInt(b.qualify_balls)}</span> career balls ({b.scope}); split axes need{" "}
            <span className="num">{fmtInt(b.split_min_balls)}</span> balls. 100 is always best, so on economy a high percentile means cheap.{" "}
            {b.clutch_available ? "Clutch comes from the win-probability model." : "Clutch is unavailable until the impact model is trained."}
          </>
        }
        right={<SeriesLegend series={series} />}
      />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] lg:gap-8">
        <ResponsiveContainer width="100%" height={380}>
          <RadarChart data={data} outerRadius="63%" margin={{ top: 12, right: 32, bottom: 12, left: 32 }}>
            <PolarGrid stroke={C.grid} />
            <PolarAngleAxis dataKey="axis" tick={({ x, y, textAnchor, payload }) => (
              <Text x={x} y={y} width={64} textAnchor={textAnchor} verticalAnchor="middle" fill={C.inkSoft} fontSize={11}>{String(payload.value)}</Text>
            )} />
            <PolarRadiusAxis domain={[0, 100]} tickCount={5} angle={90} tick={{ fill: C.muted, fontSize: 10, fontFamily: "JetBrains Mono" }} axisLine={false} />
            <Tooltip
              {...tooltipProps}
              formatter={(_v, n, item) => {
                const raw = (item.payload as Record<string, unknown>)[`${String(item.dataKey)}__raw`];
                return [isNum(raw) ? `${fmtNum(raw, 0)}th pct` : "not enough balls", String(n)];
              }}
            />
            {series.map((s) => (
              <Radar key={s.id} name={s.name} dataKey={s.id} stroke={s.color} fill={s.color} fillOpacity={0.12} strokeWidth={2} dot={{ r: 2.5, fill: s.color }} isAnimationActive={false} />
            ))}
          </RadarChart>
        </ResponsiveContainer>
        <div className="min-w-0 self-center">
          {players.length > 1 && (
            <div className="no-scrollbar mb-3 overflow-x-auto">
              <Segmented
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
              valueHeader="Career"
              rows={d.radar_axes.map((ax) => ({
                key: ax.key,
                label: ax.label,
                description: ax.description,
                value: dnaRawValue(focus, d.role, ax.key),
                percentile: focus.dna[ax.key],
                missing:
                  ax.key === "clutch_impact" && !b.clutch_available ? "Impact model not trained" : `Under ${fmtInt(isSplitAxis(ax.key) ? b.split_min_balls : b.qualify_balls)} balls`,
              }))}
              footer={
                unqualified.length > 0 ? (
                  <span className="text-amber">
                    {unqualified.map((p) => playerName(p)).join(", ")} {unqualified.length === 1 ? "has" : "have"} under {fmtInt(b.qualify_balls)} balls, so the DNA is only partly filled.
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

/** Strike rate off every split row in one bowling category ("Pace" or "Spin"). */
function srVsCategory(p: ComparePlayer, category: "pace" | "spin"): number | null {
  const rows = p.by_bowling_type.filter((r) => (r.bowling_category ?? "").toLowerCase() === category);
  const balls = rows.reduce((s, r) => s + (r.balls ?? 0), 0);
  const runs = rows.reduce((s, r) => s + (r.runs ?? 0), 0);
  return balls > 0 ? (runs / balls) * 100 : null;
}

function phaseEconomy(p: ComparePlayer, phase: string): number | null {
  const r = p.by_phase.find((x) => x.phase === phase && x.role === "bowling");
  if (!r) return null;
  if (isNum(r.economy)) return r.economy;
  const conceded = r.runs_conceded ?? r.runs;
  return isNum(conceded) && r.balls > 0 ? (conceded / r.balls) * 6 : null;
}

/**
 * The raw career number behind each DNA axis, so the breakdown's value column has
 * something concrete beside the percentile. Clutch shows the career total, not per match.
 */
function dnaRawValue(p: ComparePlayer, role: Role, key: string): string {
  const bat = p.batting_summary;
  const bowl = p.bowling_summary;
  if (role === "batting") {
    switch (key) {
      case "scoring_pace":
        return fmtNum(bat?.strike_rate, 1);
      case "consistency":
        return fmtNum(bat?.average, 1);
      case "boundary_power":
        return fmtPct(bat?.boundary_pct, 1);
      case "spin_mastery":
        return fmtNum(srVsCategory(p, "spin"), 1);
      case "pace_mastery":
        return fmtNum(srVsCategory(p, "pace"), 1);
      case "clutch_impact":
        return fmtWpa(p.impact?.batting?.clutch_wpa);
    }
  } else {
    switch (key) {
      case "economy":
        return fmtNum(bowl?.economy, 2);
      case "strike_threat":
        return fmtNum(bowl?.strike_rate, 1);
      case "dot_pressure":
        return fmtPct(bowl?.dot_pct, 1);
      case "death_control":
        return fmtNum(phaseEconomy(p, "Death"), 2);
      case "powerplay_impact":
        return fmtNum(phaseEconomy(p, "Powerplay"), 2);
      case "clutch_impact":
        return fmtWpa(p.impact?.bowling?.clutch_wpa);
    }
  }
  return "—";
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

function GroupedBars({ data, series, digits, height = 280 }: { data: Record<string, string | number | null>[]; series: Series; digits: number; height?: number }) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }} barCategoryGap="22%">
        <CartesianGrid vertical={false} stroke={C.grid} />
        <XAxis dataKey="cat" {...axisProps} interval="preserveStartEnd" tick={{ ...axisProps.tick, fontFamily: "Plus Jakarta Sans", fontSize: 11 }} />
        <YAxis {...axisProps} domain={[0, "auto"]} />
        <Tooltip
          {...tooltipProps}
          formatter={(v, n, item) => {
            const balls = (item.payload as Record<string, unknown>)[`${String(item.dataKey)}__balls`];
            return [`${fmtNum(Number(v), digits)}  (${fmtInt(Number(balls))} balls)`, String(n)];
          }}
        />
        {series.map((s) => (
          <Bar key={s.id} dataKey={s.id} name={s.name} fill={s.color} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}

function PhaseSection({ d, players, series }: { d: CompareResponse; players: ComparePlayer[]; series: Series }) {
  const bat = d.role === "batting";
  const data = groupedRows(
    PHASES,
    players,
    (p) => p.by_phase,
    (r, cat) => r.phase === cat,
    (r) => (bat ? r.strike_rate : r.economy),
    d.dna_basis.split_min_balls,
  );
  return (
    <Card>
      <SectionTitle
        title={bat ? "Strike rate by phase" : "Economy by phase"}
        subtitle={`Powerplay is overs 1–6, middle 7–15, death 16–20. ${bat ? "Higher is better." : "Lower is better."} Splits under ${d.dna_basis.split_min_balls} balls are left blank.`}
      />
      <div className="mb-2">
        <SeriesLegend series={series} />
      </div>
      <GroupedBars data={data} series={series} digits={bat ? 1 : 2} />
    </Card>
  );
}

function BowlingTypeSection({ d, players, series }: { d: CompareResponse; players: ComparePlayer[]; series: Series }) {
  const data = groupedRows(
    BOWLING_TYPES,
    players,
    (p) => p.by_bowling_type,
    (r, cat) => r.bowling_type === cat,
    (r) => r.strike_rate,
    d.dna_basis.split_min_balls,
    (c) => BOWLING_TYPE_SHORT[c] ?? c,
  );
  return (
    <Card>
      <SectionTitle title="Strike rate by bowling type" subtitle={`Against each of the six bowling styles. RA/LA means right-arm/left-arm. Splits under ${d.dna_basis.split_min_balls} balls are left blank.`} />
      <div className="mb-2">
        <SeriesLegend series={series} />
      </div>
      <GroupedBars data={data} series={series} digits={1} />
    </Card>
  );
}

type SeasonMetric = "runs" | "strike_rate" | "wickets" | "economy";

function SeasonSection({ role, players, series }: { role: Role; players: ComparePlayer[]; series: Series }) {
  const options: { value: SeasonMetric; label: string; digits: number }[] =
    role === "batting"
      ? [
          { value: "runs", label: "Runs", digits: 0 },
          { value: "strike_rate", label: "Strike rate", digits: 1 },
        ]
      : [
          { value: "wickets", label: "Wickets", digits: 0 },
          { value: "economy", label: "Economy", digits: 2 },
        ];
  const [picked, setPicked] = useState<SeasonMetric | null>(null);
  const metric = picked && options.some((o) => o.value === picked) ? picked : options[0].value;
  const opt = options.find((o) => o.value === metric) ?? options[0];

  const data = useMemo(() => {
    const seasons = [...new Set(players.flatMap((p) => p.by_season.map((s) => s.season)))].sort((a, b) => a - b);
    return seasons.map((season) => {
      const row: Record<string, number | null> = { season };
      for (const p of players) {
        const s = p.by_season.find((x) => x.season === season);
        const v = s ? s[metric] : null;
        row[p.player.player_id] = isNum(v) ? v : null;
      }
      return row;
    });
  }, [players, metric]);

  return (
    <Card>
      <SectionTitle
        title="Season trajectory"
        subtitle="Each career season by season. Gaps are seasons a player missed."
        right={<Segmented size="sm" value={metric} onChange={setPicked} options={options.map((o) => ({ value: o.value, label: o.label }))} />}
      />
      <div className="mb-2">
        <SeriesLegend series={series} />
      </div>
      {data.length === 0 ? (
        <EmptyState title="No season data" />
      ) : (
        <ResponsiveContainer width="100%" height={300}>
          <LineChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
            <CartesianGrid vertical={false} stroke={C.grid} />
            <XAxis dataKey="season" {...axisProps} />
            <YAxis {...axisProps} domain={metric === "runs" || metric === "wickets" ? [0, "auto"] : ["auto", "auto"]} />
            <Tooltip {...tooltipProps} formatter={(v, n) => [fmtNum(Number(v), opt.digits), String(n)]} />
            {series.map((s) => (
              <Line key={s.id} type="monotone" dataKey={s.id} name={s.name} stroke={s.color} strokeWidth={2.25} dot={{ r: 2.5, fill: s.color }} isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      )}
    </Card>
  );
}

