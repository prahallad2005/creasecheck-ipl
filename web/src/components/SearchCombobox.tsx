import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { LoaderCircle, MapPin, Search, Shield, User, X } from "lucide-react";
import { api } from "../lib/api";
import { fmtInt } from "../lib/format";
import { useClickOutside, useDebounced } from "../lib/hooks";
import type { SearchGround, SearchPlayer } from "../types/api";
import { cx } from "./ui";

export type SearchHit = { kind: "player"; player: SearchPlayer } | { kind: "team"; team: string } | { kind: "ground"; ground: SearchGround };
type SearchKind = "players" | "teams" | "grounds";

const GROUP_LABEL: Record<SearchHit["kind"], string> = { player: "Players", team: "Teams", ground: "Grounds" };
const hitKey = (h: SearchHit) => (h.kind === "player" ? `p-${h.player.player_id}` : h.kind === "team" ? `t-${h.team}` : `g-${h.ground.venue_canonical}`);

interface Props {
  placeholder: string;
  /** Result groups to show, in this order. */
  include?: SearchKind[];
  onSelect: (hit: SearchHit) => void;
  /** Shown as a chip when a value is selected (picker mode). */
  selectedLabel?: string | null;
  onClear?: () => void;
  /** Keep the typed text after selecting (global search clears instead). */
  variant?: "global" | "picker";
  inputRef?: React.RefObject<HTMLInputElement | null>;
  autoFocus?: boolean;
}

/**
 * Debounced, keyboard-driven typeahead over `/api/search`.
 * Used by the top-bar global search and by the Matchup Lab pickers, so arrow keys,
 * Enter and Escape behave the same everywhere.
 */
