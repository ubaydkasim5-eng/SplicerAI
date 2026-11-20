"use client";

import { useRef, useState } from "react";
import { ExternalLink, Loader2, Lock, Unlock } from "lucide-react";
import { RiskConsent } from "@/components/risk-consent";
import { Button } from "@/components/ui/button";
import { money } from "@/lib/utils";
import type { Itinerary, UnlockResult } from "@/lib/types";

/** Same search details as the results page, so the trip knows the traveller's passport lane. */
function searchDetails(): { checked_bag?: boolean; nationality?: string } {
  if (typeof window === "undefined") return {};
  const q = new URLSearchParams(window.location.search);
  const out: { checked_bag?: boolean; nationality?: string } = {};
  if (q.get("bag") === "1") out.checked_bag = true;
  const n = q.get("nationality");
  if (n && n.length === 2) out.nationality = n.toUpperCase();
  return out;
}

/** Launch lever: pay the flat fee, get a booking link for each ticket. */
export function UnlockPanel({
  itinerary,
  searchId,
  sandbox,
}: {
  itinerary: Itinerary;
  searchId?: string | null;
  sandbox: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [agreed, setAgreed] = useState(false);
  const [result, setResult] = useState<UnlockResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const attemptKey = useRef<string>("");

  async function unlock() {
    if (!attemptKey.current) attemptKey.current = crypto.randomUUID();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          leg_offer_ids: itinerary.legs.map((l) => l.id),
          // TODO: collect a real card with Stripe Elements; the mock gateway accepts any token.
          payment_method: "pm_mock_ok",
          search_id: searchId ?? undefined,
          idempotency_key: attemptKey.current,
          ...searchDetails(),
          ...(email.trim() ? { email: email.trim() } : {}),
        }),
      });
      const json = await res.json();
      if (!res.ok) {
        attemptKey.current = "";
        setError(typeof json?.detail === "string" ? json.detail : "Could not unlock this route. Search again.");
      } else if (json.status !== "unlocked") {
        attemptKey.current = "";
        setError(json.message);
      } else {
        setResult(json as UnlockResult);
      }
    } catch {
      setError("The routing engine is unreachable.");
    } finally {
      setBusy(false);
    }
  }

  if (result) {
    return (
      <div className="space-y-3 rounded-2xl border border-white/15 bg-white/5 p-3 text-xs">
        <p className="font-semibold text-brand">{result.message}</p>
        {result.legs.map((leg, i) => (
          <div key={leg.offer.id} className="space-y-1">
            <p className="font-semibold">
              Ticket {i + 1}: {leg.offer.origin} → {leg.offer.destination} · {leg.offer.flight_number} ·{" "}
              {money(leg.offer.price, leg.offer.currency)}
            </p>
            <div className="flex flex-wrap gap-2">
              {leg.links.map((l) => (
                <a
                  key={l.url}
                  href={l.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg bg-white px-2.5 py-1.5 font-semibold text-ink hover:bg-brand"
                >
                  {l.provider_name} <ExternalLink className="h-3 w-3" aria-hidden />
                </a>
              ))}
            </div>
          </div>
        ))}
        {result.warnings.map((w) => (
          <p key={w} className="text-white/60">
            {w}
          </p>
        ))}
        {result.trip_id && (
          <a
            href={`/trip/${result.trip_id}`}
            target="_blank"
            rel="noopener noreferrer"
            className="block rounded-xl bg-brand/15 px-3 py-2 font-semibold text-brand hover:bg-brand/25"
          >
            Your trip page: check in during the transfer and earn credit →
            <span className="block font-normal text-white/60">Save this link. It is private to you.</span>
          </a>
        )}
      </div>
    );
  }

  const fee = itinerary.service_fee;
  return (
    <div className="space-y-2">
      <RiskConsent id={`consent-${itinerary.id}`} checked={agreed} onChange={setAgreed} dark />
      <label className="block text-[11px] text-white/70" htmlFor={`email-${itinerary.id}`}>
        Email (optional): we&apos;ll warn you if an airline changes a flight and breaks your connection
        <input
          id={`email-${itinerary.id}`}
          type="email"
          autoComplete="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="you@example.com"
          className="mt-1 h-9 w-full rounded-lg border border-white/20 bg-white/10 px-2.5 text-sm text-white placeholder:text-white/40"
        />
      </label>
      <Button onClick={unlock} disabled={busy || !agreed} variant="accent" className="h-12 w-full">
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : fee > 0 ? <Lock className="h-4 w-4" /> : <Unlock className="h-4 w-4" />}
        {fee > 0 ? `Unlock route · ${money(fee, "USD")}` : "Get booking links"}
      </Button>
      {sandbox && <p className="text-center text-[11px] text-white/50">Sandbox: no card is charged.</p>}
      {error && (
        <p role="alert" className="rounded-lg bg-red-500/15 px-2 py-1.5 text-xs text-red-200">
          {error}
        </p>
      )}
    </div>
  );
}
