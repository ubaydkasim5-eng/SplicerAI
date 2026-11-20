"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { BellOff, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { WatchView } from "@/lib/types";

/** Manage one price alert: see what it's watching, stop it. Linked from every alert email. */
export default function AlertPage() {
  const { id } = useParams<{ id: string }>();
  const [watch, setWatch] = useState<WatchView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetch(`/api/watches/${id}`)
      .then(async (r) => (r.ok ? setWatch((await r.json()) as WatchView) : setError("We couldn't find this alert.")))
      .catch(() => setError("The Splicer service is unreachable."));
  }, [id]);

  async function stop() {
    setBusy(true);
    const r = await fetch(`/api/watches/${id}/stop`, { method: "POST" });
    if (r.ok) setWatch((await r.json()) as WatchView);
    else setError("That didn't work. Try again.");
    setBusy(false);
  }

  if (!watch) {
    return (
      <main className="mx-auto max-w-lg p-6 text-sm">
        {error ? <p role="alert">{error}</p> : <Loader2 className="h-5 w-5 animate-spin" aria-label="Loading" />}
      </main>
    );
  }
  return (
    <main className="mx-auto max-w-lg space-y-4 p-6">
      <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Price alert</p>
      <h1 className="font-display text-2xl font-bold">
        {watch.origin} → {watch.destination} on {watch.depart_on}
      </h1>
      <p className="text-sm text-muted-foreground">
        Emails you when a split ticket saves ${watch.min_saving.toFixed(0)} or more. Checked {watch.checks} time
        {watch.checks === 1 ? "" : "s"}, {watch.alerts_sent} alert{watch.alerts_sent === 1 ? "" : "s"} sent
        {watch.last_saving != null ? `; best saving last time: $${watch.last_saving.toFixed(0)}` : ""}.
      </p>
      {watch.active ? (
        <Button variant="outline" onClick={stop} disabled={busy}>
          <BellOff className="h-4 w-4" /> Stop this alert
        </Button>
      ) : (
        <p className="text-sm font-semibold">This alert is off.</p>
      )}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </main>
  );
}
