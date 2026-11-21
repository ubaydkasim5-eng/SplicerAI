"use client";

import { useState } from "react";
import { BadgePercent, ExternalLink, Loader2, Store } from "lucide-react";
import { cn, money } from "@/lib/utils";
import type { FlightOffer, SellerCheck as Check } from "@/lib/types";

/**
 * "Compare every seller": the same flights, priced by the airline and every travel agency
 * that sells them. Asked only on click (one request per ticket), because agencies often
 * sell the identical ticket for less than the price a search shows.
 */
export function SellerCheck({
  tickets,
  className,
}: {
  /** One entry per ticket to price: label shown above its sellers. */
  tickets: { label: string; offerId: string; flight?: FlightOffer }[];
  className?: string;
}) {
  const [state, setState] = useState<"idle" | "loading" | "done" | "error">("idle");
  const [checks, setChecks] = useState<Check[]>([]);

  async function run() {
    setState("loading");
    try {
      const res = await fetch("/api/sellers", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ offer_ids: tickets.map((t) => t.offerId) }),
      });
      if (!res.ok) throw new Error(String(res.status));
      setChecks((await res.json()) as Check[]);
      setState("done");
    } catch {
      setState("error");
    }
  }

  const saving = checks.reduce((n, c) => n + (c.saving || 0), 0);
  const currency = checks[0]?.currency ?? "USD";

  return (
    <section className={cn("rounded-2xl border bg-card p-4", className)} aria-label="Compare sellers">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">
            <Store className="h-4 w-4 text-brand" aria-hidden /> Same flights, cheaper seller?
          </h3>
          <p className="text-xs text-muted-foreground">
            {state === "done"
              ? saving >= 1
                ? null
                : "No seller beats the price we found, so book with whoever you trust most."
              : `Travel agencies often sell the exact same ${tickets.length > 1 ? "tickets" : "ticket"} for less. We check every seller live.`}
          </p>
        </div>
        {state !== "done" && (
          <button
            type="button"
            onClick={run}
            disabled={state === "loading"}
            className="inline-flex items-center gap-1.5 rounded-xl bg-ink px-3.5 py-2 text-sm font-semibold text-brand transition-opacity hover:opacity-90 disabled:opacity-60"
          >
            {state === "loading" ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : <BadgePercent className="h-4 w-4" aria-hidden />}
            {state === "loading" ? "Checking sellers…" : "Compare every seller"}
          </button>
        )}
      </div>

      {state === "error" && (
        <p className="mt-2 text-xs font-medium text-destructive">Couldn&apos;t reach the sellers just now. Try again in a moment.</p>
      )}

      {state === "done" && saving >= 1 && (
        <p className="mt-2 rounded-xl bg-risk-low/10 px-3 py-2 text-sm font-semibold text-risk-low">
          Save another {money(saving, currency)} by booking with the cheapest seller{checks.length > 1 ? "s" : ""} below.
        </p>
      )}

      {state === "done" && (
        <div className={cn("mt-3 grid gap-3", tickets.length > 1 && "sm:grid-cols-2")}>
          {checks.map((c, i) => (
            <div key={c.offer_id} className="space-y-1.5">
              {tickets.length > 1 && (
                <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted-foreground">{tickets[i]?.label}</p>
              )}
              {c.expired || (!c.sellers.length && c.message) ? (
                <p className="text-xs text-muted-foreground">{c.message ?? "Search again to check sellers."}</p>
              ) : (
                <ul className="divide-y rounded-xl border">
                  {c.sellers.slice(0, 6).map((s) => {
                    const diff = s.price != null && c.search_price != null ? s.price - c.search_price : null;
                    const cheapest = c.cheapest?.url === s.url && c.cheapest?.name === s.name;
                    return (
                      <li key={`${s.name}-${s.url}`} className={cn("flex items-center gap-3 px-3 py-2", cheapest && "bg-brand/10")}>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium">{s.name}</span>
                          <span className="block text-[11px] text-muted-foreground">
                            {s.kind === "airline" ? "Airline" : "Travel agency"}
                            {s.fare_name ? ` · ${s.fare_name}` : ""}
                            {!s.exact ? " · pick the same flights" : ""}
                          </span>
                        </span>
                        <span className="text-right">
                          <span className="block font-mono text-sm font-semibold tabular-nums">
                            {s.price != null ? money(s.price, s.currency) : "See price"}
                          </span>
                          {diff != null && Math.abs(diff) >= 1 && (
                            <span className={cn("block text-[11px] font-semibold", diff < 0 ? "text-risk-low" : "text-muted-foreground")}>
                              {diff < 0 ? `${money(-diff, s.currency)} less` : `${money(diff, s.currency)} more`}
                            </span>
                          )}
                        </span>
                        <a
                          href={s.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className={cn(
                            "inline-flex shrink-0 items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-colors",
                            cheapest ? "bg-cta text-ink hover:brightness-110" : "border hover:bg-muted",
                          )}
                        >
                          Book <ExternalLink className="h-3 w-3" aria-hidden />
                        </a>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          ))}
        </div>
      )}

      {state === "done" && (
        <p className="mt-2 text-[11px] text-muted-foreground">
          Seller prices are checked now but can change; confirm the flights, bags and final price on the seller&apos;s page.
        </p>
      )}
    </section>
  );
}
