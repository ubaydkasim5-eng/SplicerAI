"use client";

import { useState } from "react";
import { BellRing, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { WatchView } from "@/lib/types";

/** "Email me when a split ticket on this route saves at least $X." */
export function WatchForm({
  origin,
  destination,
  date,
  passengers,
  checkedBag,
  nationality,
}: {
  origin: string;
  destination: string;
  date: string;
  passengers: number;
  checkedBag?: boolean;
  nationality?: string;
}) {
  const [email, setEmail] = useState("");
  const [minSaving, setMinSaving] = useState(100);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<WatchView | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/watches", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email,
          origin,
          destination,
          departure_date: date,
          min_saving: minSaving,
          passengers,
          checked_bag: !!checkedBag,
          ...(nationality ? { nationality } : {}),
        }),
      });
      const json = await res.json();
      if (!res.ok) setError(typeof json?.detail === "string" ? json.detail : "Check the email address and try again.");
      else setDone(json as WatchView);
    } catch {
      setError("No connection. Try again in a moment.");
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <section className="rounded-3xl border bg-card p-5 text-sm">
        <p className="font-semibold">
          Watching {done.origin} → {done.destination} on {done.depart_on}.
        </p>
        <p className="mt-1 text-muted-foreground">
          We&apos;ll email you when a split ticket saves ${done.min_saving.toFixed(0)} or more.{" "}
          <a href={`/alerts/${done.id}`} className="underline">
            Manage this alert
          </a>
        </p>
      </section>
    );
  }

  return (
    <section aria-labelledby="watch-title" className="rounded-3xl border bg-card p-5">
      <h2 id="watch-title" className="flex items-center gap-2 font-display text-lg font-semibold">
        <BellRing className="h-4 w-4" aria-hidden /> Not booking yet? Watch this route
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">
        Prices move every day. We re-check {origin} → {destination} for {date} and email you when a split ticket beats
        the regular fare by your amount.
      </p>
      <form onSubmit={submit} className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end">
        <label className="flex-1 text-xs font-semibold">
          Email
          <input
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="mt-1 h-10 w-full rounded-xl border bg-background px-3 text-sm font-normal"
          />
        </label>
        <label className="text-xs font-semibold sm:w-40">
          Alert me when I save at least
          <select
            value={minSaving}
            onChange={(e) => setMinSaving(Number(e.target.value))}
            className="mt-1 h-10 w-full rounded-xl border bg-background px-3 text-sm font-normal"
          >
            {[50, 100, 150, 200, 300, 500].map((v) => (
              <option key={v} value={v}>
                ${v}
              </option>
            ))}
          </select>
        </label>
        <Button type="submit" disabled={busy} className="h-10">
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : "Watch route"}
        </Button>
      </form>
      {error && (
        <p role="alert" className="mt-2 text-sm text-destructive">
          {error}
        </p>
      )}
    </section>
  );
}
