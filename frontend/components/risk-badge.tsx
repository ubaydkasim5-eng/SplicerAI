import { cn } from "@/lib/utils";
import type { RiskLevel } from "@/lib/types";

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

export function RiskBadge({ level, score, className }: { level: RiskLevel; score?: number; className?: string }) {
  const s = STYLES[level];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold",
        s.bg,
        s.text,
        className,
      )}
    >
      <span className={cn("h-2 w-2 rounded-full", s.dot)} aria-hidden />
      {s.label}
      {score !== undefined && <span className="font-normal opacity-80">· {score}/100</span>}
    </span>
  );
}
