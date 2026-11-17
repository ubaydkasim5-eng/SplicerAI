import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function money(amount: number, currency: string) {
  return new Intl.NumberFormat("en-US", { style: "currency", currency }).format(amount);
}

export function duration(minutes: number) {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}

/** Long layovers read better in days: "1 day 16h". */
export function stay(minutes: number) {
  const hours = Math.round(minutes / 60);
  if (hours < 24) return duration(minutes);
  const d = Math.floor(hours / 24);
  const h = hours % 24;
  return `${d} day${d > 1 ? "s" : ""}${h ? ` ${h}h` : ""}`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Formats an airport-local ISO string ("2026-12-15T08:35") without any timezone conversion. */
export function localTime(iso: string) {
  const [d, t = ""] = iso.split("T");
  const [, mo, day] = d.split("-").map(Number);
  return { time: t.slice(0, 5), date: `${MONTHS[(mo || 1) - 1]} ${day}` };
}
