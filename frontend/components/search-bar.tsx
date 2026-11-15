"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeftRight, Loader2, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import type { Airport, SearchParams } from "@/lib/types";

/** Accepts "JFK" or a datalist pick like "JFK — New York". */
function toIata(value: string) {
  return value.trim().slice(0, 3).toUpperCase();
}

export function SearchBar({
  airports,
  initial,
  minDate,
}: {
  airports: Airport[];
  initial: Partial<SearchParams>;
  minDate: string;
}) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [origin, setOrigin] = useState(initial.origin ?? "");
  const [destination, setDestination] = useState(initial.destination ?? "");
  const [departure, setDeparture] = useState(initial.departure_date ?? "");
  const [returning, setReturning] = useState(initial.return_date ?? "");
  const [passengers, setPassengers] = useState(String(initial.passengers ?? 1));
  const [stopover, setStopover] = useState(initial.stopover_mode ?? false);
  const [error, setError] = useState<string | null>(null);

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const o = toIata(origin);
    const d = toIata(destination);
    if (!/^[A-Z]{3}$/.test(o) || !/^[A-Z]{3}$/.test(d)) return setError("Enter 3-letter airport codes, e.g. JFK.");
    if (o === d) return setError("Origin and destination must differ.");
    if (!departure) return setError("Pick a departure date.");
    if (returning && returning < departure) return setError("Return date is before departure.");
    setError(null);

    const qs = new URLSearchParams({ origin: o, destination: d, departure_date: departure, passengers });
    if (returning) qs.set("return_date", returning);
    if (stopover) qs.set("stopover_mode", "1");
    startTransition(() => router.push(`/?${qs.toString()}`));
  }

  function swap() {
    setOrigin(destination);
    setDestination(origin);
  }

  return (
    <form onSubmit={submit} className="rounded-xl border bg-card p-4 shadow-sm sm:p-5">
      <datalist id="airports">
        {airports.map((a) => (
          <option key={a.iata} value={a.iata}>
            {a.city} — {a.name}
          </option>
        ))}
      </datalist>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[1fr_auto_1fr_1fr_1fr_5.5rem]">
        <div className="space-y-1.5">
          <Label htmlFor="origin">From</Label>
          <Input
            id="origin"
            list="airports"
            placeholder="JFK"
            autoComplete="off"
            maxLength={3}
            value={origin}
            onChange={(e) => setOrigin(e.target.value.toUpperCase())}
            required
          />
        </div>
        <div className="hidden items-end lg:flex">
          <Button type="button" variant="ghost" size="sm" onClick={swap} aria-label="Swap origin and destination">
            <ArrowLeftRight className="h-4 w-4" />
          </Button>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="destination">To</Label>
          <Input
            id="destination"
            list="airports"
            placeholder="DEL"
            autoComplete="off"
            maxLength={3}
            value={destination}
            onChange={(e) => setDestination(e.target.value.toUpperCase())}
            required
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="departure">Depart</Label>
          <Input
            id="departure"
            type="date"
            min={minDate}
            value={departure}
            onChange={(e) => setDeparture(e.target.value)}
            required
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="return">Return (optional)</Label>
          <Input
            id="return"
            type="date"
            min={departure || minDate}
            value={returning}
            onChange={(e) => setReturning(e.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="passengers">Travellers</Label>
          <Input
            id="passengers"
            type="number"
            min={1}
            max={9}
            value={passengers}
            onChange={(e) => setPassengers(e.target.value)}
          />
        </div>
      </div>

      <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <label htmlFor="stopover" className="flex cursor-pointer items-center gap-3">
          <Switch id="stopover" checked={stopover} onCheckedChange={setStopover} />
          <span className="text-sm">
            <span className="font-medium">Stopover mode</span>
            <span className="block text-muted-foreground">
              Turn the layover into a visit: 8 hours to 3 days in the waypoint city.
            </span>
          </span>
        </label>
        <Button type="submit" variant="accent" size="lg" disabled={pending} className="sm:min-w-40">
          {pending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
          {pending ? "Searching…" : "Find savings"}
        </Button>
      </div>

      {error && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {error}
        </p>
      )}
    </form>
  );
}
