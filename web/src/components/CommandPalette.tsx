import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { ArrowUpRight, LoaderCircle, Search, X } from "lucide-react";
import { api } from "../lib/api";
import { fmtProb } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { href, parseHash } from "../lib/router";
import type { JevRouteResponse, SearchResponse } from "../types/api";
import { ReadStrip } from "./ReadStrip";
import { ErrorBanner, cx } from "./ui";

const EXAMPLES = [
  "Best death bowlers at Wankhede since 2023",
  "Cheapest Bumrah replacement under 8 Cr",
  "Virat Kohli struggles against left-arm spin",
  "Compare Gill, Jaiswal and Abhishek",
  "Replace CSK's overseas death bowler under 6 Cr",
  "Simulate MI vs RCB",
];

const LATEST_ROUTE_KEY = "creasecheck.jev.latestRoute";

export interface CommandPaletteProps {
  onClose: () => void;
  initialQuery?: string;
}

/** The interpretation for the destination opened through the palette in this session. */
export function getLatestJevRoute(targetHash = window.location.hash): JevRouteResponse | null {
  try {
    const stored = window.sessionStorage.getItem(LATEST_ROUTE_KEY);
    if (!stored) return null;
    const result = JSON.parse(stored) as JevRouteResponse | null;
    return result?.target_hash === targetHash ? result : null;
  } catch {
    return null;
  }
}

interface PaletteOption {
  id: string;
  label: string;
  detail?: string;
  action?: string;
  select: () => void;
}

function isConfident(result: JevRouteResponse) {
  if (result.status !== "resolved" || !result.target_hash) return false;
  if (result.decision.source === "rules") return !result.chips.find(chip => chip.key === "destination")?.uncertain;
  const destination = result.chips.find(chip => chip.key === "destination");
  return destination?.confidence != null && destination.confidence >= 0.8 && !destination.uncertain;
}

function retarget(response: JevRouteResponse, targetHash: string) {
  const route = parseHash(targetHash);
  return {
    ...response,
    target_hash: targetHash,
    route_tab: route.tab,
    route_rest: route.rest,
    route_query: Object.fromEntries(route.query),
  };
}

function routedAlternative(response: JevRouteResponse, alternative: JevRouteResponse["alternatives"][number]): JevRouteResponse {
  return {
    ...retarget(response, alternative.target_hash),
    destination: alternative.destination,
    summary: alternative.label,
    chips: response.chips.map(chip => chip.key === "destination"
      ? { ...chip, value: alternative.label, confidence: null, uncertain: false, alternatives: [] }
      : chip),
  };
}

