import "server-only";
import type { Airport, SearchParams, SearchResponse } from "./types";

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

export async function searchFlights(params: SearchParams): Promise<SearchOutcome> {
  const body: Record<string, unknown> = { ...params };
  if (!params.return_date) delete body.return_date;
  if (!params.nationality) delete body.nationality;
  if (!params.stop_nights?.length) delete body.stop_nights;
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

export async function listAirports(): Promise<Airport[]> {
  try {
    const res = await fetch(`${BACKEND_URL}/api/airports`, { next: { revalidate: 3600 } });
    return res.ok ? ((await res.json()) as Airport[]) : [];
  } catch {
    return [];
  }
}
