import { useId, type KeyboardEvent, type ReactNode } from "react";
import { ChevronDown, TriangleAlert } from "lucide-react";
import { fmtProb } from "../lib/format";
import type { JevAnswer, JevChip, JevDecision } from "../types/api";
import { cx } from "./ui";

export interface ReadStripProps {
  decision: JevDecision;
  chips: (JevChip & { defaulted?: boolean })[];
  summary?: ReactNode;
  onChipSelect?: (key: string, value: string) => void;
  className?: string;
}

const percent = (probability: number) => fmtProb(probability, 0);
const words = (value: string) => value.replaceAll("_", " ");

function chipValue(value: JevChip["value"]) {
  if (Array.isArray(value)) return value.join(", ");
  if (value == null) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return typeof value === "string" ? words(value) : String(value);
}

function formatConstraint(key: string, value: JevChip["value"]): string | undefined {
  if (key === "nationality" && value === "india") return "India";
  if (key === "nationality" && value === "overseas") return "Overseas";
  if (key === "max_cr" && (typeof value === "number" || typeof value === "string")) return `Max price: ₹${value} Cr`;
}

function closeDisclosureOnEscape(event: KeyboardEvent<HTMLDetailsElement>) {
  if (event.key !== "Escape" || !event.currentTarget.open) return;
  event.preventDefault();
  event.stopPropagation();
  event.currentTarget.open = false;
  event.currentTarget.querySelector("summary")?.focus();
}

function InspectorAnswer({ answer }: { answer: JevAnswer }) {
  if (answer.type === "noul") {
    return <li className="text-ink-soft"><span className="num font-semibold text-turf-strong">{percent(answer.noul)}</span> likely · {answer.label}</li>;
  }

  if (answer.type === "score") {
    return (
      <li>
        <div className="font-semibold text-ink">{answer.label}</div>
        <div className="mt-1 text-ink-soft">Score <span className="num">{answer.score}</span> · <span className="num">{percent(answer.confidence)}</span> confidence</div>
      </li>
    );
  }

  const probabilities = Object.entries(answer.probabilities).sort((a, b) => b[1] - a[1]);
  return (
    <li>
      <div className="font-semibold text-ink">{answer.label}</div>
      <div className="mt-1 text-ink-soft">Selected <strong>{words(answer.choice)}</strong> · <span className="num">{percent(answer.confidence)}</span> confidence</div>
      <ul aria-label={`${answer.label} probabilities`} className="mt-2 grid gap-1.5">
        {probabilities.map(([option, probability]) => (
          <li key={option} className="grid grid-cols-[minmax(0,1fr)_minmax(2rem,2fr)_4ch] items-center gap-2">
            <span className={cx("break-words", option === answer.choice && "font-semibold text-ink")}>{words(option)}</span>
            <span aria-hidden="true" className="h-1.5 overflow-hidden rounded-full bg-grid">
              <span className={cx("block h-full rounded-full", option === answer.choice ? "bg-turf" : "bg-muted")} style={{ width: percent(probability) }} />
            </span>
            <span className="num text-right">{percent(probability)}</span>
          </li>
        ))}
      </ul>
    </li>
  );
}

export function JevInspector({ decision }: { decision: JevDecision }) {
  return (
    <details className="group border-t border-hair pt-2" onKeyDown={closeDisclosureOnEscape}>
      <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 rounded text-xs font-semibold text-turf-strong [&::-webkit-details-marker]:hidden">
        <ChevronDown size={13} aria-hidden="true" className="transition-transform group-open:rotate-180 motion-reduce:transition-none" />
        How was this interpreted?
      </summary>
      {decision.source === "jev" && decision.answers.length > 0 ? (
        <ul className="mt-2 grid gap-3 text-xs text-muted">
          {decision.answers.map(answer => <InspectorAnswer key={answer.name} answer={answer} />)}
        </ul>
      ) : (
        <p className="mt-2 text-xs text-muted">{words(decision.reason)}</p>
      )}
    </details>
  );
}

export function ReadStrip({ decision, chips, summary, onChipSelect, className }: ReadStripProps) {
  const group = useId();
  const isJev = decision.source === "jev";
  const model = decision.model_returned ?? decision.model_requested;
  const meta = isJev
    ? decision.cache_hit ? `Cached Jev decision (${model})`
      : `Jev (${model}) · ${decision.question_count} questions · 1 request · ${Math.round(decision.elapsed_ms)} ms`
    : decision.reason === "precomputed_claim" ? "Verified archive reading" : "Rules parser";

  return (
    <section aria-label="Read as" className={cx("surface-strip space-y-2 p-3", className)}>
      <div className="flex flex-wrap items-start gap-1.5">
        <span className="mr-1 py-1 font-mono text-xs font-semibold uppercase tracking-wider text-muted">Read as</span>
        {chips.map(chip => {
          const tone = chip.uncertain ? "border-dashed border-amber bg-amber-soft text-amber" : "border-hair bg-paper text-ink-soft";
          const chipClass = cx("inline-flex max-w-full items-baseline gap-x-1 rounded-md border px-2 py-1 text-left text-xs", tone);
          const constraint = formatConstraint(chip.key, chip.value);
          const content = (
            <>
              {chip.uncertain && <TriangleAlert size={13} role="img" aria-label="Uncertain" className="shrink-0 self-center" />}
              <span className="min-w-0 break-words">
                {constraint ? <strong>{constraint}</strong> : <>{chip.label}: <strong>{chipValue(chip.value)}</strong></>}
                {chip.defaulted && " (default)"}
              </span>
              {isJev && chip.confidence != null && <span className="num shrink-0">{percent(chip.confidence)}</span>}
            </>
          );
          if (!chip.alternatives.length) return <span key={chip.key} className={chipClass}>{content}</span>;

          return (
            <details key={chip.key} name={group} className="group/chip max-w-full" onKeyDown={closeDisclosureOnEscape}>
              <summary className={cx(chipClass, "cursor-pointer list-none [&::-webkit-details-marker]:hidden")}>
                {content}
                <ChevronDown size={12} aria-hidden="true" className="shrink-0 self-center group-open/chip:rotate-180" />
              </summary>
              <ul aria-label={`Alternatives for ${chip.label}`} className="mt-1 min-w-40 divide-y divide-hair rounded-md border border-hair bg-paper p-1 text-xs">
                {chip.alternatives.map(alt => (
                  <li key={alt.value}>
                    {onChipSelect ? (
                      <button type="button" className="flex w-full justify-between gap-3 rounded px-2 py-1.5 text-left hover:bg-grid" onClick={event => {
                        const disclosure = event.currentTarget.closest("details");
                        if (disclosure) {
                          disclosure.open = false;
                          disclosure.querySelector("summary")?.focus();
                        }
                        onChipSelect(chip.key, alt.value);
                      }}>
                        <span>{formatConstraint(chip.key, alt.value) ?? alt.label}</span>
                        {isJev && <span className="num text-muted">{percent(alt.prob)}</span>}
                      </button>
                    ) : (
                      <div className="flex justify-between gap-3 px-2 py-1.5">
                        <span>{formatConstraint(chip.key, alt.value) ?? alt.label}</span>
                        {isJev && <span className="num text-muted">{percent(alt.prob)}</span>}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </details>
          );
        })}
      </div>
      {summary != null && <div className="text-sm font-medium text-ink">{summary}</div>}
      <p className="num break-words text-xs text-muted">{meta}</p>
      <JevInspector decision={decision} />
    </section>
  );
}
