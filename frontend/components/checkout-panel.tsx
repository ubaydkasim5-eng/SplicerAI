"use client";

import { useRef, useState } from "react";
import { CheckCircle2, Loader2, ShieldCheck, XCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { money } from "@/lib/utils";
import type { CheckoutResult, Itinerary } from "@/lib/types";

function searchDetails(): { checked_bag?: boolean; nationality?: string } {
  if (typeof window === "undefined") return {};
  const q = new URLSearchParams(window.location.search);
  const out: { checked_bag?: boolean; nationality?: string } = {};
  if (q.get("bag") === "1") out.checked_bag = true;
  const n = q.get("nationality");
  if (n && n.length === 2) out.nationality = n.toUpperCase();
  return out;
}

export function CheckoutPanel({
  itinerary,
  passengers,
  sandbox,
  startOpen = false,
  onClose,
}: {
  itinerary: Itinerary;
  passengers: number;
  sandbox: boolean;
  startOpen?: boolean;
  onClose?: () => void;
}) {
  const [open, setOpen] = useState(startOpen);
  const close = () => (onClose ? onClose() : setOpen(false));
  const [protect, setProtect] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<CheckoutResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  // One key per attempt: a double-click or retry of the same attempt can never double-book.
  const attemptKey = useRef<string>("");

  const quote = itinerary.protection_quote;
  const total = itinerary.spliced_price + (protect && quote ? quote.amount : 0);

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const traveller = {
      given_name: String(f.get("given_name") ?? ""),
      family_name: String(f.get("family_name") ?? ""),
      born_on: String(f.get("born_on") ?? ""),
      email: String(f.get("email") ?? ""),
    };
    if (!attemptKey.current) attemptKey.current = crypto.randomUUID();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          leg_offer_ids: itinerary.legs.map((l) => l.id),
          passengers: Array.from({ length: passengers }, () => traveller),
          payment_method: "pm_mock_ok",
          add_protection: protect,
          idempotency_key: attemptKey.current,
          // Same search details as the results, so protection is priced on the same risk.
          ...searchDetails(),
        }),
      });
      const json = await res.json();
      if (!res.ok) {
        attemptKey.current = "";
        setError(typeof json?.detail === "string" ? json.detail : "Check the traveller details and try again.");
      } else {
        setResult(json as CheckoutResult);
        if (json.status !== "confirmed") attemptKey.current = "";
      }
    } catch {
      setError("Could not reach the booking service. You have not been charged.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <Button variant="default" className="w-full" onClick={() => setOpen(true)}>
        Book both flights
      </Button>
    );
  }

  if (!sandbox) {
    return (
      <p className="rounded-2xl bg-muted p-4 text-sm text-muted-foreground">
        Live checkout needs card collection (Stripe Elements) connected first. Booking is enabled on sandbox
        inventory only.
      </p>
    );
  }

  if (result?.status === "confirmed") {
    return (
      <div className="rounded-2xl border border-risk-low/30 bg-risk-low/10 p-4 text-sm">
        <p className="flex items-center gap-2 font-semibold text-risk-low">
          <CheckCircle2 className="h-4 w-4" /> Booked — {money(result.amount_charged, result.currency)} charged
        </p>
        <ul className="mt-2 space-y-1">
          {result.bookings.map((b, i) => (
            <li key={b.offer_id}>
              Flight {i + 1}: confirmation <span className="font-mono font-semibold">{b.booking_reference}</span>
            </li>
          ))}
          {result.protection_policy_id && <li>Protection policy: {result.protection_policy_id}</li>}
        </ul>
        {result.warnings.map((w) => (
          <p key={w} className="mt-2 text-risk-medium">
            {w}
          </p>
        ))}
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="mx-auto max-w-2xl space-y-4">
      <h4 className="font-display text-lg font-semibold">Traveller details</h4>
      <p className="text-xs text-muted-foreground">
        Sandbox booking — no real tickets are issued and no card is charged.
        {passengers > 1 ? ` These details are used for all ${passengers} travellers.` : ""}
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`gn-${itinerary.id}`}>Given name</Label>
          <Input id={`gn-${itinerary.id}`} name="given_name" required maxLength={60} autoComplete="given-name" />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`fn-${itinerary.id}`}>Family name</Label>
          <Input id={`fn-${itinerary.id}`} name="family_name" required maxLength={60} autoComplete="family-name" />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`dob-${itinerary.id}`}>Date of birth</Label>
          <Input id={`dob-${itinerary.id}`} name="born_on" type="date" required autoComplete="bday" />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`em-${itinerary.id}`}>Email</Label>
          <Input id={`em-${itinerary.id}`} name="email" type="email" required autoComplete="email" />
        </div>
      </div>

      {quote && (
        <label className="flex cursor-pointer items-start gap-3 rounded-2xl border bg-card p-4 text-sm">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 accent-[hsl(var(--ink))]"
            checked={protect}
            onChange={(e) => setProtect(e.target.checked)}
          />
          <span>
            <span className="flex items-center gap-1.5 font-medium">
              <ShieldCheck className="h-4 w-4 text-risk-low" /> Missed-connection protection ·{" "}
              {money(quote.amount, quote.currency)}
            </span>
            <span className="text-muted-foreground">
              Covers rebooking if your first flight&apos;s delay makes you miss the second.
            </span>
          </span>
        </label>
      )}

      {result && (
        <p role="alert" className="flex items-start gap-2 text-sm text-destructive">
          <XCircle className="mt-0.5 h-4 w-4 shrink-0" /> {result.message}
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      <div className="flex items-center justify-between gap-3">
        <Button type="button" variant="ghost" size="sm" onClick={close} disabled={busy}>
          Cancel
        </Button>
        <Button type="submit" variant="accent" disabled={busy}>
          {busy && <Loader2 className="h-4 w-4 animate-spin" />}
          {busy ? "Booking both flights…" : `Pay ${money(total, itinerary.currency)}`}
        </Button>
      </div>
    </form>
  );
}
