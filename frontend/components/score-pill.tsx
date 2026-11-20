import { cn } from "@/lib/utils";
import type { Tone } from "@/lib/types";

/** Green is good, red is bad: the same four colours for every 0-10 rating on the site. */
export const TONE: Record<Tone, { pill: string; bar: string }> = {
  green: { pill: "border-green-600/30 bg-green-600/10 text-green-700", bar: "bg-green-600" },
  lime: { pill: "border-lime-600/30 bg-lime-500/10 text-lime-700", bar: "bg-lime-500" },
  amber: { pill: "border-amber-500/40 bg-amber-400/15 text-amber-700", bar: "bg-amber-500" },
  red: { pill: "border-red-600/30 bg-red-600/10 text-red-700", bar: "bg-red-600" },
};

/** "Safety 8.6/10 · Very likely to work", with a ten-step meter. */
export function ScorePill({
  name,
  value,
  tone,
  label,
  title,
  compact,
  className,
}: {
  name: string;
  value: number;
  tone: Tone;
  label: string;
  title?: string;
  /** List rows: just the name and number, still coloured. */
  compact?: boolean;
  className?: string;
}) {
  const t = TONE[tone];
  const filled = Math.round(value);
  if (compact) {
    return (
      <span
        title={`${name} ${value.toFixed(1)}/10: ${label}`}
        className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold", t.pill, className)}
      >
        <span className={cn("h-1.5 w-1.5 rounded-full", t.bar)} aria-hidden />
        {name} {value.toFixed(1)}
      </span>
    );
  }
  return (
    <span
      title={title}
      aria-label={`${name} ${value.toFixed(1)} out of 10: ${label}`}
      className={cn("inline-flex items-center gap-2 rounded-full border px-2.5 py-1 text-xs", t.pill, className)}
    >
      <span className="font-semibold">{name}</span>
      <span className="flex gap-[2px]" aria-hidden>
        {Array.from({ length: 10 }, (_, i) => (
          <span key={i} className={cn("h-2.5 w-1 rounded-sm", i < filled ? t.bar : "bg-current opacity-15")} />
        ))}
      </span>
      <span className="font-mono font-bold tabular-nums">{value.toFixed(1)}</span>
      <span className="font-normal opacity-90">{label}</span>
    </span>
  );
}
