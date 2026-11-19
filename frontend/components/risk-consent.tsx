"use client";

import { AlertTriangle } from "lucide-react";
import { cn } from "@/lib/utils";

/** What the traveller takes on with separate tickets, in plain words. */
export const RISK_TERMS =
  "If a delay or anything else makes me miss a flight on another ticket, that is my responsibility. " +
  "Airlines will not rebook me or refund me, and a missed flight can cancel the rest of that ticket, " +
  "including my flight home. Splicer cannot help with missed connections.";

/** Tick-box the traveller must accept before any booking link appears. */
export function RiskConsent({
  checked,
  onChange,
  dark,
  id,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  dark?: boolean;
  id: string;
}) {
  return (
    <label
      htmlFor={id}
      className={cn(
        "flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 text-xs leading-relaxed",
        dark ? "border-white/15 bg-white/5 text-white/80" : "border-risk-medium/30 bg-risk-medium/5 text-foreground/80",
      )}
    >
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="mt-0.5 h-4 w-4 shrink-0 accent-[hsl(var(--brand))]"
      />
      <span>
        <span className={cn("font-semibold", dark ? "text-white" : "text-foreground")}>I understand the risk. </span>
        {RISK_TERMS}
      </span>
    </label>
  );
}

/** The always-visible version, shown once above results: one line, details on demand. */
export function RiskNotice() {
  return (
    <details className="group rounded-2xl border border-risk-medium/30 bg-risk-medium/5 px-4 py-3 text-sm">
      <summary className="flex cursor-pointer list-none items-center gap-2 font-medium">
        <AlertTriangle className="h-4 w-4 shrink-0 text-risk-medium" aria-hidden />
        <span>
          Splits use separate tickets, so a missed connection is your risk.{" "}
          <span className="text-muted-foreground underline underline-offset-2 group-open:hidden">What this means</span>
        </span>
      </summary>
      <p className="mt-2 text-muted-foreground">
        If a delay makes you miss a flight on another ticket, no airline has to rebook or refund you, and missing a
        flight can cancel the rest of that ticket, including your flight home. Splicer can&apos;t help with missed
        connections yet. Leave the full time shown between flights, travel with carry-on where you can, and consider
        travel insurance that covers missed connections.
      </p>
    </details>
  );
}