export function CommandPalette({ onClose, initialQuery = "" }: CommandPaletteProps) {
  const { data: health } = useAsync(api.health, "health");
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const routing = useRef<AbortController | null>(null);
  const titleId = useId();
  const listId = useId();
  const [query, setQuery] = useState(initialQuery);
  const [review, setReview] = useState(false);
  const [active, setActive] = useState(-1);
  const [search, setSearch] = useState<{ query: string; data: SearchResponse | null } | null>(null);
  const [result, setResult] = useState<JevRouteResponse | null>(null);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const text = query.trim();
  const canSearch = text.length >= 2 && text.length <= 100;
  const hits = search?.query === text ? search.data : null;

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    dialog.showModal();
    inputRef.current?.focus();
    return () => {
      routing.current?.abort();
      dialog.close();
    };
  }, []);

  useEffect(() => {
    if (!canSearch || asking || result) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      api.search(text, 8, controller.signal).then(
        data => { if (!controller.signal.aborted) setSearch({ query: text, data }); },
        () => { if (!controller.signal.aborted) setSearch({ query: text, data: null }); },
      );
    }, 120);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [asking, canSearch, result, text]);

  function open(hash: string, response?: JevRouteResponse) {
    if (!hash.startsWith("#/")) return;
    if (response) {
      try {
        window.sessionStorage.setItem(LATEST_ROUTE_KEY, JSON.stringify(response));
      } catch {
        // Storage can be unavailable. The hash still opens the selected destination.
      }
    }
    onClose();
    window.location.hash = hash;
  }

  function edit(value: string) {
    routing.current?.abort();
    routing.current = null;
    setAsking(false);
    setResult(null);
    setError(null);
    setQuery(value);
    setActive(-1);
  }

  async function ask(value = text) {
    const command = value.trim();
    if (!command || routing.current) return;
    const controller = new AbortController();
    routing.current = controller;
    setQuery(value);
    setActive(-1);
    setAsking(true);
    setError(null);
    setResult(null);
    try {
      const response = await api.jevRoute(command, undefined, controller.signal);
      if (controller.signal.aborted) return;
      if (!review && isConfident(response)) open(response.target_hash, response);
      else setResult(response);
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure);
    } finally {
      if (routing.current === controller) {
        routing.current = null;
        setAsking(false);
      }
    }
  }

  function selectChip(key: string, value: string) {
    if (!result) return;
    if (key === "destination") {
      const alternative = result.alternatives.find(candidate => candidate.value === value && candidate.target_hash);
      if (alternative) open(alternative.target_hash, routedAlternative(result, alternative));
      return;
    }
    if (key === "lens" && result.route_tab === "moneyball" && result.target_hash) {
      const route = parseHash(result.target_hash);
      if (value === "unspecified") route.query.delete("lens");
      else route.query.set("lens", value);
      const hash = href(route.tab, route.rest, Object.fromEntries(route.query));
      setResult({
        ...retarget(result, hash),
        chips: result.chips.map(chip => chip.key === key
          ? { ...chip, value, confidence: null, uncertain: false, alternatives: chip.alternatives.filter(alt => alt.value !== value) }
          : chip),
      });
    }
  }

  const entityOption = (tab: "players" | "teams" | "grounds", id: string, label: string, detail: string): PaletteOption => ({
    id: `${tab}-${id}`, label, detail, select: () => open(href(tab, [id])),
  });

  const options: PaletteOption[] = [];
  let listLabel = "Example questions";
  if (result) {
    listLabel = "Destinations";
    if (result.target_hash) options.push({
      id: "destination",
      label: result.summary,
      action: "Open",
      select: () => open(result.target_hash, result),
    });
    for (const alternative of result.alternatives) {
      if (!alternative.target_hash) continue;
      options.push({
        id: alternative.destination,
        label: alternative.label,
        detail: result.decision.source === "jev" ? fmtProb(alternative.prob, 0) : undefined,
        action: "Open",
        select: () => open(alternative.target_hash, routedAlternative(result, alternative)),
      });
    }
  } else if (!asking && hits) {
    listLabel = "Entity results";
    options.push(
      ...hits.players.map(player => entityOption("players", player.player_id, player.name || player.full_name, "Player")),
      ...(hits.teams ?? []).map(team => entityOption("teams", team, team, "Team")),
      ...hits.grounds.map(ground => entityOption("grounds", ground.venue_canonical, ground.venue_canonical, "Ground")),
    );
  } else if (!asking && !text) {
    options.push(...EXAMPLES.map(example => ({ id: example, label: example, select: () => { void ask(example); } })));
  }

  function onInputKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!options.length) return;
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      const next = active < 0 ? (step === 1 ? 0 : options.length - 1)
        : (active + step + options.length) % options.length;
      setActive(next);
      document.getElementById(`${listId}-${next}`)?.scrollIntoView({ block: "nearest" });
    } else if (event.key === "Enter") {
      const option = options[active] ?? (hits && !result ? options[0] : undefined);
      if (option || result) event.preventDefault();
      option?.select();
    }
  }

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      className="fixed inset-x-0 top-[min(9vh,4rem)] mx-auto max-h-[82dvh] w-[min(calc(100%-1.5rem),42rem)] max-w-none overflow-auto rounded-xl border border-hair bg-paper p-0 text-ink shadow-2xl backdrop:bg-night/65"
      onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={event => { if (event.target === event.currentTarget) onClose(); }}
    >
      <div>
        <header className="flex items-center justify-between gap-3 border-b border-hair bg-chalk px-4 py-2.5 sm:px-5">
          <h2 id={titleId} className="font-editorial text-lg font-semibold">Ask CreaseCheck</h2>
          <button type="button" className="rounded p-1.5 text-muted hover:bg-grid hover:text-ink" onClick={onClose} aria-label="Close command palette">
            <X size={17} aria-hidden="true" />
          </button>
        </header>
        <form className="space-y-2 border-b border-hair p-4 sm:px-5" onSubmit={event => { event.preventDefault(); void ask(); }}>
          <label className="flex min-w-0 items-center gap-2.5 rounded-lg border border-hair bg-chalk px-3 focus-within:border-turf focus-within:ring-2 focus-within:ring-turf/15">
            <Search size={18} aria-hidden="true" className="shrink-0 text-turf" />
            <span className="sr-only">Ask CreaseCheck anything or search players, teams, grounds</span>
            <input
              ref={inputRef}
              role="combobox"
              aria-autocomplete="list"
              aria-expanded={options.length > 0}
              aria-controls={options.length ? listId : undefined}
              aria-activedescendant={options[active] ? `${listId}-${active}` : undefined}
              autoComplete="off"
              placeholder="Ask CreaseCheck anything or search players, teams, grounds…"
              className="min-w-0 flex-1 bg-transparent py-2.5 text-sm outline-none placeholder:text-muted"
              value={query}
              onChange={event => edit(event.target.value)}
              onKeyDown={onInputKeyDown}
            />
          </label>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex items-center gap-1.5 text-xs text-ink-soft">
              <input type="checkbox" disabled={asking} checked={review} onChange={event => setReview(event.target.checked)} className="accent-turf" />
              Review interpretation
            </label>
            <button type="submit" disabled={!text || asking} className="cc-action primary">
              {asking && <LoaderCircle size={14} aria-hidden="true" className="animate-spin motion-reduce:animate-none" />}
              {asking ? "Routing…" : health?.jev_enabled ? "Ask Jev" : "Route query"}
            </button>
          </div>
        </form>
        <div className="space-y-2 p-3 sm:px-5">
          {error != null && <ErrorBanner error={error} compact />}
          {asking && <p role="status" className="px-1 py-1 text-sm text-muted">Interpreting your request…</p>}
          {result && (
            <>
              {result.status === "clarify" && <p role="status" className="px-1 text-sm font-medium text-ink-soft">Choose a destination or refine your question.</p>}
              {result.status === "unsupported" && <p role="status" className="px-1 text-sm font-medium text-ink-soft">Try a different question.</p>}
              <ReadStrip decision={result.decision} chips={result.chips} summary={result.summary} onChipSelect={selectChip} />
            </>
          )}
          {options.length > 0 && (
            <div role="listbox" id={listId} aria-label={listLabel} className="divide-y divide-hair">
              {options.map((option, index) => (
                <button
                  type="button"
                  key={option.id}
                  id={`${listId}-${index}`}
                  role="option"
                  aria-selected={active === index}
                  tabIndex={-1}
                  className={cx("flex w-full items-center gap-2 rounded px-2 py-2 text-left text-sm text-ink hover:bg-grid", active === index && "bg-turf-soft")}
                  onMouseDown={event => event.preventDefault()}
                  onClick={option.select}
                >
                  <span className="min-w-0 flex-1">{option.label}</span>
                  {option.detail && <span className="shrink-0 text-xs text-muted">{option.detail}</span>}
                  {option.action && <span className="inline-flex items-center gap-1 text-xs font-semibold text-turf-strong">{option.action} <ArrowUpRight size={13} aria-hidden="true" /></span>}
                </button>
              ))}
            </div>
          )}
          {!asking && !result && canSearch && !options.length && search?.query === text && (
            <p role="status" className="px-1 py-1 text-xs text-muted">{search.data ? "No matching players, teams or grounds." : "Entity search is temporarily unavailable."}</p>
          )}
        </div>
      </div>
    </dialog>
  );
}
