"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { CheckCircle2, Circle, Gift, Loader2, PlaneLanding } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { TripOutcome, TripStepName, TripView } from "@/lib/types";

const OUTCOME_CHOICES: { value: TripOutcome; label: string }[] = [
  { value: "completed", label: "Yes, I made ticket 2" },
  { value: "missed_connection", label: "No, I missed ticket 2" },
  { value: "ticket1_cancelled", label: "Ticket 1 was cancelled" },
  { value: "ticket2_cancelled", label: "Ticket 2 was cancelled" },
  { value: "other", label: "Something else happened" },
];

function clock(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function when(iso: string) {
  return new Date(iso).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

/** The traveller's private trip page: tap each transfer step as it happens, then say how it went. */
export default function TripPage() {
  const { id } = useParams<{ id: string }>();
  const [trip, setTrip] = useState<TripView | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const res = await fetch(`/api/trips/${id}`);
    if (!res.ok) {
      setError("We couldn't find this trip. Check the link.");
      return;
    }
    setTrip((await res.json()) as TripView);
  }, [id]);

  useEffect(() => {
    load().catch(() => setError("The Splicer service is unreachable."));
  }, [load]);

  async function post(path: string, body: object, key: string) {
    setBusy(key);
    setError(null);
    try {
      const res = await fetch(`/api/trips/${id}/${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const json = await res.json();
      if (!res.ok) setError(typeof json?.detail === "string" ? json.detail : "That didn't work. Try again.");
      else setTrip(json as TripView);
    } catch {
      setError("No connection. Try again in a moment.");
    } finally {
      setBusy(null);
    }
  }

  if (!trip) {
    return (
      <main className="mx-auto max-w-lg p-6 text-sm">
        {error ? <p role="alert">{error}</p> : <Loader2 className="h-5 w-5 animate-spin" aria-label="Loading" />}
      </main>
    );
  }

  const [l1, l2] = [trip.legs[0], trip.legs[trip.legs.length - 1]];
  const done = trip.steps.filter((s) => s.at).length;
  const next = trip.steps.find((s) => !s.at);

  return (
    <main className="mx-auto max-w-lg space-y-6 p-6">
      <header className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Your Splicer trip</p>
        <h1 className="font-display text-2xl font-bold">
          {trip.origin} → {trip.hub} → {trip.destination}
        </h1>
        <p className="text-sm text-muted-foreground">
          Ticket 1 {l1.flight_number} lands {when(l1.arrives_at)} · Ticket 2 {l2.flight_number} leaves {when(l2.departs_at)}
          {trip.grade ? ` · Grade ${trip.grade}` : ""}
        </p>
      </header>

      <section className="space-y-3 rounded-2xl border p-4">
        <div className="flex items-center gap-2">
          <PlaneLanding className="h-4 w-4" aria-hidden />
          <h2 className="font-semibold">Check in during your transfer in {trip.hub}</h2>
        </div>
        <p className="text-sm text-muted-foreground">
          Tap each step as you finish it. Your times show other travellers how long this transfer really takes, and
          keep everyone&apos;s risk grades honest.
        </p>
        <ol className="space-y-2">
          {trip.steps.map((s) => (
            <li key={s.step} className="flex items-center justify-between gap-3 rounded-xl bg-muted/60 px-3 py-2.5">
              <span className="flex items-center gap-2 text-sm font-medium">
                {s.at ? (
                  <CheckCircle2 className="h-4 w-4 text-green-600" aria-hidden />
                ) : (
                  <Circle className="h-4 w-4 text-muted-foreground" aria-hidden />
                )}
                {s.label}
              </span>
              {s.at ? (
                <span className="text-sm tabular-nums text-muted-foreground">{clock(s.at)}</span>
              ) : (
                <Button
                  size="sm"
                  variant={next?.step === s.step ? "accent" : "outline"}
                  disabled={busy !== null}
                  onClick={() => post("steps", { step: s.step as TripStepName }, s.step)}
                >
                  {busy === s.step ? <Loader2 className="h-4 w-4 animate-spin" /> : "Done"}
                </Button>
              )}
            </li>
          ))}
        </ol>
        <p className="flex items-center gap-2 text-sm">
          <Gift className="h-4 w-4" aria-hidden />
          {trip.credit > 0
            ? `You earned $${trip.credit.toFixed(2)} Splicer credit. Thank you!`
            : `Record ${trip.credit_needs_steps} steps to earn $${trip.credit_available.toFixed(2)} Splicer credit (${done}/${trip.credit_needs_steps}).`}
        </p>
      </section>

      {(trip.ask_outcome || trip.outcome_source === "traveller") && (
        <section className="space-y-3 rounded-2xl border p-4">
          <h2 className="font-semibold">Did you make your connection?</h2>
          {trip.outcome_source === "traveller" ? (
            <p className="text-sm text-muted-foreground">
              Thanks, we recorded: {OUTCOME_CHOICES.find((c) => c.value === trip.outcome)?.label ?? trip.outcome}.
            </p>
          ) : (
            <div className="grid gap-2">
              {OUTCOME_CHOICES.map((c) => (
                <Button
                  key={c.value}
                  variant="outline"
                  disabled={busy !== null}
                  onClick={() => post("outcome", { outcome: c.value }, c.value)}
                >
                  {busy === c.value ? <Loader2 className="h-4 w-4 animate-spin" /> : c.label}
                </Button>
              ))}
            </div>
          )}
        </section>
      )}

      {error && (
        <p role="alert" className="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}
    </main>
  );
}
