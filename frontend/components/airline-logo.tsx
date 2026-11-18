"use client";

import { useState } from "react";
import { cn } from "@/lib/utils";
import type { Carrier, FlightOffer } from "@/lib/types";

/** The airlines on a ticket; falls back to the headline carrier for older responses. */
export function carriersOf(f: FlightOffer): Carrier[] {
  return f.carriers?.length ? f.carriers : [{ code: f.carrier_code, name: f.carrier_name }];
}

/** Display name for a ticket: "Emirates", or "Air Canada + Royal Jordanian". */
export function carrierLabel(f: FlightOffer): string {
  const names = carriersOf(f).map((c) => c.name || c.code);
  return names.length > 2 ? `${names[0]} + ${names.length - 1} more` : names.join(" + ");
}

/**
 * Airline tail logo by IATA code. Simulated flights use invented airlines whose
 * codes can belong to real ones, so they always get the lettered badge.
 */
export function AirlineLogo({
  carrier,
  simulated,
  size = 28,
  className,
}: {
  carrier: Carrier;
  simulated?: boolean;
  size?: number;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);
  const box = { width: size, height: size };
  if (simulated || failed || !/^[A-Z0-9]{2}$/.test(carrier.code)) {
    return (
      <span
        style={box}
        title={carrier.name}
        className={cn(
          "grid shrink-0 place-items-center rounded-lg bg-ink font-mono text-[10px] font-bold text-lime",
          className,
        )}
      >
        {carrier.code}
      </span>
    );
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={`https://pics.avs.io/${size * 2}/${size * 2}/${carrier.code}.png`}
      alt={carrier.name}
      title={carrier.name}
      width={size}
      height={size}
      loading="lazy"
      onError={() => setFailed(true)}
      style={box}
      className={cn("shrink-0 rounded-lg bg-white object-contain p-0.5 ring-1 ring-black/5", className)}
    />
  );
}

/** Overlapping logos for a ticket with more than one airline. */
export function AirlineLogos({ flight, size = 28 }: { flight: FlightOffer; size?: number }) {
  const list = carriersOf(flight);
  const simulated = flight.source === "mock";
  return (
    <span className="flex shrink-0 -space-x-2">
      {list.slice(0, 3).map((c) => (
        <AirlineLogo key={c.code} carrier={c} simulated={simulated} size={size} className="ring-2 ring-card" />
      ))}
    </span>
  );
}
