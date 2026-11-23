import "server-only";
import type { Airport, FareGrid, QuickFares, SearchParams, SearchResponse } from "./types";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

export type SearchOutcome = { ok: true; data: SearchResponse } | { ok: false; error: string };

function describe(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : ""))
      .filter(Boolean)
      .join("; ")
      .replace(/Value error, /g, "");
  }
  return "The search could not be completed.";
}

function requestBody(params: SearchParams) {
  const body: Record<string, unknown> = { ...params };
  if (!params.return_date) delete body.return_date;
  if (!params.nationality) delete body.nationality;
  if (!params.stop_nights?.length) delete body.stop_nights;
  if (!params.checked_bag) delete body.checked_bag;
  if (!params.flex_days) delete body.flex_days;
  if (params.nearby !== false) delete body.nearby;   // nearby airports are on unless turned off
  return body;
}

/** Regular fares for nearby dates (flexible-dates grid): a few requests, not a search per cell. */
export async function fareGrid(params: SearchParams): Promise<FareGrid | null> {
  try {
    const res = await fetch(`${BACKEND_URL}/api/grid`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(requestBody(params)),
      cache: "no-store",
    });
    return res.ok ? ((await res.json()) as FareGrid) : null;
  } catch {
    return null;
  }
}

/** The regular fares only: arrives in a few seconds, shown while the split search runs. */
export async function regularFares(params: SearchParams): Promise<QuickFares | null> {
  try {
    const res = await fetch(`${BACKEND_URL}/api/regular`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(requestBody(params)),
      cache: "no-store",
    });
    return res.ok ? ((await res.json()) as QuickFares) : null;
  } catch {
    return null;
  }
}

export async function searchFlights(params: SearchParams): Promise<SearchOutcome> {
  const body = requestBody(params);
  try {
    const res = await fetch(`${BACKEND_URL}/api/search`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
    });
    const json = await res.json();
    if (!res.ok) return { ok: false, error: describe(json?.detail) };
    return { ok: true, data: json as SearchResponse };
  } catch {
    return { ok: false, error: "The routing engine is unreachable. Is the backend running on port 8000?" };
  }
}

/** One airport by its code, or null if the backend does not know it. */
export async function getAirport(code: string): Promise<Airport | null> {
  try {
    const res = await fetch(`${BACKEND_URL}/api/airports?q=${encodeURIComponent(code)}&limit=1`, {
      next: { revalidate: 3600 },
    });
    if (!res.ok) return null;
    const [a] = (await res.json()) as Airport[];
    return a && a.iata === code.toUpperCase() ? a : null;
  } catch {
    return null;
  }
}
