import { useEffect, useMemo, useRef, useState } from "react";
import { BadgeIndianRupee, ChevronDown, Loader2, Play, Plus, Target, TrendingUp, TriangleAlert, X } from "lucide-react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useMeta } from "../components/Filters";
import { SearchCombobox, type SearchHit } from "../components/SearchCombobox";
import { C, Card, ChartLegend, DataTable, EmptyState, ErrorBanner, Field, PageHeader, Pill, SectionTitle, Segmented, Select, SkeletonRows, Stat, axisProps, cx, tooltipProps, type Column } from "../components/ui";
import { ApiError, api } from "../lib/api";
import { fmtInt, fmtNum, isNum, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { navigate } from "../lib/router";
import type { AuctionTarget, CareerStage, DefaultSquad, MoneyballAgeCurves, MoneyballRole, MoneyballSort, MoneyballWarParams, SquadGap, SquadGapsResponse, WarRow } from "../types/api";

type SubTab = "war" | "gaps";

export default function MoneyballPage() {
  const [tab, setTabState] = useState<SubTab>("war");
  // Keep each studio mounted after its first visit, so switching back keeps filters and results.
  const [seen, setSeen] = useState<Set<SubTab>>(() => new Set([tab]));
  const setTab = (t: SubTab) => {
    setTabState(t);
    setSeen((s) => (s.has(t) ? s : new Set(s).add(t)));
  };

  return (
    <div>
      <PageHeader
        eyebrow="IPL Moneyball"
        title="What every player is worth, in wins and in crores"
        subtitle="WAR (Wins Above Replacement) counts how many extra matches a player wins a team compared with a freely available stand-in. We turn those wins into a fair auction price in ₹ crore, then use it to find the cheapest way to plug the holes in any XI."
      />
      <div className="mb-5 overflow-x-auto no-scrollbar">
        <Segmented
          value={tab}
          onChange={setTab}
          options={[
            { value: "war", label: <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><BadgeIndianRupee size={14} /> WAR &amp; Fair Auction Value (₹ Cr)</span> },
            { value: "gaps", label: <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><Target size={14} /> Squad-Gap Auction Optimizer</span> },
          ]}
        />
      </div>
      {seen.has("war") && (
        <div className={tab === "war" ? undefined : "hidden"}>
          <WarBoard />
        </div>
      )}
      {seen.has("gaps") && (
        <div className={tab === "gaps" ? undefined : "hidden"}>
          <SquadGapOptimizer />
        </div>
      )}
    </div>
  );
}

// ============================================================ Sub-tab 1: WAR leaderboard

type Nationality = "all" | "india" | "overseas";
type Era = "active" | "all";
type Stage = "all" | Exclude<CareerStage, "Unknown">;
type Lens = "3yr" | "1yr";

const LENS_SORT: Record<Lens, MoneyballSort> = { "3yr": "recent_fair_cr", "1yr": "win_now_fair_cr" };
const SORT_TO_COL: Record<string, string> = {
  recent_fair_cr: "fair",
  fair_auction_cr: "fair",
  win_now_fair_cr: "fair",
  total_war: "war",
  war_per_season: "wps",
  projected_3yr_war: "p3",
};
const ROLES: { value: string; label: string }[] = [
  { value: "", label: "All roles" },
  { value: "Batter", label: "Batter" },
  { value: "Bowler", label: "Bowler" },
  { value: "All-Rounder", label: "All-Rounder" },
];

const cr = (v: number | null | undefined) => (isNum(v) ? `₹${v.toFixed(2)} Cr` : "—");

function OsPill({ overseas }: { overseas: boolean }) {
  return <Pill tone={overseas ? "amber" : "turf"}>{overseas ? "OS" : "IND"}</Pill>;
}

const STAGE_TONE: Record<CareerStage, "turf" | "slate" | "amber"> = { Ascending: "turf", Prime: "slate", Veteran: "amber", Unknown: "slate" };

function StagePill({ stage }: { stage: CareerStage | undefined }) {
  if (!stage || stage === "Unknown") return <span className="text-[12px] text-muted">—</span>;
  return <Pill tone={STAGE_TONE[stage]}>{stage}</Pill>;
}

function WarBoard() {
  const [nationality, setNationality] = useState<Nationality>("all");
  const [role, setRole] = useState("");
  const [era, setEra] = useState<Era>("active");
  const [sort, setSort] = useState<MoneyballSort>("recent_fair_cr");
  const [stage, setStage] = useState<Stage>("all");
  // The API defaults active_since to 2023 and cannot take an empty value, so All-Time sends the first IPL season.
  const params: MoneyballWarParams = {
    nationality,
    role: (role || undefined) as MoneyballRole | undefined,
    sort,
    active_since: era === "active" ? 2023 : 2008,
    limit: 300,
    stage: stage === "all" ? undefined : stage,
  };
  const board = useAsync((s) => api.moneyballWar(params, s), JSON.stringify(params));
  const allRows = board.data?.players ?? [];

  // Age fields arrive with the age-curve API build; until then the lens, stage filter and columns stand down.
  const hasStage = allRows.some((r) => r.career_stage !== undefined);
  const hasAge = allRows.some((r) => isNum(r.age));
  const hasP3 = allRows.some((r) => isNum(r.projected_3yr_war));
  const hasWinNow = allRows.some((r) => isNum(r.win_now_fair_cr));
  // Filtering here as well as in the request keeps the stage filter honest on an API that ignores `stage`.
  const rows = stage !== "all" && hasStage ? allRows.filter((r) => r.career_stage === stage) : allRows;

  const lens: Lens | "" = sort === "win_now_fair_cr" ? "1yr" : sort === "recent_fair_cr" ? "3yr" : "";
  const winNow = sort === "win_now_fair_cr";
  const careerPrice = sort === "fair_auction_cr";
  const price = (r: WarRow) => (winNow ? (r.win_now_fair_cr ?? r.recent_fair_cr) : careerPrice ? r.fair_auction_cr : r.recent_fair_cr);
  const priceLabel = winNow ? "Win-Now (₹ Cr)" : careerPrice ? "Career Fair (₹ Cr)" : hasP3 ? "3-Yr Fair (₹ Cr)" : "Fair Value (₹ Cr)";

  const sorts: { value: MoneyballSort; label: string }[] = [
    { value: "recent_fair_cr", label: hasP3 ? "3-Yr Age-Adjusted ₹ Cr" : "Recent Fair ₹ Cr" },
    { value: "win_now_fair_cr", label: "1-Yr Win-Now ₹ Cr" },
    { value: "projected_3yr_war", label: "Projected 3-Yr WAR" },
    { value: "total_war", label: "Career Total WAR" },
    { value: "war_per_season", label: "WAR / Season" },
    { value: "fair_auction_cr", label: "Career Fair ₹ Cr" },
  ];

  const kpis = useMemo(() => {
    if (!rows.length) return null;
    const byPrice = [...rows].sort((a, b) => price(b) - price(a));
    const byWar = [...rows].sort((a, b) => b.total_war - a.total_war);
    const prices = rows.map(price).sort((a, b) => a - b);
    const median = prices[Math.floor(prices.length / 2)];
    const overseas = rows.filter((r) => r.is_overseas).length;
    return { top: byPrice[0], warLeader: byWar[0], median, overseas };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, sort]);

  const columns: Column<WarRow>[] = useMemo(() => {
    const cols: (Column<WarRow> | false)[] = [
      {
        key: "p",
        label: "Player",
        sortValue: (r) => r.full_name,
        render: (r) => (
          <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
            <span className="max-w-[180px] truncate font-semibold text-ink" title={r.full_name || r.name || undefined}>{r.full_name || r.name}</span>
            <OsPill overseas={r.is_overseas} />
          </span>
        ),
      },
      { key: "role", label: "Role", sortValue: (r) => r.primary_role, render: (r) => <span className="whitespace-nowrap text-ink-soft">{r.primary_role}</span> },
      (hasAge || hasStage) && {
        key: "age",
        label: hasStage ? "Age / stage" : "Age",
        sortValue: (r) => r.age,
        render: (r) => (
          <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
            <span className="num w-5 text-right text-ink">{isNum(r.age) ? fmtInt(r.age) : "—"}</span>
            {hasStage && <StagePill stage={r.career_stage} />}
          </span>
        ),
      },
      { key: "m", label: "Mat", align: "right", sortValue: (r) => r.matches, render: (r) => fmtInt(r.matches) },
      { key: "bat", label: "Bat", align: "right", sortValue: (r) => r.batting_war, render: (r) => fmtNum(r.batting_war, 2) },
      { key: "bowl", label: "Bowl", align: "right", sortValue: (r) => r.bowling_war, render: (r) => fmtNum(r.bowling_war, 2) },
      { key: "war", label: "Total WAR", align: "right", sortValue: (r) => r.total_war, render: (r) => <span className="font-semibold text-ink">{fmtNum(r.total_war, 2)}</span> },
      { key: "wps", label: "WAR/Yr", align: "right", sortValue: (r) => r.war_per_season, render: (r) => fmtNum(r.war_per_season, 2) },
      hasP3 && {
        key: "p3",
        label: "3-Yr WAR",
        align: "right",
        sortValue: (r) => r.projected_3yr_war,
        render: (r) => (
          <span className="font-semibold text-ink" title={isNum(r.age_curve_multiplier) ? `Aging factor ×${fmtNum(r.age_curve_multiplier, 2)}` : undefined}>
            {fmtNum(r.projected_3yr_war, 2)}
          </span>
        ),
      },
      { key: "sc", label: "Scarcity", align: "right", sortValue: (r) => r.scarcity_multiplier, render: (r) => <span title={r.specialty}>×{fmtNum(r.scarcity_multiplier, 2)}</span> },
      {
        key: "fair",
        label: priceLabel,
        align: "right",
        sortValue: price,
        className: "border-l border-turf/20 bg-turf-soft/65 text-turf",
        render: (r) => <span className="font-bold text-turf">{fmtNum(price(r), 2)}</span>,
      },
    ];
    return cols.filter((c): c is Column<WarRow> => !!c);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sort, hasAge, hasStage, hasP3, priceLabel]);

  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-col gap-4 border-b border-hair pb-4 lg:flex-row lg:items-end lg:gap-8">
          <Field label="Valuation lens">
            <div className="no-scrollbar overflow-x-auto">
              <Segmented<Lens | "">
                value={lens}
                onChange={(l) => l && setSort(LENS_SORT[l])}
                options={[
                  { value: "3yr", label: <span className="whitespace-nowrap">3-Yr Mega-Auction (Age-Adjusted)</span> },
                  { value: "1yr", label: <span className="whitespace-nowrap">1-Yr Win-Now</span> },
                ]}
              />
            </div>
          </Field>
          <Field label="Career stage">
            <div className="no-scrollbar overflow-x-auto">
              <Segmented<Stage>
                size="sm"
                value={stage}
                onChange={setStage}
                options={[
                  { value: "all", label: "All" },
                  { value: "Ascending", label: <span className="whitespace-nowrap">Ascending &lt;25</span> },
                  { value: "Prime", label: <span className="whitespace-nowrap">Prime 25–31</span> },
                  { value: "Veteran", label: <span className="whitespace-nowrap">Veteran 32+</span> },
                ]}
              />
            </div>
          </Field>
        </div>
        {board.data && !hasStage && (stage !== "all" || winNow) && (
          <p className="mt-3 text-[12px] text-amber">This API build doesn't send ages yet, so the stage filter and Win-Now price fall back to the standard 2023-onward values.</p>
        )}
        {board.data && hasStage && winNow && !hasWinNow && <p className="mt-3 text-[12px] text-amber">Win-Now prices are missing from this response, so the 3-year price is shown.</p>}
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Nationality">
            <div className="w-fit">
              <Segmented
                size="sm"
                value={nationality}
                onChange={setNationality}
                options={[
                  { value: "all", label: "All" },
                  { value: "india", label: "India" },
                  { value: "overseas", label: "Overseas" },
                ]}
              />
            </div>
          </Field>
          <Field label="Role">
            <Select value={role} onChange={setRole} options={ROLES} />
          </Field>
          <Field label="Era">
            <div className="w-fit">
              <Segmented
                size="sm"
                value={era}
                onChange={setEra}
                options={[
                  { value: "active", label: "Active 2023–26" },
                  { value: "all", label: "All-Time" },
                ]}
              />
            </div>
          </Field>
          <Field label="Sort by">
            <Select value={sort} onChange={(v) => setSort(v as MoneyballSort)} options={sorts} />
          </Field>
        </div>
      </Card>

      <Card>
        {board.error != null && !board.data ? (
          <ErrorBanner error={board.error} onRetry={board.reload} />
        ) : !kpis ? (
          board.data ? <EmptyState title="No players match these filters" /> : <SkeletonRows rows={2} />
        ) : (
          <div className="grid grid-cols-2 gap-5 sm:grid-cols-4">
            <Stat label="Players ranked" value={fmtInt(rows.length)} sub={`${fmtInt(kpis.overseas)} overseas`} />
            <Stat label="Highest fair value" value={cr(price(kpis.top))} sub={kpis.top.full_name} accent="turf" />
            <Stat label="Career WAR leader" value={fmtNum(kpis.warLeader.total_war, 1)} sub={kpis.warLeader.full_name} accent="amber" />
            <Stat label="Median fair value" value={cr(kpis.median)} sub={winNow ? "one-season rate" : careerPrice ? "career rate" : hasP3 ? "3-year, age-adjusted" : "2023-onward rate"} />
          </div>
        )}
      </Card>

      <AgeCurveCard />

      <Card>
        <SectionTitle
          title="WAR leaderboard"
          subtitle={
            <>
              Bat and Bowl WAR are wins added with bat and ball. Scarcity is the price multiplier for a rare skill (a death bowler, say).
              {hasP3 && " 3-Yr WAR projects the next three seasons along the aging curve for the player's discipline."} Fair Value is what that output should cost at
              auction. Click a row to open the player.
            </>
          }
        />
        {board.error != null && !board.data ? null : !board.data ? (
          <SkeletonRows rows={10} />
        ) : rows.length === 0 ? (
          <EmptyState title="No players match these filters" hint="Try All-Time, another career stage or a wider role." />
        ) : (
          <div className={cx(board.loading && "opacity-60 transition-opacity")}>
            <DataTable columnPickerId="moneyball-war" key={sort} rows={rows} columns={columns} rowKey={(r) => r.player_id} initialSort={SORT_TO_COL[sort]} initialDir="desc" onRowClick={(r) => navigate("players", [r.player_id])} maxHeight="640px" />
          </div>
        )}
      </Card>
    </div>
  );
}

