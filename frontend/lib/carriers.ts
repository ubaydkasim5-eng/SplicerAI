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
