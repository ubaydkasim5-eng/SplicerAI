import { cn } from "@/lib/utils";
import type { RiskAssessment, RiskLevel } from "@/lib/types";

const STYLES: Record<RiskLevel, { label: string; text: string; bg: string; dot: string }> = {
  low: { label: "Low risk", text: "text-risk-low", bg: "bg-risk-low/10 border-risk-low/30", dot: "bg-risk-low" },
  medium: {
    label: "Medium risk",
    text: "text-risk-medium",
    bg: "bg-risk-medium/10 border-risk-medium/30",
    dot: "bg-risk-medium",
  },
  high: { label: "High risk", text: "text-risk-high", bg: "bg-risk-high/10 border-risk-high/30", dot: "bg-risk-high" },
};

function missText(p: number) {
  if (p < 0.01) return "missed <1% of the time";
  return `missed ~${Math.round(p * 100)}% of the time`;
}

const GRADE_LABEL: Record<NonNullable<RiskAssessment["grade"]>, string> = {
  A: "Very likely to work",
  B: "Likely to work",
  C: "Some risk",
  D: "Risky",
};

export function RiskBadge({
  level,
  grade,
  score,
  miss,
  history,
  className,
}: {
  level: RiskLevel;
  /** Whole-trip grade: when present it replaces the score and miss chance on the badge. */
  grade?: RiskAssessment["grade"];
  score?: number;
  /** History-based miss chance: shown instead of the score when we have it. */
  miss?: number | null;
  history?: string | null;
  className?: string;
}) {
  const s = STYLES[level];
  return (
    <span
      title={history ? `Based on ${history}` : undefined}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold",
        s.bg,
        s.text,
        className,
      )}
    >
      <span className={cn("h-2 w-2 rounded-full", s.dot)} aria-hidden />
      {grade ? (
        <>
          Grade {grade}
          <span className="font-normal opacity-80">· {GRADE_LABEL[grade]}</span>
        </>
      ) : (
        s.label
      )}
      {grade ? null : miss != null ? (
        <span className="font-normal opacity-80">· {missText(miss)}</span>
      ) : (
        score !== undefined && <span className="font-normal opacity-80">· {score}/100</span>
      )}
    </span>
  );
}
