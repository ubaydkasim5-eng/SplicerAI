import { ScorePill } from "@/components/score-pill";
import type { RiskAssessment } from "@/lib/types";

/** Safety out of 10: how likely the whole trip is to work. Green = safe, red = risky. */
export function RiskBadge({ risk, className }: { risk: RiskAssessment; className?: string }) {
  return (
    <ScorePill
      name="Safety"
      value={risk.safety}
      tone={risk.safety_tone}
      label={risk.safety_label}
      title={risk.history ? `Based on ${risk.history}` : undefined}
      className={className}
    />
  );
}