export function SearchCombobox({ placeholder, include = ["players", "grounds"], onSelect, selectedLabel, onClear, variant = "picker", inputRef, autoFocus }: Props) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [active, setActive] = useState(0);
  const debounced = useDebounced(q.trim(), 200);
  const wrapRef = useRef<HTMLDivElement>(null);
  const localRef = useRef<HTMLInputElement>(null);
  const ref = inputRef ?? localRef;
  const listId = useId();
  const showDropdown = open && q.trim().length >= 2;
  const includeKey = include.join(",");

  useClickOutside(wrapRef, useCallback(() => setOpen(false), []));

  useEffect(() => {
    if (debounced.length < 2) {
      setHits([]);
      setLoading(false);
      setFailed(false);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    api
      .search(debounced, 12, ctrl.signal)
      .then((r) => {
        const inc = includeKey.split(",");
        const next: SearchHit[] = [
          ...inc.flatMap((k): SearchHit[] =>
            k === "players"
              ? r.players.map((p) => ({ kind: "player", player: p }))
              : k === "teams"
                ? (r.teams ?? []).map((t) => ({ kind: "team", team: t }))
                : k === "grounds"
                  ? r.grounds.map((g) => ({ kind: "ground", ground: g }))
                  : [],
          ),
        ];
        setHits(next);
        setActive(0);
        setFailed(false);
        setLoading(false);
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted || (e instanceof DOMException && e.name === "AbortError")) return;
        setHits([]);
        setFailed(true);
        setLoading(false);
      });
    return () => ctrl.abort();
  }, [debounced, includeKey]);

  const choose = (hit: SearchHit) => {
    onSelect(hit);
    setOpen(false);
    setQ("");
    if (variant === "global") ref.current?.blur();
  };

  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      const next = Math.min(active + 1, Math.max(hits.length - 1, 0));
      setActive(next);
      document.getElementById(listId + "-" + next)?.scrollIntoView({ block: "nearest" });
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      const next = Math.max(active - 1, 0);
      setActive(next);
      document.getElementById(listId + "-" + next)?.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") {
      if (showDropdown && hits[active]) {
        e.preventDefault();
        choose(hits[active]);
      }
    } else if (e.key === "Escape") {
      setOpen(false);
      ref.current?.blur();
    }
  };

  if (selectedLabel && variant === "picker") {
    return (
      <div className="flex h-9 items-center justify-between gap-2 rounded-lg border border-turf/40 bg-turf-soft/40 px-2.5 text-[13px]">
        <span className="flex min-w-0 items-center gap-1.5 font-semibold text-ink">
          <User size={14} className="shrink-0 text-turf" />
          <span className="truncate">{selectedLabel}</span>
        </span>
        <button onClick={onClear} className="rounded p-0.5 text-muted hover:bg-white hover:text-ink" aria-label="Clear selection">
          <X size={14} />
        </button>
      </div>
    );
  }

  return (
    <div ref={wrapRef} className={cx("relative w-full", variant === "global" && "global-search")}>
      <div
        className={cx(
          "relative flex items-center gap-2 rounded-lg border bg-white px-2.5 transition",
          variant === "global" ? "h-9 border-hair shadow-[inset_0_1px_2px_#172f2310] hover:border-turf/40 focus-within:border-turf focus-within:ring-2 focus-within:ring-turf/15" : "h-9 border-hair focus-within:border-turf focus-within:ring-2 focus-within:ring-turf/15",
        )}
      >
        <Search size={15} className="shrink-0 text-muted" />
        {variant === "global" && !q && <span aria-hidden="true" className="pointer-events-none absolute left-8 text-[13px] text-muted sm:hidden">Search</span>}
        <input
          ref={ref}
          value={q}
          autoFocus={autoFocus}
          onChange={(e) => {
            setQ(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={onKey}
          placeholder={placeholder}
          className="min-w-0 flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-slate-400"
          role="combobox"
          aria-label={placeholder}
          aria-activedescendant={showDropdown && hits[active] ? listId + "-" + active : undefined}
          aria-expanded={showDropdown}
          aria-controls={listId}
          aria-autocomplete="list"
        />
        {loading && <LoaderCircle size={14} className="shrink-0 animate-spin text-muted" />}
        {variant === "global" && !loading && (
          <kbd className="hidden shrink-0 rounded border border-hair bg-chalk px-1.5 py-0.5 font-mono text-[10px] text-muted md:inline">{/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘ K" : "Ctrl K"}</kbd>
        )}
      </div>

      {showDropdown && (
        <div id={listId} role="listbox" className="absolute left-0 right-0 top-full z-50 mt-1.5 max-h-[min(60dvh,420px)] overflow-auto rounded-xl border border-hair bg-white p-1.5 shadow-[0_16px_40px_-16px_rgba(15,23,42,0.35)]">
          {failed && <div className="px-3 py-3 text-[13px] text-amber">Search is unavailable while the API starts up.</div>}
          {!failed && !loading && hits.length === 0 && debounced.length >= 2 && <div className="px-3 py-3 text-[13px] text-muted">No {include.join(", ").replace(/, ([^,]*)$/, " or $1")} match “{debounced}”.</div>}
          {hits.map((h, i) => {
            const isActive = i === active;
            const firstOfGroup = i === 0 || hits[i - 1].kind !== h.kind;
            return (
              <div key={hitKey(h)}>
                {firstOfGroup && <div className="px-2.5 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">{GROUP_LABEL[h.kind]}</div>}
                <button
                  id={listId + "-" + i}
                  role="option"
                  aria-selected={isActive}
                  onMouseEnter={() => setActive(i)}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => choose(h)}
                  className={cx("flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left", isActive ? "bg-turf-soft/75 shadow-[inset_2px_0_0_#0f766e]" : "hover:bg-chalk")}
                >
                  {h.kind === "player" ? (
                    <>
                      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-ink text-[11px] font-bold text-white">
                        {initials(h.player.display_name || h.player.full_name || h.player.name)}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px] font-semibold text-ink">{h.player.display_name || h.player.full_name || h.player.name}</span>
                        <span className="block truncate text-[11px] text-muted">
                          {[h.player.batting_hand !== "Unknown" ? h.player.batting_hand : null, h.player.bowling_type !== "Unknown" ? h.player.bowling_type : null].filter(Boolean).join(" · ") || "IPL player"}
                        </span>
                      </span>
                      <span className="num shrink-0 text-right text-[11px] text-muted">
                        {fmtInt(h.player.total_runs)} r · {fmtInt(h.player.total_wickets)} w
                      </span>
                    </>
                  ) : h.kind === "team" ? (
                    <>
                      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-amber-soft text-amber">
                        <Shield size={14} />
                      </span>
                      <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-ink">{h.team}</span>
                      <span className="shrink-0 text-[11px] text-muted">Franchise</span>
                    </>
                  ) : (
                    <>
                      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-turf-soft text-turf">
                        <MapPin size={14} />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px] font-semibold text-ink">{h.ground.venue_canonical}</span>
                        {h.ground.city && <span className="block truncate text-[11px] text-muted">{h.ground.city}</span>}
                      </span>
                      <span className="num shrink-0 text-[11px] text-muted">{fmtInt(h.ground.matches)} matches</span>
                    </>
                  )}
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function initials(name: string): string {
  const parts = name.replace(/[^A-Za-z ]/g, " ").split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}