// ------------------------------------------------------------ Aging curves

const CURVES: { key: "batter" | "pace" | "spin"; label: string; color: string }[] = [
  { key: "batter", label: "Batters", color: "#55577d" },
  { key: "pace", label: "Pace bowlers", color: C.pace },
  { key: "spin", label: "Spinners", color: C.spin },
];
const AGE_MIN = 19;
const AGE_MAX = 40;
const LATE_AGE = 35;

/** Value at `age` as a share of the curve's own peak, so disciplines on different scales compare fairly. */
function shareOfPeak(ages: number[], values: number[], age: number): number | null {
  const peak = Math.max(...values.filter(isNum));
  const i = ages.indexOf(age);
  if (!(peak > 0) || i < 0 || !isNum(values[i])) return null;
  return values[i] / peak;
}

/** A plain-words takeaway built from the curves themselves, so it never claims what the data doesn't show. */
function agingTakeaway(c: MoneyballAgeCurves): string | null {
  const spinLate = shareOfPeak(c.ages, c.spin, LATE_AGE);
  const paceLate = shareOfPeak(c.ages, c.pace, LATE_AGE);
  const { spin, pace } = c.peak_ages;
  const later = isNum(spin) && isNum(pace) && spin > pace;
  if (isNum(spinLate) && isNum(paceLate)) {
    const gentler = spinLate > paceLate;
    const keep = `At ${LATE_AGE}, spinners keep ${Math.round(spinLate * 100)}% of peak output against ${Math.round(paceLate * 100)}% for pace bowlers.`;
    if (later && gentler) return `Spinners peak later and age more gently than fast bowlers. ${keep}`;
    if (gentler) return `Spinners age more gently than fast bowlers. ${keep}`;
    if (later) return `Spinners peak later than fast bowlers, but fade at a similar or faster rate. ${keep}`;
    return keep;
  }
  return later ? "Spinners peak later than fast bowlers." : null;
}

