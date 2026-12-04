import type { ImpactSubResponse } from "../types/api";

export function ImpactSubSkips({ candidates, nameFor }: {
  candidates: ImpactSubResponse["ineligible_candidates"];
  nameFor: (id: string) => string;
}) {
  if (candidates.length === 0) return null;
  return (
    <p className="border-t border-hair pt-2 text-xs text-muted">
      <strong>Skipped reserves:</strong>{" "}
      {candidates.map(({ player_id, reason }) => `${nameFor(player_id)} (${reason.replace(/\.$/, "")})`).join(", ")}
    </p>
  );
}
