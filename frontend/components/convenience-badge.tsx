import { Armchair } from "lucide-react";
import { cn } from "@/lib/utils";
import type { ConvenienceScore } from "@/lib/types";

const TONE: Record<ConvenienceScore["label"], string> = {
  Easy: "bg-risk-low/10 text-risk-low",
  Manageable: "bg-muted text-foreground",
  Tiring: "bg-risk-medium/10 text-risk-medium",
  Hard: "bg-destructive/10 text-destructive",
};

/** How much hassle the splice adds compared with the regular ticket. Separate from the risk grade. */
export function ConvenienceBadge({ c, className }: { c: ConvenienceScore; className?: string }) {
  return (
    <span
      className={cn("inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold", TONE[c.label], className)}
      title={`How easy this trip is: ${c.score}/100`}
    >
      <Armchair className="h-3 w-3" aria-hidden />
      {c.label}
    </span>
  );
}