function AgeCurveCard() {
  const [open, setOpen] = useState(true);
  const curves = useAsync((s) => api.moneyballAgeCurves(s), "moneyball-age-curves");
  const notYet = curves.error instanceof ApiError && curves.error.kind === "not_found";
  const c = curves.data;
  const data = useMemo(() => {
    if (!c) return [];
    return c.ages
      .map((age, i) => ({ age, batter: c.batter[i] ?? null, pace: c.pace[i] ?? null, spin: c.spin[i] ?? null }))
      .filter((r) => r.age >= AGE_MIN && r.age <= AGE_MAX);
  }, [c]);
  const takeaway = c ? agingTakeaway(c) : null;

  return (
    <Card>
      <SectionTitle
        icon={<TrendingUp size={16} />}
        title="Empirical IPL aging curves"
        subtitle="How output changes with age for each discipline, measured from players' season-to-season changes. The 3-year price above leans on these."
        right={
          <button
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            className="inline-flex items-center gap-1 rounded-lg border border-hair bg-paper px-2.5 py-1.5 text-[12px] font-semibold text-ink-soft hover:text-ink"
          >
            {open ? "Hide" : "Show"} <ChevronDown size={13} className={cx("transition-transform", open && "rotate-180")} />
          </button>
        }
      />
      {open &&
        (notYet ? (
          <EmptyState title="Aging curves aren't on this API build yet" hint="They appear here once the backend serves /api/moneyball/age-curves." />
        ) : curves.error != null ? (
          <ErrorBanner error={curves.error} onRetry={curves.reload} compact />
        ) : !c ? (
          <SkeletonRows rows={5} />
        ) : data.length < 2 ? (
          <EmptyState title="No ages in the 19–40 range" />
        ) : (
          <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_260px]">
            <div className="min-w-0">
              <ResponsiveContainer width="100%" height={300}>
                <LineChart data={data} margin={{ top: 22, right: 16, bottom: 8, left: 4 }}>
                  <CartesianGrid vertical={false} stroke={C.grid} />
                  <XAxis dataKey="age" type="number" domain={[AGE_MIN, AGE_MAX]} ticks={[19, 22, 25, 28, 31, 34, 37, 40]} allowDecimals={false} {...axisProps} />
                  <YAxis {...axisProps} width="auto" domain={["auto", "auto"]} tickFormatter={(v: number) => fmtNum(v, 2)} />
                  <Tooltip {...tooltipProps} labelFormatter={(a) => `Age ${a}`} formatter={(v, n) => [fmtNum(Number(v), 3), String(n)]} />
                  {CURVES.filter((k) => isNum(c.peak_ages[k.key])).map((k) => (
                    <ReferenceLine key={`peak-${k.key}`} x={c.peak_ages[k.key] ?? undefined} stroke={k.color} strokeOpacity={0.45} strokeDasharray="3 4" />
                  ))}
                  {CURVES.map((k) => (
                    <Line key={k.key} type="monotone" dataKey={k.key} name={k.label} stroke={k.color} strokeWidth={2.25} dot={false} activeDot={{ r: 4 }} connectNulls isAnimationActive={false} />
                  ))}
                </LineChart>
              </ResponsiveContainer>
              <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
                <ChartLegend items={CURVES.map((k) => ({ label: k.label, color: k.color }))} />
                <span className="text-[11px] text-muted">Dashed lines mark each peak age.</span>
              </div>
            </div>
            <div className="space-y-3 self-center border-t border-hair pt-4 lg:border-t-0 lg:border-l lg:pt-0 lg:pl-5">
              {CURVES.map((k) => (
                <div key={k.key} className="flex items-center justify-between rounded-xl border border-hair bg-chalk/60 px-3.5 py-2.5">
                  <span className="inline-flex items-center gap-2 text-[13px] font-semibold text-ink">
                    <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: k.color }} />
                    {k.label}
                  </span>
                  <span className="rounded-full border px-2.5 py-0.5 text-[12px] font-bold" style={{ color: k.color, borderColor: `${k.color}40`, background: `${k.color}10` }}>
                    {isNum(c.peak_ages[k.key]) ? (
                      <>
                        peak <span className="num">{fmtNum(c.peak_ages[k.key], 1)}</span>
                      </>
                    ) : (
                      "too few seasons"
                    )}
                  </span>
                </div>
              ))}
              {takeaway && <p className="text-[12.5px] leading-relaxed text-ink-soft">{takeaway}</p>}
              {c.method && <p className="text-[11px] leading-relaxed text-muted">{c.method}</p>}
            </div>
          </div>
        ))}
    </Card>
  );
}

