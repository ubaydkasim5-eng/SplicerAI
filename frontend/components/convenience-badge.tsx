import { ScorePill } from "@/components/score-pill";
import type { ConvenienceScore } from "@/lib/types";

/** Ease out of 10: how much hassle the splice adds compared with the regular ticket. */
export function ConvenienceBadge({ c, className }: { c: ConvenienceScore; className?: string }) {
  return (
    <ScorePill
      name="Ease"
      value={c.ease}
      tone={c.ease_tone}
      label={c.label}
      title="How easy this trip is compared with the regular ticket"
      className={className}
    />
  );
}
