import { useEffect, useMemo, useRef, useState } from "react";
import { BadgeIndianRupee, Loader2, Play, Plus, Target, TriangleAlert, X } from "lucide-react";
import { useMeta } from "../components/Filters";
import { SearchCombobox, type SearchHit } from "../components/SearchCombobox";
import { Card, DataTable, EmptyState, ErrorBanner, Field, PageHeader, Pill, SectionTitle, Segmented, Select, SkeletonRows, Stat, cx, type Column } from "../components/ui";
import { api } from "../lib/api";
import { fmtInt, fmtNum, isNum, shortVenue } from "../lib/format";
import { useAsync, useRunner } from "../lib/hooks";
import { navigate } from "../lib/router";
import type { AuctionTarget, DefaultSquad, MoneyballRole, MoneyballSort, MoneyballWarParams, SquadGap, SquadGapsResponse, WarRow } from "../types/api";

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

const SORTS: { value: MoneyballSort; label: string }[] = [
  { value: "recent_fair_cr", label: "Recent Fair ₹ Cr" },
  { value: "total_war", label: "Career Total WAR" },
  { value: "war_per_season", label: "WAR / Season" },
  { value: "fair_auction_cr", label: "Career Fair ₹ Cr" },
];
const SORT_TO_COL: Record<string, string> = { recent_fair_cr: "fair", fair_auction_cr: "fair", total_war: "war", war_per_season: "wps" };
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

function WarBoard() {
  const [nationality, setNationality] = useState<Nationality>("all");
  const [role, setRole] = useState("");
  const [era, setEra] = useState<Era>("active");
  const [sort, setSort] = useState<MoneyballSort>("recent_fair_cr");
  // The API defaults active_since to 2023 and cannot take an empty value, so All-Time sends the first IPL season.
  const params: MoneyballWarParams = {
    nationality,
    role: (role || undefined) as MoneyballRole | undefined,
    sort,
    active_since: era === "active" ? 2023 : 2008,
    limit: 300,
  };
  const board = useAsync((s) => api.moneyballWar(params, s), JSON.stringify(params));
  const rows = board.data?.players ?? [];
  const careerPrice = sort === "fair_auction_cr";
  const price = (r: WarRow) => (careerPrice ? r.fair_auction_cr : r.recent_fair_cr);

  const kpis = useMemo(() => {
    if (!rows.length) return null;
    const byPrice = [...rows].sort((a, b) => price(b) - price(a));
    const byWar = [...rows].sort((a, b) => b.total_war - a.total_war);
    const prices = rows.map(price).sort((a, b) => a - b);
    const median = prices[Math.floor(prices.length / 2)];
    const overseas = rows.filter((r) => r.is_overseas).length;
    return { top: byPrice[0], warLeader: byWar[0], median, overseas };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, careerPrice]);

  const columns: Column<WarRow>[] = useMemo(
    () => [
      { key: "p", label: "Player", sortValue: (r) => r.full_name, render: (r) => <span className="font-semibold text-ink">{r.full_name || r.name}</span> },
      { key: "os", label: "IND/OS", sortValue: (r) => (r.is_overseas ? 1 : 0), render: (r) => <OsPill overseas={r.is_overseas} /> },
      { key: "role", label: "Role", sortValue: (r) => r.primary_role, render: (r) => <span className="whitespace-nowrap text-ink-soft">{r.primary_role}</span> },
      { key: "m", label: "Matches", align: "right", sortValue: (r) => r.matches, render: (r) => fmtInt(r.matches) },
      { key: "bat", label: "Bat WAR", align: "right", sortValue: (r) => r.batting_war, render: (r) => fmtNum(r.batting_war, 2) },
      { key: "bowl", label: "Bowl WAR", align: "right", sortValue: (r) => r.bowling_war, render: (r) => fmtNum(r.bowling_war, 2) },
      { key: "war", label: "Total WAR", align: "right", sortValue: (r) => r.total_war, render: (r) => <span className="font-semibold text-ink">{fmtNum(r.total_war, 2)}</span> },
      { key: "wps", label: "WAR/Season", align: "right", sortValue: (r) => r.war_per_season, render: (r) => fmtNum(r.war_per_season, 2) },
      { key: "sc", label: "Scarcity", align: "right", sortValue: (r) => r.scarcity_multiplier, render: (r) => <span title={r.specialty}>×{fmtNum(r.scarcity_multiplier, 2)}</span> },
      {
        key: "fair",
        label: careerPrice ? "Career Fair (₹ Cr)" : "Fair Value (₹ Cr)",
        align: "right",
        sortValue: price,
        className: "bg-turf-soft/50",
        render: (r) => <span className="font-bold text-turf">{fmtNum(price(r), 2)}</span>,
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [careerPrice],
  );

  return (
    <div className="space-y-6">
      <Card>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Field label="Nationality">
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
          </Field>
          <Field label="Role">
            <Select value={role} onChange={setRole} options={ROLES} />
          </Field>
          <Field label="Era">
            <Segmented
              size="sm"
              value={era}
              onChange={setEra}
              options={[
                { value: "active", label: "Active 2023–26" },
                { value: "all", label: "All-Time" },
              ]}
            />
          </Field>
          <Field label="Sort by">
            <Select value={sort} onChange={(v) => setSort(v as MoneyballSort)} options={SORTS} />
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
            <Stat label="Median fair value" value={cr(kpis.median)} sub={careerPrice ? "career rate" : "2023-onward rate"} />
          </div>
        )}
      </Card>

      <Card>
        <SectionTitle
          title="WAR leaderboard"
          subtitle="Bat and Bowl WAR are wins added with bat and ball. Scarcity is the price multiplier for a rare skill (a death bowler, say). Fair Value is what that output should cost at auction. Click a row to open the player."
        />
        {board.error != null && !board.data ? null : !board.data ? (
          <SkeletonRows rows={10} />
        ) : rows.length === 0 ? (
          <EmptyState title="No players match these filters" hint="Try All-Time or widen the role." />
        ) : (
          <div className={cx(board.loading && "opacity-60 transition-opacity")}>
            <DataTable key={sort} rows={rows} columns={columns} rowKey={(r) => r.player_id} initialSort={SORT_TO_COL[sort]} initialDir="desc" onRowClick={(r) => navigate("players", [r.player_id])} maxHeight="640px" dense />
          </div>
        )}
      </Card>
    </div>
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

        <div className="mt-4 flex flex-wrap gap-1.5">
          {xi.map((id) => (
            <span key={id} className="inline-flex items-center gap-1 rounded-full border border-hair bg-chalk py-1 pl-3 pr-1.5 text-[12px] font-semibold text-ink">
              {names[id] ?? id}
              <button aria-label={`Remove ${names[id] ?? id}`} onClick={() => setXi((x) => x.filter((p) => p !== id))} className="rounded-full p-0.5 text-muted hover:bg-white hover:text-crimson">
                <X size={13} />
              </button>
            </span>
          ))}
          <span className="num self-center pl-1 text-[12px] text-muted">{xi.length}/11</span>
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