// ============================================================ Sub-tab 2: Squad-gap optimizer

const BUDGETS = [5, 10, 15, 20, 25, 30, 40].map((n) => ({ value: String(n), label: `₹${n} Cr` }));
const OVERSEAS = [0, 1, 2, 3, 4].map((n) => ({ value: String(n), label: String(n) }));

function SquadGapOptimizer() {
  const squads = useAsync((s) => api.moneyballSquads(s), "moneyball-squads");
  const meta = useMeta();
  const [team, setTeam] = useState("");
  const [xi, setXi] = useState<string[]>([]);
  const [names, setNames] = useState<Record<string, string>>({});
  const [venue, setVenue] = useState("");
  const [budget, setBudget] = useState("25");
  const [maxOs, setMaxOs] = useState("2");
  const [role, setRole] = useState("");
  const result = useRunner<SquadGapsResponse>();

  const teams = useMemo(() => Object.keys(squads.data?.squads ?? {}).sort(), [squads.data]);
  const venues = useMemo(() => {
    const list = meta?.grounds ?? [];
    return venue && !list.includes(venue) ? [venue, ...list] : list;
  }, [meta, venue]);

  const run = (t: string, ids: string[], v: string, b = budget, os = maxOs, r = role) => {
    if (!t || ids.length < 7 || !v) return;
    result.run((s) =>
      api.moneyballSquadGaps(
        { team_name: t, current_xi_ids: ids, venue_canonical: v, budget_cr: Number(b), max_overseas_add: Number(os), role_filter: (r || null) as MoneyballRole | null, limit: 12 },
        s,
      ),
    );
  };

  const loadSquad = (sq: DefaultSquad) => {
    setTeam(sq.team);
    setXi([...sq.xi_ids]);
    setVenue(sq.venue_canonical);
    setNames((n) => ({ ...n, ...Object.fromEntries(sq.key_xi.map((p) => [p.player_id, p.full_name])) }));
    return sq;
  };

  // Auto-run on first open with the first franchise, so the studio never starts empty.
  const booted = useRef(false);
  useEffect(() => {
    if (booted.current || !squads.data) return;
    const first = Object.keys(squads.data.squads).sort()[0];
    if (!first) return;
    booted.current = true;
    const sq = loadSquad(squads.data.squads[first]);
    run(sq.team, sq.xi_ids, sq.venue_canonical);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [squads.data]);

  const pickTeam = (t: string) => {
    const sq = squads.data?.squads[t];
    if (!sq) return;
    loadSquad(sq);
    run(sq.team, sq.xi_ids, sq.venue_canonical);
  };
  const addPlayer = (hit: SearchHit) => {
    if (hit.kind !== "player" || xi.length >= 11 || xi.includes(hit.player.player_id)) return;
    setNames((n) => ({ ...n, [hit.player.player_id]: hit.player.full_name }));
    setXi((x) => [...x, hit.player.player_id]);
  };

  const tooFew = xi.length < 7;

  if (squads.error && !squads.data) return <ErrorBanner error={squads.error} onRetry={squads.reload} />;

  return (
    <div className="space-y-6">
      <Card>
        <SectionTitle title="Your XI" subtitle="Start from a franchise's likely XI, then drop or add players. The optimizer needs 7 to 11 players." />
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <Field label="Franchise" className="col-span-2 lg:col-span-1">
            <Select value={team} onChange={pickTeam} options={teams} placeholder={squads.data ? "Choose a team" : "Loading…"} />
          </Field>
          <Field label="Venue" className="col-span-2 lg:col-span-1">
            <Select value={venue} onChange={setVenue} options={venues.map((v) => ({ value: v, label: shortVenue(v) }))} placeholder="Choose a ground" />
          </Field>
          <Field label="Budget">
            <Select value={budget} onChange={setBudget} options={BUDGETS} />
          </Field>
          <Field label="Max overseas additions">
            <Select value={maxOs} onChange={setMaxOs} options={OVERSEAS} />
          </Field>
          <Field label="Role filter" className="col-span-2 lg:col-span-1">
            <Select value={role} onChange={setRole} options={ROLES} />
          </Field>
        </div>

        <div className="mt-5 flex flex-wrap gap-1.5 rounded-lg border border-hair bg-chalk px-3 py-3">
          {xi.map((id) => (
            <span key={id} className="inline-flex items-center gap-1 rounded-md border border-hair bg-paper py-1 pl-3 pr-1.5 text-[12px] font-semibold text-ink">
              {names[id] ?? id}
              <button aria-label={`Remove ${names[id] ?? id}`} onClick={() => setXi((x) => x.filter((p) => p !== id))} className="rounded-full p-0.5 text-muted hover:bg-white hover:text-crimson">
                <X size={13} />
              </button>
            </span>
          ))}
          <span className="num ml-auto self-center pl-2 text-xs font-semibold text-turf">{xi.length}/11</span>
        </div>

        <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
          <div className={cx("sm:w-80", xi.length >= 11 && "pointer-events-none opacity-50")}>
            <SearchCombobox placeholder={xi.length >= 11 ? "XI is full, remove someone first" : "Add a player to the XI…"} include={["players"]} onSelect={addPlayer} />
          </div>
          <button
            onClick={() => run(team, xi, venue)}
            disabled={tooFew || !venue || !team || result.loading}
            className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg bg-ink px-4 text-[13px] font-semibold text-white hover:bg-ink/90 disabled:opacity-40"
          >
            {result.loading ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />} Find auction targets
          </button>
          {tooFew && (
            <span className="inline-flex items-center gap-1 text-[12px] font-semibold text-amber">
              <TriangleAlert size={13} /> Add at least {7 - xi.length} more
            </span>
          )}
        </div>
      </Card>

      {result.error != null && <ErrorBanner error={result.error} />}

      {!result.data ? (
        result.loading || !squads.data ? <SkeletonRows rows={8} /> : <EmptyState title="Pick a franchise to begin" icon={<Plus size={20} />} />
      ) : (
        <div className={cx("space-y-6", result.loading && "opacity-60 transition-opacity")}>
          <GapCards data={result.data} />
          <TargetList targets={result.data.recommendations} />
        </div>
      )}
    </div>
  );
}

const GAP_HINT: Record<string, string> = {
  pp_bat: "Not enough fast scoring in overs 1–6",
  middle_bat: "Too slow against spin in overs 7–15",
  death_bat: "Short of hitters for overs 16–20",
  pp_bowl: "Few wickets with the new ball",
  middle_spin: "Spinners leak runs or take few wickets",
  death_bowl: "Expensive bowling at the death",
  overseas: "More than 4 overseas players in the XI",
};

function GapCards({ data }: { data: SquadGapsResponse }) {
  const max = Math.max(0.0001, ...data.detected_gaps.map((g) => g.severity));
  return (
    <Card>
      <SectionTitle
        title={`Detected gaps for ${data.team}`}
        subtitle={
          <>
            Measured against the median IPL XI, weighted for {shortVenue(data.venue_canonical)}. {fmtInt(data.overseas_count)} overseas in the XI,{" "}
            {fmtInt(data.overseas_slots_available)} overseas {data.overseas_slots_available === 1 ? "slot" : "slots"} open.
          </>
        }
      />
      {data.detected_gaps.length === 0 ? (
        <EmptyState title="No gaps detected" hint="This XI is at or above the league median in every department." />
      ) : (
        <div className="grid gap-3 sm:grid-cols-3">
          {data.detected_gaps.map((g: SquadGap, i) => (
            <div key={g.dimension} className={cx("rounded-xl border p-4", i === 0 ? "border-crimson/30 bg-crimson-soft/40" : "border-hair bg-chalk/60")}>
              <div className="flex items-center justify-between gap-2">
                <div className="text-[13px] font-bold text-ink">{g.gap}</div>
                <span className="num text-[11px] text-muted">venue ×{fmtNum(g.venue_weight, 2)}</span>
              </div>
              <div className="mt-1 text-[12px] text-ink-soft">{GAP_HINT[g.dimension] ?? g.dimension}</div>
              <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-white">
                <div className={cx("h-full rounded-full", i === 0 ? "bg-crimson" : "bg-amber")} style={{ width: `${Math.max(4, (g.severity / max) * 100)}%` }} />
              </div>
              <div className="num mt-1 text-[11px] text-muted">severity {fmtNum(g.severity, 2)}</div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

function TargetList({ targets }: { targets: AuctionTarget[] }) {
  return (
    <Card>
      <SectionTitle
        title="Recommended auction targets"
        subtitle="Ranked by extra wins per season this player would add to your XI. Wins per ₹10 Cr is the value-for-money check."
      />
      {targets.length === 0 ? (
        <EmptyState title="Nobody fits within this budget" hint="Raise the budget, allow more overseas additions or clear the role filter." />
      ) : (
        <ol className="space-y-2">
          {targets.map((t, i) => (
            <li key={t.player_id}>
              <button
                onClick={() => navigate("players", [t.player_id])}
                className="flex w-full flex-col gap-2 rounded-xl border border-hair bg-paper p-3.5 text-left transition-colors hover:border-turf/40 sm:flex-row sm:items-center sm:gap-4"
              >
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  <span className="num mt-0.5 w-6 shrink-0 text-[15px] font-bold text-muted">{i + 1}</span>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[14px] font-bold text-ink">{t.full_name}</span>
                      <OsPill overseas={t.is_overseas} />
                      <Pill>{t.primary_role}</Pill>
                    </div>
                    <div className="mt-1 text-[12px] leading-relaxed text-ink-soft">{t.fit_reason}</div>
                  </div>
                </div>
                <div className="grid shrink-0 grid-cols-3 gap-4 pl-9 sm:pl-0">
                  <Metric label="Wins added" value={`+${fmtNum(t.marginal_wins_added, 2)}`} tone="text-turf" />
                  <Metric label="Fair value" value={cr(t.fair_auction_cr)} />
                  <Metric label="Wins / ₹10 Cr" value={fmtNum(t.wins_per_10cr, 2)} tone="text-amber" />
                </div>
              </button>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

function Metric({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="text-right">
      <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={cx("num mt-0.5 text-[14px] font-bold", tone ?? "text-ink")}>{value}</div>
    </div>
  );
}
