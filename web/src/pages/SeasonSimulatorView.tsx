import { usePrefs } from "../lib/prefs";
import { useEffect, useMemo, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { HeartCrack, Loader2, Play, RotateCcw, Trophy } from "lucide-react";
import { SearchCombobox, type SearchHit } from "../components/SearchCombobox";
import { C, Card, DataTable, EmptyState, ErrorBanner, Field, Pill, SectionTitle, Segmented, Select, Skeleton, axisProps, cx, tooltipProps, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, fmtProb, fmtSigned, isNum } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import type { SeasonDelta, SeasonOverride, SeasonStanding, SimulateSeasonRequest, SimulateSeasonResponse, SimulationEra } from "../types/api";

const ERA_OPTIONS: { value: SimulationEra; label: string }[] = [
  { value: "impact_sub", label: "Impact Sub Era" },
  { value: "pre_impact_sub", label: "Pre-Impact Sub" },
  { value: "all_time", label: "All-Time" },
];
const SEASON_OPTIONS = [300, 500, 1000];
const SEED = 42;

const MI = "Mumbai Indians";
const BUMRAH = "462411b3";

/** Short labels keep the bar chart readable on a phone. */
const SHORT: Record<string, string> = {
  "Chennai Super Kings": "CSK",
  "Delhi Capitals": "DC",
  "Gujarat Titans": "GT",
  "Kolkata Knight Riders": "KKR",
  "Lucknow Super Giants": "LSG",
  "Mumbai Indians": "MI",
  "Punjab Kings": "PBKS",
  "Rajasthan Royals": "RR",
  "Royal Challengers Bengaluru": "RCB",
  "Sunrisers Hyderabad": "SRH",
};
const short = (t: string) => SHORT[t] ?? t;

export default function SeasonSimulatorView() {
  const squads = useAsync((s) => api.moneyballSquads(s), "moneyball-squads");
  const { defaultEra } = usePrefs();
  const [selectedEra, setEra] = useState<SimulationEra | null>(null);
  const era = selectedEra ?? defaultEra;
  const [nSeasons, setNSeasons] = useState(500);
  const [team, setTeam] = useState("");
  const [remove, setRemove] = useState("");
  const [replacement, setReplacement] = useState<{ id: string; name: string } | null>(null);
  const [applied, setApplied] = useState<SeasonOverride | null>(null);
  const sim = useRunner<SimulateSeasonResponse>();

  const teams = useMemo(() => Object.keys(squads.data?.squads ?? {}).sort(), [squads.data]);
  const xi = squads.data?.squads[team]?.key_xi ?? [];
  const nameOf = useMemo(() => {
    const m = new Map<string, string>();
    for (const sq of Object.values(squads.data?.squads ?? {})) for (const p of sq.key_xi) m.set(p.player_id, p.full_name);
    return m;
  }, [squads.data]);

  const run = (override: SeasonOverride | null, e = era, n = nSeasons) => {
    setApplied(override);
    const body: SimulateSeasonRequest = { n_seasons: n, era: e, seed: SEED, overrides: override };
    sim.run((s) => api.simulateSeason(body, s));
  };

  // A baseline season runs on first open so the table is never empty.
  const booted = useRef(false);
  useEffect(() => {
    if (booted.current) return;
    booted.current = true;
    run(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const bumrahPreset = () => {
    setTeam(MI);
    setRemove(BUMRAH);
    setReplacement(null);
    run({ team: MI, remove_player_id: BUMRAH });
  };
  const runCustom = () => {
    if (!team || !remove) return;
    run({ team, remove_player_id: remove, replacement_player_id: replacement?.id ?? null });
  };
  const reset = () => {
    setTeam("");
    setRemove("");
    setReplacement(null);
    run(null);
  };

  const data = sim.data;
  const deltas = data?.baseline_comparison;
  const overrideTeam = data?.overrides_applied?.team;
  const focusDelta = deltas?.find((d) => d.team === overrideTeam);

  return (
    <div className="space-y-6">
      <Card>
        <SectionTitle
          icon={<Trophy size={16} />}
          title="74-match season bracket"
          subtitle="Plays the full IPL season many times over: 70 league games at real home grounds, then the four playoff games (Qualifier 1, Eliminator, Qualifier 2, Final). Each team uses its likely 2026 XI."
        />
        <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
          <Field label="Era">
            <Segmented size="sm" value={era} onChange={(v) => { setEra(v); run(applied, v); }} options={ERA_OPTIONS} />
          </Field>
          <Field label="Seasons simulated">
            <Segmented
              size="sm"
              value={nSeasons}
              onChange={(v) => { setNSeasons(v); run(applied, era, v); }}
              options={SEASON_OPTIONS.map((n) => ({ value: n, label: fmtInt(n) }))}
            />
          </Field>
          {data && (
            <span className="num pb-1.5 text-[12px] text-muted">
              {fmtInt(data.n_seasons)} seasons · {fmtInt(data.league_matches + data.playoff_matches)} matches each · {fmtNum(data.runtime_ms / 1000, 1)} s
            </span>
          )}
        </div>
      </Card>

      <Card>
        <SectionTitle
          icon={<HeartCrack size={16} />}
          title="What-if: injury or transfer"
          subtitle="Take a player out of one XI (and optionally name who comes in) to see how the whole table shifts. With no replacement, the best-fitting squad reserve steps in."
        />
        <button
          onClick={bumrahPreset}
          className="mb-4 inline-flex items-center gap-1.5 rounded-full border border-crimson/25 bg-crimson-soft/50 px-3 py-1.5 text-[12px] font-semibold text-crimson hover:bg-crimson-soft"
        >
          What if Bumrah gets injured for MI?
        </button>
        <div className="grid gap-3 sm:grid-cols-2 sm:items-end lg:grid-cols-[1fr_1fr_1fr_auto]">
          <Field label="Team">
            <Select value={team} onChange={(t) => { setTeam(t); setRemove(""); setReplacement(null); }} options={teams} placeholder={squads.data ? "Choose a team" : "Loading…"} />
          </Field>
          <Field label="Remove player">
            <Select value={remove} onChange={setRemove} options={xi.map((p) => ({ value: p.player_id, label: `${p.full_name} · ${p.role}` }))} placeholder={team ? "Choose from the XI" : "Pick a team first"} />
          </Field>
          <Field label="Replacement (optional)">
            <SearchCombobox
              placeholder="Best reserve if left empty"
              include={["players"]}
              selectedLabel={replacement?.name ?? null}
              onClear={() => setReplacement(null)}
              onSelect={(h: SearchHit) => h.kind === "player" && setReplacement({ id: h.player.player_id, name: h.player.full_name })}
            />
          </Field>
          <div className="flex gap-2">
            <button
              onClick={runCustom}
              disabled={!team || !remove || sim.loading}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-ink px-4 text-[13px] font-semibold text-white hover:bg-ink/90 disabled:opacity-40"
            >
              {sim.loading ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />} Simulate
            </button>
            {applied && (
              <button onClick={reset} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-hair bg-paper px-3 text-[13px] font-semibold text-ink-soft hover:text-ink">
                <RotateCcw size={14} /> Baseline
              </button>
            )}
          </div>
        </div>
      </Card>

      {sim.error != null && <ErrorBanner error={sim.error} />}

      {!data ? (
        <Card>
          <Skeleton className="h-[420px]" />
        </Card>
      ) : (
        <div className={cx("space-y-6", sim.loading && "opacity-60 transition-opacity")}>
          {data.overrides_applied && focusDelta && (
            <ImpactBanner
              team={data.overrides_applied.team}
              removed={nameOf.get(data.overrides_applied.remove_player_id) ?? data.overrides_applied.remove_player_id}
              replacement={nameOf.get(data.overrides_applied.replacement_player_id) ?? (replacement?.id === data.overrides_applied.replacement_player_id ? replacement.name : data.overrides_applied.replacement_player_id)}
              fromReserves={data.overrides_applied.replacement_from_reserves}
              delta={focusDelta}
              others={(deltas ?? []).filter((d) => d.team !== overrideTeam)}
            />
          )}
          <ProbabilityChart standings={data.standings} />
          <PointsTable standings={data.standings} deltas={deltas} />
        </div>
      )}
    </div>
  );
}

function ImpactBanner({ team, removed, replacement, fromReserves, delta, others }: { team: string; removed: string; replacement: string; fromReserves: boolean; delta: SeasonDelta; others: SeasonDelta[] }) {
  const winner = [...others].sort((a, b) => b.title_prob_delta - a.title_prob_delta)[0];
  const cell = (label: string, v: number, pts = true) => (
    <div>
      <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-1 text-[22px] font-bold leading-none", Math.abs(v) < 0.0005 ? "text-ink" : v < 0 ? "text-crimson" : "text-turf")}>
        {pts ? fmtSigned(v * 100, 1, " pts") : fmtSigned(v, 2)}
      </div>
    </div>
  );
  return (
    <Card className="border-crimson/25 bg-crimson-soft/25">
      <div className="text-[11px] font-semibold uppercase tracking-[0.14em] text-crimson">What-if impact</div>
      <div className="mt-1 text-[15px] font-bold text-ink">
        {team} without {removed}
        <span className="font-normal text-ink-soft">
          {" "}· {replacement} comes in{fromReserves ? " from the reserves" : ""}
        </span>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
        {cell("Title chance", delta.title_prob_delta)}
        {cell("Playoff chance", delta.playoff_prob_delta)}
        {cell("Top-2 chance", delta.top2_prob_delta)}
        {cell("Avg wins", delta.avg_wins_delta, false)}
      </div>
      {winner && winner.title_prob_delta > 0.0005 && (
        <div className="mt-3 text-[12px] text-ink-soft">
          Biggest beneficiary: <span className="font-semibold text-ink">{winner.team}</span> ({fmtSigned(winner.title_prob_delta * 100, 1, " pts")} title chance).
        </div>
      )}
      <div className="mt-1 text-[11px] text-muted">Changes are in percentage points against the same seeded baseline season.</div>
    </Card>
  );
}

function ProbabilityChart({ standings }: { standings: SeasonStanding[] }) {
  const rows = [...standings]
    .sort((a, b) => b.title_prob - a.title_prob)
    .map((s) => ({ team: short(s.team), full: s.team, Title: +(s.title_prob * 100).toFixed(1), Playoffs: +(s.playoff_prob * 100).toFixed(1) }));
  return (
    <Card>
      <SectionTitle title="Championship & playoff probability" subtitle="Share of simulated seasons in which each team made the top four, and won the title." />
      <ResponsiveContainer width="100%" height={Math.max(320, rows.length * 38)}>
        <BarChart data={rows} layout="vertical" margin={{ top: 4, right: 24, bottom: 4, left: 0 }} barGap={2}>
          <CartesianGrid stroke={C.grid} horizontal={false} />
          <XAxis type="number" domain={[0, 100]} tickFormatter={(v) => `${v}%`} {...axisProps} />
          <YAxis type="category" dataKey="team" width={52} {...axisProps} />
          <Tooltip {...tooltipProps} formatter={(v) => `${Number(v).toFixed(1)}%`} labelFormatter={(_, p) => (p?.[0]?.payload as { full?: string } | undefined)?.full ?? ""} />
          <Legend wrapperStyle={{ fontSize: 12 }} />
          <Bar dataKey="Playoffs" fill={C.baseline} radius={[0, 4, 4, 0]} barSize={12} isAnimationActive={false} />
          <Bar dataKey="Title" fill={C.turf} radius={[0, 4, 4, 0]} barSize={12} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </Card>
  );
}

function PointsTable({ standings, deltas }: { standings: SeasonStanding[]; deltas?: SeasonDelta[] }) {
  const { favoriteTeam } = usePrefs();
  const dmap = useMemo(() => new Map((deltas ?? []).map((d) => [d.team, d])), [deltas]);
  const deltaTag = (v: number | undefined) =>
    isNum(v) && Math.abs(v) >= 0.0005 ? <span className={cx("ml-1 text-[10px]", v < 0 ? "text-crimson" : "text-turf")}>{fmtSigned(v * 100, 1)}</span> : null;
  const columns: Column<SeasonStanding>[] = [
    {
      key: "team",
      label: "Team",
      sortValue: (r) => r.team,
      render: (r) => (
        <span className="inline-flex items-center gap-2 whitespace-nowrap font-semibold text-ink">
          <Pill tone={r.team === favoriteTeam ? "turf" : "slate"} className="num w-12 justify-center">{short(r.team)}</Pill>
          <span className="hidden sm:inline">{r.team}</span>
        </span>
      ),
    },
    { key: "w", label: "Avg Wins", align: "right", sortValue: (r) => r.avg_wins, render: (r) => fmtNum(r.avg_wins, 2) },
    { key: "pts", label: "Avg Pts", align: "right", sortValue: (r) => r.avg_points, render: (r) => <span className="font-semibold text-ink">{fmtNum(r.avg_points, 1)}</span> },
    { key: "nrr", label: "Avg NRR", align: "right", sortValue: (r) => r.avg_nrr, render: (r) => fmtSigned(r.avg_nrr, 3) },
    { key: "po", label: "Playoffs %", align: "right", sortValue: (r) => r.playoff_prob, render: (r) => <>{fmtProb(r.playoff_prob)}{deltaTag(dmap.get(r.team)?.playoff_prob_delta)}</> },
    { key: "t2", label: "Top-2 %", align: "right", sortValue: (r) => r.top2_prob, render: (r) => <>{fmtProb(r.top2_prob)}{deltaTag(dmap.get(r.team)?.top2_prob_delta)}</> },
    { key: "f", label: "Final %", align: "right", sortValue: (r) => r.final_prob, render: (r) => fmtProb(r.final_prob) },
    {
      key: "title",
      label: "Title %",
      align: "right",
      sortValue: (r) => r.title_prob,
      className: "bg-amber-soft/40",
      render: (r) => <><span className="font-bold text-amber">{fmtProb(r.title_prob)}</span>{deltaTag(dmap.get(r.team)?.title_prob_delta)}</>,
    },
  ];
  return (
    <Card>
      <SectionTitle title="Projected points table" subtitle="Averages across every simulated season. NRR is net run rate, the tie-breaker when teams finish level on points." />
      {standings.length === 0 ? (
        <EmptyState title="No standings returned" />
      ) : (
        <DataTable highlightRow={r => r.team === favoriteTeam} rows={standings} columns={columns} rowKey={(r) => r.team} initialSort="pts" initialDir="desc" dense />
      )}
    </Card>
  );
}

