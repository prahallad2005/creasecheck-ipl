import { href, replaceRoute, type Route } from "../lib/router";
import { useEffect, useMemo, useState } from "react";
import { Area, CartesianGrid, ComposedChart, Legend, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Activity, Calendar, Gauge, MapPin, ShieldCheck, Sparkles, Trophy, UserRound, X } from "lucide-react";
import { useMeta } from "../components/Filters";
import { SearchCombobox, type SearchHit } from "../components/SearchCombobox";
import { AsyncBlock, C, Card, EmptyState, ErrorBanner, Field, PageHeader, Pill, SectionTitle, Segmented, Select, Skeleton, SkeletonRows, Stat, axisProps, cx, inputCls, tooltipProps } from "../components/ui";
import { api } from "../lib/api";
import { fmtDate, fmtNum, fmtSigned, isNum, shortVenue } from "../lib/format";
import { useAsync, useDebounced } from "../lib/hooks";
import type { CalibrationBin, MatchupMetrics, MatchupScoreBlock, ModelMetrics, PlayerAwareWinProbRequest, PlayerAwareWinProbResponse, RecentMatch, WinCurve, WinProbMetrics, WinProbRequest, WinProbResponse } from "../types/api";

/** Every win probability the API returns is 0..1. */
const toPct = (v: number | null | undefined) => (isNum(v) ? v * 100 : null);

export default function WinProbPage({ route }: { route: Route }) {
  return (
    <div className="space-y-8">
      <PageHeader
        eyebrow="Win Probability"
        title="Who's winning, ball by ball"
        subtitle="Replay any IPL match through the win-probability model, or set up a match state yourself. The model's out-of-sample scores are at the bottom, so you can judge how far to trust it."
      />
      <MatchReplay selected={route.query.get("match_id")} />
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
        <Simulator />
        <ModelEvaluation />
      </div>
    </div>
  );
}

// ---------- Live match replay ----------

