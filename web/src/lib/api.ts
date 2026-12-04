import type {
  StatsguruParams, StatsguruPreset, StatsguruResult, ArchiveParams, MatchArchive, MatchScorecard,
  AuctionPoolResponse,
  BatchFactCheckResponse,
  BowlerProfile,
  BowlerQuadrantParams,
  BowlerQuadrantsResponse,
  ImpactSubHistoryRow,
  ImpactSubRequest,
  ImpactSubResponse,
  JevRouteResponse,
  JevScenarioResponse,
  JevStatsguruResponse,
  JevTranscriptTriageResponse,
  LeftRightSummary,
  MoneyballAgeCurves,
  MoneyballHighlightsResponse,
  MoneyballSquadsResponse,
  MoneyballTwinsParams,
  MoneyballTwinsResponse,
  MoneyballWarParams,
  MoneyballWarResponse,
  PlayerBrief,
  PlayerAwareWinProbRequest,
  PlayerAwareWinProbResponse,
  RosterEvalRequest,
  RosterEvalResponse,
  SimulateSeasonRequest,
  SimulateSeasonResponse,
  SeasonSave,
  SeasonSaveInitRequest,
  SeasonSaveAdvanceRequest,
  SeasonSaveFixtureRequest,
  SeasonSaveFixtureResponse,
  SquadGapsRequest,
  SquadGapsResponse,
  CompareParams,
  CompareResponse,
  EntryPointRequest,
  EntryPointResponse,
  EraSeason,
  FactCheckResult,
  GroundDetail,
  GroundEra,
  GroundListResponse,
  HealthResponse,
  ImpactLeaderboardParams,
  ImpactLeaderboardResponse,
  MatchImpact,
  MvpLeaderboard,
  MvpParams,
  MatchupMetrics,
  MatchupParams,
  MatchupResponse,
  MetaFilters,
  PacingLeaderboardParams,
  PacingLeaderboardResponse,
  PlayerPacing,
  ModelMetrics,
  PlayerFilters,
  PlayerImpact,
  PlayerListParams,
  PlayerListResponse,
  PlayerProfile,
  RecentMatchesParams,
  RecentMatchesResponse,
  RecommendBowlerRequest,
  RecommendBowlerResponse,
  SearchResponse,
  SimulateMatchRequest,
  SimulateMatchResponse,
  SimulateMatchdayRequest,
  SimulateMatchdayResponse,
  SimulatorPresetsResponse,
  SimulatorSquadsResponse,
  ScenarioRequest,
  ScenarioOverResponse,
  ScenarioInningsResponse,
  TeamDetail,
  TeamListResponse,
  TeamPowerTierEra,
  TeamPowerTiersResponse,
  WinCurve, WarRoomState,
  WinProbMetrics,
  WinProbRequest,
  WinProbResponse,
} from "../types/api";

/**
 * - offline: nothing answered (fetch failed, or Vite's proxy returned 502/503/504 with no API body).
 * - model_unavailable: the API is up but a trained model or metrics file is missing (503 + `models_ready: false`).
 * - not_found / bad_request / server: ordinary HTTP failures with the API's `detail` text.
 */
export type ApiErrorKind = "offline" | "model_unavailable" | "not_found" | "bad_request" | "server";

export class ApiError extends Error {
  kind: ApiErrorKind;
  status: number;
  detail: string | null;

  constructor(kind: ApiErrorKind, status: number, message: string, detail: string | null = null) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = status;
    this.detail = detail;
  }
}

type QueryValue = string | number | boolean | null | undefined;

function buildQuery(params: Record<string, QueryValue>): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "" || value === false) continue;
    qs.set(key, String(value));
  }
  qs.sort();
  const s = qs.toString();
  return s ? `?${s}` : "";
}

interface ErrorBody {
  detail: string | null;
  /** The API's own 503 bodies carry this; the Vite proxy's don't. */
  fromApi: boolean;
  modelsReady: boolean | null;
}

