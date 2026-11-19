"use client";

import { useEffect, useState } from "react";
import { Clock, ExternalLink, Lightbulb } from "lucide-react";
import { money } from "@/lib/utils";
import type { PriceHint } from "@/lib/types";

const STALE_MINUTES = 30;

function ago(minutes: number) {
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const h = Math.floor(minutes / 60);
  if (h < 48) return `${h} hour${h > 1 ? "s" : ""} ago`;
  return `${Math.floor(h / 24)} days ago`;
}

/** "Prices checked 4 min ago", ticking on the client so it never goes stale on screen. */
export function PricesChecked({ at, bag }: { at: string | null; bag: boolean }) {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  if (!at) return null;
  const minutes = now === null ? null : Math.max(0, Math.floor((now - Date.parse(at)) / 60_000));
  const stale = minutes !== null && minutes >= STALE_MINUTES;
  return (
    <div className="-mb-8 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
      <span className={stale ? "inline-flex items-center gap-1 font-medium text-risk-medium" : "inline-flex items-center gap-1"}>
        <Clock className="h-3.5 w-3.5" aria-hidden />
        Prices checked {minutes === null ? "…" : ago(minutes)}
        {stale && " · search again for current prices"}
      </span>
      <span>{bag ? "All prices include one checked bag per traveller" : "Prices exclude checked bags unless shown"}</span>
    </div>
  );
}

/** Cheaper fares other sites have seen recently: leads to check, never bookable through us. */
export function PriceHints({ hints }: { hints: PriceHint[] }) {
  if (!hints.length) return null;
  return (
    <section aria-labelledby="hints-title" className="rounded-2xl border border-dashed p-4 text-sm sm:p-5">
      <h2 id="hints-title" className="flex items-center gap-2 font-semibold">
        <Lightbulb className="h-4 w-4 text-risk-medium" aria-hidden />
        Seen cheaper elsewhere recently
      </h2>
      <p className="mt-1 text-xs text-muted-foreground">
        Cached prices other travellers found. They may be gone, and aren&apos;t in Splicer&apos;s totals. Prices are per
        traveller, without bags.
      </p>
      <ul className="mt-3 space-y-2">
        {hints.map((h) => (
          <li key={h.label + h.route} className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="font-medium">{h.label}</span>
            <span className="font-mono text-xs text-muted-foreground">{h.route}</span>
            <span className="font-mono font-semibold">{money(h.price, h.currency)}</span>
            {h.live_price != null && (
              <span className="text-xs text-muted-foreground">vs {money(h.live_price, h.currency)} live</span>
            )}
            {h.url && (
              <a
                href={h.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-xs font-semibold underline-offset-2 hover:underline"
              >
                Check on {h.source.replace(" (cached)", "")} <ExternalLink className="h-3 w-3" aria-hidden />
              </a>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