function MatchReplay({ selected }: { selected: string | null }) {
  const matches = useAsync((s) => api.recentMatches({ limit: 40 }, s), "recent");
  const setSelected = (match_id: string) => replaceRoute("win-prob", [], { match_id });
  const first = matches.data?.matches[0]?.match_id ?? null;
  const matchId = selected ?? first;
  const curve = useAsync((s) => api.winCurve(matchId!, s), `curve-${matchId}`, !!matchId);

  return (
    <Card pad={false} className="overflow-hidden">
      <div className="grid lg:grid-cols-[340px_1fr]">
        <div className="border-b border-hair lg:border-b-0 lg:border-r">
          <div className="border-b border-hair bg-chalk px-4 py-3">
            <div className="flex items-center gap-2 text-[15px] font-bold">
              <Activity size={16} className="text-turf" /> Live match replay
            </div>
            <div className="text-xs text-muted">Thrillers, finals and recent seasons first.</div>
          </div>
          <div className="max-h-56 overflow-auto p-2 lg:max-h-[520px]">
            <AsyncBlock state={matches} skeleton={<SkeletonRows rows={8} className="p-2" />} isEmpty={(d) => d.matches.length === 0} empty={<EmptyState title="No matches available" />}>
              {(d) => (
                <ul className="space-y-1">
                  {d.matches.map((m) => (
                    <li key={m.match_id}>
                      <MatchItem m={m} active={m.match_id === matchId} onClick={() => setSelected(m.match_id)} />
                    </li>
                  ))}
                </ul>
              )}
            </AsyncBlock>
          </div>
        </div>
        <div className="min-w-0 p-5">
          {matchId && <div className="mb-2 flex justify-end"><a className="cc-action" href={href("matches", [matchId])}>Full Scorecard</a></div>}
          {!matchId && !matches.loading && !matches.error && <EmptyState title="Pick a match to replay" />}
          {matches.error != null && !matchId && <ErrorBanner error={matches.error} onRetry={matches.reload} />}
          {matchId && curve.error != null && <ErrorBanner error={curve.error} onRetry={curve.reload} />}
          {matchId && !curve.error && !curve.data && (
            <div>
              <Skeleton className="h-7 w-2/3" />
              <Skeleton className="mt-2 h-4 w-1/3" />
              <Skeleton className="mt-6 h-[340px] w-full" />
            </div>
          )}
          {curve.data && curve.data.match_id === matchId && (
            <div className={cx("transition-opacity", curve.loading && "opacity-60")}>
              <WormChart c={curve.data} />
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

function MatchItem({ m, active, onClick }: { m: RecentMatch; active: boolean; onClick: () => void }) {
  const score = (r?: number | null, w?: number | null) => (isNum(r) ? `${r}/${isNum(w) ? w : "?"}` : "—");
  const tag = m.tag ?? (m.is_final ? "Final" : m.is_thriller ? "Thriller" : null);
  return (
    <button onClick={onClick} className={cx("w-full rounded-xl border px-3 py-2.5 text-left transition", active ? "border-ink bg-ink text-white" : "border-transparent hover:border-hair hover:bg-chalk")}>
      <div className="flex items-center justify-between gap-2 text-[11px]">
        <span className={active ? "text-slate-300" : "text-muted"}>
          {m.season} · {fmtDate(m.date)}
        </span>
        {tag && <span className={cx("rounded px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide", active ? "bg-white/15 text-teal-200" : "bg-amber-soft text-amber")}>{tag}</span>}
      </div>
      <div className="mt-1 grid grid-cols-[1fr_auto] gap-x-2 text-[13px]">
        <span className={cx("truncate font-semibold", m.winner === (m.innings1_team ?? m.team1) && "underline decoration-2 underline-offset-2")}>{m.innings1_team ?? m.team1}</span>
        <span className="num">{score(m.innings1_runs, m.innings1_wickets)}</span>
        <span className={cx("truncate font-semibold", m.winner === (m.innings2_team ?? m.team2) && "underline decoration-2 underline-offset-2")}>{m.innings2_team ?? m.team2}</span>
        <span className="num">{score(m.innings2_runs, m.innings2_wickets)}</span>
      </div>
      <div className={cx("mt-1 truncate text-[11px]", active ? "text-slate-400" : "text-muted")}>{shortVenue(m.venue_canonical)}</div>
    </button>
  );
}

function WormChart({ c }: { c: WinCurve }) {
  const data = useMemo(
    () =>
      [...c.points]
        .sort((a, b) => a.innings - b.innings || a.over - b.over)
        .map((p) => ({ ...p, x: (p.innings - 1) * 20 + p.over, prob: toPct(p.team1_win_prob) })),
    [c.points],
  );
  const events = data.filter((p) => p.key_events?.length);
  const resultLine = c.winner ? `${c.winner} won${c.result_margin ? ` by ${c.result_margin} ${c.result_type ?? ""}` : ""}` : c.result_type ?? null;

  if (data.length === 0) return <EmptyState title="No ball-by-ball curve for this match" hint="Super-over-only or abandoned matches have no worm." />;

  return (
    <div>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="editorial-heading text-[clamp(1.7rem,3vw,2.3rem)]">
            <span style={{ color: C.turf }}>{c.team1}</span> <span className="text-muted">vs</span> <span style={{ color: C.amber }}>{c.team2}</span>
          </h3>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
            {c.date && (
              <span className="inline-flex items-center gap-1">
                <Calendar size={12} /> {fmtDate(c.date)}
              </span>
            )}
            {c.venue_canonical && (
              <span className="inline-flex items-center gap-1">
                <MapPin size={12} /> {c.venue_canonical}
              </span>
            )}
            {resultLine && (
              <span className="inline-flex items-center gap-1 font-semibold text-ink">
                <Trophy size={12} /> {resultLine}
              </span>
            )}
          </div>
          {(c.innings1_score || c.innings2_score) && (
            <div className="num mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[12px] text-ink-soft">
              {c.innings1_score && (
                <span>
                  {c.innings1_team} <span className="font-semibold text-ink">{c.innings1_score}</span>
                </span>
              )}
              {c.innings2_score && (
                <span>
                  {c.innings2_team} <span className="font-semibold text-ink">{c.innings2_score}</span>
                </span>
              )}
              {isNum(c.target) && <span>Target {c.target}</span>}
              {isNum(c.venue_par_score) && <span>Ground par {fmtNum(c.venue_par_score, 0)}</span>}
            </div>
          )}
        </div>
        <Pill>{c.team1} win probability</Pill>
      </div>

      <div className="mt-4">
        <ResponsiveContainer width="100%" height={340}>
          <ComposedChart data={data} margin={{ top: 16, right: 12, bottom: 8, left: -8 }}>
            <defs>
              <linearGradient id="wormFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={C.turf} stopOpacity={0.35} />
                <stop offset="50%" stopColor={C.turf} stopOpacity={0.04} />
                <stop offset="50%" stopColor={C.amber} stopOpacity={0.04} />
                <stop offset="100%" stopColor={C.amber} stopOpacity={0.35} />
              </linearGradient>
            </defs>
            <CartesianGrid vertical={false} stroke={C.grid} />
            <XAxis
              dataKey="x"
              type="number"
              domain={[0, 40]}
              ticks={[0, 5, 10, 15, 20, 25, 30, 35, 40]}
              tickFormatter={(v: number) => (v === 20 ? "Inns 2" : String(v > 20 ? v - 20 : v))}
              {...axisProps}
            />
            <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tickFormatter={(v: number) => `${v}%`} {...axisProps} />
            <Tooltip
              {...tooltipProps}
              labelFormatter={(_, pl) => {
                const p = pl?.[0]?.payload;
                return p ? `Innings ${p.innings} · after over ${p.over} · ${p.team} ${p.runs}/${p.wickets}` : "";
              }}
              formatter={(v, _n, item) => {
                const ev = (item?.payload?.key_events ?? []) as string[];
                return [`${fmtNum(Number(v))}%${ev.length ? ` · ${ev.join("; ")}` : ""}`, `${c.team1} win prob`];
              }}
            />
            <ReferenceLine y={50} stroke={C.muted} strokeDasharray="4 4" />
            <ReferenceLine x={20} stroke={C.ink} strokeOpacity={0.35} label={{ value: "Innings break", position: "insideTopRight", fontSize: 10, fill: C.inkSoft }} />
            <Area type="monotone" dataKey="prob" baseValue={50} stroke="none" fill="url(#wormFill)" isAnimationActive={false} />
            <Line type="monotone" dataKey="prob" stroke={C.ink} strokeWidth={2.2} dot={false} isAnimationActive={false} />
            {events.map((e) => (
              <ReferenceDot
                key={`${e.innings}-${e.over}`}
                x={e.x}
                y={e.prob ?? 50}
                r={5}
                fill={e.key_events.some((k) => /wicket|out|\bW\b/i.test(k)) ? C.crimson : C.turf}
                stroke="#fff"
                strokeWidth={2}
              />
            ))}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted">
        <span>
          Above 50%: <span className="font-semibold" style={{ color: C.turf }}>{c.team1}</span> ahead · below: <span className="font-semibold" style={{ color: C.amber }}>{c.team2}</span> ahead
        </span>
        <span className="inline-flex items-center gap-3">
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-crimson" /> wicket
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-turf" /> momentum swing
          </span>
        </span>
      </div>

      {events.length > 0 && (
        <div className="mt-4 border-t border-hair pt-4">
          <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Key moments</div>
          <ol className="grid gap-x-6 gap-y-1.5 sm:grid-cols-2">
            {events.slice(0, 14).map((e) => (
              <li key={`${e.innings}-${e.over}`} className="flex gap-2 text-[12px]">
                <span className="num w-16 shrink-0 text-muted">
                  I{e.innings} · {e.over}
                </span>
                <span className="num w-12 shrink-0 font-semibold">{fmtNum(e.prob, 0)}%</span>
                <span className="text-ink-soft">{e.key_events.join(" · ")}</span>
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}

// ---------- Match-state simulator ----------

function Simulator() {
  const meta = useMeta();
  const [innings, setInnings] = useState<1 | 2>(2);
  const [balls, setBalls] = useState(84); // 14.0 overs
  const [runs, setRuns] = useState(118);
  const [wickets, setWickets] = useState(4);
  const [venue, setVenue] = useState("");
  const [target, setTarget] = useState(186);

  useEffect(() => {
    if (!venue && meta?.grounds?.length) {
      setVenue(meta.grounds.find((g) => /Wankhede/i.test(g)) ?? meta.grounds[0]);
    }
  }, [meta, venue]);

  const [mode, setMode] = useState<SimMode>("context");
  const [striker, setStriker] = useState<PickedPlayer | null>(null);
  const [nonStriker, setNonStriker] = useState<PickedPlayer | null>(null);
  const [bowlers, setBowlers] = useState<PickedPlayer[]>([]);

  const applyPreset = () => {
    setMode("player");
    setInnings(2);
    setBalls(96); // 16.0 overs
    setRuns(152);
    setWickets(5);
    setTarget(205);
    const chinnaswamy = meta?.grounds?.find((g) => /Chinnaswamy/i.test(g));
    if (chinnaswamy) setVenue(chinnaswamy);
    setStriker(PRESET.striker);
    setNonStriker(PRESET.nonStriker);
    setBowlers(PRESET.bowlers);
  };

  const over = Math.floor(balls / 6) + (balls % 6) / 10;
  const body: WinProbRequest = { innings, over: Number(over.toFixed(1)), runs, wickets, venue_canonical: venue, target: innings === 2 ? target : null };
  const paBody: PlayerAwareWinProbRequest = { ...body, striker_id: striker?.id ?? null, non_striker_id: nonStriker?.id ?? null, remaining_bowler_ids: bowlers.length ? bowlers.map((b) => b.id) : null };
  const deb = useDebounced(body, 250);
  const debPa = useDebounced(paBody, 250);
  const ctxRes = useAsync((s) => api.winProb(deb, s), JSON.stringify(deb), mode === "context" && !!deb.venue_canonical);
  const paRes = useAsync((s) => api.winProbPlayerAware(debPa, s), JSON.stringify(debPa), mode === "player" && !!debPa.venue_canonical);
  const res = mode === "player" ? paRes : ctxRes;
  const r: WinProbResponse | null | undefined = mode === "player" ? paRes.data : ctxRes.data;
  const pa = mode === "player" ? paRes.data : null;
  // Prefer the API's own chase arithmetic once it answers for the current inputs.
  const ballsLeft = innings === 2 && isNum(r?.balls_remaining) ? r.balls_remaining : 120 - balls;
  const need = innings === 2 && isNum(r?.runs_required) ? r.runs_required : target - runs;

  return (
    <Card>
      <SectionTitle
        icon={<Gauge size={16} />}
        title="Match-state simulator"
        subtitle="Set the scoreboard and the model returns live win probability for the batting side. Player-Aware Mode also weighs who is batting and who is left to bowl."
        right={
          <Segmented
            size="sm"
            value={mode}
            onChange={setMode}
            options={[
              { value: "context", label: "Context only" },
              { value: "player", label: <span className="inline-flex items-center gap-1 whitespace-nowrap"><Sparkles size={12} /> Player-Aware Mode</span> },
            ]}
          />
        }
      />
      {mode === "player" && (
        <PlayerPickers striker={striker} nonStriker={nonStriker} bowlers={bowlers} setStriker={setStriker} setNonStriker={setNonStriker} setBowlers={setBowlers} onPreset={applyPreset} />
      )}
      <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,220px)]">
        <div className="space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Innings">
              <Segmented
                value={innings}
                onChange={setInnings}
                options={[
                  { value: 1, label: "1st (setting)" },
                  { value: 2, label: "2nd (chasing)" },
                ]}
              />
            </Field>
            <Field label="Venue" className="min-w-[200px] flex-1">
              <Select value={venue} onChange={setVenue} options={meta?.grounds ?? []} placeholder={meta ? undefined : "Loading grounds…"} />
            </Field>
          </div>
          <Slider label="Overs bowled" display={`${Math.floor(balls / 6)}.${balls % 6}`} min={0} max={119} value={balls} onChange={setBalls} />
          <Slider label="Runs" display={String(runs)} min={0} max={300} value={runs} onChange={setRuns} />
          <Slider label="Wickets down" display={String(wickets)} min={0} max={9} value={wickets} onChange={setWickets} />
          {innings === 2 && (
            <div className="grid grid-cols-[1fr_auto] items-end gap-3">
              <Slider label="Target" display={String(target)} min={60} max={300} value={target} onChange={setTarget} />
              <input className={inputCls + " num w-20"} inputMode="numeric" value={target} onChange={(e) => setTarget(Math.min(400, Number(e.target.value.replace(/\D/g, "")) || 0))} aria-label="Target" />
            </div>
          )}
          <div className="rounded-lg bg-chalk px-3 py-2 text-[12px] text-ink-soft">
            {innings === 2 ? (
              need <= 0 ? (
                <span className="font-semibold text-turf">Target reached.</span>
              ) : (
                <>
                  Need <span className="num font-semibold text-ink">{need}</span> off <span className="num font-semibold text-ink">{ballsLeft}</span> balls with <span className="num font-semibold text-ink">{10 - wickets}</span> wickets in hand.
                </>
              )
            ) : (
              <>
                <span className="num font-semibold text-ink">
                  {runs}/{wickets}
                </span>{" "}
                after {Math.floor(balls / 6)}.{balls % 6} overs, {ballsLeft} balls to go.
              </>
            )}
          </div>
        </div>

        <div className="flex flex-col items-center">
          {res.error != null ? (
            <ErrorBanner error={res.error} onRetry={res.reload} compact />
          ) : !r ? (
            <Skeleton className="h-[150px] w-[220px] rounded-t-full" />
          ) : (
            <div className={cx("transition-opacity", res.loading && "opacity-60")}>
              <WinGauge pct={toPct(r.batting_win_prob) ?? 50} />
            </div>
          )}
          {pa && <PlayerAwareCompare pa={pa} />}
          <div className="mt-4 grid w-full grid-cols-2 gap-4">
            <Stat label="Venue par" value={fmtNum(r?.venue_par_score, 0)} />
            <Stat label="Current RR" value={fmtNum(r?.current_run_rate, 2)} />
            {innings === 1 ? <Stat label="Projected" value={fmtNum(r?.expected_final_score, 0)} accent="turf" /> : <Stat label="Required RR" value={fmtNum(r?.required_run_rate, 2)} accent={isNum(r?.required_run_rate) && isNum(r?.current_run_rate) && r.required_run_rate > r.current_run_rate ? "crimson" : "turf"} />}
            <Stat label="Bowling side" value={r ? `${fmtNum(toPct(r.bowling_win_prob), 0)}%` : "—"} />
          </div>
        </div>
      </div>
      {pa && <SkillBreakdown pa={pa} />}
    </Card>
  );
}

// ---------- Player-aware mode ----------

type SimMode = "context" | "player";
interface PickedPlayer {
  id: string;
  name: string;
}

const MAX_BOWLERS = 6;
const PRESET = {
  label: "AB de Villiers & Andre Russell vs Jasprit Bumrah",
  striker: { id: "c4487b84", name: "AB de Villiers" },
  nonStriker: { id: "bbd41817", name: "Andre Russell" },
  bowlers: [{ id: "462411b3", name: "Jasprit Bumrah" }],
};

const pickPlayer = (h: SearchHit): PickedPlayer | null => (h.kind === "player" ? { id: h.player.player_id, name: h.player.full_name } : null);

function PlayerPickers({
  striker,
  nonStriker,
  bowlers,
  setStriker,
  setNonStriker,
  setBowlers,
  onPreset,
}: {
  striker: PickedPlayer | null;
  nonStriker: PickedPlayer | null;
  bowlers: PickedPlayer[];
  setStriker: (p: PickedPlayer | null) => void;
  setNonStriker: (p: PickedPlayer | null) => void;
  setBowlers: (p: PickedPlayer[]) => void;
  onPreset: () => void;
}) {
  return (
    <div className="mb-5 rounded-xl border border-hair bg-chalk/60 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">Who is out there</span>
        <button onClick={onPreset} className="inline-flex items-center gap-1.5 rounded-lg border border-hair bg-white px-2.5 py-1 text-[12px] font-semibold text-ink hover:border-ink">
          <Sparkles size={12} className="text-amber" /> {PRESET.label}
        </button>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Striker">
          <SearchCombobox placeholder="Search a batter…" include={["players"]} selectedLabel={striker?.name ?? null} onClear={() => setStriker(null)} onSelect={(h) => setStriker(pickPlayer(h))} />
        </Field>
        <Field label="Non-striker">
          <SearchCombobox placeholder="Search a batter…" include={["players"]} selectedLabel={nonStriker?.name ?? null} onClear={() => setNonStriker(null)} onSelect={(h) => setNonStriker(pickPlayer(h))} />
        </Field>
      </div>
      <Field label={`Remaining bowlers (up to ${MAX_BOWLERS})`} className="mt-3">
        <div className="space-y-2">
          {bowlers.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {bowlers.map((b) => (
                <span key={b.id} className="inline-flex items-center gap-1 rounded-full border border-hair bg-white py-0.5 pl-2.5 pr-1 text-[12px] font-semibold text-ink">
                  {b.name}
                  <button onClick={() => setBowlers(bowlers.filter((x) => x.id !== b.id))} aria-label={`Remove ${b.name}`} className="rounded-full p-0.5 text-muted hover:bg-chalk hover:text-crimson">
                    <X size={12} />
                  </button>
                </span>
              ))}
            </div>
          )}
          {bowlers.length < MAX_BOWLERS && (
            <SearchCombobox
              key={bowlers.length}
              placeholder="Add a bowler with overs left…"
              include={["players"]}
              onSelect={(h) => {
                const p = pickPlayer(h);
                if (p && !bowlers.some((b) => b.id === p.id)) setBowlers([...bowlers, p]);
              }}
            />
          )}
        </div>
      </Field>
      <p className="mt-2 text-[11px] text-muted">Leave any picker empty and the model treats that slot as a league-average player.</p>
    </div>
  );
}

function PlayerAwareCompare({ pa }: { pa: PlayerAwareWinProbResponse }) {
  const delta = toPct(pa.player_skill_delta);
  return (
    <div className="mt-3 w-full rounded-xl border border-hair p-3">
      <div className="grid grid-cols-2 gap-3 text-center">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">Context-only</div>
          <div className="num text-[22px] font-semibold text-ink-soft">{fmtNum(toPct(pa.context_win_prob), 1)}%</div>
        </div>
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">Player-aware</div>
          <div className="num text-[22px] font-semibold text-ink">{fmtNum(toPct(pa.player_aware_win_prob), 1)}%</div>
        </div>
      </div>
      <div className="mt-2 flex justify-center">
        <Pill tone={!isNum(delta) || Math.abs(delta) < 0.05 ? "slate" : delta > 0 ? "turf" : "crimson"}>{fmtSigned(delta, 1, "%")} from who is playing</Pill>
      </div>
    </div>
  );
}

/** Skills are runs per ball above par for that phase and wicket state, shown per 100 balls so they read like strike-rate points. */
const per100 = (v: number | null | undefined) => (isNum(v) ? v * 100 : null);

function SkillBreakdown({ pa }: { pa: PlayerAwareWinProbResponse }) {
  const sb = pa.skill_breakdown;
  const tone = (v: number | null | undefined) => (!isNum(v) || Math.abs(v) < 0.5 ? undefined : v > 0 ? ("turf" as const) : ("crimson" as const));
  const people = [
    sb.striker && { ...sb.striker, label: "Striker", skill: per100(sb.striker.bat_skill) },
    sb.non_striker && { ...sb.non_striker, label: "Non-striker", skill: per100(sb.non_striker.bat_skill) },
    ...sb.remaining_bowlers.map((b) => ({ ...b, label: "Bowler", skill: per100(b.bowl_skill) })),
  ].filter((x): x is NonNullable<typeof x> => !!x);
  return (
    <div className="mt-5 border-t border-hair pt-4">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-sm font-bold">Skill scores</span>
        <span className="text-[11px] text-muted">Runs per 100 balls above par (bowlers: runs and wickets saved)</span>
      </div>
      <div className="grid grid-cols-3 gap-4">
        <Stat label="Crease batting" value={fmtSigned(per100(sb.crease_batting_skill), 1)} sub="60% striker, 40% non-striker" accent={tone(per100(sb.crease_batting_skill))} />
        <Stat label="Batting depth" value={fmtSigned(per100(sb.remaining_batting_depth), 1)} sub="batters still to come" accent={tone(per100(sb.remaining_batting_depth))} />
        <Stat label="Bowling left" value={fmtSigned(per100(sb.remaining_bowling_strength), 1)} sub="average of the attack" accent={tone(per100(sb.remaining_bowling_strength))} />
      </div>
      {people.length > 0 && (
        <ul className="mt-4 grid gap-2 sm:grid-cols-2">
          {people.map((p) => (
            <li key={`${p.label}-${p.player_id}`} className="flex items-center gap-2 rounded-lg bg-chalk px-3 py-2 text-[12px]">
              <UserRound size={14} className="shrink-0 text-muted" />
              <span className="min-w-0 flex-1 truncate">
                <span className="font-semibold text-ink">{p.full_name}</span> <span className="text-muted">· {p.label}</span>
              </span>
              <span className={cx("num font-semibold", isNum(p.skill) && p.skill > 0 ? "text-turf" : isNum(p.skill) && p.skill < 0 ? "text-crimson" : "text-ink-soft")}>{fmtSigned(p.skill, 1)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Slider({ label, display, min, max, value, onChange }: { label: string; display: string; min: number; max: number; value: number; onChange: (v: number) => void }) {
  return (
    <label className="block">
      <div className="mb-1 flex items-baseline justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</span>
        <span className="num text-[15px] font-semibold text-ink">{display}</span>
      </div>
      <input type="range" min={min} max={max} value={value} onChange={(e) => onChange(Number(e.target.value))} className="w-full" />
    </label>
  );
}

function WinGauge({ pct }: { pct: number }) {
  const p = Math.max(0, Math.min(100, pct));
  const angle = Math.PI * (1 - p / 100);
  const R = 90;
  const cx0 = 110;
  const cy0 = 105;
  const nx = cx0 + R * Math.cos(angle);
  const ny = cy0 - R * Math.sin(angle);
  const color = p >= 60 ? C.turf : p <= 40 ? C.crimson : C.amber;
  return (
    <svg width="220" height="140" viewBox="0 0 220 140" role="img" aria-label={`Batting side win probability ${p.toFixed(0)} percent`}>
      <path d={`M ${cx0 - R} ${cy0} A ${R} ${R} 0 0 1 ${cx0 + R} ${cy0}`} fill="none" stroke="#E9E6DD" strokeWidth="16" strokeLinecap="round" />
      <path d={`M ${cx0 - R} ${cy0} A ${R} ${R} 0 0 1 ${nx} ${ny}`} fill="none" stroke={color} strokeWidth="16" strokeLinecap="round" />
      <line x1={cx0} y1={cy0 - R + 10} x2={cx0} y2={cy0 - R - 2} stroke="#94A3B8" strokeWidth="1.5" />
      <text x={cx0} y={cy0 - 18} textAnchor="middle" fontFamily="JetBrains Mono" fontWeight="600" fontSize="34" fill={C.ink}>
        {p.toFixed(0)}%
      </text>
      <text x={cx0} y={cy0 + 4} textAnchor="middle" fontFamily="Plus Jakarta Sans" fontSize="11" fill="#64748B">
        batting side wins
      </text>
      <text x={cx0 - R} y={cy0 + 22} textAnchor="middle" fontSize="10" fill="#94A3B8" fontFamily="JetBrains Mono">
        0
      </text>
      <text x={cx0 + R} y={cy0 + 22} textAnchor="middle" fontSize="10" fill="#94A3B8" fontFamily="JetBrains Mono">
        100
      </text>
    </svg>
  );
}

// ---------- Model evaluation ----------

interface CalPoint {
  predicted: number;
  observed: number;
  count: number;
}

/** `mean_predicted` and `actual_win_rate` are 0..1 and null for an empty bin. */
function calPoints(bins: CalibrationBin[] | undefined): CalPoint[] {
  return (bins ?? []).flatMap((b) =>
    isNum(b.mean_predicted) && isNum(b.actual_win_rate) && b.count > 0 ? [{ predicted: b.mean_predicted * 100, observed: b.actual_win_rate * 100, count: b.count }] : [],
  );
}

function calibrationSeries(wp: WinProbMetrics): [string, CalPoint[]][] {
  const perInnings: [string, CalPoint[]][] = [
    ["Innings 1", calPoints(wp.innings1_calibration_bins)],
    ["Innings 2", calPoints(wp.innings2_calibration_bins)],
  ];
  const split = perInnings.filter(([, v]) => v.length > 0);
  if (split.length > 0) return split;
  const all = calPoints(wp.calibration_bins);
  return all.length > 0 ? [["All balls", all]] : [];
}

function fmtSeasons(s: number[] | undefined): string {
  if (!s || s.length === 0) return "—";
  const lo = Math.min(...s);
  const hi = Math.max(...s);
  return lo === hi ? String(lo) : `${lo}–${hi}`;
}

function ModelEvaluation() {
  const metrics = useAsync((s) => api.modelMetrics(s), "metrics");
  return (
    <Card>
      <SectionTitle icon={<ShieldCheck size={16} />} title="Model evaluation" subtitle="Scores from a copy trained on 2008–2023 and tested on 2024 onward, seasons it never saw. The model running here has since been refitted on every season." />
      <AsyncBlock
        state={metrics}
        skeleton={
          <div>
            <div className="grid grid-cols-2 gap-3">
              {Array.from({ length: 4 }, (_, i) => (
                <Skeleton key={i} className="h-16" />
              ))}
            </div>
            <Skeleton className="mt-4 h-56 w-full" />
          </div>
        }
        isEmpty={(m) => !m.win_probability && !m.matchup}
        empty={<EmptyState title="No metrics yet" hint="Run `uv run python -m models.train_all` to train and score the models." />}
      >
        {(m) => <MetricsBody m={m} />}
      </AsyncBlock>
    </Card>
  );
}

const SERIES_COLORS = [C.turf, C.amber, C.inkSoft, C.crimson];

function MetricsBody({ m }: { m: ModelMetrics }) {
  const wp = m.win_probability;
  const series = wp ? calibrationSeries(wp) : [];

  return (
    <div>
      {wp && (
        <>
          <div className="mb-3 flex flex-wrap gap-2 text-[11px]">
            <Pill>Train {fmtSeasons(wp.train_seasons)}</Pill>
            <Pill tone="turf">Test {fmtSeasons(wp.test_seasons)}</Pill>
            {isNum(wp.era_par_score_now) && <Pill tone="amber">Par score now {fmtNum(wp.era_par_score_now, 0)}</Pill>}
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <MetricTile label="1st inns AUC" value={wp.innings1_auc} hint="higher is better" digits={3} />
            <MetricTile label="1st inns Brier" value={wp.innings1_brier} hint="lower is better" digits={3} />
            <MetricTile label="2nd inns AUC" value={wp.innings2_auc} hint="higher is better" digits={3} />
            <MetricTile label="2nd inns Brier" value={wp.innings2_brier} hint="lower is better" digits={3} />
          </div>
          <p className="mt-3 text-[12px] leading-relaxed text-muted">
            ROC-AUC is how often the model ranks the eventual winner above the loser (0.5 is a coin flip, 1.0 is perfect). Brier score is the mean squared error of the probabilities
            {isNum(wp.baseline_brier_coin_flip) ? ` (a coin flip scores ${wp.baseline_brier_coin_flip.toFixed(3)}; lower is better).` : " (0.25 is a coin flip; lower is better)."}
          </p>

          <div className="mt-5">
            <div className="mb-1 flex items-center justify-between">
              <span className="text-sm font-bold">Calibration curve</span>
              <span className="text-[11px] text-muted">On the diagonal = honest probabilities</span>
            </div>
            {series.length === 0 ? (
              <EmptyState title="No calibration bins reported" />
            ) : (
              <ResponsiveContainer width="100%" height={260}>
                <LineChart margin={{ top: 8, right: 12, bottom: 16, left: -8 }}>
                  <CartesianGrid stroke={C.grid} />
                  <XAxis type="number" dataKey="predicted" domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tickFormatter={(v: number) => `${v}%`} {...axisProps} label={{ value: "Predicted win %", position: "insideBottom", offset: -8, fontSize: 11, fill: "#64748B" }} />
                  <YAxis type="number" dataKey="observed" domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tickFormatter={(v: number) => `${v}%`} {...axisProps} />
                  <Tooltip {...tooltipProps} formatter={(v, n) => [`${fmtNum(Number(v))}%`, String(n)]} labelFormatter={(l) => `Predicted ${fmtNum(Number(l))}%`} />
                  <Legend verticalAlign="top" height={24} iconType="plainline" formatter={(v) => <span className="text-xs text-ink-soft">{v}</span>} />
                  <Line data={[{ predicted: 0, observed: 0 }, { predicted: 100, observed: 100 }]} dataKey="observed" name="Perfect" stroke={C.muted} strokeDasharray="4 4" dot={false} isAnimationActive={false} legendType="none" />
                  {series.map(([name, pts], i) => (
                    <Line key={name} data={[...pts].sort((a, b) => a.predicted - b.predicted)} dataKey="observed" name={name} stroke={SERIES_COLORS[i % SERIES_COLORS.length]} strokeWidth={2} dot={{ r: 3.5, fill: SERIES_COLORS[i % SERIES_COLORS.length] }} isAnimationActive={false} />
                  ))}
                </LineChart>
              </ResponsiveContainer>
            )}
          </div>
        </>
      )}

      {m.matchup && <MatchupMetricsTable mu={m.matchup} first={!wp} />}
    </div>
  );
}

const MU_LAYERS: { key: "league_baseline" | "context_only" | "empirical_bayes" | "model"; label: string }[] = [
  { key: "league_baseline", label: "League average" },
  { key: "context_only", label: "Context only" },
  { key: "empirical_bayes", label: "Empirical-Bayes" },
  { key: "model", label: "Full model" },
];
const MU_COLS: { key: keyof MatchupScoreBlock; label: string }[] = [
  { key: "runs_rmse", label: "Runs RMSE" },
  { key: "dismissal_logloss", label: "Dismissal log-loss" },
  { key: "boundary_logloss", label: "Boundary log-loss" },
  { key: "dot_logloss", label: "Dot log-loss" },
];

function MatchupMetricsTable({ mu, first }: { mu: MatchupMetrics; first: boolean }) {
  const layers = MU_LAYERS.filter((l) => mu[l.key]);
  const best = Object.fromEntries(MU_COLS.map((c) => [c.key, Math.min(...layers.map((l) => mu[l.key]![c.key]).filter(isNum))])) as Record<keyof MatchupScoreBlock, number>;
  const sr = mu.pair_level_sr_mae;
  return (
    <div className={cx(!first && "mt-5 border-t border-hair pt-4")}>
      <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-sm font-bold">Matchup model, ball by ball</span>
        <span className="text-[11px] text-muted">
          Test {fmtSeasons(mu.test_seasons)}
          {isNum(mu.test_balls) ? ` · ${mu.test_balls.toLocaleString()} balls` : ""}
        </span>
      </div>
      <p className="mb-3 text-[12px] leading-relaxed text-muted">Each row adds one layer of knowledge. Lower is better in every column; the best score per column is highlighted.</p>
      {layers.length === 0 ? (
        <EmptyState title="No matchup scores reported" />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[520px] text-[12px]">
            <thead>
              <tr className="border-b border-hair text-left text-[10px] font-semibold uppercase tracking-wider text-muted">
                <th className="py-2 pr-3">Layer</th>
                {MU_COLS.map((c) => (
                  <th key={c.key} className="py-2 pl-3 text-right">
                    {c.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {layers.map((l) => (
                <tr key={l.key} className="border-b border-hair/70 last:border-0">
                  <td className="py-2 pr-3 font-semibold text-ink">{l.label}</td>
                  {MU_COLS.map((c) => {
                    const v = mu[l.key]![c.key];
                    return (
                      <td key={c.key} className={cx("num py-2 pl-3 text-right", isNum(v) && v === best[c.key] ? "font-bold text-turf" : "text-ink-soft")}>
                        {isNum(v) ? v.toFixed(4) : "—"}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="mt-3 flex flex-wrap gap-2 text-[11px]">
        {MU_COLS.map((c) => {
          const v = mu.improvement_vs_league_pct?.[c.key];
          return isNum(v) ? (
            <Pill key={c.key} tone={v > 0 ? "turf" : "crimson"}>
              {c.label} {v > 0 ? "better" : "worse"} by {Math.abs(v).toFixed(1)}% vs league
            </Pill>
          ) : null;
        })}
        {sr && (
          <Pill tone="slate">
            Pair strike-rate error {sr.model.toFixed(1)} vs {sr.context_only.toFixed(1)} context-only ({sr.pairs_with_60_plus_balls} pairs)
          </Pill>
        )}
      </div>
    </div>
  );
}

function MetricTile({ label, value, hint, digits = 2 }: { label: string; value: number | undefined; hint?: string; digits?: number }) {
  return (
    <div className="rounded-xl border border-hair bg-chalk/60 p-3">
      <div className="truncate text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className="num mt-1 text-[20px] font-semibold text-ink">{isNum(value) ? value.toFixed(digits) : "—"}</div>
      {hint && <div className="text-[10px] text-muted">{hint}</div>}
    </div>
  );
}