async function readError(res: Response): Promise<ErrorBody> {
  let text = "";
  try {
    text = await res.text();
  } catch {
    return { detail: null, fromApi: false, modelsReady: null };
  }
  if (!text) return { detail: null, fromApi: false, modelsReady: null };
  try {
    const body = JSON.parse(text) as { detail?: unknown; models_ready?: unknown };
    const d = body.detail;
    const detail =
      typeof d === "string"
        ? d
        : Array.isArray(d)
          ? d.map((x) => (typeof x === "object" && x && "msg" in x ? String(x.msg) : String(x))).join("; ")
          : text.slice(0, 300);
    return { detail, fromApi: "detail" in body, modelsReady: typeof body.models_ready === "boolean" ? body.models_ready : null };
  } catch {
    return { detail: text.slice(0, 300), fromApi: false, modelsReady: null };
  }
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      headers: { Accept: "application/json", ...(init?.body ? { "Content-Type": "application/json" } : {}), ...init?.headers },
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError("offline", 0, "Can't reach the CreaseCheck API. It may still be starting up.");
  }

  if (!res.ok) {
    const { detail, fromApi, modelsReady } = await readError(res);
    if (res.status === 503 && modelsReady === false) {
      throw new ApiError("model_unavailable", 503, detail ?? "This model hasn't been trained yet.", detail);
    }
    if (res.status === 503 && fromApi) {
      // DatabaseUnavailable: the API is up but the DuckDB directory isn't built.
      throw new ApiError("server", 503, detail ?? "The CreaseCheck database isn't built yet.", detail);
    }
    // Vite's proxy answers 502/503/504 when uvicorn isn't listening yet.
    if (res.status === 502 || res.status === 503 || res.status === 504) {
      throw new ApiError("offline", res.status, "The CreaseCheck API is starting up or unreachable.", detail);
    }
    if (res.status === 404) throw new ApiError("not_found", 404, detail ?? "Not found.", detail);
    if (res.status === 400 || res.status === 422) throw new ApiError("bad_request", res.status, detail ?? "That request couldn't be processed.", detail);
    throw new ApiError("server", res.status, detail ?? `Server error (${res.status}).`, detail);
  }

  const text = await res.text();
  if (!text) throw new ApiError("server", res.status, "The API returned an empty response.");
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError("server", res.status, "The API returned a response that isn't JSON.");
  }
}

const inFlightGets = new Map<string, Promise<unknown>>();

function request<T>(path: string, init?: RequestInit): Promise<T> {
  if (init?.method && init.method.toUpperCase() !== "GET") return fetchJson<T>(path, init);

  const signal = init?.signal;
  if (signal?.aborted) return Promise.reject(signal.reason);

  let shared = inFlightGets.get(path) as Promise<T> | undefined;
  if (!shared) {
    shared = fetchJson<T>(path).finally(() => inFlightGets.delete(path));
    inFlightGets.set(path, shared);
  }
  if (!signal) return shared;

  // A view can stop waiting while the same fetch serves its siblings.
  const pending = shared;
  return new Promise<T>((resolve, reject) => {
    const abort = () => reject(signal.reason);
    signal.addEventListener("abort", abort, { once: true });
    pending.then(
      (data) => {
        signal.removeEventListener("abort", abort);
        resolve(data);
      },
      (error: unknown) => {
        signal.removeEventListener("abort", abort);
        reject(error);
      },
    );
  });
}

const enc = encodeURIComponent;
const post = (body: unknown, signal?: AbortSignal): RequestInit & { signal?: AbortSignal } => ({ method: "POST", body: JSON.stringify(body), signal });

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

/**
 * metrics.json is written by `models.train_all`, which nests each model's
 * metrics under its name (`win_probability`, `matchup`). A flat file holding
 * just one model's metrics is recognised by its keys.
 */
function normalizeMetrics(raw: unknown): ModelMetrics {
  if (!isObj(raw)) return { win_probability: null, matchup: null };
  const looksWp = (o: Record<string, unknown>) => "innings1_auc" in o || "innings2_auc" in o || "calibration_bins" in o;
  const looksMu = (o: Record<string, unknown>) => "empirical_bayes" in o || "improvement_vs_league_pct" in o;
  const wp = isObj(raw.win_probability) ? raw.win_probability : isObj(raw.win_prob) ? raw.win_prob : looksWp(raw) ? raw : null;
  const mu = isObj(raw.matchup) ? raw.matchup : looksMu(raw) ? raw : null;
  return { win_probability: wp as WinProbMetrics | null, matchup: mu as MatchupMetrics | null };
}

export function statsguruExportUrl(params: StatsguruParams) {
  return `/api/statsguru/export.csv${buildQuery({ ...params })}`;
}

export const api = {
  statsguruPresets: (signal?: AbortSignal) => request<StatsguruPreset[]>("/api/statsguru/presets", { signal }),
  statsguruQuery: (params: StatsguruParams, signal?: AbortSignal) =>
    request<StatsguruResult>(`/api/statsguru/query${buildQuery({ ...params })}`, { signal }),
  matches: (params: ArchiveParams, signal?: AbortSignal) =>
    request<MatchArchive>(`/api/matches${buildQuery({ ...params })}`, { signal }),
  matchScorecard: (matchId: string, signal?: AbortSignal) =>
    request<MatchScorecard>(`/api/matches/${enc(matchId)}/scorecard`, { signal }),
  warRoomState: (matchId: string, innings: string, over: string, signal?: AbortSignal) =>
    request<WarRoomState>(`/api/matches/${enc(matchId)}/war-room-state?${new URLSearchParams({ innings, over })}`, { signal }),
  health: (signal?: AbortSignal) => request<HealthResponse>("/api/health", { signal }),

  metaFilters: (signal?: AbortSignal) => request<MetaFilters>("/api/meta/filters", { signal }),

  search: (q: string, limit = 15, signal?: AbortSignal) => request<SearchResponse>(`/api/search${buildQuery({ q, limit })}`, { signal }),

  players: (params: PlayerListParams, signal?: AbortSignal) => request<PlayerListResponse>(`/api/players${buildQuery({ ...params })}`, { signal }),

  playerBriefs: (ids: string[], signal?: AbortSignal) =>
    request<{ players: PlayerBrief[] }>(`/api/players/brief?ids=${encodeURIComponent(ids.join(","))}`, { signal }),
  player: (playerId: string, filters: PlayerFilters = {}, signal?: AbortSignal) =>
    request<PlayerProfile>(`/api/players/${enc(playerId)}${buildQuery({ ...filters })}`, { signal }),

  grounds: (era: GroundEra = "all", signal?: AbortSignal) => request<GroundListResponse>(`/api/grounds${buildQuery({ era: era === "all" ? undefined : era })}`, { signal }),

  ground: (venue: string, era: GroundEra = "all", signal?: AbortSignal) =>
    request<GroundDetail>(`/api/grounds/${enc(venue)}${buildQuery({ era: era === "all" ? undefined : era })}`, { signal }),

  matchup: ({ phase = "All", innings = "Both", ...params }: MatchupParams, signal?: AbortSignal) =>
    request<MatchupResponse>(`/api/matchups${buildQuery({ ...params, phase, innings })}`, { signal }),

  factCheck: (claim: string, signal?: AbortSignal, minBalls?: number) =>
    request<FactCheckResult>("/api/fact-check", post({ claim, min_balls: minBalls }, signal)),

  jevRoute: (text: string, context?: Record<string, unknown> | null, signal?: AbortSignal) =>
    request<JevRouteResponse>("/api/jev/route", post({ text, context }, signal)),

  jevStatsguru: (text: string, filters?: StatsguruParams | null, signal?: AbortSignal) =>
    request<JevStatsguruResponse>("/api/jev/statsguru", post({ text, filters }, signal)),

  jevScenario: (text: string, context?: Record<string, unknown> | null, signal?: AbortSignal) =>
    request<JevScenarioResponse>("/api/jev/scenario", post({ text, context }, signal)),

  jevTriageTranscript: (lines: string[], signal?: AbortSignal) =>
    request<JevTranscriptTriageResponse>("/api/jev/triage-transcript", post({ lines }, signal)),

  featuredClaims: (signal?: AbortSignal) => request<FactCheckResult[]>("/api/fact-check/featured", { signal }),

  recentMatches: (params: RecentMatchesParams = {}, signal?: AbortSignal) =>
    request<RecentMatchesResponse>(`/api/matches/recent${buildQuery({ limit: params.limit ?? 30, season: params.season, close_only: params.close_only })}`, { signal }),

  winCurve: (matchId: string, signal?: AbortSignal) => request<WinCurve>(`/api/matches/${enc(matchId)}/win-curve`, { signal }),

  winProb: (body: WinProbRequest, signal?: AbortSignal) => request<WinProbResponse>("/api/models/win-prob", post(body, signal)),

  modelMetrics: async (signal?: AbortSignal): Promise<ModelMetrics> => normalizeMetrics(await request<unknown>("/api/models/metrics", { signal })),

  impactLeaderboard: (params: ImpactLeaderboardParams, signal?: AbortSignal) =>
    request<ImpactLeaderboardResponse>(`/api/impact/leaderboard${buildQuery({ ...params })}`, { signal }),

  impactPlayer: (playerId: string, signal?: AbortSignal) => request<PlayerImpact>(`/api/impact/player/${enc(playerId)}`, { signal }),
  mvpLeaderboard: (params: MvpParams, signal?: AbortSignal) =>
    request<MvpLeaderboard>(`/api/impact/mvp${buildQuery({ ...params })}`, { signal }),
  matchImpact: (id: string, signal?: AbortSignal) => request<MatchImpact>(`/api/matches/${enc(id)}/impact`, { signal }),

  impactEras: (signal?: AbortSignal) => request<EraSeason[]>("/api/impact/eras", { signal }),

  teams: (signal?: AbortSignal) => request<TeamListResponse>("/api/teams", { signal }),

  team: async (name: string, signal?: AbortSignal): Promise<TeamDetail> => {
    const detail = await request<TeamDetail>(`/api/teams/${enc(name)}`, { signal });
    return { ...detail, squad_season: detail.squad_season ?? detail.current_squad_season };
  },

  comparePlayers: ({ ids, ...filters }: CompareParams, signal?: AbortSignal) =>
    request<CompareResponse>(`/api/players/compare${buildQuery({ ids: ids.join(","), ...filters })}`, { signal }),

  factCheckBatch: (text: string, signal?: AbortSignal) => request<BatchFactCheckResponse>("/api/fact-check/batch", post({ text }, signal)),

  recommendBowler: (body: RecommendBowlerRequest, signal?: AbortSignal) => request<RecommendBowlerResponse>("/api/tactics/recommend-bowler", post(body, signal)),

  pacingLeaderboard: (params: PacingLeaderboardParams = {}, signal?: AbortSignal) =>
    request<PacingLeaderboardResponse>(`/api/pacing/leaderboard${buildQuery({ ...params })}`, { signal }),

  pacingPlayer: (playerId: string, signal?: AbortSignal) => request<PlayerPacing>(`/api/pacing/player/${enc(playerId)}`, { signal }),

  simulatorPresets: (signal?: AbortSignal) => request<SimulatorPresetsResponse>("/api/simulator/presets", { signal }),
  simulatorSquads: (season = "2026", signal?: AbortSignal) => request<SimulatorSquadsResponse>(`/api/simulator/squads?season=${encodeURIComponent(season)}`, { signal }),
  simulateOver: (body: ScenarioRequest & { bowler_id: string }, signal?: AbortSignal) =>
    request<ScenarioOverResponse>("/api/tactics/simulate-over", post(body, signal)),
  simulateInnings: (body: ScenarioRequest & { bowler_quotas: { player_id: string; overs_left: number }[]; next_bowler_id?: string; last_bowler_id?: string | null }, signal?: AbortSignal) =>
    request<ScenarioInningsResponse>("/api/tactics/simulate-innings", post(body, signal)),

  simulateMatch: (body: SimulateMatchRequest, signal?: AbortSignal) => request<SimulateMatchResponse>("/api/simulator/match", post(body, signal)),

  simulateMatchday: (body: SimulateMatchdayRequest, signal?: AbortSignal) =>
    request<SimulateMatchdayResponse>("/api/simulator/matchday", post(body, signal)),

  optimizeEntryPoint: (body: EntryPointRequest, signal?: AbortSignal) => request<EntryPointResponse>("/api/simulator/entry-point", post(body, signal)),

  winProbPlayerAware: (body: PlayerAwareWinProbRequest, signal?: AbortSignal) =>
    request<PlayerAwareWinProbResponse>("/api/models/win-prob-player-aware", post(body, signal)),

  bowlerQuadrants: (params: BowlerQuadrantParams = {}, signal?: AbortSignal) =>
    request<BowlerQuadrantsResponse>(`/api/bowling/quadrants${buildQuery({ ...params })}`, { signal }),

  bowlerProfile: (playerId: string, signal?: AbortSignal) => request<BowlerProfile>(`/api/bowling/player/${enc(playerId)}`, { signal }),

  leftRightSummary: (signal?: AbortSignal) => request<LeftRightSummary>("/api/partnerships/left-right", { signal }),

  moneyballHighlights: (signal?: AbortSignal) => request<MoneyballHighlightsResponse>("/api/moneyball/highlights", { signal }),
  moneyballWar: (params: MoneyballWarParams = {}, signal?: AbortSignal) =>
    request<MoneyballWarResponse>(`/api/moneyball/war${buildQuery({ ...params })}`, { signal }),

  moneyballAgeCurves: (signal?: AbortSignal) => request<MoneyballAgeCurves>("/api/moneyball/age-curves", { signal }),

  moneyballSquads: (signal?: AbortSignal) => request<MoneyballSquadsResponse>("/api/moneyball/squads", { signal }),

  moneyballSquadGaps: (body: SquadGapsRequest, signal?: AbortSignal) => request<SquadGapsResponse>("/api/moneyball/squad-gaps", post(body, signal)),

  moneyballTwins: (playerId: string, params: MoneyballTwinsParams = {}, signal?: AbortSignal) =>
    request<MoneyballTwinsResponse>(`/api/moneyball/twins/${enc(playerId)}${buildQuery({ ...params })}`, { signal }),

  moneyballAuctionPool: (signal?: AbortSignal) => request<AuctionPoolResponse>("/api/moneyball/auction-pool", { signal }),

  moneyballRosterEval: (body: RosterEvalRequest, signal?: AbortSignal) =>
    request<RosterEvalResponse>("/api/moneyball/roster-eval", post(body, signal)),

  teamPowerTiers: (
    selection: TeamPowerTierEra | { era?: TeamPowerTierEra; season?: number | "latest"; cycle?: string } = "impact_sub",
    signal?: AbortSignal,
  ) => request<TeamPowerTiersResponse>(
    `/api/teams/power-tiers${buildQuery(typeof selection === "string" ? { era: selection } : selection)}`,
    { signal },
  ),

  impactSubHistory: async (signal?: AbortSignal) => {
    const rows = await request<ImpactSubHistoryRow[]>("/api/tactics/impact-sub/history", { signal });
    return rows.map(row => ({
      ...row,
      win_rate_without_sub: row.win_rate_without_sub !== undefined ? row.win_rate_without_sub
        : (row.decided_without_sub_matches ?? 0) >= 10 ? row.win_pct_without_sub : null,
    }));
  },

  recommendImpactSub: (body: ImpactSubRequest, signal?: AbortSignal) => request<ImpactSubResponse>("/api/tactics/impact-sub", post(body, signal)),

  simulateSeason: (body: SimulateSeasonRequest, signal?: AbortSignal) => request<SimulateSeasonResponse>("/api/simulator/season", post(body, signal)),

  seasonSaveInit: (body: SeasonSaveInitRequest, signal?: AbortSignal) =>
    request<SeasonSave>("/api/simulator/season/save/init", post(body, signal)),

  seasonSaveAdvance: (body: SeasonSaveAdvanceRequest, signal?: AbortSignal) =>
    request<SeasonSave>("/api/simulator/season/save/advance", post(body, signal)),

  seasonSaveFixture: (body: SeasonSaveFixtureRequest, signal?: AbortSignal) =>
    request<SeasonSaveFixtureResponse>("/api/simulator/season/save/fixture", post(body, signal)),
};
